"""Cognito "pre sign-up" trigger: who may sign in with Google, and as which account.

Cognito calls this Lambda the first time a Google account signs in, before it
creates a user for it. Two jobs:

1. Invite-only. Inviting someone (scripts/aws-add-user.sh) creates a Cognito
   account for their email, with no password. If no such account exists, the
   Google sign-in is refused here and the person sees our message.

2. Link instead of duplicate. Without this, Cognito would create a second, separate
   user for the Google login, with a new id, so the person would start from zero.
   AdminLinkProviderForUser attaches the Google identity to the invited account, so
   every Google sign-in from then on *is* that account: same id ("sub"), same progress.

Known Cognito behaviour: on the very first Google sign-in, right after linking,
Cognito reports "Already found an entry for username" once. auth.js notices that
and simply signs in again, which then works.

Kept free of FastAPI and the database so it starts fast.
"""
import boto3

_idp = None


def _cognito():
    global _idp
    if _idp is None:
        _idp = boto3.client("cognito-idp")
    return _idp


class NotInvited(Exception):
    pass


def find_invited_user(pool_id: str, email: str):
    """The invited (password-less) account for this email, or None."""
    users = _cognito().list_users(UserPoolId=pool_id, Filter=f'email = "{email}"', Limit=10)["Users"]
    # an "EXTERNAL_PROVIDER" user is a Google login that already exists, not an invite
    native = [u for u in users if u.get("UserStatus") != "EXTERNAL_PROVIDER"]
    return native[0] if native else None


def pre_sign_up(event, context=None):
    if event.get("triggerSource") != "PreSignUp_ExternalProvider":
        return event  # creating an invited account (AdminCreateUser) needs no checks

    pool_id = event["userPoolId"]
    email = (event["request"]["userAttributes"].get("email") or "").strip().lower()
    provider, _, provider_user_id = event["userName"].partition("_")  # "Google_1043..." -> Google, 1043...

    invited = find_invited_user(pool_id, email) if email else None
    if not invited:
        # Cognito shows this text to the person (prefixed with "PreSignUp failed with error")
        raise NotInvited(f"{email or 'This account'} hasn't been invited to LeetCode Reps. "
                         "Ask the owner to invite this email, or sign in with a different Google account.")

    _cognito().admin_link_provider_for_user(
        UserPoolId=pool_id,
        DestinationUser={"ProviderName": "Cognito", "ProviderAttributeValue": invited["Username"]},
        SourceUser={"ProviderName": provider, "ProviderAttributeName": "Cognito_Subject",
                    "ProviderAttributeValue": provider_user_id},
    )
    return event
