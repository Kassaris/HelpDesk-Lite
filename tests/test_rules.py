# Τεστ για τους κανόνες απόφασης (src/helpdesk_lite/graph/rules.py).
#
# Οι κανόνες δεν καλούν LLM ούτε βάση δεδομένων, οπότε τους δίνουμε εμείς
# τα δεδομένα με το χέρι και ελέγχουμε αν η απόφαση είναι σωστή.
#
# Εκτέλεση:  uv run --system-certs pytest tests/test_rules.py -v

import pytest

from helpdesk_lite.graph.rules import choose_action, missing_fields, requires_approval


# ============================================================================
# 1. Πεδία που λείπουν (βήμα 02 της εκφώνησης: "ρώτα πριν ενεργήσεις")
# ============================================================================

def test_demo_message_is_missing_device_and_office():
    # Το μήνυμα του demo δεν λέει συσκευή ούτε γραφείο.
    fields = {"employee": "Maria", "application": "VPN", "symptom": "cannot connect"}

    # Περιμένουμε ο κανόνας να βρει ότι λείπουν ακριβώς αυτά τα δύο.
    assert missing_fields(fields) == ["device", "office"]


def test_complete_request_has_nothing_missing():
    # Όλα τα πεδία είναι συμπληρωμένα.
    fields = {"employee": "Maria", "application": "VPN", "symptom": "cannot connect",
              "device": "laptop", "office": "Athens"}

    # Άρα δεν λείπει τίποτα και ο βοηθός δεν πρέπει να ρωτήσει.
    assert missing_fields(fields) == []


# ============================================================================
# 2. Επιλογή ενέργειας A-E (ενότητα 07 της εκφώνησης)
#    choose_action(πεδία, υπάλληλος, υπηρεσίες, πεδία_που_λείπουν)
#    επιστρέφει (κωδικός_ενέργειας, αιτιολογία)
# ============================================================================

def test_how_to_question_gives_A():
    # Ερώτηση "πώς κάνω..." -> απάντηση από την πολιτική (A).
    fields = {"application": "VPN", "symptom": "how to install", "request_type": "how_to"}

    action, reason = choose_action(fields, None, {}, [])

    assert action == "A"


def test_demo_open_outage_gives_B_not_reset():
    # ΤΟ ΣΕΝΑΡΙΟ ΤΟΥ DEMO:
    # ο χρήστης ζητά reset, αλλά το VPN εξαρτάται από τον Identity Provider,
    # που έχει ανοιχτή διακοπή. Άρα σύνδεση με τη διακοπή (B), όχι reset (C).
    fields = {"application": "VPN", "symptom": "cannot connect, please reset my access"}
    employee = {"name": "Maria", "team": "Finance"}
    services = {
        "dependencies": ["Identity Provider"],
        "outages": [{"id": "OUT-001", "title": "IdP down", "service": "Identity Provider", "status": "open"}],
    }

    action, reason = choose_action(fields, employee, services, [])

    assert action == "B"
    assert "OUT-001" in reason  # η αιτιολογία πρέπει να αναφέρει ποια διακοπή


def test_password_problem_without_outage_gives_C():
    # Πρόβλημα κωδικού και ΚΑΜΙΑ διακοπή -> επαναφορά διαπιστευτηρίων (C).
    fields = {"application": "Email", "symptom": "forgot my password"}
    employee = {"name": "Maria", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "C"


def test_other_problem_gives_D():
    # Πρόβλημα που δεν είναι κωδικός ούτε διακοπή -> νέο ticket (D).
    fields = {"application": "Printer", "symptom": "paper jam"}
    employee = {"name": "Maria", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "D"


def test_missing_facts_give_E():
    # Λείπει ακόμα η συσκευή -> κλιμάκωση σε μηχανικό (E).
    fields = {"application": "VPN", "symptom": "cannot connect"}

    action, reason = choose_action(fields, None, {}, ["device"])

    assert action == "E"


def test_employee_without_team_gives_E():
    # Στα δεδομένα υπάρχει ένας υπάλληλος χωρίς ομάδα.
    # Δεν κάνουμε reset σε κάποιον που δεν μπορούμε να επιβεβαιώσουμε -> E.
    fields = {"application": "Email", "symptom": "forgot my password"}
    employee = {"name": "Nikos", "team": None}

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
# 4. ΕΥΡΗΜΑΤΑ (bugs) - κρατιούνται ίδια για να συγκρίνουμε μετά τη διόρθωση
# ============================================================================

# Εύρημα 1 (XFAIL): η λίστα λέξεων έχει "can't" με ίσια απόστροφο,
# ενώ το κείμενο της εκφώνησης γράφει "can’t" με καμπύλη. Δεν αναγνωρίζεται.
# Το xfail λέει στο pytest: "ξέρουμε ότι αποτυγχάνει, μην το μετράς ως σφάλμα".
@pytest.mark.xfail(strict=True, reason="Keyword list only has a straight apostrophe (can't), "
                   "so a curly one (can’t), as in the brief's demo text, is not recognised.")
def test_curly_apostrophe_still_counts_as_credential_problem():
    fields = {"application": "Email", "symptom": "I can’t access my mailbox"}
    employee = {"name": "Maria", "team": "Finance"}

    action, reason = choose_action(fields, employee, {}, [])

    assert action == "C"


# Εύρημα 2 (4 FAILED): άγνωστος κωδικός ενέργειας περνά ΧΩΡΙΣ έγκριση.
# Ό,τι δεν είναι σίγουρα "A" πρέπει να ζητά έγκριση (ασφαλής επιλογή).
# Το parametrize τρέχει το ίδιο τεστ 4 φορές, μία για κάθε τιμή.
@pytest.mark.parametrize("action", ["", "X", "c", None])
def test_unknown_action_code_is_not_silently_allowed(action):
    assert requires_approval(action) is True
