# from typing import Annotated, Literal, Optional, TypedDict

# from langgraph.graph.message import add_messages
# from pydantic import BaseModel, Field

# class RequestFields(BaseModel):
#     """Structured fields extracted from an IT support request."""

#     employee: Optional[str] = Field(
#         None, description="Full name or email of the affected employee. Null if not stated."
#     )
#     application: Optional[str] = Field(None, description="The affected application, e.g. VPN, ERP.")
#     symptom: Optional[str] = Field(None, description="What goes wrong, in a short phrase.")
#     urgency: Optional[Literal["low", "medium", "high"]] = Field(
#         None, description="high if work is blocked with a deadline within ~3 working days."
#     )
#     device: Optional[str] = Field(None, description="Device in use, e.g. company laptop. Null if not stated.")
#     office: Optional[str] = Field(None, description="Office or location. Null if not stated.")

# class Triage(BaseModel):
#     kind: Literal["followup", "new_request"] = Field(
#         description="followup: a question about the previous request/decision; new_request: a different IT problem."
#     )

# ActionCode = Literal["A", "B", "C", "D", "E"]

# ACTION_LABELS: dict[str, str] = {
#     "A": "Answer from policy only",
#     "B": "Link to an open outage",
#     "C": "Reset credentials",
#     "D": "Open a new ticket",
#     "E": "Escalate to an engineer",
# }

# class HelpdeskState(TypedDict, total=False):
#     messages: Annotated[list, add_messages]   # the conversation
#     fields: dict                              # RequestFields, as a dict
#     missing: list[str]                        # what we still need to ask
#     employee: Optional[dict]                  # directory record (Neo4j)
#     services: dict                            # dependencies and open outages (Neo4j)
#     policies: list[dict]                      # policy citations (pgvector)
#     proposal: Optional[dict]                  # the single proposed action
#     decision: Optional[str]                   # "approved" or "rejected"
#     result: Optional[dict]                    # the ticket that was created
 

import os


from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from .state import HelpdeskState
from . import nodes
from langchain_core.messages import HumanMessage

def build_graph():
    """Build and compile the HelpDesk Lite graph."""

    graph = StateGraph(HelpdeskState)

    graph.add_node("chatbot", nodes.chatbot)

    graph.add_edge(START, "chatbot")
    graph.add_edge("chatbot", END)

    return graph.compile(checkpointer=InMemorySaver())




if __name__ == "__main__":
    graph = build_graph()

    config = {
        "configurable": {
            "thread_id": "user_1"
        }
    }

    result = graph.invoke(
        {
            "messages": [
                HumanMessage(content="I cannot connect to the VPN.")
            ]
        },
        config=config
    )

    print(result["messages"][-1].content)