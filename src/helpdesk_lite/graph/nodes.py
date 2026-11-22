import os
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from .state import HelpdeskState

from langchain_core.messages import SystemMessage
from helpdesk_lite.llm import chat_model, structured

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from langgraph.types import interrupt

from helpdesk_lite import knowledge
from uuid import uuid4
from .rules import choose_action, matching_outages, missing_fields, requires_approval
from .state import ACTION_LABELS, HelpdeskState, RequestFields

from helpdesk_lite import knowledge, tickets

from typing import Literal
from pydantic import BaseModel, Field

from langgraph.graph import END

# How many clarifying questions we allow before giving up and letting the rules escalate.
MAX_CLARIFY_ROUNDS = 2



def _last_human_text(state: HelpdeskState) -> str:
    """Return the text of the newest human message in the conversation."""
    # Walk the history backwards and return the first message typed by the user.
    for message in reversed(state["messages"]):
        if message.type == "human":
            return str(message.content)
    return ""

def _last_human_index(state: HelpdeskState) -> int:
    """Return the position of the newest human message in `messages` (0 if there is none)."""
    # Walk backwards through positions so the first match is the newest message.
    for i in range(len(state["messages"]) - 1, -1, -1):
        if state["messages"][i].type == "human":
            return i
    return 0

def _request_text(state: HelpdeskState) -> str:
    """The first message of the CURRENT request (the one that started it)."""
    messages = state["messages"][state.get("request_start", 0):]
    return str(messages[0].content) if messages else ""

# extraction
def extract(state: HelpdeskState) -> dict:
    """turn the conversation into structured request fields."""

    # Build a model that MUST return a RequestFields object instead of free text.
    # LangChain validates the answer with Pydantic before handing it back.
    llm = structured(RequestFields)

    # Send the whole conversation, not just the last message. After the assistant
    # asks "which device?" and the user answers "company laptop, Athens", the model
    # reads that answer together with the original request.
     # Only the messages of the CURRENT request. request_start is 0 for the first
    # request and is moved forward by triage() when a new request begins.
    conversation = state["messages"][state.get("request_start", 0):]

        # The official application names, read from Neo4j. Without this list the model
    # writes the user's words ("mailbox"), which never match "Webmail & Calendar".
    apps = ", ".join(knowledge.list_applications())

    extracted = llm.invoke(
        [SystemMessage(content=(
            "Extract the IT support request fields. Use null when a fact is not stated. "
            f"If the request concerns one of these company applications, set `application` to its "
            f"EXACT name from this list: {apps}. Otherwise write what the user said."
        ))]
        + conversation
    )

    # .model_dump() turns the Pydantic object into a plain dict. We store dicts
    # because the Postgres checkpointer must be able to save the state.
    new = extracted.model_dump()

    # Facts we already knew from an earlier round (empty dict on the first pass).
    old = state.get("fields") or {}

    # Merge: for every field keep the new value if the model found one,
    # otherwise keep what we knew before. This stops a clarification answer from
    # wiping earlier facts, e.g. the application, when the model returns null for them.
    merged = {key: new.get(key) or old.get(key) for key in new}

    # Return ONLY the keys this node changes:
    #   fields  -> the merged facts
    #   missing -> which essential facts are still empty (from rules.py)
    return {"fields": merged, "missing": missing_fields(merged)}

# clarification
def clarify(state: HelpdeskState) -> dict:
    """ask the user for missing facts, pause, then resume with the answer."""

    # Build the question from the names of the missing facts,
    # e.g. ["device", "office"] -> "... please tell me your device, office."
    question = "I need a bit more information: please tell me your " + ", ".join(state["missing"]) + "."

    # PAUSE HERE. The dict goes to the caller (Chainlit) so it can show the question.
    # "type" lets the UI tell this pause apart from the approval pause later.
    # When the UI resumes with Command(resume="company laptop, Athens"),
    # interrupt() returns that text and execution continues on the next line.
    # NOTE: on resume this whole function runs again from the top, so nothing
    # with side effects may happen above this line.
    answer = interrupt({"type": "clarify", "question": question})

    return {
        # Record both sides of the exchange so the next extraction sees them.
        # add_messages appends these; it does not replace the history.
        "messages": [AIMessage(content=question), HumanMessage(content=str(answer))],
        # Count the round. The router in 5i stops asking after 2 rounds, so a user
        # who never gives the details cannot trap us in an endless loop.
        "clarify_rounds": state.get("clarify_rounds", 0) + 1,
    }

