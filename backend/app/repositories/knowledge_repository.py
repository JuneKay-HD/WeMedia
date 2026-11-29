from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy import delete, distinct, func, select
from sqlalchemy.orm import Session

from app.models.knowledge import EmbeddingIndex, KnowledgeChunk, KnowledgeDocument


class KnowledgeRepository:
    def __init__(self, session: Session, *, workspace_id: str) -> None:
        self.session = session
        self.workspace_id = workspace_id

    def _ensure_index(
        self,
        *,
        provider: str,
        model: str,
        dimension: int,
        chunking_version: str,
    ) -> EmbeddingIndex:
        existing = self.session.scalar(
            select(EmbeddingIndex).where(
                EmbeddingIndex.workspace_id == self.workspace_id,
                EmbeddingIndex.provider == provider,
                EmbeddingIndex.model == model,
                EmbeddingIndex.dimension == dimension,
                EmbeddingIndex.chunking_version == chunking_version,
            )
        )
        if existing is not None:
            return existing
        index = EmbeddingIndex(
            id=str(uuid4()),
            workspace_id=self.workspace_id,
            provider=provider,
            model=model,
            dimension=dimension,
            chunking_version=chunking_version,
            status="active",
        )
        self.session.add(index)
        self.session.flush()
        return index

    def replace_document(
        self,
        *,
        document_id: str,
        title: str,
        source: str,
        chunks: Sequence[str],
        embeddings: Sequence[list[float]],
        embedding_model: str,
        embedding_provider: str,
        dimension: int,
        chunking_version: str,
        metadata: dict,
    ) -> list[KnowledgeChunk]:
        self.session.execute(
            delete(KnowledgeDocument).where(
                KnowledgeDocument.workspace_id == self.workspace_id,
                KnowledgeDocument.source == source,
            )
        )
        self.session.flush()
        document = KnowledgeDocument(
            id=document_id,
            workspace_id=self.workspace_id,
            title=title,
            source=source,
        )
        self.session.add(document)
        index = self._ensure_index(
            provider=embedding_provider,
            model=embedding_model,
            dimension=dimension,
            chunking_version=chunking_version,
        )
        records = [
            KnowledgeChunk(
                id=str(uuid4()),
                document_id=document_id,
                workspace_id=self.workspace_id,
                index_id=index.id,
                title=title,
                source=source,
                chunk_index=index_no,
                content=content,
                embedding=embedding,
                embedding_model=embedding_model,
                document_metadata=metadata,
            )
            for index_no, (content, embedding) in enumerate(
                zip(chunks, embeddings, strict=True)
            )
        ]
        self.session.add_all(records)
        self.session.commit()
        return records

    def list_chunks(self, embedding_model: str, index_id: str) -> list[KnowledgeChunk]:
        statement = (
            select(KnowledgeChunk)
            .where(
                KnowledgeChunk.workspace_id == self.workspace_id,
                KnowledgeChunk.index_id == index_id,
                KnowledgeChunk.embedding_model == embedding_model,
            )
            .order_by(KnowledgeChunk.source, KnowledgeChunk.chunk_index)
        )
        return list(self.session.scalars(statement))

    def stats(self) -> tuple[int, int, list[str]]:
        document_count = self.session.scalar(
            select(func.count(distinct(KnowledgeChunk.document_id))).where(
                KnowledgeChunk.workspace_id == self.workspace_id
            )
        ) or 0
        chunk_count = self.session.scalar(
            select(func.count(KnowledgeChunk.id)).where(
                KnowledgeChunk.workspace_id == self.workspace_id
            )
        ) or 0
        models = list(
            self.session.scalars(
                select(distinct(KnowledgeChunk.embedding_model))
                .where(KnowledgeChunk.workspace_id == self.workspace_id)
                .order_by(KnowledgeChunk.embedding_model)
            )
        )
        return document_count, chunk_count, models
