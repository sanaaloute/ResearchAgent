"""Organization routes: org CRUD, members, teams, and invitations."""
from __future__ import annotations

import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.usage import QuotaExceeded, get_org_plan, lock_org_subscription, record_usage
from app.db.session import get_db
from app.deps import OrgContext, get_current_user, require_org_role
from app.models.billing import Plan, Subscription
from app.models.credentials import Invitation
from app.models.organization import Membership, Organization, Team, TeamMember
from app.models.saml import SamlConfig
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.common import Page, PageParams
from app.schemas.saml import SamlConfigOut, SamlConfigUpsert
from app.schemas.orgs import (
    InvitationCreate,
    InvitationOut,
    MemberAddRequest,
    MemberOut,
    MemberRoleUpdate,
    OrgCreate,
    OrgOut,
    OrgUpdate,
    TeamCreate,
    TeamMemberAdd,
    TeamMemberOut,
    TeamOut,
    TeamUpdate,
)
from app.security.jwt import hash_token

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["organizations"])

_CONFLICT = status.HTTP_409_CONFLICT
_INVITE_TTL_DAYS = 7


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return base or "org"


async def _unique_slug(db: AsyncSession, base: str) -> str:
    candidate = base
    while await db.scalar(select(Organization.id).where(Organization.slug == candidate)):
        candidate = f"{base}-{uuid.uuid4().hex[:6]}"
    return candidate


async def ensure_seat_available(db: AsyncSession, org_id: str) -> None:
    """Enforce the plan's ``seats`` quota against the live membership count."""
    await lock_org_subscription(db, org_id)
    plan = await get_org_plan(db, org_id)
    if plan is None:
        return
    limit = plan.quotas.get("seats")
    if limit is None:
        return
    used = await db.scalar(
        select(func.count()).select_from(Membership).where(Membership.org_id == org_id)
    )
    if int(used or 0) + 1 > int(limit):
        raise QuotaExceeded(org_id, "seats", int(used or 0), int(limit))


async def bootstrap_organization(
    db: AsyncSession, *, name: str, owner: User, slug: str | None = None
) -> Organization:
    """Create an org with its owner membership, a default workspace and a
    Basic-plan subscription (when the seed plan exists). Flushes only."""
    org = Organization(name=name, slug=await _unique_slug(db, slug or _slugify(name)))
    db.add(org)
    await db.flush()

    basic_plan = await db.scalar(select(Plan).where(Plan.name == "Basic"))
    if basic_plan is not None:
        now = datetime.now(timezone.utc)
        db.add(
            Subscription(
                org_id=org.id,
                plan_id=basic_plan.id,
                status="active",
                current_period_start=now,
                current_period_end=now + timedelta(days=30),
            )
        )

    db.add(Membership(user_id=owner.id, org_id=org.id, role="owner"))
    workspace = Workspace(org_id=org.id, name="General", description="Default workspace")
    db.add(workspace)
    await db.flush()
    db.add(WorkspaceMember(workspace_id=workspace.id, user_id=owner.id, role="owner"))
    await record_usage(db, org_id=org.id, user_id=owner.id, kind="seats")
    await db.flush()
    return org


async def _owner_count(db: AsyncSession, org_id: str) -> int:
    return int(
        await db.scalar(
            select(func.count())
            .select_from(Membership)
            .where(Membership.org_id == org_id, Membership.role == "owner")
        )
        or 0
    )


async def _get_team(db: AsyncSession, org_id: str, team_id: str) -> Team:
    team = await db.get(Team, team_id)
    if team is None or team.org_id != org_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="team not found")
    return team


# --- Organizations -----------------------------------------------------------


@router.get("", response_model=Page[OrgOut], summary="List my organizations")
async def list_my_orgs(
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Page[OrgOut]:
    base = (
        select(Organization, Membership.role)
        .join(Membership, Membership.org_id == Organization.id)
        .where(Membership.user_id == user.id)
        .order_by(Organization.created_at)
    )
    total = await db.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.user_id == user.id)
    )
    rows = (await db.execute(base.limit(page.limit).offset(page.offset))).all()
    items = [
        OrgOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            created_at=org.created_at,
            role=role,
        )
        for org, role in rows
    ]
    return Page[OrgOut](items=items, total=int(total or 0))


