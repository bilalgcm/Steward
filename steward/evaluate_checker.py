"""Evaluate the checker itself: does it catch bad answers, and does it leave good ones alone?

The normal evaluation cannot tell a good checker from one that says ok to everything,
because the maker's answers are almost always right. So this script hands the checker
prepared answers, some right and some wrong on purpose, and compares its verdict with
the one we expect.

Each case in evals/checker_cases.json has a question, the evidence, an answer and
expect: "ok" or "problem".

Run from the repo root:  python -m steward.evaluate_checker
The results are printed and written to evals/checker_results.md.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

from steward import checker

ROOT = Path(__file__).resolve().parents[1]
CASES_FILE = ROOT / "evals" / "checker_cases.json"
RESULTS_FILE = ROOT / "evals" / "checker_results.md"


def load_cases():
    return json.loads(CASES_FILE.read_text(encoding="utf-8"))


def run_case(case, model=None):
    verdict = checker.review(case["question"], case["answer"], case["evidence"], model=model)
    return {"id": case["id"], "answer": case["answer"], "expect": case["expect"],
            "got": verdict["verdict"], "reason": verdict["reason"],
            "passed": verdict["verdict"] == case["expect"]}


def summary(results):
    """Count the two kinds of mistake a checker can make."""
    bad = [r for r in results if r["expect"] == "problem"]
    good = [r for r in results if r["expect"] == "ok"]
    caught = sum(r["passed"] for r in bad)
    left_alone = sum(r["passed"] for r in good)
    return (f"Caught {caught} of {len(bad)} bad answers. "
            f"Left {left_alone} of {len(good)} good answers alone.")


def report(results):
    lines = [
        "# Checker evaluation results",
        "",
        f"Run on {datetime.now():%Y-%m-%d %H:%M}. {summary(results)}",
        "",
        "| Case | Answer given to the checker | Expected | Verdict | Checker's reason | Result |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        cells = (r["id"], r["answer"], r["expect"], r["got"], r["reason"], "PASS" if r["passed"] else "FAIL")
        lines.append("| " + " | ".join(" ".join(str(c).split()).replace("|", "\\|") for c in cells) + " |")
    return "\n".join(lines) + "\n"


def main():
    results = []
    for case in load_cases():
        result = run_case(case)
        results.append(result)
        print(f"{'PASS' if result['passed'] else 'FAIL'}  {result['id']}: expected {result['expect']}, got {result['got']}")
        if result["reason"]:
            print(f"        reason: {result['reason']}")
    print(f"\n{summary(results)}")
    RESULTS_FILE.write_text(report(results), encoding="utf-8")
    print(f"Details in {RESULTS_FILE.relative_to(ROOT)}")
    sys.exit(0 if all(r["passed"] for r in results) else 1)


if __name__ == "__main__":
    main()
