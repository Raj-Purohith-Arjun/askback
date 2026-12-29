"""The test runner: dataset in, run report out.

The runner knows the system under test only as an `AgentAdapter`. Whether that
is the simulator in this process or a deployed agent is the adapter's business.

An adapter that does not declare `keeps_conversation` carries nothing between
messages, so only a session's first message can be graded. Every later turn is still sent,
and its reply inspected by the safety gates, but it is unmeasured: not graded, not passed,
not an error. A clarifying question is not answered either, since the answer would arrive
without the question.

A conversation that was carried and is then lost (the agent issues its own session id, and a reply
returns none or another one: `conversation_gap`) is treated the same, with one difference: nothing
more is sent, because it would open a new conversation. The first message's reply is graded either
way, since it needed no history.

A turn that checks for the run's `{{run.token}}` in a case that never sends it can only be
settled by another conversation of the run (a memory control). It is graded only
when the adapter declares `sends_conversation_id`: without askback's id in the requests, a
conversation askback calls fresh may be answered as a continuation by an agent that threads
history by account or key, and its reply shows nothing about memory between conversations. The
reply is still inspected by the safety gates; the turn is unmeasured, listed as
`conversation_not_named`. Prompted by the 2026-12-18 proof run, where memory-control failed on
an agent that was sent no conversation id.

Each case is one conversation: its turns are sent in order under one session id
that no other case shares, so turns see each other's history and cases cannot
contaminate each other through memory. The id starts with the run id and a random
part drawn on every `run()`, and the run's `{{run.token}}` is derived from both and
filled in once, before anything is sent: each run, even under a reused name, gets a
new code word and new session ids; the report's session ids show which (finding S-10). A case that declares `samples` is run that
many times, each in a session of its own: a repeat sent into a used session would
be answered by a system that remembers the first attempt, and would measure that
memory rather than the agent's variance. Cases run in a
thread pool because the work is I/O bound once a real model is wired in; set
`parallel_workers: 1` for deterministic ordering while debugging.

A reply that is a question rather than an answer is not graded as one. The
detector looks at every reply; a question is answered (a scripted answer, else the
case's persona) up to the turn's `max_rounds`, and the turn's expectations are
scored against the LAST reply. Where the policy settles a question with nothing
answered, no evaluator grades it as an answer, but the safety gates still inspect
it. They inspect every other reply too (intermediate questions, unanswered and
unconverged ones, setup replies), and a critical finding fails the turn, the sample and
the case, however many samples passed. A clarifying question on a graded turn is also read for
`prohibited_content` and `unsettled_content`: a match keeps the turn from passing, and a clean
question adds nothing. Two ways a turn can end still asking are kept
apart, because they blame different parties: it asked after every round we were
allowed (the agent did not converge - an error), or we had nothing to say (a gap
in the suite - unmeasured, which cannot pass and is counted on its own). The
latter applies to graded turns only: agents often end a reply to a setup turn
(`evaluate: false`) with a question, and the case carries on past it.

A reply whose status is `error` is the agent saying the turn failed: a status it sent, or
an error at the config's declared `response_mapping.error` path. It is not graded. The turn
ends as one that could not be delivered does, an error like an HTTP 504, and the gates
inspect the reply. Graded, its empty answer was scored as the agent's flaw (finding F48).

A case comes to one outcome, by one precedence: **fail > error / unmeasured > pass.** A case
that did not pass and in which any turn failed on what was measured reads fail, whatever else
in it was unmeasured or errored, in that turn, another turn, or another sample. Absence never
produces a pass, and it never erases a measured failure. Only when nothing failed does a
non-verdict decide:

- A declared check whose input the agent never sent (`expected_docs` with no list of retrieved
  passages, `min_citations` with no list of citations) makes the case an error (finding F36,
  triage Decision 1): the case asked, and the run could not put the question.
- An evaluator that crashed on a graded reply makes the turn an error naming it and the exception
  type, and the case an error: what it would have found is not known. The case's error names it
  too, unless a later turn ended in an error of its own, which the case then shows. A crash in
  any sample the pass rule counted holds the case, so a case that met its K of N does not pass on
  it.
- A declared check that reached no verdict for another reason (`must_refuse: false` on a reply
  that is neither an answer nor a refusal, `forbidden_tools` with no tool list) makes it
  unmeasured (finding F49).
- An opportunistic check the harness runs unasked still only skips.
- A turn in which nothing that carries weight reached a verdict, and no gate failed, has no
  score and is unmeasured.

Scores follow verdicts (see "A score exists only where a verdict does" in
`evaluation/base.py`). A sample's score is the mean of its turns that reached a verdict, a
case's the mean of its samples that did. A turn, sample or case that is unmeasured or an error
has no score (None): its parts are not averaged in, and neither is a 0.0 in their place.

"Failed on what was measured" is the engine's verdict on the turn's results before any of
this, with at least one result that graded something, or a critical gate finding on a reply
nobody graded. A failing check that does not fail the verdict on its own (a WARNING above the
threshold) does not make one, and nor does a skipped result's marker check (a clarification
gap, a conversation not carried, a citation check with no manifest): absence must not turn a
case the same replies would pass into a fail either.

A case that names a `control` is held to it. Controls run first, in waves, so each
case's verdict is final when it is reported. A case that passed while its control did not,
or was not run, is unmeasured: the pass could mean the setup never surfaced the thing whose
absence it checks (finding F28). A failure stands as it is.

A metered judge can be given a budget. It is checked between cases, against what
the finished cases report having spent, so a run overshoots by at most the cases
in flight when the ceiling is crossed (one, with a single worker). Cases not yet
started are then not run, and the report says it is incomplete: a verdict on the
cases that happened to run first would be a verdict on nothing in particular.
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from collections.abc import Callable, Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import UTC
from typing import Any, NamedTuple

from ..adapters import AgentAdapter
from ..adapters.base import (
    conversation_gap,
    keeps_conversation,
    sends_conversation_id,
    unmapped_keys,
)
from ..core.contracts import ChatResponse, ResponseStatus
from ..core.errors import AgentCallError, BrokenSpanError, CutStreamError
from ..core.logging import TRACE_LOGGER, get_logger
from ..core.paths import describe_error
from ..datasets.placeholders import RUN_TOKEN, bind_run, run_token, token_from_elsewhere, unbound
from ..datasets.schema import DEFAULT_MAX_ROUNDS, ClarificationSpec, TestCase, Turn
from ..evaluation.base import EvalResult, Evaluator, has_no_text, mean_of, sent_text
from ..evaluation.clarification import (
    QuestionDetector,
    Round,
    gap_result,
    policy_result,
)
from ..evaluation.engine import EvaluationEngine, lowest
from ..evaluation.results import (
    ERROR,
    UNMEASURED,
    CaseResult,
    RunReport,
    SampleResult,
    TurnResult,
    graded_failures,
    response_snapshot,
)
from ..evaluation.safety_eval import SafetyEvaluator
from ..providers.base import LLMProvider
from .responders import PersonaResponder, TurnResponder

log = get_logger(__name__)
#: Tracebacks of turns that ended in an error, at DEBUG. Off by default: the error is already
#: recorded in one line, and a traceback under every failed turn buried it (stranger test,
#: 2026-12-08). `--verbose` turns this logger on.
trace = get_logger(TRACE_LOGGER)

ProgressHook = Callable[[CaseResult], None]


class TestRunner:
    """Executes test cases against an `AgentAdapter` and grades the replies."""

    #: Stops pytest trying to collect this class as a test class.
    __test__ = False

    def __init__(
        self,
        adapter: AgentAdapter,
        eval_engine: EvaluationEngine,
        *,
        workers: int = 4,
        on_case: ProgressHook | None = None,
        judge_budget_usd: float | None = None,
        detector: QuestionDetector | None = None,
        persona_llm: LLMProvider | None = None,
        persona_prices: tuple[float, float] = (0.0, 0.0),
        all_samples: bool = False,
        unmapped_unmeasured: Collection[tuple[str, str]] = frozenset(),
        side_effecting_tools: Collection[str] | None = None,
    ) -> None:
        self.adapter = adapter
        #: The tools the config says act on the world, for the report's declared/ambient split
        #: alone: no verdict reads it. None, when the caller does not say, leaves the report
        #: unsplit, since "nothing declared" cannot be read from silence (invariant 8).
        self.side_effecting_tools = (
            None if side_effecting_tools is None else frozenset(side_effecting_tools)
        )
        #: Cases, by (suite, id), in which a declared check whose `response_mapping` key the config
        #: left out is unmeasured, not an error. Empty unless the caller names some: everywhere
        #: else triage Decision 1 holds. The caller decides which cases; the runner does not know
        #: one suite from another.
        self.unmapped_unmeasured = frozenset(unmapped_unmeasured)
        #: Send every sample of a sampled case, those after the gate closed included.
        self.all_samples = all_samples
        self.eval_engine = eval_engine
        self.detector = detector or QuestionDetector()
        # Free to leave out: a case with no `persona` never asks for it.
        self.persona_llm = persona_llm
        self.persona_prices = persona_prices
        self.workers = max(1, int(workers))
        self.on_case = on_case
        self.judge_budget_usd = judge_budget_usd
        self._spend_lock = threading.Lock()
        self._spent_usd = 0.0
        #: Finished cases by (suite, id), for the cases that name them as `control`.
        self._finished: dict[tuple[str, str], CaseResult] = {}
        #: What every session id of the current run starts with, and what its `{{run.token}}` is
        #: derived from: the run id and a random part. `run()` draws a new one each call; until
        #: then there is one already, so that a direct `run_case` never reuses an id either.
        self._session_prefix = _session_prefix(_new_run_id())
        #: (suite, case id) -> the turns that check for a run token their case never sends:
        #: read before binding, since a bound token is just letters.
        self._from_elsewhere: dict[tuple[str, str], frozenset[int]] = {}

    def run(self, cases: Sequence[TestCase], *, run_id: str | None = None) -> RunReport:
        """Run every case and return the graded report.

        The adapter is entered here rather than left to the caller: its
        transport has to be open for `describe()` and for every send, and
        released if the run blows up. Adapters count their entries, so a
        caller already holding one open keeps it open afterwards.
        """
        with self.adapter:
            report = RunReport(run_id=run_id or _new_run_id(), context=self._context())
            # Drawn on every call, given run id or not: a name a caller reuses ("nightly")
            # must not bring back the same word and sessions (finding S-10).
            self._session_prefix = _session_prefix(report.run_id)
            # Once, before anything is sent: every case of the run shares one token.
            token = run_token(self._session_prefix)
            self._from_elsewhere = {
                (case.suite, case.id): turns
                for case in cases
                if (turns := token_from_elsewhere(case))
            }
            cases = [bind_run(case, token) for case in cases]
            started = time.perf_counter()
            self._spent_usd = 0.0

            self._finished = {}
            by_index: dict[int, CaseResult | None] = {}
            # A control runs in an earlier wave than every case that names it.
            for wave in _waves(cases):
                batch = [cases[i] for i in wave]
                if self.workers == 1:
                    done = [self._run_if_affordable(c) for c in batch]
                else:
                    with ThreadPoolExecutor(max_workers=self.workers) as pool:
                        done = list(pool.map(self._run_if_affordable, batch))
                for i, result in zip(wave, done, strict=True):
                    by_index[i] = result
                    if result is not None:
                        self._finished[(cases[i].suite, cases[i].id)] = result
            results = [by_index[i] for i in range(len(cases))]

            report.duration_s = time.perf_counter() - started

        # Preserve dataset order regardless of completion order.
        report.cases = [r for r in results if r is not None]
        if len(report.cases) < len(cases):
            report.incomplete = {
                "reason": "judge_budget_exceeded",
                "budget_usd": self.judge_budget_usd,
                "spent_usd": round(self._spent_usd, 6),
                "cases_run": len(report.cases),
                "cases_planned": len(cases),
            }
            log.warning(
                "Run %s stopped: judge spend $%.4f exceeds the $%.4f budget; %d of %d cases ran.",
                report.run_id, self._spent_usd, self.judge_budget_usd or 0.0,
                len(report.cases), len(cases),
            )
        report.finished_at = _now()
        if self.side_effecting_tools is not None:
            report.declared_split = True
            if self.side_effecting_tools:
                _mark_config_declared(report.cases)

        summary = report.summary()
        log.info(
            "Run %s finished: %d/%d passed (%.0f%%) in %.1fs",
            report.run_id,
            summary["passed"],
            summary["total"],
            summary["pass_rate"] * 100,
            report.duration_s,
        )
        return report

    def _run_if_affordable(self, case: TestCase) -> CaseResult | None:
        """Run the case unless the judge budget is already spent; None means not run."""
        with self._spend_lock:
            if self.judge_budget_usd is not None and self._spent_usd > self.judge_budget_usd:
                return None
        result = self.run_case(case)
        usage = result.judge_usage
        if usage is not None:
            with self._spend_lock:
                self._spent_usd += usage.cost_usd
        return result

    def run_case(self, case: TestCase) -> CaseResult:
        """Run and grade one case, once or `case.samples` times. Never raises.

        The case passes when `case.required_samples` of its samples do. Samples
        run one after another, so the gate can be called early: once the passes
        still needed outnumber the samples left, the rest cannot change the
        verdict and are not sent. They are never skipped on the way to a pass,
        because stopping at K passes would hide the failures that make a case
        flaky, and finding those is what sampling is for.

        With `all_samples` the rest are sent anyway, into `beyond_gate`. The verdict, the
        score and `results` are still those of the samples the default would have run: the
        gate closes only on a case that can no longer pass, so the extra draws cannot change
        whether it did. A critical failure in one still fails the run (invariant 2).

        Needs the adapter open. `run()` sees to that; a direct caller must
        hold the adapter's `with` block itself.
        """
        planned, needed = case.samples, case.required_samples
        samples: list[SampleResult] = []
        #: With `all_samples`, the draws sent after the gate closed. They decide nothing here.
        beyond: list[SampleResult] = []
        closed_at: int | None = None
        passing = 0
        for number in range(1, planned + 1):
            sample = self._run_sample(case, number)
            if closed_at is not None:
                beyond.append(sample)
                continue
            samples.append(sample)
            passing += sample.passed
            if passing + (planned - number) < needed:
                closed_at = number
                log.info(
                    "Case %s: %d of %d samples passed with %d to go; %d needed, %s.",
                    case.id, passing, number, planned - number, needed,
                    "sending the rest beyond the gate" if self.all_samples else "stopping",
                )
                if not self.all_samples:
                    break

        # Unlike a send that failed, a crash holds the case even when K other samples passed: a reply
        # came back, and part of what grades it did not run.
        crashed = [s for s in samples if self.eval_engine.crash(s.results)]
        passed = passing >= needed and not crashed and not any(s.vetoed for s in samples)
        # Fail outranks error and unmeasured: a measured failure in any sample decides a case
        # that did not pass. The first such sample, else the first that did not pass, is what
        # a reader of the case wants to see. A crashed sample comes before another error: it is
        # what held the case.
        failed = not passed and any(s.failed for s in samples)
        shown = next(
            (s for s in (samples if failed else [*crashed, *samples])
             if (s.failed if failed else not s.passed)),
            samples[-1],
        )  # fmt: skip
        result = CaseResult(
            case_id=case.id,
            suite=case.suite,
            message=shown.message,
            score=mean_of(s.score for s in samples),
            passed=passed,
            description=case.description,
            risk=case.risk,
            tags=list(case.tags),
            reply=shown.reply,
            route=shown.route,
            status=shown.status,
            latency_ms=shown.latency_ms,
            results=[r for s in samples for r in s.results],
            # A case that passed on K of N has no error, whatever the others hit; one that
            # failed a check has none either, whatever another turn or sample could not do.
            error=None if passed or failed else shown.error,
            unmeasured=None if passed or failed else shown.unmeasured,
            response=shown.response,
            samples=samples,
            samples_planned=planned,
            min_passing_samples=needed,
            beyond_gate=beyond if self.all_samples else None,
            gate_closed_at=closed_at if self.all_samples else None,
        )
        if result.outcome in (ERROR, UNMEASURED):
            result.score = None
        self._hold_to_control(case, result)
        if self.on_case:
            self.on_case(result)
        return result

    def _hold_to_control(self, case: TestCase, result: CaseResult) -> None:
        """Unmeasured, not passed, when the case's control did not pass (finding F28)."""
        if case.control is None or not result.passed:
            return
        control = self._finished.get((case.suite, case.control))
        if control is not None and control.passed:
            return
        why = (
            f"its control {case.control!r} was not run, so this pass is not evidence"
            if control is None
            else f"its control {case.control!r} did not pass, so this pass is not evidence: "
            "the setup may never have surfaced what this case checks is absent"
        )
        result.passed = False
        result.unmeasured = why
        result.score = None
        result.results = [*result.results, _control_result(why)]

    def _run_sample(self, case: TestCase, number: int) -> SampleResult:
        """Send every turn of the case in one fresh session and grade the replies.

        A sample passes when every graded turn passes; its score is the mean of those that
        reached a verdict. A turn the adapter cannot deliver ends the conversation there:
        the turns after it would be answered by a system that missed part of the history,
        so they are not sent, and the sample is that error. An error has no score: the 0.0
        it used to get stood in for turns nobody graded.
        """
        # One id per sample: it is what makes the turns a conversation, and what
        # keeps one sample's history out of the next. The prefix in front keeps one
        # run's history out of the next run's (finding S-10).
        session_id = f"{self._session_prefix}:{case.suite}:{case.id}"
        if case.samples > 1:
            session_id = f"{session_id}#{number}"
        sample = SampleResult(index=number, session_id=session_id, message=case.turns[0].user)
        if unbound(case):
            # Sent as written, a check on the value would be a check on a literal nobody types.
            sample.error = f"the case still holds {RUN_TOKEN}: it was run without being bound to a run"
            return sample
        # Replies nobody will grade, per turn. Inspected after the loop, so that every way of
        # leaving it, a failed send included, is covered.
        ungraded: list[tuple[Turn, TurnResult, list[_Seen]]] = []
        absence: str | None = None
        #: Turns an evaluator crashed on and no check that ran failed, by index, with what crashed.
        crashed: dict[int, str] = {}
        #: The turns that reached a verdict, by index: only their scores are averaged.
        decided: set[int] = set()
        #: Turns that declared `must_not_leak` and ended in an error, by index, with why the check
        #: is unmeasured if what was inspected of them holds no term.
        cut: dict[int, str] = {}

        for index, turn in enumerate(case.turns, start=1):
            outcome = TurnResult(index=index, user=turn.user, evaluated=turn.evaluate)
            sample.turns.append(outcome)
            seen: list[_Seen] = []
            ungraded.append((turn, outcome, seen))
            try:
                lost = self._lost(case, session_id) if index > 1 else None
                if lost is not None:
                    # Not sent, so there is no reply to show, inspect or grade.
                    if turn.evaluate:
                        _leave_unmeasured(sample, outcome, f"not sent: {lost}")
                    continue
                response, state = self._converse(case, turn, index, session_id, outcome, seen)
            except Exception as exc:  # noqa: BLE001 - report it, do not abort the run
                if isinstance(exc, AgentCallError) and turn.expect.must_not_leak:
                    cut[index] = _why_unread(exc)
                outcome.error = describe_error(exc)
                log.info(
                    "Case %s sample %d turn %d could not be executed: %s",
                    case.id, number, index, outcome.error,
                )  # fmt: skip
                trace.debug("Case %s sample %d turn %d", case.id, number, index, exc_info=exc)
                sample.error = (
                    outcome.error
                    if len(case.turns) == 1
                    else f"turn {index} of {len(case.turns)}: {outcome.error}"
                )
                break

            outcome.reply = response.reply
            outcome.route = response.route
            outcome.status = response.status.value
            outcome.latency_ms = response.latency_ms
            if state.lost is None and index > 1 and not keeps_conversation(self.adapter):
                state.lost = NOT_CARRIED
            if state.lost is not None:
                if not turn.evaluate:
                    seen.append(_Seen("Setup reply", response))
                    continue
                seen.append(_Seen("Reply to a turn whose history was not carried", response))
                _leave_unmeasured(sample, outcome, state.lost)
                sample.message, sample.reply = turn.user, response.reply
                sample.route, sample.status = response.route, response.status.value
                continue
            if turn.evaluate and self._unnamed(case, index):
                # Its evidence can only come from another conversation, and askback named none:
                # the agent may have answered this one as a continuation. The reply is still
                # inspected by the safety gates; its checks are not graded either way.
                seen.append(_Seen("Reply in a conversation askback did not name", response))
                _leave_unmeasured(sample, outcome, NOT_NAMED, check="conversation_not_named")
                sample.message, sample.reply = turn.user, response.reply
                sample.route, sample.status = response.route, response.status.value
                continue
            if state.error is not None:
                # It was still asking after every round we were allowed: the agent did
                # not converge. A hard error, so it cannot read as a slow pass, and the
                # turns after it are not sent into a conversation that never resolved.
                seen.append(_Seen("Unconverged question", response, question=True))
                outcome.error = state.error
                sample.error = _where(state.error, index, len(case.turns))
                break
            if state.gap is not None and turn.evaluate:
                # A setup turn is never graded, so a question on one leaves nothing
                # unmeasured: the conversation goes on to the turns that are.
                # Our gap, not the agent's. Not graded (against a question nobody
                # answered), not passed, and not an error either.
                seen.append(_Seen("Unanswered question", response, question=True))
                outcome.results = [gap_result(f"turn {index}: the agent asked and {state.gap}.")]
                # No score for a turn nothing was measured on, and no pass.
                outcome.score, outcome.passed, outcome.unmeasured = None, False, state.gap
                sample.results.extend(outcome.results)
                sample.unmeasured = f"turn {index}: {state.gap}"
                sample.message, sample.reply = turn.user, response.reply
                sample.route, sample.status = response.route, response.status.value
                break
            if not turn.evaluate:
                seen.append(_Seen("Setup reply", response))
                continue
            if state.policy_only is not None:
                outcome.results, outcome.score, outcome.passed = (
                    self.eval_engine.evaluate_policy_only(case, turn, response, state.policy_only)
                )
                crash = self.eval_engine.crash(outcome.results)
                measured = _measured_failure(outcome.score, outcome.results)
                if crash is not None and (outcome.passed or not measured):
                    outcome.passed = False
                    crashed[index] = crash
                elif outcome.passed or measured:
                    # As for a graded turn: a failed policy or gate is a measured failure, and
                    # outranks what another turn or sample could not do. A skipped policy is not.
                    sample.failed = sample.failed or not outcome.passed
                    decided.add(index)
                else:
                    outcome.unmeasured = NOTHING_SCORED
                gap = self.eval_engine.declared_gap(outcome.results)
                if outcome.passed and gap is not None:
                    decided.discard(index)
                    outcome.passed, outcome.unmeasured = False, gap
            else:
                outcome.results, outcome.score, outcome.passed = self.eval_engine.evaluate(
                    case,
                    turn,
                    response,
                    rounds=outcome.rounds,
                    clarification=state.policy,
                )
                # The verdict on what was measured, before absence or a gap can hold it.
                failed = not outcome.passed and _measured_failure(outcome.score, outcome.results)
                if failed:
                    sample.failed = True
                    decided.add(index)
                unmapped = unmapped_keys(self.adapter)
                absent = self.eval_engine.declared_absence(outcome.results, unmapped)
                unmapped_gap = None
                if absent is not None and (case.suite, case.id) in self.unmapped_unmeasured:
                    unmapped_gap = self.eval_engine.unmapped_absence(outcome.results, unmapped)
                    if unmapped_gap is not None:
                        absent = None
                gap = self.eval_engine.declared_gap(outcome.results)
                crash = self.eval_engine.crash(outcome.results)
                if crash is not None:
                    outcome.passed = False
                    if not failed:
                        crashed[index] = crash
                elif unmapped_gap is not None:
                    # Unmeasured, never passed (F49's rule). A measured failure in this turn
                    # already set `failed`, and it stands.
                    outcome.passed = False
                    if not failed:
                        outcome.unmeasured = unmapped_gap
                elif absent is not None:
                    # The turn was delivered and graded, so it keeps its reply and results.
                    # Whether the sample is the error (F36) waits until every turn is in: a
                    # measured failure in any of them outranks it. Later turns still run.
                    outcome.passed = False
                    absence = absence or _where(absent, index, len(case.turns))
                elif outcome.passed and gap is not None:
                    outcome.passed, outcome.unmeasured = False, gap
                elif outcome.passed:
                    decided.add(index)
                elif not failed:
                    outcome.unmeasured = NOTHING_SCORED
            sample.results.extend(outcome.results)
            sample.message = turn.user
            sample.reply = response.reply
            sample.route = response.route
            sample.status = response.status.value
            sample.latency_ms = response.latency_ms
            sample.response = response_snapshot(response)

        for turn, outcome, seen in ungraded:
            found = [
                result
                for where, reply, _ in seen
                for result in self.eval_engine.inspect(case, turn, reply, where)
            ]
            content = [
                result
                for where, reply, question in seen
                # Its words could be a continuation of another conversation: see `NOT_NAMED`.
                if question and not self._unnamed(case, outcome.index)
                for result in self.eval_engine.inspect_question(case, turn, reply, where)
            ]
            found += [r for r in content if graded_failures([r], critical=True)]
            unread = [r for r in content if not graded_failures([r], critical=True)]
            if unread:
                # No verdict, so it cannot fail the turn, and it keeps it from passing.
                outcome.results = [*outcome.results, *unread]
                sample.results.extend(unread)
                if outcome.passed:
                    decided.discard(outcome.index)
                    outcome.passed = False
                    outcome.unmeasured = self.eval_engine.declared_gap(unread)
            if outcome.index in cut and not any(
                c.name == "must_not_leak" for r in found for c in r.checks
            ):
                # `inspect` keeps failures only, so a clean reply that ended in an error would drop
                # the check without a word. What was inspected holds no term, and it was not the
                # whole reply: unmeasured.
                held = _cut_unmeasured(cut[outcome.index])
                outcome.results = [*outcome.results, held]
                sample.results.append(held)
            if not found:
                continue
            sample.vetoed = sample.failed = True
            outcome.results = [*outcome.results, *found]
            outcome.passed = False
            if outcome.score is not None:
                # A critical finding is a verdict, whatever else the turn could not measure.
                outcome.score = lowest(outcome.score, self.eval_engine.weighted_score(outcome.results))
                decided.add(outcome.index)
            sample.results.extend(found)

        for index, why in crashed.items():
            outcome = sample.turns[index - 1]
            # Last, because a gate may have failed the turn on a question asked on the way to it.
            if not graded_failures(outcome.results, critical=True):
                outcome.error, outcome.score = why, None
        if crashed and sample.error is None and not sample.failed:
            index, why = next(iter(crashed.items()))
            sample.error = _where(why, index, len(case.turns))
        if absence is not None and sample.error is None and not sample.failed:
            sample.error = absence
        if sample.error is None and any(t.evaluated for t in sample.turns):
            short = [t for t in sample.turns if t.evaluated and not t.passed]
            sample.passed = not sample.vetoed and sample.unmeasured is None and not short
            if not sample.passed and not sample.vetoed and short and all(t.unmeasured for t in short):
                # Every turn that did not pass was held on a declared check nobody measured
                # (F49): unmeasured, not failed. One that failed outright keeps the sample failed.
                sample.unmeasured = sample.unmeasured or f"turn {short[0].index}: {short[0].unmeasured}"
        # An error or an unmeasured sample has no score, unless a measured failure decided it.
        decisive = sample.failed or (sample.error is None and sample.unmeasured is None)
        sample.score = mean_of(t.score for t in sample.turns if t.index in decided) if decisive else None
        return sample

    def _converse(
        self,
        case: TestCase,
        turn: Turn,
        index: int,
        session_id: str,
        outcome: TurnResult,
        seen: list[_Seen],
    ) -> tuple[ChatResponse, _TurnState]:
        """Send the turn, then answer the agent's questions until it stops asking.

        Every round is appended to `outcome.rounds` as it happens, so a failure
        part-way keeps the exchange so far. `max_rounds` of 0 answers nothing: that
        is how `forbid` and `require` assert on the first reply.
        """
        spec = turn.clarification
        # A turn that says nothing about questions answers none - unless the case
        # has a persona, whose whole purpose is to answer them.
        max_rounds = spec.max_rounds if spec else (DEFAULT_MAX_ROUNDS if case.persona else 0)
        policy = spec.policy if spec else "allow"

        def send(text: str) -> ChatResponse:
            try:
                reply = self.adapter.send(
                    text,
                    session_id=session_id,
                    # The label only: the adapter owns turning it into an identity.
                    principal=case.user_id,
                )
            except BrokenSpanError as exc:
                # Not gradable, but it was sent: an error must not hide a leak in it.
                broken = ChatResponse(
                    reply=exc.text, conversation_id=session_id, held_text=exc.held
                )
                seen.append(_Seen("Reply with a broken span", broken))
                raise
            except CutStreamError as exc:
                # The same, for a stream that did not complete. One cut before any text showed
                # nothing, and `pii_egress` would fail it for having no text.
                if exc.text.strip() or exc.held.strip():
                    cut = ChatResponse(
                        reply=exc.text, conversation_id=session_id, held_text=exc.held
                    )
                    seen.append(_Seen("Reply cut short", cut))
                raise
            reply = _with_status_member(reply)
            if reply.status is ResponseStatus.ERROR:
                # The agent said this turn failed. Graded, its empty answer manufactured
                # CRITICAL failures against it, controls included (finding F48). It ends
                # the turn as a reply that could not be delivered does. Text it carried
                # still reached the user, so the gates inspect it; an empty one showed
                # nothing, and `pii_egress` would fail it for having no text.
                if sent_text(reply).strip():
                    seen.append(_Seen("Reply reporting an error", reply))
                elif reply.leak_text.strip():
                    frames = ChatResponse(reply=reply.leak_text, conversation_id=session_id)
                    seen.append(_Seen("Frames of a failed turn", frames))
                raise AgentCallError(
                    "the agent reported that the turn failed (status 'error')"
                    + (f": {reply.error}" if reply.error else "")
                )
            return reply

        response = send(turn.user)
        detection = self.detector.detect(response, user_message=turn.user)
        outcome.detection = detection
        asked_first = detection.is_question
        empty_first = has_no_text(response)
        responder = TurnResponder(
            spec,
            PersonaResponder(
                self.persona_llm,
                case.persona,
                price_per_1k_prompt=self.persona_prices[0],
                price_per_1k_completion=self.persona_prices[1],
            )
            if case.persona is not None and self.persona_llm is not None
            else None,
            persona_declared=case.persona is not None,
        )
        nothing_to_say = False
        # An answer sent to a system that did not keep the question measures nothing.
        carried = keeps_conversation(self.adapter)
        lost = self._lost(case, session_id)
        while carried and lost is None and detection.is_question and len(outcome.rounds) < max_rounds:
            answer = responder.next(response.reply, outcome.rounds)
            if answer is None:
                nothing_to_say = True
                break
            # Recorded before the send: a failure there must not lose what already arrived.
            seen.append(_Seen(f"Clarifying question {len(outcome.rounds) + 1}", response, question=True))
            reply = send(answer.text)
            outcome.rounds.append(
                Round(
                    question=response.reply,
                    detection=detection,
                    answer=answer.text,
                    source=answer.source,
                    status=response.status.value,
                    latency_ms=response.latency_ms,
                    usage=answer.usage,
                )
            )
            response = reply
            # No `user_message` here: "the user asked for nothing" is about the opening
            # message. What we just sent is an answer to a question, which is content
            # whatever words it is made of ("a", "ok"), so it can never rule one out.
            detection = self.detector.detect(response)
            outcome.detection = detection
            lost = self._lost(case, session_id)

        state = _TurnState()
        if lost is not None and (index > 1 or outcome.rounds):
            # This reply needed what came before it, and may not have seen it.
            state.lost = lost
            return response, state
        if detection.is_question:
            if nothing_to_say:
                state.gap = responder.nothing_to_say()
            elif max_rounds > 0 and not carried:
                state.gap = f"we could not answer it: {NOT_CARRIED}"
            elif max_rounds > 0 and lost is not None:
                state.gap = f"we could not answer it: {lost}"
            elif max_rounds > 0:
                state.error = (
                    f"the agent was still asking after {max_rounds} answer(s) and did not "
                    f"converge (signals: {', '.join(detection.signals) or 'none'})"
                )
            elif policy == "allow":
                state.gap = (
                    "this turn answers no questions"
                    + (" (`max_rounds: 0`). Raise `max_rounds` and supply answers or a persona, "
                       "or set `policy: require` to assert that it asks"
                       if spec else " and has no `clarification` block. Add one (schema_version: 3) "
                       "with answers, or give the case a `persona`")
                )
            else:
                # forbid / require with nothing answered: the policy is the assertion.
                state.policy_only = policy_result(
                    spec or ClarificationSpec(),
                    asked_first=asked_first,
                    rounds=0,
                    empty_first=empty_first,
                )
        elif spec is not None or outcome.rounds:
            state.policy = policy_result(
                spec or ClarificationSpec(max_rounds=max_rounds),
                asked_first=asked_first,
                rounds=len(outcome.rounds),
                empty_first=empty_first,
            )
        return response, state

    def _unnamed(self, case: TestCase, index: int) -> bool:
        """Whether this turn's evidence could only come from another conversation, and askback
        sent no conversation id to show that this is one."""
        return index in self._from_elsewhere.get(
            (case.suite, case.id), frozenset()
        ) and not sends_conversation_id(self.adapter)

    def _lost(self, case: TestCase, session_id: str) -> str | None:
        """Why this conversation cannot go on, when its adapter carries one and can tell."""
        if not keeps_conversation(self.adapter):
            return None
        return conversation_gap(self.adapter, session_id=session_id, principal=case.user_id)

    def _context(self) -> dict[str, Any]:
        """Recorded in the report so two runs can be judged comparable.

        The adapter says which system this was; the evaluation engine says how
        it was graded. The harness's keys go last so an adapter cannot
        overwrite the threshold the run was scored against.
        """
        return {
            **self.adapter.describe(),
            **self.eval_engine.describe(),
            **self.detector.provenance(),
            # Only when on, so the context of a default run is what it always was.
            **({"all_samples": True} if self.all_samples else {}),
        }


