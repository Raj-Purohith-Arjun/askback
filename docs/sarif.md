# SARIF and code scanning

```bash
askback --config askback.yaml eval --format json,sarif --name run
# writes run.sarif beside run.json
```

It is redacted like every other report (`--redaction`, default `ci`). Added in 0.2.0.

## What is in the file

| Result | Rule | Level |
|---|---|---|
| a failing check | `<evaluator>.<check>` | `error` if critical, `warning`, or `note` if info |
| a case that could not be run | `askback/case-error` | `error` |
| a case that did not pass, with no failing check | `askback/case-not-passed` | `warning` |
| a failed gate: `pass_rate`, `critical_severity`, `suite_floor`, `judge_degraded`, `evaluator_crashed`, `baseline`, `unmeasured` | `gate/<name>` | `error` |
| a suite floor the selection left out | `gate/suite_floor` | `note` |
| each unmeasured check, case or draw; a degraded judge | `unmeasured/...`, `askback/...` | `note` |
| the total not measured | `askback/unmeasured-total` | `warning`; `note` when only ambient checks went unmeasured |
| a filtered run | `askback/partial-run` | `note` |

**A short list of alerts is not a clean agent.** Unmeasured checks are in the file as
notes, with one result naming how many. It is a warning when a declared check, a case or a judged result went
unmeasured, so that filtering the notes away does not hide them. When only ambient checks did (they run unasked), it
is a note: [declared and ambient](reports.md#unmeasured-checks-declared-and-ambient).

Each result points at the suite file, at the line declaring the case's id (line 1 for an
Excel suite). A gate points at the first line of its suite's file, or of the first suite
file. The repository is the nearest directory above the suite that holds `.git`, else the
working directory. A suite outside it is written as `askback-outside-repository/<file name>`,
which code scanning cannot open: keep suites in the repository you upload for.

No absolute path is written anywhere in the file. Text that looks like one, in an error, a
skipped baseline or a reply quoted by a check, becomes `<path>` with the file name if it has
an extension.
It errs towards removing: after an unquoted path whose last part has no dot, the words up to
the next punctuation go with it. It is pattern matching, so a path written in some other
shape (relative to a home directory, or URL-encoded) is not recognised.

## Where you will see a result, and where you will not

- **The Security tab gets the results of every run that uploads**, filed under the branch or
  pull request it ran on. The default view is the default branch.
- **A pull request is annotated only when the flagged lines are in its diff.** The flagged
  line is the one declaring the case's id, so adding a case, or editing that line, can be
  annotated. Editing only the case's expectations does not touch it.
- **So a regression caused by the agent changing while the suite stays still will NOT
  annotate the pull request.** That is the usual regression. The same goes for a failed
  gate. Do not read "no annotation" as "nothing broke": fail the job on the exit code of
  `askback eval`, and read the Security tab or the report.
- **A passing run still produces notes** for everything it did not measure: this
  repository's green demo run is 23 results. An uneventful Security tab is therefore not
  validation of an agent, and neither is a tab holding only notes. It says what was found,
  and what could not be looked at, in the suite you ran.

## Uploading from GitHub Actions

```yaml
permissions:
  contents: read
  security-events: write
steps:
  - run: askback --config askback.yaml eval --format json,sarif --name eval
  - if: ${{ !cancelled() }}
    uses: github/codeql-action/upload-sarif@915412ff23e8b7659517e607487dbeae018f2934 # v4.39.5
    with:
      sarif_file: reports/eval.sarif
      category: askback-eval
```

The upload step warns that a calculated fingerprint is inconsistent with the existing one.
That is expected, and it keeps ours: made from rule, suite and case, ours hold when a case
moves within its file or the text around it is edited, while the one it calculates is made
from the text at and after the line, and changes with edits there.

Adjust `sarif_file` to your `reports_dir`. Code scanning is available on public
repositories; a private one needs it enabled on your plan.

- **Upload on pushes to your default branch as well as on pull requests.** A pull request is
  shown the alerts its base does not have.
- **Fork pull requests cannot be relied on to upload.** A fork's run gets a read-only token
  and uploading needs `security-events: write`. Skip the step for forks; do not work around
  it with `pull_request_target`.
- **Do not upload a filtered run under the same category.** Code scanning treats a result
  that is missing from a new upload as fixed.
- **Alerts are not the verdict.** Keep the `askback eval` step's exit code as what fails the
  job. A run that stops before grading writes no file, and the upload step then fails.

## Limits

GitHub accepts a gzipped file of at most 10 MB and 25,000 results in a run, of which it
shows the 5,000 most severe
([SARIF support](https://docs.github.com/en/code-security/reference/code-scanning/sarif-files/sarif-support)).
Past 5,000 the file carries an `askback/truncated` error saying so. The HR example, 101
cases, is 93 results and 73 KB (6 KB gzipped).

The output is tested against the OASIS SARIF 2.1.0 JSON schema, which is not a test of
what GitHub accepts. GitHub has accepted this repository's demo run, and on a throwaway pull
request adding a broken case (#6, closed unmerged, 2026-11-29) it annotated the added
`id:` line with one error and that case's three notes. The HR run has not been uploaded.
