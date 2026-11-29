from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class KnowledgeDocumentCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    source: str = Field(min_length=1, max_length=1000)
    content: str = Field(min_length=1, max_length=500_000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class KnowledgeDocumentRead(BaseModel):
    document_id: str
    title: str
    source: str
    chunk_count: int
    embedding_model: str


class KnowledgeSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)


class KnowledgeSearchHit(BaseModel):
    chunk_id: str
    document_id: str
    title: str
    source: str
    content: str
    score: float
    metadata: dict[str, Any]


class KnowledgeSearchResponse(BaseModel):
    query: str
    embedding_model: str
    hits: list[KnowledgeSearchHit]


class KnowledgeStats(BaseModel):
    documents: int
    chunks: int
    embedding_models: list[str]


class TaskKnowledgeHit(BaseModel):
    rank: int
    chunk_id: str | None = None
    document_id: str | None = None
    title: str
    source: str
    content: str
    score: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    retrieved_at: str | None = None


class TaskKnowledgeSnapshotRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    workspace_id: str
    task_id: str
    retrieval_revision: int
    title: str
    queries: list[str]
    hits: list[TaskKnowledgeHit]
    is_empty: bool
    embedding_model: str | None = None
    index_id: str | None = None
    summary: str | None = None
    summary_generated: bool = False
    created_at: datetime


class TaskKnowledgeSnapshotList(BaseModel):
    task_id: str
    items: list[TaskKnowledgeSnapshotRead]

