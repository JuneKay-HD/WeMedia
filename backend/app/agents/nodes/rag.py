from typing import Any

from langchain_core.runnables import RunnableConfig

from app.agents.state import ContentState
from app.core.config import get_settings
from app.schemas.task import TaskStatus
from app.services.knowledge import KnowledgeService


def rag_node(state: ContentState, config: RunnableConfig | None = None) -> dict:
    workspace_id = state.get("workspace_id")
    if not workspace_id:
        return {
            "status": TaskStatus.RETRIEVING.value,
            "current_node": "rag",
            "retrieved_context": [],
        }
    session = None
    if config and config.get("configurable"):
        session = config["configurable"].get("session")
    if session is None:  # pragma: no cover - defensive, runner always injects
        from app.core.database import SessionLocal

        with SessionLocal() as own_session:
            return _retrieve(state, own_session)
    return _retrieve(state, session)


def _retrieve(state: ContentState, session: Any) -> dict:
    workspace_id = state["workspace_id"]
    queries = state.get("plan", {}).get("retrieval_queries") or [state["topic"]]
    settings = get_settings()
    knowledge = KnowledgeService(session, workspace_id=workspace_id)
    unique_hits: dict[str, dict] = {}
    for query in queries:
        for hit in knowledge.search(query, settings.app_rag_top_k):
            unique_hits.setdefault(hit["chunk_id"], hit)
    retrieved_context = sorted(
        unique_hits.values(), key=lambda item: item["score"], reverse=True
    )[: settings.app_rag_top_k]

    # Record the recall evidence against the task itself. This never re-embeds
    # or writes the hits into the global index. Empty recall is still a fact
    # worth keeping so a task never looks "never retrieved".
    task_id = state.get("task_id")
    if task_id:
        from app.services.task_knowledge import TaskKnowledgeService

        TaskKnowledgeService(session).record(
            task_id=task_id,
            workspace_id=workspace_id,
            queries=list(queries),
            hits=retrieved_context,
            embedding_model=knowledge.embedding_service.model_name,
            index_id=knowledge.active_index_id(),
        )
    return {
        "status": TaskStatus.RETRIEVING.value,
        "current_node": "rag",
        "retrieved_context": retrieved_context,
    }
