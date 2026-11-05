from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app import main
from app.db import get_session, init_db
from app.scheduler import next_step

T0 = date(2026, 10, 22)


@pytest.fixture
def client(tmp_path):
    import shutil
    from app.db import SEED_DIR
    seed = tmp_path / "seed"
    shutil.copytree(SEED_DIR, seed)
    main.SEED_DIR = seed
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    init_db(eng, seed)
    clock = {"t": T0}

    def _session():
        with Session(eng) as s:
            yield s

    main.app.dependency_overrides[get_session] = _session
    main.app.dependency_overrides[main.today] = lambda: clock["t"]
    c = TestClient(main.app)
    c.clock = clock
    yield c
    main.app.dependency_overrides.clear()
    SQLModel.metadata.drop_all(eng)


def test_ladder():
    assert next_step(-1, "good") == 0
    assert next_step(-1, "easy") == 1
    assert next_step(3, "again") == 0
    assert next_step(3, "hard") == 3
    assert next_step(6, "easy") == 6


def test_seed_is_company_agnostic(client):
    cos = client.get("/api/companies").json()
    assert cos == [{"company": "Meta", "windows": [{"window": "3m", "count": 166}, {"window": "6m", "count": 356}]}]
    probs = client.get("/api/problems").json()
    assert len(probs) == 356
    two_sum = next(p for p in probs if p["id"] == 1)
    assert two_sum["ranks"] == {"Meta": {"3m": 1, "6m": 1}}
    assert two_sum["leetcode_url"] == "https://leetcode.com/problems/two-sum/"
    assert two_sum["neetcode_url"] == "https://neetcode.io/solutions/two-sum"


def test_review_cycle_and_calendar(client):
    r = client.post("/api/problems/1/attempts", json={"rating": "good", "minutes": 12}).json()
    assert r["due_date"] == str(T0 + timedelta(days=1))
    assert "leetcode.com%2Fproblems%2Ftwo-sum" in r["calendar_link"]
    assert client.get("/api/due").json() == []

    client.clock["t"] = T0 + timedelta(days=1)
    assert [p["id"] for p in client.get("/api/due").json()] == [1]
    r = client.post("/api/problems/1/attempts", json={"rating": "good"}).json()
    assert r["due_date"] == str(T0 + timedelta(days=4))  # step 1 = 3 days

    ics = client.get("/api/calendar.ics").text
    assert "SUMMARY:LeetCode redo: #1 Two Sum" in ics
    assert "https://leetcode.com/problems/two-sum/" in ics
    assert "neetcode.io/solutions/two-sum" in ics
    assert "Arrays & Hashing" not in ics and "Arrays %26 Hashing" not in r["calendar_link"]  # no pattern hint
    assert len(client.get("/api/problems/1/attempts").json()) == 2


def test_add_company_json(client, tmp_path):
    robinhood = {
        "company": "Robinhood",
        "lists": {"6m": [1, 9999]},
        "problems": [{"number": 9999, "title": "Brand New Problem", "difficulty": "medium", "neetcode_url": None}],
    }
    res = client.post("/api/companies", json=robinhood).json()
    assert res == {"company": "Robinhood", "added_problems": 1, "lists": {"6m": 2}}
    probs = {p["id"]: p for p in client.get("/api/problems").json()}
    assert probs[1]["ranks"] == {"Meta": {"3m": 1, "6m": 1}, "Robinhood": {"6m": 1}}
    assert probs[9999]["neetcode_url"] is None
    assert (tmp_path / "seed" / "companies" / "robinhood.json").exists()
    bad = client.post("/api/companies", json={"company": "X", "lists": {"6m": [123456]}})
    assert bad.status_code == 422


def test_resync_keeps_progress(client, tmp_path):
    client.post("/api/problems/1/attempts", json={"rating": "good"})
    eng = next(main.app.dependency_overrides[get_session]()).get_bind()
    init_db(eng, tmp_path / "seed")  # simulate restart
    p = next(p for p in client.get("/api/problems").json() if p["id"] == 1)
    assert p["reps"] == 1


def test_bad_rating(client):
    assert client.post("/api/problems/1/attempts", json={"rating": "meh"}).status_code == 422


def _seed_json(tmp_path, *parts):
    import json
    return json.loads((tmp_path / "seed" / "/".join(parts)).read_text())


def test_add_new_problem_without_list(client, tmp_path):
    r = client.post("/api/problems", json={"number": 2034, "title": "Stock Price Fluctuation ",
                                           "difficulty": "medium", "topic": "Heaps & Priority Queues"})
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["title"] == "Stock Price Fluctuation" and p["difficulty"] == "Medium"
    assert p["leetcode_url"] == "https://leetcode.com/problems/stock-price-fluctuation/"
    assert p["ranks"] == {} and p["status"] == "new"
    cat = _seed_json(tmp_path, "problems.json")["problems"]
    assert any(e["number"] == 2034 for e in cat)
    assert [e["number"] for e in cat] == sorted(e["number"] for e in cat)
    # survives a restart
    eng = next(main.app.dependency_overrides[get_session]()).get_bind()
    init_db(eng, tmp_path / "seed")
    assert any(x["id"] == 2034 for x in client.get("/api/problems").json())


def test_add_problem_to_new_company_and_rank(client, tmp_path):
    r = client.post("/api/problems", json={"number": 2034, "title": "Stock Price Fluctuation",
                                           "difficulty": "Medium", "company": "Robinhood", "window": "6m",
                                           "no_neetcode": True})
    assert r.json()["ranks"] == {"Robinhood": {"6m": 1}}
    assert r.json()["neetcode_url"] is None
    # existing problem onto the same list at rank 1 pushes the other down
    r = client.post("/api/problems", json={"number": 1, "company": "robinhood", "window": "6m", "rank": 1})
    assert r.json()["ranks"]["Robinhood"] == {"6m": 1}
    assert r.json()["ranks"]["Meta"] == {"3m": 1, "6m": 1}
    rh = _seed_json(tmp_path, "companies", "robinhood.json")
    assert rh["company"] == "Robinhood" and rh["lists"]["6m"] == [1, 2034]


def test_add_to_existing_meta_list_keeps_file(client, tmp_path):
    r = client.post("/api/problems", json={"number": 9001, "title": "Custom Problem", "difficulty": "Hard",
                                           "company": "Meta", "window": "3m", "rank": 2})
    assert r.json()["ranks"] == {"Meta": {"3m": 2}}
    meta = _seed_json(tmp_path, "companies", "meta.json")
    assert meta["lists"]["3m"][:3] == [1, 9001, 4] and len(meta["lists"]["3m"]) == 167
    assert "source" in meta  # other fields preserved
    assert not (tmp_path / "seed" / "companies" / "meta-1.json").exists()


def test_add_problem_errors(client):
    assert client.post("/api/problems", json={"number": 1}).status_code == 409
    assert client.post("/api/problems", json={"number": 5000, "title": "No Difficulty"}).status_code == 422
    assert client.post("/api/problems", json={"number": 1, "company": "Meta"}).status_code == 422
    assert client.post("/api/problems", json={"number": 0, "title": "x", "difficulty": "Easy"}).status_code == 422
