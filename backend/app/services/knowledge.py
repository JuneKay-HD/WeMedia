import math
import re
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ProviderConfigurationError
from app.repositories.knowledge_repository import KnowledgeRepository
from app.schemas.knowledge import KnowledgeDocumentCreate
from app.services.embedding import EmbeddingService, get_embedding_service

CHUNKING_VERSION = "v1"


def split_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    normalized = re.sub(r"\r\n?", "\n", text).strip()
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    if not normalized:
        return []
    chunks: list[str] = []
    start = 0
    while start < len(normalized):
        end = min(start + chunk_size, len(normalized))
        if end < len(normalized):
            boundary = max(
                normalized.rfind("\n", start + chunk_size // 2, end),
                normalized.rfind("。", start + chunk_size // 2, end),
            )
            if boundary > start:
                end = boundary + 1
        chunk = normalized[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(normalized):
            break
        start = max(end - overlap, start + 1)
    return chunks


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    denominator = math.sqrt(sum(value * value for value in left)) * math.sqrt(
        sum(value * value for value in right)
    )
    if denominator == 0:
        return 0.0
    return sum(a * b for a, b in zip(left, right, strict=True)) / denominator


class KnowledgeService:
    def __init__(
        self,
        session: Session,
        *,
        workspace_id: str,
        embedding_service: EmbeddingService | None = None,
    ) -> None:
        self.repository = KnowledgeRepository(session, workspace_id=workspace_id)
        self.workspace_id = workspace_id
        self.embedding_service = embedding_service or get_embedding_service()
        self.settings = get_settings()

    def active_index_id(self) -> str | None:
        from sqlalchemy import select

        from app.models.knowledge import EmbeddingIndex

        index = self.repository.session.scalar(
            select(EmbeddingIndex).where(
                EmbeddingIndex.workspace_id == self.workspace_id,
                EmbeddingIndex.model == self.embedding_service.model_name,
                EmbeddingIndex.chunking_version == CHUNKING_VERSION,
                EmbeddingIndex.status == "active",
            )
        )
        return index.id if index is not None else None

    def ingest(self, document: KnowledgeDocumentCreate) -> dict:
        chunks = split_text(
            document.content,
            self.settings.app_rag_chunk_size,
            self.settings.app_rag_chunk_overlap,
        )
        if not chunks:
            raise ValueError("Knowledge document does not contain usable text")
        embeddings = self.embedding_service.embed(chunks)
        if embeddings and len(embeddings[0]) == 0:
            raise ProviderConfigurationError("Embedding service returned empty vectors")
        document_id = str(uuid4())
        records = self.repository.replace_document(
            document_id=document_id,
            title=document.title,
            source=document.source,
            chunks=chunks,
            embeddings=embeddings,
            embedding_model=self.embedding_service.model_name,
            embedding_provider="openai_compatible",
            dimension=len(embeddings[0]),
            chunking_version=CHUNKING_VERSION,
            metadata=document.metadata,
        )
        return {
            "document_id": document_id,
            "title": document.title,
            "source": document.source,
            "chunk_count": len(records),
            "embedding_model": self.embedding_service.model_name,
        }

    def search(self, query: str, top_k: int) -> list[dict]:
        index_id = self.active_index_id()
        if index_id is None:
            return []
        candidates = self.repository.list_chunks(self.embedding_service.model_name, index_id)
        if not candidates:
            return []
        query_embedding = self.embedding_service.embed([query])[0]
        hits = [
            {
                "chunk_id": chunk.id,
                "document_id": chunk.document_id,
                "title": chunk.title,
                "source": chunk.source,
                "content": chunk.content,
                "score": round(cosine_similarity(query_embedding, chunk.embedding), 6),
                "metadata": chunk.document_metadata,
            }
            for chunk in candidates
        ]
        hits.sort(key=lambda item: item["score"], reverse=True)
        return hits[:top_k]

    def stats(self) -> dict:
        documents, chunks, models = self.repository.stats()
        return {"documents": documents, "chunks": chunks, "embedding_models": models}
