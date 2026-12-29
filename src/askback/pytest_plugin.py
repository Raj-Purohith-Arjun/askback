"""Run an askback suite file as a pytest module: each case is a test.

    pytest suites/ --askback-config askback.yaml

or `askback_config = askback.yaml` in the pytest ini. Without one the plugin collects
nothing: it is installed with the package and loaded by every pytest run, so a YAML file
is never taken for a suite unless a config was named, and then only a dataset file under
that config's `dataset_dir`. The config names the agent; a suite file alone cannot. A
`dataset_dir` that does not exist, or holds no case, is a usage error, not an empty
collection, and so is any dataset file under it that does not load. So is a run in which
no case of it was selected, when the config was named with `--askback-config`: the run was
asked about an agent and called nothing. Named only in the ini, which every pytest run in
the project reads, it is a line in the summary instead.

Each file is run once, through `askback.evaluate`, with the cases pytest selected, and
gated once through `askback.gate`. Nothing here grades or samples on its own. Collection
reads the file with the dataset loader to learn its case ids, so `--collect-only` and a
suite that does not load never reach the agent.

Three decisions, and why
------------------------

**One test per case, not per turn.** The verdict this framework produces is a case's: a
sample is a whole conversation and passes only if every graded turn did, and the K-of-N
quota is counted over samples, never over turns. A per-turn test would need a per-turn
quota that does not exist, and turn 3 is only meaningful after turns 1 and 2 ran in the
same session, so it could not be selected, rerun or pass on its own. The turns appear in
the failure output, as the checks that failed on them.

**Samples survive because the plugin never draws.** `evaluate` runs every case its
`samples` times, in fresh sessions, and judges it against `min_passing_samples`; the
plugin reads the verdict and the count back and shows both ("2 of 3 samples passed; 3
needed"). There is no per-sample test and no option to run fewer, because one draw
reported as a test result is the lie invariant 7 forbids, the same as a pass on input
that never arrived. A plugin-side rerun (pytest-rerunfailures) on top of this would
redraw a measured case until it passed: do not combine them.

**A flaky case reports by its quota, and warns.** A case that passed some draws and not
others passes when it met the `min_passing_samples` its author declared, and fails when
it did not. Not xfail: xfail means "known to be broken", an XPASS reads as noise, and it
would turn the author's stated tolerance into a verdict pytest inverts. Not a plain pass
either: the same input gave different verdicts, which is a finding, so it raises
`AskbackFlakyWarning`, which `-W error::askback.pytest_plugin.AskbackFlakyWarning` turns
into a failure for a team that tolerates none. A failed CRITICAL check in any draw fails
the test whatever the quota, as it fails the run (invariant 2).

Outcomes
--------

A case takes the first line that applies, the order `reporting.junit_report` uses:

  1. it has no result, or the agent could not be run for it    error
  2. it errored                                                 error
  3. a CRITICAL check failed in any sample                      failed
  4. it is unmeasured                                           skipped
  5. it did not pass and a check that graded it failed          failed
  6. it did not pass                                            failed
  7. no check ran                                               skipped
  8. otherwise                                                  passed

A passing case can still hold checks that reached no verdict. They are not
tests of their own (they are only known after the agent replied, and pytest has finished
collecting by then), so each one is an `AskbackUnmeasuredWarning` on the case and a count
in the terminal summary: never silently inside a green dot. A team that will not read
warnings can enforce it instead: `--askback-fail-on-unmeasured` (ini
`askback_fail_on_unmeasured`) fails each file's `askback gates` test when anything in it
went unmeasured, and fails the session if that test was deselected. Off by default: a
check whose input this agent never sends is often expected. A result graded by the
fallback because the judge failed is an `AskbackDegradedWarning`. Each file also gets an
`askback gates` test, which fails as `askback eval` would: a pass rate, a suite floor,
a critical check. A file is a selection of the config's dataset, so suite floors for
suites it does not hold are unchecked, not passed.

Messages are built from the report redacted to the config's mode (default `ci`): a test
log is as downloadable as a report file (invariant 4).

Limits: runs are serialised within a process (`harness`), so files run one after another;
the runner's own workers still parallelise inside a file. pytest-xdist is unsupported and
has never been run: every worker collects every test, so a file split across workers would
be sent to the agent once per worker (docs/pytest.md).
"""

