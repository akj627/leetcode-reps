"""The AWS-only pieces, run against moto's in-memory AWS: the Lambda entry point
(with a real API Gateway event), the email reminder, and the one-time data copy."""
import json
from datetime import date, timedelta

import boto3
import pytest
from moto import mock_aws
from sqlmodel import Session, SQLModel, create_engine

from app import cloud_admin, remind_cloud
from app.db import SEED_DIR, init_db
from app.store import DynamoStore, SqlStore
from app.sync import sync_all
from test_app import make_table


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("TABLE_NAME", "reps-test")
    with mock_aws():
        import app.store as store_mod
        monkeypatch.setattr(store_mod, "_dynamo", None)  # fresh boto3 resource inside the mock
        yield make_table()


def apigw_event(method, path, body=None):
    """The JSON API Gateway (HTTP API, payload v2) sends to Lambda."""
    return {
        "version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": "",
        "headers": {"host": "abc.execute-api.us-east-1.amazonaws.com", "content-type": "application/json"},
        "requestContext": {"http": {"method": method, "path": path, "sourceIp": "1.2.3.4", "protocol": "HTTP/1.1",
                                    "userAgent": "pytest"}, "stage": "$default", "requestId": "r1",
                           "accountId": "1", "apiId": "abc", "domainName": "abc.execute-api.us-east-1.amazonaws.com",
                           "domainPrefix": "abc", "time": "12/Nov/2026:00:00:00 +0000", "timeEpoch": 0},
        "body": json.dumps(body) if body is not None else None, "isBase64Encoded": False,
    }


def test_lambda_api_handler(aws, monkeypatch):
    import app.db as db
    monkeypatch.setattr(db, "STORAGE", "dynamodb")
    sync_all(DynamoStore(aws), SEED_DIR)
    from app.lambda_handler import api
    r = api(apigw_event("POST", "/api/problems/1/attempts", {"rating": "good"}), None)
    assert r["statusCode"] == 200, r
    assert json.loads(r["body"])["reps"] == 1
    r = api(apigw_event("GET", "/api/stats"), None)
    assert json.loads(r["body"])["started"] == 1


def test_reminder_publishes_when_due(aws, monkeypatch):
    sync_all(DynamoStore(aws), SEED_DIR)
    sns = boto3.client("sns")
    topic = sns.create_topic(Name="reminders")["TopicArn"]
    monkeypatch.setenv("REMINDER_TOPIC_ARN", topic)
    assert remind_cloud.handler() == {"due": 0, "sent": False}

    store = DynamoStore(aws)
    p = store.get_problem(3)
    p.reps, p.step, p.due_date = 1, 0, date.today() - timedelta(days=1)
    store.save_problem(p)
    assert remind_cloud.handler() == {"due": 1, "sent": True}
    msg = remind_cloud.build_message([p])
    assert "#3 Longest Substring Without Repeating Characters (Medium)" in msg
    assert "Sliding Window" not in msg  # no pattern hint


def test_bootstrap_copies_local_progress(aws, tmp_path):
    db_file = tmp_path / "reps.db"
    eng = create_engine(f"sqlite:///{db_file}")
    init_db(eng, SEED_DIR)
    from app.models import Attempt
    with Session(eng) as s:
        local = SqlStore(s)
        p = local.get_problem(20)
        p.reps, p.step, p.due_date, p.last_reviewed = 2, 1, date(2026, 11, 20), date(2026, 11, 17)
        local.save_problem(p)
        local.add_attempt(Attempt(problem_id=20, reviewed_on=date(2026, 11, 14), rating="good", next_due=date(2026, 11, 15)))
        local.add_attempt(Attempt(problem_id=20, reviewed_on=date(2026, 11, 17), rating="good", notes="stack", next_due=date(2026, 11, 20)))
        local.commit()

    assert cloud_admin.main(["bootstrap", "--table", "reps-test", "--sqlite", str(db_file)]) == 0
    cloud = DynamoStore(aws)
    p = cloud.get_problem(20)
    assert (p.reps, p.step, p.due_date) == (2, 1, date(2026, 11, 20))
    assert [a.notes for a in cloud.attempts_for(20)] == ["stack", None]
    assert cloud.count_attempts_on(date(2026, 11, 17)) == 1
    assert len(cloud.all_problems()) == 356 and len({r.company for r in cloud.all_ranks()}) == 1
    # second run is a no-op
    assert cloud_admin.main(["bootstrap", "--table", "reps-test", "--sqlite", str(db_file)]) == 0
    assert len(cloud.attempts_for(20)) == 2
