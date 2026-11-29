from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_token, get_current_user, require_role
from app.core.database import get_db
from app.models.workspace import MemberRole, User
from app.schemas.auth import (
    LoginRequest,
    LoginResponse,
    MemberCreateRequest,
    MembershipRead,
    MeResponse,
    UserRead,
)
from app.services.auth import AuthError, AuthService

router = APIRouter()


@router.post("/login", response_model=LoginResponse)
def login(data: LoginRequest, session: Session = Depends(get_db)) -> LoginResponse:
    try:
        user, token, expires_at = AuthService(session).login(
            email=data.email, password=data.password
        )
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    return LoginResponse(token=token, expires_at=expires_at, user=UserRead.model_validate(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    token: str = Depends(get_current_token),
    session: Session = Depends(get_db),
) -> None:
    AuthService(session).logout(token)


@router.get("/me", response_model=MeResponse)
def me(
    user: User = Depends(get_current_user),
    session: Session = Depends(get_db),
) -> MeResponse:
    memberships = AuthService(session).memberships_for(user.id)
    return MeResponse(
        user=UserRead.model_validate(user),
        memberships=[MembershipRead.model_validate(m) for m in memberships],
    )


@router.post(
    "/members",
    response_model=MembershipRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_role(MemberRole.OWNER))],
)
def add_member(
    data: MemberCreateRequest,
    session: Session = Depends(get_db),
) -> MembershipRead:
    service = AuthService(session)
    workspace = service.ensure_default_workspace()
    try:
        user = service.create_user(
            email=data.email, display_name=data.display_name, password=data.password
        )
    except AuthError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    membership = service.add_member(
        workspace_id=workspace.id, user=user, role=MemberRole(data.role)
    )
    session.commit()
    return MembershipRead.model_validate(membership)
