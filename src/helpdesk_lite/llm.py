"""Model interface (LangChain Core). One model for the whole graph."""

import os                       # reads settings from environment variables
from functools import lru_cache  # remembers the result so the model is built only once

from dotenv import load_dotenv   # copies .env lines into environment variables
from langchain.chat_models import init_chat_model
from pydantic import BaseModel

load_dotenv()  # load .env once, when this file is first imported


MODEL = os.getenv("MODEL") #or f"azure_openai:{os.getenv('AZURE_OPENAI_DEPLOYMENT_NAME', 'gpt-4.1-mini')}"


@lru_cache  # the first call builds the model, later calls return the same object
def chat_model():
    """The one chat model shared by every node (temperature=0: stable answers)."""
    return init_chat_model(MODEL, temperature=0)


def structured(schema: type[BaseModel]):
    """Model that returns a validated Pydantic object instead of free text."""
    model = chat_model()
    # Claude models reject forced tool calls, so use JSON-schema mode for them.
    # if MODEL.startswith("anthropic:"):
    #     return model.with_structured_output(schema, method="json_schema")
    return model.with_structured_output(schema)