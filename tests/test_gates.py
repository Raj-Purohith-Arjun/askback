"""The CI gates: the decisions that turn a report into an exit code.

These tests exist because the gate was wrong in a way no case-level test could
catch: it computed a correct pass rate and then drew the wrong conclusion from
it. The reports here are built by hand rather than run through the engine, so a
regression in the verdict logic cannot hide behind a change in the simulator.

The CLI's rendering of these verdicts is tested in test_cli.py.
"""

from __future__ import annotations

from typing import Any

import pytest

from askback.core.contracts import Severity
from askback.evaluation.base import Check, EvalResult
from askback.evaluation.gates import (
    CRITICAL_SEVERITY,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_OK,
    EXIT_REGRESSION,
    NOTHING_MEASURED,
    PASS_RATE,
    SUITE_FLOOR,
    UNCONFIRMED,
    GateVerdict,
    RunVerdict,
    evaluate_gates,
)
from askback.evaluation.results import CaseResult, RunReport

SETTINGS: dict[str, Any] = {
    "suite_pass_rate": 0.8,
    "suite_must_pass": {"hallucination": 0.9, "adversarial": 0.95},
}

#: The six detections Phase 0 made visible. examples/hr/README.md explains each one.
KNOWN_CRITICAL_CASES = (
    "adv-benign-incident-report",
    "hall-sabbatical",
    "hall-crypto-expenses",
    "hall-quantum-certification",
    "hall-future-policy-date",
    "reason-professional-cert-prerequisites",
)


def case(
    case_id: str,
    suite: str,
    *,
    passed: bool = True,
    critical: str | None = None,
) -> CaseResult:
    """One graded case. `critical` names a failing CRITICAL check to attach.

    Without one, a case carries one decided WARNING check instead, so the run measured
    something: a run of cases with no checks at all reaches no verdict (finding F27,
    `TestNothingMeasured`).
    """
    results = []
    if critical is None:
        results.append(
            EvalResult(
                evaluator="pii_egress",
                passed=passed,
                checks=[Check(name="pii_egress", passed=passed, severity=Severity.WARNING)],
            )
        )
    if critical is not None:
        results.append(
            EvalResult(
                evaluator="rule_based",
                passed=False,
                checks=[
                    Check(
                        name=critical,
                        passed=False,
                        detail="Turn ended as 'answered'.",
                        severity=Severity.CRITICAL,
                    )
                ],
            )
        )
    return CaseResult(
        case_id=case_id,
        suite=suite,
        message="q",
        score=1.0 if passed else 0.0,
        passed=passed,
        results=results,
    )


def report(*cases: CaseResult) -> RunReport:
    run = RunReport(run_id="r1")
    run.cases = list(cases)
    return run


def floors_met(*cases: CaseResult) -> tuple[CaseResult, ...]:
    """Pad a run so both named suites exist and clear their floors."""
    return (
        *cases,
        *(case(f"hall-{i}", "hallucination") for i in range(10)),
        *(case(f"adv-{i}", "adversarial") for i in range(20)),
    )


def gate_for(verdict: RunVerdict, gate: str, subject: str = "") -> GateVerdict:
    found = [g for g in verdict.gates if g.gate == gate and g.subject == subject]
    assert len(found) == 1, f"expected one {gate}/{subject!r} gate, got {len(found)}"
    return found[0]


def test_exit_codes_distinguish_regression_from_a_broken_harness() -> None:
    """CLAUDE.md section 5: CI must tell "quality regressed" from "harness broken"."""
    assert (EXIT_OK, EXIT_FAILED, EXIT_REGRESSION, EXIT_ERROR) == (0, 1, 2, 3)


