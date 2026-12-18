"""Markdown summary: the run in a screenful, for a CI job summary.

Not a fourth copy of the report. It carries the numbers a reviewer decides on -
pass rate, critical failures, what the judge cost - and names each failing
critical check by case. It quotes no reply and no check detail in any mode, so
it can be posted where the report itself would not be.

Each gate verdict is listed by status and gate (and suite, for a floor), then why, then its
offenders' cases and check names. Why is the sentence `gate_reasons` holds for the verdict's
code, with numbers in its slots. A verdict's `reason` and an offender's `detail` are not
rendered, in any mode: the detail can be a check's detail or a case's error, either of which can
quote a reply, and the reason is free text. Leaving both out keeps reply text out of this
summary whatever the redaction pass missed.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..core.logging import get_logger
from ..evaluation.gates import BASELINE, GateVerdict, not_judged, shown_unconfirmed
from ..evaluation.results import RunReport, shown_mean, shown_not_passed
from .gate_reasons import READ_FROM_TEXT, gate_sentence, sentence
from .redaction import DEFAULT_MODE, redacted

log = get_logger(__name__)

#: A run with more failing cases than this has a problem the list will not help with.
_MAX_LISTED = 40


def write_markdown(
    report: RunReport,
    path: str | Path,
    *,
    redaction: str = DEFAULT_MODE,
    gates: Sequence[GateVerdict] | None = None,
) -> Path:
    """Write the summary of the report, redacted to `redaction`, to `path`."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(redacted(report, redaction), gates=gates), encoding="utf-8")
    log.info("Markdown summary written to %s", target)
    return target


def render_markdown(report: RunReport, *, gates: Sequence[GateVerdict] | None = None) -> str:
    summary = report.summary()
    lines = [f"## Evaluation run `{report.run_id}`", ""]

    if report.incomplete is not None:
        stopped = report.incomplete
        lines += [
            f"**Incomplete: no verdict.** {stopped.get('cases_run')} of "
            f"{stopped.get('cases_planned')} cases ran before the run stopped "
            f"({stopped.get('reason')}). The numbers below describe the cases that "
            "happened to run first, not the suite.",
            "",
        ]

    if report.unconfirmed:
        names = ", ".join(f"`{name}`" for name in report.unconfirmed)
        title = "Not judged: unconfirmed" if not_judged(gates) else "Unconfirmed"
        lines += [f"**{title} config values.** This run rests on guesses: {names}.", ""]

    # A passing case can hold checks that never ran, so the case counts below can read 0 while
    # a green run rests on them (invariant 1). Nothing is said when there are none.
    if report.unmeasured_checks:
        lines += [
            f"{report.unmeasured_checks} check(s) could not be measured: neither passed nor "
            "failed.",
            "",
        ]

    # A pass on wording is a weaker claim than one on a reported status, so it is said, and
    # said again beside the pass rate, which gets copied without the lines around it.
    if report.read_from_text:
        lines += [sentence(READ_FROM_TEXT, {"count": report.read_from_text}), ""]

    guessed = shown_unconfirmed(report.unconfirmed, gates)
    note = f", {guessed}" if guessed else ""
    worded = (
        f", {report.read_from_text} check(s) read from reply text" if report.read_from_text else ""
    )
    rate = f"**{summary['pass_rate']:.0%}** ({summary['passed']} of {summary['total']})"
    lines += [
        "| | |",
        "|---|---|",
        f"| Pass rate | {rate}{note}{worded} |",
        f"| Not passed | {shown_not_passed(summary)} |",
        f"| Critical failures | **{summary['critical_failures']}** |",
        f"| Mean score | {shown_mean(summary['mean_score'], summary['scored'], summary['total'])} |",
    ]
    if "flaky" in summary:
        lines.append(f"| Flaky cases | {summary['flaky']} |")
    lines += [
        f"| Judge | `{report.context.get('judge', 'not recorded')}` |",
        f"| Estimated judge cost | {_cost(summary)} |",
        f"| Redaction | `{report.redaction}` |",
        "",
        "| Suite | Cases | Passed | Pass rate | Mean score |",
        "|---|---:|---:|---:|---:|",
    ]
    lines += [
        f"| {suite} | {row['total']} | {row['passed']} | {row['pass_rate']:.0%}{note} | {shown_mean(row['mean_score'], row['scored'], row['total'])} |"
        for suite, row in report.by_suite().items()
    ]

    lines += ["", "### Gates", "", *_gate_lines(gates)]

    # Beyond-gate failures gate the run and are in "Critical failures" above, so the cases behind
    # them are listed too, or the count would name nothing.
    critical = [
        f"- `{case.suite}/{case.case_id}`: "
        f"{', '.join(dict.fromkeys(c.name for c in (*case.critical_checks, *beyond)))}"
        f"{'' if case.critical_checks else ' (only in samples beyond the pass rule)'}"
        for case in report.cases
        for beyond in [case.beyond_gate_critical_checks]
        if case.critical_checks or beyond
    ]
    if critical:
        lines += ["", f"### Cases with a failing critical check ({len(critical)})", ""]
        lines += critical[:_MAX_LISTED]
        if len(critical) > _MAX_LISTED:
            lines.append(f"- and {len(critical) - _MAX_LISTED} more, in the JSON report")
    return "\n".join(lines) + "\n"


def _gate_lines(gates: Sequence[GateVerdict] | None) -> list[str]:
    """One line per verdict, offenders under it, by name only."""
    if not gates:
        # Absent verdicts are not a pass (invariant 8).
        return [
            "**No verdict:** no gate verdict was given to this summary, so it says nothing "
            "about whether the run passed."
        ]
    lines: list[str] = []
    for verdict in gates:
        suite = f" (suite `{verdict.subject}`)" if verdict.subject else ""
        lines += [f"- **{verdict.status}** `{verdict.gate}`{suite}", f"  - {gate_sentence(verdict)}"]
        if verdict.gate == BASELINE:
            # The baseline gate's check field says where the case went: newly failing, say.
            groups: dict[str, list[str]] = {}
            for offender in verdict.offenders:
                groups.setdefault(offender.check, []).append(f"`{offender.label}`")
            for where, cases in groups.items():
                listed = ", ".join(cases[:_MAX_LISTED])
                more = f", and {len(cases) - _MAX_LISTED} more" if len(cases) > _MAX_LISTED else ""
                lines.append(f"  - {where} ({len(cases)}): {listed}{more}")
            continue
        checks: dict[str, list[str]] = {}
        for offender in verdict.offenders:
            checks.setdefault(offender.label, []).append(offender.check)
        named = [
            f"  - `{label}`: {', '.join(dict.fromkeys(names))}" for label, names in checks.items()
        ]
        lines += named[:_MAX_LISTED]
        if len(named) > _MAX_LISTED:
            lines.append(f"  - and {len(named) - _MAX_LISTED} more cases")
    return lines


def _cost(summary: dict[str, Any]) -> str:
    # No metered judge is not a judge that cost $0.00: say which it was.
    if "judge_calls" not in summary:
        return "none: no metered judge graded this run"
    cached = f", {summary['judge_cache_hits']} cached" if summary["judge_cache_hits"] else ""
    degraded = (
        f", **{summary['judge_degraded']} degraded to the heuristic**"
        if summary["judge_degraded"]
        else ""
    )
    return f"${summary['judge_cost_usd']:.4f} ({summary['judge_calls']} calls{cached}{degraded})"
