from app.agents.nodes import planner_node, rag_node, review_gate_node, writer_node
from app.agents.pipeline import build_linear_pipeline

CONTENT_AGENT_PIPELINE = (
    ("planner", planner_node),
    ("rag", rag_node),
    ("writer", writer_node),
    ("review_gate", review_gate_node),
)

content_graph = build_linear_pipeline(CONTENT_AGENT_PIPELINE)