#context gathering
def lookup_employee(state: HelpdeskState) -> dict:
    """Directory record from Neo4j (None if the employee is unknown)."""

    # The extracted name or email; the .get chain avoids a crash if fields is empty.
    who = (state.get("fields") or {}).get("employee")

    # No name -> nothing to look up. None makes rule 4 in rules.py escalate.
    # Otherwise ask the knowledge layer: {"name", "email", "team", "office"} or None.
    return {"employee": knowledge.get_employee(who) if who else None}


def check_outages(state: HelpdeskState) -> dict:
    """Dependencies and open outages from Neo4j (brief step 04)."""

    # The application the user named, e.g. "VPN".
    app = (state.get("fields") or {}).get("application")

    # The knowledge layer follows the dependency chain and returns the dict
    # described in knowledge.py. No application -> empty dict, so no outage matches.
    return {"services": knowledge.get_service_status(app) if app else {}}

# What to look up AFTER the action is chosen, so the policy that justifies the action is cited too.
# Action A (answer from policy) needs no extra search.
ACTION_POLICY_QUERY = {
    "B": "when an outage exists link the request to the outage instead of resetting",
    "C": "credential reset requires approval and identity verification",
    "D": "opening a support ticket",
    "E": "escalation to an engineer and security incidents",
}


def _newest_versions(found: list[dict]) -> list[dict]:
    """Keep only the chunks of the newest version of each policy, without duplicate chunks."""
    latest: dict[str, str] = {}
    for doc in found:
        key = doc.get("doc_id") or doc.get("title")
        latest[key] = max(latest.get(key, ""), doc.get("effective_date", ""))
    kept, seen = [], set()
    for doc in found:
        key = doc.get("doc_id") or doc.get("title")
        if doc.get("effective_date", "") == latest[key] and doc.get("text") not in seen:
            seen.add(doc.get("text"))
            kept.append(doc)
    return kept

def retrieve_policies(state: HelpdeskState) -> dict:
    """semantic policy search; when two versions exist the newer one wins."""

    # Build the search text from what the user is asking about.
    fields = state.get("fields") or {}
        # A how-to question is searched by its own words; a problem by what is affected.
    if fields.get("request_type") == "how_to":
        query = _request_text(state)
    else:
        query = f"{fields.get('application') or ''} {fields.get('symptom') or ''}".strip()

    # Ask the knowledge layer (pgvector). Each result is one chunk with its metadata:
    # doc_id, source, title, version, status, effective_date, text.
    found = knowledge.search_policies(query)

    # for every policy (doc_id) remember the NEWEST effective date seen.
    # `doc_id or title` is a fallback in case a result has no doc_id.
    latest: dict[str, str] = {}
    for doc in found:
        key = doc.get("doc_id") or doc.get("title")
        latest[key] = max(latest.get(key, ""), doc.get("effective_date", ""))

    # keep every chunk that belongs to that newest version.
    # An older version's chunks have an earlier date, so they are dropped here.
    kept = [
        doc
        for doc in found
        if doc.get("effective_date", "") == latest[doc.get("doc_id") or doc.get("title")]
    ]

    # Store the chunks. decide() will turn them into citations (source + date).
    return {"policies": _newest_versions(knowledge.search_policies(query))}

