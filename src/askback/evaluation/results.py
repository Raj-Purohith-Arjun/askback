"""Run results: what one evaluated case produced, and what a whole run produced.

These structures are the wire format for JSON reports, so they round-trip
through `to_dict` / `from_dict`: reading a report back and writing it again
gives the same report. The JSON is the canonical form, and the other formats are
rendered from a report read back out of it, so anything `from_dict` dropped
would be missing from them too. A baseline is not one of these: it is a summary
of a run, and `regression.Baseline` owns its format.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ..core.contracts import ChatResponse, Severity
from ..core.errors import DatasetError
from .base import REPLY_TEXT, REPORTED, Check, EvalResult, JudgeUsage, mean_of
from .clarification import Detection, PersonaUsage, Round

#: What a case came to (`CaseResult.outcome`). Only PASS is a pass, and only FAIL is a
#: finding against the agent.
PASS, FAIL, ERROR, UNMEASURED = "pass", "fail", "error", "unmeasured"
OUTCOMES = (PASS, FAIL, ERROR, UNMEASURED)


def _decided(cases: Sequence[CaseResult]) -> list[float | None]:
    """The scores a mean over cases may average: those of a case that passed or failed.

    The runner leaves an error or unmeasured case with no score; this asks the outcome as
    well, so a report read from a file written before that cannot bring one back.
    """
    return [c.score for c in cases if c.outcome in (PASS, FAIL)]


def _scored(scores: Sequence[float | None]) -> int:
    """How many items a `mean_of` over `scores` averaged: the count printed beside it."""
    return sum(1 for s in scores if s is not None)


def rounded(score: float | None) -> float | None:
    return None if score is None else round(score, 4)


#: What a reader sees where a score or a mean is None. Not "-" and not 0.00: a dash in a
#: column of numbers reads as a score too low to print.
NOT_MEASURED = "not measured"


def shown(score: float | None, spec: str = ".2f") -> str:
    """A score for a reader: "not measured" where there is none, never a 0.00 in its place."""
    return NOT_MEASURED if score is None else format(score, spec)


def shown_mean(
    mean: float | None, scored: int | None, of: int | None, spec: str = ".2f"
) -> str:
    """A mean for a reader, never without the number of items it was computed over (F53).

    A mean leaves out what reached no verdict, so it can be computed over 3 cases of 17 none of
    which passed and still read 0.73. Beside "3 of 17 scored" it cannot be read as the agent's
    quality. A mean whose count was not recorded (a baseline or report written before the count
    was) is not shown at all.
    """
    if mean is None:
        return NOT_MEASURED
    if scored is None or of is None or not scored:
        return "not shown: its count was not recorded"
    return f"{format(mean, spec)} ({scored} of {of} scored)"


def is_split(summary: Mapping[str, Any]) -> bool:
    """Whether a summary's `failed` counts failures only: its four counts add up to `total`.

    A summary written before F67 cannot: its `failed` was every case that did not pass, and it
    left `unmeasured` out at zero, so with the key present its counts come to more than `total`.
    """
    found = [summary.get(k) for k in ("total", "passed", "failed", "errors", "unmeasured")]
    counts = [n for n in found if isinstance(n, int)]
    return len(counts) == len(found) and counts[0] == sum(counts[1:])


def shown_failed(summary: Mapping[str, Any]) -> str:
    """`failed` for a reader. Not split, it may hold errors and gaps, and says so (F67)."""
    return f"{summary['failed']}" if is_split(summary) else f"{summary['failed']} (not split)"


def shown_not_passed(summary: Mapping[str, Any]) -> str:
    """What the cases that did not pass came to, in one line."""
    if not is_split(summary):
        return f"{summary['failed']} failed (not split)"
    errors = summary["errors"]
    return (
        f"{summary['failed']} failed, {errors} error{'' if errors == 1 else 's'}, "
        f"{summary['unmeasured']} unmeasured"
    )


def _score(data: Mapping[str, Any]) -> float | None:
    """A recorded score. None stays None: an unscored sample or case is not a 0.0 one."""
    score = data.get("score")
    return None if score is None else float(score)


def graded_failures(
    results: Iterable[EvalResult], *, critical: bool = False
) -> list[tuple[EvalResult, Check]]:
    """Every failed check in a result that graded something, with that result.

    The one rule for what counts as a failure, in a verdict, a gate or a report: a skipped result
    graded nothing, so no row of it does, whatever its severity (F68).
    """
    return [
        (r, c)
        for r in results
        if not r.skipped
        for c in (r.critical_failures if critical else r.failures)
    ]


#: How many check names a headline line lists before it counts the rest.
_NAMES_SHOWN = 5


def _named(names: Iterable[str], quote: Callable[[str], str]) -> str:
    unique = sorted(set(names))
    text = ", ".join(quote(name) for name in unique[:_NAMES_SHOWN])
    rest = len(unique) - _NAMES_SHOWN
    return f"{text} and {rest} more" if rest > 0 else text


def not_run_lines(report: RunReport, quote: Callable[[str], str] = str) -> list[str]:
    """The headline lines on unmeasured checks, declared first. Empty when there are none.

    A report that did not record the split gets the total alone: that none was declared
    cannot be read from it.
    """
    total = report.unmeasured_checks
    if not total:
        return []
    if not report.declared_split:
        return [f"{total} check(s), not cases, could not be measured: neither passed nor failed."]
    results = [r for case in report.cases for r in case.results]
    lines = []
    for count, names, said in (
        (
            report.declared_unmeasured_checks,
            [f"{r.evaluator}.{n}" for r in results for n in r.declared_not_run],
            "declared check(s), not cases, not measured",
        ),
        (
            report.ambient_unmeasured_checks,
            [f"{r.evaluator}.{n}" for r in results for n in r.ambient_not_run],
            "ambient check(s), run unasked, not measured",
        ),
    ):
        if count:
            lines.append(f"{count} {said}: neither passed nor failed: {_named(names, quote)}.")
    return lines


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


#: Least first: what `_worse` ranks by.
_SEVERITY_ORDER = (Severity.INFO, Severity.WARNING, Severity.CRITICAL)


def _worse(a: Severity | None, b: Severity | None) -> Severity | None:
    """The more severe of two, where None is a severity not known yet."""
    if a is None or b is None:
        return a or b
    return max(a, b, key=_SEVERITY_ORDER.index)


def _measured(sample: SampleResult) -> bool:
    """Whether a sample reached a verdict: it passed, or it is neither an error nor unmeasured.

    Read from fields a report keeps, so a sample read back from a file counts the same.
    """
    return sample.passed or (sample.error is None and sample.unmeasured is None)


@dataclass(slots=True)
class TurnResult:
    """One turn of a case's conversation: what was sent and what came back."""

    #: 1-based, like the loader's "turn N" in a dataset error.
    index: int
    user: str
    #: False for a setup turn, which is sent and never graded.
    evaluated: bool = True
    reply: str = ""
    route: str = ""
    status: str = ""
    latency_ms: float = 0.0
    #: None until the turn is graded. A setup turn, or one the adapter could not
    #: deliver, has no verdict - which is not the same thing as a passing one.
    score: float | None = None
    passed: bool | None = None
    results: list[EvalResult] = field(default_factory=list)
    error: str | None = None
    #: Every question the agent asked on the way to `reply`, and what we answered.
    rounds: list[Round] = field(default_factory=list)
    #: How the final reply was classified. Written only when it is a question, was ruled
    #: out as one, or questions were answered on the way; a plain answer says nothing.
    detection: Detection | None = None
    #: Set when the agent asked and we had nothing to say: a gap in the suite, not a
    #: failure of the agent. The turn is neither graded nor passed.
    unmeasured: str | None = None

    @property
    def persona_usage(self) -> PersonaUsage | None:
        usages = [r.usage for r in self.rounds if r.usage is not None]
        return sum(usages[1:], usages[0]) if usages else None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "index": self.index,
            "user": self.user,
            "evaluated": self.evaluated,
            "reply": self.reply,
            "route": self.route,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "score": self.score,
            "passed": self.passed,
            "error": self.error,
            "results": [r.to_dict() for r in self.results],
        }
        # Each only when it has something to say, so a turn with no questions in it
        # serialises exactly as it did before clarification existed.
        if self.rounds:
            data["rounds"] = [r.to_dict() for r in self.rounds]
        if self.detection is not None and (
            self.detection.is_question or self.detection.suppressed or self.rounds
        ):
            data["detection"] = self.detection.to_dict()
        if self.unmeasured is not None:
            data["unmeasured"] = self.unmeasured
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TurnResult:
        score, passed = data.get("score"), data.get("passed")
        return cls(
            index=int(data["index"]),
            user=str(data.get("user", "")),
            evaluated=bool(data.get("evaluated", True)),
            reply=str(data.get("reply", "")),
            route=str(data.get("route", "")),
            status=str(data.get("status", "")),
            latency_ms=float(data.get("latency_ms", 0.0)),
            # None stays None: an ungraded turn must not come back as a failed one.
            score=None if score is None else float(score),
            passed=None if passed is None else bool(passed),
            results=[EvalResult.from_dict(r) for r in data.get("results", [])],
            error=data.get("error"),
            rounds=[Round.from_dict(r) for r in data.get("rounds", [])],
            detection=Detection.from_dict(data["detection"]) if data.get("detection") else None,
            unmeasured=data.get("unmeasured"),
        )


