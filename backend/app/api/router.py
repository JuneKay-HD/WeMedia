from fastapi import APIRouter

from app.api.routes import (
    analytics,
    assets,
    auth,
    capabilities,
    generate,
    health,
    knowledge,
    local_publishing,
    media,
    operations,
    publishing,
    status,
    webhooks,
    workflow,
)

api_router = APIRouter()
api_router.include_router(health.router, tags=["health"])
api_router.include_router(capabilities.router, tags=["capabilities"])
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(generate.router, prefix="/tasks", tags=["tasks"])
api_router.include_router(status.router, prefix="/tasks", tags=["tasks"])
api_router.include_router(workflow.router, prefix="/tasks", tags=["workflow"])
api_router.include_router(media.router, prefix="/tasks", tags=["media"])
api_router.include_router(assets.router, prefix="/tasks", tags=["assets"])
api_router.include_router(knowledge.router, prefix="/knowledge", tags=["knowledge"])
api_router.include_router(publishing.router, prefix="/publishing", tags=["publishing"])
api_router.include_router(
    local_publishing.router, prefix="/publishing", tags=["publishing"]
)
api_router.include_router(analytics.router, tags=["analytics"])
api_router.include_router(webhooks.router, tags=["webhooks"])

api_router.include_router(operations.router, tags=["operations"])
