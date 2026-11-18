"""The pre sign-up trigger: invited Google logins get linked to their account,
everyone else is turned away."""
import pytest

from app import cognito_triggers as ct


class FakeCognito:
    def __init__(self, users):
        self.users, self.linked = users, []

    def list_users(self, UserPoolId, Filter, Limit):
        email = Filter.split('"')[1]
        return {"Users": [u for u in self.users if u["email"] == email]}

    def admin_link_provider_for_user(self, **kw):
        self.linked.append(kw)


def google_event(email, sub="104355551234567890123"):
    return {"triggerSource": "PreSignUp_ExternalProvider", "userPoolId": "us-east-1_pool",
            "userName": f"Google_{sub}", "request": {"userAttributes": {"email": email}}, "response": {}}


@pytest.fixture
def cognito(monkeypatch):
    fake = FakeCognito([
        {"Username": "4f1c-native-me", "UserStatus": "CONFIRMED", "email": "me@gmail.com"},
        {"Username": "Google_999", "UserStatus": "EXTERNAL_PROVIDER", "email": "stranger@gmail.com"},
    ])
    monkeypatch.setattr(ct, "_idp", fake)
    return fake


def test_invited_google_login_is_linked_to_existing_account(cognito):
    event = google_event("Me@Gmail.com ")  # case and spaces don't matter
    assert ct.pre_sign_up(event) is event
    (link,) = cognito.linked
    assert link["DestinationUser"] == {"ProviderName": "Cognito", "ProviderAttributeValue": "4f1c-native-me"}
    assert link["SourceUser"] == {"ProviderName": "Google", "ProviderAttributeName": "Cognito_Subject",
                                  "ProviderAttributeValue": "104355551234567890123"}


def test_uninvited_google_login_is_refused(cognito):
    with pytest.raises(ct.NotInvited, match="stranger@gmail.com hasn't been invited"):
        ct.pre_sign_up(google_event("stranger@gmail.com"))  # only an existing Google user, no invite
    with pytest.raises(ct.NotInvited):
        ct.pre_sign_up(google_event(""))
    assert cognito.linked == []


def test_creating_an_invite_passes_through(cognito):
    event = {"triggerSource": "PreSignUp_AdminCreateUser", "userPoolId": "p", "userName": "x",
             "request": {"userAttributes": {"email": "new@gmail.com"}}, "response": {}}
    assert ct.pre_sign_up(event) is event and cognito.linked == []
