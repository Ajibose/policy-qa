import pytest

from eval.evaluate import RESULTS_COLUMNS, AskResponse, Expected, fact_matches, judge, results_row

SECTION = "04_business_travel_policy#4"


@pytest.mark.parametrize(
    ("fact", "answer", "matches"),
    [
        ("Tuesday", "You must be in on TUESDAY.", True),
        ("80,000", "The limit is **NGN 80,000** per night.", True),
        ("80,000", "The limit is NGN 80000.", True),
        ("80000", "The limit is NGN 80,000.", True),
        ("line manager", "Your   line\nmanager approves it.", True),
        ("declare", "It must be declared.", True),
        ("5 days", "You can carry over 15 days.", False),
        ("5 days", "You can carry over 5 days.", True),
        ("visa", "Advisable.", False),
    ],
)
def test_fact_matching(fact, answer, matches):
    assert fact_matches(fact, answer) is matches


def _answered(answer: str, sections: list[str]) -> AskResponse:
    citations = [{"doc_id": s.split("#")[0], "section": s.split("#")[1], "quote": "q"} for s in sections]
    return AskResponse(200, {"answered": True, "answer": answer, "citations": citations})


REFUSED = AskResponse(200, {"answered": False, "answer": "No.", "citations": []})
HOTEL = Expected("11", refuse=False, sections=(SECTION,), facts=(("80,000",), ("Finance", "finance team")))
DOG = Expected("14", refuse=True)


@pytest.mark.parametrize(
    ("expected", "response", "outcome"),
    [
        (DOG, REFUSED, "correct_refusal"),
        (DOG, _answered("Yes.", [SECTION]), "missed_refusal"),
        (HOTEL, REFUSED, "wrong_refusal"),
        (HOTEL, _answered("NGN 80,000; Finance approves.", [SECTION]), "correct"),
        (HOTEL, _answered("NGN 80,000.", [SECTION]), "partially_correct"),
        (
            HOTEL,
            _answered("NGN 80,000; Finance approves.", ["01_annual_leave_policy#3"]),
            "partially_correct",
        ),
        (HOTEL, _answered("Ask HR.", ["01_annual_leave_policy#3"]), "incorrect"),
    ],
)
def test_outcomes(expected, response, outcome):
    assert judge(expected, response).outcome == outcome


def test_missing_section_note_uses_retrieval_rank():
    judgement = judge(HOTEL, _answered("NGN 80,000; Finance.", []), lambda s: "retrieval ranked it 6th")
    assert judgement.notes == f"{SECTION} not cited; retrieval ranked it 6th"


def test_failed_request_is_incorrect():
    judgement = judge(HOTEL, AskResponse(500, {}, 1.0, "The request timed out."))
    assert judgement.outcome == "incorrect"
    assert judgement.notes == "request failed: HTTP 500 The request timed out."


def test_override_replaces_outcome_and_note():
    expected = Expected("14", refuse=True, override_outcome="correct", override_reason="checked by hand")
    judgement = judge(expected, _answered("Yes.", [SECTION]))
    assert (judgement.outcome, judgement.notes) == ("correct", "checked by hand")


def test_results_row():
    response = _answered("Yes.", [SECTION, SECTION, "05_expense_reimbursement_policy#3"])
    row = results_row("11", "Q?", response, judge(HOTEL, response))
    assert list(row) == RESULTS_COLUMNS
    assert row["answered"] == "true"
    assert row["citations"] == f"{SECTION};05_expense_reimbursement_policy#3"
    assert results_row("14", "Q?", REFUSED, judge(DOG, REFUSED))["answered"] == "false"