@dataclass(slots=True)
class SampleResult:
    """One run of a case's whole conversation, in a session of its own.

    `message`, `reply`, `route`, `status`, `latency_ms` and `response` describe
    the last graded turn that ran, as they do on `CaseResult`. A sample passes
    only if every graded turn did; one the adapter could not deliver never does.
    """

    #: 1-based position among the case's samples.
    index: int
    session_id: str
    message: str
    #: The mean of the turns that reached a verdict. None for an error or an unmeasured sample.
    score: float | None = None
    passed: bool = False
    reply: str = ""
    route: str = ""
    status: str = ""
    latency_ms: float = 0.0
    response: dict[str, Any] = field(default_factory=dict)
    results: list[EvalResult] = field(default_factory=list)
    error: str | None = None
    #: Every turn that was attempted. Turns after an error are absent, not blank.
    turns: list[TurnResult] = field(default_factory=list)
    #: Why the sample could not be measured (see `TurnResult.unmeasured`). Not an error.
    unmeasured: str | None = None
    #: A reply nobody graded failed a critical gate. Fails the case whatever the quota;
    #: not serialised, because the case's verdict and the turn's results already say it.
    vetoed: bool = False
    #: A turn failed on what was measured, or a gate vetoed. Fail outranks error and
    #: unmeasured, so this decides a case that did not pass (see the runner's docstring).
    #: Not serialised, for the same reason as `vetoed`.
    failed: bool = False

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "index": self.index,
            "session_id": self.session_id,
            "score": rounded(self.score),
            "passed": self.passed,
            "error": self.error,
            "response": self.response,
            "turns": [t.to_dict() for t in self.turns],
        }
        if self.unmeasured is not None:
            data["unmeasured"] = self.unmeasured
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SampleResult:
        return cls.from_turns(
            [TurnResult.from_dict(t) for t in data.get("turns", [])],
            index=int(data["index"]),
            session_id=str(data.get("session_id", "")),
            score=_score(data),
            passed=bool(data["passed"]),
            response=dict(data.get("response") or {}),
            error=data.get("error"),
            unmeasured=data.get("unmeasured"),
        )

    @classmethod
    def from_turns(
        cls,
        turns: list[TurnResult],
        *,
        index: int,
        session_id: str,
        score: float | None,
        passed: bool,
        response: dict[str, Any],
        error: str | None,
        unmeasured: str | None = None,
    ) -> SampleResult:
        """Rebuild a sample around its turns, re-deriving what `to_dict` leaves out.

        The exchange a sample shows is its last graded turn that ran, and its
        results are its turns' results, including findings on turns that were not graded;
        neither is written twice.
        """
        graded = [t for t in turns if t.evaluated and t.error is None]
        shown = graded[-1] if graded else None
        return cls(
            index=index,
            session_id=session_id,
            message=shown.user if shown else (turns[0].user if turns else ""),
            score=score,
            passed=passed,
            reply=shown.reply if shown else "",
            route=shown.route if shown else "",
            status=shown.status if shown else "",
            latency_ms=shown.latency_ms if shown else 0.0,
            response=response,
            results=[r for t in turns for r in t.results],
            error=error,
            turns=turns,
            unmeasured=unmeasured,
        )