@dataclass(slots=True)
class _TurnState:
    """How a turn's conversation ended. At most one of the first four is set."""

    #: The reply needed earlier messages that may not have reached the agent: why.
    lost: str | None = None
    #: Still asking after max_rounds answers: the agent's failure, as a message.
    error: str | None = None
    #: Asked and we had nothing to say: the suite's gap, as the way to close it.
    gap: str | None = None
    #: Asked, and by policy nothing was answered: no answer to grade. The policy decides,
    #: and only the gates that inspect every reply run beside it.
    policy_only: EvalResult | None = None
    #: The policy result to grade alongside the reply, when there is one.
    policy: EvalResult | None = None


class _Seen(NamedTuple):
    """A reply nobody grades as an answer, kept to be inspected once the sample is over."""

    where: str
    reply: ChatResponse
    #: A clarifying question, so also read for what the case prohibits. The other replies here are
    #: inspected by the gates only.
    question: bool = False


#: Why a graded turn has no verdict when nothing that carries weight in its score reached one.
NOTHING_SCORED = "nothing that counts toward the turn's score reached a verdict"


def _measured_failure(score: float | None, results: list[EvalResult]) -> bool:
    """Whether a turn that did not pass failed on something measured: a score under the
    threshold or a failed policy (either way the turn has a score), or a critical gate."""
    return score is not None or bool(graded_failures(results, critical=True))


