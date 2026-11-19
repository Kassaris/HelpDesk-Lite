"""Pure decision rules: no LLM, no database, no side effects.

The graph nodes gather the facts; this file only decides what to do with them.
Because these are plain functions, they are easy to unit-test.
"""
from typing import Optional 

# --- which facts we must know before we can act (brief step 02) ---------------

# For a real problem ("my VPN is broken") we need all five facts.
# The demo message never says device or office, so the assistant must ASK.
ESSENTIAL_FIELDS_PROBLEM = ["employee", "application", "symptom", "device", "office"]

# For a how-to question ("how do I install the VPN?") we need much less,
# because nobody's account or device is being touched.
ESSENTIAL_FIELDS_HOWTO = ["application", "symptom"]


# --- words that mean "this is an account / credential problem" ----------------

# A tuple (round brackets) because this list never changes while the app runs.
# Rule 5 looks for these words in the symptom text.
CREDENTIAL_KEYWORDS = (
    "password", "login", "log in", "sign in", "locked", "credential",
    "mfa", "reset", "access denied", "can't access", "cannot access",
)


def missing_fields(fields: dict) -> list[str]:
    """Return the names of essential facts that are still empty.
    `fields` is the dict stored in the graph state (a RequestFields turned into
    a dict), e.g. {"employee": "Ana", "device": None, ...}.
    """
    # Pick which list of required facts applies to this kind of request.
    # .get() returns None instead of crashing if request_type was never set.
    required = (
        ESSENTIAL_FIELDS_HOWTO
        if fields.get("request_type") == "how_to"
        else ESSENTIAL_FIELDS_PROBLEM
    )

    # Walk through the required names and keep only the ones with no usable value.
    # `fields.get(name) or ""` turns None into "" so .strip() never fails;
    # .strip() removes spaces, so "   " also counts as empty.
    result = []
    for name in required:
        if not (fields.get(name) or "").strip():
            result.append(name)
    return result

# --- which actions are allowed to run on their own ----------------------------

# The five actions are: A answer, B link outage, C reset, D ticket, E escalate.
# B, C, D and E all change something (a ticket row, an account, an escalation),
# so a human must approve them first. A only shows text and changes nothing.
# A set ({...}) is used because we only ever ask "is this action in here?",
# and a set answers that quickly and cannot hold duplicates.
ACTIONS_NEEDING_APPROVAL = {"B", "C", "D", "E"}


def requires_approval(action: str) -> bool:
    """True when the proposed action must pause for a human decision.
    Everything that changes an account or creates a ticket needs explicit approval."""
    # `in` checks membership: "C" in the set -> True, "A" in the set -> False.
    return action in ACTIONS_NEEDING_APPROVAL

def matching_outages(fields: dict, services: dict) -> list[dict]:
    """Return open outages that hit the user's application or anything it depends on."""

    # Build the set of "affected" service names.
    #  - the application itself, e.g. "VPN"
    #  - plus everything it depends on, e.g. "Identity Provider"
    # `or ""` guards against the application being None.
    names = {fields.get("application") or ""} | set(services.get("dependencies", []))

    # Lower-case everything so "vpn" and "VPN" match, and drop empty strings.
    affected = {name.lower() for name in names if name}

    # Keep only outages that are:
    #   1. still open (a closed outage no longer explains today's problem), and
    #   2. on a service that is in the affected set.
    # .get("status", "open") treats a missing status as open, the safe assumption.
    return [
        outage
        for outage in services.get("outages", [])
        if outage.get("status", "open") == "open"
        and (outage.get("service") or "").lower() in affected
    ]

def choose_action(
    fields: dict,               # the extracted facts (application, symptom, ...)
    employee: Optional[dict],   # directory record from Neo4j, or None if not found
    services: dict,             # dependencies + outages from Neo4j
    missing: list[str],         # essential facts still empty (from missing_fields)
) -> tuple[str, str]:
    """Pick exactly one action code (A-E) and a one-sentence reason."""

    # Rule 1: essential facts are still missing -> escalate (E).
    # By the time we get here the graph has already asked the user (and given up
    # after the allowed number of questions), so a human must take over.
    if missing:
        return "E", f"Essential details are still missing ({', '.join(missing)}), so a human should follow up."

    # Rule 2: a how-to question -> answer from policy only (A).
    # Nothing is being changed, so no outage check or approval is needed.
    if fields.get("request_type") == "how_to":
        return "A", "This is a how-to question; the policy answers it."

    # Rule 3: an open outage explains the symptom -> link to it (B).
    # IMPORTANT: this check must come BEFORE the credential rule (added next).
    # The demo user wrote "Can you reset my access?", but the VPN depends on an
    # identity provider that is down. A reset would not help, and the brief
    # says to link the outage INSTEAD of proposing a reset.
    outages = matching_outages(fields, services)
    if outages:
        first = outages[0]  # link to the first one; the proposal shows its id and title
        return "B", f"Open outage {first.get('id')} ({first.get('title')}) explains this; a reset would not help."

    # Rule 4: the employee is not in the directory, or has no team -> escalate (E).
    # The dataset has one employee whose team is missing from the graph. We
    # cannot safely reset an account we cannot identify, so an engineer verifies.
    # `not employee` catches None (not found); `not employee.get("team")` catches
    # a record that exists but has no team.
    if not employee or not employee.get("team"):
        return "E", "The employee or their team is not in the directory, so an engineer must verify them."
    
    # Rule 5: the symptom looks like a credential problem -> reset credentials (C).
    # We only get here when NO outage explains the problem (rule 3 came first).
    # Build one lower-case string from the symptom and application so the
    # comparison ignores capital letters.
    text = f"{fields.get('symptom') or ''} {fields.get('application') or ''}".lower()
    # any(...) is True if at least one keyword appears anywhere in the text.
    if any(word in text for word in CREDENTIAL_KEYWORDS):
        return "C", "No outage found and the symptom points to a credential problem."

    # Rule 6: nothing else matched -> open a normal ticket (D).
    # This is the safe default: a human will look at it, and nothing is changed
    # on an account before they do.
    return "D", "No outage or credential cause found, so a ticket is opened."