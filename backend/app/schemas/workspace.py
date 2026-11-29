from pydantic import BaseModel


class WorkspaceContext(BaseModel):
    workspace_id: str
    user_id: str
    role: str
