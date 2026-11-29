import logging
import re
from contextlib import asynccontextmanager
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app import models  # noqa: F401
from app.api.router import api_router
from app.core.config import get_settings
from app.core.database import engine
from app.core.logging import configure_logging, log_context
from app.core.runtime import validate_runtime
from app.core.schema import assert_schema_ready

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    configure_logging()
    validate_runtime()
    if settings.app_env != "test":
        assert_schema_ready(engine)
    yield


app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="MVP running skeleton for the multi-agent content workflow.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.app_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Trace-Id"],
)
app.include_router(api_router, prefix=settings.app_api_prefix)


@app.get("/", include_in_schema=False)
def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "docs": "/docs",
        "health": f"{settings.app_api_prefix}/health",
    }


@app.middleware("http")
async def correlate_request(request: Request, call_next):
    trace_id = uuid4().hex
    workspace = request.query_params.get("workspace_id", "")
    workspace = workspace if re.fullmatch(r"[a-zA-Z0-9-]{1,36}", workspace) else None
    with log_context(trace_id=trace_id, workspace_id=workspace):
        response = await call_next(request)
        response.headers["X-Trace-Id"] = trace_id
        logging.getLogger(__name__).info(
            "%s %s status=%s", request.method, request.url.path, response.status_code
        )
        return response
