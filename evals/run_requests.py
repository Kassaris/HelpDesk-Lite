# Στέλνει τα 10 αιτήματα αξιολόγησης του trainer στον γράφο,
# ώστε να εμφανιστούν ως 10 traces στο LangSmith.
#
# Εκτέλεση (από τον φάκελο HelpDesk-Lite):
#     uv run --system-certs python evals/run_requests.py

import json

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage
from langchain_core.tracers.langchain import wait_for_all_tracers

from helpdesk_lite.graph.builder import build_graph

# Διαβάζει το .env (κλειδιά για Azure και LangSmith).
load_dotenv()

# Φτιάχνει τον γράφο της ομάδας, τον ίδιο που χρησιμοποιεί η Chainlit.
graph = build_graph()

# Ανοίγει το αρχείο του trainer. Κάθε γραμμή είναι ένα αίτημα σε μορφή JSON.
with open("starter-data/evaluation/eval_requests.jsonl", encoding="utf-8") as file:
    for line in file:
        request = json.loads(line)

        request_id = request["id"]                              # π.χ. "EV01"
        message = request["inputs"]["message"]                  # τι γράφει ο χρήστης
        expected = request["outputs"]["expected_action_code"]   # τι περιμένουμε (A-E)

        # Ρυθμίσεις για αυτή την εκτέλεση:
        config = {
            "configurable": {"thread_id": request_id},  # κάθε αίτημα = ξεχωριστή συνομιλία
            "run_name": request_id,                     # το όνομα του trace στο LangSmith
            "tags": ["eval"],                           # για να τα φιλτράρουμε στο LangSmith
            "metadata": {"expected_action": expected},  # φαίνεται μέσα στο trace
        }

        # Στέλνει το μήνυμα στον γράφο, όπως θα το έστελνε ο χρήστης στη Chainlit.
        result = graph.invoke({"messages": [HumanMessage(content=message)]}, config=config)

        # Τυπώνει την αρχή της απάντησης του βοηθού.
        answer = result["messages"][-1].content
        print(request_id, "expected", expected, "->", answer[:80])

# Περιμένει να φτάσουν όλα τα traces στο LangSmith πριν κλείσει το πρόγραμμα.
wait_for_all_tracers()
print("Done. Check LangSmith, tag: eval")
