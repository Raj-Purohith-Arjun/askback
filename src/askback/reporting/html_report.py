"""Self-contained HTML report.

No external CSS, fonts or scripts: the file opens from disk, from a build
artefact store or from an email attachment with no network. Everything is
inlined, and the only interactivity uses native <details> elements.
"""

from __future__ import annotations

from collections.abc import Sequence
from html import escape
from pathlib import Path
from typing import Any

from ..core.logging import get_logger
from ..evaluation.base import EvalResult
from ..evaluation.gates import GateVerdict, not_judged, shown_unconfirmed
from ..evaluation.results import (
    ERROR,
    FAIL,
    PASS,
    UNMEASURED,
    CaseResult,
    RunReport,
    SampleResult,
    TurnResult,
    graded_failures,
    is_split,
    not_run_lines,
    shown,
    shown_failed,
    shown_mean,
)
from .redaction import DEFAULT_MODE, redacted

log = get_logger(__name__)

_STYLE = """
:root {
  --bg: #f6f7f9; --panel: #ffffff; --ink: #14181f; --muted: #5b6472;
  --line: #e2e6ec; --pass: #17794a; --fail: #c02a2a; --warn: #9a6700;
  --pass-bg: #e8f5ee; --fail-bg: #fdeaea; --accent: #2c5fd4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #14171c; --panel: #1b1f26; --ink: #e8ecf2; --muted: #9aa4b2;
    --line: #2a303a; --pass: #4ec98a; --fail: #ff7a7a; --warn: #e0b341;
    --pass-bg: #16281f; --fail-bg: #2a1a1c; --accent: #7aa2ff;
  }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 24px; background: var(--bg); color: var(--ink);
  font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
.wrap { max-width: 1180px; margin: 0 auto; }
h1 { font-size: 22px; margin: 0 0 4px; }
h2 { font-size: 15px; text-transform: uppercase; letter-spacing: .06em;
  color: var(--muted); margin: 32px 0 12px; }
.sub { color: var(--muted); margin: 0 0 24px; font-size: 13px; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; }
.card { background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 14px 16px; }
.card .k { color: var(--muted); font-size: 12px; text-transform: uppercase; letter-spacing: .05em; }
.card .v { font-size: 26px; font-weight: 650; margin-top: 4px; }
.v.pass { color: var(--pass); } .v.fail { color: var(--fail); } .v.warn { color: var(--warn); }
table { width: 100%; border-collapse: collapse; background: var(--panel);
  border: 1px solid var(--line); border-radius: 10px; overflow: hidden; }
th, td { text-align: left; padding: 9px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); font-weight: 600; }
tr:last-child td { border-bottom: none; }
.scroll { overflow-x: auto; }
.pill { display: inline-block; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.pill.pass { background: var(--pass-bg); color: var(--pass); }
.pill.fail { background: var(--fail-bg); color: var(--fail); }
.pill.unmeasured, .pill.error { background: rgba(224, 179, 65, .18); color: var(--warn); }
details { background: var(--panel); border: 1px solid var(--line); border-radius: 10px;
  margin-bottom: 8px; padding: 10px 14px; }
details[open] { border-color: var(--accent); }
summary { cursor: pointer; display: flex; gap: 12px; align-items: baseline; font-weight: 600; }
summary::-webkit-details-marker { display: none; }
summary .id { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; color: var(--accent); min-width: 150px; }
summary .msg { font-weight: 400; flex: 1; }
.body { margin-top: 12px; border-top: 1px solid var(--line); padding-top: 12px; }
.reply { background: var(--bg); border: 1px solid var(--line); border-radius: 8px;
  padding: 10px 12px; margin: 8px 0 14px; white-space: pre-wrap; }
.meta { color: var(--muted); font-size: 12px; }
code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.chk-fail td { background: var(--fail-bg); }
footer { color: var(--muted); font-size: 12px; margin-top: 32px; }
"""

#: Only for a run that sampled, so a report of single draws is the file it always was.
_SAMPLING_STYLE = """
.pill.flaky { background: rgba(224, 179, 65, .18); color: var(--warn); }
.pill.worded { background: rgba(224, 179, 65, .18); color: var(--warn); }
"""