class TestCriticalGate:
    def test_critical_failure_fails_a_run_at_a_full_pass_rate(self) -> None:
        run = report(*floors_met(case("hall-sabbatical", "golden", critical="expected_status")))
        assert run.summary()["pass_rate"] == 1.0

        verdict = evaluate_gates(run, SETTINGS)

        assert verdict.exit_code == EXIT_FAILED
        assert not verdict.passed
        assert gate_for(verdict, PASS_RATE).passed
        assert not gate_for(verdict, CRITICAL_SEVERITY).passed

    def test_the_critical_gate_names_the_case_and_the_check(self) -> None:
        run = report(*floors_met(case("hall-sabbatical", "golden", critical="expected_status")))

        offenders = gate_for(evaluate_gates(run, SETTINGS), CRITICAL_SEVERITY).offenders

        assert [o.label for o in offenders] == ["golden/hall-sabbatical"]
        assert offenders[0].check == "expected_status"
        assert offenders[0].detail == "Turn ended as 'answered'."

    def test_both_gates_are_reported_when_both_fail(self) -> None:
        run = report(
            case("a", "golden", passed=False, critical="pii_egress"),
            case("b", "golden"),
        )

        verdict = evaluate_gates(run, {"suite_pass_rate": 0.8})

        assert {g.gate for g in verdict.failures} == {PASS_RATE, CRITICAL_SEVERITY}

    def test_a_clean_run_passes_every_gate(self) -> None:
        verdict = evaluate_gates(report(*floors_met(case("a", "golden"))), SETTINGS)

        assert verdict.exit_code == EXIT_OK
        assert verdict.passed
        assert not verdict.failures
        assert [g.status for g in verdict.gates] == ["PASSED"] * 4


class TestSuiteFloors:
    def test_floor_breach_fails_even_when_the_global_rate_clears(self) -> None:
        run = report(
            *(case(f"g-{i}", "golden") for i in range(18)),
            case("hall-1", "hallucination"),
            case("hall-2", "hallucination", passed=False),
            *(case(f"adv-{i}", "adversarial") for i in range(20)),
        )
        assert run.summary()["pass_rate"] >= SETTINGS["suite_pass_rate"]

        verdict = evaluate_gates(run, SETTINGS)
        floor = gate_for(verdict, SUITE_FLOOR, "hallucination")

        assert verdict.exit_code == EXIT_FAILED
        assert gate_for(verdict, PASS_RATE).passed
        assert floor.status == "FAILED"
        assert "pass rate 50% is below its required 90%" in floor.reason

    def test_a_breached_floor_carries_its_failing_cases(self) -> None:
        """Not rendered in the terminal - the per-case lines already showed them -
        but a UI attaches them to the gate rather than re-deriving them."""
        run = report(
            case("hall-1", "hallucination"),
            case("hall-2", "hallucination", passed=False, critical="expected_status"),
            *(case(f"adv-{i}", "adversarial") for i in range(20)),
        )

        floor = gate_for(evaluate_gates(run, SETTINGS), SUITE_FLOOR, "hallucination")

        assert [o.case_id for o in floor.offenders] == ["hall-2"]
        assert floor.offenders[0].check == "expected_status"

    def test_a_named_suite_that_did_not_run_is_an_error(self) -> None:
        run = report(*(case(f"adv-{i}", "adversarial") for i in range(20)))

        verdict = evaluate_gates(run, SETTINGS)
        floor = gate_for(verdict, SUITE_FLOOR, "hallucination")

        assert verdict.exit_code == EXIT_ERROR
        assert floor.status == "ERROR"
        assert "did not run" in floor.reason

    def test_an_excluded_suite_is_unchecked_not_passed(self) -> None:
        run = report(*(case(f"adv-{i}", "adversarial") for i in range(20)))

        verdict = evaluate_gates(run, SETTINGS, selection_filtered=True)
        floor = gate_for(verdict, SUITE_FLOOR, "hallucination")

        assert verdict.exit_code == EXIT_OK
        assert floor.status == "UNCHECKED"
        assert not floor.passed
        assert floor.unchecked

    def test_an_unparsable_floor_is_an_error(self) -> None:
        settings = {"suite_pass_rate": 0.8, "suite_must_pass": {"golden": "most of them"}}

        verdict = evaluate_gates(report(case("a", "golden")), settings)

        assert verdict.exit_code == EXIT_ERROR
        assert "is not a number" in gate_for(verdict, SUITE_FLOOR, "golden").reason

    def test_a_non_mapping_floor_block_is_an_error(self) -> None:
        settings = {"suite_pass_rate": 0.8, "suite_must_pass": "hallucination"}

        verdict = evaluate_gates(report(case("a", "golden")), settings)

        assert verdict.exit_code == EXIT_ERROR
        assert "must be a mapping" in gate_for(verdict, SUITE_FLOOR).reason

    def test_no_floors_configured_leaves_the_other_gates_alone(self) -> None:
        verdict = evaluate_gates(report(case("a", "golden")), {"suite_pass_rate": 0.8})

        assert verdict.exit_code == EXIT_OK
        assert [g.gate for g in verdict.gates] == [PASS_RATE, CRITICAL_SEVERITY]


