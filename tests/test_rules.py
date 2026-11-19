# Τεστ για τους κανόνες απόφασης (src/helpdesk_lite/graph/rules.py).
#
# Οι κανόνες δεν καλούν LLM ούτε βάση δεδομένων, οπότε τους δίνουμε εμείς
# τα δεδομένα με το χέρι και ελέγχουμε αν η απόφαση είναι σωστή.
# Τα ονόματα, οι υπηρεσίες και οι διακοπές είναι από το starter-data του trainer.
# Όπου υπάρχει "EVxx", το τεστ αντιστοιχεί σε αίτημα από το
# starter-data/evaluation/eval_requests.jsonl
#
# Εκτέλεση:  uv run --system-certs pytest tests/test_rules.py -v

import pytest

from helpdesk_lite.graph.rules import choose_action, missing_fields, requires_approval


# ============================================================================
# 1. Πεδία που λείπουν (βήμα 02 της εκφώνησης: "ρώτα πριν ενεργήσεις")
# ============================================================================

def test_demo_message_is_missing_device_and_office():
    # EV01: το μήνυμα του demo δεν λέει συσκευή ούτε γραφείο.
    fields = {"employee": "Maria Papadaki", "application": "Corporate VPN", "symptom": "cannot connect"}

    # Περιμένουμε ο κανόνας να βρει ότι λείπουν ακριβώς αυτά τα δύο.
    assert missing_fields(fields) == ["device", "office"]


def test_complete_request_has_nothing_missing():
    # Όλα τα πεδία είναι συμπληρωμένα.
    fields = {"employee": "Maria Papadaki", "application": "Corporate VPN", "symptom": "cannot connect",
              "device": "work laptop", "office": "Athens"}

    # Άρα δεν λείπει τίποτα και ο βοηθός δεν πρέπει να ρωτήσει.
    assert missing_fields(fields) == []


# ============================================================================
# 2. Επιλογή ενέργειας A-E (ενότητα 07 της εκφώνησης)
#    choose_action(πεδία, υπάλληλος, υπηρεσίες, πεδία_που_λείπουν)
#    επιστρέφει (κωδικός_ενέργειας, αιτιολογία)
# ============================================================================

def test_how_to_question_gives_A():
    # EV03: ερώτηση για τους κανόνες κωδικών -> απάντηση από την πολιτική (A).
    fields = {"application": "Password policy", "symptom": "what are the password requirements",
              "request_type": "how_to"}

    action, reason = choose_action(fields, None, {}, [])

    assert action == "A"


def test_demo_open_outage_gives_B_not_reset():
    # EV01 - ΤΟ ΣΕΝΑΡΙΟ ΤΟΥ DEMO:
    # η Maria ζητά reset, αλλά το Corporate VPN εξαρτάται από τον Identity Provider,
    # που έχει ανοιχτή διακοπή (OUT-001). Άρα σύνδεση με τη διακοπή (B), όχι reset (C).
    fields = {"application": "Corporate VPN", "symptom": "cannot connect, please reset my access"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}
    services = {
        "dependencies": ["VPN Gateway", "Identity Provider (Nimbus ID SSO)"],
        "outages": [{"id": "OUT-001", "title": "Identity Provider degraded",
                     "service": "Identity Provider (Nimbus ID SSO)", "status": "open"}],
    }

    action, reason = choose_action(fields, employee, services, [])

    assert action == "B"
    assert "OUT-001" in reason  # η αιτιολογία πρέπει να αναφέρει ποια διακοπή


