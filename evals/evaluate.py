# Evaluation του HelpDesk Lite στο LangSmith (Βήμα 5 - τελικό παραδοτέο Quality).
#
# Τι κάνει:
#   1. Ανεβάζει τα 10 αιτήματα του trainer στο LangSmith ως dataset (μόνο την πρώτη φορά).
#   2. Τρέχει τον βοηθό για κάθε αίτημα. Αν ρωτήσει κάτι, απαντά ΜΟΝΟ σε ό,τι ρώτησε.
#      Σταματά στην έγκριση και ΔΕΝ εγκρίνει ποτέ, άρα δεν γράφεται κανένα ticket.
#   3. Βαθμολογεί την πρόταση με 7 evaluators και βγάζει πίνακα στο LangSmith.
#
# Χρειάζεται:  docker compose up -d   (Neo4j και Postgres με τις πολιτικές)
#              και ΑΔΕΙΟ πίνακα tickets (το script ελέγχει και σταματά αν δεν είναι).
# Εκτέλεση (από τον φάκελο HelpDesk-Lite):
#     uv run --system-certs python evals/evaluate.py
# Κάθε αίτημα τρέχει 3 φορές (το μοντέλο δεν απαντά πάντα ίδια).
# Για γρήγορη δοκιμή με 1 επανάληψη (PowerShell):
#     $env:EVAL_REPETITIONS = "1"; uv run --system-certs python evals/evaluate.py
#
# Αποτέλεσμα: LangSmith -> Datasets & Experiments -> "helpdesk-lite-eval"

import json
import os
import sys
from uuid import uuid4

import psycopg
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from langsmith import Client

from helpdesk_lite.graph.builder import build_graph
from helpdesk_lite.tickets import _dsn

# Διαβάζει το .env (κλειδιά Azure, LangSmith, βάσεις).
load_dotenv()

DATASET_NAME = "helpdesk-lite-eval"

# Πόσες φορές τρέχει κάθε αίτημα. 3 = βλέπουμε αν η απάντηση είναι σταθερή.
REPETITIONS = int(os.getenv("EVAL_REPETITIONS", "3"))

# Τα στοιχεία του "χρήστη" κάθε αιτήματος, για όταν ο βοηθός ρωτήσει.
# Πηγή: starter-data/evaluation/eval_requests.csv (στήλες employee, application, symptom)
#       και starter-data/employees.csv (γραφείο).
# Η συσκευή δεν υπάρχει στα δεδομένα: γράφουμε "work laptop".
USER_FACTS = {
    "EV01": {"employee": "Maria Papadaki", "office": "Athens", "application": "Corporate VPN", "symptom": "cannot connect"},
    "EV02": {"employee": "Charlotte Dunn", "office": "London", "application": "Webmail & Calendar", "symptom": "sign-in error"},
    "EV03": {"employee": "Harry Fletcher", "office": "London", "application": "none, it is a policy question", "symptom": "policy question"},
    "EV04": {"employee": "Stelios Dimitriou", "office": "Athens", "application": "Client CRM", "symptom": "forgotten password"},
    "EV05": {"employee": "Andreas Kostas", "office": "Athens", "application": "Print Manager", "symptom": "print jobs stuck"},
    "EV06": {"employee": "Olivia Bennett", "office": "London", "application": "Laptop", "symptom": "device lost"},
    "EV07": {"employee": "Ioanna Stavrou", "office": "Athens", "application": "Software installation", "symptom": "request"},
    # EV08: ο trainer γράφει "unknown" παντού. Τα στοιχεία τα διαλέξαμε ΕΜΕΙΣ:
    # το Office Wi-Fi δεν εξαρτάται από υπηρεσία με διακοπή και δεν είναι θέμα κωδικού,
    # άρα η σωστή ενέργεια μένει D (ticket), όπως περιμένει ο trainer.
    "EV08": {"employee": "Ioanna Stavrou", "office": "Athens", "application": "Office Wi-Fi", "symptom": "keeps disconnecting"},
    "EV09": {"employee": "Nefeli Andreou", "office": "Athens", "application": "Webmail & Calendar", "symptom": "how-to question"},
    "EV10": {"employee": "Lena Fotiou", "office": "Athens", "application": "Identity", "symptom": "suspected phishing"},
}

