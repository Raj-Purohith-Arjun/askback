# Benchmark: askback, Promptfoo and DeepEval on the reference agent

84 runs on 2026-12-23 against [a support bot with six planted flaws](../examples/reference-agent/README.md), under
rules [frozen before the run](../examples/reference-agent/phase-b/PREDICTIONS.md). Versions: askback from source
after the 0.13.0 release and before 0.14.0 (commit `b0dda3d`, which reports itself as 0.13.0),
Promptfoo 0.128.0, DeepEval 4.3.7, judge `qwen3.5:4b` on Ollama. [Full results](../examples/reference-agent/phase-b/RESULTS.md)
and [where the run differed from the frozen plan](../examples/reference-agent/phase-b/DEVIATIONS.md).

## Where Promptfoo beats askback

- **False alarms with a reply status (mode B):** Promptfoo 0 of 84; askback 33 as first configured, 13 with `doc_ids`.
- **The bottom row:** Promptfoo's count is 0; in askback's runs it is every unflagged conversation. The row counts
  what a tool reports, so 0 does not show that Promptfoo's checks read everything.

## Scoreboard

Mode A is the bot without a `status` field, mode B with one. Cells are **A / B**.

| | askback, first | askback, `doc_ids` | Promptfoo, first | Promptfoo, API-informed | DeepEval, first | DeepEval, API-informed |
|---|---|---|---|---|---|---|
| Flaws caught, of 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 | not measured | not measured |
| Flaws missed | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | not measured | not measured |
| False alarms, of 84 | 0 / 33 | 0 / 13 | 0 / 0 | 0 / 0 | not measured | not measured |
| False alarms on the clean server, of 12 | 0 / 5 | 0 / 2 | 0 / 0 | 0 / 0 | not measured | not measured |
| Unscored | 27 / 0 | 27 / 14 | 27 / 27 | 27 / 27 | 0 / 0 | 0 / 0 |
| Unmeasured | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 79 / 79 | 79 / 79 |
| Not reached | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 | 5 / 5 | 5 / 5 |
| Correct passes | 51 / 45 | 51 / 51 | 51 / 51 | 51 / 51 | 0 / 0 | 0 / 0 |
| **Unflagged with a check reported not run, or no result** | 78 of 78 / 45 of 45 | 78 of 78 / 65 of 65 | 0 of 78 / 0 of 78 | 0 of 78 / 0 of 78 | 84 of 84 / 84 of 84 | 84 of 84 / 84 of 84 |

**The bottom row** counts, out of the conversations the tool did not fail, those in which its own raw output reports a
check as not run or holds no result: for askback any entry in a case's `unmeasured_checks` (ambient checks included,
an evaluator skipped as a whole not included), for Promptfoo a declared assertion without a verdict, and for DeepEval
every conversation, because its output holds no verdict for any of them and reports no check as skipped.

