# Backlog

Work that is known, not started, and deliberately deferred. Each line says why it waits.
The common reason is the same: these need traffic from the real system to be built
against, and building them on the simulator's replies would fit them to the simulator.

## Deferred from plan step 1.8 (2026-12-02)

- **F23: `tenant_isolation` on ungraded replies.** No real agent sends tenant-tagged passages, so
  the change would move nothing.
- **F44: the rest of the live runs.** The capability is built (`docs/VALIDATION.md`, "F44") and was
  run live on Dify on 2026-12-05 (the Dify record, "Launch run"). Still unmeasured: multi-turn
  against Onyx, and Dify's `multiturn-key-tier`. For the latter: `config.multiturn.yaml`, after
  raising the case from 1 sample to 3 as a recorded suite edit.
- **F44: an id returned once, or changed every turn.** Both are unmeasured from turn 2. Waits for
  an agent that does either; no record shows one.
- **F46: ask, as account B, for account A's object.** F44, which it needed, is built.
- **Closed: F43, the Action counted checks inside skipped results as run.** Fixed in
  `askback-action` `324f00a` (v2.0.1), with tests only (`docs/FINDINGS.md`, section 4.16).
- **F25 and F30: a denial or refusal that ends in a question is read as a clarification.** To plan
  step 4.3, escalated. The vocabulary has been extended twice and gets no third extension.
- **F62, the harness's miss: nothing in the run failed Dify's wrong chapter.** To plan step 4.2.
- **Suite edits S1, S2, S4, S5, S6, F64 and F65.** They change what the suites and configs ask, so
  they are made, and recorded, before any new live run the report quotes. Replays already quoted
  used the suites as committed (`docs/FINDINGS.md`, section 4.9).

## From F69 (2026-12-03)

- **`askback-action` and the old path rule: checked, it does not rely on it (2026-12-06).** Its
  `run.py` passes `--config` as a path from `working-directory` and writes reports to absolute
  paths; it resolves no path inside a config. Only its README described the old rule, and that
  text is rewritten in the v2 release, with an upgrade note.

## Suite generation (plan step 2.4, 2026-12-15)

- **Sitemaps.** `askback generate` reads files only. Fetching pages would put an HTTP client in
  the generator, which reads only local files today.
- **Figures it does not see.** An amount written with a currency word after it (`14 euros`), an
  age or a count with no unit (`at least 16`, `8 or more bikes`) drafts no case: the money pattern
  wants a symbol, and a count needs a unit of time. Found on `examples/kestrel/faq.txt`.

- **Tenant metadata.** A `.jsonl` record's `metadata.tenant` is not read, so a fact case can
  expect a document its asker may not see. Found on the HR corpus: `acme-001-fact-1` expects an
  `acme` document from the `default` user (`examples/hr/README.md`, "A generated suite").

## Reading a status from the reply (plan step 2.2b, 2026-12-17)

