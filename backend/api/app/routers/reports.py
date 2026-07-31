"""Report endpoints: list, view, and export (markdown/json/html/pdf/docx)."""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import has_org_role, has_workspace_role
from app.db.session import get_db
from app.deps import get_current_user, require_workspace_role
from app.models.organization import Membership
from app.models.research import Report
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember
from app.schemas.common import Page, PageParams
from app.services.convert import ConversionUnsupported, convert_markdown

logger = structlog.get_logger(__name__)

router = APIRouter(tags=["reports"])


def require_report_role(min_role: str) -> Callable[..., Awaitable[Report]]:
    """Dependency factory: load ``{report_id}`` and require a workspace role."""

    async def dependency(
        report_id: str,
        db: AsyncSession = Depends(get_db),
        user: User = Depends(get_current_user),
    ) -> Report:
        report = await db.get(Report, report_id)
        if report is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, detail="report not found")
        if user.is_superadmin:
            return report
        membership = await db.get(
            WorkspaceMember, {"workspace_id": report.workspace_id, "user_id": user.id}
        )
        if membership is not None:
            role = membership.role
        else:
            workspace = await db.get(Workspace, report.workspace_id)
            org_role = None
            if workspace is not None:
                org_membership = await db.get(
                    Membership, {"user_id": user.id, "org_id": workspace.org_id}
                )
                org_role = org_membership.role if org_membership else None
            if org_role is None:
                raise HTTPException(status.HTTP_403_FORBIDDEN, detail="no access to this report")
            role = "owner" if has_org_role(org_role, "admin") else "viewer"
        if not has_workspace_role(role, min_role):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, detail=f"requires workspace role {min_role!r}"
            )
        return report

    return dependency


def _report_out(report: Report) -> dict:
    return {
        "id": report.id,
        "workspace_id": report.workspace_id,
        "run_id": report.run_id,
        "title": report.title,
        "markdown": report.markdown,
        "claims": report.claims,
        "created_at": report.created_at,
        "updated_at": report.updated_at,
    }


@router.get("/workspaces/{workspace_id}/reports")
async def list_reports(
    workspace_id: str,
    page: PageParams = Depends(),
    db: AsyncSession = Depends(get_db),
    context=Depends(require_workspace_role("viewer")),
) -> Page[dict]:
    base = select(Report).where(Report.workspace_id == workspace_id)
    total = await db.scalar(select(func.count()).select_from(base.subquery()))
    reports = (
        await db.scalars(
            base.order_by(Report.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    return Page[dict](items=[_report_out(r) for r in reports], total=int(total or 0))


@router.get("/reports/{report_id}")
async def get_report(report: Report = Depends(require_report_role("viewer"))) -> dict:
    return _report_out(report)


@router.get("/reports/{report_id}/export")
async def export_report(
    report_id: str,
    format: Literal["markdown", "json", "html", "pdf", "docx"] = Query(default="markdown"),
    report: Report = Depends(require_report_role("viewer")),
) -> Response:
    safe_title = "".join(c if c.isalnum() or c in "-_" else "_" for c in report.title)[:80]
    if format == "json":
        payload = json.dumps(_report_out(report), ensure_ascii=False, indent=2, default=str)
        return Response(
            content=payload,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{safe_title}.json"'},
        )
    try:
        data, extension, content_type = convert_markdown(report.markdown, format, report.title)
    except ConversionUnsupported as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_title}{extension}"'},
    )