# decision
def decide(state: HelpdeskState) -> dict:
    """propose exactly one action using the rules."""

    fields = state.get("fields") or {}
    employee = state.get("employee")
    services = state.get("services") or {}

    # The rules in rules.py pick the action code and give a one-sentence reason.
    code, reason = choose_action(fields, employee, services, state.get("missing") or [])

        # Second search: the policy behind the CHOSEN action (e.g. POL-014 for B).
    # Merge with the first results, keeping only the newest version of each policy.
    policies = state.get("policies") or []
    if code in ACTION_POLICY_QUERY:
        policies = _newest_versions(policies + knowledge.search_policies(ACTION_POLICY_QUERY[code]))

    # For action B we also remember WHICH outage, so execute() can store its id.
    outages = matching_outages(fields, services) if code == "B" else []

    # cite the source document and its effective date.
    # Several chunks of the same document would produce duplicate citations,
    # so remember which (doc_id, version) pairs we already added.
    citations = []
    seen = set()
    for policy in policies:
        key = (policy.get("doc_id"), policy.get("version"))
        if key in seen:
            continue
        seen.add(key)
        citations.append(
            {
                "doc_id": policy.get("doc_id"),
                "title": policy.get("title"),
                "version": policy.get("version"),
                "source": policy.get("source"),
                "effective_date": policy.get("effective_date"),
            }
        )

        

    proposal = {
        # A random id created ONCE here and saved in the checkpoint. It becomes the
        # tickets.request_id, so a restart can never create a second ticket.
        "id": str(uuid4()),
        "action": code,                      # "A".."E"
        "label": ACTION_LABELS[code],        # human wording, shown on the approval screen
        "reason": reason,                    # why the rules chose it
        "employee": employee,                # who it is for (record from Neo4j)
        "fields": fields,                    # application, symptom, urgency, ...
        "linked_outage_id": outages[0].get("id") if outages else None,
        "citations": citations,              # source documents + effective dates
    }

    # Duplicate check (only for actions that would write a ticket).
    # Use the OFFICIAL application name from Neo4j ("Corporate VPN"), not the user's
    # wording ("VPN"), so the same problem matches even when it is phrased differently.
    application = services.get("application") or fields.get("application")
    proposal["application"] = application
    if requires_approval(code):
        proposal["existing_ticket"] = tickets.find_open_ticket(
            (employee or {}).get("employee_id"), application, code
        )

    # Only one key changes: the proposal. It waits in the state for approval.
    return {"proposal": proposal, "policies": policies}

# approval
def approval(state: HelpdeskState) -> dict:
    """show exactly what will run and wait for approve / reject."""

    # PAUSE HERE. The payload is what the UI shows: the full proposal
    # (action, reason, employee, outage, policy citations).
    # "type" lets the UI tell this pause apart from the clarification pause.
    # The graph stays paused, even across an application restart, until the UI
    # resumes it with Command(resume=...). interrupt() then returns that value.
    answer = interrupt({"type": "approval", "proposal": state["proposal"]})

    # Let the UI send either plain text or a small dict, e.g. {"approved": True}.
    if isinstance(answer, dict):
        answer = answer.get("approved", answer.get("decision"))

    # EXPLICIT approval only. These exact answers mean yes; ANYTHING else
    # (None, "no", "reject", a typo) counts as a rejection. The safe default is "no".
    approved = answer is True or str(answer).strip().lower() in ("approved", "approve", "yes", "true")

    # Store the decision. The router in 5i reads it to choose execute or reject.
    return {"decision": "approved" if approved else "rejected"}

# outcomes
def execute(state: HelpdeskState) -> dict:
    """run the approved action (a simulated ticket) exactly once."""

    # Everything we need was saved in the proposal by decide().
    proposal = state["proposal"]
    employee = proposal.get("employee") or {}
    fields = proposal.get("fields") or {}

    # One readable line for the policy_citation column,
    # e.g. "POL-002 v2.0 (effective 2026-06-01); POL-001 v1.0 (effective 2025-02-01)".
    # `or None` stores NULL when no policy was found.
    citation = "; ".join(
        f"{c.get('doc_id')} v{c.get('version')} (effective {c.get('effective_date')})"
        for c in proposal.get("citations", [])
    ) or None

    # The write. proposal["id"] is the idempotency key: if this node runs a second
    # time (after a restart), the insert does nothing and we get the same ticket back.
    result = tickets.create_ticket(
        request_id=proposal["id"],
        # employee_id is NOT NULL in the table. For action E the employee may be
        # unknown (that is why we escalated), so use a clear placeholder.
        employee_id=employee.get("employee_id") or "UNKNOWN",
        # The same official name decide() used for the duplicate check.
        application=proposal.get("application") or fields.get("application"),
        symptom=fields.get("symptom"),
        action=proposal["action"],
        linked_outage_id=proposal.get("linked_outage_id"),
        # We do not know the approver's identity yet; the Interface role can supply it.
        approved_by="chat-user",
        policy_citation=citation,
    )

    # Confirm the result to the user and keep it in the state.
    message = f"Done. {proposal['label']} (ticket #{result['ticket_id']}, status: {result['status']})."
    return {"result": result, "messages": [AIMessage(content=message)]}