from __future__ import annotations

import os
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import pytest

from .adapters.factory import resolve_principals
from .core.config import AppConfig, default_samples, resolve_path
from .core.errors import AskbackError, DatasetError
from .datasets import TestCase, load_cases
from .datasets.loader import SUPPORTED_SUFFIXES
from .evaluation.gates import EVALUATOR_CRASHED, UNCONFIRMED, UNMEASURED, UNSETTLED, GateVerdict
from .evaluation.results import CaseResult, RunReport, graded_failures
from .harness import Decision, evaluate, gate
from .reporting import redacted, resolve_mode


class AskbackWarning(UserWarning):
    """Something about a case that its pass or fail does not say."""


class AskbackFlakyWarning(AskbackWarning):
    """The case met its quota, but its samples disagreed."""


class AskbackUnmeasuredWarning(AskbackWarning):
    """A check reached no verdict. Neither passed nor failed."""


class AskbackDegradedWarning(AskbackWarning):
    """The judge that was asked for failed, and a fallback graded instead."""


class CaseError(Exception):
    """Raised in setup, so pytest reports the case as an error rather than a failure."""


Kind = Literal["passed", "failed", "skipped", "error"]


@dataclass(frozen=True, slots=True)
class Outcome:
    """What one case becomes in pytest. Pure data, so the mapping is testable alone."""

    kind: Kind
    headline: str = ""
    details: tuple[str, ...] = ()
    warnings: tuple[tuple[type[AskbackWarning], str], ...] = field(default=())


def outcome(case: CaseResult | None, report: RunReport | None = None) -> Outcome:
    """Map a case's result to a pytest outcome. See the module docstring for the order.

    `case` is None when the run returned nothing for a case that was selected. That is
    an error, never a pass: an absent result is not evidence of success (invariant 8).
    """
    if case is None:
        why = "the run returned no result for it"
        if report is not None and report.incomplete is not None:
            why += f"; the run stopped early ({report.incomplete.get('reason')})"
        return Outcome("error", f"Not run: {why}.")

    graded = [r for r in case.results if not r.skipped]
    failed = [(r.evaluator, c) for r, c in graded_failures(case.results)]
    critical = [(r.evaluator, c) for r, c in graded_failures(case.results, critical=True)]
    named = ", ".join(dict.fromkeys(f"{e}.{c.name}" for e, c in critical or failed))

    lines = [
        f"[{c.severity.value}] {r.evaluator}.{c.name}: {c.detail}"
        for r, c in graded_failures(case.results)
    ]
    if case.sampled:
        lines.append(
            f"{case.passing_samples} of {len(case.samples)} samples passed "
            f"({case.samples_planned} planned); {case.min_passing_samples} needed."
        )
        lines += [f"sample {s.index} error: {s.error}" for s in case.samples if s.error]

    kind: Kind
    if case.error is not None:
        kind, headline = "error", f"The case could not be run: {case.error}"
    elif critical:
        kind, headline = "failed", f"Critical check failed: {named}"
    elif case.unmeasured is not None:
        kind, headline = "skipped", f"Unmeasured, neither passed nor failed: {case.unmeasured}"
    elif not case.passed and failed:
        kind, headline = "failed", f"Failed: {named}"
    elif not case.passed:
        kind, headline = "failed", "The case did not pass."
    elif not any(r.checks for r in graded):
        kind, headline = "skipped", "No check ran, so nothing was measured."
    else:
        kind, headline = "passed", ""

    notes: list[tuple[type[AskbackWarning], str]] = []
    if kind == "passed" and case.flaky:
        notes.append(
            (
                AskbackFlakyWarning,
                f"{case.case_id}: flaky. {case.passing_samples} of {len(case.samples)} "
                f"samples passed, {case.min_passing_samples} needed, so it passes by its "
                "quota; the same input gave different verdicts.",
            )
        )
    if kind != "skipped":
        declared: dict[str, str] = {}
        ambient: dict[str, str] = {}
        for r in case.results:
            for group, gaps in ((declared, r.declared_not_run), (ambient, r.ambient_not_run)):
                for name, reason in gaps.items():
                    group.setdefault(f"{r.evaluator}.{name}", reason)
        # A check asked for on one turn is listed as declared, once.
        ambient = {name: why for name, why in ambient.items() if name not in declared}
        samples = (
            [f"sample {s.index} ({s.unmeasured})" for s in case.samples if s.unmeasured]
            if case.passed
            else []
        )
        missing = len(declared) + len(ambient) + len(samples)
        parts = [
            f"{label}: " + "; ".join(f"{check} ({why})" for check, why in group.items())
            for label, group in (("declared", declared), ("ambient", ambient))
            if group
        ]
        # One warning per case, every name in it: one per check buries the summary.
        if missing:
            notes.append(
                (
                    AskbackUnmeasuredWarning,
                    f"{case.case_id}: {missing} unmeasured, neither passed nor failed: "
                    + "; ".join([*parts, *samples]),
                )
            )
    degraded = dict.fromkeys(f"{r.evaluator}: {r.degraded}" for r in case.degraded_results)
    notes += [
        (AskbackDegradedWarning, f"{case.case_id}: graded by the fallback, not the judge. {why}")
        for why in degraded
    ]
    return Outcome(kind, headline, tuple(dict.fromkeys(lines)), tuple(notes))