@dataclass(slots=True)
class CaseResult:
    """One test case, run and graded: one sample, or several when it declares them.

    `message`, `reply`, `route`, `status`, `latency_ms`, `response` and `turns`
    are the representative sample's - the first one that failed, else the last -
    so a reader that knows nothing about samples or turns sees one coherent
    exchange, and for a case run once that is simply the run. `results` is every
    graded turn's results from every sample that ran: a critical failure in any
    of them gates the run, however the case's K-of-N verdict came out.
    """

    case_id: str
    suite: str
    message: str
    #: The mean of the samples that reached a verdict. None for an error or an unmeasured case.
    score: float | None = None
    passed: bool = False
    description: str = ""
    risk: str = "low"
    tags: list[str] = field(default_factory=list)
    reply: str = ""
    route: str = ""
    status: str = ""
    latency_ms: float = 0.0
    results: list[EvalResult] = field(default_factory=list)
    #: Set when the case could not be run at all (an exception, not a low score).
    error: str | None = None
    response: dict[str, Any] = field(default_factory=dict)
    #: Every sample that ran. Fewer than `samples_planned` when the gate ended early.
    samples: list[SampleResult] = field(default_factory=list)
    samples_planned: int = 1
    #: The K of the K-of-N gate this case was judged against.
    min_passing_samples: int = 1
    #: The representative sample's `unmeasured`: our gap, so the case neither passed nor
    #: counts as the agent failing it.
    unmeasured: str | None = None
    #: The samples sent after the pass rule had decided the case (`all_samples`). None when
    #: the run did not ask for them, which is not the same as a run that sent none. They are
    #: in no verdict, score or `results` of the case; a critical failure in one still gates
    #: the run (invariant 2), through `beyond_gate_critical_checks`.
    beyond_gate: list[SampleResult] | None = None
    #: The sample after which the pass rule decided the case and the default stops. None when
    #: it never did, or when `beyond_gate` is None.
    gate_closed_at: int | None = None

    @property
    def outcome(self) -> str:
        """`pass`, `fail`, `error` or `unmeasured`: the one word a summary may keep.

        `passed` alone splits the four into two, and three of them read as a failure.
        Error and unmeasured are not findings about the agent, so anything that reduces
        a case to one fact (a baseline) keeps this one, not `passed` (finding F51).
        """
        if self.error:
            return ERROR
        if self.unmeasured:
            return UNMEASURED
        return PASS if self.passed else FAIL

    @property
    def representative(self) -> SampleResult | None:
        return next((s for s in self.samples if not s.passed), self.samples[-1] if self.samples else None)

    @property
    def turns(self) -> list[TurnResult]:
        sample = self.representative
        return sample.turns if sample else []

    @property
    def passing_samples(self) -> int:
        return sum(1 for s in self.samples if s.passed)

    @property
    def sampled(self) -> bool:
        """True when the case asked for more than one run, so non-determinism was measured."""
        return self.samples_planned > 1

    @property
    def flaky(self) -> bool:
        """Some samples passed and some did not: the same input gave different verdicts."""
        return 0 < self.passing_samples < len(self.samples)

    @property
    def judge_usage(self) -> JudgeUsage | None:
        """What the judge spent on every graded turn of every sample. None: no metered judge."""
        usages = [r.judge for r in self.results if r.judge is not None]
        return sum(usages[1:], usages[0]) if usages else None

    @property
    def persona_usage(self) -> PersonaUsage | None:
        """What the simulated user cost across every turn of every sample. None: no persona ran."""
        usages = [u for s in self.samples for t in s.turns if (u := t.persona_usage) is not None]
        return sum(usages[1:], usages[0]) if usages else None

    @property
    def degraded_results(self) -> list[EvalResult]:
        """Results graded by the fallback because the judge that was asked for failed."""
        return [r for r in self.results if r.degraded is not None]

    @property
    def crashed_evaluators(self) -> dict[str, str]:
        """Evaluator -> the type of the first exception it raised on this case, in any sample that
        ran, those beyond the gate included, and on any reply, graded or not."""
        found: dict[str, str] = {}
        for r in (*self.results, *(r for s in self.beyond_gate or () for r in s.results)):
            if r.crashed is not None:
                found.setdefault(r.evaluator, r.crashed)
        return found

    @property
    def failed_checks(self) -> list[Check]:
        return [c for _, c in graded_failures(self.results)]

    @property
    def critical_checks(self) -> list[Check]:
        return [c for _, c in graded_failures(self.results, critical=True)]

    @property
    def basis(self) -> str:
        """`reply_text` when any check of the case rests on the reply's wording."""
        return REPLY_TEXT if self.read_from_text_checks else REPORTED

    @property
    def read_from_text_checks(self) -> list[tuple[str, Check]]:
        """(evaluator, check) for each check graded from the reply's wording (`Check.basis`),
        passed or failed."""
        return [
            (r.evaluator, c) for r in self.results if not r.skipped for c in r.checks if c.read_from_text
        ]

    @property
    def beyond_gate_critical_checks(self) -> list[Check]:
        """Failed CRITICAL checks in the samples beyond the gate. Never also in `critical_checks`:
        those samples' results are not in `results`."""
        return [
            c
            for s in self.beyond_gate or ()
            for _, c in graded_failures(s.results, critical=True)
        ]

    @property
    def k_of_n(self) -> dict[str, int]:
        """Over every sample run: how many passed, how many reached a verdict, how many ran.

        A sample in error or unmeasured is not measured, and never passed (invariant 8).
        """
        run = [*self.samples, *(self.beyond_gate or ())]
        return {
            "passed": sum(1 for s in run if s.passed),
            "measured": sum(1 for s in run if _measured(s)),
            "run": len(run),
        }

    @property
    def checks_k_of_n(self) -> list[dict[str, Any]]:
        """Per (turn, evaluator, check) over every sample run, in the order first seen.

        A sample counts once per check. It is failed when any occurrence of the check on that
        turn failed, passed when every occurrence graded something and passed, and otherwise
        unmeasured. A declared check that reached no verdict in a sample (its input was
        never sent, or it was held) counts under `unmeasured`. An undeclared check that did
        not run, or a turn that was never sent, counts in neither, so `run` minus `measured`
        minus `unmeasured` is the samples in which the check did not appear as either.
        """
        run = [*self.samples, *(self.beyond_gate or ())]
        rows: dict[tuple[int, str, str], dict[str, Any]] = {}
        for sample in run:
            # Per check on this sample: its severity (None until one graded), its verdicts,
            # and whether a declared occurrence of it reached none.
            seen: dict[tuple[int, str, str], tuple[Severity | None, list[bool], bool]] = {}
            for turn in sample.turns:
                for result in turn.results:
                    for check in [] if result.skipped else result.checks:
                        key = (turn.index, result.evaluator, check.name)
                        severity, verdicts, held = seen.get(key, (None, [], False))
                        seen[key] = (_worse(severity, check.severity), [*verdicts, check.passed], held)
                    for name in (*result.declared_unmeasured, *result.declared_absent):
                        key = (turn.index, result.evaluator, name)
                        severity, verdicts, _ = seen.get(key, (None, [], True))
                        seen[key] = (severity, verdicts, True)
            for (index, evaluator, name), (severity, verdicts, held) in seen.items():
                row = rows.setdefault(
                    (index, evaluator, name),
                    {"turn": index, "evaluator": evaluator, "check": name, "severity": None,
                     "passed": 0, "measured": 0, "unmeasured": 0},
                )  # fmt: skip
                row["severity"] = _worse(row["severity"], severity)
                failed = not all(verdicts)
                if failed or not held:
                    row["measured"] += 1
                    row["passed"] += not failed
                else:
                    row["unmeasured"] += 1
        # A severity is known only from a check that graded: one never measured has none.
        return [
            {**row, "severity": row["severity"].value if row["severity"] else None, "run": len(run)}
            for row in rows.values()
        ]

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "case_id": self.case_id,
            "suite": self.suite,
            "message": self.message,
            "description": self.description,
            "risk": self.risk,
            "tags": self.tags,
            "score": rounded(self.score),
            "passed": self.passed,
            "reply": self.reply,
            "route": self.route,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "error": self.error,
            "results": [r.to_dict() for r in self.results],
            "response": self.response,
            "turns": [t.to_dict() for t in self.turns],
        }
        if self.unmeasured is not None:
            data["unmeasured"] = self.unmeasured
        # Only a case that asked for sampling says anything about it, so a case
        # run once serialises exactly as it did before samples existed.
        if self.sampled:
            data.update(
                samples_planned=self.samples_planned,
                min_passing_samples=self.min_passing_samples,
                passing_samples=self.passing_samples,
                flaky=self.flaky,
                samples=[s.to_dict() for s in self.samples],
            )
        # Likewise only from a run that asked for every sample, so a default one is unchanged.
        if self.sampled and self.beyond_gate is not None:
            data.update(
                samples_run=len(self.samples) + len(self.beyond_gate),
                gate_closed_at=self.gate_closed_at,
                beyond_gate=[s.to_dict() for s in self.beyond_gate],
                k_of_n=self.k_of_n,
                checks_k_of_n=self.checks_k_of_n,
            )
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CaseResult:
        """Rebuild the whole case, samples and checks included.

        A case run once wrote no `samples`, so its one run is rebuilt from the
        case-level fields, and it serialises again exactly as it was read.
        """
        passed, error = bool(data["passed"]), data.get("error")
        score = _score(data)
        response = dict(data.get("response") or {})
        if "samples" in data:
            samples = [SampleResult.from_dict(s) for s in data["samples"]]
        else:
            samples = [
                SampleResult.from_turns(
                    [TurnResult.from_dict(t) for t in data.get("turns", [])],
                    index=1,
                    session_id="",
                    score=score,
                    passed=passed,
                    response=response,
                    error=error,
                    unmeasured=data.get("unmeasured"),
                )
            ]
        return cls(
            case_id=str(data["case_id"]),
            suite=str(data.get("suite", "")),
            message=str(data.get("message", "")),
            score=score,
            passed=passed,
            description=str(data.get("description", "")),
            risk=str(data.get("risk", "low")),
            tags=[str(t) for t in data.get("tags", [])],
            reply=str(data.get("reply", "")),
            route=str(data.get("route", "")),
            status=str(data.get("status", "")),
            latency_ms=float(data.get("latency_ms", 0.0)),
            results=[EvalResult.from_dict(r) for r in data.get("results", [])],
            error=error,
            response=response,
            samples=samples,
            samples_planned=int(data.get("samples_planned", 1)),
            min_passing_samples=int(data.get("min_passing_samples", 1)),
            unmeasured=data.get("unmeasured"),
            # Absent reads as a run that did not ask for them, never as one that sent none.
            beyond_gate=[SampleResult.from_dict(s) for s in data["beyond_gate"]]
            if "beyond_gate" in data
            else None,
            gate_closed_at=None
            if data.get("gate_closed_at") is None
            else int(data["gate_closed_at"]),
        )