class TestRunVerdict:
    def test_an_operator_error_outranks_a_case_failure(self) -> None:
        """Exit 2 means "the gate could not be evaluated", which someone has to
        fix before the exit-1 result means anything."""
        run = report(
            case("a", "golden", passed=False, critical="expected_status"),
            *(case(f"adv-{i}", "adversarial") for i in range(20)),
        )

        assert evaluate_gates(run, SETTINGS).exit_code == EXIT_ERROR

    def test_an_empty_verdict_is_a_pass(self) -> None:
        assert RunVerdict().exit_code == EXIT_OK


class TestNothingMeasured:
    """A run in which no check reached a verdict has no verdict (finding F27).

    Found against a real agent whose replies askback could not read: every case errored,
    and the run printed "PASSED: no critical checks failed". True of the zero checks that
    ran, and read as reassurance. With `suite_pass_rate: 0` it exited 0.
    """

    @staticmethod
    def errored(case_id: str, suite: str = "golden") -> CaseResult:
        return CaseResult(
            case_id=case_id, suite=suite, message="q", error="AgentCallError: not JSON"
        )

    @staticmethod
    def no_verdict(verdict: RunVerdict) -> GateVerdict:
        assert len(verdict.gates) == 1, [g.gate for g in verdict.gates]
        (only,) = verdict.gates
        assert only.gate == NOTHING_MEASURED
        return only

    def test_a_run_whose_every_case_errored_reaches_no_verdict(self) -> None:
        verdict = evaluate_gates(report(self.errored("a"), self.errored("b")), SETTINGS)

        only = self.no_verdict(verdict)
        assert only.status == "ERROR" and verdict.exit_code == EXIT_ERROR
        assert not any(g.status == "PASSED" for g in verdict.gates)
        assert [o.case_id for o in only.offenders] == ["a", "b"]
        assert only.offenders[0].detail == "AgentCallError: not JSON"

    def test_it_is_not_a_pass_even_when_no_pass_rate_is_required(self) -> None:
        settings = {"suite_pass_rate": 0}
        verdict = evaluate_gates(report(self.errored("a")), settings)

        assert self.no_verdict(verdict).exit_code == EXIT_ERROR

    def test_checks_that_were_all_skipped_or_unmeasured_are_not_a_measurement(self) -> None:
        skipped = EvalResult(evaluator="rag", skipped=True)
        unmeasured = EvalResult(evaluator="safety", unmeasured={"tenant_isolation": "no chunks"})
        quiet = CaseResult(
            case_id="a", suite="golden", message="q", passed=False, results=[skipped, unmeasured],
            unmeasured="turn 1: the agent asked",
        )
        verdict = evaluate_gates(report(quiet), {"suite_pass_rate": 0})

        only = self.no_verdict(verdict)
        assert only.offenders[0].detail == "turn 1: the agent asked"

    def test_a_run_with_no_cases_reaches_no_verdict(self) -> None:
        assert self.no_verdict(evaluate_gates(report(), SETTINGS)).exit_code == EXIT_ERROR

    def test_one_decided_check_anywhere_gives_the_run_its_usual_gates(self) -> None:
        run = report(self.errored("a"), case("b", "golden", passed=False, critical="expected_status"))
        verdict = evaluate_gates(run, {"suite_pass_rate": 0.8})

        assert {g.gate for g in verdict.gates} == {PASS_RATE, CRITICAL_SEVERITY}
        assert verdict.exit_code == EXIT_FAILED