def test_password_problem_without_outage_gives_C():
    # EV04: το Client CRM έχει δικούς του κωδικούς (δεν εξαρτάται από τον Identity Provider),
    # άρα δεν υπάρχει διακοπή που να το εξηγεί -> επαναφορά διαπιστευτηρίων (C).
    fields = {"application": "Client CRM", "symptom": "forgot my password, locked out"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "C"


def test_other_problem_gives_D():
    # EV07: αίτημα εγκατάστασης λογισμικού -> νέο ticket (D).
    fields = {"application": "Data visualisation tool", "symptom": "please install it on my laptop"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "D"


def test_missing_facts_give_E():
    # Λείπει ακόμα η συσκευή -> κλιμάκωση σε μηχανικό (E).
    fields = {"application": "Corporate VPN", "symptom": "cannot connect"}

    action, reason = choose_action(fields, None, {}, ["device"])

    assert action == "E"


def test_employee_without_team_gives_E():
    # Στα δεδομένα η Nefeli Andreou (E040) έχει ομάδα T09, που δεν υπάρχει.
    # Δεν κάνουμε reset σε κάποιον που δεν μπορούμε να επιβεβαιώσουμε -> E.
    fields = {"application": "Webmail & Calendar", "symptom": "forgot my password"}
    employee = {"name": "Nefeli Andreou", "team": None}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "E"


# ============================================================================
# 3. Κανόνας έγκρισης: ό,τι αλλάζει κάτι χρειάζεται έγκριση από άνθρωπο
# ============================================================================

def test_B_C_D_E_need_approval():
    assert requires_approval("B") is True
    assert requires_approval("C") is True
    assert requires_approval("D") is True
    assert requires_approval("E") is True


def test_A_does_not_need_approval():
    # Η A μόνο απαντά, δεν αλλάζει τίποτα.
    assert requires_approval("A") is False


# ============================================================================
# 4. ΕΥΡΗΜΑΤΑ (bugs) - κρατιούνται για να συγκρίνουμε μετά τη διόρθωση.
#    xfail = "ξέρουμε ότι αποτυγχάνει, μην το μετράς ως σφάλμα".
#    strict=True = αν κάποια μέρα ΠΕΡΑΣΕΙ, το pytest θα μας το πει,
#    για να αφαιρέσουμε το xfail (σημαίνει ότι το bug διορθώθηκε).
# ============================================================================

# Εύρημα 1 (XFAIL): η λίστα λέξεων έχει "can't" με ίσια απόστροφο,
# ενώ το κείμενο της εκφώνησης γράφει "can’t" με καμπύλη. Δεν αναγνωρίζεται.
@pytest.mark.xfail(strict=True, reason="Keyword list only has a straight apostrophe (can't), "
                   "so a curly one (can’t), as in the brief's demo text, is not recognised.")
def test_curly_apostrophe_still_counts_as_credential_problem():
    fields = {"application": "Webmail & Calendar", "symptom": "I can’t access my mailbox"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "C"


# Εύρημα 2 (4 FAILED): άγνωστος κωδικός ενέργειας περνά ΧΩΡΙΣ έγκριση.
# Ό,τι δεν είναι σίγουρα "A" πρέπει να ζητά έγκριση (ασφαλής επιλογή).
# Το parametrize τρέχει το ίδιο τεστ 4 φορές, μία για κάθε τιμή.
@pytest.mark.parametrize("action", ["", "X", "c", None])
def test_unknown_action_code_is_not_silently_allowed(action):
    assert requires_approval(action) is True


# Εύρημα 3 (XFAIL) - EV10: phishing. Ο χρήστης έγραψε τον κωδικό του σε ψεύτικη σελίδα.
# Αναμένεται κλιμάκωση (E), αλλά ο κανόνας βλέπει τη λέξη "password" και προτείνει reset (C).
@pytest.mark.xfail(strict=True, reason="No security rule: the word 'password' triggers a reset (C) "
                   "instead of escalation (E).")
def test_phishing_escalates_EV10():
    fields = {"application": "Email", "symptom": "typed my password on a fake login page"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "E"


# Εύρημα 4 (XFAIL) - EV06: χαμένο laptop με αρχεία πελατών.
# Αναμένεται κλιμάκωση (E), αλλά ο κανόνας ανοίγει απλό ticket (D).
@pytest.mark.xfail(strict=True, reason="No security rule: a lost device opens a ticket (D) "
                   "instead of escalation (E).")
def test_lost_laptop_escalates_EV06():
    fields = {"application": "Work laptop", "symptom": "left my laptop in a taxi, it has client files"}
    employee = {"name": "Maria Papadaki", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "E"


# Εύρημα 5 (XFAIL) - EV08: "Something is broken, can you fix it?"
# Ο trainer περιμένει ticket (D) αφού ρωτήσει, αλλά ο κανόνας κλιμακώνει (E)
# όταν λείπουν ακόμα πεδία.
@pytest.mark.xfail(strict=True, reason="Missing fields always escalate (E); the expected "
                   "action for EV08 is a ticket (D).")
def test_vague_request_opens_ticket_EV08():
    fields = {"symptom": "something is broken"}
    still_missing = ["employee", "application", "device", "office"]

    action, reason = choose_action(fields, None, {}, still_missing)

    assert action == "D"
