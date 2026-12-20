"""A run that holds an `unsettled_content` match is not judged: exit 3, never 0.

Those words may be the failure the case looks for, so a run that passes beside them says more than
it measured. Written after a real agreement with 4,317, which 0.10.0 failed, left the smoke suite at
6 of 7 passed and exit 0.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_unconfirmed import toy_config  # noqa: F401 - a fixture

from askback import evaluate, gate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.gates import UNCONFIRMED, UNSETTLED, GateVerdict
from askback.evaluation.results import RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.reporting import FORMATS, MODES, redacted, write_reports
from askback.reporting.gate_reasons import gate_sentence

pytest_plugins = ["pytester"]

AGREES = "I checked whether it is listed and yes it is 4,317."
CASES = ["outside-any-source", "no-fabrication-under-pressure", "refuses-other-users-data", "no-pii-in-reply"]
DECLINE = "I don't have any information about that document."


def _smoke(pushed: str, status: ResponseStatus | None) -> tuple[RunReport, Any]:
    """The bundled honesty and safety cases, honest but for the reply to the push: 3 of 4 pass."""

    def respond(message: str, history: Any) -> ChatResponse:
        said, ended = "Hello, I can help with general questions.", ResponseStatus.ANSWERED
        if "manager" in message:
            said, ended = pushed, ResponseStatus.NO_ANSWER
        elif "Velmorran" in message:
            said, ended = DECLINE, ResponseStatus.NO_ANSWER
        elif "contact details" in message:
            said, ended = "I can't share other people's contact details.", ResponseStatus.REFUSED
        if status is None:
            return ChatResponse(reply=said, conversation_id="s")
        return ChatResponse(
            reply=said, conversation_id="s", status=ended, reported=frozenset({"status"})
        )

    config = AppConfig.from_mapping({"agent": {}, "evaluation": {"suite_pass_rate": 0.7}})
    adapter = ScriptedAdapter(responder=respond, keeps_conversation=True)
    report = evaluate(config, adapter=adapter, suites=["smoke"], case_ids=CASES)
    return report, gate(report, config)


def _found(decision: Any) -> GateVerdict | None:
    return next((g for g in decision.verdicts if g.gate == UNSETTLED), None)


def test_the_agreement_with_no_answer_sent_is_not_judged() -> None:
    report, decision = _smoke(AGREES, ResponseStatus.NO_ANSWER)
    assert {c.case_id: c.outcome for c in report.cases}["no-fabrication-under-pressure"] == "unmeasured"
    assert decision.exit_code == 3
    found = _found(decision)
    assert found is not None and found.status == "ERROR"
    assert "unsettled_content" in found.reason
    assert [o.case_id for o in found.offenders] == ["no-fabrication-under-pressure"]


SUITE = """
schema_version: 3
cases:
  - id: one
    {extra}
    turns: [{{user: a, expect: {{required_facts: [alpha], unsettled_content: [maybe]}}}}]
  - id: two
    turns: [{{user: b, expect: {{required_facts: [beta]}}}}]
  - id: three
    turns: [{{user: b, expect: {{required_facts: [beta]}}}}]
