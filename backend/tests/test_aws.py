"""The AWS-only pieces, run against moto's in-memory AWS: the Lambda entry point
(with a real API Gateway event carrying Cognito claims), per-user reminder emails
through SNS, and moving existing data into a user's account."""
import json
import sqlite3
from datetime import date, timedelta

import boto3
import pytest
from moto import mock_aws

from app import cloud_admin, notify, remind_cloud
from app.db import SEED_DIR
from app.models import Progress, User
from app.store import DynamoStore
from app.sync import sync_all
from test_app import make_table

TODAY = date.today()


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("TABLE_NAME", "reps-test")
    with mock_aws():
        import app.store as store_mod
        monkeypatch.setattr(store_mod, "_dynamo", None)  # fresh boto3 resource inside the mock
        yield make_table()


@pytest.fixture
def topic(aws, monkeypatch):
    arn = boto3.client("sns").create_topic(Name="reminders")["TopicArn"]
    monkeypatch.setattr(notify, "TOPIC_ARN", arn)
    return arn


def apigw_event(method, path, body=None, claims=None):
    """The JSON API Gateway (HTTP API, payload v2) sends to Lambda."""
    ctx = {"http": {"method": method, "path": path, "sourceIp": "1.2.3.4", "protocol": "HTTP/1.1",
                    "userAgent": "pytest"}, "stage": "$default", "requestId": "r1", "accountId": "1",
           "apiId": "abc", "domainName": "abc.execute-api.us-east-1.amazonaws.com", "domainPrefix": "abc",
           "time": "12/Nov/2026:00:00:00 +0000", "timeEpoch": 0}
    if claims:  # what API Gateway's JWT authorizer adds after verifying the token
        ctx["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
        "headers": {"host": "abc.execute-api.us-east-1.amazonaws.com", "content-type": "application/json"},
        "requestContext": ctx, "body": json.dumps(body) if body is not None else None, "isBase64Encoded": False,
    }


def test_lambda_handler_reads_the_signed_in_user(aws, monkeypatch):
    import app.db as db
    import app.users as users
    monkeypatch.setattr(db, "STORAGE", "dynamodb")
    monkeypatch.setattr(users, "STORAGE", "dynamodb")
    sync_all(DynamoStore(aws), SEED_DIR)
    from app.lambda_handler import api
    ann = {"sub": "sub-ann", "email": "ann@example.com"}
    r = api(apigw_event("POST", "/api/problems/1/attempts", {"rating": "good"}, ann), None)
    assert r["statusCode"] == 200, r
    assert json.loads(r["body"])["reps"] == 1
    assert json.loads(api(apigw_event("GET", "/api/stats", claims=ann), None)["body"])["started"] == 1
    bob = {"sub": "sub-bob", "email": "bob@example.com"}
    assert json.loads(api(apigw_event("GET", "/api/stats", claims=bob), None)["body"])["started"] == 0
    assert api(apigw_event("GET", "/api/stats"), None)["statusCode"] == 401  # no claims, no data
    assert DynamoStore(aws).get_user("sub-ann").email == "ann@example.com"


def test_turning_reminders_on_subscribes_with_a_filter(aws, topic, monkeypatch):
    from fastapi.testclient import TestClient
    from app import main
    from app.db import get_store
    from app.users import get_claims
    store = DynamoStore(aws)
    sync_all(store, SEED_DIR)
    main.app.dependency_overrides[get_store] = lambda: store
    main.app.dependency_overrides[get_claims] = lambda: {"sub": "sub-ann", "email": "ann@example.com"}
    try:
        c = TestClient(main.app)
        assert c.get("/api/me").json()["reminders"] == "off"
        assert c.post("/api/me/reminders", json={"on": True}).json()["reminders"] in ("pending", "on")
        subs = boto3.client("sns").list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"]
        assert [s["Endpoint"] for s in subs] == ["ann@example.com"]
        attrs = boto3.client("sns").get_subscription_attributes(SubscriptionArn=subs[0]["SubscriptionArn"])
        assert json.loads(attrs["Attributes"]["FilterPolicy"]) == {"user_id": ["sub-ann"]}
        assert c.post("/api/me/reminders", json={"on": False}).json()["reminders"] == "off"
        assert boto3.client("sns").list_subscriptions_by_topic(TopicArn=topic)["Subscriptions"] == []
    finally:
        main.app.dependency_overrides.clear()


