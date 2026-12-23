"""An unmeasured check is reported as declared or ambient, and both are still reported.

Declared: the case wrote what it asserts, or, for `tool_side_effects`, the config names tools that
act on the world. Ambient: it runs unasked. The split is reporting only: no verdict reads it, and
neither kind is a pass (invariants 1 and 8).
"""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import pytest

from askback import AppConfig, evaluate, gate
from askback.adapters.scripted import ScriptedAdapter
from askback.cli import main
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import Check, EvalResult
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.results import CaseResult, RunReport, merge_reports, not_run_lines
from askback.pytest_plugin import outcome
from askback.reporting import redacted, render_html, render_junit, render_markdown, render_sarif
from askback.runner import TestRunner

ROOT = Path(__file__).resolve().parents[1]
OK = Check(name="required_facts", passed=True, score=1.0)


def _report(*results: EvalResult, **fields: Any) -> RunReport:
    case = CaseResult(
        case_id="c1", suite="golden", message="q", passed=True, score=1.0, results=list(results)
    )
    fields.setdefault("declared_split", True)
    return RunReport(run_id="r1", cases=[case], selection={}, **fields)


def _mixed() -> RunReport:
    return _report(
        EvalResult(
            "safety",
            checks=[OK],
            unmeasured={"must_not_leak": "nothing", "tenant_isolation": "no passages"},
            declared_unmeasured=["must_not_leak"],
        )
    )


def _ambient_only() -> RunReport:
    return _report(EvalResult("rag", checks=[OK], unmeasured={"groundedness": "no passages"}))


def _run(tmp_path: Path, agent: dict[str, Any], expect: str) -> tuple[RunReport, AppConfig]:
    (tmp_path / "suites").mkdir()
    (tmp_path / "suites" / "mine.yaml").write_text(
        "schema_version: 2\ncases:\n  - id: c1\n    turns: [{user: a, expect: " + expect + "}]\n",
        encoding="utf-8",
    )
    config = AppConfig.from_mapping(
        {"agent": agent, "evaluation": {"dataset_dir": str(tmp_path / "suites")}}
    )
    reply = ChatResponse(reply="alpha", conversation_id="s", status=ResponseStatus.ANSWERED)
    return evaluate(config, adapter=ScriptedAdapter(replies={"a": reply})), config


def _split(report: RunReport) -> tuple[set[str], set[str]]:
    results = [r for c in report.cases for r in c.results]
    return (
        {f"{r.evaluator}.{n}" for r in results for n in r.declared_not_run},
        {f"{r.evaluator}.{n}" for r in results for n in r.ambient_not_run},
    )


class TestWhatCountsAsDeclared:
    def test_a_declared_check_with_no_input_is_declared_and_blocks_the_pass(
        self, tmp_path: Path
    ) -> None:
        report, config = _run(tmp_path, {}, "{expected_route: hr}")

        declared, ambient = _split(report)
        assert "rule_based.expected_route" in declared and "safety.tenant_isolation" in ambient
        assert not report.cases[0].passed and not gate(report, config).passed

    def test_declared_tools_and_no_tool_calls_is_declared_and_named_in_the_headline(
        self, tmp_path: Path
    ) -> None:
        report, config = _run(
            tmp_path, {"side_effecting_tools": ["refund_order"]}, "{required_facts: [alpha]}"
        )

        declared, ambient = _split(report)
        assert declared == {"safety.tool_side_effects"} and "safety.tool_side_effects" not in ambient
        assert report.declared_unmeasured_checks == 1
        headline = not_run_lines(report)[0]
        assert headline.startswith("1 declared check(s)") and "safety.tool_side_effects" in headline
        # Reporting only: the case asked for none of it, so the verdict is what it was.
        assert report.cases[0].passed and gate(report, config).exit_code == 0

    @pytest.mark.parametrize("agent", [{}, {"side_effecting_tools": []}])
    def test_no_tool_named_leaves_it_ambient(self, tmp_path: Path, agent: dict[str, Any]) -> None:
        report, _ = _run(tmp_path, agent, "{required_facts: [alpha]}")

        declared, ambient = _split(report)
        assert not declared and "safety.tool_side_effects" in ambient

    def test_ambient_ones_are_counted_turn_no_row_into_a_pass_and_move_no_exit(
        self, tmp_path: Path
    ) -> None:
        report, config = _run(tmp_path, {}, "{required_facts: [alpha]}")

        assert report.declared_unmeasured_checks == 0
        assert report.ambient_unmeasured_checks == report.unmeasured_checks > 0
        names = {c.name for case in report.cases for r in case.results for c in r.checks}
        assert not names & {n for r in report.cases[0].results for n in r.unmeasured}
        assert gate(report, config).exit_code == 0
        assert gate(report, config, fail_on_unmeasured=True).exit_code == 1
        assert gate(report, config).ambient_unmeasured_checks == report.ambient_unmeasured_checks


