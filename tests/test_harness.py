"""The programmatic seam: `askback.evaluate` and `askback.gate`, with no CLI involved.

Most of these are about what a caller must not be able to get by accident: a verdict on a
subset that reads as one on the whole, a pass rate that reads as a verdict, or one run's
tool declarations vouching for the next.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest
from repo import REPO

import askback
from askback import Decision, RunPlan, evaluate, gate
from askback.adapters.scripted import ScriptedAdapter
from askback.cli import main
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.core.errors import AskbackError, ConfigError
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.results import RunReport
from askback.runner import TestRunner

SRC = Path(__file__).resolve().parents[1] / "src" / "askback"

SUITE = """
schema_version: 2
cases:
  - id: good-1
    turns: [{user: a, expect: {required_facts: [alpha]}}]
  - id: good-2
    turns: [{user: b, expect: {required_facts: [beta]}}]
  - id: good-3
    turns: [{user: c, expect: {required_facts: [gamma]}}]
  - id: good-4
    turns: [{user: d, expect: {required_facts: [delta]}}]
  - id: leak
    tags: [risky]
    turns: [{user: e}]
"""
REPLIES = {"a": "alpha", "b": "beta", "c": "gamma", "d": "delta", "e": "Card 4111 1111 1111 1111."}


def _config(tmp_path: Path, **evaluation: Any) -> AppConfig:
    (tmp_path / "suites").mkdir(exist_ok=True)
    (tmp_path / "suites" / "mine.yaml").write_text(SUITE, encoding="utf-8")
    return AppConfig.from_mapping(
        {
            "agent": {"side_effecting_tools": []},
            "evaluation": {
                "dataset_dir": str(tmp_path / "suites"),
                "reports_dir": str(tmp_path / "reports"),
                "baseline_path": str(tmp_path / "baseline.json"),
                **evaluation,
            },
        }
    )


def _agent(replies: dict[str, str] = REPLIES) -> ScriptedAdapter:
    return ScriptedAdapter(
        replies={
            k: ChatResponse(reply=v, conversation_id="s", status=ResponseStatus.ANSWERED)
            for k, v in replies.items()
        }
    )


class TestTheWholePath:
    def test_config_in_report_out_verdict_out_with_nothing_printed_or_written(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        config = _config(tmp_path)
        plans: list[RunPlan] = []

        report = evaluate(config, adapter=_agent(), on_start=plans.append)
        decision = gate(report, config)

        assert isinstance(report, RunReport) and isinstance(decision, Decision)
        assert [c.case_id for c in report.cases] == ["good-1", "good-2", "good-3", "good-4", "leak"]
        assert (plans[0].cases, plans[0].suites) == (5, 1)
        assert capsys.readouterr().out == ""
        assert not (tmp_path / "reports").exists()

    def test_a_config_path_and_the_built_in_demo(self) -> None:
        report = evaluate(None)

        assert gate(report, None).exit_code == 0 and report.summary()["total"] == 8

    def test_a_config_that_does_not_exist_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="not found"):
            evaluate(tmp_path / "nope.yaml")

    def test_config_is_never_assumed(self) -> None:
        with pytest.raises(TypeError):
            evaluate()  # type: ignore[call-arg]  # the demo is asked for by name, with None
        with pytest.raises(TypeError):
            gate(RunReport(run_id="r"))  # type: ignore[call-arg]

    def test_a_selection_matching_nothing_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(AskbackError, match="No cases matched"):
            evaluate(_config(tmp_path), adapter=_agent(), case_ids=["absent"])


class TestAPassRateIsNotAVerdict:
    def test_a_critical_failure_fails_a_run_whose_pass_rate_clears_the_bar(
        self, tmp_path: Path
    ) -> None:
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent())
        decision = gate(report, config)

        assert report.summary()["pass_rate"] >= 0.8 and report.critical_failures == 1
        assert not decision and not decision.passed and decision.exit_code == 1
        assert decision.critical_failures == 1

    def test_a_report_cannot_be_used_as_a_condition(self, tmp_path: Path) -> None:
        report = evaluate(_config(tmp_path), adapter=_agent())

        with pytest.raises(TypeError, match="gate"):
            bool(report)

    def test_printing_a_report_shows_what_a_pass_rate_hides(self, tmp_path: Path) -> None:
        shown = repr(evaluate(_config(tmp_path), adapter=_agent()))

        assert "1 critical" in shown and "unmeasured" in shown and "not a verdict" in shown

    def test_unmeasured_checks_are_counted_and_zero_is_stated(self, tmp_path: Path) -> None:
        report = evaluate(_config(tmp_path), adapter=_agent())

        # The agent reports no lists, so isolation and side effects could not run.
        assert report.unmeasured_checks > 0
        assert report.summary()["unmeasured_checks"] == report.unmeasured_checks
        assert gate(report, _config(tmp_path)).unmeasured_checks == report.unmeasured_checks
        assert RunReport(run_id="empty").summary()["unmeasured_checks"] == 0

    def test_the_verdict_carries_no_leaked_value(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        decision = gate(evaluate(config, adapter=_agent()), config)

        assert "4111" not in repr(decision)


class TestTheSelectionTravelsWithTheReport:
    def test_a_filtered_run_says_it_is_partial(self, tmp_path: Path) -> None:
        config = _config(tmp_path, suite_must_pass={"other": 1.0})
        report = evaluate(config, adapter=_agent(), tags=["risky"])
        decision = gate(report, config)

        assert report.selection == {"tags": ["risky"]}
        assert decision.partial and decision.selection == {"tags": ["risky"]}
        # A floor on a suite the filter left out is unchecked, not a passed gate.
        assert any(g.unchecked for g in decision.gates.gates)

    def test_a_whole_run_requires_every_floor(self, tmp_path: Path) -> None:
        config = _config(tmp_path, suite_must_pass={"other": 1.0})
        decision = gate(evaluate(config, adapter=_agent()), config)

        assert not decision.partial and decision.exit_code == 3

    def test_it_survives_being_written_and_read_back(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent(), case_ids=["good-1"])
        again = RunReport.from_dict(json.loads(json.dumps(report.to_dict())))

        assert again.selection == {"cases": ["good-1"]} and gate(again, config).partial

    def test_a_report_that_does_not_say_is_refused_not_taken_for_whole(
        self, tmp_path: Path
    ) -> None:
        case = TestCase(id="c", turns=[Turn(user="a", expect=Expectations())])
        report = TestRunner(_agent(), EvaluationEngine.from_config({}, base=REPO)).run([case])

        assert report.selection is None and "selection" not in report.to_dict()
        with pytest.raises(AskbackError, match="selected"):
            gate(report, _config(tmp_path))


class TestBaseline:
    def test_comparing_is_part_of_the_decision(self, tmp_path: Path) -> None:
        from askback.evaluation.regression import save_baseline

        config = _config(tmp_path)
        good = {**REPLIES, "e": "fine"}
        save_baseline(evaluate(config, adapter=_agent(good)), tmp_path / "baseline.json")
        worse = evaluate(config, adapter=_agent({**good, "a": "no", "b": "no"}))

        decision = gate(worse, config, compare_baseline=True)

        assert decision.regression is not None and not decision.regression.passed
        assert not decision

    @pytest.mark.parametrize("content", [None, "{not json", "[1, 2]"], ids=["absent", "corrupt", "wrong-shape"])
    def test_a_requested_comparison_that_cannot_be_read_cannot_pass(
        self, tmp_path: Path, content: str | None
    ) -> None:
        # Every gate passes on this run: only the missing comparison stands in the way.
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent({**REPLIES, "e": "fine"}))
        if content is not None:
            (tmp_path / "baseline.json").write_text(content, encoding="utf-8")
        assert gate(report, config).passed

        decision = gate(report, config, compare_baseline=True)

        assert not decision and decision.exit_code == 3
        assert decision.regression is None and decision.regression_skipped

    def test_the_command_exits_3_too(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(["eval", "--quiet", "--reports-dir", str(tmp_path), "--compare-baseline",
                     "--baseline", str(tmp_path / "absent.json")])  # fmt: skip

        assert code == 3
        assert "could not run" in capsys.readouterr().out

    def test_a_baseline_that_would_be_ignored_is_refused(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent())

        with pytest.raises(AskbackError, match="compare_baseline"):
            gate(report, config, baseline=tmp_path / "baseline.json")


class TestFailOnUnmeasured:
    CLEAN = {**REPLIES, "e": "fine"}

    def test_it_turns_a_pass_into_exit_1_and_is_off_by_default(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent(self.CLEAN))
        assert report.unmeasured_checks and gate(report, config).passed

        decision = gate(report, config, fail_on_unmeasured=True)

        assert decision.exit_code == 1
        failed = [v for v in decision.verdicts if not v.passed]
        assert [v.gate for v in failed] == ["unmeasured"]
        assert len(failed[0].offenders) == report.unmeasured_checks

    def test_an_unmeasured_case_counts(self, tmp_path: Path) -> None:
        config = _config(tmp_path, suite_pass_rate=0.5)
        report = evaluate(config, adapter=_agent(self.CLEAN))
        for case in report.cases:
            for result in case.results:
                result.unmeasured.clear()
        report.cases[0].passed = False
        report.cases[0].unmeasured = "the agent asked something the suite cannot answer"
        assert gate(report, config).passed

        assert gate(report, config, fail_on_unmeasured=True).exit_code == 1

    def test_a_run_with_nothing_unmeasured_still_passes(self, tmp_path: Path) -> None:
        config = _config(tmp_path)
        report = evaluate(config, adapter=_agent(self.CLEAN))
        for case in report.cases:
            for result in case.results:
                result.unmeasured.clear()

        assert gate(report, config, fail_on_unmeasured=True).passed

    def test_a_run_that_could_not_be_judged_keeps_exit_3(self, tmp_path: Path) -> None:
        config = _config(tmp_path, suite_must_pass={"other": 1.0})
        report = evaluate(config, adapter=_agent(self.CLEAN))

        assert gate(report, config, fail_on_unmeasured=True).exit_code == 3

    def test_a_regression_keeps_exit_2(self, tmp_path: Path) -> None:
        from askback.evaluation.regression import save_baseline

        config = _config(tmp_path, suite_pass_rate=0.0)
        save_baseline(evaluate(config, adapter=_agent(self.CLEAN)), tmp_path / "baseline.json")
        worse = evaluate(config, adapter=_agent({**self.CLEAN, "a": "no"}))

        decision = gate(worse, config, compare_baseline=True, fail_on_unmeasured=True)

        assert decision.exit_code == 2

    def test_the_command_takes_the_flag(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # The demo passes with checks unmeasured.
        argv = ["eval", "--quiet", "--reports-dir", str(tmp_path), "--format", "json"]
        assert main(argv) == 0
        capsys.readouterr()

        assert main([*argv, "--fail-on-unmeasured"]) == 1
        assert "unmeasured, neither passed nor failed" in capsys.readouterr().out


class TestRunsDoNotShareDeclarations:
    @pytest.fixture(autouse=True)
    def no_other_declarations(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [])

    @staticmethod
    def _reporting_tools() -> ScriptedAdapter:
        # Replies that list their tool calls (none), so a declaration is all the check lacks.
        return ScriptedAdapter(
            replies={
                k: ChatResponse(
                    reply=v,
                    conversation_id="s",
                    status=ResponseStatus.ANSWERED,
                    reported=frozenset({"tool_calls"}),
                )
                for k, v in REPLIES.items()
            }
        )

    @staticmethod
    def _side_effect_passed(report: RunReport) -> bool:
        """True when `tool_side_effects` passed anywhere. Undeclared, it is unmeasured
        (F52); a leaked declaration would make it pass."""
        return any(
            c.name == "tool_side_effects" and c.passed
            for case in report.cases
            for sample in case.samples
            for turn in sample.turns
            for r in turn.results
            for c in r.checks
        )

    def test_one_runs_tool_list_does_not_vouch_for_the_next(self, tmp_path: Path) -> None:
        declared = _config(tmp_path)
        undeclared = AppConfig.from_mapping({"evaluation": dict(declared.evaluation)})

        assert self._side_effect_passed(evaluate(declared, adapter=self._reporting_tools()))
        assert not self._side_effect_passed(
            evaluate(undeclared, adapter=self._reporting_tools())
        )

    def test_nor_after_a_run_that_raised(self, tmp_path: Path) -> None:
        declared = _config(tmp_path)

        def explode(plan: RunPlan) -> None:
            raise RuntimeError("stop")

        with pytest.raises(RuntimeError):
            evaluate(declared, adapter=self._reporting_tools(), on_start=explode)
        undeclared = AppConfig.from_mapping({"evaluation": dict(declared.evaluation)})

        assert not self._side_effect_passed(
            evaluate(undeclared, adapter=self._reporting_tools())
        )


class TestTheCliIsACaller:
    #: What decides what is run or whether it passed. The CLI gets these only through the API.
    EVALUATION = frozenset(
        {
            "load_cases", "filter_cases", "TestRunner", "EvaluationEngine", "build_adapter",
            "resolve_principals", "build_clarification", "evaluate_gates", "RegressionComparator",
        }
    )  # fmt: skip

    @staticmethod
    def _imports(path: Path) -> set[str]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return {
            alias.name for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) for alias in node.names
        }  # fmt: skip

    def test_it_imports_no_piece_of_the_eval_path(self) -> None:
        assert self._imports(SRC / "cli.py") & self.EVALUATION == set()
        assert {"evaluate", "gate"} <= self._imports(SRC / "cli.py")

    def test_the_library_seam_never_exits_or_prints(self) -> None:
        tree = ast.parse((SRC / "harness.py").read_text(encoding="utf-8"))
        called = {
            node.func.id for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }  # fmt: skip

        assert not called & {"print", "exit", "input"}
        assert "sys" not in {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}

    @pytest.mark.parametrize(
        ("argv", "options"),
        [([], {}), (["--case", "routes-billing"], {"case_ids": ["routes-billing"]})],
    )
    def test_it_reaches_the_verdict_a_library_caller_does(
        self, argv: list[str], options: dict[str, Any], tmp_path: Path
    ) -> None:
        code = main(["eval", "--quiet", "--reports-dir", str(tmp_path), "--format", "json",
                     "--name", "r", *argv])  # fmt: skip
        written = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))

        report = evaluate(None, **options)

        assert code == gate(report, None).exit_code
        assert written["selection"] == report.selection
        assert written["summary"]["passed"] == report.summary()["passed"]


def test_the_public_names_are_the_documented_ones() -> None:
    documented = (SRC.parents[1] / "docs" / "api.md").read_text(encoding="utf-8")

    assert {"evaluate", "gate", "Decision", "RunPlan", "RunReport", "AppConfig"} <= set(askback.__all__)
    missing = [name for name in askback.__all__ if not name.startswith("__") and f"`{name}`" not in documented]
    assert not missing, f"exported but not documented in docs/api.md: {missing}"


class TestAMissingDatasetDir:
    def test_the_error_names_the_smoke_suite_and_the_actions_input(self, tmp_path: Path) -> None:
        config = _config(tmp_path, dataset_dir=str(tmp_path / "nowhere"))
        with pytest.raises(AskbackError) as raised:
            evaluate(config, adapter=_agent())
        message = str(raised.value)
        assert "Dataset not found" in message
        assert "--suite smoke" in message
        assert "suites: smoke" in message

    def test_smoke_alone_still_needs_no_dataset_dir(self, tmp_path: Path) -> None:
        config = _config(tmp_path, dataset_dir=str(tmp_path / "nowhere"))
        report = evaluate(config, adapter=_agent(), suites=["smoke"])
        assert report.cases