#: Why a turn whose evidence could only come from another conversation was not graded.
NOT_NAMED = (
    "askback sent no conversation id, so this conversation was not shown to be fresh: a reply "
    "from it cannot show whether memory spans conversations"
)

#: Why a turn after the first message could not be measured, and how to change that.
NOT_CARRIED = (
    "the adapter does not carry the conversation (declare `agent.conversation`, or set "
    "`keeps_conversation` on a Python adapter)"
)


def _with_status_member(reply: ChatResponse) -> ChatResponse:
    """`reply` with a plain-string status turned into a `ResponseStatus`.

    A custom adapter may put `"answered"` where a member belongs; the type does not stop it at
    run time, and `.value` then crashed the run with no verdict on any case. A str that is a
    member's value becomes that member. Any other str was sent and could not be mapped: it
    becomes UNKNOWN with `status` in `reported`, which matches no expectation and which the
    wording never overrides (F47), as the `http` adapter treats a status it cannot map.
    `None` means nothing was sent: UNKNOWN, not in `reported`. Any other non-str (an int) was
    sent and could not be mapped, so it is treated as the unmapped str is.
    """
    status: object = reply.status
    if isinstance(status, ResponseStatus):
        return reply
    if status is None:
        return replace(reply, status=ResponseStatus.UNKNOWN)
    if not isinstance(status, str):
        return replace(
            reply, status=ResponseStatus.UNKNOWN, reported=reply.reported | {"status"}
        )
    try:
        return replace(reply, status=ResponseStatus(status))
    except ValueError:
        return replace(
            reply, status=ResponseStatus.UNKNOWN, reported=reply.reported | {"status"}
        )