def write_html(
    report: RunReport,
    path: str | Path,
    *,
    title: str = "Evaluation Report",
    redaction: str = DEFAULT_MODE,
    gates: Sequence[GateVerdict] | None = None,
) -> Path:
    """Render the report, redacted to `redaction`, to a standalone HTML file."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    view = redacted(report, redaction)
    target.write_text(render_html(view, title=title, gates=gates), encoding="utf-8")
    log.info("HTML report written to %s", target)
    return target


def render_html(
    report: RunReport,
    *,
    title: str = "Evaluation Report",
    gates: Sequence[GateVerdict] | None = None,
) -> str:
    """Render the report exactly as given. Redacting it is `write_html`'s job."""
    summary = report.summary()
    # Not `failed == 0`: an error or an unmeasured case did not pass either, and nor did no case.
    verdict = "pass" if summary["total"] and summary["passed"] == summary["total"] else "fail"
    green = "pass"
    if report.unconfirmed:
        # A guess can make a check pass, so nothing here is a pass to colour as one.
        green = ""
        verdict = "" if verdict == "pass" else verdict
    guessed = shown_unconfirmed(report.unconfirmed, gates)
    note = f", {guessed}" if guessed else ""

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title><style>{_STYLE}{_SAMPLING_STYLE if report.sampled else ""}</style></head>
<body><div class="wrap">
<h1>{escape(title)}</h1>
<p class="sub">Run <code>{escape(report.run_id)}</code> &middot; {escape(report.finished_at or report.started_at)}
 &middot; {report.duration_s:.1f}s &middot; {escape(str(report.context.get('llm_provider', 'n/a')))} provider
 &middot; redaction <b>{escape(report.redaction)}</b></p>

{_unconfirmed_notice(report, gates)}<div class="cards">
  {_card("Cases", summary["total"])}
  {_card("Passed", summary["passed"], green)}
  {_card("Failed", shown_failed(summary), "fail" if summary["failed"] else "")}{_gap_cards(summary)}
  {_card("Pass rate", f"{summary['pass_rate'] * 100:.0f}%", verdict, guessed)}
  {_card("Mean score", shown_mean(summary['mean_score'], summary['scored'], summary['total']))}
  {_card("Critical fails", summary["critical_failures"], "fail" if summary["critical_failures"] else "")}{_flaky_card(summary)}
  {_card("Mean latency", f"{summary['mean_latency_ms']:.0f} ms")}
</div>
{"".join(f'<p class="meta">{escape(line)}</p>' for line in not_run_lines(report))}

<h2>By suite</h2>
<div class="scroll">{_table(
    ["Suite", "Cases", "Passed", "Pass rate", "Mean score"],
    [[s, d["total"], d["passed"], f"{d['pass_rate'] * 100:.0f}%{note}", shown_mean(d['mean_score'], d['scored'], d['total'])]
     for s, d in report.by_suite().items()])}</div>

<h2>By evaluator</h2>
<div class="scroll">{_table(
    ["Evaluator", "Results graded", "Mean score", "Results failed"],
    [[n, d["cases"], shown_mean(d['mean_score'], d['scored'], d['cases']), d["failed"]]
     for n, d in report.by_evaluator().items()])}</div>

{_failing_checks_section(report)}

<h2>Cases</h2>
{"".join(_case_block(c, split=report.declared_split) for c in report.cases)}

