"""Minimal Chainlit interface for the LangGraph chatbot."""

import logging
from uuid import uuid4

import chainlit as cl
from langchain_core.messages import HumanMessage

from helpdesk_lite.graph.builder import build_graph


logger = logging.getLogger(__name__)

graph = build_graph()


@cl.on_chat_start
async def start():
    """Initialize a new conversation."""

    thread_id = str(uuid4())
    cl.user_session.set("thread_id", thread_id)

    # await cl.Message(
    #     content="Hi! I'm HelpDesk Lite. How can I help you?"
    # ).send()


@cl.on_message
async def on_message(message: cl.Message):
    """Send the user's message to LangGraph and display the response."""

    thread_id = cl.user_session.get("thread_id")

    config = {
        "configurable": {
            "thread_id": thread_id
        }
    }

    try:
        result = await graph.ainvoke(
            {
                "messages": [
                    HumanMessage(content=message.content)
                ]
            },
            config=config,
        )

        answer = result["messages"][-1].content

        await cl.Message(content=str(answer)).send()

    except Exception:
        logger.exception("Error while processing chat message")

        await cl.Message(
            content="Sorry, something went wrong. Please try again."
        ).send()