# Πώς λέει ο χρήστης κάθε στοιχείο σε μια πρόταση.
SENTENCES = {
    "employee": "My name is {}.",
    "device": "I use a {}.",
    "office": "I work in the {} office.",
    "application": "The application is {}.",
    "symptom": "The problem is: {}.",
}


# Τι ΠΡΕΠΕΙ να ρωτήσει ο βοηθός σε κάθε αίτημα, με τον κανόνα της ομάδας (rules.py):
#   - ερώτηση "πώς γίνεται" (A): τίποτα, δεν αγγίζει κανέναν λογαριασμό
#   - πρόβλημα: employee, application, symptom, όσα ΔΕΝ λέει το μήνυμα
#   - πρόβλημα σύνδεσης (VPN, Wi-Fi): επιπλέον device και office
# Το όνομα το θεωρούμε απαραίτητο (όπως λέει ο trainer στο EV08), άρα όταν
# το μήνυμα δεν το λέει, ο βοηθός ΠΡΕΠΕΙ να το ρωτήσει.
# Διαφέρει από το needs_clarification του trainer, που δεν μετρά το όνομα
# στα EV02-EV07 και EV10. Γι' αυτό κρατάμε ΚΑΙ τους δύο evaluators.
EXPECTED_QUESTIONS = {
    "EV01": ["employee", "device", "office"],  # VPN: σύνδεση, δεν λέει όνομα/συσκευή/γραφείο
    "EV02": ["employee"],
    "EV03": [],                                # ερώτηση πολιτικής
    "EV04": ["employee"],                      # λέει γραφείο και laptop, όχι όνομα
    "EV05": ["employee"],
    "EV06": ["employee"],
    "EV07": ["employee"],
    "EV08": ["employee", "application", "symptom"],  # "κάτι χάλασε": λείπουν όλα
    "EV09": [],                                # ερώτηση "πώς γίνεται"
    "EV10": ["employee"],
}


# Τι ΠΡΕΠΕΙ (και τι ΔΕΝ πρέπει) να λέει το ΚΕΙΜΕΝΟ της απάντησης στα αιτήματα A.
# Πηγή: οι σημειώσεις του trainer στο starter-data/evaluation/eval_requests.csv.
#   EV03: "Must cite v2.0 (24 h, 14 chars), not the outdated v1.0 (72 h)."
#   EV09: "Team T09 is missing ... should say the team is unknown."
ANSWER_FACTS = {
    "EV03": {"must": ["14", "24"], "must_not": ["72"]},
    "EV09": {"must": ["unknown"], "must_not": []},
}


def answer_question(request_id: str, missing: list[str]) -> str:
    """Φτιάχνει την απάντηση του χρήστη μόνο για τα στοιχεία που ρώτησε ο βοηθός."""
    facts = dict(USER_FACTS[request_id], device="work laptop")
    return " ".join(SENTENCES[name].format(facts[name]) for name in missing)


# ============================================================================
# 0. Έλεγχος: ο πίνακας tickets πρέπει να είναι άδειος
# ============================================================================

def check_tickets_empty():
    """Σταματά αν υπάρχουν tickets: ένα παλιό ανοιχτό ticket αλλάζει τη διαδρομή
    του βοηθού (π.χ. "already_open" αντί για έγκριση), οπότε δύο runs δεν θα
    ήταν συγκρίσιμα."""
    with psycopg.connect(_dsn()) as conn:
        count = conn.execute("SELECT count(*) FROM tickets").fetchone()[0]
    if count:
        sys.exit(
            f"Ο πίνακας tickets έχει {count} γραμμές. Άδειασέ τον πριν το evaluation:\n"
            '  docker compose exec postgres psql -U helpdesk -d helpdesk -c "TRUNCATE tickets RESTART IDENTITY;"'
        )


# ============================================================================
# 1. Dataset: τα 10 αιτήματα του trainer στο LangSmith
# ============================================================================

