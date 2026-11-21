"""CONTRACT between the Workflow role and the Knowledge role.

The graph needs three lookups. The Knowledge teammate owns the real
implementations (Neo4j and pgvector). Until they exist, each function raises
NotImplementedError instead of inventing data. The graph nodes only ever call
these three names, so replacing a body is all the Knowledge role has to do.
"""

from typing import Optional  # Optional[dict] = a dict, or None when nothing was found


def get_employee(name_or_email: str) -> Optional[dict]:
    """Look up an employee in Neo4j by name or email.

    Returns:
        {"name": str, "email": str, "team": str | None, "office": str}
        or None when the employee is not found at all.
    "team" is the team NAME (e.g. "Finance"). One employee in the dataset has no
    team in the graph: return their record with "team": None
    (rules.py escalates on it).
    """
    raise NotImplementedError("Knowledge role: implement with Neo4j")


def get_service_status(application: str) -> dict:
    """Follow the application's dependencies in Neo4j and list open outages.

    Returns:
        {
          "application": "Corporate VPN",
          # EVERY service the app depends on, following the chain
          # (Corporate VPN -> VPN Gateway -> Identity Provider). Use service NAMES.
          "dependencies": ["VPN Gateway", "Identity Provider (Nimbus ID SSO)"],
          "outages": [
            {"id": "OUT-001",                                  # outage_id in the CSV
             "service": "Identity Provider (Nimbus ID SSO)",    # the service NAME, not "S01"
             "title": "Identity Provider degraded: ...",
             "status": "open",                                  # exactly this lower-case string
             "severity": "major",
             "affected_offices": "Both offices"}
          ]
        }
    Match the application by partial name: users say "VPN", the data says
    "Corporate VPN". Dependencies and outage services must both use the
    service NAME so rules.py can compare them.
    """
    raise NotImplementedError("Knowledge role: implement with Neo4j")


def search_policies(query: str, k: int = 4) -> list[dict]:
    """Semantic search over the policy documents in pgvector.

    Returns up to k results:
        [{"doc_id": "POL-002", "source": "POL-002_v2-0.md",
          "title": "Password Reset Policy", "version": "2.0",
          "status": "current",             # "current" or "superseded"
          "effective_date": "2026-06-01",  # ISO string, YYYY-MM-DD
          "text": "..."}]
    The search must use the same embeddings as ingest_policies.py.
    """
    raise NotImplementedError("Knowledge role: implement with pgvector")

from langchain_core.tools import tool  # put this import at the top of the file

@tool
def get_employee_tool(name_or_email: str) -> dict:
    """Look up one employee by full name or email. ..."""
    employee = get_employee(name_or_email)
    return employee if employee else {"found": False}

@tool
def get_service_status_tool(application: str) -> dict:
    """Get the services an application depends on and any OPEN outages affecting it. ..."""
    return get_service_status(application)

@tool
def search_policies_tool(query: str) -> list[dict]:
    """Search the IT policy documents and return the most relevant passages. ..."""
    return search_policies(query)

TOOLS = [get_employee_tool, get_service_status_tool, search_policies_tool]