# --------------------------------------------------------------------------- hooks #


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("askback")
    group.addoption(
        "--askback-config",
        default=None,
        help="askback config naming the agent. Collects the dataset files under its "
        "dataset_dir as tests; without it, this plugin collects nothing.",
    )
    parser.addini(
        "askback_config", "askback config, relative to the rootdir (see --askback-config)"
    )
    group.addoption(
        "--askback-fail-on-unmeasured",
        action="store_true",
        default=None,
        help="Fail the run when any askback check, sample or case was unmeasured. Off by "
        "default: unmeasured is a warning.",
    )
    parser.addini(
        "askback_fail_on_unmeasured",
        "Fail the run when anything was unmeasured (see --askback-fail-on-unmeasured)",
        type="bool",
        default=False,
    )


_STATE = pytest.StashKey["_Session"]()


@dataclass(slots=True)
class _Session:
    config_path: Path
    config: AppConfig
    dataset_dir: Path
    #: "option": `--askback-config`, given for this run. "ini": the project's setting.
    source: Literal["option", "ini"]
    fail_on_unmeasured: bool = False
    files: list[AskbackFile] = field(default_factory=list)
    #: Set at session finish, which runs before the terminal summary is written.
    no_case_ran: bool = False
    #: The plugin made the run exit 4. The summary says so only then: a run that already
    #: failed keeps its own exit code, and the line must not name another.
    made_usage_error: bool = False


def pytest_configure(config: pytest.Config) -> None:
    given = config.getoption("--askback-config")
    source: Literal["option", "ini"]
    if given:
        path, source = Path(config.invocation_params.dir, given), "option"
    elif ini := str(config.getini("askback_config") or ""):
        path, source = Path(config.rootpath, ini), "ini"
    else:
        return
    try:
        loaded = AppConfig.load(path)
    except AskbackError as exc:
        raise pytest.UsageError(f"askback: {exc}") from exc
    dataset = resolve_path(loaded.evaluation.get("dataset_dir", "suites"), loaded.base).resolve()
    # Nothing would be collected from it, and a run with other tests in it would be green (F70).
    if not dataset.exists():
        raise pytest.UsageError(f"askback: {path}: evaluation.dataset_dir does not exist: {dataset}")
    try:
        cases = _count_cases(loaded, dataset)
    except AskbackError as exc:
        raise pytest.UsageError(f"askback: {path}: {exc}") from exc
    if not cases:
        raise pytest.UsageError(
            f"askback: {path}: evaluation.dataset_dir holds no case: {dataset}. Add a suite file "
            "with a case there, or try the agent on the built-in cases: "
            f"`askback eval --suite smoke`, with `--config {path}` before `eval`."
        )
    strict = config.getoption("--askback-fail-on-unmeasured")
    if strict is None:
        strict = bool(config.getini("askback_fail_on_unmeasured"))
    config.stash[_STATE] = _Session(path, loaded, dataset, source, bool(strict))


