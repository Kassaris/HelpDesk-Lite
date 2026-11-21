"""Postgres checkpointer: lets a paused request survive an application restart.

The checkpointer stores the graph state per thread_id after every step. After a
restart the UI calls the graph again with the SAME thread_id and LangGraph
continues from the saved checkpoint, including a pending approval pause.
"""

import asyncio
import os

from dotenv import load_dotenv
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .builder import build_graph

load_dotenv()


def _dsn() -> str:
    return (
        f"postgresql://{os.getenv('POSTGRES_USER', 'helpdesk')}:{os.getenv('POSTGRES_PASSWORD', 'helpdesk')}"
        f"@{os.getenv('POSTGRES_HOST', 'localhost')}:{os.getenv('POSTGRES_PORT', '5432')}"
        f"/{os.getenv('POSTGRES_DB', 'helpdesk')}"
    )


async def make_checkpointer() -> AsyncPostgresSaver:
    """Open a connection pool, create the checkpoint tables if needed, return the saver."""

    # autocommit=True saves each write immediately; dict_row is required by AsyncPostgresSaver.
    # open=False + await pool.open() is the correct way to open an async pool.
    pool = AsyncConnectionPool(
        _dsn(), open=False, kwargs={"autocommit": True, "row_factory": dict_row}
    )
    await pool.open()

    saver = AsyncPostgresSaver(pool)
    await saver.setup()  # CREATE TABLE IF NOT EXISTS for the checkpoint tables
    return saver

# One shared graph per process. Building it opens database connections, so we do it once.
_graph = None
_lock = asyncio.Lock()


async def get_graph():
    """Return the compiled graph wired to the Postgres checkpointer (built on first use)."""
    global _graph
    # The lock makes two simultaneous first calls wait for each other,
    # so the graph is built only once.
    async with _lock:
        if _graph is None:
            _graph = build_graph(await make_checkpointer())
    return _graph


async def pending_interrupt(graph, config: dict):
    """Return the payload the conversation is waiting on, or None if nothing is pending.

    The Interface calls this after a restart (or on "continue my request") to learn
    whether to show the clarification question or the Approve / Reject buttons again.
    """
    # The saved snapshot for this thread_id. Each pending task lists its interrupts.
    snapshot = await graph.aget_state(config)
    for task in snapshot.tasks:
        for pending in task.interrupts:
            return pending.value  # {"type": "approval", "proposal": ...} or {"type": "clarify", ...}
    return None