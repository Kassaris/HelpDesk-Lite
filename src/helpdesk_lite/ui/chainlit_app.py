"""Chainlit chat interface for the HelpDesk Lite graph.

Two kinds of pause can come back from the graph:
  * "clarify"  -> show the question; the user's NEXT message answers it.
  * "approval" -> show the proposal with Approve / Reject buttons.
"""

import logging
from uuid import uuid4

import chainlit as cl
from langchain_core.messages import HumanMessage
from langgraph.types import Command  # Command(resume=...) continues a paused graph

from helpdesk_lite.graph.runtime import get_graph  # graph wired to the Postgres checkpointer

logger = logging.getLogger(__name__)


@cl.on_chat_start
async def start():
    """A new chat window = a new conversation = a new thread_id."""
    # The thread_id is the key the checkpointer files this conversation under.
    cl.user_session.set("thread_id", str(uuid4()))
    # Not waiting for a clarification answer yet.
    cl.user_session.set("awaiting_clarify", False)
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


async def _drive(graph_input, config):
    """Run the graph, then handle every pause until it finishes or needs the user to type."""
    graph = await get_graph()
    result = await graph.ainvoke(graph_input, config)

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
            result = await graph.ainvoke(Command(resume=decision), config)

    # No more pauses: the last message is the assistant's final reply.
    await cl.Message(content=str(result["messages"][-1].content)).send()


@cl.on_message
async def on_message(message: cl.Message):
    """Route each user message: an answer to a clarification, or a new message."""
    config = {"configurable": {"thread_id": cl.user_session.get("thread_id")}}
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