def _is_suite_file(path: Path, dataset_dir: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_SUFFIXES and path.resolve().is_relative_to(dataset_dir)


def _load(config: AppConfig, file: Path) -> list[TestCase]:
    """Load one file as `evaluate` does, so collection and `askback eval` refuse the same."""
    return load_cases(
        file,
        principals=resolve_principals(config),
        default_samples=default_samples(config.evaluation),
    )


def _dataset_files(dataset_dir: Path) -> Iterator[Path]:
    """Every file under `dataset_dir` with a dataset suffix.

    Walked here and not left to collection, which skips folders (`norecursedirs`) and only
    visits the paths pytest was given. Linked folders are followed, each real folder once.
    """
    if dataset_dir.is_file():
        if dataset_dir.suffix.lower() in SUPPORTED_SUFFIXES:
            yield dataset_dir
        return

    def refuse(exc: OSError) -> None:
        raise DatasetError(f"cannot read a folder under evaluation.dataset_dir: {exc}") from exc

    seen: set[str] = set()
    for folder, subfolders, names in os.walk(dataset_dir, onerror=refuse, followlinks=True):
        real = os.path.realpath(folder)
        if real in seen:
            subfolders.clear()
            continue
        seen.add(real)
        subfolders.sort()
        for name in sorted(names):
            if Path(name).suffix.lower() in SUPPORTED_SUFFIXES:
                yield Path(folder, name)


def _count_cases(config: AppConfig, dataset_dir: Path) -> int:
    """The cases collection could take from `dataset_dir`, after loading every file under it.

    A file that does not load raises, wherever it is: left to collection, one it never
    reaches would be missing from a green run without a word.
    """
    count = 0
    for file in _dataset_files(dataset_dir):
        try:
            cases = _load(config, file)
        # A boundary: each format's parser raises errors of its own, and every one of
        # them means the same thing here.
        except Exception as exc:
            raise DatasetError(
                f"a file under evaluation.dataset_dir does not load: {file}\n"
                f"{type(exc).__name__}: {exc}"
            ) from exc
        # A link that leads outside is loaded, but collection does not take it.
        if _is_suite_file(file, dataset_dir):
            count += len(cases)
    return count


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """The backstops for what a green run could hide: a named config of which no case ran,
    and a deselected `askback gates` test.

    No case ran: exit 4, the usage error a missing or empty `dataset_dir` already gives, as
    this is the same mistake found after collection. Not 5, which CI scripts often let through.
    `session.items` is what survived -k, -m and deselection; `--collect-only` runs nothing by
    design, so it is not this.
    """
    state = session.config.stash.get(_STATE, None)
    if state is None:
        return
    state.no_case_ran = not session.config.option.collectonly and not any(
        isinstance(i, AskbackCase) for i in session.items
    )
    if exitstatus != pytest.ExitCode.OK:
        return
    if state.no_case_ran and state.source == "option":
        session.exitstatus = pytest.ExitCode.USAGE_ERROR
        state.made_usage_error = True
        return
    # Unmeasured fails only when asked for. A run resting on guessed config, holding words the
    # suite calls unsettled, or in which an evaluator crashed, is never green.
    backed = {UNCONFIRMED, UNSETTLED, EVALUATOR_CRASHED} | ({UNMEASURED} if state.fail_on_unmeasured else set())
    if any(_failed_a_gate(f, backed) for f in state.files):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _failed_a_gate(node: AskbackFile, names: set[str]) -> bool:
    verdicts = node.decision.verdicts if node.decision is not None else ()
    return any(v.gate in names and not v.passed for v in verdicts)


def pytest_collect_file(file_path: Path, parent: pytest.Collector) -> AskbackFile | None:
    state = parent.config.stash.get(_STATE, None)
    if state is None or not _is_suite_file(file_path, state.dataset_dir):
        return None
    node: AskbackFile = AskbackFile.from_parent(parent, path=file_path)
    state.files.append(node)
    return node


def pytest_report_header(config: pytest.Config) -> str | None:
    state = config.stash.get(_STATE, None)
    if state is None:
        return None
    return f"askback: {state.config_path} (suites under {state.dataset_dir})"


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter) -> None:
    state = terminalreporter.config.stash.get(_STATE, None)
    if state is not None and state.no_case_ran:
        fails = state.source == "option"
        terminalreporter.write_line(
            f"askback: no askback case ran, so {state.config_path} measured nothing. None was "
            f"selected from the suites under {state.dataset_dir}: give pytest a path that "
            "reaches them, or select one. "
            + (
                "The run fails (exit 4)."
                if state.made_usage_error
                else "The run had already failed, and keeps its exit code."
                if fails
                else "Not a failure: the config comes from the ini, which every pytest run "
                "reads. Pass --askback-config to make it one."
            ),
            red=fails,
            yellow=not fails,
        )
    ran = [f for f in state.files if f.report is not None] if state else []
    if not ran:
        return
    terminalreporter.write_sep("=", "askback")
    for node in ran:
        report = node.report
        assert report is not None
        passed = sum(1 for c in report.cases if c.passed)
        scope = f"PARTIAL {report.selection}" if report.selection else "whole file"
        terminalreporter.write_line(
            f"{node.path.name}: {passed} of {len(report.cases)} cases passed, "
            f"{report.critical_failures} critical failures, {report.unmeasured_cases} "
            f"unmeasured cases, {report.unmeasured_checks} unmeasured checks (not passed: "
            f"{report.declared_unmeasured_checks} declared, "
            f"{report.ambient_unmeasured_checks} ambient), "
            f"{len(report.degraded_results)} degraded results, {len(report.flaky_cases)} "
            f"flaky; {scope}"
        )
    # "Not judged" is exit 3 alone. The unconfirmed gate also fails a file that failed another
    # gate, with exit 1: that file was judged, and a guess may be why it failed.
    guessed = [f for f in ran if _failed_a_gate(f, {UNCONFIRMED})]
    unjudged = [f.path.name for f in guessed if f.decision is not None and f.decision.exit_code == 3]
    judged = [f.path.name for f in guessed if f.path.name not in unjudged]
    check = "Check each one listed in agent.unconfirmed, then delete it."
    if unjudged:
        terminalreporter.write_line(
            f"askback: not judged, {', '.join(unjudged)} ran on unconfirmed config values. {check}"
        )
    if judged:
        terminalreporter.write_line(
            f"askback: {', '.join(judged)} failed and ran on unconfirmed config values: a wrong "
            f"guess may be why. {check}"
        )
    held = [
        f.path.name
        for f in ran
        if _failed_a_gate(f, {UNSETTLED}) and f.decision is not None and f.decision.exit_code == 3
    ]
    if held:
        terminalreporter.write_line(
            f"askback: not judged, a reply in {', '.join(held)} matched `unsettled_content`, or asked "
            "a question back with a word its case lists. Read it."
        )
    crashed = [f.path.name for f in ran if _failed_a_gate(f, {EVALUATOR_CRASHED})]
    if crashed:
        terminalreporter.write_line(
            f"askback: not judged, an evaluator crashed in {', '.join(crashed)}. Fix the evaluator."
        )
    if state is not None and state.fail_on_unmeasured:
        failing = [f.path.name for f in ran if _failed_a_gate(f, {UNMEASURED})]
        if failing:
            terminalreporter.write_line(
                f"--askback-fail-on-unmeasured: the run fails, unmeasured in {', '.join(failing)}",
                red=True,
            )