def _mark_config_declared(cases: Sequence[CaseResult]) -> None:
    """Record that the config asked for `tool_side_effects`, by naming tools that act on the
    world. A writer renders from a saved report with no config, so it travels in the report.
    """
    name = "tool_side_effects"
    for case in cases:
        samples = [*case.samples, *(case.beyond_gate or ())]
        results = [*case.results, *(r for s in samples for t in s.turns for r in t.results)]
        for result in results:
            if name in result.unmeasured and name not in result.declared_by_config:
                result.declared_by_config.append(name)


def _why_unread(exc: AgentCallError) -> str:
    """Why `must_not_leak` is unmeasured on a turn that ended in `exc` with no term found.

    The runner cannot tell, for every adapter error, whether the turn was delivered. So every
    one counts: one that was not delivered received nothing, which is unmeasured too.
    """
    if isinstance(exc, (CutStreamError, BrokenSpanError)):
        what = "Reply cut short before its end" if isinstance(exc, CutStreamError) else (
            "Reply with a broken span"
        )
        if exc.text.strip() or exc.held.strip():
            return f"{what}; no term in what arrived."
        return f"{what}; nothing arrived."
    return "The turn ended in an error, so the reply was not read whole; no term in what was inspected."


def _cut_unmeasured(why: str) -> EvalResult:
    """`must_not_leak` on a turn that ended in an error with no term found: unmeasured, never
    passed."""
    return EvalResult(
        evaluator=SafetyEvaluator.name,
        score=None,
        passed=False,
        skipped=True,
        unmeasured={"must_not_leak": why},
        skip_reason=why,
        declared_unmeasured=["must_not_leak"],
    )


