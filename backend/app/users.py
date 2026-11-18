"""Who is making this request?

On AWS: API Gateway has already checked the Cognito token (signature, expiry,
issuer, client) before Lambda runs, and it passes the token's contents ("claims")
along in the event. Mangum puts that event in request.scope["aws.event"]. We take
the user id ("sub", Cognito's permanent id for the account) and email from there.
Nothing here re-checks the token, because a request without a valid one never
reaches this code.

On your Mac: there's no login, so everyone is the single user "local".
"""
import secrets
from typing import Optional

from fastapi import Depends, HTTPException, Request

from .db import STORAGE, get_store
from .models import LOCAL_USER, User
from .store import Store


def get_claims(request: Request) -> Optional[dict]:
    """The verified token's claims on AWS; None locally. Tests replace this function."""
    event = request.scope.get("aws.event") or {}
    return (((event.get("requestContext") or {}).get("authorizer") or {}).get("jwt") or {}).get("claims")


def new_feed_token() -> str:
    return secrets.token_urlsafe(30)  # 40 characters, 240 random bits


def current_user(claims: Optional[dict] = Depends(get_claims), store: Store = Depends(get_store)) -> User:
    if STORAGE == "dynamodb" or claims is not None:
        if not claims or not claims.get("sub"):
            raise HTTPException(401, "Sign in required")
        user_id, email = claims["sub"], claims.get("email")
    else:
        user_id, email = LOCAL_USER, None

    user = store.get_user(user_id)
    if user is None:  # first visit: create the record and this user's calendar secret
        user = User(id=user_id, email=email, feed_token=new_feed_token())
        store.save_user(user)
        store.commit()
    elif email and user.email != email:  # email changed in Cognito
        user.email = email
        store.save_user(user)
        store.commit()
    return user