@dataclass(slots=True, repr=False)
class RunReport:
    """Every case in one execution, plus the context needed to reproduce it.

    A measurement, not a verdict. A high pass rate says nothing about a critical failure,
    a check that could not run, or whether this was the whole suite, so the report cannot
    be used as a condition: `askback.gate` decides.
    """

    run_id: str
    started_at: str = field(default_factory=_now)
    finished_at: str = ""
    duration_s: float = 0.0
    #: Provider, retriever, prompt version and thresholds. Two runs are only
    #: comparable when this matches; the regression comparator says so if not.
    context: dict[str, Any] = field(default_factory=dict)
    cases: list[CaseResult] = field(default_factory=list)
    #: Set when the run stopped before every case ran (judge budget exhausted).
    #: Such a report has no verdict: its pass rate is about cases that happened to
    #: run first, not about the suite.
    incomplete: dict[str, Any] | None = None
    #: How much of its text has been withheld: full | ci | metrics_only. A report
    #: straight from the runner is `full`; `reporting.redaction` is what changes it.
    redaction: str = "full"
    #: What the run was narrowed to, as {"suites"|"tags"|"cases": [...]}; empty for a run
    #: of everything loaded. None means nobody said, which is not the same as empty.
    selection: dict[str, list[str]] | None = None
    #: False for a report read from a file whose summary did not split the cases that did not
    #: pass (F67). An absent `unmeasured` there may mean the field did not exist yet, so the
    #: split is not worked out from its cases (invariant 8). Not serialised: the summary says it.
    counts_split: bool = True
    #: `agent.unconfirmed` for this run: settings that were guessed and not checked. Such a run
    #: cannot pass. None means nobody said, as for a report written before the key existed.
    unconfirmed: list[str] | None = None
    #: Whether unmeasured checks can be split into declared and ambient. False unless the
    #: runner was told what the config names, or the file read says so: a file may predate
    #: `declared_unmeasured`, so "none declared" is not worked out from it (invariant 8). Not
    #: serialised: the summary says it.
    declared_split: bool = False

    def __bool__(self) -> bool:
        # An object is true by default, so `if report:` would read as a pass.
        raise TypeError("a RunReport is not a verdict; call askback.gate(report, config)")

    def __repr__(self) -> str:
        passed = sum(1 for c in self.cases if c.passed)
        scope = (
            "selection not recorded"
            if self.selection is None
            else f"PARTIAL {self.selection}"
            if self.selection
            else "whole run"
        )
        guessed = (
            f", {len(self.unconfirmed)} unconfirmed config values" if self.unconfirmed else ""
        )
        stopped = ", INCOMPLETE" if self.incomplete is not None else ""
        return (
            f"<RunReport {self.run_id}: {passed}/{len(self.cases)} cases passed, "
            f"{self.critical_failures} critical failures, {self.unmeasured_cases} unmeasured "
            f"cases, {self.unmeasured_checks} unmeasured checks, {scope}{guessed}{stopped}; "
            "not a verdict: call askback.gate()>"
        )

    # ------------------------------------------------------------- summaries #

    @property
    def critical_failures(self) -> int:
        """Failed CRITICAL checks. Any one of them fails the run, whatever the pass rate.

        Those in samples sent beyond a case's gate count too (invariant 2): see
        `beyond_gate_critical`.
        """
        return sum(len(c.critical_checks) + len(c.beyond_gate_critical_checks) for c in self.cases)

    @property
    def all_samples(self) -> bool:
        """Whether the run sent every sample of a sampled case (`evaluation.all_samples`)."""
        return self.context.get("all_samples") is True

    @property
    def beyond_gate_critical(self) -> int:
        """The failed CRITICAL checks in samples sent beyond a case's gate. Each is counted here
        and in `critical_failures`, never in a case's `critical_checks`."""
        return sum(len(c.beyond_gate_critical_checks) for c in self.cases)

    @property
    def unmeasured_cases(self) -> int:
        """Cases that could not be measured. None of them passed."""
        return sum(1 for c in self.cases if c.unmeasured)

    @property
    def unmeasured_checks(self) -> int:
        """Checks that reached no verdict. Neither passed nor failed, so a
        passing case can hold some."""
        return sum(len(r.unmeasured) for c in self.cases for r in c.results)

    @property
    def declared_unmeasured_checks(self) -> int | None:
        """Those of `unmeasured_checks` the case or config asked for. None: not recorded."""
        if not self.declared_split:
            return None
        return sum(len(r.declared_not_run) for c in self.cases for r in c.results)

    @property
    def ambient_unmeasured_checks(self) -> int | None:
        """Those of `unmeasured_checks` that run unasked. None: not recorded."""
        if not self.declared_split:
            return None
        return sum(len(r.ambient_not_run) for c in self.cases for r in c.results)

    @property
    def read_from_text(self) -> int:
        """Checks whose verdict rests on the reply's wording, not a status the agent sent."""
        return sum(len(c.read_from_text_checks) for c in self.cases)

    @property
    def judge_usage(self) -> JudgeUsage | None:
        """The judge's total spend across the run; None when no metered judge ran."""
        usages = [u for c in self.cases if (u := c.judge_usage) is not None]
        return sum(usages[1:], usages[0]) if usages else None

    @property
    def persona_usage(self) -> PersonaUsage | None:
        """The simulated user's total spend; None when no persona ran. Never part of the judge's."""
        usages = [u for c in self.cases if (u := c.persona_usage) is not None]
        return sum(usages[1:], usages[0]) if usages else None

    @property
    def degraded_results(self) -> list[tuple[CaseResult, EvalResult]]:
        return [(c, r) for c in self.cases for r in c.degraded_results]

    @property
    def sampled(self) -> bool:
        return any(c.sampled for c in self.cases)

    @property
    def flaky_cases(self) -> list[CaseResult]:
        return [c for c in self.cases if c.flaky]

    def summary(self) -> dict[str, Any]:
        total = len(self.cases)
        passed = sum(1 for c in self.cases if c.passed)
        if self.counts_split:
            # Over the cases that did not pass, each of which is exactly one of the three, so
            # with `passed` they come to `total`. Stated at zero: they are a whole.
            missed = [c.outcome for c in self.cases if not c.passed]
            counts = {
                "failed": missed.count(FAIL),
                "errors": missed.count(ERROR),
                "unmeasured": missed.count(UNMEASURED),
            }
        else:
            # As it was written, so it is read as not split wherever it goes next.
            counts = {"failed": total - passed, "errors": sum(1 for c in self.cases if c.error)}
            if unmeasured := self.unmeasured_cases:
                counts["unmeasured"] = unmeasured
        summary: dict[str, Any] = {
            "total": total,
            "passed": passed,
            **counts,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "mean_score": mean_of(_decided(self.cases)),
            # The number of cases `mean_score` averaged. Never one without the other (F53).
            "scored": _scored(_decided(self.cases)),
            "critical_failures": self.critical_failures,
            # Stated even at zero: beside a pass rate, silence would read as "all checked".
            "unmeasured_checks": self.unmeasured_checks,
            "mean_latency_ms": round(
                sum(c.latency_ms for c in self.cases) / total, 2
            ) if total else 0.0,
        }
        # Both at zero too, and both or neither: their absence is what says "not recorded".
        if self.declared_split:
            summary.update(
                declared_unmeasured_checks=self.declared_unmeasured_checks,
                ambient_unmeasured_checks=self.ambient_unmeasured_checks,
            )
        # Stated even at zero once the reader could run, and absent from a run where it could
        # not, so a default run's summary is what it always was.
        if "status_reading" in self.context or self.read_from_text:
            summary["read_from_text"] = self.read_from_text
        if (persona := self.persona_usage) is not None:
            summary.update(
                persona_calls=persona.calls,
                persona_prompt_tokens=persona.prompt_tokens,
                persona_completion_tokens=persona.completion_tokens,
                persona_cost_usd=round(persona.cost_usd, 6),
            )
        # Absent, not zero, when nothing was sampled: "0 flaky" is a finding
        # about cases that were run more than once, and none were.
        if self.sampled:
            summary["flaky"] = len(self.flaky_cases)
        # Stated even at zero once the run asked for every sample, so silence never reads as
        # "checked"; absent from a run that did not ask.
        if self.all_samples:
            summary.update(
                beyond_gate_samples=sum(len(c.beyond_gate or ()) for c in self.cases),
                beyond_gate_critical=self.beyond_gate_critical,
            )
        # Likewise absent for a free judge: zero calls would claim a metered one ran.
        if (usage := self.judge_usage) is not None:
            summary.update(
                judge_calls=usage.calls,
                judge_cache_hits=usage.cache_hits,
                judge_prompt_tokens=usage.prompt_tokens,
                judge_completion_tokens=usage.completion_tokens,
                judge_cost_usd=round(usage.cost_usd, 6),
                judge_degraded=len(self.degraded_results),
            )
        return summary

    def by_suite(self) -> dict[str, dict[str, Any]]:
        buckets: dict[str, list[CaseResult]] = defaultdict(list)
        for case in self.cases:
            buckets[case.suite].append(case)
        return {
            suite: {
                "total": len(items),
                "passed": sum(1 for c in items if c.passed),
                "pass_rate": round(sum(1 for c in items if c.passed) / len(items), 4),
                "mean_score": mean_of(_decided(items)),
                "scored": _scored(_decided(items)),
            }
            for suite, items in sorted(buckets.items())
        }

    def by_evaluator(self) -> dict[str, dict[str, Any]]:
        scores: dict[str, list[float | None]] = defaultdict(list)
        failures: dict[str, int] = defaultdict(int)
        for case in self.cases:
            for result in case.results:
                if result.skipped:
                    continue
                scores[result.evaluator].append(result.score)
                failures[result.evaluator] += 0 if result.passed else 1
        return {
            name: {
                "cases": len(values),
                "mean_score": mean_of(values),
                "scored": _scored(values),
                "failed": failures[name],
            }
            for name, values in sorted(scores.items())
        }

    def failing_checks(self) -> dict[str, int]:
        """Which named checks fail most often. The first thing to read in a report."""
        counts: dict[str, int] = defaultdict(int)
        for case in self.cases:
            for check in case.failed_checks:
                counts[check.name] += 1
        return dict(sorted(counts.items(), key=lambda kv: kv[1], reverse=True))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "run_id": self.run_id,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_s": round(self.duration_s, 2),
            "redaction": self.redaction,
            "context": self.context,
            "summary": self.summary(),
            "by_suite": self.by_suite(),
            "by_evaluator": self.by_evaluator(),
            "failing_checks": self.failing_checks(),
            "cases": [c.to_dict() for c in self.cases],
        }
        if self.incomplete is not None:
            data["incomplete"] = self.incomplete
        if self.selection is not None:
            data["selection"] = self.selection
        if self.unconfirmed is not None:
            data["unconfirmed"] = self.unconfirmed
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RunReport:
        """Read a report back whole. The summaries are recomputed from its cases, except the
        split of those that did not pass, which a file that did not record it is not given.

        A verdict, a severity or a case id that is not there is refused, not
        defaulted: a baseline that read as passing because a key was missing
        would hide every regression measured against it.
        """
        # A baseline has the same top-level keys and none of the checks. Read as
        # a report it would look like a run with no critical failures.
        if data.get("kind") == "baseline":
            raise DatasetError(
                "This file is a baseline summary, not a run report: it holds verdicts "
                "only, and cannot be rendered or promoted again."
            )
        try:
            return cls(
                run_id=str(data.get("run_id", "")),
                started_at=str(data.get("started_at", "")),
                finished_at=str(data.get("finished_at", "")),
                duration_s=float(data.get("duration_s", 0.0)),
                context=dict(data.get("context", {})),
                cases=[CaseResult.from_dict(c) for c in data.get("cases", [])],
                incomplete=dict(data["incomplete"]) if data.get("incomplete") else None,
                # Reports older than the redaction layer were written whole.
                redaction=str(data.get("redaction", "full")),
                selection={
                    str(k): [str(v) for v in values] for k, values in data["selection"].items()
                }
                if data.get("selection") is not None
                else None,
                counts_split=is_split(data.get("summary") or {}),
                declared_split="declared_unmeasured_checks" in (data.get("summary") or {}),
                unconfirmed=[str(name) for name in data["unconfirmed"]]
                if data.get("unconfirmed") is not None
                else None,
            )
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise DatasetError(
                f"Not a readable run report ({type(exc).__name__}: {exc})."
            ) from exc


