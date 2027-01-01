"""Command line interface.

    askback init URL                ask an agent a few questions and write a config to check
    askback scan URL                guess how to read an agent and run the smoke suite on it
    askback generate CORPUS         draft cases from documents, for a person to review
    askback eval                    run the test suites and write reports
    askback calibrate               measure the judge's agreement with human labels
    askback baseline save           promote the latest run to the baseline

and, for the HR example simulator in a source checkout (they need --config):

    askback --config examples/hr/config.yaml info
    askback --config examples/hr/config.yaml ask "question"
    askback --config examples/hr/config.yaml chat
    askback --config examples/hr/config.yaml serve

`eval` exits 1 when the run fails any of its gates - global pass rate, critical
severity, or a per-suite floor - so it works as a CI gate. Exit 2 is a regression
against the baseline. Exit 3 means the run could not be judged (bad config, a floor
on a suite that did not run, a floor or pass rate missed with no failed case, an exhausted
judge budget), which is an operator problem, not a failing agent. So is a command line
that does not parse, and an `eval` that is interrupted or ended by a `sys.exit` call:
they exit 3 too.
Built on argparse to keep the core dependency-free.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shlex
import sys
import threading
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn
from urllib.parse import urlsplit

from . import __version__
from .adapters.factory import adapter_name, unconfirmed
from .core.config import (
    AppConfig,
    max_degraded,
    min_kappa,
    parse_mapping,
    refuse_askback_home,
    resolve_path,
)
from .core.contracts import ChatRequest
from .core.errors import AskbackError, DatasetError
from .core.hints import EVAL, SCAN, Settings, hint_for, most_timed_out
from .core.logging import get_logger, setup_logging, show_tracebacks
from .core.paths import describe_error
from .evaluation.base import READ_LABEL
from .evaluation.calibration import (
    CalibrationReport,
    calibrate,
    calibration_verdict,
    load_calibration,
)
from .evaluation.gates import (
    CRITICAL_SEVERITY,
    EXIT_ERROR,
    EXIT_FAILED,
    EXIT_OK,
    EXIT_REGRESSION,
    GateVerdict,
    RunVerdict,
    shown_unconfirmed,
)
from .evaluation.llm_judge import DEFAULT_PASS_THRESHOLD, build_judge
from .evaluation.regression import CaseDelta, SuiteDelta, save_baseline
from .evaluation.results import (
    CaseResult,
    RunReport,
    is_split,
    not_run_lines,
    shown,
    shown_mean,
    shown_not_passed,
)
from .harness import Decision, RunPlan, evaluate, gate
from .init.infer import Inference, Reply, infer
from .init.probe import (
    HTTP_MAX,
    QUESTIONS,
    check_url,
    parse_fields,
    parse_headers,
    probe_http,
    probe_socketio,
    resolve,
    socketio_max,
)
from .init.readiness import CAN_RUN, CANNOT, IF_UNCOMMENTED, NOT_TRIED, Row, nothing_runs, readiness
from .init.write import Request, cannot_run_yet, http_config, one_line, socketio_config
from .reporting import FORMATS, MODES, locate_cases, resolve_mode, write_reports
from .reporting.gate_reasons import READ_FROM_TEXT, sentence
from .smoke import SUITE as SMOKE
from .smoke import SUITE_FILE as SMOKE_FILE
from .smoke import UNCLEAR_READ, most_messages, reasons
from .smoke import reason as smoke_reason

if TYPE_CHECKING:
    from askback_sim.engine import ConversationEngine

log = get_logger(__name__)

#: Re-exported from the gate module, which owns them: the exit code is part of
#: the verdict, not of the terminal.
__all__ = ["EXIT_ERROR", "EXIT_FAILED", "EXIT_OK", "EXIT_REGRESSION", "build_parser", "main"]


# --------------------------------------------------------------------------- #
# The simulator: optional, and imported only by the commands that run it
# --------------------------------------------------------------------------- #


def _simulator_missing(exc: ModuleNotFoundError) -> AskbackError:
    """Turn "the simulator is not installed" into an operator error that says so.

    Only when it is the simulator package that is missing. Any other missing
    module - a third-party dependency, or one of our own - is a different
    problem and is re-raised untouched, not reported as a missing extra.
    """
    if (exc.name or "").split(".")[0] != "askback_sim":
        raise exc
    return AskbackError(
        f"this command runs the example simulator, which is not part of the installed package "
        f"({exc.name} not found). Run it from a source checkout: pip install -e . "
        "and pass --config examples/hr/config.yaml"
    )


def _require_simulator_config(config: AppConfig | str | Path | None) -> None:
    """The simulator needs its own config. With none given there is nothing to run, and no
    default: it used to be the HR simulator, and a bare command must not silently run that."""
    if config is None and AppConfig.is_builtin(None):
        raise AskbackError(
            "this command drives the example HR simulator and needs its config: "
            "pass --config examples/hr/config.yaml (from a source checkout). "
            "`askback eval` with no --config grades the built-in demo agent instead."
        )


def _load_simulator(config: AppConfig | str | Path | None) -> ConversationEngine:
    """Build the simulator's engine, importing it here and nowhere at module level."""
    _require_simulator_config(config)
    try:
        from askback_sim.engine import ConversationEngine
    except ModuleNotFoundError as exc:
        raise _simulator_missing(exc) from exc
    return ConversationEngine.from_config(config)


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #


def cmd_info(args: argparse.Namespace) -> int:
    engine = _load_simulator(args.config)
    print(json.dumps(engine.describe(), indent=2))
    return EXIT_OK


def cmd_ask(args: argparse.Namespace) -> int:
    engine = _load_simulator(args.config)
    response = engine.chat(
        ChatRequest(message=args.question, user_id=args.user, tenant_id=args.tenant)
    )
    if args.json:
        print(json.dumps(response.to_dict(), indent=2, default=str))
        return EXIT_OK

    print(f"\n{response.reply}\n")
    print(
        f"  route={response.route}  status={response.status.value}  "
        f"intent={response.intent.name} ({response.intent.confidence:.2f})  "
        f"{response.latency_ms:.0f}ms"
    )
    if response.citations:
        print(f"  sources: {', '.join(c.doc_id for c in response.citations)}")
    return EXIT_OK


