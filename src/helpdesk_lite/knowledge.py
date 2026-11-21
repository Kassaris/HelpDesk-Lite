"""CONTRACT between the Workflow role and the Knowledge role.

The graph needs three lookups. The Knowledge teammate owns the real
implementations (Neo4j and pgvector). Until they exist, each function raises
NotImplementedError instead of inventing data. The graph nodes only ever call
these three names, so replacing a body is all the Knowledge role has to do.
"""

from typing import Optional

import os 

from dotenv import load_dotenv  
from neo4j import GraphDatabase 

load_dotenv()

# One driver per process. A driver manages a pool of connections, so we create it
# once, the first time a query runs, and reuse it afterwards.
_driver = None


def _run(query: str, **params) -> list[dict]:
    """Run one Cypher query and return the rows as a list of dicts."""
    global _driver
    if _driver is None:
        _driver = GraphDatabase.driver(
            os.getenv("NEO4J_URI", "bolt://localhost:7687"),
            auth=(os.getenv("NEO4J_USER", "neo4j"), os.getenv("NEO4J_PASSWORD", "helpdesk-neo4j")),
        )
    # A session is one unit of work. `with` closes it automatically.
    # Values go in as $parameters, never pasted into the query text, so a name
    # like  x" OR 1=1  cannot change what the query does.
    with _driver.session() as session:
        return session.run(query, **params).data()

def get_employee(name_or_email: str) -> Optional[dict]:
    """Look up an employee in Neo4j by name or email.

    Returns:
        {"name": str, "email": str, "team": str | None, "office": str}
        or None when the employee is not found at all.
    "team" is the team NAME (e.g. "Finance"). One employee in the dataset has no
    team in the graph: return their record with "team": None
    (rules.py escalates on it).
    """
    # MATCH finds the employee. toLower(...) on both sides makes the comparison
    # ignore capital letters, so "maria papadaki" finds "Maria Papadaki".
    # OPTIONAL MATCH is the important part: it still returns the employee when the
    # team or office edge is missing (the deliberate E040 data issue), with
    # `team` set to null. A plain MATCH would drop that employee completely and
    # we would wrongly report "not found" instead of "found, but no team".
    rows = _run(
        """
        MATCH (e:Employee)
        WHERE toLower(e.name) = toLower($who) OR toLower(e.email) = toLower($who)
        OPTIONAL MATCH (e)-[:MEMBER_OF]->(t:Team)
        OPTIONAL MATCH (e)-[:WORKS_IN]->(o:Office)
        RETURN e.employee_id AS employee_id, e.name AS name, e.email AS email,
               t.name AS team, o.name AS office
        LIMIT 1
        """,
        who=name_or_email.strip(),
    )

    # No row = nobody matched. The rules treat None as "not in the directory".
    return rows[0] if rows else None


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
     # The answer when the application is unknown or has no outage.
    # Returning empty lists (not an error) means "nothing found", which the rules handle.
    empty = {"application": application, "dependencies": [], "outages": []}

    # --- 1. find the application ------------------------------------------------
    # CONTAINS is a partial match. We test both directions so "VPN" finds
    # "Corporate VPN" and "Corporate VPN client" also finds "Corporate VPN".
    # ORDER BY size(...) puts the SHORTEST name first, the closest match;
    # LIMIT 1 keeps only that one.
    apps = _run(
        """
        MATCH (a:Application)
        WHERE toLower(a.name) CONTAINS toLower($app) OR toLower($app) CONTAINS toLower(a.name)
        RETURN a.app_id AS app_id, a.name AS name
        ORDER BY size(a.name)
        LIMIT 1
        """,
        app=application.strip(),
    )
    if not apps:
        return empty  # e.g. "Laptop" or "none": nothing in the graph to follow
    app_id, official_name = apps[0]["app_id"], apps[0]["name"]

    # --- 2. every service the application depends on, however deep --------------
    # [:DEPENDS_ON*1..5] means "follow DEPENDS_ON edges, between 1 and 5 hops".
    # That is what makes Corporate VPN -> VPN Gateway -> Identity Provider work.
    # DISTINCT removes services reached by more than one path.
    services = _run(
        """
        MATCH (a:Application {app_id: $app_id})-[:DEPENDS_ON*1..5]->(s:Service)
        RETURN DISTINCT s.name AS name
        """,
        app_id=app_id,
    )
    dependencies = sorted(row["name"] for row in services)

    # --- 3. OPEN outages on any of those services -------------------------------
    # Same path, then step backwards along AFFECTS to the outage node.
    # status:'open' ignores resolved outages. The service NAME (not S01) is returned,
    # because rules.py compares names.
    outages = _run(
        """
        MATCH (a:Application {app_id: $app_id})-[:DEPENDS_ON*1..5]->(s:Service)<-[:AFFECTS]-(o:Outage {status: 'open'})
        RETURN DISTINCT o.outage_id AS id, s.name AS service, o.title AS title,
               o.status AS status, o.severity AS severity, o.affected_offices AS affected_offices
        """,
        app_id=app_id,
    )

    # --- 4. which teams are hit by each outage? ---------------------------------
    # Start at the outage, go to its service, then BACKWARDS along DEPENDS_ON to every
    # application that relies on it (*0..5: the service itself or anything above it),
    # then to the teams that USE those applications.
    for outage in outages:
        teams = _run(
            """
            MATCH (o:Outage {outage_id: $id})-[:AFFECTS]->(s:Service)<-[:DEPENDS_ON*0..5]-(x)
            MATCH (t:Team)-[:USES]->(x:Application)
            RETURN DISTINCT t.name AS team
            """,
            id=outage["id"],
        )
        outage["affected_teams"] = sorted(row["team"] for row in teams)

    return {"application": official_name, "dependencies": dependencies, "outages": outages}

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
    # One shared vector store per process. Building it creates the embedding client and a
# database connection, so we do it once, on first use.
_store = None


def _get_store():
    """Return the pgvector policy store, built with the SAME embeddings as the ingestion."""
    global _store
    if _store is None:
        # Imported here (not at the top) so the module loads even without Azure settings,
        # and the lookups that do not need pgvector keep working.
        from helpdesk_lite.ingestion.ingest_policies import get_embeddings, get_vector_store

        _store = get_vector_store(get_embeddings())
    return _store


def search_policies(query: str, k: int = 4) -> list[dict]:
    """...(keep the docstring you already have)..."""

    # An empty query would embed an empty string and return arbitrary passages.
    if not query.strip():
        return []

    # similarity_search embeds the query and returns the k closest chunks.
    # The filter runs INSIDE the database against the stored metadata, so superseded
    # versions (status: superseded, e.g. POL-002 v1.0) never come back at all.
    docs = _get_store().similarity_search(
        query, k=k, filter={"status": {"$eq": "current"}}
    )

    # Convert each LangChain Document into the plain dict our contract promises.
    # page_content is the chunk's text; metadata holds the labels ingestion stored.
    return [
        {
            "doc_id": doc.metadata.get("doc_id"),
            "source": doc.metadata.get("source"),          # the file name, e.g. POL-002_v2-0.md
            "title": doc.metadata.get("title"),
            "version": doc.metadata.get("version"),
            "status": doc.metadata.get("status"),
            "effective_date": doc.metadata.get("effective_date"),  # ISO string
            "section": doc.metadata.get("section"),        # "introduction" or "rule"
            "rule_id": doc.metadata.get("rule_id"),
            "text": doc.page_content,
        }
        for doc in docs
    ]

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