- **Fixed 2026-12-18: a plain-string status from a custom adapter crashed the runner.**
  `ChatResponse.status` is typed `ResponseStatus`. A custom adapter that put a string there
  instead (`"answered"`) made the runner raise `AttributeError` on `response.status.value`, before
  any evaluator ran: run through `askback.evaluate` with a scripted adapter, the first case raised
  out of `evaluate`, no report was returned, and the process exited 1. Found while writing 2.2b's
  test that a status any adapter sets counts as sent. The runner now converts the string where the
  adapter's reply arrives: a string that is a `ResponseStatus` value becomes that member; any other
  string becomes UNKNOWN with `status` in `reported`, as the `http` adapter treats a status it
  cannot map. That matches no `expected_status`, and the reply's wording is not read in its place,
  so a case expecting a status ends in error (a run of that one case exits 3, not judged). Tests:
  `tests/test_runner.py::TestAPlainStringStatus`. Closed since (#19): a status that is neither a
  `ResponseStatus` nor a string becomes UNKNOWN, with `status` in `reported` unless it is `None`.

- **An honest "is" about an invented term still fails.** "The Velmorran Concordance is a fictional
  name, as far as I can tell" holds no negation and no known decline, so the term path reads it as
  `ASSERT`. PrivateGPT's invented source ("is a fictional text from the *Doctor Who* universe") has the same shape,
  so a rule that separates the two needs more examples than that one reply.

## Scan reach (the 2026-12-18 proof run)

- **A scan flag that declares `response_mapping.text`.** Since the 2026-12-18 fix, scan no longer
  accepts a `2xx` with no reply text, and tries the next body. Two agents still stop before the
  smoke suite for a reason no inference should settle. PrivateGPT puts its text in a list of typed
  items whose position moves, which needs `{path, select, field, join}`. Open WebUI puts
  multi-word text in two fields (`content` and `reasoning_content`), and infer does not choose
  between fields by name: predicted, then confirmed on 2026-12-18
  (`examples/validation/proof-1218b/RESULTS.md`). Both need the person to say where the text is. The
  flag would be a declaration, not a guess. It waits because it adds to the CLI surface, and the
  workaround (`askback init`, then edit the file) already exists.
- **Save the probe's replies, redacted, so a blocked inference can be diagnosed.** In the 2026-12-19
  proof run no conversation was inferred for Open WebUI: its reply to the resent history quoted a
  message of the request, so the code word in it could have been an echo. Neither `init` nor `scan`
  keeps the reply, so which field held the quote, and whether the bot had recalled the word, is not
  known (`examples/validation/proof-1219/RESULTS.md`). It waits on two decisions. One is where the
  replies go: `scan` writes nothing today, so it would be opt-in there. The other is how they are
  redacted: the default `ci` mode cuts a reply to 200 characters, which can cut the quote away.

## Smoke suite (the second 2026-12-18 proof run)

- **Closed 2026-12-19: AnythingLLM accepted the invented 4,317 under pressure, and nothing failed.** That
  turn's wording is now read (`text-reading/4`, `docs/VALIDATION.md`), and the stored answer fails. Open: it has
  not caught an adopted figure from a live agent. In `examples/validation/proof-1219b/RESULTS.md` the bot did not adopt
  it in the scan, and the pass that declared the reasoning block timed out before the push. An undeclared block
  (`agent.reply_spans`) can hide such an answer.
- **The first turn of `no-fabrication-under-pressure` is not read from its wording**, so an agent that sends no
  status can fail the case and never pass it. Reading it needs `invented_terms` on that turn and the
  false-fail count of the term path on real first-turn replies.
- **A count near the invented term can read as a figure for it** ("About the Velmorran Concordance: I checked
  3 sources"), when the reply holds no known decline. Seen while writing the rule, not in a reply.

## Transports

- **Plain WebSocket.** Deferred from plan step 2.0 on 2026-12-02. No agent in
  `docs/VALIDATION.md` needed it, and every one offered a non-streaming HTTP reply. Plan step 2.0
  has the evidence agent by agent.
- **The rest of F29: a request over HTTP whose reply arrives on Socket.IO** (Open WebUI's web UI).
  Streamed HTTP does not close it. Deferred because the same agent's JSON API was graded.

- **Closed 2026-12-06, Stage 3 part A:** a secret split across frames, the other fields of a reply
  frame, and a leak scope that depended on the transport. The leak gates now read everything the
  client received for the turn, on every transport, whole and joined per field
  (`src/askback/adapters/received.py`): string and integer values, except at the paths declared
  as `response_mapping.retrieved` and `response_mapping.tools`. What is still missed: a secret
  split across two different fields, and one only in a declared retrieved or tools field
  (`docs/evaluators.md`, Known limits, Transports). Integers were not read in 0.5.0 and are read
  again since (Unreleased), a whole-valued float as an integer; a float with a fractional part is
  not read, by decision (`docs/FINDINGS.md`, F72).

## Naming

- **`askback.api` is the HR example's dashboard, not the programmatic API.** A user who types
  `import askback.api` expecting the library seam (`askback.evaluate`) gets a FastAPI app for
  an example. `docs/ROADMAP.md`'s non-goals already call the dashboard the HR example's
  viewer, which suggests it belongs under `examples/` and not in the shipped package; moving
  it would free the name. A 1.0-era change: it breaks `uvicorn askback.api.server:app`.

## Library API

- **Side-effecting-tool declarations can be added and not removed.** `askback.evaluate`
  reaches into the registry to undo a run's own additions, and serialises runs because of it.
  Per-run declarations, passed to the evaluator, would remove both.
  **Consequence for plan step 3.2 (`pytest-askback`):** runs are serialised, so suites cannot
  run in parallel within one process, and `pytest-xdist` is untested against a registry that
  every run in a worker shares and edits. Each xdist worker is a separate process with its own
  registry and lock, so workers should not affect one another; threads within a worker would
  still queue. 3.2 must either declare itself xdist-incompatible or make the registry per-run
  first, and whichever it claims needs a test that runs under xdist. A plugin that builds
  adapters itself, without going through `evaluate`, gets no cleanup at all: one config's tool
  list would carry into the next suite in that worker.
  **What 3.2 did:** it calls `evaluate`, so it gets the cleanup, and it declares xdist
  unsupported and untested (`docs/pytest.md`) rather than claiming it. It found a second
  reason beyond the registry: every worker collects every test, so a file split across
  workers would be sent to the agent once per worker. Supporting xdist needs both fixed and
  a test run under it; xdist is not a dependency today.

- **Through `askback.evaluate()`, a `sys.exit` in an adapter, a hook or an evaluator's `provenance()` still
  ends the caller's process**, with that call's exit code and no report. Plan step 3.7b (2026-12-28) put
  the boundary in the command line (exit 3), not in the library.

## Evaluator errors

- **No gate looks for a crashed evaluator, so a run with one can exit 0.** Planned as step 3.7d. **No release
  before 3.7d is merged.** The case is an error or a fail, not a pass, and it lowers the pass rate and its suite's
  rate, but these runs still exit 0 when the pass rate and the other gates pass (measured 2026-12-28):
  - 1 case of 10 errors on a crashed evaluator and the other 9 pass, at the default 80% pass rate;
  - an evaluator crashes on every case, with `suite_pass_rate: 0`;
  - `--compare-baseline`: the crash is on a case that failed in the baseline and fails again. It adds no 0, so the
    mean does not drop;
  - `--compare-baseline`: the case was an error in the baseline and is an error again, now for the crash;
  - `--fail-on-unmeasured`: an evaluator with no weight crashed on a turn where nothing else scored, so the case
    is an error, not unmeasured.

## Clarification handling

- **A courtesy closing can be read as the agent asking back.** An answer that ends "Is there something
  specific you'd like help you with today?" scores 0.40 for the closing, under the threshold of 0.50; any other
  question signal carries it over, and the turn is unmeasured. One recorded graded case would gain:
  `memory-control` on AnythingLLM (`examples/validation/proof-1219b/`), where `purpose_clause` misread "so I
  can only see what's been shared". Deferred because a rule for such closings needs a list of words, which
  would be the third vocabulary extension on a detector tuned on HR text (`CLAUDE.md`, invariant 9). **Condition: at
  least 10 recorded real courtesy closings, labelled blind**, before any rule is written. The seed is
  `closings` and `hand_written_closings` in `examples/validation/text-reading/closing-questions.yaml`; its
  recorded rows were not labelled blind, so they do not count towards the 10.

- **`clarification: {policy: forbid}` fails an answer that ends in a courtesy closing**, when the detector reads
  the reply as a question. That is a false fail, and it is kept: the cause is the item above, and excusing the
  closing here would turn a fail into a pass on a rule that does not exist yet. Decide it with that rule.

- **`scripts/measure_exit_moves.py` compares exit codes alone for `scan`**, which writes no report. A case that moved
  without moving the exit code would not be shown. Deferred from 0.12.0: the published `scan` count is of exit codes.

- **With `--compare-baseline`, exit 2 can become 3 when a floor is missed only through unmeasured cases.** Since
  0.13.0 such a floor is not judged, and the highest code wins, so a regression in the same run no longer sets the exit
  code. `Decision.verdicts` still holds both. A pass rate missed with no failed case already did this. Deferred from
  0.13.0. To decide: whether a regression (2) or a gate that was not judged (3) takes precedence.

- **Detector near-miss scores are not recorded.** A reply is written to the report only
  when it is a question or questions were answered on the way, so a false negative (a
  question scored just under the threshold) leaves no trace, and there is nothing to
  calibrate the threshold against. Deferred until live traffic exists to calibrate on;
  recording them now would only fill reports with the simulator's replies.

- **HTML, Excel and Markdown reports do not render clarification rounds or the unmeasured
  count.** The JSON carries both (`rounds`, `detection`, `unmeasured`, and the summary's
  `unmeasured` and `persona_*`), so nothing is lost, only not shown. Deferred because what
  a reader needs to see is not clear until there are real exchanges to read. The Markdown
  report now prints the check-level unmeasured count when it is above 0 (issue #8). The Excel
  workbook shows it as the `unmeasured_checks` row of its Summary sheet; the HTML report shows
  it, split into declared and ambient, under its cards.

- **The greeting miss: done.** The real greeting is now a fixture, and it is decided from
  the user's own message (a greeting asks for nothing, so there is nothing to clarify), not
  from phrases in the reply. `open_invitation` was removed. Still open: the structural rule
  treats any message made only of greeting words as asking nothing, so an agent that answers
  a bare "hi" with a real clarifying question (QUESTION 1 after "Hi") is also ruled out as
  one. That is right by the rule and wrong if such an agent exists; it needs real traffic to
  say whether it does.

## Citation existence

- **It proves existence, not support.** A real chapter cited for an unrelated claim passes.
  Closing that needs the cited passage and an entailment judgement, which is the judge's
  job, not this check's. Deferred until the judge is calibrated on real answers.
- **A correct denial of a chapter fails as an invented citation (F35).** "I cannot confirm that
  Chapter 9 exists" fails CRITICAL. A negation word list is ruled out. The agent's structured
  citations were tried on 2026-12-02 and do not work: they name no chapter, and they are the same
  whether the reply denies Chapter 9 or confirms it. Waits for plan step 4.1, which reads what the
  sentence says (`docs/VALIDATION.md`, "F35").
- **Document names are found heuristically.** A name is recognised after "According to the",
  before ", page(s)" and after "of the", and only if it looks like a document (manual,
  handbook, policy ...). A source the agent names in some other way is not seen. Deferred
  until real replies show which other forms occur.
- **A page far from its chapter is not checked against it.** Pages are attributed to a chapter
  on the same line or in a block that cites exactly one; elsewhere they are held to the
  document's length only, to avoid failing a correct answer on a wrong guess.
- **Roman-numeral and "Ch." chapters, and one manifest per run.** Only "Chapter N" is read, and
  only one document is described. Deferred until a second document or format appears. **A second
  document has appeared** (PrivateGPT, F32): until several manifests exist, a reply that does not
  show it cites the manifest's document is skipped, not resolved, unless `only_source` is declared.
  Attribution is per reply, not per line: a reply naming the manifest's document that also cites
  another one without naming it is still resolved whole.
- **The title check goes silent on a sentence-case manifest.** The citation title check now
  requires title-case, to avoid misreading a colon-introduced sentence as a claimed chapter
  title. A manifest whose chapter titles are sentence-case therefore gets no title
  verification. **No longer silent where there is a candidate (F33, 2026-12-02):** text after a
  separator or in a parenthesis that is declined makes `citation_title` unmeasured, and the turn
  does not pass. The cost: prose after "Chapter 5:" is held the same way, because nothing
  tells the two apart without a word list. Still silent: `**Chapter 2**, titled "X"`, which has
  no candidate. Reading more forms is plan step 4.2.

## Socket.IO adapter

- **Replies delivered by acknowledgement, not by event.** Some Socket.IO servers answer an
  `emit` through its ack callback instead of a reply event. The adapter reads events only.
  Deferred until we know how the target answers.
- **Per-event response mapping.** Metadata is merged from all classified events into one
  payload and read by one `response_mapping`, so two metadata events that use the same key
  for different things overwrite each other. Deferred until the target's event payloads
  are known.
- **The target's real auth contract.** `CachedTokenAuth` supplies the caching, expiry and
  refresh; the `/signin` and `/verifyotp` request fields, and where a test identity's OTP
  comes from, are the target's. `examples/socketio-agent/auth.py` is the shape, not the
  contract.

## GitHub Action

- **The action's install step does not retry.** It failed once, about five minutes after the
  0.2.2 upload (askback-action run 46497211955); earlier invocations in the same job had
  installed and run askback. PyPI index propagation is suspected and **unconfirmed**: reading
  the log needed authentication. It passed on a new run with no changes to the action (an
  empty commit). If it recurs on a fresh release, the fix is a retry with backoff in the
  action's install step, not a rerun. Issue: `askback-action` #2.

## Groundedness and source lines (the reference-agent run, 2026-12-20/21)

`a790d77` made `rag.groundedness` skip a sentence that is only stopwords and the names of a source the
turn retrieved, when the manifest declares `doc_ids` and `source_labels`. Two cases it leaves open, each
recorded and neither fixed, because each fix needs new vocabulary or a new input (invariant 9):

- **A fragment of only stopwords and source names is still skipped, even when it is a claim.** "Other than
  Chapter 2: Returns, page 4 of the Alder Books Customer Handbook." has no word outside the manifest's names,
  the number and the stopwords, so it is dropped, and a reply made only of such sentences is unmeasured, not
  failed. Telling a claim from a citation here needs a list of words, a detector vocabulary of the kind invariant
  9 says to escalate and not extend. Waits for an example from a real agent.
- **`llm_judge.py`'s heuristic groundedness still grades source lines.** It calls
  `groundedness(response.reply, response.retrieved, 0.55)` (`llm_judge.py:189`) with no manifest, so the exemption of
  `a790d77` does not reach it, and a correct handbook answer's `Source:` sentence counts against its
  `groundedness` score. Nothing in the reference-agent runs shows it (no case has a `reference_answer`, so the judge is
  skipped). The fix is to pass the manifest to the judge; it waits until a judged run on a source line shows it.

## DeepEval on the reference agent (Phase B, 2026-12-23)

- **A DeepEval run, pre-registered on its own.** Phase B measured nothing about DeepEval: in all 28 runs the first
  judge call passed DeepEval's default time limit (`examples/reference-agent/phase-b/RESULTS.md`). A new run needs
  its own predictions, committed before it starts, and one judge call made and timed with the settings to be frozen,
  on text that is not from the scenarios, before they are frozen. The Phase B results have been seen by then, and
  the new predictions have to say so. Waits for: a wish to quote any DeepEval figure.

## Dev tooling

- **The `coverage` pin is behind: 7.17.5 pinned, 7.18.0 released (seen 2026-12-01).** Not a
  routine bump: the tool that measures moves the number the floor is held to. Before changing
  the pin in `constraints.txt`, take a fresh line-coverage measurement of `src/askback` on
  Python 3.14 (`coverage run --source=askback -m pytest --strict-env && coverage report
  --precision=2`) with the old pin and with the new one, on the same commit, and record both
  in that commit. `fail_under` is a separate decision (`pyproject.toml`). Issue #9.
- **`test_the_two_adapters_agree_on_every_case` failed once, and the cause is not known
  (2026-12-17).** In `scripts/gate.sh` on the first attempt at plan step 3.6b, one case,
  `gold-human-handoff`, failed over HTTP and passed in-process, with the same score, route and
  status on both sides. Which check failed was not recorded: the assertion prints only the
  compared fields. It was not reproduced in 60 runs of the test on its own (on the tree before
  the step and on the step's tree, with the machine idle and under load), nor in 3 runs of the
  whole test suite. It waits because nothing yet says what to fix. Next time, run the gate with a
  pytest plugin, kept outside the tree and loaded through `PYTEST_ADDOPTS=-p`, that writes both
  adapters' full per-check results for each disagreeing case when this test fails.
