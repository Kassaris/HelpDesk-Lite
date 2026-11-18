import os
from dotenv import load_dotenv
from langchain.chat_models import init_chat_model
from .state import HelpdeskState

def chatbot(state: HelpdeskState):
    """Pass the conversation to the LLM and return its reply."""
    load_dotenv()

    llm = init_chat_model("azure_openai:gpt-4.1-mini")

    response = llm.invoke(state["messages"])

    return {"messages": [response]}