"""Wire the nodes into one LangGraph graph (brief section 04: one graph, one model)."""

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode

from helpdesk_lite import knowledge
from . import nodes
from .state import HelpdeskState


def build_graph(checkpointer=None):
    """Build and compile the HelpDesk Lite graph.

    `checkpointer` saves the state after every step. The default is in-memory
    (development and tests). Production passes the Postgres one from runtime.py,
    so a pending approval survives an application restart.
    """

    graph = StateGraph(HelpdeskState)

    # --- follow-up handling ---
    graph.add_node("triage", nodes.triage)                    # follow-up or new request?
    graph.add_node("answer_followup", nodes.answer_followup)  # answer from saved state, may call tools

    # --- understanding the request ---
    graph.add_node("extract", nodes.extract)                  # message -> structured fields
    graph.add_node("clarify", nodes.clarify)                  # ask the user for missing facts (pauses)

    # --- gathering context ---
    graph.add_node("lookup_employee", nodes.lookup_employee)      # directory record from Neo4j
    graph.add_node("check_outages", nodes.check_outages)          # dependencies and open outages
    graph.add_node("retrieve_policies", nodes.retrieve_policies)  # newest policy versions from pgvector

    # --- deciding and approving ---
    graph.add_node("decide", nodes.decide)                    # rules pick action A-E, build the proposal
    graph.add_node("approval", nodes.approval)                # human approves or rejects (pauses)

    # --- outcomes ---
    graph.add_node("execute", nodes.execute)                  # approved: write the ticket, exactly once
    graph.add_node("reject", nodes.reject)                    # rejected: do nothing, say so
    graph.add_node("respond_answer", nodes.respond_answer)    # action A: answer from policy
    graph.add_node("already_open", nodes.already_open)        # same problem has an open ticket: no new one

    # ToolNode runs whichever tool the model asked for and adds the result as a message.
    graph.add_node("followup_tools", ToolNode(knowledge.TOOLS))


    # --- entry: first message -> extract; an existing request -> triage ---
    # add_conditional_edges(from, router, [possible destinations]) calls the router
    # and follows the node name it returns.
    graph.add_conditional_edges(START, nodes.route_entry, ["triage", "extract"])
    graph.add_conditional_edges("triage", nodes.route_after_triage, ["extract", "answer_followup"])

    # --- follow-up questions: answer, run a tool if asked, then answer again ---
    graph.add_conditional_edges("answer_followup", nodes.route_after_followup, ["followup_tools", END])
    graph.add_edge("followup_tools", "answer_followup")

    # --- extraction: ask the user while facts are missing (then read the answer), or continue ---
    graph.add_conditional_edges("extract", nodes.route_after_extract, ["clarify", "lookup_employee"])
    graph.add_edge("clarify", "extract")

    # --- gather context: a straight line, always in this order ---
    graph.add_edge("lookup_employee", "check_outages")
    graph.add_edge("check_outages", "retrieve_policies")
    graph.add_edge("retrieve_policies", "decide")

    # --- decide: B-E need approval, A answers directly ---
    graph.add_conditional_edges("decide", nodes.route_after_decide, ["approval", "respond_answer", "already_open"])

    # --- approval: only an explicit "approved" reaches execute ---
    graph.add_conditional_edges("approval", nodes.route_after_approval, ["execute", "reject"])

    # --- every outcome ends the run ---
    for last in ("respond_answer", "execute", "reject", "already_open"):
        graph.add_edge(last, END)

    # compile() freezes the graph. The checkpointer is what makes interrupt() work at all.
    return graph.compile(checkpointer=checkpointer or InMemorySaver())