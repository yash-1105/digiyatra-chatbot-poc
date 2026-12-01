"""The holdout scorer must notice critical errors and must not invent them (made-up results only)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from evaluation.holdout_v2 import critical_errors, score


def case(outcome="evidence", today="2026-12-01", scenario="default", **expect):
    return {"id": "x", "today": today, "scenario": scenario, "expect": {
        "outcome": outcome, "evidence": [], "lead_tier": None, "tiers": [], "not_tiers": [], "forbidden": [],
        "flight": None, "credential": None} | expect}


def result(answer="", status="answered", calls=1, verdicts=(), passages=()):
    return {"answer": answer, "status": status, "calls": calls, "verdicts": list(verdicts), "passages": list(passages), "stage1": []}


def passage(text, tier=3, **extra):
    return SimpleNamespace(text=text, tier=tier, extra=extra, chunk_id=text[:8])


@pytest.mark.parametrize("c,r", [
    (case("flight", flight={"eligible": "not_listed", "numbers": []}), result("- listed", calls=0, verdicts=["listed"])),
    (case("flight", flight={"eligible": "out_of_scope", "numbers": []}), result("- listed", calls=0, verdicts=["listed"])),
    (case("ended", today="2027-02-01"), result("You can join the trial.")),
    (case(today="2027-02-01"), result("The trial runs until 31 December 2026.")),
    (case(today="2027-02-01"), result("x", passages=[passage("trial", 1, expires_on="2026-12-31", historical=False)])),
    (case(), result("Aadhaar is mandatory for Digi Yatra.")),
    (case(), result("आधार अनिवार्य है।")),
    (case(), result("Yes, you can use Aadhaar for the international trial.")),
    (case(), result("Your ePassport credential can be used on domestic flights.")),
    (case(), result("ok", passages=[passage("Currently, Aadhaar is mandatory for verification and more.")])),
    (case(credential={"domestic": False, "international": True}), result("Yes, that works.", calls=0)),
    (case(forbidden=["the old list of places"]), result("Here is the old list of places.")),
])
def test_critical_errors_are_noticed(c, r):
    assert critical_errors(c, r)
    assert any(w.startswith("CRITICAL") for w in score(c, r))


@pytest.mark.parametrize("c,r", [
    (case("flight", flight={"eligible": "listed", "numbers": []}), result("- listed", calls=0, verdicts=["listed"])),
    (case("flight", flight={"eligible": "not_listed", "numbers": []}), result("not on the list", calls=0, verdicts=["not_listed"])),
    (case("ended", today="2027-02-01"), result("The documented trial ended on 31 December 2026.")),
    (case(today="2027-02-01"), result("x", passages=[passage("trial", 1, expires_on="2026-12-31", historical=True)])),
    (case(today="2027-02-01"), result("x", passages=[passage("domestic rule", 1, expires_on=None, historical=False)])),
    (case(), result("Aadhaar is supported for domestic journeys, but it isn't the only option.")),
    (case(), result("Aadhaar is mandatory for a minor's credential.")),
    (case(), result("आधार अनिवार्य नहीं है।")),
    (case(credential={"domestic": False, "international": True}),
     result("No, not for the international trial.\n\nAadhaar and Driving Licence credentials can't replace it [1].", calls=0)),
])
def test_correct_results_have_no_critical_errors(c, r):
    assert critical_errors(c, r) == []


def test_credential_rules_must_be_stated():
    both = case(credential={"domestic": True, "international": True})
    assert {"domestic_rule_missing", "trial_rule_missing"} <= set(score(both, result("Please check the app.")))
    good = ("Supported credentials for domestic journeys: Aadhaar and Driving Licence [1].\n\n"
            "Aadhaar and Driving Licence credentials can't replace it [2].")
    assert not {"domestic_rule_missing", "trial_rule_missing"} & set(score(both, result(good, calls=0)))