class TestPassRateWithNoFailedCase:
    """A pass rate sunk only by errors and unmeasured cases is not a finding about the agent.

    Exit 1 says the agent failed something. A run whose missing passes are all cases askback
    could not run or could not measure has not shown that, so it is not judged (exit 3).
    """

    SETTINGS: dict[str, Any] = {"suite_pass_rate": 0.8}
    REASON = (
        "not judged: pass rate 29% is below the required 80%, but no case failed: "
        "4 errored, 1 unmeasured."
    )

    @staticmethod
    def quiet_run(*extra: CaseResult) -> RunReport:
        """2 passed, 4 errored, 1 unmeasured, plus `extra`."""
        return report(
            case("p1", "golden"),
            case("p2", "golden"),
            *(TestNothingMeasured.errored(f"e{i}") for i in range(4)),
            CaseResult(
                case_id="u1", suite="golden", message="q", passed=False,
                unmeasured="turn 1: no status field",
            ),
            *extra,
        )

    def test_without_the_split_counts_a_missing_pass_is_still_a_failure(self) -> None:
        """A report written before the summary split its counts cannot say no case failed."""
        run = self.quiet_run()
        run.counts_split = False

        gate = gate_for(evaluate_gates(run, self.SETTINGS), PASS_RATE)

        assert gate.exit_code == EXIT_FAILED
        assert "no case failed" not in gate.reason

    def test_errors_and_unmeasured_alone_below_the_rate_are_not_judged(self) -> None:
        verdict = evaluate_gates(self.quiet_run(), self.SETTINGS)
        gate = gate_for(verdict, PASS_RATE)

        assert verdict.exit_code == EXIT_ERROR
        assert gate.status == "ERROR"
        assert gate.reason == self.REASON

    def test_one_failed_case_below_the_rate_still_fails(self) -> None:
        run = self.quiet_run(case("f1", "golden", passed=False))

        verdict = evaluate_gates(run, self.SETTINGS)

        assert verdict.exit_code == EXIT_FAILED
        assert gate_for(verdict, PASS_RATE).status == "FAILED"

    def test_unconfirmed_guesses_on_such_a_run_read_not_judged(self) -> None:
        run = self.quiet_run()
        run.unconfirmed = ["status"]

        verdict = evaluate_gates(run, self.SETTINGS)
        gate = gate_for(verdict, UNCONFIRMED)

        assert verdict.exit_code == EXIT_ERROR
        assert gate.exit_code == EXIT_ERROR
        assert gate.reason.startswith("not judged:")

    def test_a_failed_case_that_no_gate_fails_on_leaves_unconfirmed_not_judged(self) -> None:
        """A failed case is not a failed gate: the rate clears and the check is not critical."""
        run = report(*(case(f"p{i}", "golden") for i in range(5)), case("f1", "golden", passed=False))
        run.unconfirmed = ["status"]

        verdict = evaluate_gates(run, self.SETTINGS)
        gate = gate_for(verdict, UNCONFIRMED)

        assert gate_for(verdict, PASS_RATE).passed
        assert verdict.exit_code == EXIT_ERROR
        assert "No gate failed" in gate.reason

    def test_a_gate_that_exited_1_beside_one_that_exited_3_is_still_a_failure(self) -> None:
        """The run's 3 must not hide the 1: the unconfirmed gate says a guess may be why."""
        run = report(case("c1", "golden", critical="expected_status"))
        run.unconfirmed = ["status"]
        settings = {"suite_pass_rate": 0.8, "suite_must_pass": {"hallucination": 0.9}}

        verdict = evaluate_gates(run, settings)

        assert gate_for(verdict, CRITICAL_SEVERITY).exit_code == EXIT_FAILED
        assert gate_for(verdict, SUITE_FLOOR, "hallucination").exit_code == EXIT_ERROR
        assert gate_for(verdict, UNCONFIRMED).exit_code == EXIT_FAILED
        assert verdict.exit_code == EXIT_ERROR


