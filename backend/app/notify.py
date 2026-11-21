"""Reminder emails through Amazon SNS (AWS only).

There's one SNS topic. Each user who turns reminders on gets their own email
subscription to it, with a *filter policy* {"user_id": ["<their id>"]}. The daily
reminder publishes one message per user, tagged with that user's id, and SNS
delivers each message only to the subscription whose filter matches. So everyone
gets their own list, and nobody sees anyone else's.

SNS emails a confirmation link the first time; until it's clicked the
subscription is "pending" and nothing is delivered. That double opt-in is SNS's
own rule, and it's why the app can safely send to any address.
"""
import json
import os
from typing import Optional

TOPIC_ARN = os.getenv("REMINDER_TOPIC_ARN", "")


def available() -> bool:
    return bool(TOPIC_ARN)


def _sns():
    import boto3
    return boto3.client("sns")


def subscribe(email: str, user_id: str) -> str:
    """Start an email subscription for one user. Returns its ARN (SNS emails a confirm link)."""
    return _sns().subscribe(
        TopicArn=TOPIC_ARN, Protocol="email", Endpoint=email, ReturnSubscriptionArn=True,
        Attributes={"FilterPolicy": json.dumps({"user_id": [user_id]})},
    )["SubscriptionArn"]


GONE = {"NotFound", "InvalidParameter"}  # SNS's answers for a subscription that no longer exists


def _code(e: Exception) -> str:
    return getattr(e, "response", {}).get("Error", {}).get("Code", "")


def status(arn: Optional[str]) -> str:
    """off, pending (waiting for the confirm click), on, or unknown (couldn't ask SNS).

    Only "the subscription doesn't exist" means off, e.g. after clicking "unsubscribe" in
    an email. Any other error (like AccessDenied) is logged and reported as unknown, so a
    broken permission can't pass for "off" and make the app subscribe you again."""
    if not arn:
        return "off"
    try:
        attrs = _sns().get_subscription_attributes(SubscriptionArn=arn)["Attributes"]
    except Exception as e:
        if _code(e) in GONE:
            return "off"
        print(f"reminders: couldn't read subscription status: {_code(e) or e!r}")  # -> CloudWatch Logs
        return "unknown"
    return "pending" if attrs.get("PendingConfirmation") == "true" else "on"


def unsubscribe(arn: Optional[str]) -> None:
    if not arn:
        return
    try:
        _sns().unsubscribe(SubscriptionArn=arn)
    except Exception as e:  # already gone, or still pending (SNS drops unconfirmed ones after 3 days)
        if _code(e) not in GONE:
            print(f"reminders: couldn't unsubscribe: {_code(e) or e!r}")


def publish(user_id: str, subject: str, message: str) -> None:
    _sns().publish(
        TopicArn=TOPIC_ARN, Subject=subject[:100], Message=message,
        MessageAttributes={"user_id": {"DataType": "String", "StringValue": user_id}},
    )
