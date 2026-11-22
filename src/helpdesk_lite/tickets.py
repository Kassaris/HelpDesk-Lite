"""The simulated ticketing table in PostgreSQL

The table itself is created by docker/postgres/02-init_tickets.sql, so this file
only INSERTS. create_ticket() is idempotent: the same request_id never creates
a second row, which is what stops a restart from executing an action twice.
"""

import os

import psycopg
from dotenv import load_dotenv 

load_dotenv()

ACTION_NAMES = {
    "A": "ANSWER",
    "B": "LINK_OUTAGE",
    "C": "RESET_CREDENTIALS",
    "D": "OPEN_TICKET",
    "E": "ESCALATE",
}


def _dsn() -> str:
    """Build the connection string from the same .env variables as docker-compose."""
    return (
        f"postgresql://{os.getenv('POSTGRES_USER', 'helpdesk')}:{os.getenv('POSTGRES_PASSWORD', 'helpdesk')}"
        f"@{os.getenv('POSTGRES_HOST', 'localhost')}:{os.getenv('POSTGRES_PORT', '5432')}"
        f"/{os.getenv('POSTGRES_DB', 'helpdesk')}"
    )


def create_ticket(
    request_id: str,
    employee_id: str,
    application: str | None,
    symptom: str | None,
    action: str,
    linked_outage_id: str | None,
    approved_by: str,
    policy_citation: str | None,
) -> dict:
    """Insert the ticket once; if the request_id already exists, return the existing row."""

    # autocommit=True saves the insert immediately, so a crash right after cannot lose it.
    with psycopg.connect(_dsn(), autocommit=True) as conn:
        # ON CONFLICT (request_id) DO NOTHING: a second call with the same
        # request_id inserts nothing instead of failing or duplicating.
        conn.execute(
            "INSERT INTO tickets "
            "(request_id, employee_id, application, symptom, action, "
            " linked_outage_id, approved_by, policy_citation) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (request_id) DO NOTHING",
            (request_id, employee_id, application, symptom, ACTION_NAMES[action],
             linked_outage_id, approved_by, policy_citation),
        )
        # Read the row back (the new one, or the one that already existed).
        row = conn.execute(
            "SELECT ticket_id, action, status FROM tickets WHERE request_id = %s",
            (request_id,),
        ).fetchone()

    return {"ticket_id": row[0], "action": row[1], "status": row[2]}


def find_open_ticket(employee_id: str, application: str | None, action: str) -> dict | None:
    """Return the open ticket for the same employee, application and action, or None.

    "Same problem" = same employee_id + same application + same action, while the
    ticket is still 'open'. decide() calls this BEFORE approval, so the user is told
    about the existing ticket instead of being asked to approve a duplicate.
    """

    # An unknown employee or application cannot be matched safely: two different
    # people without a directory record must not share one ticket.
    if not employee_id or employee_id == "UNKNOWN" or not application:
        return None

    with psycopg.connect(_dsn(), autocommit=True) as conn:
        row = conn.execute(
            "SELECT ticket_id, action, status FROM tickets "
            "WHERE employee_id = %s AND application = %s AND action = %s AND status = 'open' "
            "ORDER BY ticket_id LIMIT 1",
            (employee_id, application, ACTION_NAMES[action]),
        ).fetchone()

    return {"ticket_id": row[0], "action": row[1], "status": row[2]} if row else None
