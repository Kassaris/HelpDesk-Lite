"""User accounts: password hashing and the login check against the Postgres `users` table."""

import asyncio

import bcrypt
import psycopg

from helpdesk_lite.graph.runtime import _dsn

# bcrypt only looks at the first 72 bytes of a password, and bcrypt 5 raises an error above that.
MAX_PASSWORD_BYTES = 72


def normalize(username: str) -> str:
    """One spelling per user: "  Nikos " and "nikos" are the same login."""
    return username.strip().lower()


def hash_password(password: str) -> str:
    """Return the bcrypt hash to store. A new random salt is built into every hash."""
    data = password.encode("utf-8")
    if len(data) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password is longer than {MAX_PASSWORD_BYTES} bytes.")
    return bcrypt.hashpw(data, bcrypt.gensalt()).decode("utf-8")


def check_password(password: str, password_hash: str) -> bool:
    """True if the password matches the stored hash."""
    data = password.encode("utf-8")
    if len(data) > MAX_PASSWORD_BYTES:
        return False
    return bcrypt.checkpw(data, password_hash.encode("utf-8"))


async def authenticate(username: str, password: str) -> dict | None:
    """Return {"employee_id", "username"} for a correct login, otherwise None."""
    async with await psycopg.AsyncConnection.connect(_dsn()) as conn:
        cur = await conn.execute(
            "SELECT employee_id, username, password_hash FROM users WHERE username = %s",
            (normalize(username),),
        )
        row = await cur.fetchone()

    if row is None:
        return None
    employee_id, stored_username, password_hash = row

    # bcrypt is deliberately slow (~0.2 s), so run it in a thread to keep the app responsive.
    if not await asyncio.to_thread(check_password, password, password_hash):
        return None
    return {"employee_id": employee_id, "username": stored_username}
