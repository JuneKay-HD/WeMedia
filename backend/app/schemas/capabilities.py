from pydantic import BaseModel


class ProviderCapability(BaseModel):
    name: str
    provider: str
    configured: bool
    executable: bool
    reason_code: str
    reason: str
    content_kinds: list[str]


class CapabilitiesResponse(BaseModel):
    capabilities: list[ProviderCapability]