class TestItSurvivesTheReport:
    @pytest.mark.parametrize("mode", ["full", "ci", "metrics_only"])
    def test_round_trip_and_redaction_keep_the_split(self, tmp_path: Path, mode: str) -> None:
        report, _ = _run(
            tmp_path, {"side_effecting_tools": ["refund_order"]}, "{required_facts: [alpha]}"
        )
        data = json.loads(json.dumps(redacted(report, mode).to_dict()))

        back = RunReport.from_dict(data)

        assert _split(back) == _split(report)
        summary = data["summary"]
        assert summary["declared_unmeasured_checks"] == 1
        assert summary["ambient_unmeasured_checks"] == summary["unmeasured_checks"] - 1

    def test_a_report_that_never_recorded_it_is_not_told_that_none_was_declared(self) -> None:
        data = _ambient_only().to_dict()
        del data["summary"]["declared_unmeasured_checks"]
        del data["summary"]["ambient_unmeasured_checks"]

        old = RunReport.from_dict(data)

        assert old.declared_unmeasured_checks is None and old.ambient_unmeasured_checks is None
        assert "declared_unmeasured_checks" not in old.summary()
        assert not_run_lines(old) == [
            "1 check(s), not cases, could not be measured: neither passed nor failed."
        ]
        for text in (render_markdown(old), render_html(old), render_sarif(old, ())):
            assert "ambient" not in text
        # None declared cannot be read from it, so the total stays a warning.
        results = json.loads(render_sarif(old, ()))["runs"][0]["results"]
        total = next(r for r in results if r["ruleId"] == "askback/unmeasured-total")
        assert total["level"] == "warning"
        junit = ET.fromstring(render_junit(old, ()))
        messages = [node.attrib["message"] for node in junit.iter("skipped")]
        assert messages and not any(m.startswith("ambient:") for m in messages)
        properties = {p.attrib["name"] for p in junit.iter("property")}
        assert "askback.unmeasured_checks" in properties
        assert not properties & {
            "askback.declared_unmeasured_checks",
            "askback.ambient_unmeasured_checks",
        }


def test_a_headline_names_five_checks_and_counts_the_rest() -> None:
    report = _report(
        EvalResult("rag", checks=[OK], unmeasured={f"c{n}": "none" for n in range(8)})
    )

    [line] = not_run_lines(report)

    assert "rag.c0, rag.c1, rag.c2, rag.c3, rag.c4 and 3 more." in line and "rag.c5" not in line