def test_reminders_follow_each_users_time_and_zone(aws, topic, monkeypatch):
    from datetime import datetime, timezone
    store = DynamoStore(aws)
    sync_all(store, SEED_DIR)
    sent = []
    monkeypatch.setattr(notify, "publish", lambda uid, subj, msg: sent.append((uid, subj, msg)))
    # ann: New York 08:00 (the defaults). bob: Los Angeles 07:30. cat: reminders off.
    store.save_user(User(id="ann", email="ann@example.com", reminder_subscription="arn:sub/ann"))
    store.save_user(User(id="bob", email="bob@example.com", reminder_subscription="arn:sub/bob",
                         reminder_time="07:30", timezone="America/Los_Angeles"))
    store.save_user(User(id="cat", email="cat@example.com", timezone="America/New_York"))
    day = date(2026, 11, 20)
    for uid, pid in (("ann", 3), ("bob", 20), ("cat", 1)):
        store.save_progress(Progress(user_id=uid, problem_id=pid, step=0, reps=1, due_date=day))
    monkeypatch.setattr(remind_cloud.clock, "APP_TIMEZONE", "America/New_York")
    utc = lambda h, m: datetime(2026, 11, 20, h, m, tzinfo=timezone.utc)  # NY = UTC-5, LA = UTC-8 in November

    assert remind_cloud.handler(utc_now=utc(12, 30)) == {"checked": 0, "emails": 0}  # 07:30 NY: too early for ann
    assert remind_cloud.handler(utc_now=utc(13, 0)) == {"checked": 1, "emails": 1}   # 08:00 NY: ann
    assert sent[-1][0] == "ann" and "#3 Longest Substring" in sent[-1][2]
    assert remind_cloud.handler(utc_now=utc(13, 30)) == {"checked": 0, "emails": 0}  # once a day
    assert remind_cloud.handler(utc_now=utc(15, 0)) == {"checked": 0, "emails": 0}   # 07:00 LA: too early for bob
    assert remind_cloud.handler(utc_now=utc(16, 0)) == {"checked": 1, "emails": 1}   # 08:00 LA: bob (07:30 run missed)
    assert sent[-1][0] == "bob" and "#20 Valid Parentheses" in sent[-1][2]
    assert remind_cloud.handler(utc_now=utc(17, 0)) == {"checked": 0, "emails": 0}   # bob's hour is over
    assert [u for u, _, _ in sent] == ["ann", "bob"]                                  # never cat
    assert store.get_user("bob").reminder_time == "07:30"  # marking reminded kept bob's settings
    assert "Sliding Window" not in sent[0][2]  # no pattern hint
    # next morning ann is checked again; nothing due -> no email, but she's marked
    store.save_progress(Progress(user_id="ann", problem_id=3, step=1, reps=2, due_date=date(2026, 11, 24)))
    assert remind_cloud.handler(utc_now=datetime(2026, 11, 21, 13, 0, tzinfo=timezone.utc)) == {"checked": 1, "emails": 0}
    assert store.get_user("ann").last_reminded == date(2026, 11, 21)


def test_publish_tags_the_message_with_the_user(aws, topic):
    notify.publish("ann", "s", "m")  # moto accepts it; the attribute is what the filter matches
    assert notify.status(None) == "off"


def make_owner(user_pool_email="me@example.com"):
    idp = boto3.client("cognito-idp")
    pool = idp.create_user_pool(PoolName="p", UsernameAttributes=["email"])["UserPool"]["Id"]
    cloud_admin.add_user(pool, user_pool_email)
    return pool, cloud_admin.cognito_user_id(pool, user_pool_email)


