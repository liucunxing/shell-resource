import re
from dataclasses import dataclass
from hashlib import md5
from hmac import compare_digest
from time import time
from typing import Annotated

import jwt
from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.exc import MultipleResultsFound
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.departments import departments
from app.core.resource_access import valid_management_sectors
from app.db.session import get_db_session
from app.portal_embed.config import normalized_email
from app.repositories.workspace_repository import WorkspaceRepository

MANUAL_LOGIN_AUDIENCE = "resource-studio-manual-login"
MANUAL_LOGIN_TTL_SECONDS = 8 * 60 * 60


def _manual_signing_key(settings: Settings) -> str | None:
    password = settings.manual_login_password
    key = settings.manual_login_signing_key
    if not password or not password.get_secret_value() or not key:
        return None
    value = key.get_secret_value()
    return value if len(value.encode()) >= 32 else None


@dataclass(frozen=True, slots=True)
class WorkbenchUser:
    """Temporary workbench identity until enterprise SSO is available."""

    email: str
    role: str
    department: str | list[str] | tuple[str, ...] | None
    display_name: str
    sectors: tuple[str, ...] = ()
    preview_actor_email: str | None = None
    preview_actor_label: str | None = None
    affiliation_sector: str | None = None
    affiliation_department: str | None = None
    history_resources: tuple[str, ...] | None = None

    @property
    def departments(self) -> tuple[str, ...]:
        return tuple(departments(self.department))

    @property
    def dealer_sectors(self) -> tuple[str, ...] | None:
        """None allows all dealer sectors; an empty tuple allows none."""
        self.require_data_scope()
        return None if self.role == "admin" else self.sectors

    def require_data_scope(self) -> None:
        if self.role == "management" and not valid_management_sectors(self.sectors):
            raise HTTPException(403, "管理层业务线范围未配置或无效，请联系管理员")

    @property
    def owner_id(self) -> str:
        return self.email

    @property
    def user_id(self) -> str:
        return self.email

    @property
    def user_name(self) -> str:
        return self.display_name


async def get_current_workbench_user(
    session: Annotated[AsyncSession, Depends(get_db_session)],
    x_user_email: Annotated[str | None, Header()] = None,
    authorization: Annotated[str | None, Header()] = None,
) -> WorkbenchUser:
    """Resolve a password session or the existing OnePage handoff."""
    settings = get_settings()
    if settings.app_env == "production":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="生产环境需要可信身份认证"
        )
    if authorization is not None:
        scheme, _, token = authorization.partition(" ")
        if not x_user_email and scheme.lower() == "bearer" and token:
            key = _manual_signing_key(settings)
            if key:
                try:
                    claims = jwt.decode(token, key, algorithms=["HS256"],
                                        audience=MANUAL_LOGIN_AUDIENCE,
                                        options={"require": ["sub", "aud", "exp"]})
                    email = normalized_email(claims["sub"])
                except (jwt.InvalidTokenError, ValueError):
                    pass
                else:
                    return await resolve_workbench_permission(session, email)
        raise HTTPException(401, "登录会话无效或已过期，请重新登录。")
    value = (x_user_email or "").strip().lower()
    if not value:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="缺少 X-User-Email")
    digest = value
    if not re.fullmatch(r"[0-9a-f]{32}", value):
        if settings.app_env != "test" or settings.manual_login_password:
            raise HTTPException(401, "手工登录需要使用邮箱和密码。")
        digest = md5(value.encode("utf-8"), usedforsecurity=False).hexdigest()
    try:
        matched_email = await WorkspaceRepository(session).email_for_md5(digest)
    except MultipleResultsFound:
        raise HTTPException(status_code=403, detail="邮箱权限记录冲突，请联系管理员") from None
    if matched_email is None:
        raise HTTPException(status_code=403, detail="当前邮箱没有工作台权限")
    return await resolve_workbench_permission(session, matched_email)


async def authenticate_manual_login(session: AsyncSession, email: str, password: str) -> str:
    settings = get_settings()
    expected = settings.manual_login_password
    key = _manual_signing_key(settings)
    if settings.app_env == "production" or not expected or not key:
        raise HTTPException(503, "手工登录未启用，请从 OnePage 进入。")
    if not compare_digest(password.encode(), expected.get_secret_value().encode()):
        raise HTTPException(401, "邮箱或密码不正确，或该账号未获授权。")
    try:
        user = await resolve_workbench_permission(session, normalized_email(email.strip()))
    except (ValueError, HTTPException):
        raise HTTPException(401, "邮箱或密码不正确，或该账号未获授权。") from None
    return jwt.encode({"sub": user.email.strip().lower(), "aud": MANUAL_LOGIN_AUDIENCE,
                       "exp": int(time()) + MANUAL_LOGIN_TTL_SECONDS},
                      key, algorithm="HS256")


async def resolve_workbench_permission(session: AsyncSession, email: str) -> WorkbenchUser:
    """Permission lookup for an already authenticated or explicitly authorized subject.

    This function is not an HTTP identity dependency. Legacy header authentication
    remains guarded above; Portal authentication owns a separate session dependency.
    """
    email = email.strip().lower()
    try:
        permission = await WorkspaceRepository(session).get_permission(email)
    except MultipleResultsFound:
        raise HTTPException(status_code=403, detail="邮箱权限记录冲突，请联系管理员") from None
    if permission is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前邮箱没有工作台权限")
    if permission.role not in {"owner", "lead", "management", "admin"} or (
        permission.role in {"owner", "lead"} and not departments(permission.department)
    ):
        raise HTTPException(status_code=403, detail="用户权限配置无效")
    if permission.role == "management" and not valid_management_sectors(permission.sector):
        raise HTTPException(403, "管理层业务线范围未配置或无效，请联系管理员")
    history_resources: list[str] | None = getattr(permission, "history_resources", None)
    return WorkbenchUser(
        email=permission.email,
        role=permission.role,
        department=permission.department,
        display_name=permission.display_name,
        sectors=tuple(permission.sector or ()),
        affiliation_sector=getattr(permission, "affiliation_sector", None),
        affiliation_department=getattr(permission, "affiliation_department", None),
        history_resources=tuple(history_resources) if history_resources is not None else None,
    )
