"""Checkpoint only validated demo evidence and model outputs, never approval authority."""

import secrets
from typing import TypedDict

from . import investigation as ai


class InvestigationState(TypedDict, total=False):
    task: str
    evidence: list[dict]
    result: dict | str


def run_model(home, incident_id, evidence, task):
    def infer(state):
        if state["task"] == "diagnose":
            return {"result": ai.diagnose(state["evidence"])}
        return {"result": ai.propose(state["evidence"])}

    state = InvestigationState(task=task, evidence=evidence)
    try:
        from langgraph.checkpoint.sqlite import SqliteSaver
        from langgraph.graph import END, START, StateGraph
        from langsmith import tracing_context
    except ImportError:
        return infer(state)["result"]

    def check_evidence(s):
        if not s.get("evidence") or len(s["evidence"]) > 8:
            raise ValueError("A bounded incident evidence packet is required")
        return {"evidence": s["evidence"]}

    graph = StateGraph(InvestigationState)
    graph.add_node("check_evidence", check_evidence)
    graph.add_node("local_inference", infer)
    graph.add_edge(START, "check_evidence")
    graph.add_edge("check_evidence", "local_inference")
    graph.add_edge("local_inference", END)
    # A retry starts a separate run. Checkpoints never replay a recovery operation.
    thread = f"{incident_id}-{task}-{secrets.token_hex(8)}"
    with (
        tracing_context(enabled=False),
        SqliteSaver.from_conn_string(str(home.root / "investigations.sqlite3")) as saver,
    ):
        result = graph.compile(checkpointer=saver).invoke(
            state, {"configurable": {"thread_id": thread}}
        )
    return result["result"]
