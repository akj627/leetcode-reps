"""Every API test runs twice: against SQLite (your Mac) and against DynamoDB
(AWS), the latter faked in memory by moto. If both pass, the two stores behave
the same."""
import shutil
from datetime import date, timedelta

import boto3
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from app import main
from app.db import SEED_DIR, get_store, init_db
from app.scheduler import next_step
from app.store import DynamoStore, SqlStore
from app.users import get_claims
from app.sync import sync_all

T0 = date(2026, 10, 22)


def make_table():
    ddb = boto3.resource("dynamodb", region_name="us-east-1")
    return ddb.create_table(
        TableName="reps-test", BillingMode="PAY_PER_REQUEST",
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                              {"AttributeName": "SK", "AttributeType": "S"}])


@pytest.fixture(params=["sqlite", "dynamodb"])
def client(request, tmp_path, monkeypatch):
    seed = tmp_path / "seed"
    shutil.copytree(SEED_DIR, seed)
    monkeypatch.setattr(main, "SEED_DIR", seed)
    mode = request.param
    clock = {"t": T0}

    if mode == "sqlite":
        monkeypatch.setattr(main, "SEED_WRITEBACK", True)
        eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        init_db(eng, seed)

        def _store():
            with Session(eng) as s:
                yield SqlStore(s)

        restart = lambda: init_db(eng, seed)  # local start re-syncs the JSON
        cleanup = lambda: SQLModel.metadata.drop_all(eng)
        mock = None
    else:
        monkeypatch.setattr(main, "SEED_WRITEBACK", False)
        monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
        mock = mock_aws()
        mock.start()
        table = make_table()
        sync_all(DynamoStore(table), seed)  # what cloud_admin import-seed does

        def _store():
            yield DynamoStore(table)

        restart = lambda: None  # on AWS nothing re-syncs on start; data simply persists
        cleanup = lambda: None

    # Who is signed in. SQLite = your Mac: no login, user "local". DynamoDB = AWS: the
    # claims API Gateway would pass on from a verified Cognito token.
    who = {"claims": None if mode == "sqlite" else {"sub": "user-a", "email": "a@example.com"}}

    def sign_in(sub, email, auth_time=None):
        who["claims"] = {"sub": sub, "email": email}
        if auth_time is not None:  # when they signed in with Google (API Gateway passes it as a string)
            who["claims"]["auth_time"] = str(auth_time)

    main.app.dependency_overrides[get_store] = _store
    main.app.dependency_overrides[main.today] = lambda: clock["t"]
    main.app.dependency_overrides[get_claims] = lambda: who["claims"]
    c = TestClient(main.app)
    c.clock, c.mode, c.restart, c.sign_in = clock, mode, restart, sign_in
    yield c
    main.app.dependency_overrides.clear()
    cleanup()
    if mock:
        mock.stop()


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
    assert "SUMMARY:LeetRepeat: #1 Two Sum" in ics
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
    assert (tmp_path / "seed" / "companies" / "robinhood.json").exists() == (client.mode == "sqlite")
    bad = client.post("/api/companies", json={"company": "X", "lists": {"6m": [123456]}})
    assert bad.status_code == 422


def test_resync_keeps_progress(client, tmp_path):
    client.post("/api/problems/1/attempts", json={"rating": "good"})
    client.restart()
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
    if client.mode == "sqlite":  # JSON write-back is local only
        cat = _seed_json(tmp_path, "problems.json")["problems"]
        assert any(e["number"] == 2034 for e in cat)
        assert [e["number"] for e in cat] == sorted(e["number"] for e in cat)
    # survives a restart
    client.restart()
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
    lists = {c["company"]: c["windows"] for c in client.get("/api/companies").json()}
    assert lists["Robinhood"] == [{"window": "6m", "count": 2}]
    if client.mode == "sqlite":
        rh = _seed_json(tmp_path, "companies", "robinhood.json")
        assert rh["company"] == "Robinhood" and rh["lists"]["6m"] == [1, 2034]


def test_add_to_existing_meta_list_keeps_file(client, tmp_path):
    r = client.post("/api/problems", json={"number": 9001, "title": "Custom Problem", "difficulty": "Hard",
                                           "company": "Meta", "window": "3m", "rank": 2})
    assert r.json()["ranks"] == {"Meta": {"3m": 2}}
    probs = {p["id"]: p for p in client.get("/api/problems", params={"company": "Meta"}).json()}
    assert probs[4]["ranks"]["Meta"]["3m"] == 3 and len([p for p in probs.values() if "3m" in p["ranks"]["Meta"]]) == 167
    if client.mode == "sqlite":
        meta = _seed_json(tmp_path, "companies", "meta.json")
        assert meta["lists"]["3m"][:3] == [1, 9001, 4]
        assert "source" in meta  # other fields preserved
        assert not (tmp_path / "seed" / "companies" / "meta-1.json").exists()


