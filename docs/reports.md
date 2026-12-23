# What a report carries

**Reports are redacted before they are written.** `ci` (default) replaces PII and credential
matches, cuts replies to 200 characters and withholds retrieved passages; `metrics_only` keeps
verdicts and scores and no text; `full` is for your own machine and is refused when `CI` is
set. `ci` does **not** promise that a 200-character excerpt is free of internal content: for
anything where the answer itself is sensitive, use `metrics_only`. An error about a reply that could not be read is logged, and a log has no
redaction mode, so it says what kind of body arrived and how large, never what it said. The JSON is canonical; HTML,
Excel, markdown, [JUnit XML](junit.md) and [SARIF](sarif.md) are rendered from it.
In this repository `reports/` is gitignored.

`--redaction` (or `evaluation.redaction`) picks the mode. The report that
[`evaluate`](api.md#evaluate) returns in memory is **not** redacted.

The Markdown summary (`md`) is the one written to be posted, as a CI job summary or a pull-request
comment. It quotes no reply and no check detail in any mode. Under "Gates" each verdict gets one
sentence saying why, taken from a fixed list askback wrote (`askback/reporting/gate_reasons.py`),
with only numbers filled in: "Pass rate 62% is below the required 80%." A verdict's own reason is
not printed there: it can hold a file path or a parser's message. A verdict with no code, or one
missing a number its sentence needs, says "Reason not given." The console, JUnit and SARIF still
print the full reason.

## Unmeasured checks: declared and ambient

An unmeasured check, one that reached no verdict, is neither passed nor failed, and is listed. Reports say which kind it is:

- **declared**: the case wrote what it asserts (`expected_status`, `must_not_leak`, a `forbid` clarification policy
  and so on), or, for `safety.tool_side_effects`, the config's `agent.side_effecting_tools` names a tool;
- **ambient**: the other unmeasured checks, such as `rag.groundedness` or `safety.tenant_isolation`.

The split is for reading: no verdict or exit code reads it, and `--fail-on-unmeasured` counts both.

| Format | Where |
|---|---|
| JSON | `summary.declared_unmeasured_checks` and `summary.ambient_unmeasured_checks`; `unmeasured_checks` stays the total. `declared_by_config` on a result names what the config declared |
| Console, Markdown | a line for each kind that is above 0, declared first, naming up to 5 checks |
| HTML | the same two lines, and each row reads "not measured (declared)" or "not measured (ambient)" |
| SARIF | each check's note says which; `askback/unmeasured-total` is a `note` when only ambient checks went unmeasured |
| JUnit | test names as before; an ambient entry's message starts `ambient:`; two properties beside the total |
| Excel | two rows of the Summary sheet; it does not say which check is which |

A report written before the split, or by a `TestRunner` not given `side_effecting_tools`, has neither count. It is shown with the total alone, because "none declared" cannot
be read from it.

## A verdict read from the reply

Where no status was sent and the reply's wording settled a status check
([evaluators](evaluators.md#a-status-read-from-the-replys-wording)), the check's verdict rests on
that wording, a weaker claim than a status the agent sent. Each report says so:

| Report | What it shows |
|---|---|
| JSON | `"basis": "reply_text"` on the check (absent means `reported`); `summary.read_from_text`, the count of such checks, stated even at 0 once the reader could run; `context.status_reading`, the reader's vocabulary version (`text-reading/4` since 2026-12-19). A run in which the reader could not run writes none of the three, and the same bytes as before. `basis` is kept in `metrics_only`: it is one of two fixed words askback writes |
| Markdown | "N check(s) rest on the reply's wording, not a reported status.", and the same count beside the pass rate. Nothing from the reply |
| HTML | a READ FROM REPLY TEXT badge beside the check's verdict and on its case |
| Console | `[read from reply text] evaluator.check: passed` (or `failed`) under the case, and the count under the totals. `askback scan` repeats the count in its closing lines. Each is printed only when the count is above 0. Under a failed smoke case whose failed checks were all failed by a reading as `ASSERT`, `askback scan` prints that reading's own `why` sentence (`ASSERT_WHY` in `askback/evaluation/text_status.py`) in place of the suite's. Where the wording was read and was unclear, the case's unmeasured reason says "Read from the reply's wording: unclear, so not measured." just before the missing status, and the scan's short line starts with it |
| JUnit, SARIF | `[read from reply text]` before the check's name in the failure message (SARIF) or the failure and the case's notes (JUnit) |
| Baseline | `"basis": "reply_text"` on the case; absent reads as `reported`, which is wrong only for a baseline or report written from unreleased `main` between the reader's commit (`35c22e6`) and the one that added `basis`, a window no release falls in. A case graded on a different basis than in the baseline is listed under `basis_changes`, with both outcomes and a reason line, and is still compared like every other case: a move to fail, error or unmeasured blocks the comparison, as it does for any case |

The Excel workbook does not show it.