def already_open(state: HelpdeskState) -> dict:
    """The same problem already has an open ticket: tell the user, create nothing."""

    proposal = state["proposal"]
    existing = proposal["existing_ticket"]
    message = (
        f"You already have an open ticket for this: #{existing['ticket_id']} "
        f"({existing['action']}, {proposal.get('application')}). "
        "I did not create a new one."
    )
    return {"result": existing, "messages": [AIMessage(content=message)]}


def reject(state: HelpdeskState) -> dict:
    """A rejected action must never execute: just confirm that nothing was done."""

    # No database write, no ticket. We only add a message to the conversation.
    return {"messages": [AIMessage(content="Understood. I did not run anything and no ticket was created.")]}


def respond_answer(state: HelpdeskState) -> dict:
    """Action A: answer from the retrieved policy text only. No approval, no side effects."""

    proposal = state["proposal"]
    policies = state.get("policies") or []

    # Nothing was retrieved -> say so honestly instead of letting the model guess.
    if not policies:
        return {"messages": [AIMessage(content="I could not find a policy that answers this, so I cannot answer it yet.")]}

    # Give the model ONLY the retrieved policy text as its source material.
    # Each block is labelled with its document so the model can refer to it.
    context = "\n\n".join(
        f"[{p.get('doc_id')} v{p.get('version')}, effective {p.get('effective_date')}]\n{p.get('text')}"
        for p in policies
    )

    # Plain free-text call (no structured output needed for a written answer).
    reply = chat_model().invoke(
        [
            SystemMessage(
                content="You are an IT support assistant. Answer the user's question using ONLY the "
                "policy text below. If the text does not contain the answer, say so. Be concise.\n\n"
                + context
            ),
            # The user's latest question.
            HumanMessage(content=_last_human_text(state)),
        ]
    )

    # Citations come from our own proposal, not from the model, so they cannot be invented.
    sources = "; ".join(
        f"{c.get('doc_id')} v{c.get('version')} ({c.get('source')}, effective {c.get('effective_date')})"
        for c in proposal.get("citations", [])
    )

    # EV09: tell the user when the directory could not place them, instead of staying silent.
    # Only when they actually gave a name; an anonymous how-to question needs no note.
    employee = proposal.get("employee")
    named = (proposal.get("fields") or {}).get("employee")
    note = ""
    if named and not employee:
        note = f"\n\nNote: I could not find \"{named}\" in the employee directory."
    elif employee and not employee.get("team"):
        note = f"\n\nNote: I could not find a team for {employee.get('name')} in the directory, so the team is unknown."

    return {"messages": [AIMessage(content=f"{reply.content}\n\nSources: {sources}{note}")]}


# follow-ups
class Triage(BaseModel):
    """The model's structured answer when it classifies a message."""

    kind: Literal["followup", "new_request"] = Field(
        description="followup: a question about the previous request, decision or outage; "
        "new_request: a different IT problem."
    )