def test_add_problem_errors(client):
    assert client.post("/api/problems", json={"number": 1}).status_code == 409
    assert client.post("/api/problems", json={"number": 5000, "title": "No Difficulty"}).status_code == 422
    assert client.post("/api/problems", json={"number": 1, "company": "Meta"}).status_code == 422
    assert client.post("/api/problems", json={"number": 0, "title": "x", "difficulty": "Easy"}).status_code == 422


def test_stats_and_history(client):
    client.post("/api/problems/15/attempts", json={"rating": "hard", "minutes": 30, "notes": "missed dup skip"})
    client.post("/api/problems/15/attempts", json={"rating": "good"})
    st = client.get("/api/stats").json()
    assert st["reviewed_today"] == 2 and st["started"] == 1 and st["total"] == 356
    hist = client.get("/api/problems/15/attempts").json()
    assert [a["rating"] for a in hist] == ["good", "hard"] and hist[1]["notes"] == "missed dup skip"
    p = client.post("/api/problems/15/reset").json()
    assert p["status"] == "new" and p["reps"] == 0 and len(client.get("/api/problems/15/attempts").json()) == 2
    assert client.get("/api/stats").json()["started"] == 0


def test_each_user_has_own_progress(client):
    client.sign_in("user-a", "a@example.com")
    client.post("/api/problems/1/attempts", json={"rating": "good", "notes": "A's note"})
    client.sign_in("user-b", "b@example.com")
    two_sum = next(p for p in client.get("/api/problems").json() if p["id"] == 1)
    assert two_sum["status"] == "new" and two_sum["reps"] == 0  # B sees nothing of A's
    assert client.get("/api/problems/1/attempts").json() == []
    assert client.get("/api/stats").json()["reviewed_today"] == 0
    client.post("/api/problems/1/attempts", json={"rating": "again"})
    client.post("/api/problems/20/attempts", json={"rating": "easy"})
    assert client.get("/api/stats").json()["started"] == 2

    client.sign_in("user-a", "a@example.com")
    st = client.get("/api/stats").json()
    assert st["started"] == 1 and st["reviewed_today"] == 1
    assert [a["notes"] for a in client.get("/api/problems/1/attempts").json()] == ["A's note"]
    # the question lists are shared: a problem B adds shows up for A
    client.sign_in("user-b", "b@example.com")
    client.post("/api/problems", json={"number": 9100, "title": "Shared Problem", "difficulty": "Easy"})
    client.sign_in("user-a", "a@example.com")
    assert any(p["id"] == 9100 and p["status"] == "new" for p in client.get("/api/problems").json())


def test_calendar_feed_is_per_user(client, monkeypatch):
    monkeypatch.setattr(main, "APP_URL", "https://example.test")
    client.sign_in("user-a", "a@example.com")
    client.post("/api/problems/1/attempts", json={"rating": "good"})
    url_a = client.get("/api/me").json()["calendar_feed_url"]
    assert url_a.startswith("https://example.test/feed/") and url_a.endswith(".ics")
    path_a = url_a.replace("https://example.test", "")
    client.sign_in("user-b", "b@example.com")
    client.post("/api/problems/20/attempts", json={"rating": "good"})
    path_b = client.get("/api/me").json()["calendar_feed_url"].replace("https://example.test", "")
    assert path_a != path_b

    a, b = client.get(path_a).text, client.get(path_b).text
    assert "#1 Two Sum" in a and "#20 Valid Parentheses" not in a
    assert "#20 Valid Parentheses" in b and "#1 Two Sum" not in b
    assert client.get("/feed/" + "x" * 40 + ".ics").status_code == 404   # unknown secret
    assert client.get("/feed/short.ics").status_code == 404               # malformed, never hits the database

    new = client.post("/api/me/calendar-link").json()["calendar_feed_url"].replace("https://example.test", "")
    assert new != path_b and client.get(path_b).status_code == 404 and client.get(new).status_code == 200


def test_reminders_unavailable_locally(client):
    assert client.get("/api/me").json()["reminders"] == "unavailable"
    assert client.post("/api/me/reminders", json={"on": True}).status_code == 409


