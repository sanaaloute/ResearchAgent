"""Single source of truth for roles and the permission matrix.

Org roles: ``owner | admin | member | viewer``.
Workspace roles: ``owner | editor | viewer``.
Higher rank always implies the permissions of lower ranks.
"""
from __future__ import annotations

ORG_ROLE_RANK: dict[str, int] = {
    "viewer": 0,
    "member": 1,
    "admin": 2,
    "owner": 3,
}

WORKSPACE_ROLE_RANK: dict[str, int] = {
    "viewer": 0,
    "editor": 1,
    "owner": 2,
}

# Permission matrix as data: permission -> set of org roles allowed.
# ``admin_panel`` is intentionally empty: it is granted by the
# ``is_superadmin`` flag on the user, not by any org role.
ORG_PERMISSION_MATRIX: dict[str, frozenset[str]] = {
    "manage_org": frozenset({"owner", "admin"}),
    "manage_members": frozenset({"owner", "admin"}),
    "manage_billing": frozenset({"owner"}),
    "create_workspace": frozenset({"owner", "admin", "member"}),
    "manage_workspace": frozenset({"owner", "admin"}),
    "upload_documents": frozenset({"owner", "admin", "member"}),
    "run_research": frozenset({"owner", "admin", "member"}),
    "view_reports": frozenset({"owner", "admin", "member", "viewer"}),
    "manage_api_keys": frozenset({"owner", "admin", "member"}),
    "admin_panel": frozenset(),
}

# Workspace-level permissions: permission -> minimum workspace role.
WORKSPACE_PERMISSION_MATRIX: dict[str, str] = {
    "manage_workspace": "owner",
    "upload_documents": "editor",
    "run_research": "editor",
    "view_reports": "viewer",
}


def has_org_role(user_role: str, required: str) -> bool:
    """True when ``user_role`` ranks at least as high as ``required``."""
    return ORG_ROLE_RANK.get(user_role, -1) >= ORG_ROLE_RANK.get(required, 0)


def has_workspace_role(user_role: str, required: str) -> bool:
    """True when ``user_role`` ranks at least as high as ``required``."""
    return WORKSPACE_ROLE_RANK.get(user_role, -1) >= WORKSPACE_ROLE_RANK.get(required, 0)


def org_role_can(permission: str, org_role: str, *, is_superadmin: bool = False) -> bool:
    """Check an org-level permission against the matrix.

    Superadmins bypass the matrix entirely (they hold ``admin_panel`` and
    every operational permission for support purposes).
    """
    if permission not in ORG_PERMISSION_MATRIX:
        raise KeyError(f"unknown permission: {permission!r}")
    if is_superadmin:
        return True
    return org_role in ORG_PERMISSION_MATRIX[permission]


def workspace_role_can(permission: str, workspace_role: str) -> bool:
    """Check a workspace-level permission against the matrix."""
    if permission not in WORKSPACE_PERMISSION_MATRIX:
        raise KeyError(f"unknown permission: {permission!r}")
    return has_workspace_role(workspace_role, WORKSPACE_PERMISSION_MATRIX[permission])
