"""Graph state and the Pydantic schemas used for structured LLM output.

This file defines the data that travels through the LangGraph workflow:
  1. RequestFields  - what the model extracts from an IT support request
  2. ActionCode     - the five actions the assistant may propose (A-E)
  3. HelpdeskState  - the state dictionary every graph node reads and updates
"""

# Typing helpers: Optional = "value or None", Literal = "one of these exact values",
# Annotated = attach extra info to a type, TypedDict = a dict with known keys.
from typing import Annotated, Literal, Optional, TypedDict

# add_messages is a LangGraph "reducer": it appends new chat messages to the
# existing list instead of replacing the whole list.
from langgraph.graph.message import add_messages

# Pydantic validates data. BaseModel = a validated class, Field = adds a description
# (the LLM reads these descriptions as instructions for what to fill in).
from pydantic import BaseModel, Field


# --------------------------------------------------------------------------- 1. extracted fields
class RequestFields(BaseModel):
    """Structured fields extracted from an IT support request (brief step 01)."""

    # Every field is Optional with default None: the request may not mention it
    # (e.g. the demo message never says which device or office). A None value
    # tells the graph it must ask the user a clarifying question.
    employee: Optional[str] = Field(
        None, description="Full name or email of the affected employee. Null if not stated."
    )
    application: Optional[str] = Field(
        None, description="The affected application, e.g. VPN, ERP."
    )
    symptom: Optional[str] = Field(
        None, description="What goes wrong, in a short phrase."
    )
    # Literal restricts the model to exactly these three values.
    urgency: Optional[Literal["low", "medium", "high"]] = Field(
        None, description="high if work is blocked with a deadline within ~3 working days."
    )
    device: Optional[str] = Field(
        None, description="Device in use, e.g. company laptop. Null if not stated."
    )
    office: Optional[str] = Field(
        None, description="Office or location. Null if not stated."
    )
    # request_type lets the rules tell a "how do I ...?" question (answer from
    # policy only, action A) apart from something that is actually broken.
    # Literal[...] means the model may ONLY answer one of these two exact strings,
    # and Optional[...] = None means "unknown" is also allowed.
    request_type: Optional[Literal["how_to", "problem"]] = Field(
        None,
        # The model reads this description as its instruction for the field.
        description="how_to: a question about how to do something; access_problem: cannot log in, locked out, "
        "password, VPN connection; incident: something is broken or erroring; other.",
    )


# --------------------------------------------------------------------------- 2. the five actions
# The assistant must choose exactly one of these (brief section 07).
ActionCode = Literal["A", "B", "C", "D", "E"]

# Human-readable name for each action code, shown in the UI and in replies.
ACTION_LABELS: dict[str, str] = {
    "A": "Answer from policy only",
    "B": "Link to an open outage",
    "C": "Reset credentials",
    "D": "Open a new ticket",
    "E": "Escalate to an engineer",
}


# --------------------------------------------------------------------------- 3. graph state
class HelpdeskState(TypedDict, total=False):
    """The state passed between graph nodes.

    total=False means a node may return only the keys it changes; LangGraph
    merges that partial update into the state. Values are plain dicts/lists
    (not Pydantic objects) so the Postgres checkpointer can always save them.
    """

    messages: Annotated[list, add_messages]  # the conversation (new messages are appended)
    fields: dict                             # RequestFields stored as a dict
    missing: list[str]                       # facts we still need to ask the user for
    # How many times we already asked the user a clarifying question.
    # Without this counter, a user who never answers would trap the graph in an
    # endless "please tell me your device" loop. Later we cap it at 2.
    clarify_rounds: int
    employee: Optional[dict]                 # directory record looked up in Neo4j
    services: dict                           # dependencies and open outages from Neo4j
    policies: list[dict]                     # policy citations found in pgvector
    proposal: Optional[dict]                 # the single action proposed for approval
    decision: Optional[str]                  # "approved" or "rejected" (from the human)
    result: Optional[dict]                   # the ticket created once the action runs