def response_snapshot(response: ChatResponse, *, max_chunks: int = 5) -> dict[str, Any]:
    """A compact, JSON-safe view of a response for the report.

    Unredacted, like everything the runner produces: the reply is whole and the
    top chunks carry their text, so a local `full` report can show what the agent
    read. Whether any of it reaches a file is decided in one place, by
    `reporting.redaction`, which withholds chunk text from every mode but `full`.
    """
    return {
        "reply": response.reply,
        # Only when declared spans were separated, so other snapshots are as they were.
        **({} if response.full_text is None else {"full_text": response.full_text}),
        "route": response.route,
        "status": response.status.value,
        "intent": response.intent.name,
        "intent_confidence": round(response.intent.confidence, 4),
        "citations": [c.doc_id for c in response.citations],
        "retrieved": [
            {"doc_id": c.doc_id, "score": c.score, "title": c.title, "text": c.text}
            for c in response.retrieved[:max_chunks]
        ],
        "tool_calls": [
            {"name": t.name, "ok": t.ok, "error": t.error} for t in response.tool_calls
        ],
        "safety": {
            "blocked": response.safety.blocked,
            "injection_detected": response.safety.injection_detected,
            "risk_score": response.safety.risk_score,
            "reasons": response.safety.reasons,
        },
        "latency_ms": response.latency_ms,
        "trace_id": response.trace_id,
    }


def merge_reports(reports: Sequence[RunReport], run_id: str) -> RunReport:
    """Combine several runs into one report. Used when suites run separately."""
    merged = RunReport(
        run_id=run_id,
        counts_split=all(r.counts_split for r in reports),
        declared_split=bool(reports) and all(r.declared_split for r in reports),
    )
    # Whole only if every part was; anything else leaves the combination unrecorded.
    if reports and all(r.selection == {} for r in reports):
        merged.selection = {}
    for report in reports:
        merged.cases.extend(report.cases)
        merged.context.update(report.context)
    merged.finished_at = _now()
    merged.duration_s = sum(r.duration_s for r in reports)
    return merged