<footer>Generated by askback &middot;
context: {escape(_context_line(report.context))}</footer>
</div></body></html>"""


# --------------------------------------------------------------------------- #
# Fragments
# --------------------------------------------------------------------------- #


def _unconfirmed_notice(report: RunReport, gates: Sequence[GateVerdict] | None) -> str:
    if not report.unconfirmed:
        return ""
    names = ", ".join(f"<code>{escape(name)}</code>" for name in report.unconfirmed)
    title = "Not judged: unconfirmed" if not_judged(gates) else "Unconfirmed"
    return f"<p><b>{title} config values.</b> This run rests on guesses: {names}.</p>\n\n"


def _card(label: str, value: Any, tone: str = "", note: str = "") -> str:
    below = f'<div class="meta">{escape(note)}</div>' if note else ""
    return (
        f'<div class="card"><div class="k">{escape(label)}</div>'
        f'<div class="v {tone}">{escape(str(value))}</div>{below}</div>'
    )


def _gap_cards(summary: dict[str, Any]) -> str:
    """Errors and unmeasured cases, when `failed` does not hold them too (F67)."""
    if not is_split(summary):
        return ""
    return "".join(
        "\n  " + _card(label, summary[key], "warn" if summary[key] else "")
        for label, key in (("Errors", "errors"), ("Unmeasured", "unmeasured"))
    )


def _flaky_card(summary: dict[str, Any]) -> str:
    """Present only for a run that sampled: otherwise there is nothing it measured."""
    if "flaky" not in summary:
        return ""
    return "\n  " + _card("Flaky", summary["flaky"], "warn" if summary["flaky"] else "")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return '<p class="meta">Nothing to show.</p>'
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(cell))}</td>" for cell in row) + "</tr>"
        for row in rows
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _failing_checks_section(report: RunReport) -> str:
    failing = report.failing_checks()
    if not failing:
        return ""
    return (
        "<h2>Most frequent failing checks</h2>"
        f'<div class="scroll">{_table(["Check", "Failures"], [[k, v] for k, v in failing.items()])}</div>'
    )


#: Beside a check, or a case holding one, whose verdict rests on the reply's wording.
_WORDED_BADGE = (
    '<span class="pill worded" title="No status was sent; the verdict rests on the reply\'s '
    'wording">READ FROM REPLY TEXT</span>'
)


def _case_block(case: CaseResult, *, split: bool) -> str:
    tone = case.outcome

    # A case run once is its case-level fields, exactly as before samples existed,
    # and a one-turn case exactly as before turns did. Only a real conversation is
    # laid out turn by turn, and only a sampled case sample by sample.
    if case.sampled:
        exchange = "\n  ".join(_sample_block(case, sample, split=split) for sample in case.samples)
    elif len(case.turns) > 1:
        exchange = "\n  ".join(_turn_block(turn, case.outcome, split=split) for turn in case.turns)
    else:
        exchange = (
            f'<div class="reply">{escape(case.reply or "(no reply)")}</div>\n'
            f"  {_checks_table(case.results, split=split)}"
        )

    flaky = (
        f' <span class="pill flaky">FLAKY {case.passing_samples}/{len(case.samples)}</span>'
        if case.flaky
        else ""
    )
    worded = f" {_WORDED_BADGE}" if case.read_from_text_checks else ""
    error = f'<p class="meta" style="color:var(--fail)">Execution error: {escape(case.error)}</p>' if case.error else ""
    return f"""<details{" open" if not case.passed else ""}>
<summary><span class="id">{escape(case.case_id)}</span>
<span class="pill {tone}">{tone.upper()} {shown(case.score)}</span>{worded}{flaky}
<span class="msg">{escape(case.message)}</span></summary>
<div class="body">
  <p class="meta">suite <b>{escape(case.suite)}</b> &middot; route <b>{escape(case.route or "-")}</b>
   &middot; status <b>{escape(case.status or "-")}</b> &middot; risk {escape(case.risk)}
   &middot; {case.latency_ms:.0f} ms{" &middot; tags: " + escape(", ".join(case.tags)) if case.tags else ""}</p>
  {error}
  {exchange}
