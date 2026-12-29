# JUnit XML

```bash
askback --config askback.yaml eval --format json,junit --name run
# writes run.junit.xml beside run.json
```

It is redacted like every other report (`--redaction`, default `ci`). askback's own messages
name a file relative to the project, or by its name alone; the text of another library's
exception, or an agent's reply, is written as it came, and can hold a path. Added in
0.2.0.

## What each outcome means

| JUnit | askback |
|---|---|
| passed | the case passed, at least one check ran, and no critical check failed |
| `failure` | a critical check failed in any sample, a graded check failed in a case that did not pass and is not unmeasured, or the case did not pass for another measured reason |
| `error` | the case could not be run (agent unreachable, never converged), or the run is incomplete or empty |
| `skipped` | **not measured**: the case could not be judged, or no check ran |

A check's own `(unmeasured)` entry has a message that starts `ambient:` when nothing declared the check
([declared and ambient](reports.md#unmeasured-checks-declared-and-ambient)).

## Gates are in the file

The first suite, `askback gates`, holds one testcase per gate: `pass_rate`,
`critical_severity`, `suite_floor: <suite>`, `judge_degraded` when a model judge took part,
`evaluator_crashed` when an evaluator raised in any sample,
`baseline` when `--compare-baseline` was given, `unsettled_content` when a reply on a graded turn matched a case's
`unsettled_content`, or a clarifying question on one matched that or its `prohibited_content`, and `unmeasured` when `--fail-on-unmeasured`
was.

| Gate | JUnit |
|---|---|
| met | passed |
| failed, a regression included | `failure` |
| could not be judged (exit `3`): a missing floor suite, an unreadable baseline, a run in which no check reached a verdict or an evaluator crashed | `error` |
| a floor your selection left out | `skipped` |

So a run that fails only on a gate, with every case green or skipped, is not green here.
A file written without gate verdicts, which only a program calling the writer can produce
(or a run whose gating crashed), holds an `error` named `gates not evaluated`.

From Python:

```python
decision = gate(report, "askback.yaml")
write_reports(report, "reports", formats=("junit",), gates=decision.verdicts)
```

## There are more tests than cases

A case can pass while some of its checks reached no verdict, for example because the agent did not send
what they read. Each of those is listed as a `skipped` entry of its own:

```
refunds-1                                        passed
refunds-1 :: rag.groundedness (unmeasured)       skipped
refunds-1 :: llm_judge (judge degraded)          skipped
refunds-1 :: sample 2 (unmeasured)               skipped
```

`judge degraded` means a fallback graded the case because the judge you asked for failed.
The case keeps its verdict; the entry says the requested judge measured nothing.

Do not read the file's test count as the number of cases.

## A filtered run

With `--suite`, `--tag` or `--case`, the name of the file's root and of every `testsuite`
carries `[PARTIAL: ...]`, and so does the `askback.selection` property.

## When there is no file

A run that stops before grading (a bad config, no matching case) writes no report and exits
`3`. A writer that fails is logged and does not change the exit code. If your CI reads only
this file, make it fail when the file is missing, and delete old ones before the run.

## Showing it in CI

The output is tested against the Jenkins xUnit plugin's `junit-10.xsd`. JUnit has several
dialects, so that does not promise every reader accepts it.

Hand the file to your CI system's JUnit reader (in GitLab,
`artifacts: reports: junit:`; in Jenkins, the `junit` step). **GitHub Actions has no
built-in JUnit view** that we know of: it needs a third-party reporter action, which you
should pin to a commit SHA and give only the permissions it needs. This repository uploads
the file as an artifact of its `eval` job and uses no reporter, and the file has not been
checked in any CI system's viewer.
