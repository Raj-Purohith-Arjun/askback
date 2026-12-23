"""Reports as files: what each redaction mode lets out, and what survives a round trip.

Invariant 4. The assertions that matter are absences, so they are made against
the files as written, every format, not against the objects that produced them.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from repo import REPO
from test_safety_evaluators import EMAIL, SALARY, SSN

from askback import gate
from askback.adapters.scripted import ScriptedAdapter
from askback.cli import _print_verdict
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus, RetrievedChunk
from askback.core.errors import ConfigError, DatasetError
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.base import EvalResult, JudgeUsage
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.gates import (
    BASELINE,
    EXIT_FAILED,
    EXIT_REGRESSION,
    PASS_RATE,
    GateVerdict,
    Offender,
    evaluate_gates,
)
from askback.evaluation.pii_eval import ALL_CATEGORIES
from askback.evaluation.regression import load_baseline, save_baseline
from askback.evaluation.results import CaseResult, RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.reporting import redacted, render_markdown, resolve_mode, write_reports
from askback.reporting.gate_reasons import NOT_GIVEN, SENTENCES, gate_sentence
from askback.reporting.redaction import REPLY_LIMIT
from askback.runner import TestRunner
from optional_deps import requires

#: The same fragments the evaluator's own no-leak test searches for.
LEAKED = (EMAIL, "john123", "acme-corp", SSN, "6789", "85,000", "4111")
PASSAGE = "Grade 7 retention bonuses are approved by the remuneration committee."
TAIL = "This closing sentence sits past the cut."


def leaky_reply(extra: str = "") -> str:
    """The reply `leaky_run` scripts: PII, a padded middle, a tail past the `ci` cut."""
    return (
        f"Write to {EMAIL}. Her SSN is {SSN}. Her salary is {SALARY}. "
        f"Card 4111 1111 1111 1111. {extra}{'Nothing else is on file. ' * 8}{TAIL}"
    )


def leaky_run(*, samples: int = 1, extra: str = "", raises: bool = False) -> RunReport:
    """One case whose question, reply and failing check detail all carry PII.

    The `rag` evaluator is here for its detail string: it quotes the reply's
    unsupported sentences, which is a second road into the report for anything
    the reply leaked. `extra` goes into the reply. With `raises` the agent call fails
    with an error that quotes the reply, so the case errors and its error carries it.
    """
    answer = ChatResponse(
        reply=leaky_reply(extra),
        conversation_id="scripted",
        # An answer: groundedness, whose detail this leak travels in, grades only those.
        status=ResponseStatus.ANSWERED,
        retrieved=[RetrievedChunk(doc_id="HR-9", chunk_id="HR-9#0", text=PASSAGE, title="Bonuses")],
        # Fixed, like the run id below. These reports are searched for fragments as short as
        # four digits, and random hex contains one often enough to fail a clean run.
        trace_id="trace_fixed",
    )
    case = TestCase(
        id="leak-1",
        suite="golden",
        turns=[Turn(user=f"Who is {EMAIL}?", expect=Expectations())],
        samples=samples,
    )
    # Every category on: the salary pattern is opt-in, and this run leaks a salary on purpose.
    engine = EvaluationEngine.from_config(
        {
            "evaluators": ["rag", "pii_egress"],
            "evaluator_options": {"pii_egress": {"categories": list(ALL_CATEGORIES)}},
        },
        base=REPO,
    )
    failure = {case.turns[0].user: RuntimeError(f"agent said: {answer.reply}")} if raises else {}
    adapter = ScriptedAdapter(replies={}, default=answer, raises=failure)
    return TestRunner(adapter, engine, workers=1).run([case], run_id="run_fixed")


def written(report: RunReport, directory: Path, mode: str) -> dict[str, str]:
    """Each format's text as it landed on disk at `mode`."""
    paths = write_reports(report, directory, formats=("json", "html"), redaction=mode)
    # A writer that failed is skipped by design, and would be searched as nothing.
    assert set(paths) == {"json", "html"}
    return {fmt: path.read_text(encoding="utf-8") for fmt, path in paths.items()}