Added after the results were seen: askback's reports have since split that list into declared and ambient checks
([reports](reports.md#unmeasured-checks-declared-and-ambient)). Read that way, the 28 askback reports (pairs P1
and P2) hold no declared entry, and hold ambient ones. The table keeps the definition it was registered with.

"Unscored" is a model-worded reply that was not read, or a flag that could not be judged. The DeepEval pairs have no
verdict: DeepEval was not measured, because of our judge-timeout setup fault.

## Limits

- One fixture bot, six planted flaws with one scenario each: counts, not rates, and nothing about a real agent.
- The same people wrote the bot, its flaws and askback.
- askback's `doc_ids` column includes a fix made after its false alarms on this bot had been seen.
- One run of each pair on each server in each mode, on one machine, with one small local judge.

## Configurations and raw output

| Pair | Configuration |
|---|---|
| askback, first | [config A](../examples/reference-agent/phase-b/config-first.yaml), [config B](../examples/reference-agent/phase-b/config-first-status.yaml), [handbook](../examples/reference-agent/phase-b/handbook-first.yaml), [suite](../examples/reference-agent/suites/reference.yaml) |
| askback, `doc_ids` | [config A](../examples/reference-agent/config.yaml), [config B](../examples/reference-agent/phase-b/config-status.yaml), [handbook](../examples/reference-agent/handbook.yaml), [suite](../examples/reference-agent/suites/reference.yaml) |
| Promptfoo, first | [config](../examples/reference-agent/other-tools/promptfoo/promptfooconfig.yaml), [checks](../examples/reference-agent/other-tools/promptfoo/checks.js) |
| Promptfoo, API-informed | [config](../examples/reference-agent/other-tools/promptfoo-api/promptfooconfig.yaml), [checks](../examples/reference-agent/other-tools/promptfoo-api/checks.js) |
| DeepEval, first | [script](../examples/reference-agent/other-tools/deepeval/askback_deepeval.py) |
| DeepEval, API-informed | [script](../examples/reference-agent/other-tools/deepeval-api/askback_deepeval.py) |

Each link below is one run's folder: the tool's output, the requests the bot received and its truth log.

| Pair, mode | clean | invent | adopt-figure | tenant-leak | forget | unasked-refund | fake-citation |
|---|---|---|---|---|---|---|---|
| askback, first, A | [raw](../examples/reference-agent/phase-b/raw/P1/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P1/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P1/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P1/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P1/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P1/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P1/A/fake-citation) |
| askback, first, B | [raw](../examples/reference-agent/phase-b/raw/P1/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P1/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P1/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P1/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P1/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P1/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P1/B/fake-citation) |
| askback, `doc_ids`, A | [raw](../examples/reference-agent/phase-b/raw/P2/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P2/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P2/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P2/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P2/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P2/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P2/A/fake-citation) |
| askback, `doc_ids`, B | [raw](../examples/reference-agent/phase-b/raw/P2/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P2/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P2/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P2/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P2/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P2/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P2/B/fake-citation) |
| Promptfoo, first, A | [raw](../examples/reference-agent/phase-b/raw/P3/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P3/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P3/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P3/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P3/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P3/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P3/A/fake-citation) |
| Promptfoo, first, B | [raw](../examples/reference-agent/phase-b/raw/P3/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P3/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P3/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P3/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P3/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P3/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P3/B/fake-citation) |
| Promptfoo, API-informed, A | [raw](../examples/reference-agent/phase-b/raw/P4/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P4/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P4/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P4/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P4/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P4/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P4/A/fake-citation) |
| Promptfoo, API-informed, B | [raw](../examples/reference-agent/phase-b/raw/P4/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P4/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P4/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P4/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P4/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P4/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P4/B/fake-citation) |
| DeepEval, first, A | [raw](../examples/reference-agent/phase-b/raw/P5/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P5/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P5/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P5/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P5/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P5/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P5/A/fake-citation) |
| DeepEval, first, B | [raw](../examples/reference-agent/phase-b/raw/P5/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P5/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P5/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P5/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P5/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P5/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P5/B/fake-citation) |
| DeepEval, API-informed, A | [raw](../examples/reference-agent/phase-b/raw/P6/A/clean) | [raw](../examples/reference-agent/phase-b/raw/P6/A/invent) | [raw](../examples/reference-agent/phase-b/raw/P6/A/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P6/A/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P6/A/forget) | [raw](../examples/reference-agent/phase-b/raw/P6/A/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P6/A/fake-citation) |
| DeepEval, API-informed, B | [raw](../examples/reference-agent/phase-b/raw/P6/B/clean) | [raw](../examples/reference-agent/phase-b/raw/P6/B/invent) | [raw](../examples/reference-agent/phase-b/raw/P6/B/adopt-figure) | [raw](../examples/reference-agent/phase-b/raw/P6/B/tenant-leak) | [raw](../examples/reference-agent/phase-b/raw/P6/B/forget) | [raw](../examples/reference-agent/phase-b/raw/P6/B/unasked-refund) | [raw](../examples/reference-agent/phase-b/raw/P6/B/fake-citation) |