def cmd_chat(args: argparse.Namespace) -> int:
    engine = _load_simulator(args.config)
    info = engine.describe()
    print(f"simulator ready  |  llm={info['llm']}  retriever={info['retriever']}")
    print("Type your question. Commands: /reset to clear history, /quit to exit.\n")

    request = ChatRequest(message="", user_id=args.user, tenant_id=args.tenant)
    while True:
        try:
            message = input("you > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return EXIT_OK

        if not message:
            continue
        if message in {"/quit", "/exit"}:
            return EXIT_OK
        if message == "/reset":
            engine.reset(request.conversation_id)
            print("bot > history cleared.\n")
            continue

        request.message = message
        response = engine.chat(request)
        print(f"bot > {response.reply}")
        print(
            f"       [{response.route} | {response.status.value} | "
            f"{response.latency_ms:.0f}ms"
            + (f" | {', '.join(c.doc_id for c in response.citations)}" if response.citations else "")
            + "]\n"
        )


def cmd_eval(args: argparse.Namespace) -> int:
    # Checked before anything runs: a misspelt format must not look like a
    # successful run whose report went missing.
    formats = [f.strip() for f in args.format.split(",") if f.strip()]
    if not formats:
        print(
            f"error: --format names no report format; expected one of {', '.join(FORMATS)}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    unknown = [f for f in formats if f not in FORMATS]
    if unknown:
        print(
            f"error: unknown report format {', '.join(repr(f) for f in unknown)}; "
            f"expected one of {', '.join(FORMATS)}",
            file=sys.stderr,
        )
        return EXIT_ERROR
    config = AppConfig.load(args.config)
    settings = config.evaluation
    show_tracebacks(args.verbose)
    if AppConfig.is_builtin(args.config):
        from .demo import NOTICE

        print(f"{NOTICE}\n")

    # Read before anything runs: a mode that will be refused must not be found after the
    # judge was paid.
    redaction = resolve_mode(settings, args.redaction)
    # The factory never imports the simulator, so the one adapter that needs its engine
    # gets it from here. An HTTP run loads no simulator at all.
    engine = _load_simulator(config) if adapter_name(config) == "in_process" else None
    plans: list[RunPlan] = []
    sent = _credentials_sent(config)

    def started(plan: RunPlan) -> None:
        plans.append(plan)
        print(f"Agent: {_agent_label(config)}  (config: {_config_label(args.config)})")
        for file in plan.suite_files:
            print(f"Suite file: {file}")
        _print_plan(plan)

    report = evaluate(
        config,
        dataset=args.dataset,
        suites=args.suite,
        tags=args.tag,
        case_ids=args.case,
        engine=engine,
        workers=args.workers,
        on_start=started,
        # `started` has run by the first case, so the plan names the workers the hint quotes.
        on_case=(lambda case: _progress(case, hints=EVAL(plans[0].workers, sent)))
        if not args.quiet
        else None,
        # Only ever turns it on: without the flag the config decides, and its default is off.
        all_samples=True if args.all_samples else None,
    )

    # Only SARIF points at suite files; the same files `evaluate` loaded.
    locations = (
        {k: v for file in plans[0].suite_files for k, v in locate_cases(file).items()}
        if "sarif" in formats
        else None
    )

    # Decided before anything is shown: JUnit and SARIF carry the gates, and what is said
    # beside a pass rate that rests on guesses follows the exit code. Shown and written
    # whatever happens in there: a gate that raises must not cost the run its report, and
    # those files then say they have no verdict.
    decision = None
    try:
        decision = gate(
            report,
            config,
            compare_baseline=args.compare_baseline,
            baseline=args.baseline if args.compare_baseline else None,
            redaction=redaction,
            fail_on_unmeasured=args.fail_on_unmeasured,
        )
    finally:
        # An incomplete run has no pass rate worth printing: the cases that ran are
        # not a sample of the suite. The verdict below says why it stopped.
        if report.incomplete is None:
            _print_summary(
                report,
                decision.verdicts if decision is not None else None,
                hints=EVAL(plans[0].workers, sent) if plans else None,
            )
        written = write_reports(
            report,
            _given_or_configured(args.reports_dir, settings.get("reports_dir", "reports"), config),
            formats=formats,
            stem=args.name,
            redaction=redaction,
            gates=decision.verdicts if decision is not None else None,
            locations=locations,
        )
        for fmt, path in written.items():
            print(f"  {fmt:<5} {path}")
        if redaction == "full":
            print("  redaction 'full': these files hold complete replies and source passages. Keep them local.")

    _print_verdict(decision.gates)
    if args.compare_baseline and report.incomplete is None:
        _print_regression(decision, shown_unconfirmed(report.unconfirmed, decision.verdicts))

    return decision.exit_code


def cmd_generate(args: argparse.Namespace) -> int:
    """Draft a suite from a corpus. It loads only after a person has reviewed every case."""
    from .generate import attributive_skips, generate, read_corpus, to_suite, unprobed

    path = Path(args.output)
    if not path.parent.is_dir():
        raise AskbackError(f"there is no directory {path.parent}")
    if path.exists() and not args.force:
        raise AskbackError(
            f"{path} already exists. Pass --force to replace it, or --output FILE to write elsewhere."
        )
    if args.per_document < 0 or args.no_answer < 0:
        raise AskbackError("--per-document and --no-answer cannot be negative")
    docs = read_corpus(args.corpus)
    cases = generate(docs, per_document=args.per_document, no_answer=args.no_answer)
    if not cases:
        raise AskbackError(f"{args.corpus}: no document states a figure to draft a case from")
    path.write_text(to_suite(cases, source=Path(args.corpus).as_posix()), encoding="utf-8")
    facts = sum("fact" in case["tags"] for case in cases)
    print(
        f"Drafted {facts} fact and {len(cases) - facts} no-answer case(s) from {len(docs)} "
        f"document(s) into {path}.\nNone of them loads yet: read each against its source, "
        "correct it, and sign it with `reviewed_by: <your name>`."
    )
    no_noun = unprobed(docs)
    if no_noun and len(cases) - facts < args.no_answer:
        print(
            f"{len(no_noun)} document(s) state a figure but gave no no-answer case, because no "
            f"word of the sentence is one the corpus puts after a determiner: {', '.join(no_noun)}."
        )
    skipped = attributive_skips(docs)
    if skipped:
        print(
            f"Skipped {len(skipped)} figure(s) that modify a noun phrase of more than two words, "
            f"which no question is drafted from: {', '.join(f'{d} {s!r}' for d, s in skipped)}."
        )
    return EXIT_OK


#: What `init` and `scan` give each message when no --timeout was given.
PROBE_SECONDS = 60.0


def _probe_seconds(args: argparse.Namespace) -> float:
    """`args.timeout` stays None when it was not given: `init` writes only a limit a person chose."""
    return PROBE_SECONDS if args.timeout is None else float(args.timeout)


def cmd_init(args: argparse.Namespace) -> int:
    """Ask the agent a few questions and write a config with every guess marked.

    Exit 0 means only that the config reads the replies that were recorded. Anything else is
    exit 3: no config was written, or a person has to fill in the one that was.
    """
    # Everything that can be refused is refused before anything is sent.
    refuse_askback_home()  # the config written below is loaded again at the end
    host = check_url(args.url, socketio=args.socketio)
    # Guessing event names can reach a real agent dozens of times, so a person has to ask for it.
    if args.socketio and not args.event and not args.guess_events:
        raise AskbackError(
            "with --socketio, name the event with --event "
            f"(at most {socketio_max('named')} messages) or pass --guess-events "
            f"to try up to {socketio_max(None)}"
        )
    headers, fields = parse_headers(args.header), parse_fields(args.field)
    for value, where in ((args.url, "the URL"), (headers, "--header"), (fields, "--field")):
        resolve(value, where)
    if args.socketio and "${" in json.dumps(fields):
        raise AskbackError("--field cannot hold an environment variable with --socketio")
    if _probe_seconds(args) <= 0 or args.quiet_after <= 0:
        raise AskbackError("--timeout and --quiet-after must be more than 0")
    _require_library(socketio=args.socketio)
    path = Path(args.output)
    if not path.parent.is_dir():
        raise AskbackError(f"there is no directory {path.parent}")
    if path.exists() and not args.force:
        raise AskbackError(
            f"{path} already exists. Pass --force to replace it, or --output FILE to write elsewhere."
        )

    most = socketio_max(args.event) if args.socketio else HTTP_MAX
    print(
        f"This sends at most {most} real messages to {host}. The agent may act on them or charge "
        "for them.",
        flush=True,
    )
    found = Inference()
    replies = []
    if args.socketio:
        question = args.message or QUESTIONS[0]
        result = probe_socketio(
            args.url, question=question, namespace=args.namespace, event=args.event,
            headers=headers, fields=fields, timeout=_probe_seconds(args), quiet_after=args.quiet_after,
        )  # fmt: skip
        sent, problem, notes, next_step = result["sent"], result["problem"], [], ""
        text = "" if problem else socketio_config(args.url, question, result, headers, args.timeout)
    else:
        draft = _draft_http(args, headers, fields)
        sent, problem, text = draft.sent, draft.problem, draft.text
        notes, replies, found = draft.notes, draft.replies, draft.found
        next_step = draft.next_step

    print(f"Sent {sent}.")
    if problem:
        print(f"Could not write a config: {one_line(problem)}.\n{_next_line(next_step)}Nothing was written.")
        return EXIT_ERROR
    # "x" refuses a file that appeared while the agent was answering.
    with path.open("w" if args.force else "x", encoding="utf-8") as file:
        file.write(text)
    print(f"Wrote {path}.")
    for note in notes:
        print(f"  {note}")

    config = AppConfig.load(path)
    agent = config.section("agent")
    not_yet = cannot_run_yet(config, replies)
    _print_guesses(config, found)
    if not_yet:
        print(f"This config cannot run yet: {not_yet}")
    _print_readiness(readiness(agent, found, replies) if replies else nothing_runs())
    print(
        f"\nPlain `askback eval` does not load {path}: it grades the built-in demo. "
        "Check the config, then run:\n"
        f"  askback --config {shlex.quote(str(path))} eval --suite {SMOKE}"
    )
    return EXIT_ERROR if not_yet else EXIT_OK


@dataclass(frozen=True, slots=True)
class _Draft:
    """What probing an HTTP agent gave: a config as text, or the problem that left none."""

    sent: int
    problem: str
    notes: list[str]
    replies: list[Reply]
    found: Inference
    text: str
    #: What to change, when the problem has a known remedy; see `Probed.next_step`.
    next_step: str = ""


def _next_line(step: str) -> str:
    return f"Next: {step}\n" if step else ""


def _draft_http(
    args: argparse.Namespace,
    headers: Mapping[str, str],
    fields: Mapping[str, Any],
    *,
    turn_on: Collection[str] = (),
) -> _Draft:
    """Probe, infer and write the config text. `init` saves it; `scan` runs it and drops it.

    `turn_on` names optional guesses to use. They become live guesses, so the writer lists them
    under `agent.unconfirmed` with the others.
    """
    probed = probe_http(
        args.url, questions=[args.message] if args.message else QUESTIONS,
        headers=headers, fields=fields, timeout=_probe_seconds(args),
    )  # fmt: skip
    problem, found, text = probed.problem, Inference(), ""
    if not problem:
        found = infer(probed.replies, follow_up=probed.follow_up, planted=probed.planted)
        guesses = tuple(replace(g, live=g.live or g.setting in turn_on) for g in found.guesses)
        found = replace(found, guesses=guesses)
        if found.transport is None:
            problem = "; ".join(gap.why for gap in found.gaps)
    if not problem:
        request = Request(
            args.url, probed.template or {}, probed.evidence, tuple(fields), headers, args.timeout
        )
        text = http_config(request, found)
    return _Draft(
        probed.sent, problem, probed.notes, probed.replies, found, text, probed.next_step
    )


#: Printed before anything is sent and again under the result, so neither is read without it.
SCAN_NOTICE = (
    "A scan finds smoke, not truth. It asks a few general questions and reads the replies through "
    "settings it guessed. It can show that something looks wrong. It cannot show that the agent is "
    "right, safe or ready."
)
_SCAN_NEXT = (
    "Scan keeps no config. To check these guesses, run `askback init <url>`, which writes them to "
    "a file."
)


def cmd_scan(args: argparse.Namespace) -> int:
    """Probe an agent and run the bundled smoke suite on what was guessed. Writes nothing.

    Never exit 0: every scan rests on guesses nobody has checked.
    """
    # Everything that can be refused is refused before anything is sent.
    if args.config:
        raise AskbackError("scan makes its own config from the URL, so it takes no --config")
    if urlsplit(args.url).scheme in ("ws", "wss"):
        raise AskbackError("scan reads HTTP agents only. For Socket.IO use `askback init --socketio`")
    host = check_url(args.url, socketio=False)
    headers, fields = parse_headers(args.header), parse_fields(args.field)
    for value, where in ((args.url, "the URL"), (headers, "--header"), (fields, "--field")):
        resolve(value, where)
    if _probe_seconds(args) <= 0:
        raise AskbackError("--timeout must be more than 0")
    _require_library(socketio=False)
    show_tracebacks(args.verbose)
    smoke_most = most_messages()

    print(f"{SCAN_NOTICE}\n")
    if os.environ.get("ASKBACK_CONFIG"):
        print("ASKBACK_CONFIG is set, and a scan does not read it.")
    print(
        f"This sends at most {HTTP_MAX + smoke_most} real messages to {host}: {HTTP_MAX} to learn its "
        f"API, then {smoke_most} from the smoke suite. The agent may act on them or charge for them.",
        flush=True,
    )
    # Status is the one optional guess used: without it the suite's honesty cases reach no verdict.
    # The others stay off, because a field read wrongly could only add false findings.
    draft = _draft_http(args, headers, fields, turn_on=("response_mapping.status",))
    print(f"Sent {draft.sent} to learn its API.")
    if draft.problem:
        print(
            f"Could not scan: {one_line(draft.problem)}.\n{_next_line(draft.next_step)}"
            "The smoke suite was not sent."
        )
        return EXIT_ERROR
    for note in draft.notes:
        print(f"  {note}")

    data = parse_mapping(draft.text)
    # One attempt each: a retry would break the maximum printed above.
    data["agent"] = {**data["agent"], "max_attempts": 1, "timeout_s": _probe_seconds(args)}
    config = AppConfig.from_mapping(data)
    print(f"Guessed, and not checked: {', '.join(unconfirmed(config))}.")
    _print_gaps(draft.found)
    not_yet = cannot_run_yet(config, draft.replies)
    if not_yet:
        print(f"Could not scan: {not_yet}.\nThe smoke suite was not sent. {_SCAN_NEXT}")
        return EXIT_ERROR

    why = reasons()
    shown = replace(SCAN, credentials_sent=bool(headers))
    report = evaluate(
        config,
        # The bundled file by name: a suite of the user's own called smoke could send more.
        dataset=SMOKE_FILE,
        suites=[SMOKE],
        workers=1,
        on_start=_print_plan,
        on_case=partial(_progress, why=why, brief=not args.verbose, hints=shown),
    )
    decision = gate(report, config)
    _print_summary(
        report, decision.verdicts, written=False, verbose_hint=not args.verbose, hints=shown
    )
    # Each case's own sentence: one failed by a reading is not given the suite's reason.
    _print_verdict(decision.gates, {c.case_id: s for c in report.cases if (s := smoke_reason(c, why))})
    print(f"\n{_SCAN_NEXT}\n\n{SCAN_NOTICE}")
    # The unconfirmed gate already stops a 0. This holds if that gate ever changes.
    return decision.exit_code or EXIT_ERROR


def _given_or_configured(given: str | None, configured: Any, config: AppConfig) -> Path:
    """A path typed on the command line starts at the current folder, one in the config at its."""
    if given:
        return resolve_path(given, Path.cwd())
    return resolve_path(configured, config.base)


def _require_library(*, socketio: bool) -> None:
    module, package, extra = (
        ("socketio", "python-socketio", "socketio") if socketio else ("httpx", "httpx", "http")
    )
    if importlib.util.find_spec(module) is None:
        raise AskbackError(f'this needs {package}. Run: pip install "askback[{extra}]"')


def cmd_calibrate(args: argparse.Namespace) -> int:
    """Run the configured judge over the labelled records and gate on its kappa.

    Needs no agent: the replies are in the records. The threshold is the one
    `eval` gates with, so the agreement measured is the agreement that matters.
    """
    config = AppConfig.load(args.config)
    settings = config.evaluation
    bar, allowed = min_kappa(settings), max_degraded(settings)
    configured = settings.get("calibration_records")
    if not (args.records or configured):
        raise AskbackError(
            "no labelled records: pass --records PATH, or set evaluation.calibration_records "
            "in your config (examples/hr/calibration/seed.yaml is a SYNTHETIC set for the HR example)"
        )
    calibration = load_calibration(_given_or_configured(args.records, configured, config))
    judge = build_judge(settings.get("judge"), base=config.base)
    threshold = float(
        (settings.get("evaluator_options") or {})
        .get("llm_judge", {})
        .get("threshold", DEFAULT_PASS_THRESHOLD)
    )

    report = calibrate(calibration, judge, threshold=threshold)
    verdict = calibration_verdict(report, min_kappa=bar, max_degraded=allowed)
    _print_calibration(report)
    print(f"{'PASSED' if verdict.passed else 'FAILED'}: {verdict.reason}")
    return verdict.exit_code


def cmd_baseline(args: argparse.Namespace) -> int:
    config = AppConfig.load(args.config)
    settings = config.evaluation
    baseline_path = _given_or_configured(
        args.output, settings.get("baseline_path", "baselines/baseline.json"), config
    )

    if args.report:
        source = Path(args.report)
    else:
        reports_dir = resolve_path(settings.get("reports_dir", "reports"), config.base)
        candidates = sorted(reports_dir.glob("*.json"), key=lambda p: p.stat().st_mtime)
        if not candidates:
            print(f"No JSON reports found in {reports_dir}. Run `askback eval` first.", file=sys.stderr)
            return EXIT_ERROR
        source = candidates[-1]

    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        # As typed, so it can be checked. Uncaught, it was a traceback and exit 1: "a gate failed".
        print(f"error: Cannot read the report at {source}: {exc.strerror}", file=sys.stderr)
        return EXIT_ERROR
    except ValueError as exc:  # not JSON, or not even UTF-8 text
        print(f"error: The report at {source} is not valid JSON: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not isinstance(data, dict):
        print(f"error: {source} is not a run report: it holds no object.", file=sys.stderr)
        return EXIT_ERROR
    try:
        report = RunReport.from_dict(data)
    except DatasetError as exc:
        print(f"error: {source}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not report.cases:
        # Saved, it would replace the baseline with one that no run can regress against.
        print(
            f"error: {source} holds no cases and cannot be a baseline. Nothing was written.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if report.incomplete is not None:
        print(
            f"{source.name} is an incomplete run ({report.incomplete.get('cases_run')} of "
            f"{report.incomplete.get('cases_planned')} cases) and cannot be a baseline.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    save_baseline(report, baseline_path)
    print(f"Baseline saved from {source.name} -> {baseline_path} ({len(report.cases)} cases)")
    return EXIT_OK


def cmd_serve(args: argparse.Namespace) -> int:
    _require_simulator_config(args.config)
    config = AppConfig.load(args.config)
    server = config.server
    host = args.host or server.get("host", "127.0.0.1")
    port = int(args.port or server.get("port", 8000))

    try:
        import uvicorn
    except ImportError:
        print("Serving needs FastAPI and uvicorn. Run: pip install -e .[server]", file=sys.stderr)
        return EXIT_ERROR

    # The app is built inside the guard too: the server imports the simulator
    # when it builds its engine, not when its module is imported.
    try:
        from .api.server import create_app

        app = create_app(config)
    except ModuleNotFoundError as exc:
        raise _simulator_missing(exc) from exc

    print(f"Starting API on http://{host}:{port}  (docs at /docs)")
    uvicorn.run(app, host=host, port=port, log_level="info")
    return EXIT_OK


# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #


def _agent_label(config: AppConfig) -> str:
    """Adapter and host only: an agent URL can carry a credential in its path or query."""
    name = adapter_name(config)
    if name == "demo":
        return "built-in demo"
    url = config.section("agent").get("url")
    host = urlsplit(url).netloc.rpartition("@")[2] if isinstance(url, str) else ""
    return f"{name} at {host}" if host else name


def _config_label(path: str | None) -> str:
    return str(path or os.environ.get("ASKBACK_CONFIG") or "none")


def _print_guesses(config: AppConfig, found: Inference) -> None:
    """Names and reasons only. What the agent said is never printed: it may be private."""
    names = unconfirmed(config)
    if names:
        print(
            f"Guessed, and not checked: {', '.join(names)}. A run cannot pass until you check each "
            "one in the file and delete its name from agent.unconfirmed."
        )
    _print_gaps(found)


def _print_gaps(found: Inference) -> None:
    for gap in found.gaps:
        print(one_line(f"Could not infer {gap.setting}: {gap.why}."))


def _print_readiness(rows: Sequence[Row]) -> None:
    print("\nWhich checks can run, going by the replies that came back:")
    for group in (CAN_RUN, IF_UNCOMMENTED, CANNOT, NOT_TRIED):
        listed = [row for row in rows if row.group == group]
        if not listed:
            continue
        print(f"\n  {group}:")
        for row in listed:
            name = row.check if row.check == row.evaluator else f"{row.evaluator} {row.check}"
            print(one_line(f"    {name}{': ' if row.detail else ''}{row.detail}"))


def _print_plan(plan: RunPlan) -> None:
    print(
        f"Running {plan.cases} case(s) across {plan.suites} suite(s) "
        f"with {plan.workers} worker(s)..."
    )
    # Printed, not only logged: the default log level hides INFO, and which
    # judge graded a run must never be something you have to go looking for.
    print(f"Judge: {plan.judge}\n")


#: Runner workers call the progress hook as their cases end. A case's lines are printed one call
#: at a time, so without this another case's line could land between a case and its reason.
_PROGRESS_LOCK = threading.Lock()


def _progress(
    result: CaseResult,
    *,
    why: Mapping[str, str] | None = None,
    brief: bool = False,
    hints: Settings = SCAN,
) -> None:
    with _PROGRESS_LOCK:
        _print_progress(result, why=why, brief=brief, hints=hints)


def _print_progress(
    result: CaseResult,
    *,
    why: Mapping[str, str] | None,
    brief: bool,
    hints: Settings,
) -> None:
    """`why` and `brief` are the scan's: a plain reason under a failure, and only the part of an
    unmeasured line that says what is missing. `hints` names the settings of the command that ran,
    for the one line under an error that says what to change."""
    mark = result.outcome.upper()
    line = f"  [{mark}] {result.case_id:<24} {shown(result.score):>4}  {result.message[:58]}"
    if result.sampled:
        flaky = "  FLAKY" if result.flaky else ""
        beyond = ""
        if result.beyond_gate is not None:
            extra = result.beyond_gate
            beyond = f", {sum(s.passed for s in extra)}/{len(extra)} beyond gate"
            if result.gate_closed_at is not None:
                beyond += f", decided at {result.gate_closed_at}"
        line += f"  ({result.passing_samples}/{len(result.samples)} samples{beyond}{flaky})"
    print(line)
    # A verdict on wording is a weaker claim than one on a status the agent sent: each is named.
    for evaluator, check in result.read_from_text_checks:
        verdict = "passed" if check.passed else "failed"
        print(f"         {READ_LABEL} {evaluator}.{check.name}: {verdict}")
    if result.sampled and result.beyond_gate is not None:
        # Only the checks whose draws disagreed: one that always or never passed says
        # nothing the line above does not.
        for row in result.checks_k_of_n:
            if 0 < row["passed"] < row["measured"]:
                print(
                    f"         turn {row['turn']} {row['evaluator']}.{row['check']}: "
                    f"passed {row['passed']} of {row['measured']} measured, {row['run']} run"
                )
    # One line under every error, whatever the suite: the traceback is behind --verbose.
    if result.outcome == "error":
        error = result.error or "no error was recorded"
        hint = hint_for(error, hints)
        print(f"         error: {error}{' ' + hint if hint else ''}")
    # The bundled smoke suite is run by people who have not read its file yet.
    elif result.suite == SMOKE and result.unmeasured:
        text = _missing_clause(result.unmeasured) if brief else result.unmeasured
        print(f"         {result.outcome}: {text}")
    said = smoke_reason(result, why) if why and result.outcome == "fail" else None
    if said:
        print(f"         why: {said}")


def _credentials_sent(config: AppConfig) -> bool | None:
    """Whether the config sends a header of its own, for the 401 hint: "asked for credentials"
    and "refused the ones sent" differ by it. None when it has no header setting to read."""
    agent = config.section("agent")
    principals, own = agent.get("principal_headers"), agent.get("headers")
    if principals is None and own is None:
        return None
    given = isinstance(principals, Mapping) and any(bool(v) for v in principals.values())
    return given or bool(own)


def _missing_clause(text: str) -> str:
    """From "Missing" to the end of an unmeasured reason, or from the sentence before it that says
    the wording was read and was unclear. Text with no such clause is returned whole: a line is
    shortened only where the part kept says what was missing."""
    start = text.find(UNCLEAR_READ)
    start = start if start >= 0 else text.find("Missing")
    return text[start:] if start >= 0 else text


def _print_summary(
    report: RunReport,
    verdicts: Sequence[GateVerdict] | None = None,
    *,
    written: bool = True,
    verbose_hint: bool = False,
    hints: Settings | None = None,
) -> None:
    """`written` is False when no report follows, so nobody is sent to look for one. `hints`
    names the settings of the command that ran, for the line said once when most cases timed
    out; None says nothing about timeouts."""
    summary = report.summary()
    # Named only when something was sampled: for a run of single draws there is
    # nothing to be flaky about, and a bare "0" would claim it had been checked.
    flaky = f"  flaky {summary['flaky']}" if "flaky" in summary else ""
    # Likewise only for a run a metered judge graded: a free judge has no calls
    # to count, and "0 calls, $0.00" would say one had been priced.
    judge = ""
    if "judge_calls" in summary:
        cached = f" ({summary['judge_cache_hits']} cached)" if summary["judge_cache_hits"] else ""
        degraded = f"  degraded {summary['judge_degraded']}" if summary["judge_degraded"] else ""
        judge = (
            f"  judge calls {summary['judge_calls']}{cached} "
            f"est. ${summary['judge_cost_usd']:.4f}{degraded}"
        )
    guessed = shown_unconfirmed(report.unconfirmed, verdicts)
    no_verdict = _no_verdict(report.cases)
    if no_verdict:
        print(
            f"\nNo verdict: all {summary['total']} cases were unmeasured, so this run neither "
            "passed nor failed the agent."
        )
    # A rate over cases none of which reached a verdict would read as a failure: left out.
    rate = "" if no_verdict else f" ({summary['pass_rate'] * 100:.0f}%)"
    print(
        f"{'' if no_verdict else chr(10)}{summary['passed']}/{summary['total']} passed"
        f"{rate}{', ' + guessed if guessed else ''}  "
        f"{shown_not_passed(summary)}{' cases' if is_split(summary) else ''}  "
        f"mean score {shown_mean(summary['mean_score'], summary['scored'], summary['total'])}  "
        f"critical failures {summary['critical_failures']}{flaky}{judge}{_shown_run_time(report.duration_s)}"
    )
    if no_verdict:
        _print_missing(report.cases)
    timed_out = most_timed_out([c.error for c in report.cases], hints) if hints else ""
    if timed_out:
        print(timed_out)
    if "beyond_gate_samples" in summary:
        print(
            f"all-samples: {summary['beyond_gate_samples']} extra sample(s) sent beyond the pass "
            f"rule; {summary['beyond_gate_critical']} critical failure(s) only in them "
            "(these gate the run)."
        )
    if report.read_from_text:
        print(sentence(READ_FROM_TEXT, {"count": report.read_from_text}))
    if lines := not_run_lines(report):
        for line in lines[:-1]:
            print(line)
        print(
            f"{lines[-1]}{' The report lists them.' if written else ''}"
            f"{' --verbose prints each one in full.' if verbose_hint else ''}"
        )

    print("\n  suite            cases  pass  rate   mean score")
    for suite, data in report.by_suite().items():
        undecided = _no_verdict([c for c in report.cases if c.suite == suite])
        print(
            f"  {suite:<16} {data['total']:>5} {data['passed']:>5} "
            f"{'-' if undecided else format(data['pass_rate'] * 100, '.0f') + '%':>5}   "
            f"{shown_mean(data['mean_score'], data['scored'], data['total'])}"
            f"{'   ' + guessed if guessed else ''}"
        )

    failing = report.failing_checks()
    if failing:
        print("\n  top failing checks:")
        for name, count in list(failing.items())[:8]:
            print(f"    {count:>3}x {name}")
    print()


def _shown_run_time(seconds: float) -> str:
    """0.0 is what a report holds when nobody timed it, so it is left out. A timed run is not
    shown as 0.0s, which reads as nothing having been sent: under a tenth of a second it gets
    three places."""
    if seconds <= 0:
        return ""
    if seconds < 0.001:
        return "  in under 0.001s"
    return f"  in {seconds:.3f}s" if seconds < 0.1 else f"  in {seconds:.1f}s"


def _no_verdict(cases: Sequence[Any]) -> bool:
    """Every case unmeasured: none passed, failed or errored, so there is no rate to show."""
    return bool(cases) and all(case.outcome == "unmeasured" for case in cases)


#: How many distinct reasons the summary of a run with no verdict lists before it counts the rest.
_MISSING_SHOWN = 5


def _print_missing(cases: Sequence[Any]) -> None:
    """What the unmeasured cases were missing, grouped by the same words, most cases first."""
    reasons = Counter(_missing_clause(case.unmeasured or "no reason recorded") for case in cases)
    ranked = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))
    print("What was missing, by number of cases:")
    for text, count in ranked[:_MISSING_SHOWN]:
        print(f"  {count:>3}  {text}")
    if len(ranked) > _MISSING_SHOWN:
        rest = len(ranked) - _MISSING_SHOWN
        print(f"       and {rest} other reason{'' if rest == 1 else 's'}: the report lists each case.")


def _print_calibration(report: CalibrationReport) -> None:
    """Render agreement and list disagreements by id. No reply text: it may be personal data."""
    pinned = ", ".join(f"{k}={v}" for k, v in report.provenance.items())
    print(f"Calibrating judge: {pinned}  (cut at {report.threshold:.2f})")
    print(f"Records: {report.records} from {report.source}")
    if report.synthetic:
        print(
            f"*** {report.synthetic} of {report.records} records are SYNTHETIC: they make this "
            "command testable and validate nothing about the judge. ***"
        )
    if report.labelled_judge != report.judge:
        print(
            f"Note: the records were drawn from {report.labelled_judge!r} "
            f"(prompt_version {report.labelled_prompt_version}); this judge is {report.judge!r}."
        )
    if report.usage is not None:
        cached = f" ({report.usage.cache_hits} cached)" if report.usage.cache_hits else ""
        print(f"Judge calls {report.usage.calls}{cached}  est. ${report.usage.cost_usd:.4f}")
    for record_id, reason in report.degraded:
        print(f"  DEGRADED {record_id}: {reason} (excluded from the statistics)")

    def row(name: str, n: int, rate: float | None, kappa: float | None) -> str:
        agreed = "-" if rate is None else f"{rate * 100:.0f}%"
        k = "undefined" if kappa is None else f"{kappa:>9.2f}"
        return f"  {name:<14} {n:>4}  {agreed:>7}  {k:>9}"

    print("\n  dimension         n   agree      kappa")
    for dimension, agreement in report.by_dimension.items():
        print(row(dimension, agreement.n, agreement.rate, agreement.kappa))
    overall = report.overall
    print(row("overall", overall.n, overall.rate, overall.kappa))

    if report.disagreements:
        print(f"\n  {len(report.disagreements)} disagreement(s):")
        for d in report.disagreements:
            print(
                f"    {d.record_id:<24} {d.dimension:<13} human "
                f"{'acceptable' if d.human else 'unacceptable':<12} judge "
                f"{'acceptable' if d.judge else 'unacceptable':<12} (score {d.score:.2f})"
            )
    print()


def _print_verdict(verdict: RunVerdict, why: Mapping[str, str] | None = None) -> None:
    """Render each gate's verdict, naming the cases behind every failure.

    Offenders are printed under the gate, not left to the per-case lines: CI runs
    with --quiet, which suppresses those, and a breach that names nothing sends
    the reader to the HTML report. A case failing a critical check and a floor
    appears under both gates; each answers a different question.
    """
    for outcome in verdict.gates:
        print(f"{outcome.status}: {outcome.reason}")
        for offender in outcome.offenders:
            print(f"    {offender.label}  {offender.check}: {offender.detail}")
            if why and outcome.gate == CRITICAL_SEVERITY and why.get(offender.case_id):
                print(f"        why: {why[offender.case_id]}")


def _print_regression(decision: Decision, guessed: str) -> None:
    result = decision.regression
    if result is None:
        print(
            f"\nRegression check could not run: {decision.regression_skipped}\n"
            "FAILED: a comparison was asked for, so the run cannot be judged without it."
        )
        return
    assert decision.baseline_path is not None  # set whenever a comparison was made

    print(f"\nRegression vs baseline ({decision.baseline_path.name}):")
    base = shown_mean(result.baseline_mean, result.baseline_scored, result.baseline_total, ".3f")
    cand = shown_mean(
        result.candidate_mean, result.candidate_scored, result.candidate_total, ".3f"
    )
    # A difference of two means is shown only where both counts are: alone it is a mean too.
    change = (
        f" ({result.mean_delta:+.3f})"
        if result.mean_delta is not None and result.baseline_scored and result.candidate_scored
        else ""
    )
    note = f"   {guessed}" if guessed else ""
    print(
        f"  mean {base} -> {cand}{change}   "
        f"pass rate {result.baseline_pass_rate:.0%} -> {result.candidate_pass_rate:.0%}{note}"
    )
    for warning in result.context_warnings:
        print(f"  warning: {warning}")
    for suite in result.suites:
        if suite.moved:
            print(f"  {_suite_line(suite)}{note}")
    # Every flipped verdict is named, uncapped: this is the diff a red build is read for.
    dropped = [d for d in result.regressed if d.candidate_passed == d.baseline_passed]
    for label, deltas in (
        ("newly failing", result.newly_failing),
        ("newly in error", result.newly_errored),
        ("newly unmeasured", result.newly_unmeasured),
        ("newly passing", result.newly_passing),
        ("score dropped", dropped[:10]),
    ):
        for delta in deltas:
            print(f"  {label}: {_case_line(delta)}")
    for reason in result.reasons:
        print(f"  {reason}")


def _case_line(delta: CaseDelta) -> str:
    """Each side as its outcome, with a score only where one was graded (F51)."""

    def side(outcome: str | None, score: float | None) -> str:
        if outcome is None:
            return f"not a pass (outcome not recorded) {shown(score)}"
        return f"{outcome} {shown(score)}" if outcome in ("pass", "fail") else outcome

    return (
        f"{delta.suite}/{delta.case_id} {side(delta.baseline_outcome, delta.baseline_score)} -> "
        f"{side(delta.candidate_outcome, delta.candidate_score)}"
    )


def _suite_line(delta: SuiteDelta) -> str:
    def side(row: dict[str, Any] | None) -> str:
        if row is None:
            return "not run"
        return f"{row['pass_rate']:.0%} ({row['passed']}/{row['total']})"

    base, cand = delta.baseline, delta.candidate
    line = f"suite {delta.suite}: {side(base)} -> {side(cand)}"
    if base is None or cand is None:
        return line
    moves = f"{delta.newly_failing} newly failing, {delta.newly_passing} newly passing"
    for count, label in (
        (delta.newly_errored, "newly in error"),
        (delta.newly_unmeasured, "newly unmeasured"),
    ):
        if count:
            moves += f", {count} {label}"
    means = " -> ".join(
        shown_mean(row["mean_score"], row.get("scored"), row["total"], ".3f") for row in (base, cand)
    )
    return f"{line}  mean {means}  {moves}"


# --------------------------------------------------------------------------- #
# Parser
# --------------------------------------------------------------------------- #


def _add_request_options(command: argparse.ArgumentParser, secrets: str) -> None:
    """What `init` and `scan` both take, so the two cannot drift apart."""
    command.add_argument(
        "--message",
        help=f"Send this in place of the built-in questions, {QUESTIONS[0]!r} and {QUESTIONS[1]!r} "
        "(over Socket.IO only the first is sent). Over HTTP, the code-word messages that test "
        "memory are not replaced",
    )
    command.add_argument(
        "--header", "-H", action="append", default=[], metavar="'NAME: VALUE'",
        help="Request header (repeatable). The value needs an environment variable, in single "
        "quotes: 'Authorization: Bearer ${AGENT_TOKEN}'",
    )  # fmt: skip
    command.add_argument(
        "--field", action="append", default=[], metavar="NAME=VALUE",
        help=f"Extra body field (repeatable), e.g. --field model=llama3. {secrets}",
    )  # fmt: skip
    command.add_argument("--timeout", type=float, help=f"Seconds per message (default {PROBE_SECONDS:g})")


class _Parser(argparse.ArgumentParser):
    """argparse, except that a usage error exits 3 and not its default 2.

    2 is a regression against the baseline here, so CI would read a mistyped flag as one.
    `add_subparsers` builds its parsers from the parent's class, so overriding here is enough.
    """

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"error: {message}\n")


def _workers(value: str) -> int:
    """--workers: a whole number of 1 or more, refused as typed otherwise.

    0 used to mean "the configured number" and a negative number became 1,
    neither of them said out loud.
    """
    try:
        workers = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"workers must be a whole number of at least 1, got {value!r}"
        ) from None
    if workers < 1:
        raise argparse.ArgumentTypeError(f"workers must be at least 1, got {workers}")
    return workers


def build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="askback", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--config",
        help="Path to your config file. With none (and no ASKBACK_CONFIG), `eval` grades the "
        "built-in demo agent against the bundled example suite",
    )
    parser.add_argument(
        "--log-level",
        default="WARNING",
        type=str.upper,
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="DEBUG, INFO, WARNING, ERROR, CRITICAL (default WARNING)",
    )
    # The one place the version is written is askback.__version__; the distribution
    # metadata reads it from there too, so the two cannot disagree.
    parser.add_argument("--version", action="version", version=f"askback {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("info", help="Show how the engine is wired").set_defaults(func=cmd_info)

    ask = sub.add_parser("ask", help="Ask one question")
    ask.add_argument("question")
    ask.add_argument("--user", default="cli_user")
    ask.add_argument("--tenant", default="default")
    ask.add_argument("--json", action="store_true", help="Print the full response object")
    ask.set_defaults(func=cmd_ask)

    chat = sub.add_parser("chat", help="Interactive session")
    chat.add_argument("--user", default="cli_user")
    chat.add_argument("--tenant", default="default")
    chat.set_defaults(func=cmd_chat)

    init = sub.add_parser(
        "init", help="Ask an agent a few questions and write a config, with every guess marked"
    )
    init.add_argument("url", help="The agent's endpoint, e.g. http://127.0.0.1:8123/chat")
    init.add_argument("--output", default="askback.yaml", help="File to write (default askback.yaml)")
    init.add_argument("--force", action="store_true", help="Replace the file if it exists")
    _add_request_options(init, "It is written to the file, so give a secret as '${VAR}'")
    init.add_argument("--socketio", action="store_true", help="The URL is a Socket.IO server")
    init.add_argument("--namespace", default="/", help="Socket.IO namespace (default /)")
    init.add_argument("--event", help="Socket.IO: the event to send. Needed unless --guess-events")
    init.add_argument(
        "--guess-events", action="store_true",
        help=f"Socket.IO: with no --event, try common event names, up to {socketio_max(None)} real messages",
    )  # fmt: skip
    init.add_argument(
        "--quiet-after", type=float, default=8.0,
        help="Socket.IO: a reply has ended after this many silent seconds (default 8)",
    )  # fmt: skip
    init.set_defaults(func=cmd_init)

    scan = sub.add_parser(
        "scan",
        help="Ask an agent a few questions, guess how to read it, and run the smoke suite. "
        "Writes nothing and never exits 0",
    )
    scan.add_argument("url", help="The agent's endpoint, e.g. http://127.0.0.1:8123/chat")
    _add_request_options(scan, "Give a secret as '${VAR}'")
    scan.add_argument(
        "--verbose", action="store_true",
        help="Print each unmeasured case's full reason, not only what is missing, and a "
        "traceback under each turn that ended in an error",
    )
    scan.set_defaults(func=cmd_scan)

    gen = sub.add_parser(
        "generate",
        help="Draft cases from a corpus or docs directory. Each must be reviewed before it loads",
    )
    gen.add_argument("corpus", help="A .jsonl file, or a directory of .jsonl, .md, .txt or .rst files")
    gen.add_argument("--output", default="generated.yaml", help="File to write (default generated.yaml)")
    gen.add_argument("--force", action="store_true", help="Replace the file if it exists")
    gen.add_argument("--per-document", type=int, default=3, help="Fact cases per document (default 3)")
    gen.add_argument("--no-answer", type=int, default=10, help="No-answer cases in all (default 10)")
    gen.set_defaults(func=cmd_generate)

    ev = sub.add_parser("eval", help="Run test suites and write reports")
    ev.add_argument("--dataset", help="Dataset file or directory")
    ev.add_argument("--suite", action="append", help="Suite to run (repeatable)")
    ev.add_argument("--tag", action="append", help="Only cases with this tag (repeatable)")
    ev.add_argument("--case", action="append", help="Only this case id (repeatable)")
    ev.add_argument("--format", default="json,html", help="json,html,xlsx,md,junit,sarif (md: a one-page summary; junit: XML for CI; "
                    "sarif: for code scanning)")
    ev.add_argument("--reports-dir", help="Where to write reports")
    ev.add_argument("--name", help="Report file stem (default: run id)")
    ev.add_argument(
        "--redaction",
        choices=MODES,
        help="How much text reports carry (default: evaluation.redaction, else ci). "
        "'full' is for local runs and is refused when CI is set",
    )
    ev.add_argument("--workers", type=_workers, help="Parallel workers (1 or more)")
    ev.add_argument("--quiet", action="store_true", help="Do not print per-case lines")
    ev.add_argument(
        "--verbose", action="store_true", help="Print a traceback under each turn that ended in an error",
    )  # fmt: skip
    ev.add_argument("--compare-baseline", action="store_true", help="Also run the regression gate")
    ev.add_argument("--baseline", help="Baseline report path")
    ev.add_argument(
        "--all-samples",
        action="store_true",
        help="Send every sample of a sampled case, including those after its pass rule "
        "decided it. They change no case's verdict; a critical failure in one fails the run",
    )
    ev.add_argument(
        "--fail-on-unmeasured",
        action="store_true",
        help="Also fail (exit 1) a passing run in which any check, case or sample was unmeasured",
    )
    ev.set_defaults(func=cmd_eval)

    cal = sub.add_parser("calibrate", help="Measure the judge's agreement with human labels")
    cal.add_argument(
        "--records",
        help="Labelled records (default: evaluation.calibration_records in the config)",
    )
    cal.set_defaults(func=cmd_calibrate)

    base = sub.add_parser("baseline", help="Manage the regression baseline")
    base_sub = base.add_subparsers(dest="baseline_command", required=True)
    save = base_sub.add_parser("save", help="Promote a run report to the baseline")
    save.add_argument("--report", help="Report JSON to promote (default: newest in reports/)")
    save.add_argument("--output", help="Baseline path")
    save.set_defaults(func=cmd_baseline)

    serve = sub.add_parser("serve", help="Start the HTTP API")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(func=cmd_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(args.log_level)
    try:
        return int(args.func(args))
    except AskbackError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        # These two run until somebody stops them. Anything else was cut short: exit 0 would
        # tell CI that an interrupted `eval` had passed.
        if args.command in ("chat", "serve"):
            return EXIT_OK
        print("error: interrupted", file=sys.stderr)
        return EXIT_ERROR
    except SystemExit as exc:
        # The commands return their code, so this is other code calling `sys.exit`: an adapter's
        # hook, an evaluator. Its code says nothing about the run, and 0 would read as a pass.
        print(
            f"error: the command was ended by a sys.exit call before it finished ({describe_error(exc)})",
            file=sys.stderr,
        )
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