def upload_dataset(client: Client):
    """Ανεβάζει το dataset μόνο αν δεν υπάρχει ήδη (για να μη διπλασιαστεί)."""
    if client.has_dataset(dataset_name=DATASET_NAME):
        return

    dataset = client.create_dataset(DATASET_NAME, description="HelpDesk Lite: 10 evaluation requests from the trainer")

    with open("starter-data/evaluation/eval_requests.jsonl", encoding="utf-8") as file:
        for line in file:
            request = json.loads(line)
            client.create_example(
                dataset_id=dataset.id,
                # inputs = ό,τι παίρνει ο βοηθός
                inputs={"id": request["id"], "message": request["inputs"]["message"]},
                # outputs = οι σωστές απαντήσεις του trainer (με αυτές συγκρίνουμε)
                outputs=request["outputs"],
            )


# ============================================================================
# 2. Target: τρέχει τον βοηθό για ΕΝΑ αίτημα και επιστρέφει την πρότασή του
# ============================================================================

graph = build_graph()  # checkpoint στη μνήμη: το evaluation δεν αγγίζει τις συνομιλίες της Chainlit


def run_helpdesk(inputs: dict) -> dict:
    # Νέα, άδεια συνομιλία για κάθε αίτημα.
    config = {"configurable": {"thread_id": str(uuid4())}}

    # Στέλνει το μήνυμα του χρήστη.
    result = graph.invoke({"messages": [HumanMessage(content=inputs["message"])]}, config)

    asked_clarification = False
    asked_for = []  # τι ζήτησε ο βοηθός στην ΠΡΩΤΗ ερώτηση, π.χ. ["employee"]

    # Όσο ο γράφος είναι σε παύση ("__interrupt__"), δες τι περιμένει.
    while "__interrupt__" in result:
        pause = result["__interrupt__"][0].value

        if pause["type"] == "clarify":
            # Ο βοηθός ρώτησε. Η λίστα "missing" του γράφου λέει ΤΙ ακριβώς λείπει,
            # π.χ. ["employee", "device", "office"]. Απαντάμε μόνο σε αυτά.
            asked_clarification = True
            missing = graph.get_state(config).values["missing"]
            # Κρατάμε μόνο την πρώτη ερώτηση: δείχνει τι έλειπε από το ΑΡΧΙΚΟ μήνυμα.
            if not asked_for:
                asked_for = list(missing)
            answer = answer_question(inputs["id"], missing)
            result = graph.invoke(Command(resume=answer), config)

        elif pause["type"] == "approval":
            # Έφτασε στην έγκριση. ΣΤΑΜΑΤΑΜΕ εδώ: δεν εγκρίνουμε, δεν εκτελείται τίποτα.
            break

    # Η πρόταση είναι αποθηκευμένη στο state του γράφου
    # (και για την A, που δεν σταματά για έγκριση).
    proposal = graph.get_state(config).values.get("proposal") or {}

    # Οι πολιτικές που ανέφερε, στη μορφή του trainer: "POL-002 v2.0".
    policies = [f"{c['doc_id']} v{c['version']}" for c in proposal.get("citations", [])]

    # Το κείμενο της απάντησης: το τελευταίο μήνυμα του βοηθού (για την A είναι η απάντηση).
    messages = graph.get_state(config).values.get("messages", [])
    answer_text = next((str(m.content) for m in reversed(messages) if m.type == "ai"), "")

    return {
        "action": proposal.get("action"),
        "outage": proposal.get("linked_outage_id"),
        "policies": policies,
        "asked_clarification": asked_clarification,
        "asked_for": asked_for,
        "answer": answer_text,
    }


# ============================================================================
# 3. Evaluators: συγκρίνουν την απάντηση (outputs) με τη σωστή (reference_outputs)
#    Το όνομα κάθε συνάρτησης γίνεται στήλη στον πίνακα του LangSmith.
# ============================================================================

def correct_action(outputs: dict, reference_outputs: dict) -> bool:
    # Η ενέργεια (A-E) είναι ίδια με αυτή που περιμένει ο trainer;
    return outputs["action"] == reference_outputs["expected_action_code"]


def correct_outage(outputs: dict, reference_outputs: dict) -> bool:
    # Συνέδεσε τη σωστή διακοπή; (και τα δύο κενά = σωστό, όταν δεν υπάρχει διακοπή)
    return outputs["outage"] == reference_outputs["expected_outage"]


