from typing import Annotated, Literal, Optional, TypedDict
from langgraph.graph.message import add_messages
from pydantic import BaseModel, Field

# extracted fields
class RequestFields(BaseModel):
    """Structured fields extracted from an IT support request"""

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
        None,
        description=(
            "What goes wrong, or what the user is asking for, in a short phrase "
            "(e.g. 'cannot connect', 'install a software tool'). Null ONLY when the message "
            "does not say what is wrong or what is wanted, such as 'something is broken' "
            "or 'can you fix it?'."
        ),
    )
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
    request_type: Optional[Literal["how_to", "access_problem", "incident", "other"]] = Field(
        None,
        description="how_to: any question about how something works or what the rules or requirements are, where nothing is broken",
    )
    # The model judges the REAL problem; rules.py only reads this value. No word lists.
    # Literal limits the answer to these exact values, so rules.py can compare safely.
    issue_category: Optional[Literal["security", "credentials", "connectivity", "other"]] = Field(
        None,
        description=(
            "Classify the underlying problem, not the fix the user asks for. "
            "security: a possible compromise or security incident, such as phishing, malware, "
            "a lost or stolen device, a suspicious email or link, or credentials typed into "
            "a suspicious page. Choose security whenever there is doubt about a compromise, "
            "even if credentials are also involved. "
            "credentials: cannot sign in, forgotten or expired password, locked account or "
            "MFA problem, with no sign of compromise. "
            "connectivity: a network-level problem such as VPN, Wi-Fi or the office network (NOT a sign-in error or an application error). "
            "other: anything else."
        ),
    )

# The assistant must choose exactly one of these
ActionCode = Literal["A", "B", "C", "D", "E"]

ACTION_LABELS: dict[str, str] = {
    "A": "Answer from policy only",
    "B": "Link to an open outage",
    "C": "Reset credentials",
    "D": "Open a new ticket",
    "E": "Escalate to an engineer",
}

# graph state
class HelpdeskState(TypedDict, total=False):
    # total=False means a node may return only the keys it changes; LangGraph
    # merges that partial update into the state. Values are plain dicts/lists
    # (not Pydantic objects) so the Postgres checkpointer can always save them.
    # """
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
    # Position in `messages` where the CURRENT request starts. extract() reads only
    # from here on, so facts from an earlier request cannot leak into a new one.
    # Missing = 0 = "the whole conversation", correct for the first request.
    request_start: int