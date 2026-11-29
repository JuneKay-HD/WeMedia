from fastapi import APIRouter, Depends

from app.api.deps import get_current_user
from app.models.workspace import User
from app.schemas.capabilities import CapabilitiesResponse
from app.services.provider_capabilities import get_provider_capabilities

router = APIRouter()


@router.get("/capabilities", response_model=CapabilitiesResponse)
def capabilities(_: User = Depends(get_current_user)) -> CapabilitiesResponse:
    return CapabilitiesResponse(capabilities=get_provider_capabilities())