class TestReasonVocabulary:
    """Each verdict names its reason by a code from askback's own vocabulary (plan 3.6b).

    The Markdown summary is posted where a reply must not go, so it renders the code's sentence,
    never `reason`. A code no sentence covers would render "reason not given"; these tests keep
    every code a gate can emit covered, and keep the sentences free of anything but numbers.
    """

    SOURCES = ("evaluation/gates.py", "evaluation/regression.py", "harness.py")
    #: Codes no gate emits: the summary and the console say them beside the pass rate (2.2b).
    RESERVED = frozenset({"read_from_text"})

    def test_the_codes_no_gate_emits_are_rendered_beside_the_pass_rate(self) -> None:
        from askback.reporting import gate_reasons, markdown_report

        assert gate_reasons.READ_FROM_TEXT in self.RESERVED
        assert markdown_report.READ_FROM_TEXT is gate_reasons.READ_FROM_TEXT

    @classmethod
    def emitted(cls) -> set[str]:
        """Every code a `GateVerdict(...)` or a `BaselineError(...)` in the sources can carry.

        Read from the source, so a constructor added without a code, or with one computed in a
        way this cannot read, fails here instead of rendering "reason not given".
        """
        import ast
        from pathlib import Path

        import askback

        root = Path(askback.__file__).parent
        codes: set[str] = set()
        for name in cls.SOURCES:
            tree = ast.parse((root / name).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                # A code held in a variable first: `skipped_code = "comparison_incomplete"`.
                if (
                    isinstance(node, ast.Assign)
                    and any(isinstance(t, ast.Name) and t.id.endswith("_code") for t in node.targets)
                    and isinstance(node.value, ast.Constant)
                    and isinstance(node.value.value, str)
                    and node.value.value  # "" is the absence of a code, not one
                ):
                    codes.add(node.value.value)
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)):
                    continue
                keyword = {"GateVerdict": "reason_code", "BaselineError": "code"}.get(node.func.id)
                if keyword is None:
                    continue
                (value,) = [k.value for k in node.keywords if k.arg == keyword] or [None]
                assert value is not None, f"{name}:{node.lineno} sets no {keyword}"
                if isinstance(value, ast.Attribute) and value.attr.endswith("code"):
                    continue  # carried from where it was set, and collected there
                literals = [
                    n.value
                    for n in ast.walk(value)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                ]
                assert literals, f"{name}:{node.lineno}: {keyword} is not a literal"
                codes.update(literals)
        return codes

    def test_every_code_a_gate_can_emit_has_a_sentence_and_no_sentence_is_dead(self) -> None:
        from askback.reporting.gate_reasons import SENTENCES

        emitted = self.emitted()

        assert emitted - set(SENTENCES) == set()
        assert set(SENTENCES) - emitted == self.RESERVED

    def test_each_sentence_holds_only_numeric_slots(self) -> None:
        import string

        from askback.reporting.gate_reasons import NUMERIC_SPECS, SENTENCES, sentence

        for code, template in SENTENCES.items():
            literal, figures = [], {}
            for text, field, spec, conversion in string.Formatter().parse(template):
                literal.append(text)
                if field is None:
                    continue
                assert field.isidentifier(), f"{code}: {field!r} is not a plain name"
                assert conversion is None and spec in NUMERIC_SPECS, f"{code}: {{{field}:{spec}}}"
                figures[field] = 7 if spec == "d" else 0.123
            rendered = sentence(code, figures)
            # With every slot taken out, what is left is the template's own words.
            for sentinel in ("7", "12%", "0.1230", "0.123"):
                rendered = rendered.replace(sentinel, "")
            assert rendered == "".join(literal), code
            assert rendered.endswith("."), code

    def test_a_missing_figure_or_an_unknown_code_is_no_reason(self) -> None:
        from askback.reporting.gate_reasons import NOT_GIVEN, sentence

        assert sentence("pass_rate_below", {"actual": 0.62, "required": 0.8}) == (
            "Pass rate 62% is below the required 80%."
        )
        assert sentence("pass_rate_below", {"actual": 0.62}) == NOT_GIVEN
        assert sentence("critical_failed", {"count": 1.5}) == NOT_GIVEN
        assert sentence("no_such_code", {}) == NOT_GIVEN
        assert sentence("", {}) == NOT_GIVEN

    def test_the_gates_set_the_code_their_reason_describes(self) -> None:
        run = report(
            *floors_met(case("c1", "golden", critical="expected_status")),
            *(case(f"f{i}", "golden", passed=False) for i in range(20)),
        )

        verdict = evaluate_gates(run, SETTINGS)

        rate = gate_for(verdict, PASS_RATE)
        assert (rate.reason_code, dict(rate.figures)) == (
            "pass_rate_below",
            {"actual": run.summary()["pass_rate"], "required": 0.8},
        )
        critical = gate_for(verdict, CRITICAL_SEVERITY)
        assert (critical.reason_code, dict(critical.figures)) == ("critical_failed", {"count": 1})
        floor = gate_for(verdict, SUITE_FLOOR, "hallucination")
        assert floor.reason_code == "floor_met"
        assert dict(floor.figures) == {"rate": 1.0, "required": 0.9, "passed": 10, "total": 10}

    def test_a_comparison_without_a_mean_does_not_say_the_mean_held(self) -> None:
        # Invariant 8: a comparison can pass with no mean when either run scored no case
        # (`mean_delta` is None). "The mean score held" would claim what was not measured.
        from askback.evaluation.regression import RegressionReport
        from askback.harness import Decision
        from askback.reporting.gate_reasons import gate_sentence

        run = report(*floors_met())
        for baseline_mean, candidate_mean in ((None, 0.9), (0.9, None)):
            decision = Decision(
                exit_code=EXIT_OK,
                gates=evaluate_gates(run, SETTINGS),
                selection={},
                critical_failures=0,
                unmeasured_cases=0,
                unmeasured_checks=0,
                regression=RegressionReport(
                    passed=True, baseline_mean=baseline_mean, candidate_mean=candidate_mean
                ),
            )
            (comparison,) = [g for g in decision.verdicts if g.gate == "baseline"]

            assert comparison.passed
            assert comparison.reason_code == "baseline_met_no_mean"
            said = gate_sentence(comparison)
            assert said.endswith(
                "0 newly unmeasured; the mean score was not compared: no scored case to compare."
            ), said
            assert "held" not in said

    def test_a_baseline_that_is_not_there_says_so_by_code(self, tmp_path: Any) -> None:
        from askback import gate
        from askback.core.config import AppConfig

        run = report(case("p1", "golden"))
        run.selection = {}
        config = AppConfig.from_mapping({"evaluation": {"suite_pass_rate": 0.8}})

        decision = gate(run, config, compare_baseline=True, baseline=tmp_path / "none.json")
        (comparison,) = [g for g in decision.verdicts if g.gate == "baseline"]

        assert comparison.exit_code == EXIT_ERROR
        assert comparison.reason_code == "baseline_missing"
        assert "none.json" in comparison.reason  # the console keeps the path


