from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.schemas.task import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health_check(
    session: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    session.execute(text("SELECT 1"))
    database_kind = "sqlite" if settings.app_database_url.startswith("sqlite") else "external"
    return HealthResponse(
        app=settings.app_name,
        environment=settings.app_env,
        database=database_kind,
        llm_provider=settings.app_llm_provider,
        embedding_provider=settings.app_embedding_provider,
        tts_provider=settings.app_tts_provider,
        tts_model=settings.app_tts_model,
        image_provider=settings.app_image_provider,
        image_model=settings.app_image_model,
        video_provider=settings.app_video_provider,
        video_model=settings.app_video_model,
    )
