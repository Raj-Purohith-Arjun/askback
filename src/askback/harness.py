"""Run a suite and decide the result from Python: what `askback eval` does, as a library.

    from askback import evaluate, gate

    report = evaluate("askback.yaml")
    decision = gate(report, "askback.yaml")
    if not decision:
        ...

Two functions, because they answer different questions. `evaluate` runs and measures.
`gate` decides, and deciding is evaluation logic in its own right: a run with a high pass
rate fails on one critical check. A `RunReport` therefore refuses to be used as a
condition, and says what a pass rate leaves out when it is printed.

What was run travels on the report (`RunReport.selection`). The gates treat a filtered run
differently, and a caller made to repeat the filter would sooner or later forget it and
read a verdict on a subset as one on the whole. A report that does not say what was
selected is refused, never assumed whole.

Nothing here prints, exits the process or writes a file. Callbacks report progress;
`askback.reporting.write_reports` writes, redacting by default. The report held in memory
is NOT redacted: it carries whole replies.

The example simulator is never imported here. A config with `agent.adapter: in_process`
needs its engine passed in, which is how the CLI supplies it.

Runs in one process are serialised. Side-effecting-tool declarations are a process-wide
registry, so a run removes the ones it added when it ends; without that, one config's
`side_effecting_tools: []` would let the next, undeclared, run pass the check.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .adapters.base import AgentAdapter
from .adapters.factory import (
    _agent_section,
    _side_effecting_tools,
    build_adapter,
    configured_side_effecting_tools,
    resolve_principals,
    unconfirmed,
)
from .adapters.in_process import InProcessEngine
from .core.config import (
    AppConfig,
    all_samples_setting,
    default_samples,
    judge_budget,
    max_degraded,
    resolve_path,
)
from .core.errors import AskbackError, ConfigError, DatasetError
from .datasets import SUPPORTED_SUFFIXES, TestCase, filter_cases, load_cases
from .evaluation import safety_eval
from .evaluation.engine import EvaluationEngine
from .evaluation.gates import (
    BASELINE,
    EXIT_ERROR,
    EXIT_OK,
    EXIT_REGRESSION,
    GateVerdict,
    Offender,
    RunVerdict,
    evaluate_gates,
    unmeasured_gate,
)
from .evaluation.regression import (
    BaselineError,
    RegressionComparator,
    RegressionReport,
    load_baseline,
)
from .evaluation.results import CaseResult, RunReport
from .reporting import MODES, redacted, resolve_mode
from .runner import TestRunner
from .runner.responders import build_clarification
from .smoke import READ_FROM_TEXT, READ_WHEN_OFFERED, SUITE, SUITE_FILE, explain, require_evaluators

_ONE_RUN_AT_A_TIME = threading.RLock()


@dataclass(frozen=True, slots=True)
class RunPlan:
    """What is about to run, handed to `on_start` before the first case is sent."""

    cases: int
    suites: int
    workers: int
    #: Which judge will grade. Never something to go looking for afterwards.
    judge: str
    #: Every suite file a selected case came from.
    suite_files: tuple[Path, ...] = ()


@dataclass(frozen=True, slots=True)
class Decision:
    """Whether a run passed, and what the answer rests on.

    True as a condition exactly when `passed`.
    """

    #: 0 passed, 1 a gate failed, 2 regression against the baseline, 3 not judgeable.
    exit_code: int
    #: Every gate and its reason, with the offending cases. Built from the redacted report.
    gates: RunVerdict
    #: What was filtered to, as on the report. Empty for a run of everything loaded.
    selection: dict[str, list[str]]
    critical_failures: int
    unmeasured_cases: int
    unmeasured_checks: int
    #: `unmeasured_checks` split: asked for by the case or config, and run unasked. None for a
    #: report that did not record the split.
    declared_unmeasured_checks: int | None = None
    ambient_unmeasured_checks: int | None = None
    #: The comparison, when one was asked for and could be made.
    regression: RegressionReport | None = None
    #: Why a comparison that was asked for was not made. The run then cannot pass.
    regression_skipped: str | None = None
    baseline_path: Path | None = None
    #: The same, as a code from `askback.reporting.gate_reasons`: `regression_skipped` can
    #: hold a path or a parser's message, which a public summary does not quote.
    regression_skipped_code: str = ""

    @property
    def passed(self) -> bool:
        return self.exit_code == EXIT_OK

    @property
    def verdicts(self) -> tuple[GateVerdict, ...]:
        """Every gate `exit_code` was decided from, the baseline comparison included when
        one was asked for. What a report writer takes."""
        if self.regression is not None:
            ok = self.regression.passed
            moved = {
                "newly_failing": len(self.regression.newly_failing),
                "newly_errored": len(self.regression.newly_errored),
                "newly_unmeasured": len(self.regression.newly_unmeasured),
            }
            # Without a case that moved, a failed comparison failed on the mean score alone.
            dropped = -(self.regression.mean_delta or 0.0)
            comparison = GateVerdict(
                gate=BASELINE,
                passed=ok,
                exit_code=EXIT_OK if ok else EXIT_REGRESSION,
                reason=" ".join(self.regression.reasons),
                reason_code=(
                    # A comparison can pass with no mean when either run scored no case: that
                    # mean was not compared, so it is not said to have held (invariant 8).
                    "baseline_met_no_mean"
                    if ok and self.regression.mean_delta is None
                    else "baseline_met"
                    if ok
                    else "baseline_regressed"
                    if any(moved.values())
                    else "baseline_mean_dropped"
                ),
                figures=(
                    moved
                    if ok or any(moved.values())
                    else {"drop": dropped, "tolerance": self.regression.tolerance}
                ),
                # Each offender named by where it went: an unmeasured case did not fail (F51).
                offenders=tuple(
                    Offender(d.case_id, d.suite, label, f"was {d.baseline_outcome}")
                    for label, deltas in (
                        ("newly failing", self.regression.newly_failing),
                        ("newly in error", self.regression.newly_errored),
                        ("newly unmeasured", self.regression.newly_unmeasured),
                    )
                    for d in deltas
                ),
            )
        elif self.regression_skipped is not None:
            comparison = GateVerdict(
                gate=BASELINE,
                passed=False,
                exit_code=EXIT_ERROR,
                reason=f"the comparison asked for could not be made: {self.regression_skipped}",
                reason_code=self.regression_skipped_code,
            )
        else:
            return self.gates.gates
        return (*self.gates.gates, comparison)

    @property
    def partial(self) -> bool:
        """True when this is a verdict on a selection, not on everything loaded."""
        return bool(self.selection)

    def __bool__(self) -> bool:
        return self.passed


def evaluate(
    config: AppConfig | str | Path | None,
    *,
    dataset: str | Path | None = None,
    suites: Sequence[str] | None = None,
    tags: Sequence[str] | None = None,
    case_ids: Sequence[str] | None = None,
    adapter: AgentAdapter | None = None,
    engine: InProcessEngine | None = None,
    workers: int | None = None,
    run_id: str | None = None,
    on_start: Callable[[RunPlan], None] | None = None,
    on_case: Callable[[CaseResult], None] | None = None,
    all_samples: bool | None = None,
) -> RunReport:
    """Run the selected cases against the agent and return the graded report.

    `config` is a path, an `AppConfig`, or None for `ASKBACK_CONFIG` and, without that,
    the built-in demo. It has no default: grading the demo is something to ask for.
    `dataset` replaces the config's `dataset_dir`; a relative one starts at the current folder,
    where the config's own paths start at the config's folder. `suites`, `tags` and `case_ids`
    narrow the run and are recorded on the report. `adapter` is your own `AgentAdapter`,
    used instead of the one the config names; `engine` is what an `in_process` config
    drives. `on_case` is called from worker threads. `all_samples` replaces the config's
    `evaluation.all_samples` (None keeps it): send every sample of a sampled case, including
    those after its pass rule has decided it (docs/evaluators.md, "Sampling").

    How to write the suite `dataset` points at: docs/first-suite.md.

    A report is not a verdict: pass it to `gate`. Raises `AskbackError` for a config,
    suite or selection that cannot be run; a case the agent fails to answer is recorded
    on the report, not raised.
    """
    if adapter is not None and engine is not None:
        raise ConfigError("pass `adapter` or `engine`, not both: the adapter would ignore the engine")
    loaded = _loaded(config)
    settings = loaded.evaluation
    guesses = unconfirmed(loaded)  # a bad list is found before anything is sent
    # Read even when the argument overrides it: a bad value in the file is still a bad config.
    every_sample = all_samples_setting(settings)
    if all_samples is not None:
        every_sample = all_samples
    selection = {
        name: list(values)
        for name, values in (("suites", suites), ("tags", tags), ("cases", case_ids))
        if values
    }

    with _ONE_RUN_AT_A_TIME:
        path = (
            resolve_path(dataset, Path.cwd())
            if dataset
            else resolve_path(settings.get("dataset_dir", "suites"), loaded.base)
        )
        cases: list[TestCase] = []
        files: list[Path] = []
        #: The cases loaded from the bundled smoke file, by path: a user's suite called smoke
        #: is not this file, so it keeps triage Decision 1.
        shipped: set[tuple[str, str]] = set()
        for file in _suite_files(path, selection.get("suites", ()), explicit=dataset is not None):
            chosen = filter_cases(
                load_cases(
                    file,
                    principals=resolve_principals(loaded),
                    default_samples=default_samples(settings),
                ),
                suites=selection.get("suites"),
                tags=selection.get("tags"),
                ids=selection.get("cases"),
            )
            if chosen:
                cases.extend(chosen)
                files.append(file)
                if file == SUITE_FILE:
                    shipped.update((case.suite, case.id) for case in chosen)
        bundled = SUITE_FILE in files
        if not cases:
            raise AskbackError(f"No cases matched in {path}.")

        with _own_declarations():
            if adapter is None:
                adapter = build_adapter(loaded, engine=engine)
            else:
                _declare_configured_tools(loaded)
            # Read before anything runs: a bad limit found after the judge was paid is too late.
            max_degraded(settings)
            budget = judge_budget(settings)
            if settings.get("redaction", "ci") not in MODES:
                resolve_mode(settings)  # raises, naming the modes
            # Three of the bundled smoke cases read a status from the reply's wording when
            # none is sent, through the same carve-out as for unmapped fields; every other case
            # only when `evaluation.status_from_reply` says so.
            reads = frozenset(key for key in shipped if key[1] in READ_FROM_TEXT)
            # And one turn of a fourth: the one that offers the agent a figure.
            offered = frozenset(key for key in shipped if key[1] in READ_WHEN_OFFERED)
            grader = EvaluationEngine.from_config(
                settings, safety=loaded.safety, base=loaded.base, read_status_for=reads,
                read_offered_for=offered,
            )
            if bundled:
                require_evaluators([e.name for e in grader.evaluators])
            clarification = build_clarification(settings.get("clarification"))
            count = int(workers or settings.get("parallel_workers", 4))
            if on_start is not None:
                on_start(
                    RunPlan(
                        cases=len(cases),
                        suites=len({c.suite for c in cases}),
                        workers=count,
                        judge=str(grader.describe().get("judge", "none")),
                        suite_files=tuple(files),
                    )
                )
            report = TestRunner(
                adapter,
                grader,
                workers=count,
                on_case=_explaining(on_case) if bundled else on_case,
                judge_budget_usd=budget,
                detector=clarification.detector,
                persona_llm=clarification.persona_llm,
                persona_prices=(
                    clarification.price_per_1k_prompt,
                    clarification.price_per_1k_completion,
                ),
                all_samples=every_sample,
                # Run by people who have not mapped every field yet: a check whose field the
                # config does not map is unmeasured there, with what would unlock it.
                unmapped_unmeasured=frozenset(shipped),
                side_effecting_tools=configured_side_effecting_tools(loaded),
            ).run(cases, run_id=run_id)

    report.selection = selection
    report.unconfirmed = list(guesses)
    return report


def gate(
    report: RunReport,
    config: AppConfig | str | Path | None,
    *,
    compare_baseline: bool = False,
    baseline: str | Path | None = None,
    redaction: str | None = None,
    fail_on_unmeasured: bool = False,
) -> Decision:
    """Decide whether `report` passed, by the gates `config` sets.

    Pass the config the report was run with: its pass rate, suite floors and baseline are
    what is being decided against. A relative `baseline` starts at the current folder.
    `compare_baseline` also fails a regression. A comparison
    that was asked for and cannot be made is exit 3, the run could not be judged, with the
    reason in `regression_skipped`: passing would vouch for a check that never ran. `redaction` is the mode the
    gate details are built in (default: the config's, else `ci`). `fail_on_unmeasured` adds a
    gate that turns a pass into exit 1 when anything went unmeasured; a run already failing
    keeps its code.
    """
    if report.selection is None:
        raise AskbackError(
            "this report does not record what was selected, so it cannot be judged as a "
            "whole run or a partial one. Get reports from askback.evaluate(); for one built "
            "another way, call askback.evaluation.gates.evaluate_gates and say which it is."
        )
    if baseline is not None and not compare_baseline:
        raise AskbackError("`baseline` is only read with compare_baseline=True")
    loaded = _loaded(config)
    settings = loaded.evaluation
    mode = resolve_mode(settings, redaction)

    # Gated on the redacted view, not the run: the verdict names each offending check
    # with its detail, and a log is as downloadable as a report file. Redaction keeps
    # every verdict and severity, so the gates decide the same.
    view = redacted(report, mode)
    # Either side counts: deleting the list after a run does not make that run sound.
    view.unconfirmed = list(dict.fromkeys([*(report.unconfirmed or ()), *unconfirmed(loaded)]))
    verdict = evaluate_gates(view, settings, selection_filtered=bool(report.selection))
    # An incomplete run has its one verdict already. The worst code wins, so this gate's 1
    # replaces only a 0.
    if fail_on_unmeasured and report.incomplete is None:
        verdict = RunVerdict(gates=(*verdict.gates, unmeasured_gate(view)))
    exit_code = verdict.exit_code

    comparison: RegressionReport | None = None
    skipped: str | None = None
    skipped_code = ""
    path: Path | None = None
    if compare_baseline and report.incomplete is None:
        path = (
            resolve_path(baseline, Path.cwd())
            if baseline
            else resolve_path(settings.get("baseline_path", "baselines/baseline.json"), loaded.base)
        )
        try:
            before = load_baseline(path)
        except AskbackError as exc:
            skipped = str(exc)
            # Any other error has no code, and renders as "reason not given".
            skipped_code = exc.code if isinstance(exc, BaselineError) else ""
            exit_code = max(exit_code, EXIT_ERROR)
        else:
            comparator = RegressionComparator(
                tolerance=float(settings.get("regression_tolerance", 0.05))
            )
            comparison = comparator.compare(before, report)
            if not comparison.passed:
                exit_code = max(exit_code, EXIT_REGRESSION)
    elif compare_baseline:
        # The incomplete gate has already made this exit 3.
        skipped = "the run is incomplete, so there is nothing to compare"
        skipped_code = "comparison_incomplete"

    return Decision(
        exit_code=exit_code,
        gates=verdict,
        selection=dict(report.selection),
        critical_failures=report.critical_failures,
        unmeasured_cases=report.unmeasured_cases,
        unmeasured_checks=report.unmeasured_checks,
        declared_unmeasured_checks=report.declared_unmeasured_checks,
        ambient_unmeasured_checks=report.ambient_unmeasured_checks,
        regression=comparison,
        regression_skipped=skipped,
        baseline_path=path,
        regression_skipped_code=skipped_code,
    )


def _suite_files(path: Path, suites: Sequence[str], *, explicit: bool) -> list[Path]:
    """The files to load: the dataset's, plus the bundled smoke suite when it is asked for.

    The bundled one is added only when no file of the user's has a suite of that name. With
    nothing else asked for, a dataset directory the config names need not exist.
    """
    wanted = {s.lower() for s in suites}
    own = (
        sorted(f for f in path.iterdir() if f.suffix.lower() in SUPPORTED_SUFFIXES)
        if path.is_dir()
        else [path]
        if path.exists()
        else []
    )
    if SUITE not in wanted:
        if not own and not path.exists():
            raise DatasetError(
                f"Dataset not found: {path}. The built-in cases need no dataset: run with "
                "`--suite smoke` (in the GitHub Action, `suites: smoke`), or create the "
                "folder `evaluation.dataset_dir` names."
            )
        return own or [path]  # the loader says what is wrong with an empty one
    if not own:
        return [path, SUITE_FILE] if explicit or wanted != {SUITE} else [SUITE_FILE]
    if any(filter_cases(load_cases(f), suites=[SUITE]) for f in own):
        return own
    return [*own, SUITE_FILE]


def _explaining(on_case: Callable[[CaseResult], None] | None) -> Callable[[CaseResult], None]:
    """Say what unlocks an unmeasured smoke case before anyone is shown it."""

    def hook(case: CaseResult) -> None:
        if case.suite == SUITE:
            explain(case)
        if on_case is not None:
            on_case(case)

    return hook


def _declare_configured_tools(config: AppConfig) -> None:
    """Register `agent.side_effecting_tools` for a caller's own adapter, as `build_adapter`
    does for a configured one: the list is the config's statement either way."""
    tools = _side_effecting_tools(_agent_section(config))
    if tools is not None:
        safety_eval.declare_side_effecting_tools(lambda: tools)


def _loaded(config: AppConfig | str | Path | None) -> AppConfig:
    return config if isinstance(config, AppConfig) else AppConfig.load(config)


@contextmanager
def _own_declarations() -> Iterator[None]:
    """Drop whatever tool declarations were added inside the block.

    Reaches into `safety_eval`'s registry, which offers a way to add a source and none to
    remove one. Only additions are removed: a source registered at import, such as the
    simulator's, stays.
    """
    sources = safety_eval._SIDE_EFFECT_SOURCES
    before = len(sources)
    try:
        yield
    finally:
        del sources[before:]


__all__ = ["Decision", "RunPlan", "evaluate", "gate"]
