"""Compatibility exports for callers that imported the original graph module."""

from app.agents.content_graph import CONTENT_AGENT_PIPELINE, content_graph
from app.agents.media_graph import MEDIA_AGENT_PIPELINE, media_graph

__all__ = [
    "CONTENT_AGENT_PIPELINE",
    "MEDIA_AGENT_PIPELINE",
    "content_graph",
    "media_graph",
]