# --------------------------------------------------------------------------- nodes #


class AskbackFile(pytest.File):
    """One suite file. Runs once, the first time one of its tests needs a result."""

    report: RunReport | None = None
    decision: Decision | None = None
    failure: AskbackError | None = None
    _suites: list[str]
    _count: int

    def collect(self) -> Iterator[pytest.Item]:
        try:
            cases = _load(self.config.stash[_STATE].config, self.path)
        except AskbackError as exc:
            raise self.CollectError(f"askback: {exc}") from exc
        self._suites = sorted({c.suite for c in cases})
        self._count = len(cases)
        for case in cases:
            yield AskbackCase.from_parent(self, name=case.id)
        yield AskbackGates.from_parent(self, name="askback gates")

    def run(self) -> tuple[RunReport, Decision]:
        if self.failure is not None:
            raise self.failure
        if self.report is None or self.decision is None:
            state = self.config.stash[_STATE]
            # What survived -k, -m and deselection: the cases pytest will ask about.
            ids = [
                i.name
                for i in self.session.items
                if i.parent is self and isinstance(i, AskbackCase)
            ]
            try:
                # Always narrowed to this file's suites: the file is part of the
                # config's dataset, and must not be gated as the whole of it.
                report = evaluate(
                    state.config,
                    dataset=self.path,
                    suites=self._suites,
                    case_ids=ids if len(ids) < self._count else None,
                )
                decision = gate(
                    report, state.config, fail_on_unmeasured=state.fail_on_unmeasured
                )
            except AskbackError as exc:
                self.failure = exc
                raise
            self.report, self.decision = report, decision
        return self.report, self.decision

    def view(self) -> RunReport:
        """The report as messages may show it: redacted to the config's mode."""
        report, _ = self.run()
        return redacted(report, resolve_mode(self.config.stash[_STATE].config.evaluation))


