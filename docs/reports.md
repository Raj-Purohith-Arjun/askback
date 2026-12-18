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