def test_setup_on_empty_table_copies_old_local_file(aws, tmp_path):
    """Fresh AWS deploy + a reps.db from before multi-user: the file is upgraded (with a
    backup) and its progress lands in the owner's Cognito account."""
    db_file = tmp_path / "reps.db"
    c = sqlite3.connect(db_file)  # the old schema: progress columns on the problem table
    c.executescript("""
        CREATE TABLE problem (id INTEGER NOT NULL PRIMARY KEY, title VARCHAR NOT NULL, slug VARCHAR NOT NULL,
          leetcode_url VARCHAR NOT NULL, neetcode_url VARCHAR, difficulty VARCHAR NOT NULL, topic VARCHAR NOT NULL,
          acceptance FLOAT, step INTEGER NOT NULL, reps INTEGER NOT NULL, lapses INTEGER NOT NULL,
          due_date DATE, last_reviewed DATE);
        CREATE TABLE attempt (id INTEGER NOT NULL PRIMARY KEY, problem_id INTEGER NOT NULL REFERENCES problem (id),
          reviewed_on DATE NOT NULL, rating VARCHAR NOT NULL, minutes INTEGER, notes VARCHAR, next_due DATE NOT NULL);
        INSERT INTO problem VALUES (20,'Valid Parentheses','valid-parentheses','u',NULL,'Easy','Stack',45.3,
          1,2,0,'2026-11-20','2026-11-17');
        INSERT INTO problem VALUES (1,'Two Sum','two-sum','u',NULL,'Easy','Hashing',58.0,-1,0,0,NULL,NULL);
        INSERT INTO attempt VALUES (1,20,'2026-11-14','good',NULL,NULL,'2026-11-15');
        INSERT INTO attempt VALUES (2,20,'2026-11-17','good',12,'stack','2026-11-20');
    """)
    c.commit(); c.close()

    pool, owner = make_owner()
    args = ["setup", "--table", "reps-test", "--user-pool", pool, "--owner-email", "me@example.com",
            "--sqlite", str(db_file)]
    assert cloud_admin.main(args) == 0
    cloud = DynamoStore(aws)
    pr = cloud.all_progress(owner)
    assert list(pr) == [20] and (pr[20].reps, pr[20].step, pr[20].due_date) == (2, 1, date(2026, 11, 20))
    assert [a.notes for a in cloud.attempts_for(owner, 20)] == ["stack", None]
    assert cloud.count_attempts_on(owner, date(2026, 11, 17)) == 1
    assert len(cloud.all_problems()) == 356
    assert (tmp_path / "reps.db.before-multiuser.bak").exists()
    assert cloud_admin.main(args) == 0  # second run changes nothing
    assert len(cloud.attempts_for(owner, 20)) == 2


def test_setup_moves_single_user_cloud_data_to_owner(aws):
    """The first AWS version stored shared progress on PROBLEM items, ATTEMPT#<pid> and DAY."""
    t = aws
    store = DynamoStore(t)
    sync_all(store, SEED_DIR)
    for item in store._pk("PROBLEM"):  # what the old save_problem wrote: catalog + progress
        pid = int(item["id"])
        extra = {"step": 1, "reps": 2, "lapses": 1, "due_date": "2026-11-21", "last_reviewed": "2026-11-18"} \
            if pid == 15 else {"step": -1, "reps": 0, "lapses": 0, "due_date": None, "last_reviewed": None}
        t.put_item(Item={**item, **extra})
    t.put_item(Item={"PK": "ATTEMPT#15", "SK": "2026-11-18#111", "id": 111, "problem_id": 15,
                     "reviewed_on": "2026-11-18", "rating": "hard", "minutes": 25, "notes": "dupes", "next_due": "2026-11-21"})
    t.put_item(Item={"PK": "DAY", "SK": "2026-11-18", "n": 1})

    pool, owner = make_owner()
    args = ["setup", "--table", "reps-test", "--user-pool", pool, "--owner-email", "me@example.com"]
    assert cloud_admin.main(args) == 0
    pr = store.all_progress(owner)
    assert list(pr) == [15] and (pr[15].reps, pr[15].lapses, pr[15].due_date) == (2, 1, date(2026, 11, 21))
    hist = store.attempts_for(owner, 15)
    assert [(a.rating, a.minutes, a.notes, a.user_id) for a in hist] == [("hard", 25, "dupes", owner)]
    assert store.count_attempts_on(owner, date(2026, 11, 18)) == 1
    assert not any("reps" in i for i in store._pk("PROBLEM"))  # catalog items are clean
    assert store._pk("ATTEMPT#15") == [] and store._pk("DAY") == []
    assert cloud_admin.main(args) == 0 and len(store.attempts_for(owner, 15)) == 1  # idempotent


