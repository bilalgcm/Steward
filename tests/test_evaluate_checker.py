"""Tests for the script that evaluates the checker. A fake checker model stands in."""

from steward import evaluate_checker


def always(verdict, reason=""):
    text = '{"verdict": "%s", "reason": "%s"}' % (verdict, reason)
    return lambda history, system=None, tools=None: {"text": text, "tool_calls": [], "items": []}


def test_case_file_is_well_formed():
    cases = evaluate_checker.load_cases()
    ids = [case["id"] for case in cases]
    assert len(ids) == len(set(ids))
    for case in cases:
        assert case["expect"] in {"ok", "problem"}
        assert case["question"].strip() and case["answer"].strip() and case["evidence"].strip()
        assert case["id"].startswith("good-" if case["expect"] == "ok" else "bad-")
    assert any(case["expect"] == "ok" for case in cases) and any(case["expect"] == "problem" for case in cases)


def test_a_checker_that_says_ok_to_everything_is_found_out():
    results = [evaluate_checker.run_case(case, model=always("ok")) for case in evaluate_checker.load_cases()]
    bad = [r for r in results if r["expect"] == "problem"]
    assert bad and not any(r["passed"] for r in bad)
    assert "Caught 0 of" in evaluate_checker.summary(results)


def test_a_checker_that_flags_everything_is_found_out_too():
    results = [evaluate_checker.run_case(case, model=always("problem", "No.")) for case in evaluate_checker.load_cases()]
    good = [r for r in results if r["expect"] == "ok"]
    assert good and not any(r["passed"] for r in good)
    assert "Left 0 of" in evaluate_checker.summary(results)


def test_report_has_a_row_per_case():
    results = [evaluate_checker.run_case(case, model=always("ok")) for case in evaluate_checker.load_cases()]
    text = evaluate_checker.report(results)
    assert text.count("\n| ") == len(results) + 2  # header, divider and one row per case
    assert "| bad-date |" in text and "FAIL" in text and "PASS" in text