@router.post("", response_model=OrgOut, status_code=status.HTTP_201_CREATED, summary="Create an organization")
async def create_org(
    payload: OrgCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Organization:
    org = await bootstrap_organization(db, name=payload.name, owner=user, slug=payload.slug)
    await record_audit(
        db,
        org_id=org.id,
        user_id=user.id,
        action="org.create",
        resource_type="organization",
        resource_id=org.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return org


@router.get("/{org_id}", response_model=OrgOut, summary="Get an organization")
async def get_org(ctx: OrgContext = Depends(require_org_role("viewer"))) -> Organization:
    return ctx.organization


@router.patch("/{org_id}", response_model=OrgOut, summary="Update an organization")
async def update_org(
    payload: OrgUpdate,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Organization:
    org = ctx.organization
    if payload.name is not None:
        org.name = payload.name
    await record_audit(
        db,
        org_id=org.id,
        user_id=user.id,
        action="org.update",
        resource_type="organization",
        resource_id=org.id,
        extra={"name": payload.name},
        ip=_client_ip(request),
    )
    await db.commit()
    return org


# --- SAML SSO configuration (owner only) --------------------------------------


@router.get("/{org_id}/saml", response_model=SamlConfigOut, summary="Get the SAML SSO config")
async def get_saml_config(
    org_id: str,
    ctx: OrgContext = Depends(require_org_role("owner")),
    db: AsyncSession = Depends(get_db),
) -> SamlConfig:
    config = await db.scalar(select(SamlConfig).where(SamlConfig.org_id == org_id))
    if config is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="SAML SSO is not configured"
        )
    return config


@router.put("/{org_id}/saml", response_model=SamlConfigOut, summary="Create or update the SAML SSO config")
async def upsert_saml_config(
    org_id: str,
    payload: SamlConfigUpsert,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("owner")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> SamlConfig:
    org = ctx.organization
    base = str(request.base_url).rstrip("/")
    sp_entity_id = payload.sp_entity_id or f"{base}/api/v1/auth/saml/{org.slug}/metadata"
    sp_acs_url = payload.sp_acs_url or f"{base}/api/v1/auth/saml/{org.slug}/acs"

    config = await db.scalar(select(SamlConfig).where(SamlConfig.org_id == org_id))
    if config is None:
        config = SamlConfig(org_id=org_id)
        db.add(config)
    config.idp_entity_id = payload.idp_entity_id
    config.idp_sso_url = payload.idp_sso_url
    config.idp_slo_url = payload.idp_slo_url
    config.idp_x509_cert = payload.idp_x509_cert
    config.sp_entity_id = sp_entity_id
    config.sp_acs_url = sp_acs_url
    config.default_role = payload.default_role
    config.is_active = payload.is_active
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.saml.configure",
        resource_type="saml_config",
        resource_id=config.id,
        extra={"idp_entity_id": payload.idp_entity_id, "is_active": payload.is_active},
        ip=_client_ip(request),
    )
    await db.commit()
    return config


# --- Members -----------------------------------------------------------------


@router.get("/{org_id}/members", response_model=Page[MemberOut], summary="List organization members")
async def list_members(
    org_id: str,
    page: PageParams = Depends(),
    ctx: OrgContext = Depends(require_org_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> Page[MemberOut]:
    total = await db.scalar(
        select(func.count()).select_from(Membership).where(Membership.org_id == org_id)
    )
    rows = (
        await db.execute(
            select(Membership, User)
            .join(User, User.id == Membership.user_id)
            .where(Membership.org_id == org_id)
            .order_by(Membership.created_at)
            .limit(page.limit)
            .offset(page.offset)
        )
    ).all()
    items = [
        MemberOut(
            user_id=member.user_id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=member.role,
            created_at=member.created_at,
        )
        for member, member_user in rows
    ]
    return Page[MemberOut](items=items, total=int(total or 0))


@router.post(
    "/{org_id}/members",
    response_model=MemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member by email",
)
async def add_member(
    org_id: str,
    payload: MemberAddRequest,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> MemberOut:
    target = await db.scalar(select(User).where(User.email == payload.user_email.lower()))
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="user not found")
    existing = await db.get(Membership, {"user_id": target.id, "org_id": org_id})
    if existing is not None:
        raise HTTPException(status_code=_CONFLICT, detail="user is already a member")
    await ensure_seat_available(db, org_id)
    membership = Membership(user_id=target.id, org_id=org_id, role=payload.role)
    db.add(membership)
    await record_usage(db, org_id=org_id, user_id=user.id, kind="seats")
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.member.add",
        resource_type="membership",
        resource_id=target.id,
        extra={"role": payload.role},
        ip=_client_ip(request),
    )
    await db.commit()
    return MemberOut(
        user_id=target.id,
        email=target.email,
        full_name=target.full_name,
        role=membership.role,
        created_at=membership.created_at,
    )


@router.patch("/{org_id}/members/{user_id}", response_model=MemberOut, summary="Change a member's role")
async def change_member_role(
    org_id: str,
    user_id: str,
    payload: MemberRoleUpdate,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> MemberOut:
    membership = await db.get(Membership, {"user_id": user_id, "org_id": org_id})
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="membership not found")
    if (
        membership.role == "owner"
        and payload.role != "owner"
        and await _owner_count(db, org_id) <= 1
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot demote the last organization owner",
        )
    membership.role = payload.role
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.member.change_role",
        resource_type="membership",
        resource_id=user_id,
        extra={"role": payload.role},
        ip=_client_ip(request),
    )
    await db.commit()
    target = await db.get(User, user_id)
    return MemberOut(
        user_id=user_id,
        email=target.email if target else "",
        full_name=target.full_name if target else "",
        role=membership.role,
        created_at=membership.created_at,
    )


@router.delete(
    "/{org_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member",
)
async def remove_member(
    org_id: str,
    user_id: str,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    membership = await db.get(Membership, {"user_id": user_id, "org_id": org_id})
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="membership not found")
    if membership.role == "owner" and await _owner_count(db, org_id) <= 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="cannot remove the last organization owner",
        )
    await db.delete(membership)
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.member.remove",
        resource_type="membership",
        resource_id=user_id,
        ip=_client_ip(request),
    )
    await db.commit()


