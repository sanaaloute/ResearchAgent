"""Authentication routes: password auth, refresh rotation, invites, OAuth."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone
from typing import Any

import httpx
import structlog
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.httpx_client import AsyncOAuth2Client
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeSerializer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.audit import record_audit
from app.db.session import get_db
from app.deps import get_current_user
from app.models.credentials import Invitation, RefreshToken
from app.models.organization import Membership
from app.models.user import User
from app.rate_limit import limiter
from app.routers.orgs import bootstrap_organization, ensure_seat_available
from app.schemas.auth import (
    AcceptInviteRequest,
    AuthResponse,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    TokenPair,
    UserOut,
)
from app.security import passwords
from app.security.jwt import TokenError, create_access_token, create_refresh_token, decode_token, hash_token
from app.security.revocation import revoke_token

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["auth"])

_UNAUTHORIZED = status.HTTP_401_UNAUTHORIZED


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _as_aware(value: datetime) -> datetime:
    """Normalize a DB timestamp (sqlite returns naive) to aware UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def _login_limit() -> str:
    return f"{get_settings().rate_limit_per_minute}/minute"


async def _issue_tokens(db: AsyncSession, user: User) -> TokenPair:
    """Create an access token and persist a new (rotating) refresh token."""
    settings = get_settings()
    access = create_access_token(user.id)
    refresh, token_hash, expires_at = create_refresh_token(user.id)
    db.add(RefreshToken(user_id=user.id, token_hash=token_hash, expires_at=expires_at))
    await db.flush()
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.jwt_access_ttl_seconds,
    )


def _auth_response(user: User, tokens: TokenPair) -> AuthResponse:
    return AuthResponse(user=UserOut.model_validate(user), tokens=tokens)


# --- Password auth -----------------------------------------------------------


@router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new account (optionally creating an organization)",
)
@limiter.limit(_login_limit)
async def register(
    request: Request,
    payload: RegisterRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    email = payload.email.lower()
    if await db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="email already registered")
    user = User(
        email=email,
        full_name=payload.full_name,
        hashed_password=passwords.hash_password(payload.password),
    )
    db.add(user)
    await db.flush()

    org_id: str | None = None
    if payload.organization_name:
        org = await bootstrap_organization(db, name=payload.organization_name, owner=user)
        org_id = org.id

    tokens = await _issue_tokens(db, user)
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="auth.register",
        resource_type="user",
        resource_id=user.id,
        extra={"organization_created": org_id is not None},
        ip=_client_ip(request),
    )
    await db.commit()
    return _auth_response(user, tokens)


@router.post("/login", response_model=AuthResponse, summary="Log in with email and password")
@limiter.limit(_login_limit)
async def login(
    request: Request,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    user = await db.scalar(select(User).where(User.email == payload.email.lower()))
    if (
        user is None
        or user.hashed_password is None
        or not passwords.verify_password(payload.password, user.hashed_password)
    ):
        raise HTTPException(status_code=_UNAUTHORIZED, detail="invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account is deactivated")
    tokens = await _issue_tokens(db, user)
    await record_audit(
        db,
        org_id=None,
        user_id=user.id,
        action="auth.login",
        resource_type="user",
        resource_id=user.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return _auth_response(user, tokens)


@router.post("/refresh", response_model=TokenPair, summary="Rotate a refresh token")
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)) -> TokenPair:
    try:
        decode_token(payload.refresh_token, expected_type="refresh")
    except TokenError as exc:
        raise HTTPException(status_code=_UNAUTHORIZED, detail=str(exc)) from exc
    record = await db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(payload.refresh_token))
    )
    if record is None or record.revoked:
        raise HTTPException(status_code=_UNAUTHORIZED, detail="refresh token is invalid or revoked")
    if _as_aware(record.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=_UNAUTHORIZED, detail="refresh token has expired")
    record.revoked = True
    user = await db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=_UNAUTHORIZED, detail="user not found or inactive")
    tokens = await _issue_tokens(db, user)
    await db.commit()
    return tokens


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Revoke the caller's access and refresh tokens (idempotent)",
)
async def logout(
    payload: LogoutRequest,
    authorization: str | None = Header(default=None),
    db: AsyncSession = Depends(get_db),
) -> Response:
    record = await db.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(payload.refresh_token))
    )
    if record is not None and not record.revoked:
        record.revoked = True
        await db.commit()
    if authorization and authorization.lower().startswith("bearer "):
        try:
            access = decode_token(authorization.split(None, 1)[1], expected_type="access")
        except TokenError:
            access = None
        if access is not None and access.get("jti") and access.get("exp"):
            remaining = int(access["exp"]) - int(datetime.now(timezone.utc).timestamp())
            await revoke_token(access["jti"], remaining)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut, summary="Current user profile")
async def me(user: User = Depends(get_current_user)) -> User:
    return user


# --- Invitations -------------------------------------------------------------


