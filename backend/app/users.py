"""Who is making this request?

On AWS: API Gateway has already checked the Cognito token (signature, expiry,
issuer, client) before Lambda runs, and it passes the token's contents ("claims")
along in the event. Mangum puts that event in request.scope["aws.event"]. We take
the user id ("sub", Cognito's permanent id for the account) and email from there.
Nothing here re-checks the token, because a request without a valid one never
reaches this code.

On your Mac: there's no login, so everyone is the single user "local".

Activity for the admin page is noted here too, since every request passes through:
  - a sign-in: the token's auth_time (when you signed in with Google) is new.
    Tokens refreshed later keep the same auth_time, so one sign-in counts once.
  - last active: last_seen_at, rewritten at most every SEEN_EVERY, not on every request.
"""
import secrets
from datetime import timedelta
from typing import Optional

from fastapi import Depends, HTTPException, Request

from . import clock
from .db import STORAGE, get_store
from .models import LOCAL_USER, User
from .store import Store


def get_claims(request: Request) -> Optional[dict]:
    """The verified token's claims on AWS; None locally. Tests replace this function."""
    event = request.scope.get("aws.event") or {}
    return (((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt") or {}).get("claims")


SEEN_EVERY = timedelta(minutes=5)


def _auth_time(claims: dict) -> Optional[int]:
    try:  # API Gateway passes claims as strings; tests may pass numbers
        return int(claims.get("auth_time"))
    except (TypeError, ValueError):
        return None


def new_feed_token() -> str:
    return secrets.token_urlsafe(30)  # 40 characters, 240 random bits


def current_user(claims: Optional[dict] = Depends(get_claims), store: Store = Depends(get_store)) -> User:
    if STORAGE == "dynamodb" or claims is not None:
        if not claims or not claims.get("sub"):
            raise HTTPException(401, "Sign in required")
        user_id, email = claims["sub"], claims.get("email")
    else:
        user_id, email = LOCAL_USER, None

    now = clock.utc_now()
    user = store.get_user(user_id)
    if user is None:  # first visit: create the record and this user's calendar secret
        user = User(id=user_id, email=email, feed_token=new_feed_token(), created_at=now)
        store.save_user(user)
    elif email and user.email != email:  # email changed in Cognito
        user.email = email
        store.save_user(user)

    auth_time = _auth_time(claims or {})
    if auth_time and auth_time != user.last_auth_time:
        count = (user.sign_in_count or 0) + 1  # before the write: SQLite may update this same object
        if store.record_sign_in(user_id, now, auth_time):
            user.last_auth_time, user.last_sign_in_at, user.sign_in_count = auth_time, now, count
    if user.last_seen_at is None or now - clock.as_utc(user.last_seen_at) >= SEEN_EVERY:
        store.touch_user(user_id, now)
        user.last_seen_at = now
    store.commit()
    return user