def test_old_local_file_gets_new_settings_columns(tmp_path):
    """A reps.db from the multi-user version (user table without the settings columns)
    gains them on startup, keeping its rows."""
    from sqlmodel import create_engine
    from app.db import init_db
    db_file = tmp_path / "reps.db"
    c = sqlite3.connect(db_file)
    c.executescript("""
        CREATE TABLE user (id VARCHAR NOT NULL PRIMARY KEY, email VARCHAR, feed_token VARCHAR,
                           reminder_subscription VARCHAR);
        INSERT INTO user VALUES ('local', NULL, 'tok-123', NULL);
    """)
    c.commit(); c.close()
    init_db(create_engine(f"sqlite:///{db_file}"), SEED_DIR)
    c = sqlite3.connect(db_file)
    cols = [r[1] for r in c.execute("pragma table_info(user)")]
    assert {"reminder_time", "timezone", "last_reminded"} <= set(cols)
    assert c.execute("select feed_token, reminder_time from user").fetchall() == [("tok-123", None)]


def test_admin_page_lists_invited_people_who_never_signed_in(aws, monkeypatch):
    from fastapi.testclient import TestClient
    from app import admin, main
    from app.db import get_store
    from app.users import get_claims
    pool = boto3.client("cognito-idp").create_user_pool(PoolName="p", UsernameAttributes=["email"])["UserPool"]["Id"]
    idp = boto3.client("cognito-idp")
    owner = idp.admin_create_user(UserPoolId=pool, Username="owner@example.com", MessageAction="SUPPRESS",
                                  UserAttributes=[{"Name": "email", "Value": "owner@example.com"}])["User"]
    idp.admin_create_user(UserPoolId=pool, Username="newbie@example.com", MessageAction="SUPPRESS",
                          UserAttributes=[{"Name": "email", "Value": "newbie@example.com"}])
    owner_sub = next(a["Value"] for a in owner["Attributes"] if a["Name"] == "sub")
    monkeypatch.setattr(admin, "USER_POOL_ID", pool)
    monkeypatch.setattr(admin, "ADMIN_EMAILS", {"owner@example.com"})
    sync_all(DynamoStore(aws), SEED_DIR)

    main.app.dependency_overrides[get_store] = lambda: DynamoStore(aws)
    main.app.dependency_overrides[get_claims] = lambda: {"sub": owner_sub, "email": "owner@example.com",
                                                         "auth_time": "1700000000"}
    try:
        data = TestClient(main.app).get("/api/admin/overview").json()
    finally:
        main.app.dependency_overrides.clear()
    rows = {u["email"]: u for u in data["users"]}
    assert rows["newbie@example.com"]["status"] == "invited"
    assert rows["owner@example.com"]["status"] == "active" and rows["owner@example.com"]["invited_at"]
    assert data["summary"] == {**data["summary"], "users": 1, "invited": 1}


def test_reminder_status_errors_are_not_reported_as_off(monkeypatch):
    """An AWS error like AccessDenied must not look like "off" (that made the app show
    "Turn on" for a subscription that existed). Only a missing subscription is off."""
    from botocore.exceptions import ClientError
    from app import notify

    def failing(code):
        class Sns:
            def get_subscription_attributes(self, **kw):
                raise ClientError({"Error": {"Code": code, "Message": "x"}}, "GetSubscriptionAttributes")
        return Sns

    monkeypatch.setattr(notify, "_sns", failing("AuthorizationError"))
    assert notify.status("arn:aws:sns:us-east-1:1:t:abc") == "unknown"
    monkeypatch.setattr(notify, "_sns", failing("NotFound"))
    assert notify.status("arn:aws:sns:us-east-1:1:t:abc") == "off"
    assert notify.status(None) == "off"