# --- Teams -------------------------------------------------------------------


@router.get("/{org_id}/teams", response_model=Page[TeamOut], summary="List teams")
async def list_teams(
    org_id: str,
    page: PageParams = Depends(),
    ctx: OrgContext = Depends(require_org_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> Page[TeamOut]:
    total = await db.scalar(
        select(func.count()).select_from(Team).where(Team.org_id == org_id)
    )
    teams = (
        await db.scalars(
            select(Team)
            .where(Team.org_id == org_id)
            .order_by(Team.created_at)
            .limit(page.limit)
            .offset(page.offset)
        )
    ).all()
    items = []
    for team in teams:
        member_count = await db.scalar(
            select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team.id)
        )
        items.append(
            TeamOut(
                id=team.id,
                org_id=team.org_id,
                name=team.name,
                created_at=team.created_at,
                member_count=int(member_count or 0),
            )
        )
    return Page[TeamOut](items=items, total=int(total or 0))


@router.post(
    "/{org_id}/teams",
    response_model=TeamOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a team",
)
async def create_team(
    org_id: str,
    payload: TeamCreate,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TeamOut:
    team = Team(org_id=org_id, name=payload.name)
    db.add(team)
    await db.flush()
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.team.create",
        resource_type="team",
        resource_id=team.id,
        ip=_client_ip(request),
    )
    await db.commit()
    return TeamOut(
        id=team.id, org_id=team.org_id, name=team.name, created_at=team.created_at, member_count=0
    )


@router.patch("/{org_id}/teams/{team_id}", response_model=TeamOut, summary="Rename a team")
async def update_team(
    org_id: str,
    team_id: str,
    payload: TeamUpdate,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TeamOut:
    team = await _get_team(db, org_id, team_id)
    if payload.name is not None:
        team.name = payload.name
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.team.update",
        resource_type="team",
        resource_id=team.id,
        extra={"name": payload.name},
        ip=_client_ip(request),
    )
    await db.commit()
    member_count = await db.scalar(
        select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team.id)
    )
    return TeamOut(
        id=team.id,
        org_id=team.org_id,
        name=team.name,
        created_at=team.created_at,
        member_count=int(member_count or 0),
    )


