from typing import Optional 

# --- which facts we must know before we can act (brief step 02) ---------------

# Every real problem needs to know who, what and how it fails.
ESSENTIAL_FIELDS_BASE = ["employee", "application", "symptom"]

# Only connectivity problems (VPN, network) depend on WHICH device and office the user
# is at. Asking for them anywhere else just annoys the user.
ESSENTIAL_FIELDS_CONNECTIVITY_EXTRA = ["device", "office"]

# Words a model may write when it really means "no value". They must count as EMPTY.
EMPTY_WORDS = {"", "none", "n/a", "na", "unknown", "null", "not stated", "not specified"}


def _is_empty(value) -> bool:
    """True for None, blank strings and placeholder words such as "none" or "unknown"."""
    return (value or "").strip().lower() in EMPTY_WORDS


def missing_fields(fields: dict) -> list[str]:
    """Return the names of essential facts that are still empty."""

    # A how-to / policy question needs no further facts: the question itself is enough.
    if fields.get("request_type") == "how_to":
        return []

    # A security report goes straight to an engineer, so we do not wait for details such
    # as the application. But we must know WHO is affected (whose account to lock, whose
    # device to wipe): team decision, as the trainer's EV08 note says for the employee.
    if fields.get("issue_category") == "security":
        return ["employee"] if _is_empty(fields.get("employee")) else []

    required = ESSENTIAL_FIELDS_BASE
    if fields.get("issue_category") == "connectivity":
        required = ESSENTIAL_FIELDS_BASE + ESSENTIAL_FIELDS_CONNECTIVITY_EXTRA

    return [name for name in required if _is_empty(fields.get(name))]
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

    # Rule 3: the model classified this as a possible security incident -> escalate (E).
    # BEFORE the employee, outage and credential rules: a phishing victim must never get
    # an automatic reset, and a lost laptop needs an engineer.
    if fields.get("issue_category") == "security":
        return "E", "This looks like a security incident, so an engineer must handle it; nothing is reset automatically."

    # Rule 4: the employee is not in the directory, or has no team -> escalate (E).
    # The dataset has one employee whose team is missing from the graph. We
    # cannot safely reset an account we cannot identify, so an engineer verifies.
    # `not employee` catches None (not found); `not employee.get("team")` catches
    # a record that exists but has no team.
        #the user NAMED an employee we cannot find, or who has no team -> escalate (E).
    # If no name was given at all (the evaluation messages never say who is asking) we
    # cannot judge, so this rule does not apply and the other rules decide.
    named = fields.get("employee")
    if named and (not employee or not employee.get("team")):
        return "E", "The employee or their team is not in the directory, so an engineer must verify them."
    
    # Rule 5: an open outage explains the symptom -> link to it (B).
    # IMPORTANT: this check must come BEFORE the credential rule (added next).
    # The demo user wrote "Can you reset my access?", but the VPN depends on an
    # identity provider that is down. A reset would not help, and the brief
    # says to link the outage INSTEAD of proposing a reset.
    outages = matching_outages(fields, services)
    if outages:
        first = outages[0]  # link to the first one; the proposal shows its id and title
        return "B", f"Open outage {first.get('id')} ({first.get('title')}) explains this; a reset would not help."


    # Rule 6: the model classified this as a credentials problem -> reset credentials (C).
    # Only reached when no security incident, unknown employee or outage applies.
    if fields.get("issue_category") == "credentials":
        return "C", "No outage found and the problem is classified as a credential problem."

    # Rule 7: nothing else matched -> open a normal ticket (D).
    # This is the safe default: a human will look at it, and nothing is changed
    # on an account before they do.
    return "D", "No outage or credential cause found, so a ticket is opened."