@router.post(
    "/accept-invite",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Accept an organization invitation",
)
async def accept_invite(
    request: Request,
    payload: AcceptInviteRequest,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    invitation = await db.scalar(
        select(Invitation).where(Invitation.token_hash == hash_token(payload.token))
    )
    if invitation is None or invitation.accepted:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid invitation token")
    if _as_aware(invitation.expires_at) < datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invitation has expired")

    user = await db.scalar(select(User).where(User.email == invitation.email))
    if user is None:
        user = User(
            email=invitation.email,
            full_name=payload.full_name,
            hashed_password=passwords.hash_password(payload.password),
        )
        db.add(user)
        await db.flush()
    elif await db.get(Membership, {"user_id": user.id, "org_id": invitation.org_id}) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="already a member")

    await ensure_seat_available(db, invitation.org_id)
    db.add(Membership(user_id=user.id, org_id=invitation.org_id, role=invitation.role))
    invitation.accepted = True
    tokens = await _issue_tokens(db, user)
    await record_audit(
        db,
        org_id=invitation.org_id,
        user_id=user.id,
        action="auth.accept_invite",
        resource_type="invitation",
        resource_id=invitation.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return _auth_response(user, tokens)


# --- OAuth (Google / GitHub authorization-code flow) --------------------------


class _ProviderConfig:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        authorize_url: str,
        token_url: str,
        scope: str,
    ) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.authorize_url = authorize_url
        self.token_url = token_url
        self.scope = scope


def _state_signer() -> URLSafeSerializer:
    return URLSafeSerializer(get_settings().jwt_secret, salt="oauth-state")


def _provider_config(provider: str) -> _ProviderConfig:
    settings = get_settings()
    if provider == "google":
        client_id, client_secret = settings.oauth_google_client_id, settings.oauth_google_client_secret
        config = _ProviderConfig(
            client_id=client_id,
            client_secret=client_secret,
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",
            scope="openid email profile",
        )
    elif provider == "github":
        client_id, client_secret = settings.oauth_github_client_id, settings.oauth_github_client_secret
        config = _ProviderConfig(
            client_id=client_id,
            client_secret=client_secret,
            authorize_url="https://github.com/login/oauth/authorize",
            token_url="https://github.com/login/oauth/access_token",
            scope="read:user user:email",
        )
    else:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="unknown OAuth provider")
    if not config.client_id:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail=f"OAuth provider {provider!r} is not configured",
        )
    return config


def _oauth_client(provider: str, config: _ProviderConfig) -> AsyncOAuth2Client:
    redirect_uri = f"{get_settings().oauth_redirect_base}/{provider}/callback"
    return AsyncOAuth2Client(
        client_id=config.client_id,
        client_secret=config.client_secret,
        redirect_uri=redirect_uri,
        scope=config.scope,
    )


@router.get("/oauth/{provider}", summary="Start the OAuth authorization-code flow")
async def oauth_login(provider: str) -> RedirectResponse:
    config = _provider_config(provider)
    state = _state_signer().dumps({"p": provider, "n": secrets.token_urlsafe(8)})
    client = _oauth_client(provider, config)
    url, _ = client.create_authorization_url(config.authorize_url, state=state)
    return RedirectResponse(url, status_code=status.HTTP_302_FOUND)


async def _fetch_oauth_identity(
    client: AsyncOAuth2Client, provider: str
) -> tuple[str, str | None, str]:
    """Return ``(sub, email, display_name)`` from the provider's userinfo API."""
    if provider == "google":
        resp = await client.get("https://openidconnect.googleapis.com/v1/userinfo")
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return str(data["sub"]), data.get("email"), data.get("name") or ""
    # github
    resp = await client.get("https://api.github.com/user")
    resp.raise_for_status()
    data = resp.json()
    email = data.get("email")
    if not email:
        emails_resp = await client.get("https://api.github.com/user/emails")
        emails_resp.raise_for_status()
        for entry in emails_resp.json():
            if entry.get("primary") and entry.get("verified"):
                email = entry["email"]
                break
    return str(data["id"]), email, data.get("name") or data.get("login") or ""


@router.get(
    "/oauth/{provider}/callback",
    response_model=AuthResponse,
    summary="OAuth redirect callback: exchange the code and log in",
)
async def oauth_callback(
    provider: str,
    request: Request,
    code: str,
    state: str,
    db: AsyncSession = Depends(get_db),
) -> AuthResponse:
    config = _provider_config(provider)
    try:
        state_data = _state_signer().loads(state)
    except BadSignature as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="invalid OAuth state") from exc
    if state_data.get("p") != provider:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="OAuth state mismatch")

    client = _oauth_client(provider, config)
    try:
        await client.fetch_token(config.token_url, code=code)
        sub, email, display_name = await _fetch_oauth_identity(client, provider)
    except (OAuthError, httpx.HTTPError, KeyError) as exc:
        logger.warning("oauth_exchange_failed", provider=provider, error=str(exc))
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"OAuth exchange with {provider!r} failed",
        ) from exc

    # Create or link the account: by oauth identity first, then by email.
    user = await db.scalar(
        select(User).where(User.oauth_provider == provider, User.oauth_sub == sub)
    )
    if user is None and email:
        user = await db.scalar(select(User).where(User.email == email.lower()))
        if user is not None:
            user.oauth_provider = provider
            user.oauth_sub = sub
    if user is None:
        if not email:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="OAuth provider did not return an email address",
            )
        user = User(
            email=email.lower(),
            full_name=display_name or email.split("@", 1)[0],
            oauth_provider=provider,
            oauth_sub=sub,
        )
        db.add(user)
        await db.flush()
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="account is deactivated")

    tokens = await _issue_tokens(db, user)
    await record_audit(
        db,
        org_id=None,
        user_id=user.id,
        action="auth.oauth_login",
        resource_type="user",
        resource_id=user.id,
        extra={"provider": provider},
        ip=_client_ip(request),
    )
    await db.commit()
    return _auth_response(user, tokens)