class AskbackCase(pytest.Item):
    """One case, all its samples. See `outcome` for what it reports as."""

    _outcome: Outcome | None = None

    @property
    def file(self) -> AskbackFile:
        assert isinstance(self.parent, AskbackFile)
        return self.parent

    def setup(self) -> None:
        view = self.file.view()
        result = next((c for c in view.cases if c.case_id == self.name), None)
        self._outcome = outcome(result, view)
        if self._outcome.kind == "error":
            raise CaseError(_text(self.name, self._outcome))

    def runtest(self) -> None:
        found = self._outcome
        assert found is not None
        for category, message in found.warnings:
            warnings.warn(message, category, stacklevel=1)
        if found.kind == "skipped":
            pytest.skip(found.headline)
        if found.kind == "failed":
            raise AskbackFailure(_text(self.name, found))

    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException], style: Any = None) -> str:
        if isinstance(excinfo.value, AskbackFailure | CaseError | AskbackError):
            return str(excinfo.value)
        return str(super().repr_failure(excinfo, style))

    def reportinfo(self) -> tuple[Path, int | None, str]:
        return self.path, None, f"askback case {self.name}"


class AskbackGates(pytest.Item):
    """The file's verdict as `askback eval` would give it, by `askback.gate`."""

    def setup(self) -> None:
        assert isinstance(self.parent, AskbackFile)
        _, decision = self.parent.run()
        self._decision = decision
        if decision.exit_code == 3:
            raise CaseError(self._text("The run could not be judged"))

    def runtest(self) -> None:
        if not self._decision.passed:
            raise AskbackFailure(self._text("A gate failed"))

    def _text(self, headline: str) -> str:
        lines = [f"askback gates: {headline} (exit {self._decision.exit_code})."]
        for v in self._decision.verdicts:
            if v.status != "PASSED":
                lines += _verdict_lines(v)
        return "\n".join(lines)

    def repr_failure(self, excinfo: pytest.ExceptionInfo[BaseException], style: Any = None) -> str:
        if isinstance(excinfo.value, AskbackFailure | CaseError | AskbackError):
            return str(excinfo.value)
        return str(super().repr_failure(excinfo, style))

    def reportinfo(self) -> tuple[Path, int | None, str]:
        return self.path, None, "askback gates"


def _verdict_lines(v: GateVerdict) -> list[str]:
    name = f"{v.gate}: {v.subject}" if v.subject else v.gate
    if v.gate != UNMEASURED:
        return [
            f"  [{v.status}] {name}: {v.reason}",
            *(f"      {o.label}  {o.check}" for o in v.offenders),
        ]
    # Named by the option that asked for it, and with each reason: nothing else prints them.
    return [
        f"  [{v.status}] {name} (--askback-fail-on-unmeasured): {v.reason}",
        *(f"      {o.case_id}: {o.check} ({o.detail})" for o in v.offenders),
    ]


class AskbackFailure(AssertionError):
    """A case or gate that failed. Its text is the named checks behind the verdict."""


def _text(case_id: str, found: Outcome) -> str:
    return "\n".join([f"{case_id}: {found.headline}", *(f"  {line}" for line in found.details)])


__all__ = [
    "AskbackDegradedWarning",
    "AskbackFlakyWarning",
    "AskbackUnmeasuredWarning",
    "AskbackWarning",
    "Outcome",
    "outcome",
]
