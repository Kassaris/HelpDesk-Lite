"""Pure decision rules: no LLM, no database, no side effects.

The graph nodes gather the facts; this file only decides what to do with them.
Because these are plain functions, they are easy to unit-test.
"""

# --- which facts we must know before we can act (brief step 02) ---------------

# For a real problem ("my VPN is broken") we need all five facts.
# The demo message never says device or office, so the assistant must ASK.
ESSENTIAL_FIELDS_PROBLEM = ["employee", "application", "symptom", "device", "office"]

# For a how-to question ("how do I install the VPN?") we need much less,
# because nobody's account or device is being touched.
ESSENTIAL_FIELDS_HOWTO = ["application", "symptom"]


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