@router.delete(
    "/{org_id}/teams/{team_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a team",
)
async def delete_team(
    org_id: str,
    team_id: str,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    team = await _get_team(db, org_id, team_id)
    await db.delete(team)
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.team.delete",
        resource_type="team",
        resource_id=team_id,
        ip=_client_ip(request),
    )
    await db.commit()


@router.get(
    "/{org_id}/teams/{team_id}/members",
    response_model=list[TeamMemberOut],
    summary="List team members",
)
async def list_team_members(
    org_id: str,
    team_id: str,
    ctx: OrgContext = Depends(require_org_role("viewer")),
    db: AsyncSession = Depends(get_db),
) -> list[TeamMemberOut]:
    team = await _get_team(db, org_id, team_id)
    rows = (
        await db.execute(
            select(TeamMember, User)
            .join(User, User.id == TeamMember.user_id)
            .where(TeamMember.team_id == team.id)
            .order_by(TeamMember.created_at)
        )
    ).all()
    return [
        TeamMemberOut(user_id=tm.user_id, email=u.email, full_name=u.full_name)
        for tm, u in rows
    ]


@router.post(
    "/{org_id}/teams/{team_id}/members",
    response_model=TeamMemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a team member",
)
async def add_team_member(
    org_id: str,
    team_id: str,
    payload: TeamMemberAdd,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TeamMemberOut:
    team = await _get_team(db, org_id, team_id)
    membership = await db.get(Membership, {"user_id": payload.user_id, "org_id": org_id})
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user is not a member of this organization",
        )
    existing = await db.get(TeamMember, {"team_id": team.id, "user_id": payload.user_id})
    if existing is not None:
        raise HTTPException(status_code=_CONFLICT, detail="user is already in this team")
    db.add(TeamMember(team_id=team.id, user_id=payload.user_id))
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.team.member.add",
        resource_type="team",
        resource_id=team.id,
        extra={"member_user_id": payload.user_id},
        ip=_client_ip(request),
    )
    await db.commit()
    target = await db.get(User, payload.user_id)
    return TeamMemberOut(
        user_id=payload.user_id,
        email=target.email if target else "",
        full_name=target.full_name if target else "",
    )


@router.delete(
    "/{org_id}/teams/{team_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a team member",
)
async def remove_team_member(
    org_id: str,
    team_id: str,
    user_id: str,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> None:
    team = await _get_team(db, org_id, team_id)
    member = await db.get(TeamMember, {"team_id": team.id, "user_id": user_id})
    if member is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="team member not found")
    await db.delete(member)
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.team.member.remove",
        resource_type="team",
        resource_id=team.id,
        extra={"member_user_id": user_id},
        ip=_client_ip(request),
    )
    await db.commit()


# --- Invitations -------------------------------------------------------------


@router.post(
    "/{org_id}/invitations",
    response_model=InvitationOut,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a user by email",
)
async def create_invitation(
    org_id: str,
    payload: InvitationCreate,
    request: Request,
    ctx: OrgContext = Depends(require_org_role("admin")),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> InvitationOut:
    email = payload.email.lower()
    existing_user = await db.scalar(select(User).where(User.email == email))
    if existing_user is not None:
        membership = await db.get(Membership, {"user_id": existing_user.id, "org_id": org_id})
        if membership is not None:
            raise HTTPException(status_code=_CONFLICT, detail="user is already a member")
    await ensure_seat_available(db, org_id)
    token = secrets.token_urlsafe(32)
    invitation = Invitation(
        org_id=org_id,
        email=email,
        role=payload.role,
        token_hash=hash_token(token),
        expires_at=datetime.now(timezone.utc) + timedelta(days=_INVITE_TTL_DAYS),
    )
    db.add(invitation)
    await db.flush()
    await record_audit(
        db,
        org_id=org_id,
        user_id=user.id,
        action="org.invitation.create",
        resource_type="invitation",
        resource_id=invitation.id,
        extra={"email": email, "role": payload.role},
        ip=_client_ip(request),
    )
    await db.commit()
    return InvitationOut(
        id=invitation.id,
        org_id=invitation.org_id,
        email=invitation.email,
        role=invitation.role,
        invite_token=token,
        expires_at=invitation.expires_at,
        accepted=invitation.accepted,
        created_at=invitation.created_at,
    )