def test_reminder_settings(client):
    client.sign_in("user-a", "a@example.com")
    me = client.get("/api/me").json()
    assert me["reminder_time"] == "08:00" and me["timezone_saved"] is False
    r = client.post("/api/me/settings", json={"reminder_time": "06:45", "timezone": "Asia/Kolkata"}).json()
    assert (r["reminder_time"], r["timezone"], r["timezone_saved"]) == ("06:45", "Asia/Kolkata", True)
    assert client.post("/api/me/settings", json={"reminder_time": "7:5"}).status_code == 422
    assert client.post("/api/me/settings", json={"reminder_time": "24:00"}).status_code == 422
    assert client.post("/api/me/settings", json={"timezone": "Mars/Olympus"}).status_code == 422
    assert client.get("/api/me").json()["reminder_time"] == "06:45"  # bad saves changed nothing
    # calendar events now start at 06:45
    p = client.post("/api/problems/1/attempts", json={"rating": "good"}).json()
    assert "T064500%2F" in p["calendar_link"]
    client.sign_in("user-b", "b@example.com")  # other users keep the defaults
    assert client.get("/api/me").json()["reminder_time"] == "08:00"


def test_today_follows_the_users_time_zone(client):
    """10 PM in New York is already tomorrow in Kolkata."""
    from datetime import datetime, timezone
    from app import clock
    moment = datetime(2026, 11, 20, 3, 0, tzinfo=timezone.utc)  # 22:00 Nov 19 NY, 08:30 Nov 20 Kolkata
    assert clock.now("America/New_York", moment).date() == date(2026, 11, 19)
    assert clock.now("Asia/Kolkata", moment).date() == date(2026, 11, 20)


def test_config_json(client, monkeypatch):
    assert client.get("/config.json").json() == {"auth": None}
    monkeypatch.setattr(main, "COGNITO_DOMAIN", "x.auth.us-east-1.amazoncognito.com")
    monkeypatch.setattr(main, "COGNITO_CLIENT_ID", "abc")
    assert client.get("/config.json").json()["auth"]["client_id"] == "abc"


# ---------- admin page ----------

def test_sign_ins_count_once_per_google_login(client):
    client.sign_in("user-a", "a@example.com", auth_time=1000)
    for _ in range(3):  # every request after one sign-in carries the same auth_time
        client.get("/api/stats")
    client.sign_in("user-a", "a@example.com", auth_time=2000)  # signed in again later
    client.get("/api/stats")

    from app.store import Store
    store = next(main.app.dependency_overrides[get_store]())
    u = store.get_user("user-a")
    assert u.sign_in_count == 2 and u.last_auth_time == 2000
    assert u.created_at and u.last_seen_at and u.last_sign_in_at


def test_admin_page_is_only_for_admin_emails(client, monkeypatch):
    from app import admin
    monkeypatch.setattr(admin, "ADMIN_EMAILS", {"boss@example.com"})
    from app import clock
    client.clock["t"] = clock.today()  # the admin page counts "last 7 days" from the real now

    client.sign_in("user-a", "a@example.com", auth_time=1000)
    client.post("/api/problems/1/attempts", json={"rating": "good"})
    client.post("/api/problems/20/attempts", json={"rating": "again"})
    assert client.get("/api/admin/overview").status_code == 404  # not an admin: looks like nothing's there

    client.sign_in("boss-sub", "Boss@Example.com", auth_time=5000)  # email case doesn't matter
    r = client.get("/api/admin/overview")
    assert r.status_code == 200
    data = r.json()
    rows = {u["email"].lower(): u for u in data["users"]}
    a = rows["a@example.com"]
    assert a["started"] == 2 and a["reviews_total"] == 2 and a["reviews_7d"] == 2
    assert a["sign_ins"] == 1 and a["status"] == "active" and not a["is_admin"]
    assert rows["boss@example.com"]["is_admin"]
    assert data["summary"]["users"] == 2 and data["summary"]["sign_ins_7d"] == 2
    kinds = [(e["email"].lower(), e["kind"], e.get("problem_id"), e.get("rating")) for e in data["recent"]]
    assert ("a@example.com", "review", 20, "again") in kinds
    assert ("a@example.com", "review", 1, "good") in kinds
    assert ("boss@example.com", "sign_in", None, None) in kinds
    assert data["recent"][0]["kind"] == "sign_in"  # newest first
    assert next(e for e in data["recent"] if e.get("problem_id") == 1)["title"] == "Two Sum"


def test_local_user_is_admin_on_the_mac(client):
    if client.mode != "sqlite":
        pytest.skip("local mode only")
    client.post("/api/problems/1/attempts", json={"rating": "good"})
    r = client.get("/api/admin/overview")
    assert r.status_code == 200
    assert r.json()["users"][0]["reviews_total"] == 1