class TestEveryOutput:
    def test_markdown_names_both_declared_first(self) -> None:
        text = render_markdown(_mixed())

        assert text.index("1 declared check(s)") < text.index("1 ambient check(s)")
        assert "`safety.must_not_leak`" in text and "`safety.tenant_isolation`" in text

    def test_html_marks_each_row_and_states_both_counts(self) -> None:
        text = render_html(_mixed())

        assert "not measured (declared)" in text and "not measured (ambient)" in text
        assert "1 declared check(s)" in text and "1 ambient check(s)" in text

    def test_junit_keeps_the_names_and_marks_the_ambient_one(self) -> None:
        root = ET.fromstring(render_junit(_mixed(), ()))
        skipped = {
            node.attrib["name"]: node.find("skipped").attrib["message"]  # type: ignore[union-attr]
            for node in root.iter("testcase")
            if node.find("skipped") is not None
        }

        assert skipped["c1 :: safety.must_not_leak (unmeasured)"] == "nothing"
        assert skipped["c1 :: safety.tenant_isolation (unmeasured)"] == "ambient: no passages"
        values = {p.attrib["name"]: p.attrib["value"] for p in root.iter("property")}
        assert values["askback.declared_unmeasured_checks"] == "1"
        assert values["askback.ambient_unmeasured_checks"] == "1"
        assert values["askback.unmeasured_checks"] == "2"

    @pytest.mark.parametrize(
        ("report", "level", "said"),
        [(_mixed(), "warning", "1 declared check(s)"), (_ambient_only(), "note", "1 ambient")],
    )
    def test_sarif_warns_for_declared_and_only_notes_ambient(
        self, report: RunReport, level: str, said: str
    ) -> None:
        results = json.loads(render_sarif(report, ()))["runs"][0]["results"]

        total = next(r for r in results if r["ruleId"] == "askback/unmeasured-total")
        assert total["level"] == level and said in total["message"]["text"]
        notes = [r["message"]["text"] for r in results if r["ruleId"].startswith("unmeasured/")]
        assert notes and all("(declared)" in n or "(ambient)" in n for n in notes)

    def test_the_pytest_warning_names_declared_apart_from_ambient(self) -> None:
        [(_, message)] = outcome(_mixed().cases[0]).warnings

        assert message.index("declared: safety.must_not_leak") < message.index(
            "ambient: safety.tenant_isolation"
        )

    def test_the_console(self, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
        assert main(["eval", "--reports-dir", str(tmp_path)]) == 0

        said = capsys.readouterr().out
        assert "ambient check(s), run unasked, not measured" in said and "declared check" not in said


def test_the_recorded_phase_b_runs_split_as_predicted() -> None:
    """Predicted before the code: no declared check went without input in any askback run."""
    raw = ROOT / "examples" / "reference-agent" / "phase-b" / "raw"
    reports = sorted(raw.glob("P[12]/*/*/report/run_*.json"))
    assert len(reports) == 28
    declared = ambient = 0
    for path in reports:
        data = json.loads(path.read_text(encoding="utf-8"))
        results = [r for c in RunReport.from_dict(data).cases for r in c.results]
        declared += sum(len(r.declared_not_run) for r in results)
        ambient += sum(len(r.ambient_not_run) for r in results)
        # These reports predate `declared_by_config` and their config names a tool, so an
        # unmeasured `tool_side_effects` would be declared and counted here as ambient.
        assert not any("tool_side_effects" in r.unmeasured for r in results), path
    assert declared == 0 and ambient > 0


@pytest.mark.parametrize(("tools", "split"), [(None, False), ((), True), (("refund_order",), True)])
def test_a_runner_claims_the_split_only_when_told_what_the_config_names(
    tools: tuple[str, ...] | None, split: bool
) -> None:
    case = TestCase(id="c1", turns=[Turn(user="a", expect=Expectations())])
    reply = ChatResponse(reply="alpha", conversation_id="s", status=ResponseStatus.ANSWERED)
    runner = TestRunner(
        ScriptedAdapter(replies={"a": reply}),
        EvaluationEngine.from_config({}, base=ROOT),
        workers=1,
        side_effecting_tools=tools,
    )

    report = runner.run([case])

    assert ("declared_unmeasured_checks" in report.summary()) is split
    assert report.declared_unmeasured_checks == (
        None if tools is None else int(bool(tools))
    )


def test_a_report_nothing_marked_claims_no_split() -> None:
    assert RunReport(run_id="r").declared_unmeasured_checks is None
    assert merge_reports([], "r").declared_split is False