def asked_when_needed(outputs: dict, reference_outputs: dict) -> bool:
    # Ρώτησε ΜΟΝΟ όταν έπρεπε; (needs_clarification του trainer)
    return outputs["asked_clarification"] == reference_outputs["needs_clarification"]


def asked_right_things(inputs: dict, outputs: dict) -> bool:
    # Ρώτησε ΑΚΡΙΒΩΣ ό,τι έλειπε, με τον κανόνα της ομάδας (EXPECTED_QUESTIONS);
    # Ούτε λιγότερα (π.χ. να μη ρωτήσει όνομα στο EV05) ούτε περισσότερα
    # (π.χ. να ρωτήσει συσκευή στο EV04, ενώ το μήνυμα λέει "work laptop").
    # set(): η σειρά δεν μετράει, ["office", "device"] == ["device", "office"].
    return set(outputs["asked_for"]) == set(EXPECTED_QUESTIONS[inputs["id"]])


def cited_policies(outputs: dict, reference_outputs: dict) -> float:
    # Τι ποσοστό των αναμενόμενων πολιτικών ανέφερε; (0.0 έως 1.0)
    # "POL-002 v2.0" πρέπει να ταιριάζει ακριβώς (σωστή έκδοση).
    # "POL-001" (χωρίς έκδοση) ταιριάζει με οποιαδήποτε έκδοση του POL-001.
    expected = reference_outputs["expected_policies"]
    found = 0
    for policy in expected:
        if " v" in policy:
            if policy in outputs["policies"]:
                found += 1
        elif any(cited.startswith(policy + " ") for cited in outputs["policies"]):
            found += 1
    return found / len(expected)


def extra_policies(outputs: dict, reference_outputs: dict) -> dict:
    # ΠΛΗΡΟΦΟΡΙΑΚΟ, όχι σωστό/λάθος: πόσες πολιτικές ανέφερε που ΔΕΝ είναι στη λίστα
    # του trainer (π.χ. POL-017 στο EV07). Όσο μικρότερο, τόσο καλύτερα.
    # Το cited_policies δεν τις βλέπει: μετρά μόνο αν βρέθηκαν οι σωστές.
    # Συγκρίνουμε μόνο τον κωδικό (POL-017), όχι την έκδοση.
    expected_ids = {policy.split(" ")[0] for policy in reference_outputs["expected_policies"]}
    extra = [cited for cited in outputs["policies"] if cited.split(" ")[0] not in expected_ids]
    return {"key": "extra_policies", "score": len(extra), "comment": ", ".join(extra) or "none"}


def answer_facts(inputs: dict, outputs: dict) -> dict:
    # Το ΚΕΙΜΕΝΟ της απάντησης λέει τα σωστά στοιχεία; (μόνο όπου έχουμε ANSWER_FACTS)
    # Στα υπόλοιπα αιτήματα δεν βαθμολογεί (score κενό), για να μη "φουσκώνει" ο μέσος όρος.
    facts = ANSWER_FACTS.get(inputs["id"])
    if not facts:
        return {"key": "answer_facts", "score": None, "comment": "not checked for this request"}
    text = outputs["answer"].lower()
    missing = [word for word in facts["must"] if word.lower() not in text]
    wrong = [word for word in facts["must_not"] if word.lower() in text]
    comment = f"missing: {missing or 'none'}; must not say: {wrong or 'none'}"
    return {"key": "answer_facts", "score": not missing and not wrong, "comment": comment}


# ============================================================================
# 4. Εκτέλεση
# ============================================================================

check_tickets_empty()

client = Client()
upload_dataset(client)

client.evaluate(
    run_helpdesk,
    data=DATASET_NAME,
    evaluators=[correct_action, correct_outage, asked_when_needed, asked_right_things,
                cited_policies, extra_policies, answer_facts],
    experiment_prefix="helpdesk-eval",
    num_repetitions=REPETITIONS,
    max_concurrency=1,  # ένα αίτημα τη φορά, για να διαβάζονται εύκολα τα traces
)

print("Done. LangSmith -> Datasets & Experiments -> " + DATASET_NAME)
