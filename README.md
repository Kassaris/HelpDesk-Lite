# HelpDesk Lite

An agentic IT support assistant, built as the team warm-up for the Code.Hub × PwC Agentic AI Bootcamp.

An IT support engineer pastes an employee's request into a chat. The assistant extracts the facts, asks for anything essential that is missing, checks company policies and known outages, proposes **one** action, and waits for a human to approve it before anything is executed.

> All company details (Nimbus Analytics, its employees, applications, outages and policies) are fictional exercise data.

---

## What it does

1. **Receives the request** and extracts structured fields: employee, application, symptom, urgency, device, office.
2. **Asks for clarification** only when an essential fact is missing.
3. **Retrieves relevant policies** from the document store and cites the source document, version and effective date.
4. **Checks the service graph** for dependencies and open outages that explain the symptom.
5. **Proposes exactly one action:**

   | Code | Action |
   |---|---|
   | A | Answer from policy only |
   | B | Link to an open outage |
   | C | Reset credentials |
   | D | Open a new ticket |
   | E | Escalate to an engineer |

6. **Pauses for human approval**, showing exactly what will be executed.
7. **Executes the approved action** in a simulated ticketing table and confirms the result.

It also answers follow-up questions ("Why didn't you reset the password?", "Which teams are affected by this outage?", "Which policy did you base this on?"). A request that is waiting for approval survives an application restart.

### Approval rule

Nothing that changes an account or creates a ticket runs without explicit approval. A rejected action never executes, and a restart never executes an approved action twice.

---

## Architecture

| Component | Responsibility |
|---|---|
| **Docker Compose** | One command starts every service |
| **Chainlit** | Chat interface, progress messages, approve and reject buttons |
| **LangGraph** | The request workflow: extraction, routing, clarification, approval interrupts |
| **LangChain Core** | Prompts, model interface, tools, structured output with Pydantic |
| **PostgreSQL** | Ticket table and LangGraph checkpoints |
| **pgvector** | Semantic search over the policy documents |
| **Neo4j** | Employees, teams, applications, services and outages |
| **LangSmith** | Tracing of every run and a small evaluation dataset |

One graph, one model, simple tools. Decisions are plain rules in code, not model opinions.

### The workflow

```
START ─(first message)──▶ extract ──(facts missing)──▶ clarify ──▶ extract
  └─(request exists)──▶ triage ─(new request)─▶ extract
                          └─(follow-up)─▶ answer_followup ⇄ followup_tools ─▶ END

extract ─▶ lookup_employee ─▶ check_outages ─▶ retrieve_policies ─▶ decide

decide ─(action A)───▶ respond_answer ─▶ END
decide ─(actions B–E)─▶ approval ─(approved)─▶ execute ─▶ END
                                 └─(rejected)─▶ reject  ─▶ END
```

The decision rules (first match wins):

| # | Condition | Action |
|---|---|---|
| 1 | Essential facts still missing after the allowed questions | E |
| 2 | How-to question | A |
| 3 | Classified as a security incident | E |
| 4 | A name was given but the employee is unknown or has no team | E |
| 5 | An open outage affects the application or a service it depends on | B |
| 6 | Classified as a credentials problem | C |
| 7 | Anything else | D |

---

## Quick start

### Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose
- [uv](https://docs.astral.sh/uv/) (only needed for running tests and scripts outside Docker)
- Access to an Azure OpenAI chat deployment and an embedding deployment

### 1. Clone and configure

```bash
git clone https://github.com/Kassaris/HelpDesk-Lite.git
cd HelpDesk-Lite
cp .env.example .env
```

Open `.env` and fill in the values:

```
# Chat model
MODEL=azure_openai:<your-chat-deployment>
AZURE_OPENAI_API_KEY=
AZURE_OPENAI_ENDPOINT=https://<resource>.openai.azure.com/
OPENAI_API_VERSION=
AZURE_OPENAI_DEPLOYMENT_NAME=<your-chat-deployment>

# Embeddings (policy search; must match the model used for ingestion)
AZURE_EMBEDDING_ENDPOINT=
AZURE_EMBEDDING_API_KEY=
AZURE_OPENAI_EMBEDDING_DEPLOYMENT=

# Chat login (generate the secret with:  uv run chainlit create-secret)
CHAINLIT_AUTH_SECRET=
APP_PASSWORD=

# Tracing (set LANGSMITH_TRACING=false if you have no key yet)
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=
LANGSMITH_PROJECT=helpdesk-lite
```

The database settings in `.env.example` work as they are. **Never commit `.env`.**

### 2. Start everything

```bash
docker compose up --build
```

This starts PostgreSQL (with pgvector), Neo4j, a one-off job that seeds the graph, a one-off job that ingests the policies, pgAdmin, and the app. The first start takes a few minutes. Neo4j needs about a minute to become healthy.

### 3. Open the app

| Service | URL |
|---|---|
| Chat (Chainlit) | http://localhost:8000 |
| Neo4j Browser | http://localhost:7474 |
| pgAdmin | http://localhost:5050 |

Log in with any username and the `APP_PASSWORD` from your `.env`. Each username has its own saved conversation.

### 4. Try the demo

1. Type:
   > I can't connect to the VPN since yesterday afternoon and I need the finance reports before Friday. Can you reset my access?
2. The assistant asks for the missing facts. Answer, for example: `Maria Papadaki, company laptop, Athens`.
3. It proposes **B, link to open outage OUT-001** (not a password reset), cites the policies, and shows **Approve** and **Reject** buttons.
4. **Do not click yet.** Refresh the page, or run `docker compose restart app` and refresh. The same proposal reappears.
5. Click **Approve**. Exactly one ticket is created.
6. Ask a follow-up: *Why didn't you reset the password?* or *Which other teams are affected by this outage?*

To inspect the ticket:

```bash
docker compose exec postgres psql -U helpdesk -d helpdesk -c "SELECT ticket_id, request_id, action, linked_outage_id FROM tickets;"
```

---

## Project structure

```
HelpDesk-Lite/
├── docker-compose.yml          one command starts every service
├── Dockerfile                  the app image
├── .env.example                settings template (copy to .env)
├── docker/postgres/            SQL run when the database is first created
├── starter-data/               the trainer's dataset (employees, graph, policies, evaluation)
├── evals/run_requests.py       sends the 10 evaluation requests to the graph
├── tests/                      unit tests
└── src/helpdesk_lite/
    ├── graph/
    │   ├── state.py            the shared state and the schema the model fills in
    │   ├── rules.py            pure decision rules (no model, no database)
    │   ├── nodes.py            the workflow steps and routers
    │   ├── builder.py          connects the nodes into one graph
    │   └── runtime.py          Postgres checkpointer and the shared graph
    ├── knowledge.py            Neo4j and pgvector lookups, plus read-only tools
    ├── tickets.py              the only writer: the simulated ticket table
    ├── llm.py                  the one place the chat model is created
    ├── ingestion/              loads the policies into pgvector
    └── ui/chainlit_app.py      the chat interface
```

---

## The data

| Dataset | Size |
|---|---|
| Employees with team and office | 40 |
| Teams | 8 |
| Applications and the services they depend on | 12 applications, 10 services |
| Open outages | 2 |
| IT policies and how-to guides | 20 documents |
| Evaluation requests with expected action | 10 |

The data is clean except for two deliberate issues: an outdated version of the password-reset policy (the version with the later effective date wins), and one employee whose team is missing from the graph.

---

## Development

### Run the tests

```bash
uv sync
uv run pytest
```

### Run the evaluation

Make sure the services are running and `.env` is filled in, then:

```bash
uv run python evals/run_requests.py
```

This sends the 10 evaluation requests to the graph. With `LANGSMITH_TRACING=true` they appear as traces in the LangSmith project named in `.env`.

### Reset the data

Inspecting or clearing the stored data (tickets, checkpoints, policy vectors) deletes data. Agree it with the team first. To start the databases again from scratch:

```bash
docker compose down -v
docker compose up --build
```

The `-v` removes the stored volumes, including every ticket and saved conversation.

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| The chat shows "Sorry, something went wrong" | Run `docker compose logs app` and read the last lines |
| The login page rejects a correct password | `APP_PASSWORD` is missing or has trailing spaces in `.env` |
| The app fails at startup | `CHAINLIT_AUTH_SECRET` is missing from `.env` |
| `KeyError` for an environment variable | A value is missing from `.env` |
| Policy search returns nothing | The policy ingestion did not run; check `docker compose logs policy-ingest` and the `AZURE_EMBEDDING_*` values |
| Neo4j connection errors right after start | Neo4j is still starting; wait about a minute and check `docker compose ps` |
| A port is already in use (5432, 7687, 7474, 8000) | Another service on your machine uses it; stop it or change the port in `.env` |
| `docker compose` is not recognised | Start Docker Desktop |

---

## Team and contributing

Each person owns one part of the stack: Platform, Interface, Workflow, Knowledge and Quality. Read [CONTRIBUTING.md](CONTRIBUTING.md) before your first pull request.