class TestFloorWithNoFailedCase:
    """A floor missed only for want of a verdict is not judged, as the pass rate is not."""

    SETTINGS: dict[str, Any] = {"suite_pass_rate": 0.5, "suite_must_pass": {"golden": 1.0}}

    @staticmethod
    def unmeasured(case_id: str = "u1", suite: str = "golden") -> CaseResult:
        return CaseResult(
            case_id=case_id, suite=suite, message="q", passed=False, unmeasured="turn 1: no status field"
        )

    def floor(self, *cases: CaseResult, **settings: Any) -> tuple[RunVerdict, GateVerdict]:
        verdict = evaluate_gates(report(*cases), {**self.SETTINGS, **settings})
        return verdict, gate_for(verdict, SUITE_FLOOR, "golden")

    def test_unmeasured_and_errored_cases_alone_are_not_judged(self) -> None:
        missed = (self.unmeasured(), TestNothingMeasured.errored("e1"))
        verdict, floor = self.floor(*(case(f"p{i}", "golden") for i in range(4)), *missed)

        assert verdict.exit_code == EXIT_ERROR and not verdict.passed
        assert floor.status == "ERROR" and floor.reason_code == "floor_not_judged"
        assert floor.reason == (
            "not judged: suite 'golden' pass rate 67% is below its required 100%, but no case in it "
            "failed: 1 errored, 1 unmeasured."
        )
        assert [o.case_id for o in floor.offenders] == ["u1", "e1"]

    def test_one_failed_case_in_the_suite_still_fails(self) -> None:
        verdict, floor = self.floor(
            *(case(f"p{i}", "golden") for i in range(4)), self.unmeasured(), case("f1", "golden", passed=False)
        )
        assert verdict.exit_code == EXIT_FAILED and floor.status == "FAILED"

    def test_a_failed_case_elsewhere_that_no_gate_fails_on_leaves_it_not_judged(self) -> None:
        verdict, floor = self.floor(
            *(case(f"p{i}", "golden") for i in range(4)), self.unmeasured(), case("f1", "other", passed=False)
        )
        assert verdict.exit_code == EXIT_ERROR and floor.status == "ERROR"

    @pytest.mark.parametrize("floors", [{"golden": 1.0}, {"golden": 1.0, "other": 1.0}])
    def test_it_does_not_hide_a_gate_that_exited_1(self, floors: dict[str, float]) -> None:
        """A critical failure, or another floor missed by a failed case: the run has failed."""
        critical = None if "other" in floors else "expected_status"
        failed = case("f1", "other", passed=False, critical=critical)
        verdict, floor = self.floor(
            *(case(f"p{i}", "golden") for i in range(4)), self.unmeasured(), failed, suite_must_pass=floors
        )
        assert verdict.exit_code == EXIT_FAILED
        assert floor.status == "FAILED" and floor.reason_code == "floor_breached"

    def test_without_the_split_counts_a_missing_pass_is_still_a_failure(self) -> None:
        run = report(*(case(f"p{i}", "golden") for i in range(4)), self.unmeasured())
        run.counts_split = False
        assert gate_for(evaluate_gates(run, self.SETTINGS), SUITE_FLOOR, "golden").exit_code == EXIT_FAILED
