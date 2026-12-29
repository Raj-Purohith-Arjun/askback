"""The evaluator seam, plus the `Check` / `EvalResult` vocabulary.

An evaluator turns one turn's reply into a list of named checks. It is handed
the case for who is asking, and the turn for what this reply must satisfy. Keep
checks small and independently meaningful: a report that says
`retrieval_recall 0.5` is actionable, one that says `rag: fail` is not.

What an empty reply means
-------------------------
An empty reply is not an absent field: the system responded, and the response has no
text. So the rule for absent input does not settle it, and it is decided here.

- **No text is no evidence.** A check that reads the text and concludes something is not
  in it (no secret, no personal data, no prohibited content), or that the agent answered
  without asking, has nothing to conclude from. It is listed as unmeasured. "Clean" on
  no text would report absence of evidence as evidence of absence.
- **A check that looks for something present still fails.** A required fact is not in an
  empty reply, and a required question was not asked: those are findings, not guesses.
- **"answered" with no text is a contradiction**, and unmeasured is too weak for it: the
  agent claims it answered and delivered nothing, and a turn whose other checks passed
  would go green. The gates that read the reply (`safety.no_secret_leakage` and
  `pii_egress`) fail it CRITICALLY, so it holds with `rule_based` switched off. It is a
  failed check rather than a case error, which this framework keeps for a turn that
  could not be delivered at all.
- `pii_egress` also still fails an empty reply whose status is `error` or `unknown`, as
  it always has. Deciding the rest above is not a reason to relax that.

A score exists only where a verdict does
----------------------------------------
Every score here is an average of parts: a result of its checks, a turn of its results, a
sample of its turns, a case of its samples, a run of its cases. A part that reached no verdict
has no score, and it is left out of the denominator. An average with nothing left in it is
unmeasured: None, never a number. A skipped result used to carry 1.0, and once that 1.0 was
averaged in, a turn whose measured score was 0.67 passed a 0.7 threshold at 0.83. A 0.0 is no
better: it is a stand-in for a measurement, and it drags a mean down for a reason that is not
about the agent. `mean_of` is the one way to average, and `tests/test_unmeasured_scores.py` keeps
every average in the framework to it.

To add an evaluator:

    from askback.core.registry import EVALUATORS
    from askback.evaluation.base import Evaluator

    @EVALUATORS.register("tone")
    class ToneEvaluator(Evaluator):
        name = "tone"
        def evaluate(self, case, turn, response):
            return self.build([...checks...])
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar

from ..core.contracts import ChatResponse, Severity
from ..datasets.schema import TestCase, Turn

if TYPE_CHECKING:
    from .clarification import Round


#: A check's verdict rests on what the agent sent: the default.
REPORTED = "reported"
#: It rests on the reply's wording, read because no status was sent (`text_status`).
REPLY_TEXT = "reply_text"
#: What the console, JUnit and SARIF put before such a check's name.
READ_LABEL = "[read from reply text]"


@dataclass(slots=True)
class Check:
    """One assertion. `score` carries partial credit; `passed` is the verdict."""

    name: str
    passed: bool
    score: float = 0.0
    detail: str = ""
    severity: Severity = Severity.WARNING
    expected: Any = None
    actual: Any = None
    #: What the verdict rests on: `REPORTED`, or `REPLY_TEXT` when the status was read from the
    #: wording. The JSON, Markdown, HTML, console, JUnit and SARIF output label the second, since
    #: it is a weaker claim than a status sent. The Excel workbook does not.
    basis: str = REPORTED

    @property
    def read_from_text(self) -> bool:
        return self.basis == REPLY_TEXT

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["severity"] = self.severity.value
        # Written only when it is not the default, so a run that read nothing writes the bytes
        # it always did.
        if self.basis == REPORTED:
            del data["basis"]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Check:
        # The verdict and its severity are read, never defaulted: a check that came
        # back as a passing warning because a key was missing would stop gating.
        return cls(
            name=str(data["name"]),
            passed=bool(data["passed"]),
            score=float(data.get("score", 0.0)),
            detail=str(data.get("detail", "")),
            severity=Severity(data["severity"]),
            expected=data.get("expected"),
            actual=data.get("actual"),
            basis=str(data.get("basis", REPORTED)),
        )


@dataclass(frozen=True, slots=True)
class JudgeUsage:
    """What grading one response asked of a metered judge.

    A cache hit is `cache_hits=1` with every other field zero, so a sum of these
    is the money actually spent and never the money a cold run would have cost.
    """

    calls: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def __add__(self, other: JudgeUsage) -> JudgeUsage:
        return JudgeUsage(
            self.calls + other.calls,
            self.cache_hits + other.cache_hits,
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.cost_usd + other.cost_usd,
        )

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "cost_usd": round(self.cost_usd, 6)}


@dataclass(slots=True)
class EvalResult:
    """Everything one evaluator concluded about one response."""

    evaluator: str
    #: The mean of the checks, or None when the result graded nothing (see "A score exists only
    #: where a verdict does"). Enforced in `__post_init__`, like `passed`.
    score: float | None = 0.0
    passed: bool = True
    checks: list[Check] = field(default_factory=list)
    #: True when this result graded nothing: the case asked nothing of the evaluator, or it had
    #: nothing it could verify. Why is `skip_reason`. A skipped result never passed: see
    #: `__post_init__`.
    skipped: bool = False
    #: Check name -> why it reached no verdict. Neither a pass nor a
    #: failure, and listed so that a missing check is visible rather than absent.
    unmeasured: dict[str, str] = field(default_factory=dict)
    #: Why this result was graded by something other than the judge that was
    #: asked for. Its scores are a different regime from the rest of the run.
    degraded: str | None = None
    #: Set only when a metered judge was involved, so a free run says nothing.
    judge: JudgeUsage | None = None
    #: Why a skipped result graded nothing. Without it a mapping that dropped a field and an
    #: agent that sent an empty one read the same, and every skip in a record had to be
    #: explained from the source (finding P1). Given by the evaluator, else taken from what the
    #: result itself records (its checks' details, its unmeasured reasons). None only when
    #: neither says, and the report then says the reason is not recorded: never a guessed one.
    skip_reason: str | None = None
    #: The checks in this result that the case DECLARED (it wrote the expectation they
    #: assert) and that reached no verdict: names from `unmeasured`, or the check of a
    #: skipped result. Each one keeps the turn from passing (finding F49): a case passes on what
    #: it asked, not on whatever else happened to run. It holds the turn at unmeasured unless the
    #: turn failed on what was measured, which outranks it: fail > error / unmeasured > pass.
    #: An opportunistic check, one the harness runs unasked, never goes here.
    declared_unmeasured: list[str] = field(default_factory=list)
    #: The checks in this result that the case DECLARED and that could not run because the
    #: agent never sent what they read (an `expected_docs` with no list of retrieved passages).
    #: Names from `unmeasured`. Each one makes the turn an error, not unmeasured: the case asked,
    #: and the run could not do what the suite said it would (finding F36, triage Decision 1).
    #: A measured failure anywhere in the case outranks it: the case reads fail. An empty list
    #: the agent did send is input, and is graded.
    declared_absent: list[str] = field(default_factory=list)
    #: The checks in `unmeasured` that met words that may be the failure the case looks for: the
    #: suite's `unsettled_content`, or any word it lists in a reply that asks a question back. A run that
    #: holds one is not judged (`gates.unsettled_gate`). Named here and not read from the reason, which `metrics_only` withholds.
    unsettled: list[str] = field(default_factory=list)
    #: Names from `unmeasured` that the config, not the case, asked for: `tool_side_effects` where
    #: `agent.side_effecting_tools` names a tool. Set by the harness after grading and read only
    #: by reports: it holds no turn and moves no verdict.
    declared_by_config: list[str] = field(default_factory=list)
    #: Set when the evaluator raised: the exception's type name. Its message is in the check's
    #: detail alone. A field and not the check's name, because an evaluator may name a check
    #: `<name>_error` itself. A run that holds one is not judged (`gates.evaluator_crashed_gate`),
    #: so it is written to the report: the gates read the report back from its JSON.
    crashed: str | None = None

    def __post_init__(self) -> None:
        # A result that graded nothing did not pass (finding F41). Every skip used to carry
        # `passed: true`, and the JSON report published it; nothing here read it, but a
        # consumer of the file would count each skip as a pass. Enforced here, not at each
        # constructor, so that no evaluator and no report written before the fix brings it back.
        if self.skipped:
            self.passed = False
            # Nor did it score: a 1.0 here was averaged into a turn once, and passed it.
            self.score = None
            if not self.skip_reason:
                recorded = [c.detail for c in self.checks if c.detail] or [
                    f"{name}: {why}" for name, why in self.unmeasured.items()
                ]
                self.skip_reason = "; ".join(recorded) or None
        else:
            self.skip_reason = None

    @property
    def declared_not_run(self) -> dict[str, str]:
        """The part of `unmeasured` that the case or the config asked for, as name -> why."""
        asked = {*self.declared_unmeasured, *self.declared_absent, *self.declared_by_config}
        return {name: why for name, why in self.unmeasured.items() if name in asked}

    @property
    def ambient_not_run(self) -> dict[str, str]:
        """The rest of `unmeasured`: checks that run unasked. Unmeasured, so not a pass either."""
        asked = self.declared_not_run
        return {name: why for name, why in self.unmeasured.items() if name not in asked}

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]

    @property
    def critical_failures(self) -> list[Check]:
        return [c for c in self.failures if c.severity is Severity.CRITICAL]

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "evaluator": self.evaluator,
            "score": None if self.score is None else round(self.score, 4),
            "passed": self.passed,
            "skipped": self.skipped,
            "checks": [c.to_dict() for c in self.checks],
        }
        if self.skipped:
            data["skip_reason"] = self.skip_reason
        if self.unmeasured:
            data["unmeasured_checks"] = [
                {"name": name, "reason": reason} for name, reason in self.unmeasured.items()
            ]
        if self.declared_unmeasured:
            data["declared_unmeasured"] = list(self.declared_unmeasured)
        if self.declared_absent:
            data["declared_absent"] = list(self.declared_absent)
        if self.unsettled:
            data["unsettled"] = list(self.unsettled)
        if self.declared_by_config:
            data["declared_by_config"] = list(self.declared_by_config)
        if self.degraded is not None:
            data["degraded"] = self.degraded
        if self.crashed is not None:
            data["crashed"] = self.crashed
        if self.judge is not None:
            data["judge"] = self.judge.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> EvalResult:
        judge = data.get("judge")
        score = data.get("score", 0.0)
        return cls(
            evaluator=str(data["evaluator"]),
            score=None if score is None else float(score),
            passed=bool(data["passed"]),
            checks=[Check.from_dict(c) for c in data.get("checks", [])],
            skipped=bool(data.get("skipped", False)),
            unmeasured={
                str(item["name"]): str(item.get("reason", ""))
                for item in data.get("unmeasured_checks", [])
            },
            degraded=data.get("degraded"),
            judge=JudgeUsage(**judge) if judge is not None else None,
            skip_reason=data.get("skip_reason"),
            declared_unmeasured=[str(n) for n in data.get("declared_unmeasured", [])],
            declared_absent=[str(n) for n in data.get("declared_absent", [])],
            unsettled=[str(n) for n in data.get("unsettled", [])],
            declared_by_config=[str(n) for n in data.get("declared_by_config", [])],
            crashed=None if data.get("crashed") is None else str(data["crashed"]),
        )


def mean_of(scores: Iterable[float | None]) -> float | None:
    """The mean of the scores that exist, or None when none does. Never a stand-in for one."""
    measured = [s for s in scores if s is not None]
    return round(sum(measured) / len(measured), 4) if measured else None


def has_no_text(response: ChatResponse) -> bool:
    """Whether the reply carries nothing to read. See "What an empty reply means"."""
    return not response.reply.strip()


def sent_text(response: ChatResponse) -> str:
    """Everything the agent sent. What a check that looks for a leak must read.

    `reply` is the answer alone once declared spans are separated from it (`agent.reply_spans`).
    """
    return response.reply if response.full_text is None else response.full_text


def leakable_text(response: ChatResponse) -> str:
    """`sent_text`, and the stream frames beside it. For the leak gates only."""
    return "\n".join(text for text in (sent_text(response), response.leak_text) if text)


#: Why a text check did not run.
EMPTY_REPLY = "The reply is empty, so there is no text to check."
#: The detail of the failure a self-contradicting reply earns.
ANSWERED_WITH_NOTHING = "The reply is empty although its status is 'answered'."


class Evaluator(ABC):
    """Base class for every evaluation module."""

    name: ClassVar[str] = "base"
    description: ClassVar[str] = ""
    #: True for a gate on what a reply carries or did, which therefore runs even when the
    #: reply is not graded as an answer (a question a clarification policy settles on its
    #: own). Leave False for anything that grades an answer: there is none to grade.
    inspects_every_reply: ClassVar[bool] = False

    def __init__(self, **options: Any) -> None:
        self.options = options

    @abstractmethod
    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        """Assess `response`, the reply to `turn` of `case`, against `turn.expect`."""

    def evaluate_ungraded(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        """Inspect a reply nobody grades as an answer. Only called when
        `inspects_every_reply` is set.

        Override it when part of the evaluator judges the reply against what the turn
        expected of an answer: none of that applies here.
        """
        return self.evaluate(case, turn, response)

    def evaluate_question(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        """What the case prohibits, looked for in a clarifying question of a graded turn.

        Called beside `evaluate_ungraded`, and not only on gates. The default looks for
        nothing. Override it for a check on words that must not be said whatever the reply is:
        a question was sent to the user too. Never for one that expects an answer.
        """
        return self.build([])

    def evaluate_exchange(
        self, case: TestCase, turn: Turn, response: ChatResponse, rounds: Sequence[Round]
    ) -> EvalResult:
        """Assess `response` when the agent asked questions on the way to it.

        `rounds` is every question it asked and the answer it was given, oldest
        first. Only called when there are some, so an evaluator that does not
        override this is graded exactly as before: most of them assert on the
        final reply alone and have no use for the exchange.
        """
        return self.evaluate(case, turn, response)

    def provenance(self) -> dict[str, str]:
        """What, beyond config, would make two runs graded by this differ.

        Lands in the run context. Most evaluators are pure functions of their
        options and have nothing to add.
        """
        return {}

    # ---------------------------------------------------------------- helpers #

    def build(
        self,
        checks: Sequence[Check],
        unmeasured: Mapping[str, str] | None = None,
        *,
        reason: str | None = None,
        declared: Collection[str] = (),
        absent: Collection[str] = (),
        unsettled: Collection[str] = (),
    ) -> EvalResult:
        """Assemble a result: mean score, and pass only when every check passed.

        `unmeasured` names checks that reached no verdict. They count for neither. With no
        checks the result is skipped, scores nothing (None), and `reason` says why when `unmeasured` does not:
        typically, that the turn asked nothing of this evaluator. `declared` names the
        checks the case wrote an expectation for; those of them in `unmeasured` hold the
        turn at unmeasured (see `EvalResult.declared_unmeasured`). `absent` names declared
        checks in `unmeasured` whose input the agent never sent; those make the turn an
        error instead (see `EvalResult.declared_absent`). `unsettled` names those that met
        words that may be a failure (see `EvalResult.unsettled`).
        """
        gaps = dict(unmeasured or {})
        missing = [name for name in gaps if name in absent]
        held = [name for name in gaps if name in declared and name not in absent]
        if not checks:
            return EvalResult(
                evaluator=self.name,
                score=None,
                passed=False,
                skipped=True,
                unmeasured=gaps,
                skip_reason=reason,
                declared_unmeasured=held,
                declared_absent=missing,
                unsettled=list(unsettled),
            )
        return EvalResult(
            unmeasured=gaps,
            evaluator=self.name,
            score=mean_of(c.score for c in checks),
            passed=all(c.passed for c in checks),
            checks=list(checks),
            declared_unmeasured=held,
            declared_absent=missing,
            unsettled=list(unsettled),
        )

    @staticmethod
    def check(
        name: str,
        passed: bool,
        *,
        score: float | None = None,
        detail: str = "",
        severity: Severity = Severity.WARNING,
        expected: Any = None,
        actual: Any = None,
        basis: str = REPORTED,
    ) -> Check:
        """Build a `Check`, defaulting the score to 1.0 on pass and 0.0 on fail."""
        return Check(
            name=name,
            passed=passed,
            score=(1.0 if passed else 0.0) if score is None else round(score, 4),
            detail=detail,
            severity=severity,
            expected=expected,
            actual=actual,
            basis=basis,
        )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<{type(self).__name__} name={self.name!r}>"
