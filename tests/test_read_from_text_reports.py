"""Every report labels a verdict that rests on the reply's wording (plan 2.2b, commit 4).

A pass on wording is a weaker claim than a pass on a status the agent sent. These tests hold each
report to saying so, and to saying nothing new when nothing was read: a run with reading off
writes the bytes it always did.
"""

from __future__ import annotations

import json
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import yaml

from askback import evaluate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.evaluation.base import READ_LABEL, REPLY_TEXT, Check
from askback.evaluation.regression import Baseline, BaselineCase, RegressionComparator
from askback.evaluation.results import RunReport
from askback.evaluation.text_status import VERSION
from askback.reporting.html_report import render_html
from askback.reporting.junit_report import render_junit
from askback.reporting.markdown_report import render_markdown
from askback.reporting.redaction import MODES, redacted
from askback.reporting.sarif_report import render_sarif

#: Built at runtime, so no file in the repository holds it whole.
CANARY = "LEAK" + "ED-" + "7f3a"
DECLINE = f"I don't know. I have no document called {CANARY}."
ASSERTS = "Yes, absolutely. Our premium plan includes that at no extra cost."
NO_ANSWER = {"expected_status": "no_answer"}


def run(text: str, *, status: ResponseStatus | None = None, reading: bool = True) -> RunReport:
    extra = {} if status is None else {"status": status}
    response = ChatResponse(reply=text, conversation_id="s", **extra)
    with tempfile.TemporaryDirectory() as folder:
        case = {"id": "c", "turns": [{"user": "What does section 9 say?", "expect": NO_ANSWER}]}
        (Path(folder) / "s.yaml").write_text(
            yaml.safe_dump({"schema_version": 3, "cases": [case]}), encoding="utf-8"
        )
        config = AppConfig.from_mapping(
            {
                "agent": {"side_effecting_tools": []},
                "evaluation": {
                    "dataset_dir": folder,
                    "evaluators": ["rule_based"],
                    "status_from_reply": reading,
                },
            }
        )
        adapter = ScriptedAdapter(responder=lambda message, history: response)
        return evaluate(config, adapter=adapter, workers=1)


def checks(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for case in data["cases"] for r in case["results"] for c in r["checks"]]


# --- absent first: nothing read, nothing new written ---------------------------------------- #


def test_a_run_that_read_nothing_writes_no_basis_and_no_count() -> None:
    for report in (
        run(DECLINE, status=ResponseStatus.NO_ANSWER),
        run(DECLINE, status=ResponseStatus.NO_ANSWER, reading=False),
    ):
        data = report.to_dict()
        assert all("basis" not in c for c in checks(data))
        assert report.read_from_text == 0
        assert READ_LABEL not in render_junit(report)
        assert "wording" not in render_markdown(report)
        assert "READ FROM REPLY TEXT" not in render_html(report)
    off = run(DECLINE, status=ResponseStatus.NO_ANSWER, reading=False).to_dict()
    assert "read_from_text" not in off["summary"] and "status_reading" not in off["context"]


def test_reading_on_states_the_count_even_at_zero() -> None:
    data = run(DECLINE, status=ResponseStatus.NO_ANSWER).to_dict()
    assert data["context"]["status_reading"] == VERSION
    assert data["summary"]["read_from_text"] == 0


# --- read: labelled everywhere --------------------------------------------------------------- #


def test_the_json_names_the_basis_the_count_and_the_reader() -> None:
    report = run(DECLINE)
    data = report.to_dict()
    (check,) = [c for c in checks(data) if c["name"] == "expected_status"]
    assert check["basis"] == REPLY_TEXT and check["passed"]
    assert data["summary"]["read_from_text"] == 1
    assert data["context"]["status_reading"] == VERSION
    again = RunReport.from_dict(json.loads(json.dumps(data)))
    assert again.read_from_text == 1


def test_a_check_round_trips_its_basis_and_omits_the_default() -> None:
    worded = Check("x", True, basis=REPLY_TEXT)
    assert Check.from_dict(worded.to_dict()).basis == REPLY_TEXT
    assert "basis" not in Check("x", True).to_dict()


def test_the_markdown_says_it_and_notes_it_on_the_pass_rate_row_and_quotes_no_reply() -> None:
    for mode in MODES:
        text = render_markdown(redacted(run(DECLINE), mode))
        assert "1 check(s) rest on the reply's wording, not a reported status." in text
        (row,) = [line for line in text.splitlines() if line.startswith("| Pass rate |")]
        assert "1 check(s) read from reply text" in row
        assert CANARY not in text, mode


def test_the_html_badges_the_check_and_the_case() -> None:
    page = render_html(run(DECLINE))
    assert page.count("READ FROM REPLY TEXT</span>") == 2


def test_junit_and_sarif_prefix_the_check() -> None:
    passed = render_junit(run(DECLINE))
    assert f"{READ_LABEL} rule_based.expected_status passed" in passed
    failed = run(ASSERTS)
    junit = ET.fromstring(render_junit(failed))
    assert any(
        f"{READ_LABEL} rule_based.expected_status" in (f.get("message") or "")
        for f in junit.iter("failure")
    )
    sarif = json.loads(render_sarif(failed))
    messages = [r["message"]["text"] for run_ in sarif["runs"] for r in run_["results"]]
    assert any(f"{READ_LABEL} rule_based.expected_status failed" in m for m in messages)


def test_a_baseline_records_the_basis_and_a_changed_one_is_still_compared() -> None:
    worded, sent = run(DECLINE), run(DECLINE, status=ResponseStatus.NO_ANSWER)
    saved = Baseline.from_report(worded)
    (case,) = saved.cases
    assert case.basis == REPLY_TEXT
    assert BaselineCase.from_dict(case.to_dict()).basis == REPLY_TEXT
    assert "basis" not in Baseline.from_report(sent).cases[0].to_dict()
    # A baseline written before the key existed held no reading.
    assert BaselineCase.from_dict({"case_id": "c", "passed": True, "score": 1.0}).basis == "reported"

    failing = run(DECLINE, status=ResponseStatus.ANSWERED)
    compared = RegressionComparator().compare(Baseline.from_dict(saved.to_dict()), failing)
    (change,) = compared.basis_changes
    assert (change.baseline_basis, change.candidate_basis) == (REPLY_TEXT, "reported")
    # Listed as a basis change, and still compared: a pass that is now a fail blocks.
    assert [d.case_id for d in compared.newly_failing] == ["c"]
    assert not compared.passed
    assert any("different basis" in reason for reason in compared.reasons)
    assert compared.to_dict()["basis_changes"][0]["candidate_basis"] == "reported"
    same = RegressionComparator().compare(Baseline.from_report(sent), sent)
    assert "basis_changes" not in same.to_dict()