</div></details>"""


def _sample_block(case: CaseResult, sample: SampleResult, *, split: bool) -> str:
    """One run of a sampled case, headed by its own verdict and the gate it counts toward."""
    tone = _sample_outcome(sample)
    ran = len(case.samples)
    stopped = (
        f" &middot; stopped after {ran} of {case.samples_planned}: the gate could not be met"
        if sample.index == ran and ran < case.samples_planned
        else ""
    )
    head = (
        f'<p class="meta"><b>Sample {sample.index} of {case.samples_planned}</b> &middot; '
        f'<span class="pill {tone}">{tone.upper()} {shown(sample.score)}</span> &middot; '
        f"needs {case.min_passing_samples} passing{stopped}</p>"
    )
    return head + "\n  " + "\n  ".join(_turn_block(turn, tone, split=split) for turn in sample.turns)


def _sample_outcome(sample: SampleResult) -> str:
    """`CaseResult.outcome`, for one sample.

    A measured failure outranks the error or gap a sample also carries. `failed` and `vetoed`
    are not serialised, so a report that was redacted or loaded shows one by what it left: a
    score (an error or unmeasured sample has none) or a critical finding.
    """
    if sample.passed:
        return PASS
    if sample.failed or sample.score is not None or graded_failures(sample.results, critical=True):
        return FAIL
    return ERROR if sample.error else UNMEASURED if sample.unmeasured else FAIL


def _turn_outcome(turn: TurnResult, within: str) -> str:
    """One graded turn's outcome. `within` is its sample's: only a failed one holds a failed turn."""
    if turn.passed:
        return PASS
    if graded_failures(turn.results, critical=True):
        return FAIL
    if turn.unmeasured is not None:
        return UNMEASURED
    # Held on declared input that never came, which a turn records only in its results (F36).
    absent = any(r.declared_absent for r in turn.results)
    if absent and (within != FAIL or not graded_failures(turn.results)):
        return ERROR
    return FAIL


def _turn_block(turn: TurnResult, within: str, *, split: bool) -> str:
    """One turn of a multi-turn case: what was asked, the reply, and its checks."""
    if turn.error:
        verdict = '<span class="pill error">ERROR</span>'
    elif not turn.evaluated and turn.passed is False:
        verdict = '<span class="pill fail">FAIL</span> setup turn'
    elif turn.passed is None:
        verdict = "setup turn, not graded"
    else:
        tone = _turn_outcome(turn, within)
        verdict = f'<span class="pill {tone}">{tone.upper()} {shown(turn.score)}</span>'

    if turn.error:
        outcome = f'<p class="meta" style="color:var(--fail)">{escape(turn.error)}</p>'
    else:
        outcome = f'<div class="reply">{escape(turn.reply or "(no reply)")}</div>'
    # A turn that was not graded still carries any finding on what it received.
    if turn.results or (turn.evaluated and not turn.error):
        outcome += _checks_table(turn.results, split=split)

    return (
        f'<p class="meta"><b>Turn {turn.index}</b> &middot; {verdict} &middot; '
        f'route <b>{escape(turn.route or "-")}</b> &middot; status <b>{escape(turn.status or "-")}</b>'
        f" &middot; {turn.latency_ms:.0f} ms</p>"
        f"<p><b>User:</b> {escape(turn.user)}</p>{outcome}"
    )


def _checks_table(results: Sequence[EvalResult], *, split: bool = True) -> str:
    rows: list[str] = []
    for result in results:
        for name, reason in result.unmeasured.items():
            said = "not measured"
            if split:
                said = (
                    "not measured (declared)" if name in result.declared_not_run else "not measured (ambient)"
                )
            rows.append(
                f"<tr><td><code>{escape(result.evaluator)}.{escape(name)}</code></td>"
                f'<td colspan="3" class="meta">{said} &mdash; {escape(reason)}</td></tr>'
            )
        if result.skipped:
            # Say why only when the result says why. "The case declares nothing" was printed
            # for every skip, and was false for one that had been asked and verified nothing
            # (finding F41): a stated wrong reason is worse than none.
            why = (
                escape(result.skip_reason)
                if result.skip_reason
                else "the report does not record why"
            )
            rows.append(
                f'<tr><td><code>{escape(result.evaluator)}</code></td><td colspan="3" class="meta">'
                f"skipped &mdash; {why}</td></tr>"
            )
            continue
        for check in result.checks:
            css = "" if check.passed else ' class="chk-fail"'
            # Beside the verdict, so a pass on wording is never shown green on its own.
            worded = f" {_WORDED_BADGE}" if check.read_from_text else ""
            rows.append(
                f"<tr{css}><td><code>{escape(result.evaluator)}.{escape(check.name)}</code></td>"
                f'<td><span class="pill {"pass" if check.passed else "fail"}">'
                f'{"pass" if check.passed else "fail"}</span>{worded}</td>'
                f"<td>{check.score:.2f}</td><td>{escape(check.detail)}</td></tr>"
            )
    return f"""<div class="scroll"><table><thead><tr><th>Check</th><th>Result</th><th>Score</th><th>Detail</th></tr></thead>
  <tbody>{"".join(rows) or '<tr><td colspan="4" class="meta">No checks ran.</td></tr>'}</tbody></table></div>"""


def _context_line(context: dict[str, Any]) -> str:
    keys = ("llm_provider", "retriever", "corpus_chunks", "prompt_version", "pass_threshold")
    return ", ".join(f"{k}={context[k]}" for k in keys if k in context)
