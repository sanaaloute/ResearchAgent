"""SAML SSO tests: config CRUD RBAC, login redirect, ACS provisioning, 503."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.organization import Membership, Organization
from app.models.saml import SamlConfig
from app.models.user import User
from app.services import saml_service
from conftest import bearer

IDP_PAYLOAD = {
    "idp_entity_id": "https://idp.example.com/entity",
    "idp_sso_url": "https://idp.example.com/sso",
    "idp_slo_url": "https://idp.example.com/slo",
    "idp_x509_cert": "MIICertFakeBase64==",
    "default_role": "member",
    "is_active": True,
}


class FakeSamlAuth:
    """Stand-in for OneLogin_Saml2_Auth (init args captured for assertions)."""

    instances: list["FakeSamlAuth"] = []
    authenticated = True
    errors: list[str] = []

    def __init__(self, request_data, settings):
        self.request_data = request_data
        self.settings = settings
        FakeSamlAuth.instances.append(self)

    def login(self):
        return "https://idp.example.com/sso?SAMLRequest=fake"

    def process_response(self):
        return None

    def get_errors(self):
        return list(FakeSamlAuth.errors)

    def is_authenticated(self):
        return FakeSamlAuth.authenticated

    def get_nameid(self):
        return "saml-user@corp.example.com"

    def get_attributes(self):
        return {
            "email": ["saml-user@corp.example.com"],
            "displayName": ["Saml User"],
        }


@pytest.fixture(autouse=True)
def _reset_fake():
    FakeSamlAuth.instances = []
    FakeSamlAuth.authenticated = True
    FakeSamlAuth.errors = []
    yield


@pytest.fixture
def saml_installed(monkeypatch):
    """Simulate python3-saml being importable."""
    monkeypatch.setattr(saml_service, "import_saml_auth", lambda: FakeSamlAuth)
    return FakeSamlAuth


async def _org(client, tokens) -> dict:
    return (await client.get("/api/v1/orgs", headers=bearer(tokens))).json()["items"][0]


# --- Config CRUD (owner-only) -------------------------------------------------


async def test_saml_config_put_and_get(client, user_factory):
    owner = await user_factory("saml-owner@example.com", organization_name="Saml Org")
    headers = bearer(owner["tokens"])
    org = await _org(client, owner["tokens"])

    resp = await client.put(f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=headers)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["idp_entity_id"] == IDP_PAYLOAD["idp_entity_id"]
    assert body["default_role"] == "member"
    assert body["is_active"] is True
    # SP URLs are derived from the request base URL when not supplied.
    assert body["sp_acs_url"].endswith(f"/api/v1/auth/saml/{org['slug']}/acs")
    assert org["slug"] in body["sp_entity_id"]

    resp = await client.get(f"/api/v1/orgs/{org['id']}/saml", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == body["id"]

    # PUT is an upsert: updating keeps a single row with the same id.
    update = {**IDP_PAYLOAD, "idp_sso_url": "https://idp.example.com/sso-v2", "is_active": False}
    resp = await client.put(f"/api/v1/orgs/{org['id']}/saml", json=update, headers=headers)
    assert resp.status_code == 200
    assert resp.json()["id"] == body["id"]
    assert resp.json()["idp_sso_url"] == "https://idp.example.com/sso-v2"
    assert resp.json()["is_active"] is False


async def test_saml_config_get_404_when_missing(client, user_factory):
    owner = await user_factory("saml-404@example.com", organization_name="No Saml Org")
    org = await _org(client, owner["tokens"])
    resp = await client.get(f"/api/v1/orgs/{org['id']}/saml", headers=bearer(owner["tokens"]))
    assert resp.status_code == 404


async def test_saml_config_rbac(client, user_factory):
    owner = await user_factory("saml-rbac@example.com", organization_name="RBAC Saml Org")
    headers = bearer(owner["tokens"])
    org = await _org(client, owner["tokens"])

    member = await user_factory("saml-rbac-member@example.com")
    # Basic plan has 1 seat; upgrade so the member can join.
    plans = (await client.get("/api/v1/billing/plans", headers=headers)).json()
    standard = next(p for p in plans if p["name"] == "Standard")
    await client.post(
        "/api/v1/billing/subscription", json={"plan_id": standard["id"]}, headers=headers
    )
    await client.post(
        f"/api/v1/orgs/{org['id']}/members",
        json={"user_email": "saml-rbac-member@example.com", "role": "admin"},
        headers=headers,
    )
    member_headers = bearer(member["tokens"])
    resp = await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=member_headers
    )
    assert resp.status_code == 403  # owner-only, even for org admins
    resp = await client.get(f"/api/v1/orgs/{org['id']}/saml", headers=member_headers)
    assert resp.status_code == 403
    # Unauthenticated
    assert (await client.put(f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD)).status_code == 401


# --- Login redirect ------------------------------------------------------------


async def test_saml_login_redirects_to_idp(client, user_factory, saml_installed):
    owner = await user_factory("saml-login@example.com", organization_name="Login Org")
    org = await _org(client, owner["tokens"])
    await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=bearer(owner["tokens"])
    )

    resp = await client.get(f"/api/v1/auth/saml/{org['slug']}/login", follow_redirects=False)
    assert resp.status_code == 302
    assert resp.headers["location"].startswith("https://idp.example.com/sso")
    # The fake auth received our SP/IdP settings.
    auth = FakeSamlAuth.instances[0]
    assert auth.settings["idp"]["entityId"] == IDP_PAYLOAD["idp_entity_id"]
    assert auth.settings["sp"]["assertionConsumerService"]["url"].endswith(
        f"/api/v1/auth/saml/{org['slug']}/acs"
    )


async def test_saml_login_404_unknown_slug(client, saml_installed):
    resp = await client.get("/api/v1/auth/saml/no-such-org/login", follow_redirects=False)
    assert resp.status_code == 404


async def test_saml_login_503_when_python3_saml_missing(client, user_factory, monkeypatch):
    def _raise():
        raise saml_service.SamlNotAvailable("python3-saml is not installed")

    monkeypatch.setattr(saml_service, "import_saml_auth", _raise)
    owner = await user_factory("saml-503@example.com", organization_name="503 Org")
    org = await _org(client, owner["tokens"])
    await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=bearer(owner["tokens"])
    )
    resp = await client.get(f"/api/v1/auth/saml/{org['slug']}/login", follow_redirects=False)
    assert resp.status_code == 503
    assert "python3-saml" in resp.json()["detail"]


# --- ACS -----------------------------------------------------------------------


async def test_saml_acs_creates_user_membership_and_tokens(
    client, db_session, user_factory, saml_installed
):
    owner = await user_factory("saml-acs-owner@example.com", organization_name="ACS Org")
    org = await _org(client, owner["tokens"])
    await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=bearer(owner["tokens"])
    )

    resp = await client.post(
        f"/api/v1/auth/saml/{org['slug']}/acs", data={"SAMLResponse": "fake"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["user"]["email"] == "saml-user@corp.example.com"
    assert body["user"]["full_name"] == "Saml User"
    assert body["tokens"]["access_token"]
    assert body["tokens"]["refresh_token"]

    user = await db_session.scalar(select(User).where(User.email == "saml-user@corp.example.com"))
    assert user.oauth_provider == f"saml:{org['slug']}"
    assert user.oauth_sub == "saml-user@corp.example.com"
    membership = await db_session.get(Membership, {"user_id": user.id, "org_id": org["id"]})
    assert membership is not None
    assert membership.role == "member"  # configured default role (owner already exists)

    # Second login links the same account instead of duplicating it.
    resp = await client.post(
        f"/api/v1/auth/saml/{org['slug']}/acs", data={"SAMLResponse": "fake"}
    )
    assert resp.status_code == 200
    assert resp.json()["user"]["id"] == body["user"]["id"]


async def test_saml_acs_first_user_in_empty_org_becomes_admin(
    client, db_session, saml_installed
):
    # An org with no members at all (created directly, bypassing bootstrap).
    org = Organization(name="Empty Org", slug="empty-org")
    db_session.add(org)
    await db_session.flush()
    db_session.add(
        SamlConfig(
            org_id=org.id,
            idp_entity_id=IDP_PAYLOAD["idp_entity_id"],
            idp_sso_url=IDP_PAYLOAD["idp_sso_url"],
            idp_x509_cert=IDP_PAYLOAD["idp_x509_cert"],
            sp_entity_id="http://test/api/v1/auth/saml/empty-org/metadata",
            sp_acs_url="http://test/api/v1/auth/saml/empty-org/acs",
            default_role="viewer",
            is_active=True,
        )
    )
    await db_session.commit()

    resp = await client.post("/api/v1/auth/saml/empty-org/acs", data={"SAMLResponse": "fake"})
    assert resp.status_code == 200, resp.text
    user = await db_session.scalar(select(User).where(User.email == "saml-user@corp.example.com"))
    membership = await db_session.get(Membership, {"user_id": user.id, "org_id": org.id})
    assert membership.role == "admin"


async def test_saml_acs_401_on_invalid_response(client, user_factory, saml_installed):
    FakeSamlAuth.authenticated = False
    FakeSamlAuth.errors = ["invalid_response"]
    owner = await user_factory("saml-bad@example.com", organization_name="Bad Org")
    org = await _org(client, owner["tokens"])
    await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=bearer(owner["tokens"])
    )
    resp = await client.post(
        f"/api/v1/auth/saml/{org['slug']}/acs", data={"SAMLResponse": "fake"}
    )
    assert resp.status_code == 401


async def test_saml_acs_503_when_python3_saml_missing(client, user_factory, monkeypatch):
    def _raise():
        raise saml_service.SamlNotAvailable("python3-saml is not installed")

    monkeypatch.setattr(saml_service, "import_saml_auth", _raise)
    owner = await user_factory("saml-acs503@example.com", organization_name="ACS503 Org")
    org = await _org(client, owner["tokens"])
    await client.put(
        f"/api/v1/orgs/{org['id']}/saml", json=IDP_PAYLOAD, headers=bearer(owner["tokens"])
    )
    resp = await client.post(
        f"/api/v1/auth/saml/{org['slug']}/acs", data={"SAMLResponse": "fake"}
    )
    assert resp.status_code == 503
