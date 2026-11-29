"""Authentication and workspace membership service.

Single-workspace MVP: sessions are opaque tokens with a stored hash, expiry
and revocation timestamp. Platform credentials are handled separately by
``app.core.credentials``.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password, hash_token, new_session_token, verify_password
from app.models.workspace import AuthSession, MemberRole, Membership, User, Workspace

DEFAULT_WORKSPACE_ID = "00000000-0000-0000-0000-000000000001"


class AuthError(Exception):
    pass


class AuthService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create_user(
        self, *, email: str, display_name: str, password: str
    ) -> User:
        existing = self.session.scalar(select(User).where(User.email == email.lower()))
        if existing is not None:
            raise AuthError("A user with this email already exists")
        user = User(
            id=str(uuid4()),
            email=email.lower(),
            display_name=display_name,
            password_hash=hash_password(password),
            is_active=True,
        )
        self.session.add(user)
        self.session.flush()
        return user

    def ensure_default_workspace(self) -> Workspace:
        workspace = self.session.get(Workspace, DEFAULT_WORKSPACE_ID)
        if workspace is None:
            workspace = Workspace(id=DEFAULT_WORKSPACE_ID, name="默认工作区")
            self.session.add(workspace)
            self.session.flush()
        return workspace

    def add_member(
        self, *, workspace_id: str, user: User, role: MemberRole
    ) -> Membership:
        existing = self.session.scalar(
            select(Membership).where(
                Membership.workspace_id == workspace_id,
                Membership.user_id == user.id,
            )
        )
        if existing is not None:
            existing.role = role.value
            self.session.flush()
            return existing
        membership = Membership(
            id=str(uuid4()), workspace_id=workspace_id, user_id=user.id, role=role.value
        )
        self.session.add(membership)
        self.session.flush()
        return membership

    def login(self, *, email: str, password: str) -> tuple[User, str, datetime]:
        user = self.session.scalar(select(User).where(User.email == email.lower()))
        if user is None or not user.is_active or not verify_password(password, user.password_hash):
            # Do not reveal which part failed.
            raise AuthError("Invalid email or password")
        token = new_session_token()
        expires_at = datetime.now(UTC) + timedelta(
            hours=get_settings().app_session_ttl_hours
        )
        self.session.add(
            AuthSession(
                id=str(uuid4()),
                user_id=user.id,
                token_hash=hash_token(token),
                expires_at=expires_at,
            )
        )
        self.session.commit()
        return user, token, expires_at

    def authenticate_token(self, token: str) -> User | None:
        session_row = self.session.scalar(
            select(AuthSession).where(AuthSession.token_hash == hash_token(token))
        )
        if session_row is None or session_row.revoked_at is not None:
            return None
        expires_at = session_row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= datetime.now(UTC):
            return None
        user = self.session.get(User, session_row.user_id)
        if user is None or not user.is_active:
            return None
        return user

    def logout(self, token: str) -> None:
        session_row = self.session.scalar(
            select(AuthSession).where(AuthSession.token_hash == hash_token(token))
        )
        if session_row is not None and session_row.revoked_at is None:
            session_row.revoked_at = datetime.now(UTC)
            self.session.commit()

    def memberships_for(self, user_id: str) -> list[Membership]:
        return list(
            self.session.scalars(
                select(Membership).where(Membership.user_id == user_id)
            )
        )

    def role_in(self, *, user_id: str, workspace_id: str) -> MemberRole | None:
        membership = self.session.scalar(
            select(Membership).where(
                Membership.user_id == user_id,
                Membership.workspace_id == workspace_id,
            )
        )
        return MemberRole(membership.role) if membership else None