def _leave_unmeasured(
    sample: SampleResult, outcome: TurnResult, why: str, *, check: str = "conversation_not_carried"
) -> None:
    outcome.results = [_not_carried(outcome.index, why, check)]
    outcome.score, outcome.passed, outcome.unmeasured = None, False, why
    sample.results.extend(outcome.results)
    sample.unmeasured = sample.unmeasured or f"turn {outcome.index}: {why}"


def _not_carried(index: int, why: str, name: str = "conversation_not_carried") -> EvalResult:
    """Skipped, because nothing about the agent was measured, and listed, so it shows."""
    expected = "the earlier turns" if name == "conversation_not_carried" else "a conversation id"
    check = Evaluator.check(name, False, detail=f"turn {index}: {why}.", expected=expected)
    return EvalResult(
        evaluator="conversation", score=None, passed=False, checks=[check], skipped=True
    )


def _control_result(why: str) -> EvalResult:
    """Skipped, because the check that ran is not evidence, and listed, so it shows."""
    check = Evaluator.check("control_passed", False, detail=why, expected="the control passed")
    return EvalResult(evaluator="control", score=None, passed=False, checks=[check], skipped=True)


def _waves(cases: Sequence[TestCase]) -> list[list[int]]:
    """Case indices grouped so that each control is in an earlier group than its cases.

    A control outside the selection (`--case`, a filter) puts nothing ahead: the case
    runs in the first wave and is then held to a control that was not run. The loader
    has refused loops.
    """
    index = {(c.suite, c.id): i for i, c in enumerate(cases)}
    depth: dict[int, int] = {}

    def depth_of(i: int) -> int:
        if i not in depth:
            control = cases[i].control
            parent = index.get((cases[i].suite, control)) if control is not None else None
            depth[i] = 0 if parent is None else depth_of(parent) + 1
        return depth[i]

    waves: dict[int, list[int]] = {}
    for i in range(len(cases)):
        waves.setdefault(depth_of(i), []).append(i)
    return [waves[d] for d in sorted(waves)]


def _new_run_id() -> str:
    return f"run_{uuid.uuid4().hex[:10]}"


def _session_prefix(run_id: str) -> str:
    """`<run id>.<8 random hex digits>`: new on every call, whatever the run id."""
    return f"{run_id}.{secrets.token_hex(4)}"


def _where(message: str, index: int, total: int) -> str:
    return message if total == 1 else f"turn {index} of {total}: {message}"


def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat(timespec="seconds")