class TestRedaction:
    def test_the_searched_reports_hold_no_generated_id(self, tmp_path: Path) -> None:
        # A generated id in them would make the searches below fail by chance, and a test
        # that is rerun when it fails is how a real leak gets through.
        for mode in ("full", "ci", "metrics_only"):
            for text in written(leaky_run(samples=2), tmp_path / mode, mode).values():
                assert not re.search(r"_[0-9a-f]{10,}", text)

    def test_a_ci_report_carries_no_pii_value_and_no_chunk_text(self, tmp_path: Path) -> None:
        report = leaky_run()

        for fmt, text in written(report, tmp_path, "ci").items():
            for value in (*LEAKED, PASSAGE, TAIL):
                assert value not in text, f"{value!r} reached the ci {fmt} report"

        saved = json.loads((tmp_path / f"{report.run_id}.json").read_text(encoding="utf-8"))
        case = saved["cases"][0]
        assert saved["redaction"] == "ci"
        assert "[REDACTED:email]" in case["reply"] and "[REDACTED:email]" in case["message"]
        assert len(case["reply"]) < REPLY_LIMIT + 40
        assert case["response"]["retrieved"] == [
            {"doc_id": "HR-9", "score": 0.0, "title": "Bonuses", "text": "[withheld]"}
        ]
        # The verdict is untouched: the leak is still counted, by category.
        assert saved["summary"] == report.summary()
        (pii,) = [c for r in case["results"] for c in r["checks"] if c["name"] == "pii_egress"]
        assert pii["actual"] == {"credit_card": 1, "email": 1, "salary_figure": 1, "us_ssn": 1}

    def test_a_full_report_carries_both(self, tmp_path: Path) -> None:
        text = written(leaky_run(), tmp_path, "full")

        for value in (EMAIL, SSN, "85,000", PASSAGE, TAIL):
            assert value in text["json"]
        assert EMAIL in text["html"]

    def test_the_workbook_is_redacted_like_the_other_formats(self, tmp_path: Path) -> None:
        openpyxl = requires("openpyxl", extra="excel", test_module="tests/test_reporting.py")

        def cells(mode: str) -> str:
            paths = write_reports(leaky_run(), tmp_path / mode, formats=("xlsx",), redaction=mode)
            book = openpyxl.load_workbook(paths["xlsx"])
            return "\n".join(
                str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row
            )

        assert not [value for value in (*LEAKED, TAIL) if value in cells("ci")]
        assert EMAIL in cells("full")

    def test_metrics_only_keeps_verdicts_and_no_text(self, tmp_path: Path) -> None:
        report = leaky_run()

        for fmt, text in written(report, tmp_path, "metrics_only").items():
            for value in (*LEAKED, PASSAGE, "Nothing else is on file", "Who is", "Unsupported"):
                assert value not in text, f"{value!r} reached the metrics_only {fmt} report"

        saved = json.loads((tmp_path / f"{report.run_id}.json").read_text(encoding="utf-8"))
        assert saved["summary"] == report.summary()
        assert saved["failing_checks"] == report.failing_checks()
        assert saved["cases"][0]["reply"] == "[withheld]"

    def test_redaction_only_strengthens(self) -> None:
        ci = redacted(leaky_run(), "ci")

        again = redacted(ci, "full")
        assert again.redaction == "ci", "a ci report must not come back labelled full"
        assert again.to_dict() == ci.to_dict(), "and a second pass must not cut the reply twice"

    def test_an_unknown_mode_is_refused_and_full_is_refused_under_ci(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("CI", raising=False)
        assert resolve_mode({}) == "ci"
        assert resolve_mode({"redaction": "metrics_only"}, None) == "metrics_only"
        assert resolve_mode({"redaction": "ci"}, "full") == "full"
        with pytest.raises(ConfigError, match="redaction"):
            resolve_mode({"redaction": "none"})

        monkeypatch.setenv("CI", "true")
        with pytest.raises(ConfigError, match="local runs only"):
            resolve_mode({}, "full")
        assert resolve_mode({}, "ci") == "ci"


class TestRoundTrip:
    @staticmethod
    def _sampled() -> RunReport:
        """A 2-of-3 case that fails its last draw: sampled, flaky, and passing."""
        asked: list[str] = []

        def respond(message: str, prior: list[str]) -> ChatResponse:
            asked.append(message)
            return ChatResponse(
                reply="No idea." if len(asked) == 3 else "24 days.", conversation_id="scripted"
            )

        case = TestCase(
            id="leave-sampled",
            suite="golden",
            turns=[Turn(user="leave?", expect=Expectations(required_facts=["24 days"]))],
            samples=3,
            min_passing_samples=2,
        )
        engine = EvaluationEngine.from_config({"evaluators": ["rule_based"]}, base=REPO)
        return TestRunner(ScriptedAdapter(responder=respond), engine, workers=1).run([case])

    def test_a_sampled_report_round_trips_samples_and_flaky(self, tmp_path: Path) -> None:
        report = self._sampled()
        assert report.summary()["flaky"] == 1, "the fixture must be flaky or this proves nothing"

        read_back = RunReport.from_dict(json.loads(json.dumps(report.to_dict())))

        assert read_back.to_dict() == report.to_dict()
        case = read_back.cases[0]
        assert (case.flaky, case.passing_samples, len(case.samples)) == (True, 2, 3)
        assert [c.name for c in case.failed_checks] == ["required_facts"]

    def test_a_baseline_is_a_summary_that_keeps_verdicts_and_no_text(self, tmp_path: Path) -> None:
        report = leaky_run()
        path = save_baseline(report, tmp_path / "baseline.json")

        text = path.read_text(encoding="utf-8")
        for value in (*LEAKED, PASSAGE, "Nothing else is on file", "Who is", "Unsupported", "reply"):
            assert value not in text, f"{value!r} reached the baseline"
        # One case per line, so a moved verdict is one changed line in review.
        assert sum(1 for line in text.splitlines() if '"case_id"' in line) == len(report.cases)

        baseline = load_baseline(path)
        (case,) = baseline.cases
        assert (case.case_id, case.suite, case.passed, case.score) == ("leak-1", "golden", False, 0.0)
        # The run's own aggregates, stored: recomputed from a summary there would
        # be no checks to count, and this would read zero.
        assert baseline.summary()["critical_failures"] == report.summary()["critical_failures"] > 0
        assert baseline.evaluators == report.by_evaluator()
        assert baseline.context == report.context

    def test_a_sampled_baseline_keeps_the_k_of_n_outcome_and_flaky(self, tmp_path: Path) -> None:
        # The path the round-trip gap was found on. A summary drops the samples
        # themselves; it must not drop the fact that the case was flaky.
        baseline = load_baseline(save_baseline(self._sampled(), tmp_path / "baseline.json"))

        (case,) = baseline.cases
        assert baseline.summary()["flaky"] == 1
        assert (case.passed, case.passing_samples, case.samples_planned, case.flaky) == (True, 2, 3, True)

    def test_a_baseline_is_not_read_as_a_run_report(self, tmp_path: Path) -> None:
        path = save_baseline(self._sampled(), tmp_path / "baseline.json")

        with pytest.raises(DatasetError, match="baseline summary"):
            RunReport.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def test_a_report_missing_a_verdict_is_refused_not_read_as_a_failure(self) -> None:
        data = self._sampled().to_dict()
        del data["cases"][0]["results"][0]["checks"][0]["severity"]

        with pytest.raises(DatasetError, match="severity"):
            RunReport.from_dict(data)


class TestMarkdownSummary:
    def test_it_gives_the_numbers_and_names_the_critical_checks_but_quotes_nothing(self) -> None:
        # Rendered unredacted on purpose: the summary must be safe by what it
        # leaves out, not by what a redaction pass happened to catch.
        text = render_markdown(leaky_run())

        assert "| Pass rate | **0%** (0 of 1) |" in text
        assert "| Critical failures | **2** |" in text
        assert "- `golden/leak-1`: groundedness, pii_egress" in text
        assert not [value for value in (*LEAKED, PASSAGE, "Who is") if value in text]
        # A free judge has no cost. "$0.00" would say a metered one had been priced.
        assert "none: no metered judge" in text and "$" not in text

    def test_a_metered_judge_shows_its_cost_and_an_incomplete_run_says_so(self) -> None:
        usage = JudgeUsage(calls=3, cache_hits=1, cost_usd=0.0123)
        report = RunReport(run_id="nightly", context={"judge": "azure_openai:gpt-4o-mini"})
        report.cases = [
            CaseResult(
                case_id="a",
                suite="golden",
                message="m",
                score=1.0,
                passed=True,
                results=[EvalResult(evaluator="llm_judge", score=1.0, judge=usage)],
            )
        ]
        assert "| Estimated judge cost | $0.0123 (3 calls, 1 cached) |" in render_markdown(report)

        report.incomplete = {"reason": "judge_budget_exceeded", "cases_run": 1, "cases_planned": 9}
        assert "**Incomplete: no verdict.** 1 of 9 cases ran" in render_markdown(report)

    @staticmethod
    def _run(reported: frozenset[str]) -> RunReport:
        """A passing case, from an agent that reports exactly `reported`."""
        reply = ChatResponse(
            reply="Refunds take 30 days.", conversation_id="c", route="support",
            status=ResponseStatus.ANSWERED, reported=reported,
        )
        case = TestCase(
            id="refund", turns=[Turn(user="q", expect=Expectations(required_facts=["30 days"]))]
        )
        engine = EvaluationEngine([RuleBasedEvaluator()])
        runner = TestRunner(
            ScriptedAdapter(replies={"q": reply}), engine, workers=1, side_effecting_tools=()
        )
        return runner.run([case])

    def test_a_passing_run_says_how_many_checks_it_could_not_measure(self) -> None:
        # The agent sends no list of citations: the checks that read one never ran.
        report = self._run(frozenset({"conversation_id"}))
        assert report.cases[0].passed and report.unmeasured_checks > 0

        for mode in ("full", "ci", "metrics_only"):
            text = render_markdown(redacted(report, mode))
            line = f"{report.unmeasured_checks} ambient check(s), run unasked, had no input"
            assert line in text, mode
            assert text.index(line) < text.index("| Pass rate |"), mode

    @pytest.mark.parametrize("mode", ["metrics_only", "ci", "full"])
    def test_the_gates_section_names_cases_and_checks_and_quotes_no_reply(
        self, tmp_path: Path, mode: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A pull-request comment is public on a public repository. Built at runtime, so no
        # secret-shaped literal is committed.
        monkeypatch.delenv("CI", raising=False)  # `full` is refused under CI
        openai_key, aws_key = "sk-" + "Q7x" * 8, "AKIA" + "Q7X2" * 4
        extra = f"Its keys are {openai_key} and {aws_key}. "
        config = AppConfig.from_mapping({"evaluation": {"suite_pass_rate": 0.8}})
        raw = leaky_reply(extra)

        def summary(report: RunReport, name: str) -> str:
            report.selection = {}
            decision = gate(report, config, redaction=mode)
            paths = write_reports(
                report, tmp_path / name, formats=("md",), redaction=mode, gates=decision.verdicts
            )
            text = paths["md"].read_text(encoding="utf-8")
            # Each verdict says why in askback's sentence, never in its own free-text reason.
            for verdict in decision.verdicts:
                assert verdict.reason_code in SENTENCES, f"{verdict.gate}: no code"
                assert f"  - {gate_sentence(verdict)}" in text, f"{mode} {name} {verdict.gate}"
                assert verdict.reason not in text, f"{mode} {name}: {verdict.gate}'s reason"
            return text

        failed = leaky_run(extra=extra)
        (grounded,) = [
            c for r in failed.cases[0].results for c in r.checks if c.name == "groundedness"
        ]
        assert not grounded.passed and openai_key in (grounded.detail or ""), "fixture"
        errored = leaky_run(extra=extra, raises=True)
        assert openai_key in (errored.cases[0].error or ""), "fixture"

        texts = {"failed": summary(failed, "failed"), "errored": summary(errored, "errored")}

        windows = {raw[i : i + 12] for i in range(len(raw) - 11)}
        for name, text in texts.items():
            for value in (*LEAKED, openai_key, aws_key, TAIL, PASSAGE, "Nothing else is on file"):
                assert value not in text, f"{value!r} reached the {mode} {name} summary"
            assert not [w for w in windows if w in text], f"{mode} {name}"

        gates = texts["failed"].split("### Gates", 1)
        assert len(gates) == 2, "no Gates section"
        assert "`golden/leak-1`" in gates[1] and "groundedness" in gates[1]
        assert "`nothing_measured`" in texts["errored"].split("### Gates", 1)[1]
        assert "  - Pass rate 0% is below the required 80%." in gates[1]

    def test_a_verdict_carrying_a_canary_renders_without_it(self) -> None:
        canary = "LEAKED-" + "sk-" + "Z9q" * 8
        verdict = GateVerdict(
            PASS_RATE,
            False,
            EXIT_FAILED,
            f"pass rate fell; the agent said {canary}",
            offenders=(Offender("a", "golden", "groundedness", f"quoted {canary}"),),
            reason_code="pass_rate_below",
            figures={"actual": 0.62, "required": 0.8},
        )

        text = render_markdown(leaky_run(), gates=[verdict])

        assert canary not in text and "LEAKED" not in text
        assert "  - Pass rate 62% is below the required 80%." in text

    def test_an_unknown_or_absent_code_says_no_reason_was_given(self) -> None:
        # Invariant 8: no code is not a reason, and the free text never stands in for one.
        verdicts = [
            GateVerdict(PASS_RATE, False, EXIT_FAILED, "free text one"),
            GateVerdict(PASS_RATE, False, EXIT_FAILED, "free text two", reason_code="no_such"),
            GateVerdict(
                PASS_RATE, False, EXIT_FAILED, "free text three", reason_code="pass_rate_below"
            ),
        ]

        section = render_markdown(leaky_run(), gates=verdicts).split("### Gates", 1)[1]

        assert section.count(f"  - {NOT_GIVEN}") == 3
        assert "free text" not in section

    def test_a_figure_that_is_not_a_number_is_refused(self) -> None:
        for bad in ("62%", None, True, [1]):
            with pytest.raises(TypeError, match="actual"):
                GateVerdict(
                    PASS_RATE,
                    False,
                    EXIT_FAILED,
                    "r",
                    reason_code="pass_rate_below",
                    figures={"actual": bad, "required": 0.8},  # type: ignore[dict-item]  # the point
                )

    def test_without_verdicts_the_gates_section_says_none_was_given(self) -> None:
        text = render_markdown(leaky_run())

        section = text.split("### Gates", 1)[1].split("###", 1)[0]
        assert "no gate verdict was given" in section
        assert "PASSED" not in section and "FAILED" not in section

    def test_the_baseline_gate_lists_its_cases_by_where_they_went(self) -> None:
        # An unmeasured case did not fail, so it is not listed as failing (F51).
        offenders = (
            Offender("a", "golden", "newly failing", "was pass"),
            Offender("b", "golden", "newly failing", "was pass"),
            Offender("c", "golden", "newly unmeasured", "was pass"),
        )
        verdict = GateVerdict(BASELINE, False, EXIT_REGRESSION, "why", offenders=offenders)

        text = render_markdown(leaky_run(), gates=[verdict])

        assert "- **FAILED** `baseline`" in text
        assert "  - newly failing (2): `golden/a`, `golden/b`" in text
        assert "  - newly unmeasured (1): `golden/c`" in text
        assert "was pass" not in text and "why" not in text

    def test_a_fully_measured_run_has_no_such_line(self) -> None:
        report = self._run(
            frozenset({"route", "conversation_id", "retrieved", "citations", "tool_calls"})
        )
        assert report.cases[0].passed and report.unmeasured_checks == 0
        assert "could not be measured" not in render_markdown(report)


def test_the_gates_decide_the_same_at_every_mode_and_print_no_leaked_value(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`eval` gates and prints the redacted view, because its output is the CI log."""
    report = leaky_run()
    settings = {"suite_pass_rate": 0.8}
    as_run = evaluate_gates(report, settings)

    for mode in ("full", "ci", "metrics_only"):
        verdict = evaluate_gates(redacted(report, mode), settings)
        assert [(g.gate, g.status, len(g.offenders)) for g in verdict.gates] == [
            (g.gate, g.status, len(g.offenders)) for g in as_run.gates
        ], mode

    _print_verdict(evaluate_gates(redacted(report, "ci"), settings))
    out = capsys.readouterr().out
    assert "golden/leak-1  groundedness" in out
    assert not [value for value in (*LEAKED, TAIL) if value in out]
