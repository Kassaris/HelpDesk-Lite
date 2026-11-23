# Τεστ για τους κανόνες απόφασης (src/helpdesk_lite/graph/rules.py).
#
# Οι κανόνες δεν καλούν LLM ούτε βάση δεδομένων. Τους δίνουμε εμείς τα δεδομένα
# με το χέρι και ελέγχουμε αν η απόφαση είναι σωστή.
# Ονόματα και διακοπές είναι από το starter-data. "EVxx" = αίτημα του trainer.
#
# Εκτέλεση:  uv run --system-certs pytest tests/test_rules.py -v

from helpdesk_lite.graph.rules import choose_action, missing_fields, requires_approval

# Ένας υπάλληλος που υπάρχει στον κατάλογο και έχει ομάδα.
MARIA = {"name": "Maria Papadaki", "team": "Finance"}


# ============================================================================
# 1. Πεδία που λείπουν: ο βοηθός πρέπει να ρωτήσει πριν ενεργήσει
# ============================================================================

def test_demo_message_is_missing_device_and_office():
    # EV01: το μήνυμα του demo δεν λέει συσκευή ούτε γραφείο.
    # Συσκευή και γραφείο ζητούνται μόνο σε πρόβλημα σύνδεσης (issue_category = connectivity).
    fields = {"employee": "Maria Papadaki", "application": "Corporate VPN", "symptom": "cannot connect",
              "issue_category": "connectivity"}

    assert missing_fields(fields) == ["device", "office"]


def test_complete_request_has_nothing_missing():
    fields = {"employee": "Maria Papadaki", "application": "Corporate VPN", "symptom": "cannot connect",
              "device": "work laptop", "office": "Athens"}

    assert missing_fields(fields) == []


def test_howto_question_needs_nothing():
    # EV03: ερώτηση πολιτικής -> καμία ερώτηση στον χρήστη, ούτε για εφαρμογή.
    # (Χάθηκε μία φορά σε merge και το EV03 έγινε E. Αυτό το test το προστατεύει.)
    assert missing_fields({"request_type": "how_to"}) == []


def test_security_report_asks_only_for_employee():
    # EV06/EV10: ασφάλεια -> ρωτάμε ΜΟΝΟ ποιος είναι, όχι εφαρμογή ή σύμπτωμα.
    assert missing_fields({"symptom": "lost work laptop", "issue_category": "security"}) == ["employee"]


def test_security_report_with_name_asks_nothing():
    # Αν το μήνυμα λέει ήδη το όνομα, δεν ρωτάμε τίποτα: πάει κατευθείαν σε μηχανικό.
    fields = {"employee": "Lena Fotiou", "issue_category": "security"}

    assert missing_fields(fields) == []


def test_placeholder_words_count_as_missing():
    # Το μοντέλο μπορεί να γράψει "none" ή "unknown" αντί για κενό: μετράει ως κενό.
    fields = {"employee": "unknown", "application": "None", "symptom": "cannot print"}

    assert missing_fields(fields) == ["employee", "application"]


# ============================================================================
# 2. Επιλογή ενέργειας: ένα τεστ για κάθε κανόνα του choose_action
#    choose_action(πεδία, υπάλληλος, υπηρεσίες, πεδία_που_λείπουν)
#    επιστρέφει (ενέργεια, αιτιολογία)
# ============================================================================

def test_rule1_missing_facts_give_E():
    # Λείπει ακόμα η συσκευή, αφού ο βοηθός ρώτησε -> κλιμάκωση (E).
    fields = {"application": "Corporate VPN", "symptom": "cannot connect"}

    action, reason = choose_action(fields, MARIA, {}, ["device"])

    assert action == "E"


def test_rule2_how_to_question_gives_A():
    # EV03: ερώτηση "πώς..." -> απάντηση από την πολιτική (A).
    fields = {"symptom": "what are the password requirements", "request_type": "how_to"}

    action, reason = choose_action(fields, MARIA, {}, [])

    assert action == "A"


def test_rule2_how_to_question_gives_A_even_without_team():
    # EV09: η Nefeli (η ομάδα της λείπει από τα δεδομένα) ρωτά πώς παίρνει shared mailbox.
    # Είναι απλή ερώτηση, άρα A. Ο κανόνας 2 πρέπει να μετρά ΠΡΙΝ τον κανόνα 4 (χωρίς ομάδα).
    fields = {"symptom": "how do I get a shared mailbox", "request_type": "how_to"}
    nefeli = {"name": "Nefeli Andreou", "team": None}

    action, reason = choose_action(fields, nefeli, {}, [])

    assert action == "A"


def test_rule3_security_incident_gives_E():
    # EV10: phishing. Ο χρήστης έγραψε τον κωδικό του σε ψεύτικη σελίδα.
    # Θέμα ασφαλείας -> κλιμάκωση (E), ποτέ αυτόματο reset.
    fields = {"symptom": "typed my password on a fake login page", "issue_category": "security"}

    action, reason = choose_action(fields, MARIA, {}, [])

    assert action == "E"


def test_rule4_employee_without_team_gives_E():
    # Η Nefeli Andreou (E040) έχει ομάδα που δεν υπάρχει στα δεδομένα.
    # Δεν κάνουμε reset σε κάποιον που δεν μπορούμε να επιβεβαιώσουμε -> E.
    # Ο κανόνας 4 ισχύει μόνο όταν ο χρήστης είπε όνομα (fields["employee"]).
    fields = {"employee": "Nefeli Andreou", "symptom": "forgot my password", "issue_category": "credentials"}
    nefeli = {"name": "Nefeli Andreou", "team": None}

    action, reason = choose_action(fields, nefeli, {}, [])

    assert action == "E"


def test_rule5_demo_open_outage_gives_B_not_reset():
    # EV01 - ΤΟ ΣΕΝΑΡΙΟ ΤΟΥ DEMO:
    # η Maria ζητά reset, αλλά το VPN εξαρτάται από τον Identity Provider,
    # που έχει ανοιχτή διακοπή (OUT-001). Ο κανόνας 5 (διακοπή) πρέπει να μετρά
    # ΠΡΙΝ τον κανόνα 6 (reset). Άρα B, όχι C.
    fields = {"application": "Corporate VPN", "symptom": "cannot connect", "issue_category": "credentials"}
    services = {
        "dependencies": ["VPN Gateway", "Identity Provider (Nimbus ID SSO)"],
        "outages": [{"id": "OUT-001", "title": "Identity Provider degraded",
                     "service": "Identity Provider (Nimbus ID SSO)", "status": "open"}],
    }

    action, reason = choose_action(fields, MARIA, services, [])

    assert action == "B"
    assert "OUT-001" in reason  # η αιτιολογία πρέπει να λέει ποια διακοπή


def test_rule6_credentials_problem_without_outage_gives_C():
    # EV04: ξέχασε τον κωδικό του Client CRM. Δεν υπάρχει διακοπή -> reset (C).
    fields = {"application": "Client CRM", "symptom": "forgot my password", "issue_category": "credentials"}

    action, reason = choose_action(fields, MARIA, {}, [])

    assert action == "C"


def test_rule7_anything_else_gives_D():
    # EV07: αίτημα εγκατάστασης λογισμικού -> νέο ticket (D).
    fields = {"symptom": "please install a data visualisation tool", "issue_category": "other"}

    action, reason = choose_action(fields, MARIA, {}, [])

    assert action == "D"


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