def triage(state: HelpdeskState) -> dict:
    """Runs only when a request already exists: is the new message a follow-up or a new problem?"""

    # Remind the model what the previous request was, so it can judge the new message.
    previous = f"Previous request: {state.get('fields')}. Proposed action: {(state.get('proposal') or {}).get('label')}."

    # A model that must answer in the Triage shape (followup or new_request).
    result = structured(Triage).invoke(
        [
            SystemMessage(content="Classify the user's latest message. " + previous),
            HumanMessage(content=_last_human_text(state)),
        ]
    )

    # Follow-up: nothing to change. The router sends us to answer_followup.
    if result.kind == "followup":
        return {}

    # New request: wipe everything that belonged to the old one, so facts from the
    # previous problem cannot leak into the new one. The router sees the empty
    # `fields` and sends us to extract.
    return {
        "fields": {}, "missing": [], "clarify_rounds": 0, "employee": None,
        "services": {}, "policies": [], "proposal": None, "decision": None, "result": None,
        # The new request starts at the user's newest message; older messages are ignored by extract.
        "request_start": _last_human_index(state),
    }

def answer_followup(state: HelpdeskState) -> dict:
    """Answer a follow-up from saved state, calling read-only tools when it needs fresh facts."""

    # Everything the graph already knows about the request, as plain text for the model.
    context = (
        f"Extracted fields: {state.get('fields')}\n"
        f"Employee record: {state.get('employee')}\n"
        f"Services and outages: {state.get('services')}\n"
        f"Policies found: {state.get('policies')}\n"
        f"Proposal: {state.get('proposal')}\n"
        f"Decision: {state.get('decision')}\n"
        f"Result: {state.get('result')}"
    )

    # bind_tools tells the model which functions it MAY call. These are the three
    # read-only lookups from knowledge.py; none of them can change anything.
    llm = chat_model().bind_tools(knowledge.TOOLS)

    reply = llm.invoke(
        [
            SystemMessage(
                content="You are an IT support assistant answering a follow-up question. "
                "Use the saved context below. If it lacks a fact you need (for example which "
                "teams an outage affects), call a tool. Cite policy documents with their "
                "effective dates. If you cannot find the answer, say so; never guess.\n\n" + context
            )
        ]
        + state["messages"]
    )

    # If the model asked for a tool, `reply` carries tool_calls. The graph
    # routes those to a ToolNode, then back here so the model can use the result.
    return {"messages": [reply]}

# routers
# Each router returns the NAME of the next node (the name used in builder.py).

def route_entry(state: HelpdeskState) -> str:
    """First step of every run: a request already exists -> triage, otherwise start extracting."""
    # A saved proposal means an earlier request in this conversation finished its decision.
    return "triage" if state.get("proposal") else "extract"


def route_after_triage(state: HelpdeskState) -> str:
    """New request -> extract; follow-up -> answer it."""
    # triage() emptied `fields` for a new request and left them alone for a follow-up,
    # so an empty `fields` is the signal.
    return "extract" if not state.get("fields") else "answer_followup"


def route_after_extract(state: HelpdeskState) -> str:
    """Ask the user while facts are missing, but only up to MAX_CLARIFY_ROUNDS times."""
    if state.get("missing") and state.get("clarify_rounds", 0) < MAX_CLARIFY_ROUNDS:
        return "clarify"
    # Either nothing is missing, or we asked enough times. If facts are still missing
    # here, choose_action() rule 1 escalates (E) instead of guessing.
    return "lookup_employee"


def route_after_decide(state: HelpdeskState) -> str:
    """Open ticket already exists -> say so; B-E need approval; action A answers directly."""
    proposal = state["proposal"]
    if proposal.get("existing_ticket"):
        return "already_open"
    return "approval" if requires_approval(proposal["action"]) else "respond_answer"


def route_after_approval(state: HelpdeskState) -> str:
    """Only an explicit approval executes. Everything else is a rejection."""
    return "execute" if state.get("decision") == "approved" else "reject"


def route_after_followup(state: HelpdeskState) -> str:
    """If the model asked for a tool, run it; otherwise the answer is final."""
    last = state["messages"][-1]
    # tool_calls is a (possibly empty) list on the model's reply; non-empty = "call a tool".
    return "followup_tools" if getattr(last, "tool_calls", None) else END


# def chatbot(state: HelpdeskState):
#     """Pass the conversation to the LLM and return its reply."""
#     load_dotenv()

#     llm = init_chat_model("azure_openai:gpt-4.1-mini")

#     response = llm.invoke(state["messages"])

#     return {"messages": [response]}