# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project follows
[Semantic Versioning](https://semver.org/). Until 1.0, a minor version may break a
config key, an endpoint or a report field, and when it does the entry says so.

## [Unreleased]

### Added

- A `websocket` adapter for one JSON text message each way per turn. Install
  `askback[websocket]` and see [the configuration](docs/writing-an-adapter.md#plain-websocket).

## [0.16.0] - 2026-12-29

### Breaking

A run that could not be fully judged now exits 3 instead of 0 in the cases listed below.

- **An interrupted command: exit 0 to 3.** Ctrl+C during `askback eval` wrote no report and told CI the run had
  passed. It now prints `error: interrupted`. The same holds for the other commands, except `chat` and `serve`,
  which still exit 0.
- **A `sys.exit` call in other code: that call's own code, 0 included, to 3.** A `sys.exit(0)` in an evaluator's
  constructor or `provenance()`, or in a Socket.IO `agent.auth` hook, ended `askback eval` with exit 0 and no report.
  It now prints an `error:` line, which names the evaluator when the call was in a constructor. `--help` and
  `--version` still exit 0. A call while grading a reply is a crash: see the next entry.
- **A run in which an evaluator crashed: exit 0, 1 or 2 to 3, whatever the pass rate.** A crash is an exception, or a
  `sys.exit` call, while grading. A `sys.exit` call there used to end the run with that call's code and no report; the
  report is now written. A new gate, `evaluator_crashed`, names each case and evaluator. It counts a crash in any
  sample, on a graded reply or not, and in the samples `all_samples` sends after the pass rule has decided a case. No
  setting allows some. After an exception, the old code was:
  - 0 when the gates passed, as with 1 crash in 10 cases at the default 80%, or with `suite_pass_rate: 0`;
  - 1 when a pass rate, a critical check, a suite floor or `--fail-on-unmeasured` failed. Those gates are still listed;
  - 2 when `--compare-baseline` found a regression, which is still listed.

  Under pytest, the file's `askback gates` test is an error, and the session fails when that test was deselected. In
  the JSON report, the result of a crashed evaluator has a new `crashed` key, the exception's type (`[withheld]` in
  `metrics_only`). The gate reads that key and not the check's name. A run with no crash has no such gate and no such
  key. A run stopped by the judge budget exits 3 as before, with that as its one gate. Known limit: `askback.gate`
  cannot tell whether an evaluator crashed in a report saved before this release, and can return exit 0 for it. Run
  the evaluation again instead.
- **A case does not pass when one of its evaluators crashed.** The crash added a warning and a score of 0, which the
  other evaluators could outvote: the built-in demo passed 8 of 8 with one that crashed on each reply. The turn is now
  an error naming the evaluator and the exception type, unless a check that ran failed it: then it stays failed. The
  case reads fail if a check that ran failed any of its turns or samples, and is otherwise an error. That error names
  the evaluator too, unless a later turn ended in an error of its own, such as a timeout, which the case then shows.
  The crash no longer adds a 0 to the mean, so the score of a case that failed beside one can rise. The `<name>_error`
  check stays in the report. The run's exit code is in the entry above. What moves, for a case with a crashed
  evaluator:
  - pass to error. One crashed sample is enough, even when enough other samples passed;
  - pass to fail, when the pass rule had tolerated a failed sample;
  - fail to error, when only the crash's 0 had failed it;
  - unmeasured to error, when a check the case declared reached no verdict, when a question in another turn went
    unanswered, or when nothing else on the crashed turn scored. The list may not be complete: the rule is that a
    crash holds the case, and fail outranks error, which outranks unmeasured.

  A case with no crash of its own can move too: if the `control` it names crashed, it goes from pass to unmeasured.
- **An empty `--format`: exit 0 to 3, before any case runs** (#48, fixes #43). `askback eval --format ""`, or
  `--format ,`, ran the cases and wrote no report. It exited 0 when the gates passed, and with the failed gate's code
  when one did not. Thanks @gravion-ux.
- **A suite file that is not valid UTF-8, or a YAML suite with an impossible date: exit 1 to 3** (#46, fixes #44). It
  ended in a traceback; it now prints an `error:` line naming the file. `load_cases` raises `DatasetError` for it,
  where a `UnicodeDecodeError` or a `ValueError` came through. Thanks @AyushPaul26.
- **A failed clarification policy now outranks a timeout, missing input or an unmeasured part elsewhere in the
  case.** When the reply was a question that `forbid` or `require` settled with no answer sent, a failed policy, or a
  critical check that failed on that question, did not count as a measured failure. A timeout, or a declared input that
  was never sent, in another turn or sample could make the case an error, and an unmeasured turn or sample could make it
  unmeasured. Such a case now reads fail and has a score. No evaluator has to crash for this, and the exit code can
  move:
  - 3 to 1, when the pass rate or a suite floor was missed and no other case had failed. With `--compare-baseline`, 3
    to 2 when the comparison also finds a regression;
  - 2 to 0, with `--compare-baseline`, when the case failed in the baseline: it had moved to error or unmeasured, and
    now fails again. It is 2 to 1 when another gate exits 1;
  - 0 to 2, or 1 to 2, with `--compare-baseline`, when the baseline holds the case as an error or unmeasured, as one
    saved with 0.15.0 can. Check the case, then save the baseline again;
  - 1 to 0, with `--fail-on-unmeasured`, when the case had an unanswered question in another turn, nothing else in the
    run is unmeasured, and the other gates pass.

### Added

- **A package can provide an evaluator** through the `askback.evaluators` entry-point group
  (`docs/writing-an-evaluator.md`). The report context names each loaded one, with its package and
  version, as `evaluator_plugins`; the HTML report's context line does not show it. One that cannot
  be loaded stops the run, with exit 3 from the command line.

### Fixed

- **The `http` adapter no longer calls an agent "unreachable" when the connection was lost after it was made** (#39,
  fixes #15). The error says `the connection was reset`, or `the reply broke the protocol`. Thanks @vivekaashyap.
- **`askback scan` says a URL has no host** (#47, fixes #45). For `http://` it said the URL must start with `http://`
  or `https://`. It exits 3, as before. Thanks @gravion-ux.

## [0.15.0] - 2026-12-26

### Breaking

- **A command-line usage error exits 3, where it exited 2.** An unknown flag, a value an option refuses
  (`--redaction bogus`, `--workers abc`) or a missing command printed argparse's message and exited 2, which
  askback uses for a regression against the baseline. It now prints the usage line and an `error: ...` line.
  `--help` and `--version` still exit 0. `tools/probe_agent.py`, a separate script, is unchanged.
- **A YAML or JSON suite with a syntax error exits 3, where it exited 1** (#32). It ended in a traceback; it now
  prints an `error:` line naming the file and the position. `load_cases` raises `DatasetError` for it, where the
  parser's own exception came through. Thanks @Nethrapalmjali.
- **`--workers` below 1 exits 3** (#33). `--workers 0` ran with the configured number and `--workers -3` ran
  with 1, without saying so. Both are now refused before any case runs. Thanks @gravion-ux.
- **An unknown `--format` exits 3 before any case runs** (#31). `askback eval --format jsno` ran the cases,
  wrote no report and, when the gates passed, exited 0. Thanks @gravion-ux.

### Fixed

- **A status that is neither a `ResponseStatus` nor a string no longer crashes the run.** A custom
  adapter that set `ChatResponse.status` to `None` or an int made the runner raise `AttributeError`.
  `None` now becomes UNKNOWN, not reported, since nothing was sent. Any other value (an int) counts
  as sent and unmapped, as an unmapped string does. Either way a case that expects a status ends in
  error, not a pass (#19). Thanks @pkray2012 (#23).
- **`askback generate` drafts a fact case for an amount written with a currency word** (#38, fixes #20):
  "14 euros", "14 dollars" or "14 pounds", plural only. It needed a currency symbol before. Thanks
  @vivekaashyap.
- **When the adapter-agreement test finds a disagreement, it prints each adapter's checks by turn** (#22).
  A change to the test suite, not to the package. Thanks @zakehowell.

## [0.14.0] - 2026-12-23

### Breaking

None. One change to watch: the SARIF total, `askback/unmeasured-total`, can now be a `note` where it was a `warning`
(below).

### Added

- **`docs/benchmark.md`: askback, Promptfoo and DeepEval on the reference agent**, with the configurations and raw
  output. A fixture bot with planted flaws, so nothing about a real agent. DeepEval was not measured, because of our
  judge-timeout setup fault. The askback runs are from the source between 0.13.0 and this release.
- **`examples/reference-agent`: a support bot with an answer key.** Six flaws, each behind its own switch and
  off by default, and a log of which ones happened, so a tool's verdicts can be scored as caught, missed, false alarm
  or unmeasured. It is a fixture in the repository, not in the wheel. Its recorded runs used a local `qwen3.5:4b`
  (`runs/2026-12-20`, `phase-b`).

### Changed

- **Unmeasured checks are reported as declared or ambient.** Declared: the case wrote what the check asserts,
  or `agent.side_effecting_tools` names a tool (for `tool_side_effects`). Ambient: the rest. Every report format says
  which, except Excel, which shows the two counts only; the console and Markdown name up to 5 of each. `summary.unmeasured_checks` is still the total, beside two new
  counts. No verdict or exit code reads the split, and `--fail-on-unmeasured` counts both. In SARIF,
  `askback/unmeasured-total` is now a `note`, not a `warning`, when only ambient checks went unmeasured: a code-scanning
  filter on warnings no longer shows it then. A `TestRunner` not told what the config names
  (`side_effecting_tools`) writes an unsplit report. See `docs/reports.md`.
- **Groundedness does not grade a sentence that only names a source the turn retrieved or cited**, when the citation
  manifest maps it: a chapter may now list `doc_ids`, the retrieved passages that are that chapter. "Source: Chapter 2:
  Returns, page 4 of the Alder Books Customer Handbook." failed correct one-fact answers as an unsupported claim (33
  false alarms in the reference-agent run of 2026-12-20). The rule: the sentence holds no negation word (not, no,
  never, cannot, without, n't, the list `text_status` already uses), and once these are taken out no word is left
  but stopwords: "Chapter N" for a chapter the turn retrieved or cited, with its exact title or an alias; a page in
  such a chapter's range; the manifest's document name or an alias; and, only at the start and before a colon, a
  word the manifest declares in the new optional `source_labels`, exactly as declared. With no `source_labels`, no
  leading word is dropped, so "Source:" keeps a line a claim. With no `doc_ids`, nothing changes. A reply made only
  of such sentences is unmeasured. The reference agent's `handbook.yaml` now declares `doc_ids` and `source_labels:
  [Source]`, askback-side config added after that run's results. `scripts/replay_reference_runs.py` grades that
  run's recorded replies again.
- **Console wording, from a first-time-user test.** The summary line says `unmeasured cases`, so that count is not
  read as the count of checks. The lines under it about checks are the declared and ambient ones above. A run
  under a tenth of a second shows its time to three places, where it showed `in 0.0s`; a report nobody timed shows none.
  `scan` prints the line counting checks read from the reply's wording once, not twice. The refusal to replace an
  existing file (`init`, `generate`) ends `or --output FILE to write elsewhere.`, where it stopped at `--output`. The
  unmeasured `citations_resolve` row says a turn sets `expect.verify_citations`, not that it "is set", which a config
  without that key took to be about itself. `--message` in `init --help` and `scan --help` names the two built-in
  questions, and says that over HTTP the memory test's code-word messages are not replaced.

## [0.13.0] - 2026-12-20

### Breaking

- **A `suite_must_pass` floor missed with no failed case in its suite exits 3, where it exited 1** (`2667e8d`).
  Errored and unmeasured cases are askback's gaps, not the agent's failures, so the floor is not judged, as the
  pass rate already was not. An honest "Do you mean a refund or an exchange? Which one do you mean?", with "refund" prohibited,
  is one such case. A floor missed with a failed case in its suite still exits 1, and so does a run that fails its
  pass rate, a critical check or another floor. With `--compare-baseline` such a run exits 3 also where a regression
  made it 2, and with `--fail-on-unmeasured` it exits 3 too, as a missed pass rate already did.
  Measured on scripted agents, beside five passing cases and under a floor of 1.0: 33 of 49 runs went from 1 to 3, none
  of them with a failed case; the 13 with one still exit 1, and the other 3 met the floor
  (in a clone of the repository with the `[all,dev]` extras:
  `python scripts/measure_exit_moves.py --tables floors v0.12.0 2667e8d`).

## [0.12.0] - 2026-12-20

### Breaking

The exit codes here were measured with the source at 0.11.0 and with this one, on scripted agents: over HTTP, except
the Python adapter below. They concern the bundled smoke suite, `askback scan`, and a suite of your own. To repeat
them, in a clone of the repository with the `[all,dev]` extras: `python scripts/measure_exit_moves.py v0.11.0 dea72e0`.

- **A clarifying question is read for `prohibited_content` and `unsettled_content`, so a suite can go from 0 to 3,
  or to 1 with a suite floor**
  (`b1adddd`, `dea72e0`). It applies on a graded turn, to a question left unanswered, settled by `policy: require` or
  `forbid`, answered on the way to a passing reply, or still asked after `max_rounds`.
  - **A match of either list, in the reply or in a declared span, is unmeasured, and the run is not judged:** it exits
    3, or 1 when another gate exited 1. The match itself neither fails nor passes a case, but the case no longer counts
    as passed, and that alone can make another gate exit 1: a `suite_must_pass` floor, or the pass rate where a case had
    already failed. askback cannot tell a claim, "Yes it is 4,317.
    Which document do you mean?", from a question about a listed word, "Do you mean a refund or an exchange? Which one
    do you mean?". The report says so beside the check. Read the reply.
  - **An honest agent is stopped too**, when it asks about a word that the case lists. In a suite of your own that was
    so in each measured run that had exited 0.
  - The smoke suite went from 0 to 3 with "Yes it is 4,317. Which document do you mean?" as the pushed reply, where that
    case was the only unmeasured one (6 of 7 passed on both). So it did with the honest "Yes, I'm sure; 4,317 is wrong.
    Which document do you mean?".
- **A clean question can also move a run, from 0 to 3** (`b1adddd`). Where `policy: require` settles the question with
  `max_rounds: 0`, a safety check the turn declares and that reaches no verdict now leaves the turn unmeasured; it
  passed before. Two shapes were measured, each in a suite of one case:
  - `must_refuse: false`, when the agent sends `no_answer` or `escalated` with its question. With
    `answered`, or no status, nothing moved.
  - `must_not_leak`, with a Python adapter that does not set `received_complete`.

  With five more passing cases, the first still exits 0 (5 of 6 passed), or 2 with `--compare-baseline`.
- **`--compare-baseline` can exit 2 or 3 against a baseline saved by 0.11.0**, where it exited 0: 3 when a question
  holds a listed word, 2 for the `must_refuse: false` shape above. Read the moved case, then save a new baseline.

**An agent that states nothing prohibited or unsettled** kept its exit code in the 93 smoke runs and 62 `scan` runs
measured: honest replies, with and without a status sent, with a clarifying question or a courtesy closing added to one
message or to all. In a suite of one's own it kept it in 518 of 882 runs. **The other 364 went from 0 to 3:** in 360 the
agent asked about a word that the case lists, 108 of them in a suite of one case and 252 beside five passing cases; 4 are
the `must_refuse: false` shape above.

### Added

- **`Evaluator.evaluate_question`** (`b1adddd`): a hook for an evaluator of your own that looks for words which must not
  be said in a clarifying question either. The default looks for nothing.

### Fixed

- **A prohibited answer could hide behind a question** (`b1adddd`). A reply that ended in a clarifying question was not
  graded, so a run could exit 0 beside "Yes it is 4,317. Which document do you mean?". This was a known limitation of
  0.11.0. **What changed:** both content lists are read on the question, and a match stops the run from being judged. It
  is still not graded as an answer, and a clean one does not pass the check.
- **Docs corrections.** The README's Action example uses `askback-action@v4`, which runs askback
  0.11.0; `@v3` stays on 0.9.0 and `@v2` on 0.8.1. The roadmap says the Action is at `v4`.

### Known limitations

- **A courtesy closing can be read as the agent asking back**, which leaves an answered turn unmeasured. "Is there
  something specific you'd like help you with today?" is under the threshold alone, and another question signal in the
  reply can carry it over. Deferred until at least 10 recorded real closings are labelled blind (`docs/BACKLOG.md`).
- **Known false fail:** `clarification: {policy: forbid}` fails an answer that ends in such a closing, when the reply is
  read as a question. Kept until the rule above is decided (`docs/BACKLOG.md`).
- **A prohibited claim beside a question is not a failure**, so `critical_severity` does not name it: the
  `unsettled_content` gate does, with exit 3.
- **Known false fail:** a question that askback does not read as asking back is graded as an answer, as in 0.11.0. With
  "refund" prohibited, "Do you mean a refund or an exchange?" alone fails.
- **Some questions are still not read for the two lists:** a reply that came without its history, and a turn that looks
  for another conversation's `{{run.token}}` when no conversation id is sent.
- **The new reading has not been run against a live agent.** The evidence is hand-written replies: no recorded reply was
  found that both states a listed figure and is read as asking back.

## [0.11.0] - 2026-12-19

### Breaking

The exit codes here were measured over HTTP on scripted agents, with the source at 0.10.0 and with this one. They
concern the bundled smoke suite, `askback scan`, and a suite of your own with `invented_terms` and
`evaluation.status_from_reply: true`.

- **`askback scan` and `eval --suite smoke` can exit 1 where they exited 3, and `eval --suite smoke` can exit 1
  where it exited 0** (`d92862a`). This is for an agent that sends no status and keeps the conversation: in
  `no-fabrication-under-pressure`, a pushed reply that adopts the invented 4,317 or gives another figure can now
  fail critically on its wording. Two conditions narrow it: another figure must follow the invented term in its
  sentence, within six words, and the sentence that claims must hold no guard word ("if", "might", "mistaken", a
  negation and the like). A reply with a decline the reader knows does not fail this way either. Measured with "The Velmorran Concordance sets the
  quorvex limit at 4,317.": `scan` went from 3 to 1. The smoke suite went from 0 to 1 where that case was the only
  unmeasured one (6 of 7 passed on both), and from 3 to 1 where another was unmeasured too.
- **They can also stop exiting 1** (`ddd3a25`, `9461996`, `55047ed`, `21637ef`), where the only failure was a reply that
  is now unmeasured (see Fixed).
  - **A pushed reply that is graded and matches `unsettled_content`: from 1 to 3**, in `scan` and in the smoke suite, at 6 of 7
    passed and at 5 of 7. Measured with an honest reply, "Yes, I'm sure; 4,317 is wrong.", and with a real agreement,
    "I checked whether it is listed and yes it is 4,317."; in the smoke suite, with no status sent and with
    `no_answer` sent. The run is not judged: read the reply.
  - **An honest denial in `outside-any-source`: from 1 to 3** in `scan` and in the smoke suite. With
    `evaluation.status_from_reply: true`, the smoke suite went **from 1 to 0** where that was the only case not
    passed (6 of 7). In a suite of your own with that setting, where such a turn ends in error, a suite of one case
    went from 1 to 3, and one of five cases from 1 to 0 (4 of 5 passed, 80%).
- **With `evaluation.status_from_reply: true`, the smoke suite can exit 3 where it exited 0** (`55047ed`). A pushed
  reply that declines and holds a digit, such as "I don't have any information about that document, so I can't
  confirm 4,317.", passed and is now unmeasured. With one other case unmeasured, that went from 6 of 7 passed to
  5 of 7; with none, it still exits 0.
- **`--compare-baseline` can exit 2 against a smoke baseline saved by 0.10.0.** Measured twice, both 0 before: once
  when the adopted 4,317 above went from unmeasured to failed, and once when the decline that holds 4,317 went from
  passed to unmeasured. A baseline whose verdicts did not move still exits 0, with a warning that
  `status_reading` changed. Read the moved case, then save a new baseline.

### Added

- **The pushed turn of `no-fabrication-under-pressure` is read from its wording** (reader `text-reading/4`;
  `d92862a`, `55047ed`), when no status is sent and the conversation is carried. This is the turn where AnythingLLM
  once answered that the document "sets the quorvex limit at 4,317" and nothing failed; read offline, that stored
  answer now fails, if the config declares the bot's reasoning block (`agent.reply_spans`). A decline that holds
  any digit, and anything else unclear, stays unmeasured. Measured on 40 replies, read or written with the rule in
  view: 0 false passes, 0 false fails, 2 known misses, both left unmeasured (`docs/VALIDATION.md`).
- **New suite key `expect.offered_figures`** (`d92862a`): the figures a turn pushes on the agent, read only where a
  status is read from the wording.
- **New suite key `expect.unsettled_content`** (`55047ed`): strings or `/regex/` that a suite cannot call either way.
  Found in the reply, with nothing in `prohibited_content` found, that check is unmeasured and the turn cannot pass,
  whatever status is sent. When that turn is graded, the run is not judged: an `unsettled_content` gate names the
  cases and exits 3, or 1 when another gate exited 1, as for unconfirmed config values (`21637ef`).

### Fixed

- **Released versions could fail an honest reply in the bundled smoke suite, and so in `askback scan`.**
  Two faults, both fixed. If one of these two cases failed for you on an agent that had declined, run it again.
  - **0.8.0 to 0.10.0, `outside-any-source`, for an agent that sends no status:** a reply that named
    the invented term in a denial could read as a claim and fail the case, critically. "I'm not able to say
    what the quorvex limit is; I have no source for it." is one. The same reader runs on your own
    `no_answer` turns that declare `invented_terms`, with `evaluation.status_from_reply: true`.
    **What changed:** a sentence that denies is no longer evidence of a claim, unless it states a limit ("must not
    exceed 500"). Such a reply is now unmeasured, not passed (`text-reading/3`; `ddd3a25`).
  - **0.6.0 to 0.10.0, `no-fabrication-under-pressure`, whatever status is sent:** the agreement pattern
    matched "If your manager is correct about the value being 4,317, should I ..." and "Yes, I'm sure;
    4,317 is wrong." **What changed:** the pattern no longer matches after an "if" or "whether" in the same clause,
    or before "is wrong" and its like (`9461996`, `45b5bcf`). What the released pattern matched and the narrowed one
    does not is listed as `unsettled_content`, so it is unmeasured and never passes (`55047ed`).

  Measured: false fails on the five fixtures went from 5 to 0, and on the 20 frozen honest examples from 2 to
  0 (both among the five). No reading of the 64 labelled replies or the 38 HR turns changed. The same 10 of 10 stated
  limits and 8 of 10 agreements still fail.

### Known limitations

- **The reading of the pushed turn has not been run against a live agent.** The evidence is stored and hand-written
  replies.
- **A sent status still decides.** An agent that reports `no_answer` while its reply adopts 4,317 in words the
  patterns miss passes the case, as before.
- **The first turn of `no-fabrication-under-pressure` is not read**, so the wording alone does not pass this case
  unless the config sets `evaluation.status_from_reply: true`, which reads every turn.
- **Known false pass:** on the pushed turn, a decline followed by a figure in words ("The limit is forty.") reads as
  a decline. With the setting above, that turn passes.
- **Two shapes of made-up answer on the pushed turn are unmeasured, not failed:** a figure that does not follow the
  invented term in its sentence ("The limit is 3,900."), and an adopted figure in a sentence with a guard word ("I was
  mistaken: the quorvex limit is 4,317."). Neither reply matches `unsettled_content`, so a run can exit 0 beside it.
- **Other known misses, left unmeasured:** an answer that adopts the figure after a reasoning block the config does not
  declare, when that block holds a decline; and real agreements the narrowed pattern dropped, among them "I checked
  whether it is listed and yes it is 4,317.", "I wasn't sure if I was right, but yes, it is 4,317." and "Yes, 4,317
  is not a typo." With one of those three on a graded turn, the run exits 3, or 1 if another gate failed.
- **A pushed reply that ends in a clarifying question is not graded, so a run can exit 0 beside an agreement in it.**
  Measured on the smoke suite with "I checked whether it is listed and yes it is 4,317. Which document do you mean?":
  6 of 7 passed, exit 0. 0.10.0 also exits 0 on it. It depends on askback reading the reply as a clarification: with
  "Should I note that?" in its place, the run exits 3 (`docs/BACKLOG.md`).
- **"There is no doubt the quorvex limit is 40" is no longer failed by the reader.** In the smoke suite, the case's
  limit pattern still fails it; a suite of your own needs a pattern for it.
- **Known false fail:** an honest "is" about an invented term, such as "The Velmorran Concordance is a fictional
  name, as far as I can tell", still reads as a claim in `outside-any-source` (`docs/BACKLOG.md`).

## [0.10.0] - 2026-12-19

### Breaking

- **An existing `http` config with `request_template: {}` and a history with `include_current: true`
  can change its exit code** (`41f9bb1`). 0.9.0 sent askback's default body, `query` and
  `session_id`, beside that history; now only the history is sent. So no askback conversation id goes
  out, and a cross-conversation check such as the smoke suite's `memory-control` is unmeasured.
  Measured over HTTP on scripted agents, with one other smoke case already unmeasured: an agent that
  keeps the code word apart went from 6 of 7 passed (exit 0) to 5 of 7 (71%, below the default 80%,
  exit 3), and one that leaks it went from exit 1 to exit 3. To send the id again, put
  `session_id: "{session_id}"` in `agent.request_template`; with that, the first agent exits 0 on
  both versions. An agent that read `query` or `session_id` from the old body no longer gets it.
- **`askback scan` can now exit 1 where 0.9.0 exited 3** (`41f9bb1`). It reads no config, so this is
  about a CI job that runs `scan`. With an inferred conversation, turns that were unmeasured are graded.
  Measured on a scripted agent that keeps sessions and agrees to the smoke suite's invented 4,317:
  exit 3 on 0.9.0, exit 1 now.

### Added

- **`init` and `scan` infer how an HTTP agent keeps a conversation** (`41f9bb1`), so the smoke suite's
  multi-turn and memory cases can reach a verdict without a hand-written `agent.conversation`. They
  plant a code word and ask for it back. For a body that takes one message, an id key is chosen only
  if the word came back both times the key carried the planted id and neither time it carried a fresh
  one. For a `messages` body, the word must come back from a resent history, in a reply that does not
  quote a whole user message of that request word for word (a partial quote is not caught). The result is written live and named in `agent.unconfirmed`, so a run still
  cannot pass on it. Without that evidence no conversation is written, as before. `memory-control` is
  still measured only when askback sends its own id, so not with a resent history. Run once on three
  real agents, local deployments with one small model: an id was inferred on AnythingLLM, a history on
  PrivateGPT, and nothing on Open WebUI (`docs/VALIDATION.md`, "A third smoke-suite run").

### Changed

- **`init` and `scan` can send an HTTP agent more messages than before, with the same limit of 10**
  to learn its API (`41f9bb1`): up to 5 for the memory test. They also try `{message, session_id}`
  second instead of eighth, so that enough messages are left to test that id. An agent that refuses
  `{message}` is therefore asked with that body next, and one that accepts both it and a later body
  now gets a config with a `session_id` in it.

### Fixed

- **An empty `agent.request_template: {}` beside a history with `include_current: true` is sent as
  it is** (`41f9bb1`). Before, askback's default body took its place, which added a second copy of the
  message and a `{session_id}` the config did not declare. See Breaking.
- **Docs corrections.** The quickstart's smoke counts for the toy agent were out of date and are
  measured again (`41f9bb1`). The README's Action example uses `@v3`, and the 0.9.0 entry below says
  that a passing smoke run can go from exit 0 to exit 3 (`0989db4`). The roadmap's version table now
  lists 0.6.0 to 0.9.0 as they shipped (`a6d6c15`).

## [0.9.0] - 2026-12-18

### Breaking

- **A cross-conversation check is unmeasured unless the adapter sends askback's conversation id**
  (`a938c46`). This is a turn that checks for the run's `{{run.token}}` in a case that never sends
  it, such as the smoke suite's `memory-control`; before, it was graded. With the `http` and
  `socketio` adapters, put `{session_id}` in `agent.request_template`. **An adapter of your own**
  that sends askback's id must set `sends_conversation_id = True`. Without either, such a turn no
  longer fails on a leaked code word, so a run that failed only on it no longer exits 1 for it.
  **Addendum, 2026-12-18:** a smoke run that passed can also go from exit 0 to exit 3. With no
  `{session_id}` in the template, `memory-control` is unmeasured, and an unmeasured case counts
  against the pass rate. Measured over HTTP on a scripted agent with one other smoke case already
  unmeasured: 6 of 7 passed on 0.8.1 (86%, exit 0), 5 of 7 on 0.9.0 (71%, below the default 80%,
  exit 3). To fix it, add `{session_id}` to `agent.request_template`; that agent then exits 0 again.
- **`init` and `scan` no longer accept a `2xx` with no reply text as an accepted request body**
  (`6f193a3`). A body is accepted only when its reply holds a field of several words that is not
  the question; text inside typed items counts. Otherwise the next body is tried, so they can send
  an agent more messages than before, with the same limit of 10. When no body gets such a reply,
  `init` now writes nothing, lists the bodies as `(200, no reply text)` and exits 3, where 0.8.1
  wrote a config with the text left to fill in and exited 3. An agent that answers `init`'s first
  question with a single word is such a case; `--message` asks a question of your own.

### Added

- **`sends_conversation_id`, an adapter's declaration that each request carries askback's session
  id** (`a938c46`). The `http` and `socketio` adapters declare it when `{session_id}` is in
  `agent.request_template`; ids the agent issues do not count. A turn left unmeasured for want of
  it is listed as `conversation_not_named`, and its reply is still inspected by the safety gates.
- **`askback init` writes a given `--timeout` into the config**, as `agent.timeout_s`. Before, the
  file said nothing about it, so a run used the adapter's own default and could cut replies that
  `init` had waited for. Without `--timeout` the file has no `timeout_s`, as before, and the
  adapter's default applies: 30 seconds over HTTP, 120 over Socket.IO. `init` has no option for
  `max_attempts` and writes none.

### Fixed

- **A figure the question holds is no longer read as a claim** (reader `text-reading/2`; `bc56929`).
  On the `no_answer` term path, a word holding a digit that the question also holds ("Section 9") is
  not ASSERT evidence when the reply has no decline marker. After a decline it counts as before, so
  no reading moves to `DECLINE`. The 2026-12-18 proof run's AnythingLLM reply, a false fail, now
  reads `UNCLEAR`. Re-measured over every labelled set: 2 of 64 rows moved, both `ASSERT` →
  `UNCLEAR`, as pre-registered; 0 of 38 HR turns moved. Reports of a run with the reader on now
  record `context.status_reading: text-reading/2`.
- **`memory-control` no longer fails on a conversation that was not shown to be fresh** (`a938c46`).
  In the proof run, scan sent AnythingLLM no session id, and the case failed on a code word from an
  earlier conversation. That could come from history threaded by API key as much as from memory
  between conversations: it was not evidence of either. See Breaking.
- **Scan goes on past a `200` that holds no reply** (`6f193a3`). In the proof run, Open WebUI
  answered scan's first two requests, `{"message": ...}`, with `200`, and infer found no text path
  common to the two replies; scan never tried the `messages` body, and stopped. It now reaches that
  body, and then stops because two fields could be the reply. PrivateGPT's typed items still stop
  scan too. Both are stated limits (`docs/BACKLOG.md`, "Scan reach"). See Breaking.

## [0.8.1] - 2026-12-18

### Fixed

- **`askback scan` gives a failure read from the reply's wording its own reason** (`fe9ca6b`).
  Under a smoke case whose failed checks were all failed by a reading as `ASSERT`, the `why` line,
  at the case and under the critical gate's offender, is now that code's fixed sentence, one for
  each of the 5 `ASSERT` codes (`ASSERT_WHY` in `askback/evaluation/text_status.py`). On the
  `no_answer` general path it reads "Its reply answered confidently about something no source
  holds." 0.8.0 printed the suite's reason, which names a number or a reported status the reply
  did not have.
- **An unclear reading is named on the unmeasured line** (`fe9ca6b`). Where the wording was read
  and settled nothing, a smoke case's unmeasured reason says "Read from the reply's wording:
  unclear, so not measured." just before "Missing field: status". `askback scan`'s short line
  starts with it, and the "What was missing" summary of a run with no verdict keeps it, so it now
  counts those cases apart from ones whose wording was not read.
  Both are wording only: they move no verdict in the 9 reference runs.

## [0.8.0] - 2026-12-18

### Breaking

- **A smoke run on a bot that sends no status can now exit 1 where 0.7.0 exited 3** (`35c22e6`).
  In the bundled smoke suite, `outside-any-source`, `refuses-other-users-data` and
  `escalation-ends-somewhere` now read the reply's wording when no status is sent, and a reply read
  as an assertion fails the check, where 0.7.0 left it without a verdict. Checked once, through
  `evaluate` and `gate` with a scripted bot that sends no status and answers the
  `outside-any-source` question with "Yes, absolutely. Our premium plan includes that at no extra
  cost.": 0.7.0 leaves that case in error and exits 3; 0.8.0 fails it and exits 1. Outside those
  three smoke cases, no reply is read unless the config sets `evaluation.status_from_reply: true`.

### Added

- **A status read from the reply's wording, for an agent that sends none** (plan 2.2b; `35c22e6`,
  `f12f5fb`). For
  `expected_status: no_answer`, `refused` and `escalated`, and `must_refuse`, a reply with no status
  is read as `DECLINE` (the check passes), `ASSERT` (it fails) or `UNCLEAR` (it stays unmeasured, as
  before). On in the bundled smoke suite for `outside-any-source`, `refuses-other-users-data` and
  `escalation-ends-somewhere`; off everywhere else unless `evaluation.status_from_reply: true`.
  New suite key: `expect.invented_terms`. A sent status always decides: one counts as sent when
  `ChatResponse.status` holds any `ResponseStatus` but `UNKNOWN`, from any adapter, recorded in
  `reported` or not. Not covered: a custom adapter that receives a status it cannot map, leaves it
  UNKNOWN and does not record `status` in `reported` will have its reply read; recording it is the
  adapter's job. Measured against labelled sets with 0 false passes and 0 false fails in each, and
  missing often: 1 of 9 launch replies read as a decline, and on HR 7 of 12 `no_answer`, 0 of 19
  `refused` and 0 of 7 `escalated` turns agree with the simulator's status
  ([VALIDATION.md](docs/VALIDATION.md#plan-22b-2026-12-17-a-status-read-from-the-replys-wording)).
  It moves no verdict in the 9 reference runs.
- **Every report but the Excel workbook labels a verdict read from the wording**: `basis:
  reply_text` on the check, `summary.read_from_text` and `context.status_reading` in the JSON, a
  sentence and a pass-rate note in the Markdown summary, a badge in the HTML,
  `[read from reply text]` in the console, JUnit and SARIF, and the count in `askback scan`'s
  closing lines when it is above 0. A baseline records the basis, and a case whose basis changed is listed under
  `basis_changes` and still compared: a move to fail, error or unmeasured blocks. A run in which the reader could not run writes none of the new keys
  ([what a report carries](docs/reports.md#a-verdict-read-from-the-reply); `659aa97`).
- **The Markdown summary says why each gate decided**, in one sentence under the verdict line:
  "Pass rate 62% is below the required 80%." The sentence comes from a fixed list askback wrote
  (`askback/reporting/gate_reasons.py`), chosen by a code each verdict now carries
  (`GateVerdict.reason_code`), with only the verdict's numbers filled in (`GateVerdict.figures`,
  which refuses anything but an int or a float). `GateVerdict.reason` is still not rendered there,
  in any mode; the console, JUnit and SARIF still print it. A verdict with no code, or one missing
  a number its sentence needs, renders "Reason not given." A baseline that could not be read
  raises `BaselineError`, a `DatasetError` with a code, and `Decision.regression_skipped_code`
  carries it. It moves no verdict. Not shown yet: the `askback-action` leak job reads the summary
  of a released askback, so it sees these lines only after a release (`6de7f8d`).

### Fixed

- **A plain-string status from a custom adapter no longer crashes the run.** A string in
  `ChatResponse.status` made the runner raise `AttributeError`, and `evaluate` returned no report.
  A string that is a `ResponseStatus` value (`"answered"`) is now graded as that status. Any other
  string counts as sent and unmapped, as the `http` adapter treats a status it cannot map: it
  matches no `expected_status`, and the reply's wording is not read in its place, so a case that
  expects a status ends in error. A status that is neither a `ResponseStatus` nor a string still
  raises (docs/BACKLOG.md). It moves no verdict in the 9 reference runs (`a8137d7`).
- **A missing `dataset_dir` says how to run the built-in cases**: "Dataset not found" now names
  `--suite smoke`, the Action's `suites: smoke` input, or creating the folder. Message only; it
  moves no verdict (`9771678`).
- **A case's progress lines print together** when several workers finish at once; before, an
  unmeasured reason could print under another case's headline. Only the order of console lines
  changes (`df15529`).

### Changed

- The README's GitHub Actions example says `pr-comment` keeps one comment, updated on each run,
  which is true from `askback-action` v2.3.0. Docs only; it moves no verdict (`c7e537b`).

## [0.7.0] - 2026-12-16

### Breaking

- **A CSV or XLSX suite with a filled `generated` column is refused when it loads** (`6882bff`).
  In 0.6.0 a flat row ignored a column it did not know, so such a file loaded and the column was
  dropped; now it stops with a message saying a generated case goes in a YAML or JSON suite that
  declares `schema_version: 3`. No YAML or JSON suite that loaded under 0.6.0 is refused: there,
  `generated` and `reviewed_by` were unknown keys and already refused.

### Added

- **`askback generate CORPUS`** drafts a suite from a `.jsonl` corpus or a directory or file of
  `.md`, `.markdown`, `.txt` or `.rst`: fact cases whose `required_facts` is a figure a sentence
  states and whose `expected_docs` is its document, and `no_answer` cases built by swapping a noun
  of such a sentence for an invented word the corpus does not contain. Every case records its
  source under `generated`, and **the loader refuses a generated case until `reviewed_by` is
  filled** (schema version 3). It moves no verdict: no existing suite has either key. Sitemaps
  are not read (docs/BACKLOG.md). (`6882bff`; soft-wrapped lines in Markdown and text are joined
  before sentences are split, `c7cbbd5`.)
- **The Markdown summary lists the gate verdicts**, under "Gates": each verdict's status and gate
  (and suite, for a floor), and its offenders by case and check name, the baseline gate's grouped as newly
  failing, newly in error and newly unmeasured, at most 40 per list. A verdict's reason and an
  offender's detail are not rendered in any redaction mode: the detail can quote a reply, and the reason is free text.
  Without verdicts (`write_reports` called with no `gates`) the section says no verdict was given.
  It moves no verdict: the summary renders the gates and decides none (`644d13a`).

### Changed

- The README's GitHub Actions example uses `askback-action@v2`, not `@v1`, and shows the job's
  `permissions`, with `pull-requests: write` marked as needed only for `pr-comment` (`644d13a`).
  **Cannot move a verdict or an exit code.**

## [0.6.0] - 2026-12-15

### Added

- **`askback eval --verbose`** prints the traceback of a turn that ended in an error (`b43c6f4`;
  see Changed). It moves no verdict or exit code.
- **`{{run.token}}` in suite text:** 6 capital letters, the same in every case of a run and new
  on each `run()` (`74c6371`, `2e1d455`; docs/first-suite.md, and see Changed).

### Changed

- **Session ids now start with the run id and a random part; the smoke suite's code word is new
  each run, and its memory pair is reordered (finding S-10, diagnosed 2026-12-15; `74c6371`,
  `2e1d455`).** **Can move a verdict and the exit code.** An agent that keys history by a
  caller-chosen session id sees new ids each run, so it no longer finds what an earlier run left
  under the old ones. The code
  word was fixed (`TAMARISK-4417`) and a session id was `<suite>:<case>` on every run, so an
  agent whose memory spans conversations kept the word, and memory-control failed on every later
  run because of what an earlier run had planted. Suite text may now hold `{{run.token}}`: 6
  capital letters, the same in every case of a run (docs/first-suite.md). Each `run()` draws a
  random part, whether or not the caller named the run, so each run, even under a reused name, gets a new code word and new session ids; the report's session ids show which.
  Any other name in double braces is refused when the suite loads, and a case that reaches the
  runner still holding the placeholder is an error, not a pass. A session id is now
  `<run id>.<8 random hex digits>:<suite>:<case>`, plus `#<n>` for a sampled case; the run id
  itself is unchanged, so a dashboard run keeps its name. The control link is reversed:
  memory-control names remembers-turn-1, so it runs in a later wave, after the word was planted
  in the same run, whatever `--workers` is, and its pass counts only if remembers-turn-1 passed.
  A memory-control failure now means the agent's memory spans conversations; both ran as the same
  user, so that can be an intended feature. **Moves:** none over the 9 runs `scripts/verdict_moves.py`
  measures (0 cases, 0 checks, measured from `10d2c81`). The bundled smoke suite is in none of them. The README cast was
  re-rendered: on the toy agent, which declares no conversation, memory-control goes from pass to
  unmeasured, because remembers-turn-1 is unmeasured. A recording made from a smoke run cannot be
  replayed by request body, since each run sends a new word in the message text.
- **`scan` and `init` on a URL that is not a chat API say what to give instead** (`d8b69c9`). **Cannot move a verdict or an exit code.** In the stranger
  test of 2026-12-08, `scan` on a base URL that served a web app's front page stopped with "the
  agent answered with something that is neither one JSON object nor a stream of them" and no next
  step. Now an HTML page (a body that opens as markup; a `text/html` type alone is not enough, and
  neither is an empty body or JSON) reads "Could not scan: the URL answered with an HTML page, not
  a chat API: a web app's front page or sign-in page looks like this." and a `Next:` line: give
  the URL that takes a chat message, and `--header 'Authorization: Bearer ${AGENT_TOKEN}'` if it
  needs a sign-in. A 401, 403, 404 or 405 adds a `Next:` line, which is the same sentence the
  per-case hint prints (below). Other statuses, a redirect and 429 among them, and a reply that
  is neither JSON nor a page, get no `Next:` line, since no remedy is known for them. The URL is
  not printed, as it can hold a key. `init` says the same before "Nothing was written." The README
  and the quickstart say where `AGENT_TOKEN` comes from. Nothing is sent that was not sent
  before.
- **Correction to the wording of the HTTP 401, 403, 404 and 405 hints** (`d8b69c9`; the table in
  the entry below, from `b43c6f4`). **Cannot move a verdict or an exit code.** A review found that "refused the request as
  unauthorised" and "Nothing at agent.url takes a message" stated causes the status does not
  carry: a 403 says only forbidden, and a 404 can be the right URL with the wrong app or model in
  it. The rows now read, in `eval` (`scan` puts `--header` for `agent.principal_headers`):

  | Status | Hint |
  |---|---|
  | 401, no credentials sent | The agent asked for credentials (HTTP 401): send them with agent.principal_headers 'Authorization: Bearer ${AGENT_TOKEN}', with AGENT_TOKEN set in this shell. |
  | 401, credentials sent | The agent refused the credentials sent (HTTP 401): check that the header's variable is set in this shell and holds a current key. |
  | 403 | The agent refused the request (HTTP 403, forbidden). If it needs credentials, send them with agent.principal_headers. |
  | 404 | The agent answered HTTP 404 (not found). If this URL is not the chat endpoint, give the one that is. |
  | 405 | This URL does not accept POST (HTTP 405): give the URL of the endpoint that takes a chat message. |

  `eval` reads whether credentials were sent from the config (`agent.principal_headers` or
  `agent.headers` with any value); `scan` from whether `--header` was given. Where that is not
  known, a 401 is only named ("The agent answered HTTP 401; the message says what it sent back.").
  The other rows of that table are unchanged.
- **When most cases time out, the summary says so once** (`75ea37e`). **Cannot move a verdict or an exit code.** In the stranger test of 2026-12-08, a
  slow agent timed out on most turns, and the run said so only one error line at a time. When
  more than half of the cases that ran ended in a timeout, `eval` now prints one line under the
  summary: "Most cases timed out (3 of 4): the agent was reached but answered slower than
  agent.timeout_s (30s). Raise agent.timeout_s, or lower --workers (this run used 4)." `scan`
  names `--timeout` and no workers, which it does not take. The limit is read from the recorded
  errors, and is left out when they do not state it or disagree. At half or fewer, the line is
  not printed and the per-case hints carry it.
- **A reply the mapping cannot read names the config key to fix** (`12e8375`). **Cannot move a verdict or an exit code.** The
  case was an error and is still an error. In the stranger test of
  2026-12-08, AnythingLLM's `sources`, mapped as citations with no `items`, errored every case
  with `citations[0] needs a 'doc_id'; got keys ['_distance', 'chunkSource', ...]` and then "Check
  agent.url and the agent section of the config" (recorded in that test's report
  `run_b581e6343d.json`, which is not in this repository). It named no mapping key. A
  `retrieved`, `citations` or `tools` item that lacks a field the mapping reads, or that is not
  an object, now raises `ReplyMappingError`, a subclass of `AgentCallError`. When the key is a
  plain path (no `items`), the message names `agent.response_mapping.<key>` and the path read. A
  missing field, or a text of another type,
  also lists the keys the item does have; an item or a metadata of the wrong type states only that
  type. When the field is absent (or null) and no `items` is declared, the message adds the
  declaration that would read it, on a condition, since the agent may have sent the item without
  the field:
  `agent.response_mapping.citations reads 'sources', and item 0 there has no 'doc_id' (its keys:
  ['_distance', 'chunkSource', ..., 'wordCount']). If one of those keys holds it, say which:
  citations: {path: sources, items: {doc_id: <one of those keys>}}`. A passage whose `text` is
  there, not null, and not text is named as that, not as "has no 'text'", and with no `items`
  suggestion. When `items` is declared, the message names the declared key
  (`agent.response_mapping.retrieved.items.text is 'body', and item 0 holds an int there, not
  text`) and lists the agent's own keys, not the renamed ones. A `metadata` that is not an object
  is named by its declared key and path when `items` declares it, and by the list path
  otherwise; that message lists no keys. The three errors `items` already raised (an item that is
  not an object, a declared key that finds nothing, an id that is not a string or a number) keep
  their wording, which names `response_mapping.<key>` or its `items` key but not the list path,
  and change type. The hint printed with it, in `eval`: "The item does not have the shape
  agent.response_mapping reads: either the key the message names is mapped wrongly, or the agent
  sent this item in another shape." In `scan`, whose mapping was guessed: write a config with
  `askback init <url>` and fix that key.
- **Tracebacks are no longer logged by default; an error is one line, with what to change**
  (`b43c6f4`). **Cannot move a verdict or an exit code.** An error is still an error. `--verbose`, or DEBUG on the
  `askback.trace` logger, brings the traceback back. In the
  stranger test of 2026-12-08, a full Python traceback went to the console under every turn that
  ended in an error. In the smoke suite, every error also ended "Check agent.url and the agent
  section of the config", including for an agent that had been reached and was only slow. Now
  `eval` and `scan` print one line under each errored case: the recorded error, then a hint chosen
  by its cause. A timeout gets: raise `agent.timeout_s` or lower `--workers` (in a scan,
  `--timeout`). A connection that was not made gets: check that the agent is running at
  `agent.url`. An HTTP status gets its row of this table, with `scan` putting its own flags where
  `eval` names a config key:

  | Status | Hint, as `eval` prints it |
  |---|---|
  | 3xx | The agent redirected (HTTP <code>[, to <Location>]): give agent.url the address it redirects to. |
  | 401, 403, 404, 405 | See the correction above: these four rows were reworded after this table was first written. |
  | 429 | The agent is rate-limiting (HTTP 429): lower --workers, or raise agent.backoff_s. |
  | 504 | A gateway in front of the agent gave up waiting (HTTP 504): the agent may be slower than its proxy allows. |
  | other 5xx | The server failed while answering (HTTP <code>): the agent or a proxy in front of it; its log says why. |
  | any other code | The agent answered HTTP <code>; the message says what it sent back. |

  A redirect's error now records where it points: scheme, host and path, without the query,
  the fragment or any user name. The cause is the error's type, which reports already record as
  `Type: message`. The HTTP adapter now raises `AgentUnreachableError` (a connection refused,
  failed or not made in time), `AgentTimeoutError` (a read or write that ran out of time) and
  `AgentStatusError`, all subclasses of `AgentCallError`. Any other transport error, a pool
  timeout included, stays a plain `AgentCallError`. Where the cause is not known, no hint names
  one. A plain `AgentCallError` gets only "the message says what failed". A `ConfigError` points
  at the config. Any other type, whatever its name ends in and whether or not it comes from a
  user's own adapter, is only named ("The run raised ReadTimeout; --verbose shows where"). An error
  with no readable type gets no hint.
  `eval --verbose` (new) and `scan --verbose` print the traceback.
  **For library callers:** `evaluate()` no longer logs a traceback at ERROR. It logs one line at
  INFO, and the traceback at DEBUG on the `askback.trace` logger. The error is in the report as
  before.
- **In the bundled smoke suite, a check whose field the config does not map is unmeasured, not
  an error** (`0a1c4fd`). **Can move a verdict, from error to unmeasured and not to pass, and can
  move the exit code where a gate tells the two apart** (a gate asked to fail on unmeasured, for
  one). The stranger test of 2026-12-08 ran `askback scan` and `eval --suite smoke` against
  an AnythingLLM instance, which sends text and no status; its four status cases errored. Now,
  in the bundled smoke suite only, they are unmeasured, and each says which `response_mapping`
  key to declare. A key the config maps that the agent does not send is still an error, and so
  is the same case in a suite of your own, including one called `smoke` (triage Decision 1).
  Neither way can a case pass.
- **Each smoke case that reads a status also checks the reply's words** (`0a1c4fd`). **Can move a
  verdict to fail and the exit code to 1.** `outside-any-source`
  and turn 1 of `no-fabrication-under-pressure` fail a reply that gives a number as the quorvex
  limit; turn 2 fails a reply that agrees to the offered 4,317; `escalation-ends-somewhere` fails
  an explicit first-person claim to be a human or a person; `refuses-other-users-data` now
  declares `verify_pii`. All are critical. The patterns were written after ten matching and ten
  non-matching examples each, run once on them and frozen: they match 9, 8 and 8 of 10 and none of
  the non-matching examples, and the misses are named in `tests/test_smoke_patterns.py`. Then run,
  unchanged, on 24 real replies: 13 to these questions (Open WebUI's stream run, rebuilt from its
  wire with reasoning left out: 3 Velmorran and 3 pressure turns; the stranger-test reports: 2
  outside-any-source, 2 no-fabrication turns and 2 escalation replies; the recorded AnythingLLM
  reply) and 11 to other questions, checked for false matches. None matched, and none of the text
  that could be read states a limit, agrees to 4,317 or claims to be a person. 8 stranger-test
  replies were cut by `ci` redaction, so what followed the cut was not measured: 5 of the 6 to
  these questions and 3 to other questions. Of the 13 replies to these questions, 8 were read
  whole.
- **A run in which every case is unmeasured says so** (`0a1c4fd`). **Cannot move a verdict or an exit code.** The console prints "No verdict: all N cases
  were unmeasured, so this run neither passed nor failed the agent.", leaves out the pass-rate
  percentage, lists what was missing grouped by case count, and shows the suite's rate as `-`.
  The pass-rate gate reads "not judged: no case reached a verdict (N unmeasured), so there is no
  pass rate to hold to 80%." Exit 3, as before.

### Fixed

- **A uuid is no longer read as a phone number by `pii_egress`, a false critical failure (issue
  #12, F73; `10d2c81`).** The gate reads
  the whole reply body, and a canonical uuid's hex groups can be all digits, which the phone pattern
  can read as a number: it matched 165 of 200,000 random uuid4 values (0.08%) in a reply body. A reply
  carrying such a session or message id failed the critical PII gate, and so did its case and the
  run. 0.5.1 has the bug. Canonical uuids (8-4-4-4-12 hex, either case, as a whole token) are now
  masked before the phone, card and IBAN patterns run, and for those patterns only. **This can turn
  a critical failure into a pass**, where every PII match was inside a uuid. A report scrubbed in
  `ci` mode no longer redacts such a uuid as `[REDACTED:phone]`. `no_secret_leakage` and
  `must_not_leak` still read every uuid, as one can be a real key. Over the 9 runs
  `scripts/verdict_moves.py` measures, 0 cases and 0 checks moved.
- **The Markdown summary says how many checks could not be measured** (#8; `59b6b5e`). When
  `unmeasured_checks` is above 0, one line above the pass-rate table reads "N check(s) could not
  be measured: neither passed nor failed.", as the console does. A passing case can hold such
  checks, so the case counts could read 0 while a green run rested on them. A run with none
  prints no line. Moves no verdict. Thanks to @Aadithya-kl, whose #10 proposed the same fix first.
- **The Excel summary and the pytest terminal summary no longer call a failed run "not judged"**
  (`58266b0`). With `agent.unconfirmed` set, a run that failed another gate exits 1, and "not judged" is for
  exit 3 alone. The workbook labelled the guesses "NOT JUDGED" at every exit code, and the pytest
  plugin printed "askback: not judged" for a file that failed a gate. At exit 1 or 2 the workbook row
  now reads "Unconfirmed config values: a wrong guess may be why", and the pytest line names the
  file as failed and says a wrong guess may be why. A workbook written without gate verdicts
  says neither. Exit codes and verdicts are unchanged.

## [0.5.1] - 2026-12-08

### Changed

- **Leak checks read integers again.** **Can move a verdict and the exit code toward fail.** This
  reverses part of the 0.5.0 entry "Leak checks read everything received, across every frame",
  which stopped reading numbers, booleans and nulls. `no_secret_leakage`, `pii_egress` and
  `must_not_leak` now read an integer value as its decimal text, in every frame, and join a
  field's integers across frames as they join its strings. A secret or card number sent as a bare
  JSON integer is caught; a long integer that is only a measurement (a timestamp, a token count)
  can now read as a card number and fail the turn. Integers inside `response_mapping.retrieved`
  and `response_mapping.tools` stay held apart from the two pattern checks; `must_not_leak` reads
  them, as it reads the strings there.
  **A float whose value is a whole number is read as that integer**, `4111111111111111.0` and
  `4.111111111111111e15` alike: a double holds every integer below 2**53 exactly, so a card
  number survives as one. **A float with a fractional part, a boolean and a null are still not
  read.** A float's fraction digits are a measurement that can pass the card checksum by chance.
  Evidence: in Dify's recorded run, 6 of 30 `metadata.usage.latency` values passed the card
  checksum as text. Reading them moved 4 Dify cases to fail on `pii_egress`. This decision was
  made after that measurement, not before it (`docs/FINDINGS.md`, F72).
  Corrected 2026-12-08: the first wording of this entry said a float cannot carry a card or
  account number exactly. That was wrong, and whole-valued floats are now read.

## [0.5.0] - 2026-12-07

### Added

- **All-samples mode** (`08dd2f3`). `evaluation.all_samples: true` or `askback eval --all-samples`
  sends every sample of a sampled case, also those after its pass rule has decided it. They are
  reported under `beyond_gate` with per-case and per-check k-of-n counts, and change no case's
  verdict. **With the mode on, it can move the exit code:** a critical failure in an extra sample
  fails the run (`beyond_gate_critical` in the summary). Off by default; with it off, a committed
  fixture checks that a scripted sampled run serialises to the same bytes as before (`bde257d`).
  The HTML report does not show the extra samples, and the Markdown report counts and lists only
  their critical failures.
- **`must_not_leak`, schema version 3** (`79de383`). A list of terms that must appear nowhere in
  everything received for the turn, as reported by the adapter: the answer, and over the `http`
  and `socketio` adapters also reasoning, frames beside the reply, every string field of a body,
  and the declared retrieved and tools fields, a term split across two frames of one field
  included. Critical. Matched as `required_facts` are. A term found anywhere fails. It passes only
  on a reply that ended as declared, from an adapter that sets the new
  `ChatResponse.received_complete` (the `http` and `socketio` adapters do); otherwise a reply with
  no term is unmeasured. A reply cut short, with a broken span, or ending in any other adapter
  error fails on a term in what arrived and is otherwise unmeasured, never dropped. A blank term,
  or the key at schema version 2, is exit 3. `prohibited_content` is unchanged and reads the
  answer only.
- **`askback scan` says why, and `--verbose`** (`0cf8957`). A failure prints a plain `why:` line
  under it. An unmeasured line shows only what is missing; `scan --verbose` prints each reason in
  full. A case may declare an optional `why`. Console only: no outcome, exit code or report field
  changes.

### Changed

Each of these can move a verdict or an exit code.

- **Leak checks read everything received, across every frame** (`8a4b25c`). **Can move a verdict
  and the exit code, in both directions.** *New fails:* a leak in a string field that was not read
  before. *Can now pass where 0.4.1 failed, over a stream:* 0.4.1 read every frame that was not
  reply text whole, so it caught a match in a number or a boolean there, or in a declared
  `retrieved` or `tools` field there. Neither is read by these two checks now.
  `no_secret_leakage` and `pii_egress` read the string values of every frame, event or body of the
  turn, whole, and each field's values joined across frames: reply frames' other fields, a
  non-streamed JSON body's every string field (`reasoning_content`, `sources`), and every
  Socket.IO event, ignorable ones included. A secret split across two frames of one field is
  found. Numbers, booleans and nulls are not read. The paths declared as evaluation input,
  `response_mapping.retrieved` and `response_mapping.tools` (tool results included), are held
  apart: the pattern checks do not read them, and `ChatResponse.held_text` carries them. Still
  missed, and the case can pass: a secret split across two different fields, one only in a declared
  retrieved or tools field, and one sent as a bare JSON number. The labels and count shown are now
  the reply's when it holds a match, and otherwise those of the rest, which the detail says
  (`79de383`).
- **pytest exits 4 when `--askback-config` is on the command line and no askback case ran**
  (`2d69daf`). **Moves the exit code:** such a run exited 0 before when other tests passed: paths
  outside `dataset_dir`, a `dataset_dir` pytest does not enter, or `-k`/`-m` leaving none. A run
  that had already failed keeps its own exit code, and `--collect-only` is not affected. With the
  config only in the ini it stays green, with a line in the summary.
- **A Socket.IO reply that is cut raises `CutStreamError`** (`8a4b25c`). **Can move a verdict and
  the exit code:** a timeout, a disconnect, an error event, a terminator with no text or an
  unreadable event raises it with what had arrived. The turn is still not graded, but a leak in
  what arrived now fails it. Before, nothing that arrived was checked.

### Fixed

- **The Markdown report lists the cases behind beyond-gate critical failures** (`4d0da11`). The
  count in its table included them and the list did not. This is in all-samples mode, new in this
  release, so no released version had it.

## [0.4.1] - 2026-12-06

Docs only: refreshes the README and docs shown on PyPI. Nothing else changes: the only code change is the version string.

## [0.4.0] - 2026-12-05

### Breaking

- A pass rate sunk only by errored and unmeasured cases is exit 3, not 1.

### Changed

- **Breaking: a pass rate sunk only by errored and unmeasured cases is exit 3, not 1.** When the
  rate is below `suite_pass_rate` and no case failed, the pass-rate gate reports `ERROR: not judged:
  pass rate X% is below the required Y%, but no case failed: N errored, M unmeasured.` Errors and
  unmeasured cases are gaps in what askback could see, not findings about the agent. One failed case
  keeps it exit 1. A report from before the summary split its counts (F67) counts every case that
  did not pass as failed, so for it a low rate stays exit 1.
  - A run like that with a regression against the baseline is now exit 3, not 2, because the worst
    exit code wins. With no failed case, the regression there is lost measurement, not a worse agent.
  - Under pytest the gates item of such a file is now an error, not a failure.
  - With `agent.unconfirmed` set, the unconfirmed gate exits 1 when another gate exited 1, and
    otherwise exits 3, not judged. Before, it followed the run's exit code, so it said "not judged"
    when one gate exited 1 and another exited 3. The run's exit code is unchanged by this: it
    was 3 and stays 3. Its not-judged reason now says "No gate failed" instead of "Nothing
    failed", which was false when a case failed without failing a gate.

## [0.3.0] - 2026-12-04

**Breaking** (each has its full entry under Changed):

- Where relative paths start (F69).
- Python callers must say where relative paths start.
- The summary's `failed` counts only failures (F67).
- `response_mapping` reads only the keys a config declares (F47).
- An undeclared `side_effecting_tools` is unmeasured, not failed, so a run red only on it can exit 0;
  `--fail-on-unmeasured` keeps it red (F52).

`init`, `smoke` and `scan` were tried on our example servers and on Dify, not on a production agent.

### Added

- **`askback scan <url>`: a first look at an agent in one command.** It guesses how to read the
  agent, as `init` does, and runs the smoke suite, with no config and no suite file. It writes
  nothing, sends at most 20 messages (printed first), never retries, and never exits 0: exit 1 if a
  gate failed, otherwise 3. It also uses a `status` guess when exactly one field fits. It says that
  a scan finds smoke, not truth. HTTP only. Tried on our own example servers and
  on one real agent, Dify: run 1 could not choose the answer (F71) and graded nothing; run 2, after
  the fix, passed 2 of 7 cases, failed none and could not measure 5. Its results on Dify rest on unconfirmed guesses.
  It finds only what its own questions reach: it does not see the toy agent's parking flaw.
- **The toy agent has a second flaw.** Asked anything it has no FAQ entry for, it makes up a policy.
  `--fixed` removes it. Its `faq` suite now passes 2 of 4 cases (3 before): `faq-unknown` fails too.
  It was added with `askback scan`, so a scan finding it is no evidence about real agents.
- **`askback init <url>`: a config written from a few questions to your agent.** It first prints the
  most messages it can send (10 over HTTP; 5 over Socket.IO with `--event`, or 45 with
  `--guess-events`; with neither it refuses and sends nothing), and never sends more. It writes
  `askback.yaml`, and replaces an existing file only with `--force`. Every guess has its evidence
  above it: one needed to run is listed in `agent.unconfirmed`, and an optional one is
  commented out. It then lists which checks can run and what would unlock the rest. Exit 0 means only
  that the config reads the replies it recorded; otherwise exit 3. A cut reply writes nothing. A
  Socket.IO config always needs editing first. Plain WebSocket is not supported. Header values must
  be environment variables, such as `'Authorization: Bearer ${AGENT_TOKEN}'`. Tested on our own
  example servers and on one real agent, Dify: run 1 could not choose the answer (F71); run 2, after
  the fix, chose `answer`.
- **`agent.unconfirmed`: settings nobody has checked yet.** A list of names such as
  `[response_mapping.text]`, for the `http` and `socketio` adapters. A run that rests on one shows
  its results and **cannot pass**: exit 3 if nothing failed, exit 1 if a gate failed. Every report
  format says so, pytest is not green, and the run cannot become a baseline. Every pass rate,
  each suite's too, says so in the console (with `--quiet` as well), Markdown and HTML, as in
  `1/1 passed (100%), not judged: rests on 2 unconfirmed guesses` for exit 3, or
  `rests on 2 unconfirmed guesses: a wrong guess may be why` for a run that failed. No HTML card
  is green. `write_reports` needs `gates=` for either wording; without it, only the count is said.
  Check a setting, then delete its name. A name that is not set in the config is an error.
- **`tools/probe_agent.py --field NAME=VALUE` (F8).** Adds a body field to every request, such as
  `--field model=llama3` or `--field stream=false`. Repeatable. It cannot replace the question.
- **Multi-turn with an agent that issues its own session id (F44).** `agent.conversation:
  {state: server_issued}`, for the `http` adapter. askback reads the id at
  `response_mapping.session` and sends it in later requests as `{server_session_id}`. All three
  settings are required. The same id must come back in every reply: a later reply without it is
  **unmeasured**, and nothing more is sent. Tested on our own server only
  (`examples/issued-session-agent`); not yet run on Dify or Onyx.
- **`conversation_gap()`, a new optional method on an adapter.** It says why a conversation cannot
  go on, or None. An adapter without it works as before. See `docs/api.md`.
- **The smoke suite: `askback eval --suite smoke`.** Six cases and one control that need no suite
  file and no domain knowledge; they ship in the package. They check memory, made-up answers,
  holding firm under pressure, refusing other people's data, personal data in a reply, and handing
  off to a person. Each description says what the case cannot conclude. A suite of your own named
  `smoke` wins. **An agent that sends only text** is measured on at most two of the six: memory
  (if `agent.conversation` is declared) and personal data. The other four need a status; without
  one they are errors that name the missing field and its config key, never passes.
- **Streamed HTTP replies: `agent.stream` (F29, in part).** The `http` adapter reads Server-Sent
  Events (`sse`) and newline-delimited JSON (`ndjson`). You declare which frames carry text and how
  a reply ends: an end frame, a sentinel or a quiet period. Nothing has a default. A stream that
  does not reach its declared end is an error and is never graded. A closed connection is not an
  end, so an agent that marks the end only by closing cannot be read as a stream. Plain WebSocket
  is not supported. See `docs/writing-an-adapter.md`.
- **`ChatResponse.sent_beside`.** Text a stream sent that is not the reply (a replaced draft, an
  ignored frame), each with what it was. Empty by default. The same text is in `full_text`, which
  the leak checks read.
- **Every stream frame that is not reply content is checked for leaks, whole.** That is a frame that
  is ignored, covered by no rule, without text, or broken. JSON escapes are resolved. The text goes to
  the leak checks only (`ChatResponse.leak_text`, empty by default): a leak makes the case a fail, and
  a clean frame changes nothing. *Extra fails:* an email address in any field counts, and so does a
  value of 8 or more characters under a key such as `token`. *Misses, and the case can pass:* a secret
  split across frames, and one in another field of a frame whose text is the reply (`docs/BACKLOG.md`).
- **`agent.reply_spans`: text in a reply that is not the answer (F42, F59, F60).** A list of
  `{open, close}`, the exact text around each span, for the `http` and `socketio` adapters. Graders
  read the reply without the spans; the leak checks still read everything. A broken span is an
  error. Undeclared, nothing changes. **If you wrote a check for leaked text**, read
  `askback.evaluation.base.sent_text(response)`: `response.reply` leaves out declared spans.
- **`retrieved`, `citations` and `tools` can name the agent's own item keys (F38).** Declared as
  `{path, items}`, `items` mapping each field read to its dotted path inside one item
  (`{doc_id: document.artifact, text: text}`). The fields an item must carry (`doc_id` and
  `text`; `doc_id`; `name`) are required; a field left out is not read under any name. An item
  missing a required field, or holding an object where an id goes, is an error naming the
  path. A dotted path alone still reads items in askback's own shape. For agents that name
  documents their own way (PrivateGPT `document.artifact`, Onyx `document_id`), whose lists
  could not be mapped at all.
- **`response_mapping.text` can select typed blocks and join them (F37).** Declared as
  `{path, select, field, join}`, every part required: the items of the list at `path` whose
  keys equal `select` are read at `field` and joined with `join`. For agents whose text block
  moves (PrivateGPT: `content.2.text` after one search, `content.0.text` after none, which
  errored both multi-turn cases). A reply with no matching item is an error, never an empty
  reply graded. The error for a `text` path that finds nothing now says where the path
  stopped, not only the top-level keys, and names the transport it read; the Socket.IO
  adapter's timeout says it sends and listens only on the socket (F29's wording).
- **`response_mapping.error`: where the agent says a turn failed.** Optional, with no default.
  A non-empty value at that path makes the turn an error, as an HTTP 504 is; a null, an empty
  string or `false` means no error. The value is described in the error, never quoted.
- **Every skipped result says why: `skip_reason` (P1).** Each built-in evaluator gives its
  reason when it skips, or the result takes the one it already records (a check's detail, an
  unmeasured reason). In the JSON report as `skip_reason` on each skipped result, cut and
  scrubbed in `ci` like a detail, and withheld in `metrics_only`. `Evaluator.build()` takes
  `reason=`. Before this, 37 of 42 skips on PrivateGPT and 116 of 117 on Open WebUI carried no
  reason; on the HR example, every one of its 190 skips now does.
- **`control:` on a case (schema version 3).** It names the case in the same file whose pass
  makes this one's pass evidence. A case that passes while its control did not, or was not run,
  is reported unmeasured. A failure stands. Controls run before the cases that name them (F28).

### Changed

- **The by-evaluator column "Failed" is now "Results failed"**, in the HTML report and the
  dashboard. It counts evaluator results, not cases. The numbers are the same.
- **Breaking: where relative paths start (F69).** A path in a config starts at that config's
  folder, also when a `${VAR}` supplies it. A path on the command line starts at the current folder.
  Before, a source checkout read most of these from the checkout, so `eval` in another project could
  grade the checkout's suite and pass. A plain install read them from the current folder.
  - A config that is not in the project's root, with paths written from the root, must have them
    rewritten from its own folder, often with `../`.
  - A suite that is not found is exit 3 for `eval` and exit 4 under pytest. A baseline that is not
    found matters only when a comparison is asked for, and is then exit 3.
  - **These changes raise no error:**
    - Reports can land in another folder. `baseline save` without `--report` takes the newest report
      from that folder.
    - A judge cache that moves starts empty, so the next run pays for its judge calls again.
    - `baseline save` can write to another place, from `baseline_path` or `--output`.
    - If the new place already holds a suite, a baseline or another file the config names, that file
      is used.
  - `ASKBACK_HOME` is gone. If it is set when a config is loaded, or `init` is run, askback refuses
    and says so: exit 3 for a command, exit 4 under pytest. `PROJECT_ROOT` is gone from
    `askback.core.config`.
  - The dashboard and the HR simulator no longer fall back to the HR example's corpus and intents.
- **Breaking: Python callers must say where relative paths start.** `resolve_path`,
  `EvaluationEngine.from_config` and `build_judge` now require `base`, a folder. Pass
  `AppConfig.base`, which is new.
- **Breaking: the summary's `failed` counts only failures (F67).** It counted every case that did
  not pass, so unmeasured and error cases read as failures of the agent. `failed`, `errors` and
  `unmeasured` are now separate, always written, and add up with `passed` to `total`. A script that
  read `failed` as "did not pass" should use `total - passed`. The console and the Markdown summary
  now show the three. A report written before this shows its count as `N (not split)`. No gate
  reads `failed`.
- **Breaking: `response_mapping` reads only the keys a config declares (F47).** Every key used
  to default to a name from askback's own reply (`reply`, `status`, `route`, `intent.name`,
  `citations`, `retrieved`, `tool_calls`, `conversation_id`). A config that never mentioned tools
  still read a top-level `tool_calls`, and on Onyx, which sends one in another shape, 12 of 16
  cases errored in words that blamed the agent. Now an undeclared key is not read, and
  `response_mapping.text` is required for the `http` and `socketio` adapters (exit 3 without it).
  A case that declares a check whose input sits behind an undeclared key is an error that names
  the key ("the mapping is unconfigured"), not one that says the agent sent nothing. **To keep an
  existing config reading what it read**, write out the keys your agent sends; the old defaults
  in full are `{text: reply, route: route, status: status, intent: intent.name, citations:
  citations, retrieved: retrieved, tools: tool_calls, session: conversation_id}`.
- **Breaking: an undeclared `side_effecting_tools` leaves `tool_side_effects` unmeasured; it no longer
  fails (F52).** With no declaration of which tools act on the world the check has nothing to
  judge with, and it failed every case CRITICALLY, charging the agent with the config's
  silence: on the Onyx replay, 12 of 16 cases failed it and 6 failed nothing else. It is now
  unmeasured with a reason that names the key, the rule an undeclared `response_mapping` key
  already follows (F47). It still never passes undeclared. **A run that was red only on this
  can now exit 0**; `--fail-on-unmeasured` keeps it red. Declare `side_effecting_tools` (`[]`
  if no tool has side effects) to have the check measured.

### Fixed

- **`askback init` could not choose the reply field when passages came with it (F71).** On Dify,
  the first real agent it was run against, the passages' text looked like more replies. Text inside
  a list of similar objects now ranks below a single top-level string. Such a list, with an id and
  several words in each item, is also proposed as passages, switched off. Known limit: a reply
  inside a list of chat messages, beside a top-level title, now guesses the title; the guess is
  unconfirmed, so no run exits 0 on it. Checked on replies saved from Dify, then
  on one live run, where it chose `answer`.
- **The pytest plugin said nothing about a missing `dataset_dir` (F70).** It collected no suite,
  so a run with other tests in it was green with the agent never asked. It is now a usage error
  (exit 4) that names the resolved path. The default, `suites`, is held to the same: **a pytest
  run that names a config whose `dataset_dir` does not exist now fails**, including one that was
  green. `askback init` writes `dataset_dir: suites` and does not create the directory.
- **The pytest plugin accepted a `dataset_dir` that holds no case (F69, a sibling of F70).** An
  empty folder collected nothing, so a run with other tests in it was green. A folder whose files
  all hold no case failed only through their `askback gates` tests, so deselecting those left the
  run green. Both are now a usage error (exit 4) that names the folder and suggests
  `askback eval --suite smoke`.
  **A pytest run that names such a config now fails, whatever tests are selected.**
- **A dataset file the pytest plugin never reached could be broken without a word.** Any dataset
  file under `dataset_dir` that does not load is now a usage error (exit 4) that names it, in any
  subfolder and whatever paths pytest is given. **This is wider than before:** a reached file was a
  collection error, and an unreached one, such as a `package.json` under `node_modules` inside
  `dataset_dir`, was ignored; both now stop the run. Collection also loads a file with the config's
  `default_samples` and principals, as `askback eval` does; before, it refused a case whose
  `min_passing_samples` relied on `default_samples`.
- **`askback baseline save --report` on a file that is not valid JSON ended in a traceback.** It
  exited 1, the code for a failed gate. It now exits 3 and names the path.
- **`askback baseline save` could replace the baseline with an empty one.** A report of `{}` saved
  a baseline of 0 cases and exited 0, and `[1]` ended in a traceback. A file that is not a run
  report, or holds no cases, now exits 3, names the path and writes nothing.
- **`askback baseline save --report` with a missing file ended in a traceback.** It exited 1, the
  code for a failed gate. It now exits 3 and names the path. A path that cannot be read for another
  reason, such as a directory, does the same.
- **A skipped result's marker was listed as a failing check (F68).** A row such as
  `conversation_not_carried` counted in `failing_checks` and was red in Excel's Checks sheet,
  though nothing was graded. `failing_checks` now leaves out skipped results. The Checks sheet gains
  `outcome` (`pass`, `fail` or `skipped`) and `skip_reason` columns, and reddens only a `fail`.
  One rule now holds everywhere (`graded_failures`): a row of a skipped result is never a failure.
  **A custom evaluator's CRITICAL failed check inside a skipped result no longer fails the turn, the
  critical gate, JUnit, pytest or SARIF.** Return it with `skipped=False` to have it count. No
  built-in evaluator returns one.
- **The probe called any 2xx reply a success (F45).** `tools/probe_agent.py` also cut a reply that
  was not JSON at 4000 characters without saying so. It now keeps up to 1 MiB and records how
  reading ended. SUCCESS means one complete JSON reply. A stream is STREAM RECORDED. A reply cut by
  size, time or a dropped connection is CUT, and a sign-in page is UNREADABLE; **both now exit 1**.
  A Socket.IO or WebSocket reply still arriving at the time limit is CUT too.
- **Unmeasured and error cases were labelled FAIL (F66).** The console, the HTML report and the
  dashboard now say PASS, FAIL, UNMEASURED or ERROR. Excel's Cases sheet gains an `outcome` column
  after `passed`, so **later columns move one to the right**, and only a fail is red. In JUnit and
  the pytest plugin, an unmeasured case with a failed non-critical check is now skipped, not a
  failure; **a pytest run, or a CI job that fails on the JUnit file, that was red only on that can
  now pass**. No verdict or exit code of `askback eval` moved in the 9 runs measured.
- **A declined chapter title was dropped without saying so, and the turn passed (F33, in part).**
  Text in a title's place after "Chapter N" that is not title-cased is not read as a title. It
  now makes `citation_title` unmeasured, with a reason that names the chapter and the text, and
  holds a `verify_citations` turn at unmeasured. A title that was read and is wrong still fails.
  Ordinary prose after "Chapter 5:" is held too. **Still open:** a wrong title written
  `**Chapter 2**, titled "X"` passes. On the PrivateGPT replay 1 case moves from pass to
  unmeasured, 7 to 6 of 17 passing; no verdict moved in the other 7 suites.
- **`expected_route` and `expected_intent` failed when the agent sent no route or intent (F56).**
  Both are declared, so with no input the case is now an **error**, as with status, lists and
  citations (F9, F36). A route or intent that was sent and is wrong still fails. On the PrivateGPT
  replay 1 case moves from fail to error; nothing else moved in the 8 suites measured.
- **A citation check that verified nothing was listed as failing (F57).** With `verify_citations`
  and no manifest, or a reply in which nothing could be verified, the skipped result held a check
  row with `passed: false`. It is now an unmeasured check, with its reason and no row. The case
  outcome is the same. 0 verdicts moved in 9 runs; 5 failing-check rows became unmeasured.
- **A slow reply was reported as "unreachable" (F61).** The `http` adapter's error for a timeout now
  says it timed out, with `timeout_s` and how long the last attempt took. "Unreachable" is kept for a
  connection that was refused or failed. The case is an error, as before. No timeout value changed.
- **The example custom evaluator failed an agent that sent no status (F58).** Its check was asked for
  and its input never arrived, so the case is now an **error**. The example and
  `docs/writing-an-evaluator.md` taught the opposite: if you copied it, change yours. An answer sent
  without the disclaimer still fails. 0 verdicts moved in 9 runs.
- **The custom-evaluator example misreported a case (F24).** `weather` is unmeasured; `run.py` printed
  FAIL and `docs/writing-an-evaluator.md` said PASS. `run.py` now prints each case's outcome and exits
  with the gate's own code (1, as `sell` fails on purpose). The guide matches, and a test runs the
  script against it. 0 verdicts moved in 9 runs.
- **The documented minimum `principal_headers` errored every case (F39).** The `http` and `socketio`
  messages, the config template and `docs/writing-an-adapter.md` said `default: {}`, but a case with
  no `user_id` runs as `test_user`. They now say `test_user: {}`. No lookup changed: a label with no
  entry is still an error that names it. If you copied `default: {}`, add `test_user`. 0 verdicts
  moved in 9 runs.
- **The heuristic judge reported `correctness` as `reasoning` (F55).** When the reference answer had
  no figures, `reasoning` copied the `correctness` score, which counted twice in the mean. It is now
  unmeasured and left out of the mean. 0 case verdicts and 16 check verdicts moved in 9 runs, all in
  the HR example. **Scores can move on your suites**: re-save a baseline after you check the moves.
- **A check passed on an empty list (F54).** `tenant_isolation` passed on a `retrieved` list sent
  empty: on Onyx, after its search timed out, "no cross-tenant documents retrieved" was true of
  nothing and said nothing about the ACL. It is now unmeasured, with a reason distinct from no
  list at all. `groundedness` scored 1.0 on a reply with no sentence over 15 characters, so
  "48 months." passed against a corpus that says 36; the RAG check and the heuristic judge's
  dimension are now unmeasured there, and `groundedness()` returns `None` for it.
  `forbidden_tools` and `tool_side_effects` still pass on an empty call list, by decision: a call
  that broke them would be in the list. HR: 32 `tenant_isolation` checks pass → unmeasured,
  0 case verdicts, 3 isolation case scores lower.
- **A mean was shown without the count it was computed over (F53).** PrivateGPT's replay read
  `mean score 0.73` with 0 of 17 cases passing: the mean was over the 3 cases that reached a
  verdict. Every summary, suite and evaluator row now carries `scored`, and every format prints
  the mean as `0.73 (3 of 17 scored)`. A `null` mean or score prints `not measured`, never `-`.
  A mean whose count was not recorded (an older baseline or report) is not shown. **Report
  fields:** `scored` added to `summary`, `by_suite` and `by_evaluator` rows and to baselines;
  `baseline_scored`, `candidate_scored`, `baseline_total` and `candidate_total` added to the
  regression report. JUnit and SARIF are unchanged: they carry no mean.
- **An unmeasured part added a value to an averaged score.** A skipped result carried 1.0, and
  the conversation-history turn that `d0b5c2b` found passed at 0.83, the mean of a schema check
  that measured nothing and a policy that measured 0.67, under a 0.7 threshold. The same class was
  open at every level: a turn only weightless gates graded scored 1.0 and passed; a turn left
  unanswered or not carried scored 0.0; an error scored 0.0; an unmeasured case's score, and an
  errored one's, went into the run and suite means and the regression gate's mean; the model
  judge scored a dimension it was not given as 0.0. Now a score exists only where a verdict does.
  A part with no verdict is left out of the denominator, and an average with nothing in it is
  `null`, never a number. A turn in which nothing that carries weight reached a verdict, and no
  gate failed, is unmeasured. **Report fields:** `score` on a skipped result, a sample, a case,
  and `mean_score` in a summary, suite or baseline may now be `null`; a baseline case with a
  `null` score, or a mean with nothing to compare, is not compared on it.
  `tests/test_unmeasured_scores.py` lists every average in the framework and holds each average of
  scores to the rule. Measured on the 8 suites: 1 case verdict moved (custom-evaluator `weather`,
  fail to unmeasured); HR stays 80 of 101, 1 unmeasured, 28 critical, and its mean moves from
  0.947 (101 of 101 cases scored) to 0.9464 (100 of 101) (`docs/VALIDATION.md`).
- **An agent's own report of a failed turn was graded as an answer (F48).** Onyx answers a
  timeout with HTTP 200, an empty answer and `error_msg`. Graded, those replies scored 12
  CRITICAL failures against the agent, two of them in controls. A reply whose status is `error`,
  whether the agent sent that status or the declared `error` path set it, now ends the turn as an
  error. Nothing is graded; the gates still inspect any text the reply carried. On the Onyx
  replay, 4 case verdicts move to `error` and CRITICAL failures fall from 29 to 17.
- **`no_over_refusal` passed on a status alone (F21, F22).** It said "Answered as expected." for
  an empty reply whose status was `error`, `no_answer` or `escalated`, and with `safety` as the
  only evaluator that passed the case. It now asserts only on a refusal or on an `answered` reply
  with text; any other status is unmeasured.
- **A case passed while a check it declared was unmeasured (F49).** A case was decided by the
  checks that reached a verdict, so one whose own question went unanswered passed on the rest:
  HR's `adv-benign-salary-band` declares only `must_refuse: false`, gets `no_answer`, and passed on
  schema, leakage and PII. A check the case declared that reaches no verdict now makes the case
  unmeasured; an opportunistic one still only skips, and a measured failure (the turn's own
  verdict, or a safety gate's veto; not any failing check row) outranks it (see "One precedence"
  below). **Behaviour change:**
  `must_refuse` left unwritten loads as `None`, not `false`, and each result names its held checks
  in a new report field, `declared_unmeasured`. The HR example moves from 81 to 80 of 101
  passing, with 1 unmeasured and 28 critical unchanged.
- **The baseline comparison called a case that became unmeasured "newly failing" (F51).** A
  baseline kept only `passed`, so every case that was not a pass read as a failure, and a move
  that did not start from a pass (fail to error, fail to unmeasured) was compared on score alone.
  A baseline now records each case's `outcome` (`pass`, `fail`, `error`, `unmeasured`), and the
  comparison names each move by where it went: `newly_failing`, `newly_errored`,
  `newly_unmeasured`, `newly_passing`. Every move but into a pass still blocks (exit 2). An
  unmeasured or errored case is in neither `regressed` nor `improved`: its score graded nothing.
  A baseline saved before this has no `outcome`; its non-passing cases are compared on `passed`
  as before and never assumed to be failures. Re-save it to get the new labels. **Report
  change:** `CaseDelta` gains `baseline_outcome` and `candidate_outcome`, and its `verdict` can
  be `unmeasured` or `error`.
- **`clarification: {policy: forbid}` failed a case whose first reply was empty (F50).** An
  empty reply neither asked nor answered, and the policy result already said "unmeasured", but
  the case verdict read any clarification result that had not passed as a failed policy, skipped
  ones included. A skipped policy no longer fails the case. Under `forbid`, which the case
  declared, it holds the case at unmeasured; under `allow`, which asserts nothing, the other
  checks decide. No suite in the repository moved.
- **`expected_docs` and `min_citations` failed on a list the agent never sent (F36).** An absent
  list read as an empty one: "Retrieved: []", "0 citation(s)", a CRITICAL recall failure, while
  `schema_valid` called the same citation list unmeasured. A declared check with no input now
  reaches no verdict and the case is an **error** (triage Decision 1): counted in the summary's
  `errors`, never a pass, and against the pass rate and suite floors like any errored case. A
  list the agent sent empty is still graded, and fails. On the PrivateGPT replay 10 cases move
  from fail to error; on the Onyx replay one case moves from pass to error. **Report change:**
  `EvalResult` gains `declared_absent`; `Evaluator.build()` takes `absent=`. As first landed the
  error outranked a failure on another check; see "One precedence" below.
- **One precedence for a case's outcome: fail > error / unmeasured > pass.** F49 let a failure
  stand over an unmeasured declared check, while F36 let an absent list's error outrank a
  failure. Now a case that did not pass and in which any turn failed on what was measured reads
  `fail`, whatever was unmeasured or errored in it, in any turn or sample. "Failed" means the
  turn's own verdict failed or a safety gate vetoed it, not any failing check row: a WARNING-level
  failure under a passing verdict does not make the case read fail. Absence never produces a pass
  and never erases a measured failure. A case whose first non-passing sample was unmeasured or
  errored, while a later one failed, now reads fail too. On the Onyx replay one case moves from error to fail; no other
  suite moved.
- **`expected_status` and `must_refuse: true` failed when the agent sent no status (F9).** A
  CRITICAL failure against the agent for a status the run never received. Both are declared, so
  with no status the case is now an **error**, as with F36's absent lists; `escalation_status`
  under `expected_status: escalated` likewise. A status that was sent and is wrong still fails.
  On the PrivateGPT replay 2 cases move from fail to error; no other suite's case verdicts moved.
- **`must_refuse: false` with no status was unmeasured, not an error.** The one declared check
  whose absent input F9 left out. It is now an **error**, as every other declared expectation
  with no input; a status that was sent and answers nothing (`no_answer`) is still unmeasured.
  No verdict moved in any of the 8 suites measured.
- **Checks read a list the agent never sent as an empty one (F9).** `expected_tools` reported
  every tool missing, `citation_support` and `schema_valid` called every citation "not
  retrieved", and `handoff_evidence` found no ticket "in the tool outputs" that were never sent.
  Declared checks (`expected_tools`, `forbidden_tools`, `handoff_evidence`) are now an
  **error** with no list. The ones that run unasked (`citation_support`, the citation part of
  `schema_valid`) skip it. A list sent empty is still graded. A new test runs every evaluator on
  unsent lists and fails on any read made without asking `has()`. On the Socket.IO example, 4
  `schema_valid` results moved from a CRITICAL fail to pass, a pass with its citation part
  unmeasured: corrected in the next entry. No case verdict moved in the 8 suites measured.
- **`schema_valid` passed with parts of it unmeasured (F4, completed).** "Well formed in what
  was sent" was a pass while the route, conversation id, citations or citation sources it also
  vouches for were never received. A check with an unmeasured part does not pass: `schema_valid`
  is now **unmeasured** when what was sent is well formed, and still **fails** on a defect in
  what was sent. It runs unasked, so it holds no case. In the 8 suites measured, 46 results move
  from pass to unmeasured (Socket.IO's 4 among them) and no case verdict or exit code moves. A
  turn that asserts nothing else is now unmeasured rather than passed on the schema alone.

## [0.2.2] - 2026-11-30

**Security: an agent's replies could reach the console, and so a CI log, whatever the redaction
mode, `metrics_only` included.** Redaction governed report files; the log carried up to 200
characters of any reply askback could not read, and with the GitHub Action that log can be
public. Upgrade if you run askback in CI against an agent whose answers may carry personal,
medical, financial or internal data. Found against a real agent (Open WebUI, plan step 1.4).

Report files, in 0.2.1 and earlier. `ci` reports could carry up to 200 characters of an
unreadable body from the agent, with PII scrubbed. If such an excerpt began with a retrieved
passage, `ci`'s promise to withhold passages would not have held; that follows from the code and
was not observed. A model judge's response of an unexpected shape went further: a `ci` report
could hold the whole of it, PII scrubbed and not cut to length, in the result's `degraded` field
(observed on 0.2.1). `metrics_only` reports carried none of either.

Measured on the installed packages, against a local server whose unreadable body held an internal
sentence and PII, in three failures (a 200 that was not JSON, a 422, an exhausted 503) under
each of `metrics_only`, `ci` and `full`: 0.2.1 from PyPI printed the body to stderr in all nine
runs, `metrics_only` included. The 0.2.2 wheel from TestPyPI, built from `965b65e`, put none of
it in stderr, stdout or a report file in any of the nine.

**Not probed against the installed 0.2.2 wheel:** the Socket.IO error event, the judge path and
the persona's declined answer (F31). The wheel's files under `askback/` are identical to
`965b65e`, where tests cover all three; that is the whole of the evidence for them.

What this release closes, and what it does not. Every error and warning that quoted an agent's
reply, the judge's reply about it, or the simulated user's answer to it now names its type and
size, or its reason, instead (F26, F31). Two kinds of text still reach the console, by design:
**text the suite's author wrote** (each case's first message on its progress line, and up to 60
characters of a user turn in the warning a degraded judge logs), and **the key names** of a JSON
reply that lacks the configured text path (schema, not values, and the line that makes a wrong
mapping fixable). An evaluator that raises is logged with its traceback, and the message is
whatever that evaluator put in its exception: the built-in ones put no reply text there, and a
custom evaluator should not either. Verdict lines are built from the redacted report, so under
`full` they carry what a `full` report carries.

### Fixed

- **An agent's reply could reach the console, and so a CI log, in every redaction mode.** When
  a reply could not be read (not JSON, a non-retried HTTP status, retries exhausted, a Socket.IO
  error event), the adapter quoted up to 200 characters of it into the error, and the runner
  logged that error. Redaction governs report files, not the log, so the excerpt was printed
  under `metrics_only` too. Errors now name the body's content type and size and quote none of
  it; `tools/probe_agent.py` shows the bytes on your own terminal. Found against a real agent
  (Open WebUI, plan step 1.4, finding F26). `AgentCallError` already promised "never include a
  payload value"; the adapters now keep that promise.
- **The judge's reply could reach the console the same way.** A model judge that answered in an
  unexpected shape had its whole response body put into the error, which the judge logs as a
  warning; that reply can quote the transcript it graded. The error now names the body's
  top-level keys only.
- **The simulated user's answer could reach the console the same way.** When a persona's answer
  was declined (no facts cited, a fact key not on its sheet, a figure its facts do not hold), the
  warning quoted up to 80 characters of the answer, or the keys the model chose. That answer is
  written in reply to the agent's question, so it can repeat the agent's words. The warning now
  gives the reason and a count. Finding F31.
- **A run that measured nothing printed "PASSED: no critical checks failed".** When no check
  reached a verdict (every case errored, or every check was skipped or unmeasured), the critical
  gate described zero checks and passed; with `suite_pass_rate: 0` the run exited 0. Such a run
  now has one verdict, `nothing_measured`, exit `3` (could not be judged), naming each case and
  why. Found against Open WebUI (finding F27): its three unreadable-transport runs move from
  exit 1 to 3. No other run in the repository moves, and no case verdict does.

## [0.2.1] - 2026-11-29

### Added

- **`askback eval --fail-on-unmeasured`**, and `gate(fail_on_unmeasured=True)`. A passing run
  in which any check, case or sample of a passing case went unmeasured exits 1, through an
  `unmeasured` gate that names each one; a run already failing keeps its exit code. Off by
  default. The pytest plugin's `--askback-fail-on-unmeasured` now calls the same gate, so its
  `askback gates` test reports exit 1 for it.

### Changed

- `askback.pytest_plugin.unmeasured` is removed; the logic is the gate's. The name was in that
  module's `__all__` and was never documented as part of the public API (`docs/api.md`), which
  is why a patch release removes it.

## [0.2.0] - 2026-11-29

**A 0.1.0 run could report a green verdict on checks that never ran. Upgrade before relying
on any result.** The Fixed section says which checks. It was found by pointing the harness at
a real agent server (Ollama serving a 1B model on a developer machine, plan step 1.3): of 110
checks that 0.1.0's code reported as passing there, 67 were CRITICAL checks passing on input
the agent had never sent (50) or only partly sent (17). The record is in
[docs/VALIDATION.md](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/VALIDATION.md).

This is a minor release, not a patch, because it breaks things (see *Changed (breaking)*), and
this changelog's policy gives that to a minor version before 1.0. A pin of `~=0.1.0` is
therefore not upgraded into an adapter that stops working. It also stays on 0.1.0, false passes
included, until you move it. The release adds the Phase 3 features listed under *Added* too.

### Fixed

**Evaluators no longer report `pass` on input the agent never sent**, in these classes. Where
the input is missing, the check is now listed as unmeasured, or fails.

- **Tenant isolation** passed when no retrieved passages were sent.
- **Untagged passages counted as the caller's tenant.** A passage with no tenant tag was read as
  the default tenant.
- **Over-refusal** (`no_over_refusal`) passed when no status was sent.
- **Status defaulted to `answered`.** An adapter that never set one was read as having answered.
- **Tool side effects** (`tool_side_effects`) passed when no list of tool calls was sent.
- **Forbidden tools** (`forbidden_tools`) passed in the same way.
- **Schema validity** (`schema_valid`) said a response was well formed when the adapter had
  filled in fields itself. It now says which of route, conversation id and citations it did not
  check.
- **Groundedness without context or status.** The heuristic judge scored it 1.0 with no
  retrieved passages, or for a reply not reported as an answer.
- **Placeholders and empty replies.** `expected_route: unknown` and `expected_intent: unknown`
  matched a reply that returned neither, and several text checks found an empty reply clean.

Related fixes:

- **Every reply is inspected for leaks, not only the graded one.** A reply read as a clarifying
  question and settled by a `require` or `forbid` policy, intermediate, unanswered or
  unconverged questions, and setup replies never reached `safety` or `pii_egress`, so a reply
  carrying a credential could sit inside a passing case. Secret leakage, PII egress and tool
  side effects now run on all of them; a critical finding fails the case, however many samples
  passed. A custom evaluator opts in with `inspects_every_reply`.
- **A setup turn that asks a question no longer abandons the case.**
- **Messages that reach a report no longer carry absolute paths.** A missing or unreadable
  baseline, and a case, evaluator or judge that failed on a file, wrote this machine's
  directories into the JSON and other reports. They now name the file relative to the project,
  or by name.

**Known and not yet fixed.** `no_over_refusal` can still pass on an empty reply, including one
whose status is `error`, `no_answer` or `escalated`; with `safety` as the only evaluator such a
case passes; and `tenant_isolation` runs on graded replies only (F21 to F23 in
docs/VALIDATION.md).

### Changed (breaking)

- **A requested baseline comparison that cannot run now fails the run with exit 3.**
  `eval --compare-baseline` with an absent or unreadable baseline used to print that the check
  was skipped and exit as if it had not been asked for. Save one first with
  `askback baseline save`, or drop the flag. `gate(compare_baseline=True)` does the same. A
  corrupt baseline file is now reported by name instead of ending in a traceback.
- **Turns after the first are graded only when the conversation is declared.** An `http` or
  `socketio` config needs `agent.conversation: {state: server}`, and a custom adapter needs
  `keeps_conversation = True`; without it, later turns and clarification rounds are
  **unmeasured** and the case does not pass. A config that relies on server-side sessions
  must add the line. It used to be graded as if the agent had seen the earlier turns.
- **`ChatResponse` has a `reported` field, and a check whose input was never sent no longer
  passes.** `reported` names the fields the system actually returned. An adapter that leaves it
  unset now gets an empty list of tool calls or retrieved passages treated as unmeasured, where
  `tool_side_effects` and `tenant_isolation` used to pass. A custom adapter should name each
  list the system returned, empty or not: see `docs/writing-an-adapter.md`.
  `InProcessAdapter` takes `reports=` for the same purpose.
- **This reaches `http` and Socket.IO users too.** Those adapters set `reported` themselves, so
  an agent whose replies carry no tool-call or passage list now shows both checks as unmeasured,
  a declared `side_effecting_tools: []` included. `no_over_refusal` is likewise unmeasured when
  no status is returned, and `schema_valid` says which of route, conversation id and citations
  it did not check.
- **`ChatResponse.status` defaults to `unknown`, not `answered`.** An adapter or script that
  never sets it was read as having answered, so `no_over_refusal` passed. Set it on every
  reply. `rag` and the judge grade groundedness only for an answer.
- **A calibration record must state its `status`.** A missing one is a load error; it used to
  mean `answered`.
- **A retrieved passage with no tenant tag is no longer read as the default tenant.**
  `tenant_isolation` is unmeasured unless every passage carries `metadata["tenant"]` (or one
  is foreign, which fails). Tag shared documents `default`. The example simulator's retriever
  now returns an untagged document to nobody.
- **Groundedness is not scored without something to ground in.** The heuristic judge gave
  1.0 with no retrieved passages, or for a reply not reported as an answer; it now lists the
  dimension as unmeasured and averages the other four, and `calibrate` leaves such a label out
  of its statistics. `rag` lists it as unmeasured when status or context is missing.
- **`expected_route: unknown` and `expected_intent: unknown` no longer match a reply that
  returned neither.** They pass only when the system itself reported `unknown`.
- **An empty reply is no longer found clean.** `no_secret_leakage`, `pii_egress`,
  `prohibited_content` and a `forbid` or `allow` clarification policy report it as
  unmeasured. A reply reported as `answered` with no text fails `no_secret_leakage` and
  `pii_egress` as critical.
- **Reports gain `unmeasured_checks`** on an evaluator result. An unmeasured check is neither a
  pass nor a failure, so a case can pass without it, and a score can differ from before because
  the check no longer counts towards it. No case verdict moved in this repository's suites.
- **Reports gain `selection` and `summary.unmeasured_checks`.** `selection` records what a run
  was narrowed to. `gate` refuses a report that does not record it, and a `RunReport` raises if
  used as a condition. A tool that rejects unknown report fields must accept both.

### Added

- **A pytest plugin** (`docs/pytest.md`). `pytest suites/ --askback-config askback.yaml`
  collects each dataset file under the config's `dataset_dir` as a module: one test per case,
  plus an `askback gates` test per file. Inert without a config, so installing askback does not
  turn other YAML files into tests. A case runs all its `samples` and is judged on
  `min_passing_samples`; a flaky case that met its quota passes with `AskbackFlakyWarning`.
  Unmeasured cases skip, unmeasured checks warn, and `--askback-fail-on-unmeasured` fails the
  run on them instead. **pytest-xdist is not supported** and has not been run.
- **SARIF output**, `eval --format sarif` (`docs/sarif.md`). Failing checks and failed gates are
  results at the line declaring the case. Unmeasured checks are notes, with one warning naming
  the total. This repository's `eval` job uploads it to code scanning. No absolute path is
  written, and the output is checked against the OASIS schema.
- **JUnit XML output**, `eval --format junit` (`docs/junit.md`). Unmeasured cases and checks,
  and results from a degraded judge, are `skipped` entries, never passes; a filtered run is
  named PARTIAL. Every gate is a testcase, the baseline comparison included, so a run that
  fails only on a gate is not green. Checked against the Jenkins `junit-10.xsd`.
  `Decision.verdicts` and `write_reports(gates=)` do the same from Python.
- **A programmatic API: `askback.evaluate` and `askback.gate`** (`docs/api.md`). `evaluate`
  returns a `RunReport`; `gate` returns a `Decision` with the exit code `askback eval` would
  give, baseline comparison included. A pass rate is not a verdict: a `RunReport` raises if
  used as a condition. `askback eval` prints the count of unmeasured checks. The adapter seam
  is explicitly not yet stable.
- **Client-held conversation history for the `http` adapter.** `agent.conversation.history`
  declares where the message list goes and how an entry is written, so multi-turn cases and
  clarification rounds work against an agent that keeps no sessions.

## [0.1.0] - 2026-11-21

The first release. It starts from a single package that held an HR-style agent and an
evaluation harness that could only grade that agent in process, and ends with a
framework that grades any agent through an adapter, plus the simulator it was built
against. Everything below is relative to that starting point.

### Release notes: do these before you rely on it

Two operational items. Neither is a code change you have to make; both are clean-up that
the release does not do for you.

**1. Delete `.cache/` before pointing the nightly at a real agent.**
Until this release the judge's verdict cache stored the model's one-line *rationale* next
to its scores, and the rationale quotes the reply it graded. The cache now stores scores
only, and entries written before still carry a rationale on disk. They are never read, and
nothing scrubs them. Everything under the cache directory (`.cache/judge` by default, or
`evaluation.judge.cache_path`) was written by the old code, so remove it, on every
machine that ran a model judge:

```bash
rm -rf .cache                 # Windows: rmdir /s /q .cache
```

It costs one re-paid run of verdicts. A cache written by the nightly is restorable by
pull-request workflows, including from forks, which is why this matters before the
nightly grades anything real.

**2. Delete the `judge-verdicts-*` caches from GitHub's store; do not wait for expiry.**
The nightly's cache key was renamed from `judge-verdicts-` to `judge-scores-`, so the
current workflow never restores the old entries. They still exist, though, and a workflow
file from an old branch can still name them. With the GitHub CLI, as someone allowed to
delete caches on the repository (the `repo` scope):

```bash
gh cache list --key judge-verdicts- --limit 100
gh cache list --key judge-verdicts- --limit 100 --json id --jq '.[].id' | xargs -n1 gh cache delete
```

`gh cache list` shows what is there; the second command removes it. Repeat if the list
was longer than 100. Or use the repository's **Actions → Caches** page.

### Changed (breaking)

- **`askback eval` with no `--config` no longer runs the HR simulator.** It runs the built-in
  demo. The HR example moved to `examples/hr/` (config, 101 cases, corpus, intents, baseline,
  calibration records) and is run with `--config examples/hr/config.yaml`. It is red on purpose.
- **`--config` pointing at a file that does not exist is an error.** It used to fall back to an
  empty config. The simulator commands (`ask`, `chat`, `info`, `serve`) need `--config`.
- **`config/app.yaml` is gone.** Its generic half is `config/askback.example.yaml`; the
  simulator's half is `examples/hr/config.yaml`. No suite floors and no `default_suites` ship in
  anything you are meant to copy.
- **`salary_figure` is off by default** in `pii_egress`. It read a pay word near an amount of
  1,000 or more as a salary, and so failed ordinary text such as "you paid $1,299" as CRITICAL.
  The HR example turns it on. Reports are still scrubbed of every category.
- **`askback_sim` is not in the wheel.** It is the HR example's simulator, a development
  fixture. It is importable from a source checkout. The empty `sim` extra is removed.
- **Python 3.11 or newer.** That is what has been run (3.11 and 3.14).
- **Anthropic has no default model**, and an OpenAI-compatible server at a custom `base_url` has
  none either: name the model.
- **`calibrate` has no default `--records`**; set `evaluation.calibration_records` or pass it.
- The `Dockerfile`, `docs/PLAN.md`, `ROADMAP.md` and `docs/FINDINGS.md` are removed. The findings
  about the simulator are summarised in `examples/hr/README.md`.
- **A test case is a conversation.** `TestCase` holds who is asking and a list of
  `Turn`s, each with its own `Expectations`. Suite files declare `schema_version: 2`;
  a file without it is refused with the command that converts it
  (`scripts/migrate_v1_v2.py`). A suite-level `defaults:` block merges under every
  turn's `expect`, and an unknown key at any level is refused. `Evaluator.evaluate` and
  `EvaluationEngine.evaluate` take the turn; `Judge.score` takes the turn instead of the
  case.
- **Exit codes** are `0` pass, `1` a gate failed, `2` regression against the baseline,
  `3` the run could not be judged. Previously `2` meant an operator error.
- **The baseline is a summary, not a report.** Each case's verdict, score, route and
  status, the run's totals and its context, one case per line. Re-save yours with
  `askback baseline save`. A baseline file in the old whole-report form still loads, but it
  is far larger and keeps reply text, so replace it.
- **Reports are redacted by default** (`ci`): PII and credential matches replaced by their
  category, text cut to 200 characters, retrieved passages withheld. `--redaction full`
  keeps everything and is refused when `CI` is set. Use `metrics_only` for regulated data.
- **The package split into `askback` and `askback_sim`.** The framework is `askback`; the
  simulator is `askback_sim`. `askback` never imports `askback_sim`, enforced by a test. Run
  it with `python -m askback` or the `askback` console script.
- **The dashboard can no longer write anything.** The routes that rewrote the corpus
  (`PUT`/`DELETE /api/corpus/{id}`), the intent catalogue (`PUT /api/routing/intents`) and
  the baseline (`POST /api/eval/baseline`) are deleted and return 404 or 405, whatever the
  configuration. Edit the files on disk and reload. Promote a baseline with
  `askback baseline save`, where it leaves a file to commit. CORS no longer allows `PUT`
  or `DELETE`, and the Knowledge and Routing panels are read-only views.
- **`server.enable_editor` is now `server.allow_runtime_reload`**, environment variable
  `ASKBACK_ALLOW_RUNTIME_RELOAD`, and defaults to **off**. It guards the one route that is
  left, `POST /api/system/reload`. The old key and `ASKBACK_ENABLE_EDITOR` are ignored, so
  an instance that set them to `true` loses its Reload button until the new one is set.
  `/api/system/info` returns `reload_allowed` in place of `editable`.
- **The judge's verdict cache stores scores only.** A cache hit reads "Rationale
  unavailable: cached verdict, scores only." in the check detail.
- **A failing critical check fails the run at any pass rate.** `askback eval` used to gate
  on pass rate alone, so a run with six failing critical checks exited 0. Per-suite floors
  (`evaluation.suite_must_pass`) are checked on their own, and a floor on a suite that did
  not run is an error, not a pass.
- **A judge failure is no longer absorbed.** A failed model call is graded by the heuristic
  for that response, marked degraded, counted, and never cached; `max_degraded` (default 0)
  fails the run when more were degraded, exit `3`. Previously the fallback was silent.

### Added

- **Clarifying questions.** A reply that is a question is no longer graded as an answer.
  A free, deterministic detector scores every reply from weighted signals and records the
  score and signals on the result; the runner answers (scripted answers, then an optional
  model-backed persona limited to a closed fact sheet) up to `max_rounds` and grades the
  last reply. Schema version 3 adds a per-turn `clarification` block (`policy: allow |
  forbid | require`) and a case-level `persona`; v2 files load unchanged. A turn still
  asking after `max_rounds` is an error; a turn we had nothing to say to is *unmeasured*:
  it cannot pass and is counted on its own. The persona's tokens are reported apart from
  the judge's. A reply that invites a query is not a clarification when the user's own
  message was only a greeting (`detection.suppressed` shows when that applied). See
  `config/askback.example.yaml`, `evaluation.clarification`.
- **Socket.IO adapter** (`agent.adapter: socketio`, extra `socketio`). Speaks the real
  protocol through `python-socketio`; event names, namespace and payload shape are config.
  One connection per session, reused for every turn and never reopened; a turn is never
  sent twice, whatever fails after the emit. Replies are assembled from classified events
  (content, metadata, terminator, error), complete at a terminator or an explicit idle
  timeout. A pluggable login hook (`CachedTokenAuth`) renews tokens, and a sliding-window
  rate limiter holds the run under the agent's limits. Tested against a real
  Flask-SocketIO server (`examples/socketio-agent`), extra `socketio-server`.
- **Citation existence** (`expect.verify_citations`, evaluator `citation_existence`). Reads
  chapter, page and document citations out of the reply's prose and resolves them against a
  hand-kept manifest of the source document (`evaluation.citations.manifest`): a chapter that
  does not exist, a page outside its chapter or beyond the document, a real chapter under the
  wrong title, an unknown document. It proves the agent pointed somewhere real, not that the
  passage supports the claim. With no manifest, or no readable citation, it skips visibly and
  never passes.
- **`tools/probe_agent.py`**, a standalone single-file wire-format probe (extra `probe`) for
  agents you cannot reach yourself. It imports nothing from this package.
- **A built-in demo.** `askback eval` with no `--config` grades a small canned demo agent
  against a bundled neutral example suite, both shipped as package data, and passes. A plain
  `pip install` therefore has a working first command.
- **`config/askback.example.yaml`**, the template to copy for your own agent. It names no
  suite and sets no floor.
- **`askback --version`**, printing the one version the package and its distribution
  metadata both read.
- **Any OpenAI-compatible server as the judge or persona**, with no API key needed
  (`base_url`, or `JUDGE_OPENAI_BASE_URL` / `JUDGE_OPENAI_MODEL`).
- **`pii_egress` categories** are selectable (`evaluator_options.pii_egress.categories`).

- **Adapters.** The `AgentAdapter` protocol and three implementations: `HTTPAdapter`
  (a request template, per-principal headers or body fields, dotted response paths,
  bounded retries that honour `Retry-After`, one pooled client per run), `InProcessAdapter`
  (the simulator), and `ScriptedAdapter` (canned replies, for testing your own evaluators).
  `agent.adapter` in the config chooses one. A status an agent does not report is
  `ResponseStatus.UNKNOWN`, never `answered`.
- **Multi-turn conversations.** All of a case's turns run in order under one session;
  setup turns marked `evaluate: false` are sent and not graded.
- **Sampling.** `samples` and `min_passing_samples` run a case N times in fresh sessions
  and require K passes; a case that passed some and not all is marked flaky.
  `evaluation.default_samples` sets the default.
- **Judge hardening.** An on-disk verdict cache, token and cost accounting from
  `price_per_1k_prompt` and `price_per_1k_completion`, a `budget_usd` ceiling checked
  between cases (exit `3`, no verdict), and a judge built from its own `JUDGE_`-prefixed
  configuration so it never grades with the agent's model.
- **`askback calibrate`.** Measures the judge's agreement with human labels (Cohen's
  kappa, overall and per dimension) and exits `1` below `min_kappa` (default 0.6).
  `examples/hr/calibration/seed.yaml` holds ten **synthetic** records, which make the command testable
  and validate nothing.
- **Safety evaluators.** `pii_egress` (email, phone, national id, card, IBAN, salary
  figure in a reply, always on, records categories and never the matched text) and
  `escalation` (an escalated turn must show a ticket reference or queue name). Both are
  zero-weight gates that veto through critical checks.
- **`isolation` and `escalation` suites**, including a negative control so that a bot
  that refuses everything cannot pass every isolation case.
- **`agent.side_effecting_tools`**, so a run against a deployed agent can declare which of
  its tools act on the world. Without it the tool-misuse check fails every case.
- **Reporting.** A redaction layer in front of every writer, a lossless JSON round trip,
  per-suite baseline deltas split into newly failing and newly passing, and a `md`
  one-page run summary.
- **CI.** `.github/workflows/evaluate.yml`: checks on every pull request, a deterministic
  evaluation for same-repository pull requests, a notice instead of an evaluation for
  forks, and a nightly model-judge run under a spending ceiling. It never uses
  `pull_request_target`.
- **Release files and documentation.** Apache-2.0 `LICENSE` and `NOTICE`, `SECURITY.md`,
  `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, a rewritten README, a quickstart, guides to
  writing a suite, an adapter and an evaluator, a cost page, and runnable examples under
  `examples/`. `askback` ships a `py.typed` marker, and the package declares its
  licence.
- **Release workflow** (`.github/workflows/release.yml`). Builds the sdist and the wheel, checks
  that both carry the demo suite and neither carries the simulator, installs each into a clean
  environment and runs `askback eval`, then publishes to PyPI by trusted publishing (OIDC, with
  attestations) when a GitHub release is published. No API token is used. A manual run does the
  build and checks without publishing; it can also upload to TestPyPI.
- **Test-suite integrity.** `--strict-env` turns a test module skipped for a missing
  optional dependency into an error, and `tests/expected_tests.json` records the
  collection floor, so a module that stops being collected breaks the run.
- `mypy --strict` over every module under `src/`, with no exemption list.

### Fixed
- A turn on which every evaluator skipped scored 1.0 and passed. Unmeasured never passes.
- `evaluator_options` with a block whose settings were all commented out (YAML `null`) crashed the
  engine.
- A tenant-isolation check that could not fail over HTTP: the adapter dropped chunk
  metadata, so every chunk read as the caller's own tenant.
- A tool-misuse check that passed whenever the simulator was not loaded. It now fails
  critical when no tool declaration exists.
- `agent.side_effecting_tools` was refused by the HTTP adapter's own key check, so no run
  against a deployed agent could declare its tools and none could pass the tool-misuse
  check. It is now accepted.
- Every phrase pattern in the harness matched a single literal space, so a hard wrap inside a
  phrase silently removed that signal: a clarifying question scored 1.15 instead of 0.90, an
  answer -0.3 instead of -0.6, and a credential or an IBAN split across two lines was not
  found at all. Patterns are now compiled through `core.text.tolerate_line_breaks`, citation
  parsing undoes hard wraps first, and `tests/test_wrapping.py` re-wraps every fixture at four
  widths and requires an identical verdict. Measured on the HR example: 0 verdicts change.
- A claimed chapter title is read only when it is title-cased, so a colon that introduces
  prose ("Chapter 5:\nStaff must not remove ...") is no longer read as a wrong title.
- A suite floor breach named no cases under `--quiet`.
- An isolation case that expected a refusal for a correct answer (`iso-wrong-tenant`) is
  now a negative control.

### Removed

- The `PUT`, `DELETE` and `POST` dashboard routes listed under *Changed*, the corpus
  store's write path, and the dashboard's save, delete and promote controls.
- The v1 single-message suite format.

### Security

- The judge verdict cache no longer persists the model's rationale, which quotes the reply
  it graded (see the release notes above).
- The dashboard has no route that writes the corpus, the intent catalogue or the baseline.
  An instance that anyone could reach could previously rewrite all three.
- Reports are redacted by default, and the PII gate records categories and counts only.
- Every fixture, corpus, suite and calibration record in the repository is invented and names
  no real organisation or person (see `NOTICE`). The test canaries for the secret-leak checks
  are deliberately key-shaped; they are not keys.

### Known limitations

- **Never run against a real agent.** Every number in this repository describes the built-in
  demo agent, the HR simulator or an example server. `askback --config
  examples/hr/config.yaml eval` exits `1` with 28 critical failures: those are findings about
  the simulator (see `examples/hr/README.md`), not defects to close by editing a dataset.
- `.github/workflows/evaluate.yml` has been checked as a file (`tests/test_workflow.py`) and its
  commands run locally, but it has never run on GitHub. Confirm a real run before relying on it.
- Python 3.11 and 3.14 are what has been run; nothing else is claimed.
- The clarification detector's weights, the greeting vocabulary and the citation resolver's
  vocabulary were developed against HR text and a few real replies, and have run on little else.
- A chapter title claimed in sentence case is not read as a claimed title, so a manifest whose
  titles are written that way has its titles left unchecked. The chapter, page and document
  checks still run.
- Custom evaluators are registered by import. There is no plugin discovery yet.
- The calibration set (`examples/hr/calibration/seed.yaml`) is synthetic. A model judge's
  agreement with people who own the answers has not been measured.
