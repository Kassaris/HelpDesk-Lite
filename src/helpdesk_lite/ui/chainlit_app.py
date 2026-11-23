"""Chainlit chat interface for the HelpDesk Lite graph.

Two kinds of pause can come back from the graph:
  * "clarify"  -> show the question; the user's NEXT message answers it.
  * "approval" -> show the proposal with Approve / Reject buttons.
"""

import logging
#from uuid import uuid4

import chainlit as cl
from langchain_core.messages import AIMessageChunk, HumanMessage
from langgraph.types import Command

from helpdesk_lite.auth.users import authenticate
from helpdesk_lite.graph.runtime import get_graph, pending_interrupt
logger = logging.getLogger(__name__)


@cl.password_auth_callback
async def auth(username: str, password: str):
    """Login: username + personal password, checked against the `users` table. None = rejected."""
    try:
        account = await authenticate(username, password)
    except Exception:
        # A database problem must never let anyone in.
        logger.exception("Login check failed")
        return None
    if account is None:
        return None
    # identifier is the normalized username, so the graph thread_id stays the same on every login.
    return cl.User(
        identifier=account["username"],
        metadata={"employee_id": account["employee_id"]},
    )


def _config() -> dict:
    """The graph config for this user: the thread_id is the key to their saved state."""
    user = cl.user_session.get("user")
    return {"configurable": {"thread_id": f"user-{user.identifier}"}}

@cl.on_chat_start
async def start():
    """Runs on every page load, refresh and reconnect: look for unfinished work first."""
    cl.user_session.set("awaiting_clarify", False)
    config = _config()
    graph = await get_graph()

    # Is this user's saved conversation waiting for a clarification or an approval?
    if await pending_interrupt(graph, config):
        await cl.Message(content="Welcome back. You have an unfinished request.").send()
        # Input None = "continue from the saved checkpoint". The paused node asks again,
        # and _drive() shows the question or the Approve / Reject buttons.
        await _drive(None, config)
        return

    await cl.Message(content="Hi! I'm HelpDesk Lite. Describe your IT problem.").send()


def _describe(proposal: dict) -> str:
    """Turn the proposal dict into the text shown next to the buttons."""
    fields = proposal.get("fields") or {}
    employee = proposal.get("employee") or {}
    lines = [
        f"**Proposed action {proposal['action']}: {proposal['label']}**",
        "",
        proposal["reason"],
        "",
        f"- Employee: {employee.get('name') or fields.get('employee')} ({employee.get('team')})",
        f"- Application: {fields.get('application')}",
        f"- Symptom: {fields.get('symptom')}",
    ]
    if proposal.get("linked_outage_id"):
        lines.append(f"- Linked outage: {proposal['linked_outage_id']}")
    for cite in proposal.get("citations", []):
        lines.append(f"- Policy: {cite['title']} v{cite['version']} (effective {cite['effective_date']})")
    return "\n".join(lines)


# Only these nodes write the answer the user reads. Other nodes also call the LLM
# (extract, triage), but that output is internal and must not appear on screen.
STREAM_NODES = {"respond_answer", "answer_followup"}


async def _run(graph, graph_input, config):
    """Like graph.ainvoke, but shows the answer's words on screen as the LLM writes them.

    Returns (result, streamed):
      * result   - the same dict ainvoke returns (final state, plus "__interrupt__" when paused)
      * streamed - the Chainlit message that received the words, or None if nothing was streamed
    """
    streamed = None
    result = {}
    async for mode, data in graph.astream(
        graph_input, config, stream_mode=["messages", "updates", "values"]
    ):
        if mode == "messages":
            chunk, metadata = data
            # AIMessageChunk = a piece of text coming from the LLM right now.
            # (Complete AIMessages written by nodes also pass here; they are shown at the end.)
            if (
                isinstance(chunk, AIMessageChunk)
                and metadata.get("langgraph_node") in STREAM_NODES
                and isinstance(chunk.content, str)
                and chunk.content
            ):
                if streamed is None:
                    streamed = cl.Message(content="")
                await streamed.stream_token(chunk.content)
        elif mode == "values":
            result = dict(data)  # the latest full state
        elif mode == "updates" and "__interrupt__" in data:
            result["__interrupt__"] = data["__interrupt__"]  # the graph paused
    return result, streamed


async def _drive(graph_input, config):
    """Run the graph, then handle every pause until it finishes or needs the user to type."""
    graph = await get_graph()
    result, streamed = await _run(graph, graph_input, config)

    # While the graph is paused, "__interrupt__" is present in the result.
    while "__interrupt__" in result:
        pause = result["__interrupt__"][0].value

        if pause["type"] == "clarify":
            # Show the question and stop. The user's next message resumes the graph.
            cl.user_session.set("awaiting_clarify", True)
            await cl.Message(content=pause["question"]).send()
            return

        if pause["type"] == "approval":
            # Show the proposal and wait for a click (up to 24 hours).
            choice = await cl.AskActionMessage(
                content=_describe(pause["proposal"]),
                actions=[
                    cl.Action(name="approve", payload={}, label="Approve"),
                    cl.Action(name="reject", payload={}, label="Reject"),
                ],
                timeout=86400,
            ).send()
            # Only an explicit click on Approve counts. No click = rejected (safe default).
            decision = "approved" if choice and choice.get("name") == "approve" else "rejected"
            result, streamed = await _run(graph, Command(resume=decision), config)

    # No more pauses: the last message is the assistant's final reply.
    final = str(result["messages"][-1].content)
    if streamed:
        # The words are already on screen. Replace them with the final text, because
        # respond_answer adds the "Sources:" line after the LLM has finished.
        streamed.content = final
        await streamed.send()
    else:
        # Fixed replies (ticket created, rejected, ...) do not come from the LLM: show at once.
        await cl.Message(content=final).send()


@cl.on_message
async def on_message(message: cl.Message):
    """Route each user message: an answer to a clarification, or a new message."""
    config = _config()
    try:
        if cl.user_session.get("awaiting_clarify"):
            # The graph is paused on a question: this message is the answer.
            cl.user_session.set("awaiting_clarify", False)
            await _drive(Command(resume=message.content), config)
        else:
            await _drive({"messages": [HumanMessage(content=message.content)]}, config)
    except Exception:
        logger.exception("Error while processing chat message")
        await cl.Message(content="Sorry, something went wrong. Please try again.").send()