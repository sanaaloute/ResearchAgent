"""Enterprise SAML SSO routes: SP-initiated login, ACS, and SP metadata.

Mounted under ``/auth`` (see ``app.main.ROUTERS``). The ``python3-saml``
package is an optional dependency — when it (or its native xmlsec binding) is
missing, every endpoint answers 503 with a clear message instead of crashing.
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.db.session import get_db
from app.models.organization import Membership, Organization
from app.models.saml import SamlConfig
from app.models.user import User
from app.routers.auth import _auth_response, _client_ip, _issue_tokens
from app.schemas.auth import AuthResponse
from app.services import saml_service

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["auth"])


async def _active_config(db: AsyncSession, org_slug: str) -> SamlConfig:
    """Resolve the org's active SAML config by slug or raise 404."""
    org = await db.scalar(select(Organization).where(Organization.slug == org_slug))
    if org is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="organization not found")
    config = await db.scalar(select(SamlConfig).where(SamlConfig.org_id == org.id))
    if config is None or not config.is_active:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="SAML SSO is not configured for this organization",
        )
    return config


def _unavailable(exc: saml_service.SamlNotAvailable) -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


@router.get("/saml/{org_slug}/login", summary="Start SP-initiated SAML login (302 to IdP)")
async def saml_login(
    org_slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> RedirectResponse:
    config = await _active_config(db, org_slug)
    try:
        auth = await saml_service.build_auth(config, request)
    except saml_service.SamlNotAvailable as exc:
        raise _unavailable(exc) from exc
    return RedirectResponse(auth.login(), status_code=status.HTTP_302_FOUND)


@router.get(
    "/saml/{org_slug}/metadata",
    summary="Service-provider metadata XML",
    response_class=Response,
)
async def saml_metadata(
    org_slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> Response:
    config = await _active_config(db, org_slug)
    try:
        metadata = saml_service.sp_metadata(config, request)
    except saml_service.SamlNotAvailable as exc:
        raise _unavailable(exc) from exc
    except saml_service.SamlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(content=metadata, media_type="application/samlmetadata+xml")


@router.post(
    "/saml/{org_slug}/acs",
    response_model=AuthResponse,
    summary="Assertion Consumer Service: complete the SAML login",
)
async def saml_acs(
    org_slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    config = await _active_config(db, org_slug)
    try:
        auth = await saml_service.build_auth(config, request)
        auth.process_response()
        errors = auth.get_errors()
    except saml_service.SamlNotAvailable as exc:
        raise _unavailable(exc) from exc
    except saml_service.SamlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if errors or not auth.is_authenticated():
        logger.warning("saml_acs_rejected", org_slug=org_slug, errors=errors)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="SAML response validation failed",
        )
    try:
        name_id, email, full_name = saml_service.extract_identity(auth)
    except saml_service.SamlError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    provider = f"saml:{org_slug}"
    email = email.lower()
    # Create or link the account: by SAML identity first, then by email.
    user = await db.scalar(
        select(User).where(User.oauth_provider == provider, User.oauth_sub == name_id)
    )
    if user is None:
        user = await db.scalar(select(User).where(User.email == email))
        if user is not None:
            user.oauth_provider = provider
            user.oauth_sub = name_id
    if user is None:
        user = User(
            email=email,
            full_name=full_name,
            oauth_provider=provider,
            oauth_sub=name_id,
        )
        db.add(user)
        await db.flush()
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account is deactivated")

    # Ensure org membership: first SAML user in an empty org becomes admin,
    # everyone else gets the configured default role.
    membership = await db.get(Membership, {"user_id": user.id, "org_id": config.org_id})
    if membership is None:
        member_count = int(
            await db.scalar(
                select(func.count())
                .select_from(Membership)
                .where(Membership.org_id == config.org_id)
            )
            or 0
        )
        role = "admin" if member_count == 0 else config.default_role
        db.add(Membership(user_id=user.id, org_id=config.org_id, role=role))
        await db.flush()

    tokens = await _issue_tokens(db, user)
    await record_audit(
        db,
        org_id=config.org_id,
        user_id=user.id,
        action="auth.saml_login",
        resource_type="user",
        resource_id=user.id,
        extra={"org_slug": org_slug},
        ip=_client_ip(request),
    )
    await db.commit()
    return _auth_response(user, tokens)
