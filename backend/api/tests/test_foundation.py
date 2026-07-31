"""Foundation tests: security primitives, permissions, and quota logic."""
from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.permissions import (
    has_org_role,
    has_workspace_role,
    org_role_can,
    workspace_role_can,
)
from app.core.usage import QuotaExceeded, check_quota, current_period, record_usage
from app.db.base import Base
from app.db.seed import seed_plans
from app.models.billing import Plan, Subscription
from app.models.organization import Organization
from app.security import api_keys, jwt, passwords


# --- Passwords ---------------------------------------------------------------


def test_password_hash_roundtrip() -> None:
    hashed = passwords.hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert passwords.verify_password("correct horse battery staple", hashed)
    assert not passwords.verify_password("wrong", hashed)


# --- JWT ---------------------------------------------------------------------


def test_jwt_access_roundtrip() -> None:
    token = jwt.create_access_token("user-123")
    payload = jwt.decode_token(token, expected_type="access")
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"


def test_jwt_refresh_roundtrip_and_hash() -> None:
    token, token_hash, expires_at = jwt.create_refresh_token("user-123")
    payload = jwt.decode_token(token, expected_type="refresh")
    assert payload["sub"] == "user-123"
    assert token_hash == jwt.hash_token(token)
    assert token_hash != token
    assert expires_at.tzinfo is not None


def test_jwt_rejects_wrong_type_and_garbage() -> None:
    access = jwt.create_access_token("user-123")
    with pytest.raises(jwt.TokenError):
        jwt.decode_token(access, expected_type="refresh")
    with pytest.raises(jwt.TokenError):
        jwt.decode_token("not-a-jwt")


# --- API keys ----------------------------------------------------------------


def test_api_key_generation_and_verify() -> None:
    key, prefix, hashed = api_keys.generate_api_key()
    assert key.startswith("drk_")
    assert prefix == key[: len(prefix)]
    assert hashed == api_keys.hash_api_key(key)
    assert api_keys.verify_api_key(key, hashed)
    assert not api_keys.verify_api_key(key + "x", hashed)


# --- Permissions -------------------------------------------------------------


def test_role_rank_helpers() -> None:
    assert has_org_role("admin", "member")
    assert not has_org_role("member", "admin")
    assert has_org_role("owner", "owner")
    assert has_workspace_role("editor", "viewer")
    assert not has_workspace_role("viewer", "editor")


def test_permission_matrix() -> None:
    assert org_role_can("manage_billing", "owner")
    assert not org_role_can("manage_billing", "admin")
    assert org_role_can("view_reports", "viewer")
    assert not org_role_can("run_research", "viewer")
    assert not org_role_can("admin_panel", "owner")
    assert org_role_can("admin_panel", "viewer", is_superadmin=True)
    assert workspace_role_can("upload_documents", "editor")
    assert not workspace_role_can("upload_documents", "viewer")
    with pytest.raises(KeyError):
        org_role_can("nonexistent_permission", "owner")


# --- Quota logic (sqlite) ----------------------------------------------------


@pytest_asyncio.fixture
async def db_session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path}/quota_test.db")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _make_org_with_plan(
    db: AsyncSession, *, document_quota: int | None
) -> Organization:
    plan = Plan(
        name=f"TestPlan-{document_quota}",
        price_monthly_cents=0,
        quotas={
            "documents": document_quota,
            "storage_mb": 100,
            "research_runs_monthly": 5,
            "tokens_monthly": 1000,
            "seats": 2,
        },
        is_active=True,
    )
    org = Organization(name="Test Org", slug=f"test-org-{document_quota}")
    db.add_all([plan, org])
    await db.flush()
    db.add(Subscription(org_id=org.id, plan_id=plan.id, status="active"))
    await db.flush()
    return org


@pytest.mark.asyncio
async def test_seed_plans_idempotent(db_session: AsyncSession) -> None:
    created = await seed_plans(db_session)
    assert {p.name for p in created} == {"Basic", "Standard", "Professional"}
    again = await seed_plans(db_session)
    assert again == []


@pytest.mark.asyncio
async def test_quota_enforcement(db_session: AsyncSession) -> None:
    org = await _make_org_with_plan(db_session, document_quota=3)

    await record_usage(db_session, org_id=org.id, user_id=None, kind="documents", amount=2)
    await check_quota(db_session, org.id, "documents")  # 2 + 1 <= 3, OK

    await record_usage(db_session, org_id=org.id, user_id=None, kind="documents", amount=1)
    with pytest.raises(QuotaExceeded) as excinfo:
        await check_quota(db_session, org.id, "documents")  # 3 + 1 > 3
    assert excinfo.value.kind == "documents"
    assert excinfo.value.used == 3
    assert excinfo.value.limit == 3


@pytest.mark.asyncio
async def test_quota_unlimited_and_unmetered_period(db_session: AsyncSession) -> None:
    org = await _make_org_with_plan(db_session, document_quota=None)
    await record_usage(db_session, org_id=org.id, user_id=None, kind="documents", amount=10_000)
    await check_quota(db_session, org.id, "documents")  # None quota == unlimited

    # Usage recorded in another period does not count towards the current one.
    other = await _make_org_with_plan(db_session, document_quota=1)
    record = await record_usage(
        db_session, org_id=other.id, user_id=None, kind="documents", amount=5
    )
    record.period = "1999-01"
    await db_session.flush()
    await check_quota(db_session, other.id, "documents")
    assert len(current_period()) == 7
