from collections.abc import Callable, Sequence

from langgraph.graph import END, START, StateGraph

from app.agents.state import ContentState

AgentNode = tuple[str, Callable[[ContentState], dict]]


def build_linear_pipeline(nodes: Sequence[AgentNode]):
    """Build a graph from a declarative node list.

    Keeping composition here means an agent can be inserted, removed, or replaced
    without changing node implementations or task runners.
    """
    if not nodes:
        raise ValueError("An agent pipeline must contain at least one node")
    workflow = StateGraph(ContentState)
    for name, node in nodes:
        workflow.add_node(name, node)
    workflow.add_edge(START, nodes[0][0])
    for current, following in zip(nodes, nodes[1:], strict=False):
        workflow.add_edge(current[0], following[0])
    workflow.add_edge(nodes[-1][0], END)
    return workflow.compile()