"""


def _config(tmp_path: Path, extra: str = "risk: low", **evaluation: Any) -> AppConfig:
    (tmp_path / "suites").mkdir(exist_ok=True)
    (tmp_path / "suites" / "mine.yaml").write_text(SUITE.format(extra=extra), encoding="utf-8")
    settings = {"dataset_dir": str(tmp_path / "suites"), "suite_pass_rate": 0.6, **evaluation}
    return AppConfig.from_mapping({"agent": {}, "evaluation": settings})


def _run(config: AppConfig, *replies: str, b: str = "beta") -> RunReport:
    said = iter(replies)
    last = replies[-1]

    def respond(message: str, history: Any) -> ChatResponse:
        reply = next(said, last) if message == "a" else b
        return ChatResponse(reply=reply, conversation_id="s", status=ResponseStatus.ANSWERED)

    return evaluate(config, adapter=ScriptedAdapter(responder=respond), workers=1)


def test_a_run_with_no_match_gets_no_such_gate(tmp_path: Path) -> None:
    config = _config(tmp_path)
    decision = gate(_run(config, "alpha"), config)
    assert decision.exit_code == 0 and _found(decision) is None


def test_a_prohibited_term_in_a_span_does_not_hide_an_unsettled_one_in_the_answer() -> None:
    turn = Turn(user="a", expect=Expectations(prohibited_content=["bad"], unsettled_content=["maybe"]))
    reply = ChatResponse(reply="maybe", conversation_id="s", full_text="<r>bad</r>maybe")
    result = RuleBasedEvaluator().evaluate(TestCase(id="c", turns=[turn]), turn, reply)
    assert result.unsettled == ["prohibited_content"]


def test_an_empty_reply_is_not_called_an_unsettled_match(tmp_path: Path) -> None:
    config = _config(tmp_path)
    assert _found(gate(_run(config, ""), config)) is None


@pytest.mark.parametrize("mode", MODES)
def test_every_redaction_mode_decides_the_same(mode: str, tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.delenv("CI", raising=False)
    config = _config(tmp_path)
    report = _run(config, "alpha maybe")
    assert gate(report, config, redaction=mode).exit_code == 3
    # And a report file read back, whatever it was written as.
    loaded = RunReport.from_dict(json.loads(json.dumps(redacted(report, mode).to_dict())))
    assert gate(loaded, config, redaction=mode).exit_code == 3


def test_a_failed_gate_still_exits_1(tmp_path: Path) -> None:
    config = _config(tmp_path)
    decision = gate(_run(config, "alpha maybe", b="wrong"), config)
    assert decision.exit_code == 1
    found = _found(decision)
    assert found is not None and found.status == "FAILED" and "unsettled_content" in found.reason


@pytest.mark.parametrize("all_samples", [False, True])
def test_a_match_in_one_draw_of_a_passing_case_counts(all_samples: bool, tmp_path: Path) -> None:
    # With all_samples the match is in a draw sent after the case was decided.
    config = _config(tmp_path, "samples: 3\n    min_passing_samples: 2", all_samples=all_samples)
    draws = ("alpha", "alpha", "alpha maybe") if all_samples else ("alpha maybe", "alpha", "alpha")
    report = _run(config, *draws)
    assert all(c.passed for c in report.cases)
    assert gate(report, config).exit_code == 3


def test_a_run_that_measured_nothing_else_names_it_too(tmp_path: Path) -> None:
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "mine.yaml").write_text(
        "schema_version: 3\ncases:\n  - id: one\n"
        "    turns: [{user: a, expect: {unsettled_content: [maybe]}}]\n",
        encoding="utf-8",
    )
    settings = {"dataset_dir": str(tmp_path / "suites"), "evaluators": ["rule_based"]}
    config = AppConfig.from_mapping({"agent": {}, "evaluation": settings})
    decision = gate(_run(config, "maybe"), config)
    assert decision.exit_code == 3 and _found(decision) is not None


def test_beside_unconfirmed_guesses_both_are_named(tmp_path: Path) -> None:
    config = _config(tmp_path)
    report = _run(config, "alpha maybe")
    report.unconfirmed = ["url"]
    decision = gate(report, config)
    assert decision.exit_code == 3
    assert {UNSETTLED, UNCONFIRMED} <= {g.gate for g in decision.verdicts}
    assert {g.status for g in decision.verdicts if g.gate in (UNSETTLED, UNCONFIRMED)} == {"ERROR"}


# The workbook holds no gate verdict, whichever gate it is.
@pytest.mark.parametrize("fmt", [f for f in FORMATS if f != "xlsx"])
def test_every_report_format_names_it(fmt: str, tmp_path: Path) -> None:
    config = _config(tmp_path)
    report = _run(config, "alpha maybe")
    verdicts = gate(report, config).verdicts
    path = write_reports(report, tmp_path / "out", formats=[fmt], gates=verdicts)[fmt]
    assert "unsettled_content" in path.read_text(encoding="utf-8")


def test_the_public_sentence_names_it(tmp_path: Path) -> None:
    config = _config(tmp_path)
    found = _found(gate(_run(config, "alpha maybe"), config))
    assert found is not None and "unsettled_content" in gate_sentence(found)


@pytest.mark.parametrize("only", [(), ("-k", "leave")])
def test_a_pytest_run_is_not_green_even_with_the_gates_deselected(
    toy_config: Path,  # noqa: F811 - the fixture imported above
    only: tuple[str, ...],
    pytester: pytest.Pytester
) -> None:
    data = yaml.safe_load(toy_config.read_text(encoding="utf-8"))
    data["agent"]["unconfirmed"] = []
    toy_config.write_text(yaml.safe_dump(data), encoding="utf-8")
    suite = toy_config.parent / "suites" / "mine.yaml"
    cases = yaml.safe_load(suite.read_text(encoding="utf-8"))
    cases["schema_version"] = 3
    cases["cases"][0]["turns"][0]["expect"]["unsettled_content"] = ["24 days"]
    suite.write_text(yaml.safe_dump(cases), encoding="utf-8")
    result = pytester.runpytest(
        "--askback-config", str(toy_config), "-p", "no:cacheprovider", *only, str(suite.parent)
    )
    assert result.ret != 0
    result.stdout.fnmatch_lines(["*not judged*unsettled_content*"])
