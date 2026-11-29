"""Per-task RAG evidence snapshots.

The global knowledge index answers retrieval. A task snapshot records exactly
what was retrieved for that task (queries, order, chunk bodies, scores and
original document/chunk ids) without writing anything back into the embedding
index. Retries append a new retrieval revision; an identical retry reuses the
current revision instead of duplicating evidence.
"""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.knowledge import TaskKnowledgeSnapshot

MAX_HITS = 50
MAX_HIT_CHARS = 4_000
MAX_METADATA_ITEMS = 40
MAX_TOTAL_CHARS = 200_000
_SENSITIVE_MARKERS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "credential",
    "authorization",
    "signature",
    "cookie",
)


def _sanitize(value, *, depth: int = 0):
    """Trim oversized metadata and drop credential-shaped fields."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        sanitized = {}
        for index, (key, item) in enumerate(value.items()):
            if index >= MAX_METADATA_ITEMS:
                break
            lowered = str(key).lower()
            if any(marker in lowered for marker in _SENSITIVE_MARKERS):
                continue
            cleaned = _sanitize(item, depth=depth + 1)
            if cleaned is not None:
                sanitized[str(key)[:120]] = cleaned
        return sanitized
    if isinstance(value, list):
        return [_sanitize(item, depth=depth + 1) for item in value[:MAX_METADATA_ITEMS]]
    if isinstance(value, str):
        return value[:1_000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:1_000]


def summarize_hits(hits: list[dict], *, retrieved_at: str | None = None) -> list[dict]:
    """Copy recall evidence, preserving order, ids, source and content."""
    summarized: list[dict] = []
    remaining = MAX_TOTAL_CHARS
    for rank, hit in enumerate(hits[:MAX_HITS], start=1):
        content = str(hit.get("content") or "")[:MAX_HIT_CHARS]
        if remaining <= 0:
            break
        content = content[:remaining]
        remaining -= len(content)
        summarized.append(
            {
                "rank": rank,
                "chunk_id": hit.get("chunk_id"),
                "document_id": hit.get("document_id"),
                "title": str(hit.get("title") or "")[:300],
                "source": str(hit.get("source") or "")[:1000],
                "content": content,
                "score": hit.get("score"),
                "metadata": _sanitize(hit.get("metadata") or {}),
                "retrieved_at": hit.get("retrieved_at") or retrieved_at,
            }
        )
        if not remaining:
            break
    return summarized


def snapshot_hash(queries: list[str], hits: list[dict], embedding_model: str | None) -> str:
    payload = {
        "queries": list(queries),
        "hits": [
            {
                "chunk_id": hit.get("chunk_id"),
                "document_id": hit.get("document_id"),
                "score": hit.get("score"),
                "content": hit.get("content"),
            }
            for hit in hits
        ],
        "embedding_model": embedding_model,
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


class TaskKnowledgeService:
    def __init__(self, session: Session) -> None:
        self.session = session

    def record(
        self,
        *,
        task_id: str,
        workspace_id: str,
        queries: list[str],
        hits: list[dict],
        embedding_model: str | None,
        index_id: str | None,
        created_by: str | None = None,
    ) -> TaskKnowledgeSnapshot:
        retrieved_at = datetime.now(UTC).isoformat()
        summarized = summarize_hits(hits, retrieved_at=retrieved_at)
        digest = snapshot_hash(queries, summarized, embedding_model)
        latest = self.latest(task_id=task_id, workspace_id=workspace_id)
        if latest is not None and latest.content_hash == digest:
            return latest
        snapshot = TaskKnowledgeSnapshot(
            id=str(uuid4()),
            workspace_id=workspace_id,
            task_id=task_id,
            retrieval_revision=(latest.retrieval_revision if latest else 0) + 1,
            title=task_id,
            queries=list(queries),
            hits=summarized,
            is_empty=not summarized,
            embedding_model=embedding_model,
            index_id=index_id,
            content_hash=digest,
            summary=None,
            summary_generated=False,
            origin_task_id=None,
            created_by=created_by,
        )
        self.session.add(snapshot)
        self.session.flush()
        return snapshot

    def latest(self, *, task_id: str, workspace_id: str) -> TaskKnowledgeSnapshot | None:
        return self.session.scalar(
            select(TaskKnowledgeSnapshot)
            .where(
                TaskKnowledgeSnapshot.task_id == task_id,
                TaskKnowledgeSnapshot.workspace_id == workspace_id,
            )
            .order_by(TaskKnowledgeSnapshot.retrieval_revision.desc())
        )

    def get(
        self, *, task_id: str, workspace_id: str, revision: int | None = None
    ) -> TaskKnowledgeSnapshot | None:
        if revision is None:
            return self.latest(task_id=task_id, workspace_id=workspace_id)
        return self.session.scalar(
            select(TaskKnowledgeSnapshot).where(
                TaskKnowledgeSnapshot.task_id == task_id,
                TaskKnowledgeSnapshot.workspace_id == workspace_id,
                TaskKnowledgeSnapshot.retrieval_revision == revision,
            )
        )

    def history(self, *, task_id: str, workspace_id: str) -> list[TaskKnowledgeSnapshot]:
        return list(
            self.session.scalars(
                select(TaskKnowledgeSnapshot)
                .where(
                    TaskKnowledgeSnapshot.task_id == task_id,
                    TaskKnowledgeSnapshot.workspace_id == workspace_id,
                )
                .order_by(TaskKnowledgeSnapshot.retrieval_revision.desc())
            )
        )

    def list_recent(self, *, workspace_id: str, limit: int = 50) -> list[TaskKnowledgeSnapshot]:
        return list(
            self.session.scalars(
                select(TaskKnowledgeSnapshot)
                .where(TaskKnowledgeSnapshot.workspace_id == workspace_id)
                .order_by(TaskKnowledgeSnapshot.created_at.desc())
                .limit(limit)
            )
        )
