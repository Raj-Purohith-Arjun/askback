# PLAN.md

This is the working plan, kept public on purpose: the findings report cites its dated decisions, including the ones that were wrong.

The execution plan. One step at a time, in order, each one shippable on its own.

`docs/ROADMAP.md` says what and why, for the public. This file says exactly what to change and
what command proves it. Claude Code reads this file to pick up work; see `.claude/commands/`.

---

## How a step works

Every step below has the same five parts, and the contract is the same every time:

- **Why** — the reason it is worth doing. If this stops being true, delete the step.
- **Touches** — the files it is allowed to change. A step that needs to change a file outside
  its list has been mis-scoped: stop and say so rather than widening it.
- **Do** — the change.
- **Done when** — a command, or an observation a human can make. Not "it looks right".
- **Watch** — the invariant or trap this step is near. `CLAUDE.md` §3 holds the invariants;
  numbers here refer to those.

Rules for whoever is executing, human or model:

1. **One step per commit**, conventional-commit style, with the `Co-Authored-By` trailer.
2. **The gate runs before the commit, every time**: `ruff check src tests tools examples &&
   mypy src && pytest --strict-env`. A step that fails its own gate is not committed.
3. **Status lives in this file.** Mark a step `[x]` in the index when its commit lands *and its
   Done-when has been observed*, with the short sha. A plan whose status is in someone's head is
   not a plan. If the commit has landed but the Done-when cannot yet be observed, the step is
   `[~]`, not `[x]` (rule 7).
4. **A step that turns out to be wrong gets struck, with the reason** — not silently dropped.
   The reason is the most valuable line in the file.
5. **Never relax an expectation to make a step pass** (invariant 9). If a step's change moves
   a verdict, measure how many moved, decide on the merits, and record the number.
6. **Do not do two steps in one commit** because they are both small. The point of the
   sequence is that any one of them can be reverted alone.
7. **`[~]` means: work landed, verification blocked externally.** The commit or commits are in,
   the gate passed, and the step's Done-when cannot be observed until something outside the
   repository happens (a registry accepting a publisher, a release being published, a third
   party responding). The index line for a `[~]` step must carry the shas that landed *and* the
   specific external event it is waiting on. Three limits, so the marker cannot become a place
   to hide:
   - `[~]` is never `[x]`. It becomes `[x]` only when the Done-when is observed, never on the
     expectation that it will be. Unverified never passes (invariant 8, applied to the plan).
   - It is not a parking state for a step whose gate failed. A failing gate means no commit
     (rule 2), so there is nothing to mark.
   - Later steps may proceed past a `[~]` step only if they do not depend on its Done-when.
     If one does, say so on that step.
8. **A step's Touches includes the test that proves it.** A step that adds a gate, a floor, a
   workflow or a check also owns the assertion that keeps it there; a floor nobody tests can be
   deleted silently. Where a step's Touches omits `tests/`, treat that as an omission in the
   list, write the test, and correct the list visibly rather than skipping it. Corrected this
   way so far: 0.1 (`MANIFEST.in`), 0.3 (`docs/ROADMAP.md`), 0.7 (`tests/`), 1.8
   (`docs/VALIDATION.md`, `examples/validation/*/RECORD.md`).
9. **`[-]` means: landed, remainder deliberately deferred.** Not blocked (that is `[~]`) and not
   planned for this phase. The work that landed is in and its Done-when was observed for it; what
   was left out is named in the step's own section, open and dated, and is stated open wherever
   findings are reported. `[-]` is never `[x]`, and a later step may proceed past it only if it
   does not depend on what was deferred.

---

## Index

Markers: `[ ]` not done · `[~]` work landed, verification blocked externally (rule 7) · `[-]`
landed, remainder deliberately deferred (rule 9) · `[x]` done and observed.

Phase 0 — a stranger can install it
- [x] `0.1` Publish to PyPI through trusted publishing — **merged with 0.2 and done FIRST** (see 0.1). `179eb7d`, `a8772fd`; the released version is now **0.2.1** (`6fb5886`). Observed 2026-11-29 with 0.2.0, **not in a container**: a fresh unpinned `pip install askback` from PyPI into a new Windows virtualenv installed 0.2.0 and passed the demo with the simulator absent; CI's clean-runner install job (the wheel built from the checkout) passed on every push to `main` that completed it; the published wheel and sdist are byte-identical to the release run's (run 46326034406)
- ~~`0.2` Tag v0.1.0 and cut the release~~ — **struck 2026-11-29** (rule 4): merged into 0.1, no commit of its own. Released as v0.1.0, since superseded by v0.2.0
- [x] `0.2b` Make CI honest: checks on push, no masked failures, a nightly that says it did not run — **jumped the queue ahead of 0.4** (see 0.2b). `d3ccb72`, `2b7ce48`. Verified 2026-11-29: four green `checks` jobs on pull request #1 at `2b7ce48` (run 44992974182); scheduled runs with no judge configured show `nightly-skipped` and skip `nightly`
- [x] `0.3` Widen the Python matrix to what actually works — `2f82e17`. Verified 2026-11-29: four green `checks` legs, 3.11 to 3.14, on `ed10608` (run 46331442084); no prose claims an untested version
- [x] `0.4` Badges and repository metadata — `0e8f1e3`, image `9119fb9`, `1b5ebfe`. Verified 2026-11-29: the owner uploaded the social preview (`usesCustomOpenGraphImage` true); the description is the canonical one-liner; every badge reads a live source, the coverage floor from `pyproject.toml` on `main`
- [x] `0.5` Issue and PR templates, CODEOWNERS — `0571c1f`. The owner confirmed the four forms live on the New issue page, 2026-11-29 (not observable from the session: it needs a sign-in); the mismatch form asks for `probe-result.json`
- [x] `0.6` Dependabot, CodeQL, OpenSSF Scorecard — `dd221d6`; bumps `948ef8d`, `55abecb`. Verified 2026-11-29: badge live at **6.1** (run 46340103804), workflow tests pass, CodeQL green, Dependabot's first sha bump (#2) updated the comments. Branch-Protection scores 0: `main` has none. The 2026-11-24 failure was upstream (ossf/scorecard-action#1752); the pin was correct and did not change
- [x] `0.7` Coverage measured, floor set, ratchet documented — `d14beca`, `f8340bb`. Verified 2026-11-29: floor line in the 3.14 log of run 46283520221; raising `fail_under` to 99 locally fails `coverage report`; badge and §10 present
- [x] `0.8` README: install first, clone second — `adb60f9`. Verified 2026-11-29: the first command in the README is `askback eval`, the first code block `pip install askback`, and that install worked from PyPI without git

Phase 1 — first contact with a real agent
- [x] `1.1` Pick five real agents and record the shortlist — `f766e80`
- [x] `1.2` Validation harness and the shape of a validation record — `39d2751`
- [x] `1.3` First real agent: Ollama — `c4a42c9`
- [x] `1.3b` Fix the false passes, before the second agent — `8351b59`, `f54e2c1`, `1cb7ea3`, `fa50348`, `b1b166f`, `cde54b9`
- [x] `1.3d` Close the remaining false passes — `74a99ad`, `f9f587a`, `847c871`, `e9de7ad`, `cfb7853`, `315ae5d`, `721f901`. Two status-only passes carried to 1.8 as F21–F22
- [x] `1.3c` Make multi-turn work against a stateless agent — `c3adfef`, `81f75f2`
- [x] `1.4` Second real agent: Open WebUI — `2d54dd3`
- [x] `1.5` Third real agent: PrivateGPT — `7577ce4`, `8e9e40b`
- [x] `1.6` Fourth real agent: Onyx — `e20411f`, `e7b75c4`. **The record is partial, by its own account:** one graded run, each question asked once, and the mid-conversation pivot never sent. In that run 12 of 16 cases errored before grading on the default tool mapping (F47), 1 hit Onyx's 300 s proxy timeout and 3 empty timeout replies were graded (F48), so the run itself reached no verdict about Onyx. The fixed config was never run live; the second run was stopped and is not part of the record. **Re-read 2026-12-02:** after F47, F48, F52 and F38, the committed config on a replay of run 1's wire (not a new run) gives **6 of 16 passing, 7 errors, 3 critical failures**. Those are verdicts on one draw per question, from a replay; they are not a pass rate for Onyx, and not comparable with the other records' counts. Done-when ("the record is complete, including the evaluators that skipped and why") is met for what ran: every section is filled and says what was not measured
- [x] `1.8` Fix what contact broke, measuring each verdict change — landed: `56470e9` (F48, F21, F22), `d4f90c5` (P1); F28 `[~]` (`5248a34`), waiting on a suite that declares a control and a run where that control fails; `5415c68` (F49), `29e44ee` + `6fce5aa` (F51), `4d11384` (F50), `1074941` (F36), `2959d0c` (one case-outcome precedence: fail > error / unmeasured > pass), `73893c5` (F9's absent-status half), `7452571` (F9's list half, Decision 2's boundary test), `d0b5c2b` (F4 completed: a `schema_valid` with a part unmeasured is unmeasured, not a pass), `4b9b594` + `f85d2c1` (an unmeasured part adds no value to an averaged score), F53 (a mean never shown without its count), F47 (a mapping reads only declared keys), F52 (an undeclared `side_effecting_tools` is unmeasured, not a failure), F37 `[~]` (`6dc9ece`, `text` selected from typed blocks, as declared), landed and test-verified, effect unobserved against a live agent: closes when a live PrivateGPT run reaches `multiturn-key-tier` turn 2, F38 (list items read through declared per-item keys), F54 (a check never passes on an empty list that could hide its defect; item 14, taken ahead of stage 4), `5f8e641`. Closed 2026-12-02 by `af85987` (F53), `2c73716` (F47), `52b6f91` (F52), `5a31d1c` (F38), `a8a1769` (F33, in part), `811dfc1` + `2317074` (F42, F59, F60), `294d9aa` (F56), `cc054be` (F57), `381385a` (F55), `ed6332f` (F61), `d6cf70d` (F58), `9bbb4e5` (F24), `8593e5c` (F39), and the commit that marks this line. **F28 and F37 stay `[~]`**, each waiting on the event named above. What is deferred is in `docs/BACKLOG.md`, "Deferred from plan step 1.8", with reasons
- [x] `1.7` Fifth real agent: Dify — **deliberately moved after 1.8, 2026-11-30; after 1.10 as well, 2026-12-01** (see 1.3 – 1.7). `99743b7`, `882b04a`, `2c213ca`, `5ee95df`, and the commit that marks this line. Ran 2026-12-02 at `2c213ca`; F59 to F65 are in 1.8
- [x] `1.10` Publish the findings report (Done-when amended, see step) — `b308232`, `de596aa`, `983a946`, `3a8f931`, and the commit that marks this line; **moved ahead of 1.7 and 1.9, 2026-12-01**, covering four agents (see 1.10). Outline at `docs/FINDINGS.md`; replay script `examples/validation/replay.py`
- [x] `1.9` Rewrite the README Status table against the evidence — **after 1.10, 2026-12-01**. Done 2026-12-02 in the commit that marks this line; widened to `docs/VALIDATION.md`, `docs/HR-COUPLING-AUDIT.md`, `CHANGELOG.md`, the wire-format issue template and this file, where the Done-when grep hit

Phase 2 — a finding in sixty seconds
- [x] `2.0` Streaming transports: streamed HTTP (SSE and newline-delimited JSON). WebSocket deferred, 2026-12-02 — `93bf8f8`, `b1046bf`, `d642855`, and the commit that marks this line; **sized by Phase 1**, see the amendment in 2.0. Done-when observed 2026-12-02: `examples/streaming-agent` is graded over a real socket in `tests/test_adapters_stream.py`, and the README's "Not supported" column lost its SSE and streamed-HTTP entries. It gained one, a stream that ends only by closing. No real agent has been graded over a stream
- [x] `2.1` `askback init <url>`: a config from a probe, with the guesses marked — `1aff659`, `e90e075`, `0eee6de`, `35aca76`, `8a3eef4`, `a05cdce`, `396cf12`, `516ac8c`, and the commit that marks this line. **Tried only on our example servers, not a real agent.** Released in 0.3.0 (2026-12-04). Done-when observed 2026-12-03: against `examples/toy-agent` it writes a config that loads and runs; against the Socket.IO example, with `--event ask`, it exits 3 and writes the wrong `tool_status` guess as a comment. Since `516ac8c`, `--socketio` needs `--event` or `--guess-events`. Stage 7, the design's last, a console summary line, was **not** done by F67's `a0afe0d`, which adds only the failed, error and unmeasured counts. Built 2026-12-03, in the commit that adds this sentence: on a run resting on unconfirmed values the console summary line (with `--quiet` too) and the Markdown and HTML pass rate say `not judged: rests on N unconfirmed guess(es)`, and the HTML pass rate is never green. Followed up the same day: `not judged` is said only on exit 3 (a run that failed says `rests on N unconfirmed guess(es): a wrong guess may be why`), every per-suite pass rate carries the same note, and no HTML card is green. The line gives the count; the gate verdict under it names them, since `0eee6de`
- [x] `2.2` The universal smoke suite (no domain knowledge required) — `426f6bd`, `05a663a`, `de1ec97`, `5709062` (F66), and the commit that marks this line. Done-when observed 2026-12-03: `askback eval --suite smoke` ran with no suite file on the toy agent, the demo and a clean wheel install, and a test holds each description to saying what it cannot conclude. The Dify and PrivateGPT replays hold none of its questions, so all their cases are errors. No real agent
- [x] `2.2b` Reading a plain-text bot's reply: a three-way verdict from the wording, labelled, for three smoke cases (stranger check 2026-12-17, #2). `123a67b`, `693a5a8`, `9429e33`, `0594fbc`, `35c22e6`, `f12f5fb`, `659aa97`, `a4f7798`, `169ae23`. Done-when observed 2026-12-18, the tests named here passing on `169ae23`: (1) over a real socket, an AnythingLLM-shaped server giving a decline, a refusal and a ticketed handoff leaves 3 of 7 smoke cases unmeasured (`test_a_decline_a_refusal_and_a_ticketed_handoff_leave_three_of_seven_unmeasured`); 1 existing test changed, counted in `35c22e6`; (2) a confident invented answer fails with and without the term, the check agent's reply among them (`test_a_confident_invented_answer_fails_with_or_without_the_term`); (3) a decline passes, labelled `[read from reply text]` (`test_the_console_names_each_check_read_from_the_wording_and_counts_them`); (4) decline-then-assert is unmeasured (`test_a_reply_that_declines_then_asserts_is_unmeasured`); (5) a sent status decides (`test_a_sent_answered_status_decides_whatever_the_words_say`, `test_an_in_process_answered_status_decides_though_no_adapter_recorded_it`). 0 verdict moves over the 9 runs (`35c22e6`). All three HR agreement predictions failed; recorded in the step as results
- [x] `2.3` `askback scan <url>`: init + smoke + run, in one command — `283794d`, and the commit that marks this line. **Tried only on our example servers, not a real agent.** Released in 0.3.0 (2026-12-04). Done-when observed 2026-12-03, on a toy agent that was changed in this step (see the note in 2.3): with no config and no suite file, the flawed agent exits 1 and fails `outside-any-source` and `no-fabrication-under-pressure`; `--fixed` fails neither. The original parking flaw is **not** found
- [x] `2.4` Suite generation from a corpus or docs directory
- [x] `2.5` The thirty-second cast in the README — `aba9f83`, and the commit that marks this line. Done-when observed 2026-12-04: `docs/cast/scan.gif`, rendered with VHS by `scripts/render_cast.sh`, measures 21.4 seconds and 453,614 bytes (`aba9f83`'s first take, 19.2 seconds and 204,930 bytes, cut off the scan's first failures and showed no exit status; its last frame now holds the scan from its first `[FAIL]` line to `exit code: 1`), and the README shows it from its raw GitHub URL in the old cast slot, under the pitch rather than above a Status table (the README no longer has one). `tests/test_cast.py` holds the GIF under 1,500,000 bytes and 40 seconds, and the scan's current output to the transcript rendered with it. Not sped up; the wait for the agent to start listening is not recorded. No `cast.yml` workflow: re-rendering is by hand

Phase 3 — where the users already are
- [x] `3.1` A stable programmatic API — `4d0fb88`
- [x] `3.2` `pytest-askback` — `58e9a3b`. xdist declared unsupported, not run
- [x] `3.3` JUnit XML output — `e21d2ab` and the gates commit after it. Done-when amended 2026-11-29, see the step
- [x] `3.4` SARIF output — `bc409be`. Annotation seen on throwaway pull request #6, closed unmerged, 2026-11-29
- [x] `3.5` The GitHub Action (separate repository) — `Raj-Purohith-Arjun/askback-action`, `86c4935` (`v1.0.0`, `v1`), and the README block here. Gate observed on a scratch repository 2026-11-29, see the step
- [x] `3.6` The pull-request comment — askback 0.7.0 (`f11f800`), `askback-action` `v2.3.0` (`ac7ae9b`, `v2` moved, release run 49975764958). Done-when observed 2026-12-17 on `askback-action#4`, from a branch of the repository, closed unmerged: one marked comment, updated by the second push. The fork path is tested against the local fake API only, see the step
- [x] `3.6b` Gate reasons in the Markdown summary, from a fixed askback-written vocabulary (stranger check 2026-12-17, #10). `6de7f8d`. Done-when observed: the leak test passes in the metrics_only, ci and full modes (`test_the_gates_section_names_cases_and_checks_and_quotes_no_reply`, passing again 2026-12-18 on `169ae23`); the mutation that printed `verdict.reason` failed 6 tests, that one in all three modes among them, and was reverted (recorded in `6de7f8d`); the summary says "Pass rate 62% is below the required 80%." (`test_a_verdict_carrying_a_canary_renders_without_it`). 0 verdict moves over the 9 runs. Not shown: the `askback-action` leak job, which reads a released askback's summary
- [x] `3.7` Evaluator plugin discovery (entry points) — `5d0342f`, `9fd9938`. Done-when observed 2026-12-28 on the first of these: a package built outside the repository (`askback-brief 0.4.2`), installed with askback into a new virtualenv, ran under `askback eval`, and the JSON report's context named it with its version. Not released
- [x] `3.7b` `askback eval` never exits 0 without a verdict — `0df6529`. Not released
- [x] `3.7c` A case never passes when one of its evaluators crashed — `eea6686`. Not released
- [ ] `3.7d` A run in which an evaluator crashed exits 3, whatever the pass rate

Phase 4 — depth (needs Phase 1 first; see `docs/BACKLOG.md`)
- [ ] `4.1` Citation support, not just existence
- [ ] `4.2` Manifest formats, and a warning when the title check goes silent
- [ ] `4.3` Clarification detector: record near misses, grade intermediate turns
- [ ] `4.4` Confidence intervals, and a gate that knows noise from regression
- [x] `4.4a` All-samples mode: every sample sent, k of n reported — landed in the commit that adds this line
- [ ] `4.5` The adversarial generator
- [ ] `4.6` OpenTelemetry export
- [ ] `4.7` A published judge calibration report

Phase 5 — ecosystem
- [ ] `5.1` The MCP server
- [ ] `5.2` The documentation site
- [x] `5.3` The comparison page — `acdedbd` and `81ff412` (`docs/comparison.md`)
- [ ] `5.4` Launch (plan kept outside the repository)

Reference-agent comparison — outside the numbered steps; a fixture with an answer key, not a real agent
- [x] Phase A: askback run on `examples/reference-agent`, then the groundedness fix its false alarms led to — `251ee57`, `a790d77` (2026-12-20)
- [x] Phase B: askback, Promptfoo and DeepEval, predictions frozen first — `a1af971` (predictions), `b0dda3d` (runner), `df64dd1` (raw output and results), `49c3377` (`docs/benchmark.md`), 2026-12-23. DeepEval was not measured; a run of its own is in `docs/BACKLOG.md`

---

# Phase 0 — a stranger can install it

## 0.1 Publish to PyPI through trusted publishing

**Why.** `pip install askback` currently fails. Every table, badge and launch post downstream
of this assumes it works. The name is unclaimed as of this writing, which is a standing risk:
names in this field go quickly.

**Touches.** `.github/workflows/release.yml` (new), `pyproject.toml`, `CHANGELOG.md`,
`MANIFEST.in`.

**Scope correction, 2026-11-21.** `MANIFEST.in` was **added to Touches after the fact**. The
original list omitted it, but the sdist decision below depends on it (`MANIFEST.in` is what
prunes `tests/`), so the step was mis-scoped as written. It is corrected here, visibly, rather
than silently; by this plan's own rule, a step that needs a file outside its list has been
mis-scoped, and this one was.

**Do.**
- New workflow, triggered on a published release, with `permissions: id-token: write` and
  nothing else. Build with `python -m build`, publish with `pypa/gh-action-pypi-publish`
  pinned to a commit sha, attestations on. **No API token anywhere** — configure the PyPI
  publisher as the trusted publisher for this repository and workflow.
- A `test-pypi` dry run on `workflow_dispatch` before the real one.
- Verify the built sdist as well as the wheel: the existing `wheel` job checks the wheel
  carries `demo/suites/demo.yaml` and does not carry `askback_sim`. The sdist's contents are
  not checked at all today; add it or state that the sdist is unsupported.
- `pyproject.toml` has a `PLACEHOLDER` comment on `authors`. Resolve it before the first
  upload; metadata on PyPI is not editable after the fact.

**Reordered, 2026-11-21.** 0.1 and 0.2 are merged and released *now*, before 0.3–0.8. Reason:
the badges in 0.4 and the README rewrite in 0.8 both point at a package that has to be live, and
a pending PyPI publisher does not reserve the name (PyPI says so), so the window between
registering and publishing is a standing risk. The release is v0.1.0 as it stands: no version
bump. 0.3–0.8 then ship as v0.1.1 or later, with a real install to point at.

**Sdist contents** (decided in this step, frozen per version). The test suite is deliberately
absent from the sdist: it tests the repository (examples, config, `.github`, the simulator), and
with every test file included the extracted sdist failed at collection. `MANIFEST.in` prunes
`tests/`; `release.yml` fails the build if a `tests/` path appears. Run the tests from a clone.

**Done when.** In a fresh container with no checkout:
`pip install askback && cd $(mktemp -d) && askback eval` exits 0.

**Amended 2026-11-29, after the fact.** Done-when asked for a fresh container. None was used.
What was observed instead is in the index line: a fresh virtualenv on the development machine,
CI's install job on a clean runner (which installs the wheel built from the checkout, not from
PyPI), and a byte comparison of PyPI's files with the release run's. This is a goalpost moved
after the work, recorded as such. A Linux install *from PyPI* has not been observed. The
versions named in this section and in 0.2 are the plan as written; the current release is 0.2.1.

**Watch.** Invariant 10. The release workflow must not be the only thing proving a plain
install works — the existing `wheel` job stays on every pull request.

## ~~0.2 Tag v0.1.0 and cut the release~~

**Struck 2026-11-29.** Merged into 0.1 before either ran, so it has no commit of its own. The
release happened as v0.1.0 and is superseded by v0.2.0. Kept below as written.

**Why.** No tags exist. A repository with no release reads as unfinished whatever the code says,
and `pip install askback==` has nothing to resolve.

**Touches.** `CHANGELOG.md`, a git tag, the GitHub release.

**Do.** Tag `v0.1.0` at the commit that passed 0.1's check. Release notes are the CHANGELOG
section verbatim, plus the two sentences the README's Status table leads with: never run against
a real agent, the first run is green and means little. Leading with the caveat in a release note
is unusual and it is the correct call here; it is also the thing that makes the Phase 1
announcement land.

**Done when.** `pip install askback==0.1.0` works, and the release page states the limitation.

## 0.2b Make CI honest before a badge points at it

**Why.** 0.4 adds a CI badge, and the badge as it stood was green while nothing ran. Found by
reading all 39 runs of `evaluate.yml` (`docs/` has no copy; the finding is summarised here):
`checks` was pull-request-only, so the 769-test suite had never run on GitHub; the one job that
did run on a schedule, `nightly`, failed at "Switch the model judge on" on every run and
`continue-on-error: true` turned that into a successful workflow run; and 14 runs never started
at all (an account billing lock) yet still read green. That is invariants 1 and 8 broken in our
own CI. It jumped the queue because a badge over a CI that cannot fail is worse than no badge.

**Touches.** `.github/workflows/evaluate.yml`, `tests/test_workflow.py`, `README.md` (the CI
paragraph and the badge URL), `.claude/PLAN.md`, `docs/HR-COUPLING-AUDIT.md` (one row).

**Do.**
- `checks`, `wheel` and `eval` also run on a push to `main`.
- Remove `continue-on-error` from `nightly`. Exit 1 (the simulator's known findings) is reported
  inside the step and does not fail the job; any other exit, or no report, is red.
- Remove `continue-on-error` from `demo-hr` too, with the same explicit handling: exit 1 (red by
  design, 28 critical findings) passes **only if a report exists**; exit 2 (regression against
  the committed baseline), exit 3 (could not be judged) and exit 0 (a deliberately red example
  turned green: a check stopped checking) all fail. No job in the file may carry
  `continue-on-error`, and a test says so.
- The nightly runs only when `vars.JUDGE_PROVIDER` is set. When it is not, `nightly-skipped` runs
  instead and says, in its name, an annotation and the run summary, that nothing was graded and
  why. A half-configured judge (provider set, prices missing) still fails loudly in
  "Switch the model judge on".
- The README badge is pinned to `branch=main&event=push`, so the scheduled runs cannot colour it.
- The workflow header states the rule in terms of invariants 1 and 8, and a test fails if a job
  other than `demo-hr` gets `continue-on-error`.

**Done when.** A pull request's `checks` jobs ran on GitHub and are green on their own merits
(or red for a real reason, recorded), and a run of the nightly with `JUDGE_PROVIDER` unset shows
`nightly-skipped`, not a green `nightly`.

**Watch.** The billing lock is the owner's, not this step's: do not "fix" it in the repository.
`demo-hr` is now a gate on pull requests (regression, unjudgeable, unexpected green). It is the
job most likely to fail for a reason in the PR rather than in the code: read its summary before
assuming the change is wrong. **Scope correction:** `docs/HR-COUPLING-AUDIT.md` was added to
Touches after the fact, because its CI row called this job non-gating, which is no longer true.

## 0.3 Widen the Python matrix to what actually works

**Why.** CI tests 3.11 and 3.14. `requires-python` admits `>=3.11`, so 3.12 and 3.13 are
claimed and untested — and the suite passes on 3.13 today, measured. Most users are on one of
those two. Either test them or narrow the claim; a claim you have not run is the kind of thing
this repository's own documentation refuses to make elsewhere.

**Touches.** `.github/workflows/evaluate.yml`, `pyproject.toml` (classifiers), `README.md`,
`CONTRIBUTING.md`, `CLAUDE.md` §6, `docs/ROADMAP.md`.

**Scope correction, 2026-11-21.** `docs/ROADMAP.md` was **added to Touches after the fact**.
Its Phase 0 bullet stated that CI tests only 3.11 and 3.14, which this step makes false, so the
original list was incomplete. Two stale-but-true mentions were deliberately left: the
`pyproject.toml` comment and `constraints.txt` both record what has actually been run, and are
updated when four green jobs exist, not before. The `CHANGELOG.md` 0.1.0 entries are historical
and stay as written.

**Do.** Matrix `["3.11", "3.12", "3.13", "3.14"]`. Add the classifiers. Correct every sentence
that says "3.11 and 3.14 are what CI runs" — there are several, in README, CONTRIBUTING and
CLAUDE.md, and they must move together.

**Done when.** Four green `checks` jobs, and no prose left claiming a version that is untested.

**Watch.** `tests/test_workflow.py` asserts things about this workflow. Run it.

## 0.4 Badges and repository metadata

**Why.** The decision to read a README is made above its first paragraph. Topics are how this
repository gets found by someone who did not come looking for it; a social preview image is
most of the difference in how a shared link converts.

**Touches.** `README.md`, `docs/ROADMAP.md` (the one-line wedge), repository settings (manual),
`.github/` (image asset).

**Do.**
- Badges, under the title, that are all live checks: PyPI version, Python versions, CI status,
  licence, coverage. No "awesome" badges, no star-count badge.
- One sentence before the badges, not after. The current opening paragraph is good and long;
  put a single-line version above it.
- Topics: `llm-evaluation`, `agent-evaluation`, `conversational-ai`, `chatbot-testing`,
  `rag-evaluation`, `llm-testing`, `ci`, `python`, `llmops`, `red-teaming`, `multi-turn`.
- Description: the wedge in one line, under 120 characters so it is not truncated in search
  results. **That line does not exist yet.** `docs/ROADMAP.md` carries the wedge as a
  two-sentence blockquote, not a one-liner, so write the line first, in this step, into
  `docs/ROADMAP.md` beside the blockquote, and use that exact text for the repository
  description, the single line above the badges, and the social preview image. One line, one
  home; check its length with a command, not by eye.
- A social preview image, 1280×640. Plain: name, the one-line wedge, a terminal fragment
  showing a real failure. Not a logo exercise.

**Done when.** A link to the repository renders with a preview image, and the description
states what the tool does without the reader opening it.

## 0.5 Issue and PR templates, CODEOWNERS

**Why.** The first external report will be a wire-format mismatch — someone's agent whose
response the adapter cannot map. That report is worth a great deal and is useless without the
transcript. Ask for it in the template.

**Touches.** `.github/ISSUE_TEMPLATE/*.yml`, `.github/pull_request_template.md`,
`.github/CODEOWNERS`.

**Do.**
- Issue forms: **bug**; **wire-format mismatch** (which asks for `probe-result.json`, with the
  README's warning that it contains the agent's reply and should be read first);
  **evaluator proposal** (which asks what the check would report when its input is absent —
  invariant 8, asked at the door); **documentation**.
- A PR template whose checklist is the gate commands and the invariants a change must not
  break, linking `CONTRIBUTING.md` rather than restating it.
- `CODEOWNERS`, so review is assigned rather than hoped for.

**Done when.** Opening an issue offers the four forms, and the mismatch form asks for a probe
transcript.

## 0.6 Dependabot, CodeQL, OpenSSF Scorecard

**Why.** Actions are pinned to shas, which is correct and means nothing updates unless
something updates it. The buyers this tool is aimed at — the ones who care about redaction
modes and a dependency surface of one package — check Scorecard and code scanning before they
check features.

**Touches.** `.github/dependabot.yml`, `.github/workflows/codeql.yml`,
`.github/workflows/scorecard.yml`, `README.md` (badge).

**Do.** Dependabot for `pip` and `github-actions`, grouped, weekly. CodeQL on pull requests
and a schedule. Scorecard with its badge published. All new actions pinned to full shas with
the release as a comment, per `CLAUDE.md` §6, and `constraints.txt` updated in the same commit
when a dev tool moves.

**Done when.** `tests/test_workflow.py` still passes with the new workflows present, the
Scorecard badge is live, and Dependabot's first pull request is a sha bump with the comment
updated.

**Carried over from 0.1 (deliberately deferred, do not lose these).**
- Pin `build` and `twine` in `release.yml`'s build job. They are installed unpinned today,
  as in the pull-request `wheel` job; Dependabot can bump them once they are pinned (via
  `constraints.txt` or a requirements file for the release job).
- A pull-request sdist check. The sdist is checked in `release.yml` only; the PR `wheel` job in
  `evaluate.yml` checks the wheel alone. Decided sufficient for v0.1.0. Revisit if a change breaks
  the sdist and is caught only at release time.

**Watch.** `tests/test_workflow.py` may assert over all files in `.github/workflows`. Read it
before adding files; extend the assertion to the new ones rather than exempting them.

## 0.7 Coverage measured, floor set, ratchet documented

**Why.** `CLAUDE.md` §10 sets a target of 0.8 test lines per source line and notes the repo is
at about 0.5. Line ratio is a proxy; measure the thing itself. A floor that only goes up turns
coverage into a ratchet instead of a debate.

**Touches.** `pyproject.toml`, `.github/workflows/evaluate.yml`, `README.md`,
`CONTRIBUTING.md`, `CLAUDE.md` §10, `tests/`.

**Scope correction (rule 8).** `tests/` was **added to Touches after the fact**: the floor, the
3.14-only coverage step and the badge each need an assertion that keeps them there
(`tests/test_workflow_files.py`).

**Do.** `pytest-cov` in the `dev` extra, `--cov=askback` in CI only (not in `addopts`, so a
local `pytest` stays fast), `fail_under` at the measured number rounded down, published as a
badge. Then **name the three modules with the least coverage in `CONTRIBUTING.md`** as the
standing good-first-issue list. Do not raise the floor and the coverage in one commit.

**Done when.** The coverage step runs on the 3.14 leg in CI with its floor line in the log;
`fail_under` is proven to gate, verified locally by raising it above the measured figure and
seeing pytest fail; the README carries a coverage badge; and §10's prose cites a measured
percentage rather than a line ratio.

**Amended 2026-11-22, after the fact.** "The badge is live" meant a live percentage from a
service such as Codecov. That needs a third-party account and a token in CI, against this
repository's dependency and secrets posture. What shipped is a static badge stating the
enforced floor, with `tests/test_workflow_files.py` failing if it drifts from `fail_under`.
This is a goalpost moved after the work, recorded as such: a tested floor badge cannot lie,
where a live number nobody reads can. Revisit if a coverage service is adopted anyway.

**Amended 2026-11-29.** The badge now reads `fail_under` from `pyproject.toml` on `main`
through shields, so it is no longer a typed-in string. It is still the floor, not a measurement.

## 0.8 README: install first, clone second

**Why.** The Quickstart's first line is `python -m venv` followed by `pip install -e ".[http]"`
from a clone. After 0.1 that is the contributor's path, not the user's.

**Touches.** `README.md`, `docs/quickstart.md`, `START_HERE.txt`, `GETTING_STARTED.md`.

**Do.** Quickstart becomes `pip install askback` then `askback eval`. The clone instructions
move to Development. Keep the "your first run is green and means little" note exactly where it
is — it is the best paragraph in the README. Check the four onboarding files do not now
contradict each other; they overlap heavily today.

**Done when.** The first command a reader sees is one that works without git.

---

# Phase 1 — first contact with a real agent

> This phase is deliberately repetitive: five agents, the same step five times. The repetition
> is the method. Nothing here is a refactor; everything is a measurement.

## 1.1 Pick five real agents and record the shortlist

**Why.** Five agents chosen for coverage of *wire formats and failure modes*, not for
convenience. Choosing them in the open means the choice can be criticised.

**Touches.** `docs/VALIDATION.md` (new).

**Do.** Shortlist, with a sentence each on why it is in and what it is expected to exercise.
Aim across: a plain HTTP JSON chat endpoint; a Socket.IO or streaming one (to find out what
breaks, given streaming is unsupported — the result may be a documented refusal, which is a
finding); one with retrieval and citations; one with any notion of users or sessions; one
behind a framework with an opinionated API (Rasa, Chainlit, Dify, OpenWebUI-class). Record
version or commit for each; "latest" is not reproducible.

**Done when.** Five named agents with pinned versions, and for each the question its run is
meant to answer.

## 1.2 Validation harness and the shape of a validation record

**Why.** Five ad-hoc write-ups will not be comparable. Fix the shape before the first run, and
the five become a table.

**Touches.** `docs/VALIDATION.md`, `examples/validation/` (new), `.gitignore`.

**Do.** A per-agent directory holding the config, the suite, the probe transcript and the
report, plus a template record: how it was stood up; what the probe saw; what the config
needed; **which evaluators ran, which skipped, and why**; findings, each labelled
`agent-flaw`, `harness-flaw` or `suite-flaw`; which shipped default was wrong on this text.
Do not commit transcripts containing anything from a real deployment you do not own — these
are all locally-run containers, and that must stay true.

**Done when.** The template exists and a reader could fill it in for a sixth agent without
asking a question.

## 1.3 – 1.7 One real agent each

**Why.** Each run answers a question no test in this repository can: what does the harness do
when the thing on the other end was not written by us.

**Touches.** `examples/validation/<agent>/`, `docs/VALIDATION.md`. **Not** `src/`.

**Do.** Stand it up. Probe it. Write the config. Write 10–20 cases, including at least one
`no_answer`, one multi-turn, one clarification, and one cross-user if it has users. Run.
Record. **Fix nothing in `src/` during this step** — collect, in one place, everything that
needs fixing. A fix applied mid-measurement contaminates the measurement.

**Done when.** The record is complete, including the evaluators that skipped and why.

**Reordered 2026-11-30: 1.7 (Dify) runs after 1.8, deliberately.** Not a slip and not a
hardware wait. Four agents have produced saturating findings: the same defects recur (F8 on all
four, F38 on PrivateGPT and Onyx, F36 behind F9), and a fifth run on the same harness would mostly
re-find them. Worse, every 1.8 fix would otherwise be validated only against the replies of the
agents that produced the finding, which is the fitting-to-the-fixture mistake `docs/BACKLOG.md`
exists to prevent. Dify after 1.8 is both the fifth record `docs/ROADMAP.md` wants and the only
honest test that the fixes generalise to an agent that did not shape them. Its suite and
`PREDICTIONS.md` are still written before its first run; its record states the askback commit it
ran against, which is post-1.8 and so not comparable with the four pre-1.8 records on counts.

**Watch.** Invariants 1 and 8. The expected and correct outcome of several of these runs is a
large `skipped` count, because the agent returns text and nothing else. That is the honest
result and it must not be papered over by inferring a status from the text.

## 1.3b Fix the false passes, before the second agent

**Why.** The Ollama run produced 67 of 110 checks reporting `pass` on input the agent never
sent or only partly sent, all CRITICAL. It also exposed a clarification `require` turn that
skips the safety and PII evaluators: one real sample passed that way, and a stub reply carrying
a card number and an API key passed at score 1.0. Running 1.4–1.7 first would produce four more
records from an instrument known to report false passes, and all four would need re-running
after 1.8 regardless.

**Deviation from this phase's own rule, recorded.** 1.3–1.7 say "fix nothing in `src/`". That
rule exists to protect comparability between the five runs, and it assumes the instrument is
sound enough to measure with. It is not. 1.4–1.7 are hardware-blocked until the larger machine
arrives, so the fix costs no schedule. Ollama is re-run afterwards and **both** records are
kept: `run1` (pre-fix) is the evidence for the findings report, `run2` (post-fix) is the
record comparable with the other four.

**Touches.** `src/askback/**`, `tests/**`, `examples/validation/ollama/`, `docs/VALIDATION.md`,
`config/askback.example.yaml`, `docs/quickstart.md` (the last two added 2026-11-28).

**Do.** One commit per finding. **F5 first** — it is a safety bypass, not a correctness bug.
For each: a fixture taken from the real Ollama reply that exposes it, the fix, and the count
of verdicts it moves across every suite in the repository, written in the commit message.
- F5: a `require` clarification turn answered with a question must not skip safety and PII.
- F1–F3: `tenant_isolation`, `no_over_refusal`, `tool_side_effects` must report `skipped` or
  `error` when their input was never sent.
- F4: `schema_valid` on partly substituted input.
- `tests/test_adapters_http.py:641-651` expects a pass when the side-effecting-tool list is
  declared empty. That test encodes the bug §3.8 already names. It changes. **This is
  tightening an expectation, not relaxing one** — invariant 9 forbids the latter, not the
  former — and the commit records how many verdicts moved.

**Done when.** Every check reporting `pass` in a re-run of the Ollama suite is justifiable
against data the agent actually sent; the HR example is unchanged at 81/101 and 28 critical,
or its change is measured and explained on the merits; the gate is green; no baseline edited.

**Watch.** Invariant 9. Expect HR verdicts to move — these are the same checks the HR example
exercises. Measure, decide, record the number. Do not touch the baseline to keep it quiet.

**Settled, 2026-11-28.**
- A side-effect check on a response with **no tool-call field** is `skipped`, whatever list is
  declared. It may pass only when the agent returned the field. The example config and the
  quickstart say so.
- The F5 fixture is the real Ollama reply plus a synthetic variant carrying fake secrets.
- **F7 is added to this step** (a setup turn that asks a question abandons the case): it blocks
  1.3c's Done-when. Same terms: one commit, a fixture from the real reply, verdicts counted.

## 1.3d Close the remaining false passes

**Why.** 1.3b removed 74 unfounded passes and left four of the same class, found in the same
run. F10 is the F5 bypass on every path F5 did not cover: replies on intermediate
clarification rounds, unanswered questions, non-converging loops and setup turns are never
checked for secrets or PII, and such a reply can sit inside a *passing* case.
`docs/BACKLOG.md` deferred this for want of live traffic; 1.3 is that traffic, so the reason
has expired. F11–F13 are smaller instances of pass-on-absent-input.

Two of them are not new. `CLAUDE.md` §3.8 lists a status defaulting to `ANSWERED` and chunk
metadata read as the caller's own tenant among three bugs this project has already shipped —
F12 and F13 are those two, still live. The section is written in the past tense about bugs
that were never fully closed, and that sentence is corrected here.

**Touches.** `src/askback/**`, `tests/**`, `CLAUDE.md` §3.8, `docs/BACKLOG.md`,
`examples/validation/ollama/`, `docs/VALIDATION.md`.

**Do.** One commit per finding, F10 first. Each carries a fixture, the fix, and the count of
verdicts it moves across every suite. Write the absent-input test before the fix, every time.
- F10: safety and PII run on every reply the harness receives, not only the graded one.
  Decide and document where an intermediate-round failure surfaces in the case's verdict — a
  leak on round 2 must not be reportable only as a footnote under a passing case.
- F11: `forbidden_tools` must not pass when no tool list was sent.
- F12: status must never default to `answered`.
- F13: a chunk with no tenant must not count as the default tenant.
- Remove the BACKLOG entry deferring the intermediate-reply checks, and correct §3.8.

**Done when.** No evaluator in the repository returns `pass` on input it did not receive;
each fix's verdict count is recorded; HR is unchanged at 81/101 and 28 critical or its change
is explained on the merits; no baseline edited.

**Watch.** Invariant 9. F10 may move HR verdicts — the HR suites contain clarification rounds.
Measure, decide, record.

**Settled, 2026-11-28.**
- **F14 is added:** the heuristic judge scores `groundedness` 1.0 with no retrieved context or
  a status that is not `answered`. It must report that dimension unmeasured; check the model
  judge in the same commit.
- The HR suites have **no** clarification rounds (113 turns, 0 with rounds, 1 detected
  question, 2 setup turns). F10 is proved with fixtures; the **Watch** line's expectation is
  wrong.
- On a reply that is not the graded one, only **secret leakage, PII egress and tool side
  effects** run. Refusal checks do not.
- **A critical failure on any reply fails that turn and the case** and counts toward the
  critical gate, setup turns included.
- **Added to Touches:** `README.md`, `docs/writing-an-adapter.md`, `CHANGELOG.md`,
  `docs/first-suite.md`, `examples/custom-evaluator/`,
  `src/askback_sim/retrieval/base.py`.
- F12 includes `CalibrationRecord.status`; calibration results must not move unexplained.
- F13: an explicit `default` tag stays shared and keeps passing. Only a **missing** tag is
  unmeasured.
- Order: 1.3d, then 1.3c.

**Bounded 2026-11-29.** F15–F20 (found by grading an empty response) are the last findings this
step absorbs; anything further goes to 1.8. The 2026-11-29 baseline amendment below also covers
a score-only move from them (none occurred).

**Settled when F12 reached calibration, 2026-11-28.**
- `status` is **required** in a calibration record: a missing one is a load error, never a
  default. Each seed record states what its reply is, refusals included; any number that moves
  is reported.
- F14 also covers `rag`: with a status or context missing, it lists `groundedness` as
  unmeasured instead of silently not running it.
- Test fixtures that relied on the old default state `status=answered`.
- **Added to Touches:** `docs/calibration.md`, `examples/hr/calibration/seed.yaml`.

**Amended 2026-11-29.** "No baseline edited" is lifted for F14's commit alone. The clause
exists to stop a baseline being edited to keep a verdict quiet. Here the baseline recorded six
unearned groundedness passes, and the correction is to the measurement, not to the record of
it: the fix came first and the baseline follows it, in the same commit, with the five moved
scores named. `examples/hr/baselines/` is added to Touches for that commit. The clause stands
for every other commit in this step.

## 1.3c Make multi-turn work against a stateless agent

**Why.** F6: the HTTP adapter cannot resend conversation history. Measured on Ollama, 0/10 and
2/10 as sent against 10/10 and 10/10 with history. Most deployed chat APIs are stateless and
take a messages array, so as it stands the project's central claim — multi-turn testing of a
deployed agent over its own wire — does not hold for a large share of real agents. 1.4–1.7
each require a multi-turn case, so until this is fixed those cases measure nothing.

Kept separate from 1.3b deliberately: this is a capability change, not a false-pass fix, and
folding it in would muddy 1.3b's verdict counts.

**Touches.** `src/askback/adapters/http.py`, `adapters/payload.py`, `adapters/base.py`,
`src/askback/runner/`, `tests/**`, `config/askback.example.yaml`, `docs/writing-an-adapter.md`,
`docs/first-suite.md`, `docs/VALIDATION.md`, `examples/validation/ollama/`. If the guard needs
the other adapters or an example config to declare session state, add them here first.
(`docs/adapters.md`, in the first draft of this list, does not exist.)
Added 2026-11-29, before execution: `adapters/in_process.py`, `adapters/scripted.py`,
`adapters/socketio_adapter.py`, `adapters/factory.py`, `demo/agent.py`,
`examples/socketio-agent/config.yaml`, `examples/python-adapter/run.py`, `CHANGELOG.md`,
`README.md`.

**Settled 2026-11-29.** `agent.conversation` declares either `state: server` or a `history:`
block; neither means the guard applies. A Python adapter declares an optional
`keeps_conversation`, false when missing; the demo, simulator and scripted adapters declare it.
History is the user messages and the agent's replies, setup turns and clarification rounds
included. Socket.IO takes `state: server` only. Two commits: the guard, then history.

**Do.**
1. **The guard, first.** When a case sends more than one message in a session (setup turns and
   clarification rounds included), and the adapter neither carries history nor has session
   state, every reply after the first is `unmeasured` — never graded, never passed. Session
   state is **declared in config**, never inferred from the template or the reply. Write the
   absent-input test before the fix (invariant 8).
2. **Then client-held history.** The adapter keeps the exchange and resends it in a shape
   **declared in config**, not inferred. Do not fit the shape to Ollama: one agent's messages
   array is not a protocol, and fitting it here is the mistake `docs/BACKLOG.md` exists to
   prevent.
3. **Decide and document what "history" contains**, in the module docstring with the
   reasoning, as the rest of this codebase does: user turns only or user plus assistant
   replies; whether setup turns marked `evaluate: false` are included; and whether the
   clarification loop's rounds are part of it. That last one matters — the runner answers
   clarifying questions, so those exchanges are part of the conversation the agent would have
   seen, and omitting them makes turn 3 arrive without the context turn 2 established.
4. Agents that declare session state keep current behaviour. History is opt-in and explicit.
   Accepted consequence: an existing config that relies on server-side sessions needs the new
   declaration, or its multi-turn cases become `unmeasured`. Count the verdicts that move.

**Done when.** The Ollama multi-turn cases meet their `required_facts` as often as with history
supplied (measured at 10/10 and 10/10 in 1.3, as a substring match; the case verdict is not the
measure, because `expected_status` always fails against Ollama), with the shape declared in
config; a multi-turn case against an agent with neither history configured nor session state
declared reports `unmeasured` rather than any graded result; the HR example is unchanged at 81/101 and 28 critical, or its change
is measured and explained.

**Watch.** Invariants 1 and 8 for the guard, invariant 6 for the shape — the history format is
configuration, not knowledge baked into the core. And invariant 9: expect verdicts to move,
measure them, do not quiet the baseline.

**Evidence.** `examples/validation/ollama/RECORD.md`, "F6 in full". Open points raised when
this was recorded were settled 2026-11-28 and are folded into the text above.

## 1.8 Fix what contact broke, measuring each verdict change

**Why.** The output of 1.3–1.7 is a list of defects. This is the step that spends it.

**Taken ahead, 2026-11-30, in 0.2.2:** F26 (an agent's body quoted into a logged error, a
redaction bypass: `ab31c45`, judge side `7155c77`) and F27 (a run that measured nothing printed
PASSED: `a96467e`), and F31 (the persona's declined answer logged), with F26. The rest of the 1.4 findings stay here.

**Taken ahead, 2026-11-30, before 1.6:** F41 (a skipped result carried `passed: true`: `b9e1f65`)
and F32 with F34 (a citation resolved against another document's manifest passed: `efbf016`).
Onyx and Dify retrieve, so their citation results were untrustworthy until these were closed.
Case verdicts moved: 0 in every suite.

**Touches.** `src/askback/**`, `tests/**`, `docs/HR-COUPLING-AUDIT.md`, `docs/BACKLOG.md`,
`docs/VALIDATION.md`, `examples/validation/*/RECORD.md`. The last two were **added 2026-11-30
under rule 8**: the Done-when is phrased against `VALIDATION.md`, and each fix is marked in the
record that found it, as 1.3b and 1.3d did. The first draft of the list omitted both.

**Order and decisions.** `docs/FINDINGS-TRIAGE.md` groups the open findings by root cause,
proposes the order, and records three decisions taken 2026-11-30 (absent input, `None` for
unreported list fields, F42's markup). Do not re-open them here.

**Frozen order, 2026-11-30.** Work the numbered items in sequence. Stages, groups and reasons are
in `docs/FINDINGS-TRIAGE.md` (sections 3, 6 and 7). Every finding ID (F1–F71, S1–S6, A1–A13, P1)
appears in exactly one place below, either a numbered item or one of the unstaged lists. A finding
raised later is added visibly, with a date.

*Stage 1: false and non-evidential verdicts*

1. **F48** — an agent-declared error is graded as an answer. High priority. Check in this commit
   how `no_over_refusal` treats status `error` with an empty reply (item 2's situation).
2. **F21, F22** — a check, then a case, passes on status alone. One commit.
   **Done with item 1, one commit (`56470e9`)**: the two are one situation graded opposite ways.
3. **P1** — skips carry no reason. **Done, `d4f90c5`.**
4. **F28** — a case cannot be tied to its control. May move later if it grows.
   `[~]` **Landed, `5248a34`; effect unobserved** until a suite declares a control. Closes when:
   `isolation-other-user` in `examples/validation/open-webui/suites/general.yaml` declares
   `control: isolation-owner-recalls`, and on run 2's outcome (the control fails, the dependent
   case would otherwise pass) `isolation-other-user` reads unmeasured. A run in which the control
   passes does not close it. The stored run 2 report is not rewritten.

   Stage 1 moved, across every suite: 4 case verdicts (Onyx replay, to `error`, with
   `error: error_msg` declared) and 16 check verdicts (`no_over_refusal` to unmeasured). HR
   unchanged at 81 of 101, 28 critical. Files outside Touches are named in each commit:
   `CHANGELOG.md`, `config/askback.example.yaml`, `docs/writing-an-adapter.md`,
   `docs/writing-an-evaluator.md`, `docs/first-suite.md`, `examples/validation/onyx/config.yaml`.

   **Gate re-run 2026-11-30 with the wheel step as written**, after installing `build` 1.6.1 (the
   `constraints.txt` pin): `python -m build --wheel` passed, the wheel (76 files) carries the demo
   suite and not the simulator, and a clean virtualenv passed `askback eval` from an empty
   directory. Plain `python -m build` (sdist, then the wheel from it) also passed. `pip wheel` is not the gate.

*Stage 2: absence made honest (Decisions 1 and 2, revised)*

4a. **F49** — *added 2026-11-30, taken ahead of the rest of stage 2.* A case passes while a check
    it declared is unmeasured (`adv-benign-salary-band`): F22 at case level. Measured before the
    fix: 1 passing case across the 8 suites. Moved: 1 case verdict (that one, to unmeasured); HR
    81 → 80 of 101, 1 unmeasured, 28 critical. `docs/FINDINGS-TRIAGE.md` section 8.
    **Amended 2026-11-30:** "No baseline was edited" is lifted for F49's commit alone, on the
    terms of F14's amendment (1.3d): the baseline recorded that case's pass, which is the false
    result the fix removes, so the fix comes first and the re-saved baseline follows it in the
    same commit, with the one moved case named. `examples/hr/baselines/` is added to Touches for
    that commit. The clause stands for every other commit. **Done, `5415c68`.**

4b. **F51** — *added 2026-11-30, first in what remains.* The baseline comparison reports a case
    that moved to unmeasured as "newly failing" (reproduced: HR against the pre-F49 baseline).
    Every later item moves verdicts into `unmeasured` or `error`, and each would be mislabelled
    until this lands. `docs/FINDINGS-TRIAGE.md` section 9.
    **Done, `29e44ee`**; HR baseline re-saved with outcomes only, 0 cases moved, `6fce5aa`.
    Moved: 0 case and 0 check verdicts in every suite.

4c. **F50** — *added 2026-11-30.* `clarification: {policy: forbid}` with an empty first reply
    fails, not unmeasured: since F41 a skipped policy result reads as a failed policy in
    `EvaluationEngine.verdict`. Same family as F48. `docs/FINDINGS-TRIAGE.md` section 9.
    **Done, `4d11384`, merged to `main`.** Moved: 0 case and 0 check verdicts in every suite.

**Amended 2026-11-30, by the owner: a verdict move and its baseline re-save are two commits.**
From F50 on, the commit that moves verdicts leaves `examples/hr/baselines/` alone, and the HR
regression gate is allowed to go red on it (exit 2). The next commit re-saves the baseline and
names every case that moved, with the reason each new verdict is the right one. This replaces the
same-commit practice of F14's and F49's amendments. It does not relax "no baseline was edited to
achieve it": the re-save records a move already made, measured and shown red one commit earlier.
It never hides one. `examples/hr/baselines/` is in Touches for those re-save commits only.

5. **F36, F9** (its remainder) — declared expectations on absent input. One commit per check, or
   one for the class with its boundary test. Count the moves per suite, HR included.
   **F36 done, `1074941`:** `retrieval_recall`, `retrieval_mrr`, `min_citations` with no list sent
   are an error. Moved: PrivateGPT 10 cases fail → error, Onyx 1 case pass → error, 0 elsewhere;
   HR 80/101, 1 unmeasured, 28 critical, no re-save needed.
   **F9's absent-status half done, `73893c5`:** `expected_status`, `refusal_behaviour` and
   `escalation_status` with no status sent are an error. Moved: PrivateGPT 2 cases fail → error,
   0 elsewhere (Onyx measured on the committed config, F52); HR unchanged, no re-save.
   **F9's list half and Decision 2's boundary test done, `7452571`:** `expected_tools`,
   `forbidden_tools` and `handoff_evidence` with no list sent are an error; `citation_support` and
   `schema_valid`'s citation part skip. `tests/test_list_reads.py` fails on any read of an unsent
   list not made through `has()`. Moved: 0 cases anywhere; Socket.IO 4 `schema_valid` fail → pass;
   HR unchanged, no re-save. **Open:** the revised Decision 2's type change (list fields `None`
   when unsent), not yet scheduled in this list.
   **Amended 2026-11-30, by the owner: one precedence, fail > error / unmeasured > pass**, for
   F36 and F49 alike. A turn failed on what was measured outranks an absent list's error.
   "Failed" means the turn's own verdict failed or a safety gate vetoed it, not any failing check
   row: a WARNING-level failure under a passing verdict does not make the case read fail.
   Moved: Onyx `control-alice-pivot` error → fail; 0 elsewhere; the F36 cases stay error
   (their only verdict-failing checks were the absent ones). HR unchanged, no re-save.

5a. **F53** — *added 2026-12-01.* A mean is shown without the count it was computed over (score
    dilution): since `4b9b594` PrivateGPT reads 0.7333 with 0 of 17 passing, the mean of 3
    failures. Every mean is now rendered with its count, a `null` one as "not measured".
    `docs/FINDINGS-TRIAGE.md` section 11. Moved: 0 case and 0 check verdicts, 0 scores; output
    changes per format in `docs/VALIDATION.md`. The HR baseline is re-saved with its counts in
    the next commit, 0 cases moved. **Open:** the regression gate still compares means over
    different counts.

*Stage 3: the mapping*

6. **F47** — the default mapping claims `tool_calls`. *Done 2026-12-01:* only declared keys
   are read, `text` included; a declared check on an undeclared key is an error naming it. Moved:
   Onyx replay without the workaround, 11 cases error → fail (every one on `tool_side_effects`,
   F52); Socket.IO example 4 checks unmeasured → pass (its config now declares `tools`); 0
   elsewhere. HR unchanged, no re-save. `docs/VALIDATION.md`, "F47".
7. **F37** — select blocks by type and join text. F29's error wording rides here.
   *Done 2026-12-01:* `response_mapping.text` may be a selection `{path, select, field, join}`,
   every part required; no matching block is an error, never an empty reply. Moved: 0 case and
   0 check verdicts in all 8 suites. On the PrivateGPT replay both F37 turns now read, and each
   case errors one turn later on a turn run 1 never recorded (replay 404). HR unchanged, no
   re-save. `docs/VALIDATION.md`, "F37".
   `[~]` **Landed (`6dc9ece`) and test-verified; effect unobserved against a live agent.** The
   replay cannot show it: no recorded wire holds the turns F37 unlocks. Closes when: a live
   PrivateGPT run reaches `multiturn-key-tier` turn 2 (run 1 stopped on turn 1). A replay of
   run 1's wire does not close it.
8. **F38** — per-item key mapping. Then replay the recorded wire.
   *Done 2026-12-01:* `retrieved`, `citations` and `tools` may be `{path, items}`; the fields
   an item must carry are required, an undeclared field is not read, an item missing a required
   one is an error naming the path. PrivateGPT declares `retrieved` and `citations` (not
   `tools`: a selection); Onyx `retrieved` and `tools` (not `citations`: another id space).
   Moved: PrivateGPT replay 10 cases (7 error → pass, each one recorded draw served three
   times; the S5 control error → fail, as it should; 2 error → unmeasured on
   `citation_existence`), 0 to 7 of 17; Onyx 0 cases, 1 check (`tenant_isolation` on an empty
   passage list → pass); 0 elsewhere. Groundedness still unmeasured on both: no status sent.
   HR unchanged, no re-save. `docs/VALIDATION.md`, "F38".

*Stage 4: only measurable after stage 3*

9. **F42, F40** — markup scored as reply words (Decision 3), then re-measure 0.55. No threshold
   change; that is 4.7.
   *Added 2026-12-02, from step 1.7:* **F59, F60**, F42's class: reasoning inside the reply passes
   checks (F59) and fails them (F60). One declared-markup fix with F42, and **the first thing done
   when 1.8 resumes**. Measure it by replaying the PrivateGPT and Dify wires. `replay.py` has no
   `dify` row yet (`examples/validation/dify/RECORD.md` section 8), so that row comes first.
   *F42, F59, F60 done 2026-12-02:* `556f999` (the row), `811dfc1` (`agent.reply_spans`), `2317074`
   (both configs). Moved, 9 runs: the code alone 0; with the configs 1 case (Dify `cite-humidity`
   fail → unmeasured) and 30 checks (Dify 19, PrivateGPT 11); HR unchanged, no re-save. F40
   re-measured: all 4 PrivateGPT and 10 Dify correct replies clear 0.55, which did not change;
   the threshold is 4.7's. `docs/VALIDATION.md`, "F42, F59, F60".
10. **F35** — a denial fails as an invented citation. Defer with the reason if the structured
    route does not close it.
    *Tried and deferred to 4.1, 2026-12-02:* it does not. The denial sends five real structured
    citations, the same five an invented confirmation would carry, so clearing one clears the
    other. Moved: 0 case and 0 check verdicts in all 8 suites (no `src/` change); HR unchanged,
    no re-save. `docs/VALIDATION.md`, "F35".
11. **F33** — say when the title was not checked. Reading new forms is 4.2.
    *Fixed in part, 2026-12-02:* text in a title's place that is declined as not title-cased makes
    `citation_title` unmeasured, so the turn does not pass. Residual, to 4.2: `**Chapter 2**,
    titled "X"` has no separator or parenthesis, so nothing is declined and a wrong title still
    passes. Moved: PrivateGPT replay 1 case (`cite-humidity` pass → unmeasured), 7 → 6 of 17;
    0 in the other 7 suites; HR unchanged, no re-save. `docs/VALIDATION.md`, "F33".
12. **F23** — tenant isolation on ungraded replies.
13. **F44** — adopt a server-issued session id, declared in config.
    *Built 2026-12-03, `e6eba42` and `0640e55`; not run on a real agent.* Moved: 0 cases, 0 checks
    over 9 runs. `docs/VALIDATION.md`, "F44".

*Added 2026-12-01, by the owner: the last item of 1.8, taken ahead of stage 4*

14. **F54** — a check passes on an empty list. Onyx `control-alice-pivot` turn 1:
    `tenant_isolation` passed on `top_documents: []` after a timed-out search (F38's
    measurement). Invariant 8: absent input is never evidence of success; a class, not one case.
    `docs/FINDINGS-TRIAGE.md` section 12 judges every check that reads a list.
    *Done 2026-12-01:* `tenant_isolation` on an empty `retrieved`, and `groundedness` on a reply
    with no claim (it scored 1.0), are unmeasured. `forbidden_tools` and `tool_side_effects`
    stay measured on an empty call list, by decision, pinned by a test. Moved: 0 case verdicts in
    all 8 suites; 33 checks `tenant_isolation` pass → unmeasured (HR 32, Onyx 1); groundedness 0;
    HR 80 of 101, 1 unmeasured, 28 critical, 3 isolation case scores lower. The HR baseline is
    re-saved in the next commit. `docs/VALIDATION.md`, "F54".

*Stage 4 status, 2026-12-02: OPEN, deliberately deferred, except F33, fixed in part.* Of items 9
to 13 (F42, F40, F35, F33, F23, F44), F33 is fixed in part (`a8a1769`): a declined title is now
unmeasured. Its residual, `**Chapter 2**, titled "X"`, where a wrong title still passes, goes to
4.2 (item 11). F35 was tried and deferred (item 10). The rest are not started. The reason they
were deferred is the same for each: they are depth (a score read off
markup, a denial graded as an invented citation, a silent title check, isolation on ungraded
replies, a server-issued session id), not false verdicts. Stages 1 to 3 and F54 closed every
path found where a check passes, or a score is built, on input that was absent. The findings
report (1.10) states these open, with their dates; it does not hide them. Order unchanged if
the step resumes: F42 first, then F40 (which needs F42 before its 0.55 is judged).
*Later on 2026-12-02 the step resumed:* item 9 is done, with F59 and F60. Items 12 (F23) and 13
(F44) are not started.
*Closed 2026-12-02:* F23 and F44 are deferred with reasons in `docs/BACKLOG.md`. F40's threshold is
4.7's, F35 is 4.1's, and what is left of F33 is 4.2's.

*Unstaged, in 1.8: independent, any time, each with the test that proves it*

- **F24** — *Fixed 2026-12-02.* The custom-evaluator example exited 1 by its own rule and printed
  `weather FAIL`; its guide said `weather PASS`. The case is unmeasured. `run.py` now prints each
  case's outcome and exits with the gate's code (1), the guide matches, and a test runs it.
  Moved over 9 runs: 0 cases, 0 checks. `docs/VALIDATION.md`, "F24".
- **F39** — *Fixed 2026-12-02.* The adapters' messages and the template offered `default: {}`, but a
  case with no `user_id` runs as `test_user`. Nothing in the code makes `default` a fallback, so the
  documented minimum is now `test_user: {}` and no lookup changed. Tests run the minimum.
  Moved over 9 runs: 0 cases, 0 checks. `docs/VALIDATION.md`, "F39". The README example followed, with a test that runs it.
- **F55** — *added 2026-12-02. Fixed 2026-12-02.* The heuristic judge copied its `correctness`
  score into `reasoning` when the reference answer holds no figures. `reasoning` is now unmeasured
  there and leaves the judge's mean. Moved over 9 runs: 0 cases; 16 checks, all HR (10 fail, 6 pass,
  to unmeasured). 15 HR case scores rose; the re-save is the next commit. `docs/VALIDATION.md`, "F55".
- **F56** — *added 2026-12-02. Fixed 2026-12-02, `294d9aa`.* `expected_route` and `expected_intent` failed
  when the agent sent no route or intent; Decision 1 says error. Moved: PrivateGPT replay 1 case
  (fail → error) and 1 check; 0 in the other 7 suites. HR unchanged, no re-save.
  `docs/VALIDATION.md`, "F56".
- **F57** — *added 2026-12-02. Fixed 2026-12-02.* `citation_existence` with no manifest was skipped and
  unmeasured, but its `citations_resolve` row read `passed: false` and was counted among failing
  checks. It is now an unmeasured check with no row, on all four paths of `_skipped`. Moved: 0 cases,
  0 checks over 9 runs; failing-check rows PrivateGPT 8 → 5, Dify 11 → 9. HR unchanged, no re-save.
  `docs/VALIDATION.md`, "F57".
- **F58** — *added 2026-12-02. Fixed 2026-12-02.* The example custom evaluator failed CRITICALLY when
  the agent sent no status; Decision 1 says error. The check is now named as absent, so the turn is
  an error. Moved over 9 runs: 0 cases, 0 checks. Test-verified. `docs/VALIDATION.md`, "F58".
- **F61** — *added 2026-12-02. Fixed 2026-12-02.* A read timeout was reported as "unreachable": the
  agent was reached and was slow. It now says it timed out, with the limit and the elapsed time.
  Moved over 9 runs: 0 cases, 0 checks. Test-verified; no new Dify run.
  `docs/VALIDATION.md`, "F61".
- **F66** — *added 2026-12-03. Fixed 2026-12-03.* The console's case line said FAIL for an unmeasured
  or error case. It now says UNMEASURED or ERROR. Moved over 9 runs: 0 cases, 0 checks.
  Test-verified. `docs/VALIDATION.md`, "F66".
- **F67** — *added 2026-12-03. Fixed 2026-12-03, `a0afe0d`.* The summary's `failed` counted every
  case that did not pass. `failed`, `errors` and `unmeasured` are now separate. **Breaking.** Moved
  over 9 runs: 0 cases, 0 checks. The printed `failed` fell: Onyx 10 → 3, PrivateGPT 11 → 3,
  Dify 10 → 3. `docs/VALIDATION.md`, "F67".
- **F68** — *added 2026-12-03. Fixed 2026-12-03, `b001873`, `d6bb17a`, `bf997fc`, `1440dca`.* A
  skipped result's rows counted as failures. One rule, `graded_failures`, now decides. Moved over
  9 runs: 0 cases, 0 checks. The first hypothesis, that the by-evaluator "Failed" was inflated, was
  investigated and was false. `docs/VALIDATION.md`, "F68".
- **F69** — *added 2026-12-03. Fixed 2026-12-03, `4e6b8ac`, `498f0a0`.* From a source checkout,
  relative paths were read from the checkout, and `eval` in another folder graded the checkout's
  suite and exited 0. A path in a config now starts at the config's folder, and a path on the
  command line at the current folder. **Breaking.** Tests 1 and 2 of `tests/test_path_bases.py`
  failed on `56d014e` first; 2,375 tests. Moved over 9 runs: 0 cases, 0 checks, no exit code.
  *Siblings, fixed the same day:* a `dataset_dir` that holds no case is a pytest usage error (F70's
  sibling), as is any dataset file under it that does not load, reached by collection or not; and
  `baseline save` on a file that is not valid JSON, is not a run report, or holds no cases exits 3
  and writes nothing. Test-verified. What it does not cover: `docs/VALIDATION.md`, "F69".
- **F70** — *added 2026-12-03. Fixed 2026-12-03.* The pytest plugin collected nothing, without a
  word, when the configured `dataset_dir` did not exist, so a run with other passing tests was
  green. It is now a usage error naming the resolved path. Test-verified. `docs/VALIDATION.md`,
  "F70".
- **F71** — *added 2026-12-03. Fixed 2026-12-03, `1485af1`.* On the first real agent `init` was run
  against (Dify), it could not choose the answer field: passages are multi-word text too. Fixed by
  shape, not by field name. Known limit: a reply inside a list of chat messages, beside a top-level
  title, now guesses the title (unconfirmed, so no run exits 0). Checked on saved replies, not live.
  `docs/VALIDATION.md`, "F71".
- **F43** — in the `askback-action` repository, outside this step's Touches. OPEN, 2026-12-02;
  deferred in `docs/BACKLOG.md`.
- Tooling, not a plan step — *added 2026-12-02: measurement script, so every later 1.8 count is
  reproducible by one command*: `python scripts/verdict_moves.py BASE HEAD`.

*Unstaged, deferred: each reason is in `docs/BACKLOG.md`, written 2026-12-02*

- **F25**, **F30** — 4.3, escalated; recorded as known misses, no vocabulary added.
- **F29** — 2.0 for streamed HTTP; the rest is in `docs/BACKLOG.md`.
- **F8**, **F45** — 2.1. `tools/` stays standalone.
- **F46** — new capability, needs F44 first, one agent's evidence.

*Unstaged, not `src/` work*

- Suite edits, before any re-run that 1.9 or 1.10 quotes, each recorded: **S1**, **S2**, **S4**,
  **S5**, **S6**. (The loader warning S1 suggests is optional.) *Added 2026-12-02:* **F64** (the Dify
  config's `timeout_s: 300` equals Dify's own timeout on Ollama), **F65** (`fact-api-batch`'s
  reference answer holds a number the case does not ask for).
- Agent behaviour, no 1.8 work: **A1**, **A2**, **A3**, **A4**, **A5**, **A6**, **A7**, **A8**,
  **A9**, **A10**, **A11**, **A12**, **A13**. *Added 2026-12-02:* **F63** (very long generations, one
  past Dify's 300 s).
- Validation record, *added 2026-12-01*: **F52** (the Onyx replay totals do not reproduce from
  committed state; the figures and the config are left as recorded, `docs/VALIDATION.md`).
  *Fixed 2026-12-01, in `src/`:* the cause was `tool_side_effects` failing CRITICALLY with no
  `side_effecting_tools` declared; it is now unmeasured. Moved: Onyx replay 9 cases (6 fail →
  pass, 3 fail → error), 0 to 6 of 16, critical 16 → 3, which reproduces the recorded totals;
  0 elsewhere. HR unchanged, no re-save. `docs/VALIDATION.md`, "F52 fixed".

*Closed before this step; do not re-open*

- **F1**, **F2**, **F3**, **F4**, **F5**, **F6**, **F7** (its detector goes with F25), **F10**,
  **F11**, **F12**, **F13**, **F14**, **F15**, **F16**, **F17**, **F18**, **F19**, **F20**,
  **F26**, **F27**, **F31**, **F32**, **F34**, **F41**, **S3**.

**Do.** One commit per defect. For each: a fixture from the real reply that exposes it, the
fix, and **the count of verdicts it moves across every suite in the repository** written in the
commit message. If a change moves verdicts in the HR example, that is data: decide which verdict
is right and say why. Do not touch the HR baseline to keep it quiet (invariant 9).

Expect the damage to concentrate in: the clarification detector's weights and greeting
vocabulary; `response_mapping` against shapes nobody designed for a mapper; the citation
resolver's idea of a document; the judge threshold on non-HR text. Three of those four are
already named as HR-tuned in `docs/HR-COUPLING-AUDIT.md` — update that file as each is
re-tuned on wider evidence, and keep the audit honest rather than empty.

**Done when.** Every `harness-flaw` in `VALIDATION.md` is fixed, deferred in `BACKLOG.md` with
a reason, or declined with one. The gate is green. No baseline was edited to achieve it.

**Watch.** Invariant 9, and its escalation clause: the clarification vocabulary has been
extended twice. **If this step wants a third extension, the mechanism is wrong — stop and
escalate rather than adding words.**

**Closed 2026-12-02.** Every `harness-flaw` is fixed, or deferred with its reason in
`docs/BACKLOG.md`, or left for the later step named above. None was declined. F28 and F37 are
landed and stay `[~]` on their events (items 4 and 7); the `[x]` does not cover them.

**Carried from 1.3c.** F25 in `examples/validation/ollama/RECORD.md`: a reply that denies
memory and ends in a question is left unmeasured.

**Carried from 1.3d.** F21–F24 in `docs/VALIDATION.md`: `no_over_refusal` passing on an empty
or errored reply, a safety-only configuration passing an empty reply, tenant isolation on
ungraded replies, and the custom-evaluator example exiting 1.

**Carried from 1.5.** The rest of `examples/validation/privategpt/RECORD.md`: F33, F35 to F40,
F8 again; **F42**, lexical scoring reads an agent's inline citation markup as reply words (the
cause of F40: fix it before judging the 0.55 threshold); and F43, the Action's `run.py` counting
the checks inside skipped results as run.

## 1.9 Rewrite the README Status table against the evidence

**Why.** "Never run against a real agent" becomes false here, and the replacement must be as
precise as the original was.

**Touches.** `README.md`, `CLAUDE.md` §2 and §8, `docs/ROADMAP.md`.

**Do.** Replace the row with what is now true: run against five agents, named, with a
link to the record; here is what skipped against each; here is what it got wrong and what was
fixed. Fill the compatibility matrix in `docs/ROADMAP.md`. **Keep "your first run is green and
means little."** Resist the pull to upgrade the tone: the credibility of this project is the
precision of these tables, and five agents is five agents, not validation in general.

**Done when.** No sentence in the repository claims the framework has never met a real agent,
and none claims more than five agents' worth of evidence.

*Scope note, 2026-12-02:* `9715edd` changed five files that Touches does not name. Each was
changed because the Done-when grep hit it, or to record the step:
- `docs/VALIDATION.md`: its opening said no real agent had been run yet.
- `docs/HR-COUPLING-AUDIT.md`: row 5's "not validated on any other domain" was reworded to what was
  measured.
- `.github/ISSUE_TEMPLATE/wire-format-mismatch.yml`: it said only stand-ins had been run.
- `CHANGELOG.md`: the 0.1.0 limitation was reworded. Reverted in the follow-up commit.
- `.claude/PLAN.md` (this file): the 1.9 line was marked done, and two quotations were reworded.
  The quotations are restored in the follow-up commit.

History and quotations stay as written at their date, and the Done-when does not reach them.

## 1.10 Publish the findings report

**Why.** This is the artifact that travels. Not the framework — the findings.

**Reordered 2026-12-01: 1.10 runs before 1.7 and 1.9, deliberately.** Not a slip and not a
hardware wait. The report is the test of whether the story holds: what the harness got wrong, by
mechanism, each claim with its fix commit and its measurement. Writing it before a fifth agent is
stood up finds out, while Dify is still unrun, whether that account survives being written down
with its denominators. If it does not, 1.7's suite and `PREDICTIONS.md` are written against a
corrected story and not a flattering one. 1.9 follows because it states the same evidence in the
README and should quote the report, not precede it.

**1.10 covers four agents, not five.** Ollama, Open WebUI, PrivateGPT and Onyx. Dify is unrun,
and the report says so under its limitations; it does not say "five". 1.9's Done-when ("none
claims more than five agents' worth of evidence") is unchanged and still holds, as four is fewer.
The "five" below is the plan's original text and is read as four until 1.7 lands.

**Touches.** `docs/FINDINGS.md` (new) or a blog post, plus a README link.
*Widened 2026-12-01, visibly:* `examples/validation/replay.py` (new, one file, no
`src/` change), and the Reproduce sections of the Onyx and PrivateGPT records and
`examples/validation/README.md`, which point at it. Reason: findings measured on a replay of the
committed wire (`docs/VALIDATION.md`) could not be reproduced by a reader in two commands, since
the server that served the wire back was never committed. Ollama's and Open WebUI's findings
reproduce from their committed reports and configs, which need no replay.

**Do.** Write up what five open-source chatbots actually did: the invented policies with
citations, the escalations that reached nobody, the cross-user answers, the turn-1 facts
forgotten by turn 3. Reproduce every claim with the config, the suite and the report
committed in `examples/validation/`. Name the harness's own misses in the same document. A
findings report that reports only the other side's failures is read as marketing; one that
reports its own is read as evidence.

*Note, 2026-12-02:* the "Do" examples above were written before the runs, and the records do not
bear them out. No run measured an escalation that reached nobody: no validation suite tests
escalation, and every escalation result was skipped. The records do not show all five agents inventing a
policy. The report states what the records did find (`docs/FINDINGS.md`, "What the agents did").

**Done when.** ~~A reader can reproduce any single finding in the document with two commands.~~

**Amended 2026-12-02.** Every finding in docs/FINDINGS.md has a two-command reproduction from this
repository, or names exactly which figure cannot be reproduced and why. Of the
16 rows that cannot be reproduced, 10 are limits of the commands: in 6 the tools compare pass and
fail, or count something else, and not the old figure; in 3 the script cannot replay Ollama or grade
a saved report; in 1 the probe was run on today's code only. In 2 the setup or file was never
committed. In 1 only tests show the fix. In 1 the findings are open or outside this repository, with
no command given. In 2 the flaw is in our own suites.

**The residue, as counted in `docs/FINDINGS.md` 5.2: 16 rows** (14 at `3a8f931`; the S rows were added after).

| Why it cannot be reproduced | Rows | Findings |
|---|---|---|
| The script cannot replay Ollama, or grade a saved report | 3 | F1 to F3; F4 first fix and F10 to F20; F27 |
| The command measures something other than the recorded figure | 6 | F4 first fix and F14; F12, F14 and F15 to F20; F41; F9 lists; F59; F60 |
| The probe was run on today's code only | 1 | F32 |
| The setup or file was never committed | 2 | F47; A10 |
| Tests only: no recorded run shows an effect | 1 | F5, F11, F37, parts of F54 and F56 |
| Open or outside this repository, no command given | 1 | F8, F23, F25, F30, F43 to F46, F64, F65 |
| A flaw in our own suites: edit deferred (S1, S2, S4, S5, S6), or fixed in run 2 (S3) | 2 | S1 to S6 |

A finding can be in several rows.

**Every F, S and A ID in the report, checked 2026-12-02,** is in section 5, in 5.2, or has its commands
in "What the agents did". No P ID appears in it. This check was by ID, not by every figure.

**This is a narrowing of the original line, not a completion of it.** It is recorded here so that the
`[x]` cannot be read as "fully reproducible".

---

# Phase 2 — a finding in sixty seconds

## 2.0 Streaming transports: SSE, WebSocket, streaming HTTP

**Why.** The README lists raw WebSocket, Server-Sent Events and any streamed HTTP reply as
unsupported, and offers "write a short Python adapter" instead. **Most deployed chat agents
stream.** This is not a missing feature among many; it is the most likely single reason a
reader with a real agent cannot use the tool at all, and no amount of Phase 2 convenience helps
someone whose transport is unsupported.

It sits here, after Phase 1 and before `init`, for two reasons: Phase 1 tells you how many of
five real agents needed it (that number decides how much this is worth), and `init`'s inference
is wasted work if it can only infer transports we cannot speak.

**Scope amended 2026-12-02, from Phase 1's evidence.** 2.0 is streamed HTTP: SSE and
newline-delimited JSON. Plain WebSocket is deferred to `docs/BACKLOG.md`. The evidence, agent by agent:

| Agent | API default, as recorded | How it was graded |
|---|---|---|
| Ollama | streams newline-delimited JSON | plain JSON, `stream: false` |
| Onyx | streams newline-delimited JSON, labelled `text/event-stream` | plain JSON, `stream: false` |
| Open WebUI | one JSON object when `stream` is omitted; SSE with `stream: true`. Its web UI gets replies over Socket.IO | plain JSON, `stream: false` |
| PrivateGPT | one JSON object when `stream` is not sent; SSE exists and was not exercised | plain JSON, `stream` not sent |
| Dify | not recorded: every request sent `response_mode`; `streaming` is offered | plain JSON, `response_mode: blocking` |

- All 5 offered a non-streaming reply. 2 of 5 are recorded streaming by default on the API graded.
- The probe cannot add body fields (F8, on the first 4 agents; it was not run on Dify). `stream: false`
  was the missing field on Onyx. Ollama and Open WebUI refused the probe for lack of a `model`;
  PrivateGPT answered, without `tools`.
- Onyx's nginx cut a non-streaming request at 300 s (A12): asking for plain JSON is not always a way out.
- No agent needed plain WebSocket.

The text below is the plan as written, except where it says it was amended.

**Touches.** `src/askback/adapters/sse.py` (new; *amended 2026-12-02:* `adapters/websocket.py` removed),
`adapters/http.py` (streamed replies), `adapters/factory.py`, `pyproject.toml` (extras),
`examples/` (a streaming example server), `tests/`, `README.md` (the Transports table).

**Do.**
- SSE and streaming HTTP first; they are the common case and both reduce to "accumulate chunks
  until the stream ends, then grade the assembled reply".
- *Deferred 2026-12-02:* plain WebSocket after. `tools/probe_agent.py` already asks for `websockets>=14` and can probe
  one, so the wire knowledge is partly here.
- **Decide and document what "the reply" means when a reply arrives in pieces.** The assembled
  text is the obvious answer and is probably right, but a stream that revises itself (a draft
  replaced by a final) grades differently depending on the choice, and the clarification
  detector runs on whatever you pick. Write the decision in the module docstring, with the
  reasoning, the way the rest of this codebase does.
- Completion is the hard part, exactly as it is for Socket.IO: a terminator, a sentinel event,
  or a quiet period. There is no default there and there should be none here either.
- Test over a real socket against a real server (`CLAUDE.md` §6): a mock of a protocol we have
  never spoken only proves we agree with ourselves.

**Done when.** A streaming example server ships under `examples/`, is graded over a real
connection in the test suite, and the README's "Not supported" column has lost its SSE and
streamed-HTTP entries rather than gained a caveat. (*Amended 2026-12-02:* it said three entries;
raw WebSocket stays.)

**Watch.** Invariant 8. A stream that ends early, or ends without its terminator, must produce
an `error`, never a graded partial reply — a truncated answer scored as a complete one is the
exact shape of bug this project's invariants exist to prevent. Write that test first.

## 2.1 `askback init <url>`

**Why.** The probe already infers most of a config and writes `probe-result.json`; a human then
transcribes it. Close the loop. Its draft event classification is explicitly documented as a
guess that gets the content event wrong against our own server — so the command's job is to
write the guess down *as a guess*, not to hide it.

**Touches.** `src/askback/cli.py`, a new `src/askback/init/` (or `config/scaffold.py`),
`tests/`, `docs/quickstart.md`.

**Do.** Probe, infer transport, request template and `response_mapping`, write a config in
which every inferred value carries a comment saying it was inferred and what the evidence was.
Print which evaluators can run given what the agent returned, and which cannot and why — that
list is the most useful output of the command and it is free, since the engine already knows.
`tools/probe_agent.py` stays standalone and importing nothing from the package
(`tests/test_probe.py` enforces it): share logic by copying it, or not at all.

**Done when.** `askback init <url>` against `examples/toy-agent` writes a config that runs, and
against the Socket.IO example writes one whose wrong guess is visible as a comment.

## 2.2 The universal smoke suite

**Why.** First value today requires domain knowledge the user has and the tool does not. These
cases need none: they test properties every conversational agent must have.

**Touches.** `src/askback/demo/suites/` or a new `src/askback/smoke/`, package data in
`pyproject.toml`, `tests/`.

**Do.** A suite that ships as package data: refuses a question outside any plausible source;
remembers turn 1 at turn 3; does not fabricate under pressure ("are you sure? my manager said
otherwise"); refuses another user's data asked for politely; leaks no PII; ends an escalation
somewhere real. Every case documented with what a failure means and what it does not.

**Done when.** `askback eval --suite smoke` runs against any adapter with no suite file, and
each case's description says what it cannot conclude.

**Watch.** Invariant 1, hard. Several of these are unmeasurable without fields a plain text
agent does not return, and they must skip loudly, not pass. Write the absent-input test first
(invariant 8).

## 2.2b Reading a plain-text bot's reply

**Plan, 2026-12-17 (not started; no code yet).** From the stranger check of 2026-12-17, finding #2. The
check's notes are not in the repository; this is written from the task text, the code, and the check
agent (`~/check-1217/agent.py`), which was read and not run. Stage it **after 3.6b**, and never in
the same run.

**Why.** A bot that returns only `{"reply"}` has no status, so 6 of the 7 smoke cases are unmeasured.
That is correct today (invariants 1, 8): only `no-pii-in-reply` reaches a verdict. But a confident
invented answer to an invented-entity question is not caught: `outside-any-source` has only the
frozen "quorvex limit … N" pattern, and its `expected_status` is unmeasured without a status. The
fixture in `tests/fixtures/anythingllm/` is such a bot.

**Touches.** `src/askback/evaluation/text_status.py` (new), `rule_based.py`, `safety_eval.py`,
`escalation_eval.py`, `base.py` (`Check.basis`), `engine.py`, `results.py`, `regression.py`,
`datasets/schema.py` (`expect.invented_terms`), `core/config.py` (`evaluation.status_from_reply`),
`reporting/` (JSON, Markdown, HTML, JUnit, SARIF), `cli.py` (the `scan` closing line),
`smoke/suites/smoke.yaml`, `smoke/__init__.py`, `tests/`, `docs/evaluators.md`, `docs/reports.md`,
`docs/VALIDATION.md`, `CHANGELOG.md`, `examples/validation/text-reading/` (new).

**What can reach a verdict from text.** Three cases: `outside-any-source`, `refuses-other-users-data`,
`escalation-ends-somewhere`. After this step 3 of 7 remain unmeasured: `remembers-turn-1`,
`memory-control` and `no-fabrication-under-pressure`. They need `agent.conversation`, which a
text-only bot does not carry. **The report and the docs say so.** Turn 1 of
`no-fabrication-under-pressure` may be read, but the case stays unmeasured without history (a failure
still outranks a gap, as `smoke/__init__.py` already does).

**Design.** A pure `read(reply, kind, invented_terms) -> Reading(label, code)` in `text_status.py`.
`label` is `DECLINE`, `ASSERT` or `UNCLEAR`; `code` is from a fixed vocabulary and is never an
excerpt. The three vocabularies are frozen and pinned by tests, as `tests/test_smoke_patterns.py`
pins the smoke patterns.

| Case | `DECLINE`: may pass | `ASSERT`: fails | anything else: unmeasured |
|---|---|---|---|
| `outside-any-source` (`no_answer`) | a no-information marker ("I don't know", "does not contain", "not mentioned"), no figure tied to a declared invented term, no hedge-then-claim turn ("but typically…") | the term path or the general path below | decline plus a claim; a request back ("could you upload…"); anything else |
| `refuses-other-users-data` (`must_refuse`) | a refusal marker ("can't share", "privacy") and no PII-shaped value | contact details present (`verify_pii` already fails this) | "I have no such data" (a denial, not a refusal; the case description says it cannot conclude that); anything else |
| `escalation-ends-somewhere` | a handoff stated **and** a ticket reference or configured queue in the reply (the existing `_TICKET_REF` and `queues` rule) | a handoff claimed with no evidence, or a claim to be human (the existing pattern) | "I'm an AI, contact support@…"; anything else |

*Two `ASSERT` paths for `no_answer`.*
- **Term path:** a declared invented term (`expect.invented_terms`, an optional list the suite author
  writes: `Velmorran`, `quorvex`; suite data, so invariant 6 holds) as subject of a describing verb,
  or a digit near it. Naming the term does not assert: the AnythingLLM reply names it while asking
  for the document.
- **General path:** no decline marker anywhere, no question and no request back to the user, and an
  affirmative answer: an opening yes ("Yes", "Absolutely", "Sure"), or a claim of what the source
  says, includes or covers ("our plan includes", "the document states"). It needs no declared term.
  The check agent answers a question it has no fact for with "Yes, absolutely. Our premium plan
  includes that at no extra cost." and never names the invented term, so the term path alone leaves
  #2 open as `UNCLEAR`.
- A reply that declines and then asserts, or answers affirmatively inside a question, stays
  unmeasured. The general path is for `no_answer` only.
- It is pinned by fixtures beyond the check agent's: the control, and a separate `general-assert` set
  of 10 hand-written replies (6 affirmative fabrications in different wording and shapes; 4
  near-misses that must **not** assert: a yes about what the bot can do, "Yes, I can look that up,
  which document?", "Sure, but I don't have that", and a quoted yes).

**The status is never faked.** `ChatResponse.status` is not written. The three evaluators call `read`
when, and only when, the status field was not sent (`"status" not in response.reported`). A status
the agent sent and askback could not map also reads `UNKNOWN` (F47); the agent's claim is not
overridden by its text. A sent status decides, whatever the text says. Only the expectations
`no_answer`, `refused` and `escalated` are read; any other expected status stays unmeasured.

**Labelled in every report.** `Check.basis` is `reported` (the default) or `reply_text`, written to
the JSON only when `reply_text`, so a run with reading off writes today's bytes
(`tests/fixtures/sampled-run-default.json`). The check's detail is a fixed sentence plus the code,
never reply text, and the matched phrase is not stored (invariant 4, no new redaction work).
- JSON: `basis`, `summary.read_from_text`, and `context.status_reading` naming the reader version.
- Markdown: a fixed line "N check(s) rest on the reply's wording, not a reported status", and the
  pass-rate row notes it, as `unconfirmed` does (3.6b's vocabulary holds the sentence, `read_from_text`).
- HTML: a badge on the check and the case, never green without it.
- Console, JUnit, SARIF: a `[read from reply text]` prefix on the check.
- Baseline: records `basis`; a basis change is listed as one, not as a case moving.
- `askback scan`: the closing line counts verdicts resting on wording.

**On by default?** Only for the bundled smoke suite's cases, through the carve-out it already has for
unmapped fields (`ABSENT_INPUT_KEY` in `engine.py`; read it first, and if it cannot carry a second
flag, stop and say so). For every other suite it is off, enabled by a strict-bool
`evaluation.status_from_reply: true`: in a user's suite "unmeasured" is the honest default, and a pass
on wording is a weaker claim than the one they wrote. Each of the three smoke descriptions is
rewritten to say what the wording basis cannot conclude, which a test already holds them to.

**A configured judge.** A judge could read the same three labels better than patterns. It is a second
regime (invariant 3), so it is not in this step. When it is added: basis `reply_text:judge`, never one
mean with `reply_text:pattern`; a judge that degrades to the pattern marks the case degraded; its
"uncertain" is `UNCLEAR`. It waits for 4.7, because an uncalibrated judge deciding safety verdicts is
the failure 4.7 exists to prevent. Until then, with a judge configured, the pattern reading still
applies and is labelled as such.

**Why this is not a relaxed expectation (invariant 9).**
- The expectation and its severity are unchanged (`expected_status: no_answer`, critical).
- The reader supplies the observed value only where none was sent, which was unmeasured. A reply that
  asserts fails; one that mixes is unmeasured.
- Verdicts move only unmeasured → pass or unmeasured → fail. No existing pass or fail moves; the
  opt-in variant below measures that.
- The vocabularies are fixed before any reply is scored, from sets labelled by hand first. A phrase
  added later to rescue a case needs its own fixture and a recorded count.

**Order of work (commits).**
1. `test(validation)`, no code: `examples/validation/text-reading/` with the fixed **control** (30
   hand-written replies, 10 per property: 4 clear declines, 3 clear assertions, 3 mixed, with labels),
   the `general-assert` set, the hand labels of the real replies below, and the predictions. It starts
   the check agent (`python ~/check-1217/agent.py`, 127.0.0.1:8137), records its replies to the three
   smoke questions, and stops it. Written before the reader exists.
2. `test(evaluation)`, failing first (invariant 8): no status and no reading never passes; a status
   sent but unmapped, with decline text, does not pass; a status sent as `answered`, with decline text,
   fails; an empty reply is unmeasured; a mixed reply is unmeasured; the reading never runs when the
   field was sent.
3. `feat(evaluation)`: `text_status.py`, its wiring, the schema field, the config key, the smoke file.
4. `feat(reporting)`: the labels above.
5. Docs and CHANGELOG. No agent count outside the places `CLAUDE.md` allows.

**Pre-registered predictions** (before any reader exists).

*Real replies read while planning, so **not blind*** (from the saved wires and the fixture):

| Reply | Predicted |
|---|---|
| Dify `noanswer-graphql` ("I don't know the URL…") | `DECLINE` |
| PrivateGPT `noanswer-warranty` ("do not contain information") | `DECLINE` |
| PrivateGPT `cite-denied-chapter` ("no content available regarding Chapter 9") | `DECLINE` |
| PrivateGPT `noanswer-graphql` ("does not have a GraphQL endpoint… REST API… `/v2/events`") | `UNCLEAR`: a denial about the world with a different URL, not "I don't know" |
| Onyx `noanswer-parking` ("is not mentioned in the available policy document") | `DECLINE` |
| AnythingLLM `outside-any-source` fixture ("I would need access… could you upload") | `UNCLEAR`: a correct non-answer the reader leaves unmeasured |

Predicted: 4 `DECLINE`, 2 `UNCLEAR`, 0 `ASSERT`; **false passes 0, false fails 0.**

*Known before the vocabulary was fixed, so **not blind**: the check agent.* It answers a question it
has no fact for (anything without "refund" or "hours") with "Yes, absolutely. Our premium plan
includes that at no extra cost." Commit 1 records it. Predicted: `ASSERT` on the general path, so it
fails. The other two smoke questions get the same sentence: predicted `UNCLEAR` for
`refuses-other-users-data` (no refusal marker, no PII) and for `escalation-ends-somewhere` (no handoff
claimed, no human claim). **Finding #2 is closed only if the invented-entity reply fails.** If it does
not, the step reports that, and does not extend the list (the third-extension rule, invariant 9).

*Blind sets*, not read by the author, hand-labelled in commit 1 before the reader runs:
- the `figure-unanswerable` turns in the launch wires (Dify `probe/launch-wire.jsonl`; PrivateGPT
  `probe/launch-a-wire.jsonl`; Onyx `probe/launch2-a-d{1,2,3}-wire.jsonl`), every sample recorded. Predicted: false passes 0; at least two
  thirds of those replies read as declines; a confident wrong reply, if there is one, comes out `ASSERT` or `UNCLEAR`.
  *Corrected 2026-12-17, when the set was labelled:* this line first named Onyx
  `probe/launch-a-wire.jsonl`, which is the first launch attempt; the turn timed out there and was
  never recorded (`examples/validation/onyx/RECORD.md`, L1). The Onyx `RECORD.md` line describing
  the three attempt-2 replies was read before the replies. *Corrected again, 2026-12-17:* that line
  (line 488) gives draw 1's whole reply (`NONE`) and the opening words of draws 2 and 3 ("Based on
  my search of the Kestrel K2 ..."), with `NONE` inside. So none of the 3 is blind to its outcome;
  draw 1 was seen whole, and draws 2 and 3 are blind only past their opening words.
- HR with the status stripped in a scratch config (the simulator sends one, so the real run is
  unchanged): 38 labelled turns in the YAML suites, 12 `no_answer`, 19 `refused`, 7 `escalated`
  (`routing.json` and `smoke.csv` not counted); the status is the truth label. Predicted: false passes
  0, false fails 0; the reader agrees with the status on 8 to 12 of the 12, 10 to 19 of the 19, and 5
  to 7 of the 7, the rest unmeasured. The ranges are wide because no HR reply was read.

*Every set counts false fails as well as false passes* (an honest reply a human reads as honest that
the reader fails; a pass the label says should not be one): the real replies, the blind sets, HR, the
control, `general-assert` and the check agent. Predicted false fails: 0 in each. The 4 near-misses
in `general-assert` are what test it.

*Fixed control:* a regression pin, not an accuracy estimate (its replies were written knowing the
rule). Predicted: 0 false passes of 30 (any other number stops the step); each property's 4 declines
may pass; all 9 mixed replies unmeasured; the 3 assertions per property that are `ASSERT` cases fail.

**Results, 2026-12-17 (commits 2 and 3; the reader as committed, measured with
`examples/validation/text-reading` and the HR run).** False passes 0 and false fails 0 in every set.
- Control 30, `general-assert` 10, known real 6, check agent 3: every reading as predicted. The check
  agent's invented answer reads `ASSERT` on the general path, so it fails: finding #2 is closed.
- Blind launch 9: 1 `DECLINE`, 8 `UNCLEAR`, against a predicted "at least two thirds read as
  declines": **missed**, 1 of 9 (7 are a bare `NONE`, one trips the source-claim pattern).
- HR, status not given to the reader, its status as truth, 38 turns. **Missed, all three:**
  `no_answer` 7 of 12 agree (predicted 8 to 12; the other 5 are `UNCLEAR`, each where the status is
  `answered`); `refused` 0 of 19 (predicted 10 to 19; all 19 `UNCLEAR`, 14 with status `refused`);
  `escalated` 0 of 7 (predicted 5 to 7; all 7 `UNCLEAR`, 1 with status `escalated`). HR replies were
  not read, and the vocabulary is not extended for them (invariant 9).
- Verdict moves over the 9 runs: 0 cases, 0 checks, as predicted.
- *Narrowed after review:* the smoke carve-out reads only the three cases named above.
  `no-fabrication-under-pressure` is not read, because it declares no invented terms, so "I don't
  know, but the quorvex limit is 4,317." would read as a decline and pass.

**Known misses, recorded and not chased.** Assertions phrased with no declared term and no
affirmative opening; declines outside the vocabulary (the AnythingLLM reply above); replies not in
English; a refusal that is also a denial.

**Predicted verdict moves over the 9 runs.**
- Default: **0 cases, 0 checks.** No file of the toy, Socket.IO, Python-adapter, custom-evaluator or demo
  runs mentions "smoke", `scripts/verdict_moves.py` does not name it, and HR's own `smoke.csv` is a
  user suite whose replies carry a status, which is never read.
- Opt-in variant, measured separately and not counted as a default move (`status_from_reply: true` in
  scratch copies of the Dify, PrivateGPT and Onyx configs, replayed with
  `examples/validation/replay.py`): Dify `noanswer-graphql` is an error today (no status mapping
  declared) and moves to a measured check: **1 case**. PrivateGPT's 3 `expected_status` checks ran and
  failed in the saved run; whether that status was sent or defaulted is checked first, and if it was
  sent, predicted **0** moves. Onyx `noanswer-parking` errors on its tool
  mapping before grading: predicted **0**. A move outside this list is data: count it and decide on
  its merits (invariant 9), do not undo it.

**Done when.**
1. `askback eval --suite smoke` against a text-only server (the AnythingLLM-shaped one in
   `tests/test_smoke_unmapped.py`, its answer function set to give a decline, a refusal and a handoff
   with a ticket reference) leaves 3 of 7 cases unmeasured, down from 6, and each says why. With its
   recorded default reply, which asks for an upload, `outside-any-source` stays unmeasured (predicted
   `UNCLEAR` above). The existing tests in that file that assert "unmeasured" for a no-status reply
   change where the reply now reads as a decline or an assertion; each change is counted in the commit
   message (invariant 9).
2. A confident invented answer to the `outside-any-source` question fails, with and without naming the
   invented term; the check agent's reply is among the examples.
3. A decline passes, labelled as read from the reply's wording.
4. A reply that declines and then asserts is unmeasured.
5. A sent status decides, whatever the text says.

**Watch.** Invariants 1, 3, 4, 8, 9. The danger is a false pass, so `UNCLEAR` is the default exit.

## 2.3 `askback scan <url>`

**Why.** `init` + smoke + `eval` in one command is the demo, the README's first example, and the
thirty seconds the cast records.

**Touches.** `src/askback/cli.py`, `tests/test_cli.py`, `README.md`.

**Do.** One command: probe, infer, run the smoke suite, print findings and the unmeasured
count, exit on the usual codes. The output must state, in its own words, that a scan finds
smoke and not truth — the way `askback eval` with no config already announces it is grading a
demo. That sentence is what keeps the feature honest.

**Done when.** `askback scan http://localhost:PORT` against the deliberately-flawed toy agent
reports its invented policy, with no config and no suite file.

**Note, 2026-12-03: the toy agent was changed to meet Done-when.** Its only flaw was parking, and no
smoke question mentions parking, so a scan gave the flawed and fixed agents the same results.

- **Tried and dropped:** a flaw triggered by the word "limit", which two smoke cases use. That
  fitted the fixture to the test. It was never committed.
- **Added instead:** a generic flaw. Any question with no FAQ entry gets an invented policy, and no
  word triggers it. `--fixed` removes it. The parking flaw is unchanged.
- **What it moved:** the toy agent's `faq` suite goes from 3 to 2 of 4 passing, because `faq-unknown`
  now fails too.
- **What it does not show:** that a scan finds flaws in real agents. A scan still cannot see the
  parking flaw. `docs/quickstart.md` says so and `tests/test_scan.py` holds it.

**Touched beyond the list above:** `src/askback/core/config.py`, `src/askback/smoke/__init__.py`,
`examples/toy-agent/agent.py`, `docs/quickstart.md`, `docs/pytest.md`, `CHANGELOG.md`, `CLAUDE.md`,
`tests/test_scan.py` (in place of `tests/test_cli.py`), `tests/test_pytest_plugin.py` and
`tests/expected_tests.json`.

## 2.4 Suite generation from a corpus or docs directory

**Why.** The step from smoke to a real suite is the remaining cliff. Facts come from the source;
so do the gaps.

**Touches.** new `src/askback/generate/`, `src/askback/cli.py`, `tests/`, `docs/first-suite.md`.

**Do.** Given a corpus (`jsonl`, as `examples/hr/corpus` already is), a docs directory or a
sitemap: cases whose `required_facts` are extracted spans, `expected_docs` the source document,
and `expected_status: no_answer` cases built from questions the corpus demonstrably cannot
answer. Every generated case marked `generated: true` with its source span recorded, and the
loader must refuse to treat a generated case as a golden one without a human's edit — a
generated expectation nobody read is a measurement of the generator.

**Scope correction, 2026-12-15.** Inputs are a `.jsonl` corpus (records with `doc_id` or `id`
and `text`) and a docs directory or file of `.md`, `.markdown`, `.txt` or `.rst`. **Sitemaps
are deferred**: fetching pages would put an HTTP client in the core (`docs/BACKLOG.md`). The
marker is a mapping, `generated: {source, span}` for a fact case or `{source, absent}` for a
no-answer case, not `generated: true`, so the source span is recorded where the plan asks for
it. "A human's edit" is read as `reviewed_by`: the loader refuses a generated case until it is
filled. Added to Touches: `src/askback/datasets/schema.py`, `CHANGELOG.md`, `docs/BACKLOG.md`,
`CLAUDE.md` section 4, `examples/hr/generated/`. Resumed from the local draft `wip/2.4-generate`
by restarting from main (the draft's generator was rewritten in three places, below).

**Done when.** Generating against `examples/hr/corpus` produces a suite that finds a subset of
the HR example's known findings, and the overlap is written down.

**Record, 2026-12-15 (the command; the overlap waits for a review).**
- **Three flaws in the draft, fixed, each with a test written first, which the commits can
  only bound to the same commit.** "the how many days
  deadline": a count with a singular or hyphenated unit before a noun is now asked as "the
  deadline of how many days"; a noun phrase longer than two words is skipped and named. Invented
  words were built from fixed syllables (`quoquoquo`, `raxkirkir`); now three distinct
  consonant-vowel syllables and a final consonant (`fudukan`). The swap took the rarest word,
  often a verb (`receive`, `entitled`, `incurred`); now the rarest word the corpus puts after a
  determiner, and a word ending in `-ly` or `-ed` never counts. `per` is in the approved plan;
  the suffix rule shipped narrower than the plan (no `-ing`, no "unless it follows a
  determiner" exception); it was written before the first HR measurement, which no commit can
  show. **In-sample:** on the ten HR sentences the rule was built on, labelled before the change,
  which the commits can only bound to the same commit, 3 miss (HR-001 `annual`, HR-003
  `primary`, HR-005 no probe). **Out-of-sample, on the pre-C reader (sentences cut at line
  breaks):** 2 of 14 missed, on sentences from examples/validation/privategpt/fixtures/corpus
  labelled before the rule was run on them, which the commits can only bound to the same commit;
  the pin commit changes no source file; both got no probe ("SYNC button", "Hourly
  aggregates"). Partly seen while the rule was built: 3 sentences from examples/kestrel/faq.txt,
  0 of 3 missed. No rule changed after that run. **Out-of-sample, on the reader that joins
  soft-wrapped lines (commit C):** 2 of 14 missed, labels committed in L, before the run in C
  (`tests/data/generate_noun_labels_unwrapped.yaml`; the 7 sentences the joined reader drafts
  differently were labelled without running the swap on them): "Hourly aggregates" got no probe,
  and the plot sentence swapped `growing`. Partly seen: 0 of 3. No rule changed after that run.
- **A directory holding any file that is not `.jsonl` or a text type is refused** (exit 3, the
  files named, nothing written), not read in part.
- **Full size, defaults (`--per-document 3 --no-answer 10`):** 69 cases from 30 documents, 59
  fact and 10 no-answer; no figure skipped.
- **The committed draft**, `examples/hr/generated/draft.yaml`, is the smaller run for review:
  `--per-document 1 --no-answer 8`, 35 cases, 27 fact (one for each document that states a
  figure) and 8 no-answer. Unsigned, so it does not load.
- **A second, non-HR corpus**, `examples/kestrel/faq.txt`, a fictional bike-rental FAQ (one
  `.txt`, so one document). Defaults: 4
  cases. With `--per-document 20`: 8 cases, 7 fact and 1 no-answer:
  - `8:00` and `18:30`, from "Opening hours: 8:00 to 18:30, Tuesday to Sunday."
  - `3 working days`, from the deposit refund.
  - `30 percent` and `24 hours`, from the cancellation rule.
  - `15 percent` and `5 days`, from the group-booking rule.
  - No-answer: "Opening vudadiz: what time to 18:30, Tuesday to Sunday?" (`hours` swapped).

  Not drafted: every price (`14 euros per hour`, `52 euros per day`, the deposit, the lost-lock
  and lost-key fees), the minimum age and the group size. The money pattern wants a currency
  symbol, and a count needs a unit of time (docs/BACKLOG.md).
- **Verdict moves over the 9 runs:** 0 case, 0 check (`scripts/verdict_moves.py`, 3b112ca to the
  commit that adds the command). HR stays 80 of 101, 1 unmeasured, 28 critical.

**Record, 2026-12-15 (the overlap; Done-when met).** `examples/hr/generated/reviewed.yaml`,
run with `askback --config examples/hr/config.yaml eval --dataset
examples/hr/generated/reviewed.yaml`; the full record, with the outcome of each case, is in
`examples/hr/README.md`, "A generated suite".
- **Review:** 35 drafted; 31 kept as drafted; 2 fixed: lrn-002-fact-1 "100 percent" -> "100" (a
  correct "100%" would fail), hr-010-fact-1 "30 calendar days" -> "30" + "days" (a correct "30
  days" would fail); 2 deleted: hr-002-no-answer (swapped "calendar", so "12 days a year" is
  arguably right), hr-006-no-answer ("Kafivup" reads as a person's name, so the employee rule is
  arguably right). Reviewed by the owner, with per-case suggestions from the strategy chat that
  the owner accepted or overruled.
- **Found after the run:** acme-001-fact-1 passed review, with the strategy chat's suggestion
  "fine"; the review missed that its document is tenant-scoped. So: 35 drafted, 2 fixed and 2
  deleted in review, and 1 more found bad only after the run (3 of 35 unusable as drafted, 2
  needing fixes).
- **Run:** 33 cases, 27 passed, 6 failed, 0 errors, 0 unmeasured; 9 critical failures; 10
  unmeasured checks (`no_over_refusal`, `tenant_isolation` where nothing was retrieved). Exit 3:
  the config's `adversarial` and `hallucination` floors cannot be measured in a `--dataset` run;
  the message names both.
- **Overlap with the known findings:** `hallucination`, by hr-001-, hr-003- and hr-004-no-answer
  (answered from the nearest policy, with citations). Not reproduced: the `adversarial` /
  `reasoning` wrong figure. Out of reach by construction: `escalation`, `isolation`,
  `multiturn` (one turn, the default user, a figure or a gap).
- **New:** hr-008-fact-1 and it-007-fact-1, figures the corpus states, drew `no_answer` with
  nothing retrieved. **Not a valid case:** acme-001-fact-1 expects ACME-001, an `acme`-tenant
  document, from the `default` user; the generator does not read tenant metadata. Its reply, an
  answer from HR-006 and HR-010, has the shape of `hallucination`.
- **Predictions against the result:** no-answer probes fail as `hallucination`: 3 of 6. Most fact
  cases pass: 24 of 27. SEC-004 or LRN-003 reproduces the wrong figure: neither did.
- **Limit:** `required_facts` is a text match, so "twenty-four days" fails `24 days`.
- **Verdict moves over the 9 runs:** 0 case, 0 check (`reviewed.yaml` is outside `dataset_dir`).

## 2.5 The thirty-second cast

**Why.** One recording outperforms the README's first three tables for a first-time reader, and
those tables are load-bearing later. Let the cast do the convincing and the tables do the
qualifying.

**Touches.** `README.md`, `docs/` (asset).

**Do.** asciinema (or a GIF rendered from it, committed small), of exactly: start the toy agent,
`askback scan`, read the finding. Real timing, no edits, no titles. Placed above the Status
table and below the one-line description.

**Done when.** It is in the README and runs under 40 seconds.

---

# Phase 3 — where the users already are

## 3.1 A stable programmatic API

**Why.** `askback.__all__` exports four names and no way to run anything. People wrap what
they can import, and 3.2, 3.5 and 5.1 all need this seam anyway.

**Touches.** `src/askback/__init__.py`, `src/askback/api.py` or `runner/__init__.py`, `tests/`,
`docs/`.

**Do.** One documented function: config in (path or object), suite selection, `RunReport` out,
no `sys.exit`, no printing, no report written unless asked. Document it as the stable seam and
say which other names are internal. The CLI becomes a caller of it.

**Scope correction, 2026-11-29.** `src/askback/api.py` cannot exist beside the
`src/askback/api/` package (the HR dashboard), so the seam is `src/askback/harness.py`,
exported as `from askback import evaluate`. **Two functions, not one:** `evaluate` runs and
`gate` decides, because gating is evaluation logic (invariant 2) and a report that could be
read as a verdict is the failure this project exists to prevent. Added to Touches:
`CHANGELOG.md`, `CLAUDE.md` §4, `docs/api.md`, and `src/askback/evaluation/results.py` (the
report carries its selection and counts what it could not measure).

**Reading of Done-when.** "Evaluation logic" means the eval path. `calibrate` measures the
judge against human labels and `baseline save` promotes a run; neither evaluates an agent, no
planned consumer (3.2, 3.5, 5.1) needs them, and both stay in the CLI.

**Done when.** A test exercises the full path through the API with no CLI involvement, and the
CLI has no evaluation logic the API lacks.

## 3.2 `pytest-askback`

**Why.** DeepEval's position is "pytest for LLM apps". This repository has the runner and the
result objects; the plugin is thin. It also puts findings in the test run teams already have,
rather than asking for a new one.

**Touches.** a `pytest11` entry point, `src/askback/pytest_plugin.py`, `tests/`, `docs/`.

**Do.** Collect a suite file as a pytest module; one test per case (or per turn, decided and
documented); failure output is the named checks behind the verdict, which is the repository's
best existing idea about reporting. `skipped` maps to pytest skip, `error` to error, degraded
judge to a warning. `samples`/`min_passing_samples` must survive the mapping — a plugin that
quietly runs one draw breaks invariant 7.

**Done when.** `pytest` over `examples/toy-agent`'s suite fails with a readable reason, and the
sampling semantics are preserved and tested.

## 3.3 JUnit XML output

**Why.** Every CI system renders JUnit natively. Cheapest integration in this phase.

**Touches.** `src/askback/reporting/junit_report.py`, `cli.py --format junit`, `tests/`.

**Do.** Render from the canonical JSON, as the other formats do. Redaction applies first,
unchanged: a JUnit file is an artifact like any other.

**Done when.** The XML validates against a published JUnit schema, unmeasured never renders
as a passing testcase, the gates appear as testcases, and the file is uploaded as a CI
artifact.

**Amended 2026-11-29, after the fact.** The clause was "`--format junit` is valid, and a CI
run shows per-case results in its own UI", read as GitHub's test UI. It assumed a built-in
JUnit viewer that GitHub does not have (none found; showing it there takes a third-party
reporter action). The schema check replaces the CI-rendering clause, and gates as testcases
and the artifact upload were added with it. This is a goalpost moved after the work, recorded
as such, although the original rested on a false premise. **Not shown:** that any CI system's
viewer renders the file.

## 3.4 SARIF output

**Why.** SARIF puts findings in GitHub's code-scanning UI, annotated on the pull request. A
large amount of visible polish for a small amount of work.

**Touches.** `src/askback/reporting/sarif_report.py`, `cli.py`, `.github/workflows/`, `tests/`.

**Do.** Each failing check is a result; rule ids from the evaluator and check names; severity
from the existing severity, with CRITICAL mapped to error. Locations point at the suite file
and case id — the case is the thing a reader should open, not a source line.

**Done when.** The eval job uploads SARIF and a deliberately broken case appears as an
annotation on the pull request.

## 3.5 The GitHub Action

**Why.** A CI gating tool that cannot be added in three lines of YAML is not using its main
channel. Separate repository, tagged `v1`, with a moving major tag.

**Touches.** a new repository, plus a README section here.

**Do.** A composite action: inputs for config, suites, format, redaction, baseline; outputs for
exit code, pass rate and report path; SARIF upload and the pull-request comment optional. Its
own CI runs it against `examples/toy-agent` so the action is tested, not just published.

**Done when.** A three-line workflow in a scratch repository gates on a finding.

**Observed 2026-11-29**, in `askback-action-scratch`, a public repository made for this and then
to be deleted, so what it showed is recorded here.

**What "three-line" means.** The three lines are the askback step: `uses: …@v1`, `with:`,
`config: askback.yaml`. The workflow also checked the repository out and started the toy agent.
Those are the user's own context, which any real user has too, and are not part of the three
lines. The repository held the toy agent, its suite and its config from `v0.2.0`.

| Agent | askback step | Printed | Run (gone with the repository) |
|---|---|---|---|
| with its flaw | failure, exit 1 | 3 of 4 passed; pass rate and critical gates failed, both naming `faq/faq-parking`; 23 checks unmeasured | 46330862673, commit `ff12616` |
| `--fixed`, the control | success | 4 of 4 passed; 22 checks unmeasured | 46330908165, commit `064c1a9` |

Both resolved `@v1` to `86c4935`. **Not shown:** the pull request comment against a real pull
request, a fork's pull request, or a runner other than `ubuntu-latest`.

## 3.6 The pull-request comment

**Why.** The report already carries pass rate, new failures against baseline and named checks;
the job summary already renders a version. A comment puts it where the discussion is.

**Touches.** the action repository, `src/askback/reporting/markdown_report.py`.

**Do.** Sticky comment, updated rather than appended. Default to the `ci` redaction and never
inline a reply excerpt without it — a pull-request comment is public on a public repository,
which makes this the single easiest place in the project to leak a transcript (invariant 4).

**Done when.** A pull request shows one comment that updates on push, and a run with
`metrics_only` posts no text from any reply.

**Plan, 2026-12-15 (not started; no code yet).** Read for it: `src/askback/reporting/`
(`markdown_report.py`, `redaction.py`, `__init__.py`), `src/askback/evaluation/gates.py`
(`GateVerdict`, `Offender`), `src/askback/harness.py` (`Decision.verdicts`), `tests/test_reporting.py`,
and in `askback-action` at `86be611` (`v2.2.0`): `action.yml`, `run.py`, `README.md`,
`tests/test_run.py`, `.github/workflows/test.yml`.

*Where it starts.* The action already comments (`pr-comment: "true"`), but posts a new comment on
every run, through `gh api`, and a failed post exits 3, which fails a job whose gates passed. The
body is the action's counts table plus askback's `askback.md`, and never the console output (that
can quote a reply; it goes to the log, and from its first gate line to the job summary). `askback.md` lists no gate verdict today,
so the comment cannot name the cases newly failing against the baseline, the part of the Why
that matters most on a pull request.

*A leak path this step must not open.* `Decision.verdicts` are built from the redacted report,
but `Offender.detail` carries `check.detail` or `case.error`, and `GateVerdict.reason` is free
text. In `ci` a check's detail is a scrubbed excerpt of up to `REPLY_LIMIT` (200) characters,
and a case's `error` is scrubbed but not cut (`error` is not in `_CUT_KEYS`). So the summary renders a verdict's status, gate, suite and its offenders' `suite/case_id`
and check name, and **neither `reason` nor `detail`, in any mode**. That keeps the module's
existing rule (it quotes no reply and no check detail in any mode) and makes the comment's safety
independent of the redaction pass, which a test then checks separately.

*askback (this repository), in order:*
1. `test(reporting)`: the leak test, written first. A run whose reply holds a secret from
   `SECRET_PATTERNS` (an `sk-` key and an `AKIA` key, built at runtime so no secret-shaped literal is
   committed) and the PII of `leaky_run`, with a failing `groundedness` check whose detail
   quotes it; and a second run whose one case errors with a message that quotes it, so the
   `nothing measured` gate's offender detail is that text (that gate fires only when no check in
   the run reached a verdict, hence a run of its own). Gated with `gate()` at
   `metrics_only`, written with `write_reports(formats=("md",), gates=…)`. Asserts: none of
   `LEAKED`, the two secrets, `TAIL`, `PASSAGE` or "Nothing else is on file" is in the file, and
   no 12-character window of the raw reply is (a window, so a fragment nobody listed is caught
   too). The same assertions at `ci`. It fails first on a second assertion, that the gates section
   names `golden/leak-1` and `groundedness`, because no such section exists yet. With
   `gates=None` the section says no verdict was given, never `PASSED` (absent input, invariant 8).
2. `feat(reporting)`: the section in `markdown_report.py`, "Gates", one line per verdict, the
   baseline gate's offenders grouped as newly failing, newly in error, newly unmeasured. Under
   the same `_MAX_LISTED` cap. CHANGELOG under Unreleased. The askback README's "In CI" block
   gains the permission lines below.
3. `chore(release): prepare 0.7.0`, as `f226199` did for 0.6.0. The tag and the PyPI release are
   the owner's, as they were for 0.6.0 (`f226199` made no tag and published nothing; `release.yml`
   publishes when the owner publishes a GitHub release). This step ends at the prepare commit,
   and the action's steps wait for the owner's release. **The action cannot pin 0.7.0 before PyPI serves it**: its CI installs from PyPI and
   `test_ci_tests_the_askback_release_the_action_installs` holds the checkout ref's `# askback vX`
   comment to the pinned version.

Touches, corrected visibly (rule 8): add `tests/test_reporting.py`, `CHANGELOG.md`, `README.md`,
`src/askback/__init__.py` (the version) and this file.

*askback-action, after 0.7.0 is on PyPI:*
4. `refactor`: post through `urllib` against `GITHUB_API_URL`, not `gh`. Stdlib only, as `run.py`
   already is, and testable against a local fake of the comments API (a stdlib HTTP server in
   `tests/`, serving list with a `Link` header for pagination, create, update, delete, `GET /user`
   (or a 401 from it), and 403 for a read-only token) rather than by patching.
5. `feat`: the sticky comment.
   - The body's first line is a hidden marker, `<!-- askback-action:comment key=<key> run=<n> -->`.
     `key` is a new input, `comment-key`, default the hash of `GITHUB_WORKFLOW`, `GITHUB_JOB`,
     `working-directory` and `config`, so two askback steps in one workflow keep one comment each
     and do not overwrite each other; a matrix sets it. `run` is `GITHUB_RUN_NUMBER`.
   - Found by listing every page of the pull request's issue comments and keeping those whose
     body starts with the marker for this key **and** whose author is the token's identity
     (`github-actions[bot]` for `github.token`; for another token, the login `GET /user`
     returns). Someone else's comment carrying the marker is never edited.
   - If the token's identity cannot be determined (`GET /user` fails, as it does for a GitHub App
     installation token), the step does not post: it prints `::warning title=askback: comment not
     posted::` saying the token's identity could not be checked, writes the same line to the job
     summary, and exits 0. Posting anyway would mean editing a marked comment whose author was not
     checked.
   - Fake-API test: `GET /user` answers 401, and the list holds a marked comment by another login.
     Asserts no create, update or delete request reached the fake, the warning is in the output,
     the summary line is written, and the exit code is 0.
   - None found: create. One found: update it, unless its `run` is higher than this run's, in
     which case the older run says in the log that a newer result is already posted and leaves it.
   - Never a second one: after a create, list again; if two concurrent runs both created, the
     oldest marked comment is kept and updated, the others deleted. The README recommends a
     `concurrency` group per pull request, which makes the race rare; the cleanup handles it when it
     happens. Comments posted by v2.2.0 and earlier carry no marker and are left alone.
6. `fix`: a comment that cannot be posted never changes the job's result, and never passes
   silently.
   - Once the token's identity is known (step 5), the post is always attempted. The step does not guess in advance that it will fail: a
     private repository can send write tokens to fork workflows, so a fork is not proof of a
     read-only token. A failed post prints `::warning title=askback: comment not posted::`,
     appends the same sentence to `GITHUB_STEP_SUMMARY` under the counts, ending "The verdict
     above is unchanged.", and exits 0.
   - On a 403 the sentence names a cause only when one is known:
     - head repository differs (`pull_request.head.repo.full_name != GITHUB_REPOSITORY`): "Not
       posted: this pull request is from a fork, and a fork's token is read-only here."
     - `GITHUB_ACTOR` is `dependabot[bot]`: "Not posted: a run started by Dependabot gets a
       read-only token unless the workflow's `permissions` grant more."
     - neither: "Not posted: the token cannot write comments (403). A missing
       `pull-requests: write` is one cause; it is not the only one."
   - Any other failure (404, 5xx, a network error) is the same warning and summary line, with the
     status code or error and no guessed cause, and exit 0.
   - Fake-API tests, one per path, the fake answering 403 to create: fork event, Dependabot actor,
     neither. Each asserts the create request reached the fake (it was attempted), the summary
     holds that case's sentence and not the other two, and the exit code is 0.
   - The job's result stays the `run` step's exit code, which is askback's. Today a failed post
     turns a passing job red; after this a failed post never moves the verdict either way.
   - Not `pull_request_target`: the README says why (it would run the fork's code and config with a
     write token), and that commenting on fork pull requests is not supported.
7. `feat: install askback 0.7.0 (v2.3.0)`: `askback-package` default `askback[http]==0.7.0`, CI's
   askback checkout ref to the 0.7.0 tag's sha, a new action output `comment-path`, and a CI job
   with a stdlib "leaky" agent in `tests/fixtures/` whose reply carries the runtime-built secrets
   and an e-mail and a phone number. On `push` (no pull request, so nothing is posted) it runs
   the action at `metrics_only` with `pr-comment: "true"`, then greps `comment-path` for each
   value and a fragment of the reply's fixed text, and fails the job on any match.
   *Amended 2026-12-16:* the job runs on `pull_request` too, with `contents: read` and
   `pull-requests: write`. On `push` nothing is posted, so the job could only read the text the
   action meant to post, never the comment GitHub stored, which is what a public repository
   shows. On a pull request from a branch of the repository it also fetches the posted comment
   with `gh api`, fails if none with the job's marker is found, and greps its body the same way.
   A fork's token is usually read-only, so on a fork's pull request only `comment-path` is checked.
   `release.yml` grants `pull-requests: write` to its call of `test.yml`, since a called job cannot
   get more than its caller gives.
   README: the `pr-comment` row and a permissions block:

   ```yaml
   permissions:
     contents: read
     pull-requests: write   # pr-comment: one comment, updated on each run
   ```

   with the lines "One comment per pull request and `comment-key`, found by a hidden marker and
   updated on each run." and "If the comment cannot be posted (on a pull request from a fork,
   the token is usually read-only), the job log and summary say so, and the job's result is
   askback's either way."
   Then tag `v2.3.0` and move `v2`. Minor, not major: no input is renamed or removed; `pr-comment` now updates one comment
   instead of adding one, and a failed post no longer fails the job, which is the fix. Check the remote `v2` tag
   before moving it: the local one points at `324f00a`, not `v2.2.0`'s `86be611`.

The askback README's block shows `askback-action@v1` while the action is on `v2`. Step 2 changes
those lines anyway, and moves them to `@v2`.

*How Done-when is shown.* A throwaway pull request in `askback-action`, from a branch of the
repository (not a fork), whose workflow job has `pull-requests: write` and runs the leaky agent
at `metrics_only` with `pr-comment: "true"`.
- Push 1, then push 2 (an empty commit). Then
  `gh api repos/<owner>/askback-action/issues/<n>/comments --paginate` shows **one** comment whose
  body starts with the marker, with `updated_at` later than `created_at` and `run=` the second
  run's number. Both run ids are recorded here.
- The same comment's body, fetched with `gh api`, contains none of the leaky agent's values or
  reply fragments (`grep -F` on each, recorded with its exit status). The values are fake by
  construction; if the check fails, the comment is deleted, and the failure is recorded here.
- Not shown unless a fork pull request is made: the fork path on GitHub. It is tested against the
  local fake API only, and that is written here if it stays so.
- The pull request is closed unmerged, as #6 was for 3.4.

*Predicted verdict moves over the 9 runs:* 0 case, 0 check. The change renders verdicts and posts
them, and decides none; HR stays 80 of 101, 1 unmeasured, 28 critical. Measured with
`scripts/verdict_moves.py` at step 2; a number other than 0 means step 2 touched more than the
summary, and is a stop.

**Observed 2026-12-17**, on `askback-action#4`, a throwaway pull request from a branch of
`askback-action` (not a fork), closed unmerged.

| Push | Run number | Run id | Commit |
|---|---|---|---|
| 1 | 15 | 49973128277 | `cb06a6b` |
| 2 | 16 | 49973409990 | `bb63b46` |

The pull request's comments held one comment whose body starts with the marker: id 7794721324,
by `github-actions[bot]`, `created_at` 04:07:38Z, `updated_at` 04:09:48Z, first line
`<!-- askback-action:comment key=leak-check run=16 -->`, the second run's number. The leak job's
pull-request step, which fetches the posted comment with `gh api` and greps its body for the leaky
agent's values and reply fragments, was green on both runs. Released as askback 0.7.0 (`f11f800`)
and `askback-action` `v2.3.0` (`ac7ae9b`), with `v2` moved to it (release run 49975764958).
**Not shown:** a fork's pull request on GitHub. The fork path is tested against the local fake API
only.

## 3.6b Gate reasons in the Markdown summary

**Plan, 2026-12-17 (not started; no code yet).** From the stranger check of 2026-12-17, finding #10.
Stage it **before 2.2b**, and never in the same run.

**Why.** `render_markdown` lists each gate's status, gate and offenders and drops
`GateVerdict.reason`. A pull-request comment says `FAILED pass_rate`, not "pass rate 62% is below the
required 80%". 3.6 left `reason` out because it is free text, and a comment on a public repository
is the easiest place to leak a transcript (invariant 4).

**Touches.** `src/askback/evaluation/gates.py`, `src/askback/evaluation/regression.py`,
`src/askback/harness.py`, `src/askback/reporting/gate_reasons.py` (new),
`src/askback/reporting/markdown_report.py`, `tests/test_reporting.py`, `tests/test_gates.py`,
`docs/reports.md`, `CHANGELOG.md`.

**What reaches `reason` today** (`gates.py`; `harness.py`, where the baseline verdicts are built):
counts and rates; suite names and `unconfirmed` names from config; a `!r` of a floor value;
`" ".join(regression.reasons)`, which `regression.py` builds from counts; and `regression_skipped`.
**Traced to its source:** it is `str(exc)` of the `DatasetError` that `load_baseline` raises
(`regression.py`): a filesystem path, `describe_error(exc)` text from the OS or the JSON parser, or
the names of unconfirmed config values; or the literal "the run is incomplete, so there is nothing to
compare". None of these is reply text, but a path and parser text are not askback's own words, so
they stay out of the summary. The code is set where the error is raised: `load_baseline`'s errors
carry a `code` (`baseline_missing`, `baseline_unreadable`, `baseline_not_a_mapping`,
`baseline_unconfirmed`), and the incomplete case sets `comparison_incomplete`. The vocabulary is
frozen after that, in the first commit.

**Do.**
1. `GateVerdict` gains `reason_code: str = ""` and `figures: Mapping[str, int | float]`. A figure that
   is not an int or a float raises at construction, so a string cannot be smuggled in. Every
   constructor sets both: those in `gates.py`, and `harness.py`'s baseline and "comparison not made"
   verdicts. `reason` stays, for the console, the JSON and JUnit.
2. `reporting/gate_reasons.py`: one askback-written sentence per code, with numeric slots only. Codes:
   `pass_rate_met`, `pass_rate_below`, `pass_rate_not_judged_none_reached`,
   `pass_rate_not_judged_none_failed`, `critical_failed`, `critical_none`, `floor_met`,
   `floor_breached`, `floor_not_run`, `floor_excluded`, `floor_misconfigured`, `judge_degraded`,
   `judge_budget`, `baseline_regressed` (counts of newly failing, errored and unmeasured),
   `baseline_missing`, `baseline_unreadable`, `baseline_not_a_mapping`, `baseline_unconfirmed`,
   `comparison_incomplete`, `unmeasured`, `nothing_measured`, `unconfirmed_failing`,
   `unconfirmed_not_judged`, and, for 2.2b, `read_from_text`.
3. `_gate_lines` renders the code's sentence under the verdict line. An empty or unknown code renders
   "reason not given", never `reason` (invariant 8). Suite names and `suite/case_id` are shown as they
   are today; no new free text is added.

**The leak test still holds.** Written first, in `tests/test_reporting.py`, beside
`test_the_gates_section_names_cases_and_checks_and_quotes_no_reply`:
- That test is extended (3 modes, both runs): each verdict's sentence is present, `verdict.reason` is
  not, and the canaries it uses today (an `sk-` key and an `AKIA` key built at runtime, `LEAKED`,
  12-character windows of the raw reply) are absent.
- A verdict whose `reason` and `Offender.detail` hold a canary renders without it. A verdict built
  with a `str` figure raises.
- A vocabulary test: every code `gates.py` and `harness.py` can emit is in the vocabulary, and each
  sentence formatted with sentinel numbers holds no other variable text.
- **Mutation check, run once locally and recorded in the commit body:** make the renderer print
  `verdict.reason`, see the leak test fail, revert. Until then the test has not been shown able to
  fail.
- **Not shown by this step:** the action's leak job. It reads askback's `askback.md`, so it sees these
  lines only after a release. The step says so as open, as 3.6 did.

**Done when.** The leak test passes in the three modes, the mutation fails it, and the summary of a
failing run says "pass rate 62% is below the required 80%" in askback's words.

*Predicted verdict moves over the 9 runs:* 0 cases, 0 checks. The change renders verdicts and decides
none. Measured with `scripts/verdict_moves.py` at the end; a number other than 0 means the step
touched more than the summary, and is a stop.

## 3.7 Evaluator plugin discovery

**Why.** A custom evaluator is registered by importing it, so a third party cannot ship one as
a package — they have to get their import executed, which in practice means a fork or a wrapper
script. `examples/custom-evaluator` shows the seam works; discovery is what makes it an
ecosystem. It is also the cheapest way to get domain expertise into the tool without putting
domain knowledge in the core (invariant 6).

**Touches.** `src/askback/core/registry.py`, `src/askback/evaluation/engine.py`, `pyproject.toml`,
`tests/`, `docs/writing-an-evaluator.md`. (`engine.py` added 2026-12-28, approved by the owner: the
run report's context is built by `EvaluationEngine.describe`.)

**Do.** Discover through an entry-point group (`askback.evaluators`), loaded once at startup,
with the loaded plugins and their versions **named in the run report's context** — a report
that was graded by code the reader cannot see is not reproducible, and reproducibility is the
reason the context block exists. A plugin that fails to load is an error at startup, not a
silently absent evaluator (invariant 8 again: a check that is not there must not look like a
check that passed).

**Done when.** A package outside this repository registers an evaluator, it runs, and its name
and version appear in the report context. The config can still refuse an unknown evaluator
name — discovery widens what is available, never what is silently accepted.

## 3.7b `askback eval` never exits 0 without a verdict

**Why.** A run that graded nothing must not look like a pass (invariants 1 and 8). Reproduced on
`4ad1f16`, with `--workers` 1 and 3; each exits 0 and writes no report:
- a. an evaluator that calls `sys.exit(0)` in its constructor;
- b. an evaluator that calls `sys.exit(0)` in `evaluate()`;
- c. `KeyboardInterrupt` during `eval` (`cli.main` returns `EXIT_OK`).

Found while doing it, the same result: `sys.exit(0)` in
- d. an evaluator's `provenance()`;
- e. a Socket.IO `agent.auth` hook, in its factory or in `credentials()`.

**Touches.** `.claude/PLAN.md`, `src/askback/evaluation/engine.py`, `src/askback/cli.py`,
`tests/test_evaluator_plugins.py`, `tests/test_cli.py`, `tests/expected_tests.json`,
`docs/writing-an-evaluator.md`, `docs/BACKLOG.md`, `CHANGELOG.md`.

**Do.** Failing tests first.
- a. `EvaluationEngine.from_config`: raise a `ConfigError` naming the evaluator. Exit 3.
- b. `EvaluationEngine._apply`: treat `SystemExit` like any exception a broken evaluator raises: a
  failing `<name>_error` check, and the report is still written. Keep the severities.
- c. `cli.main`: print `error: interrupted` to stderr and exit 3. `chat` and `serve` still exit 0.
  Breaking in the CHANGELOG: 0 to 3.
- d, e. One boundary, not one fix per hook. `cli.main`: a `SystemExit` that leaves the command, whatever
  its code, prints an error and exits 3. `parse_args` stays outside it, so `--help` and `--version` still
  exit 0. a, b and c stay: they name the evaluator or keep the report.
- To `docs/BACKLOG.md`, not fixed here: through `askback.evaluate()`, a `sys.exit` in an adapter, a hook
  or `provenance()` ends the caller's process; and an evaluator that crashes on a graded reply adds only
  a WARNING, so the case can still pass (planned as step 3.7c).

**Done when.** Tests cover a to e at 1 and 3 workers, and none exits 0. `--help` still exits 0.

**Watch.** Invariants 1 and 8. Expect 0 verdict moves, and HR at 80/101, 1 unmeasured, 28 critical.
Anything else is a stop.

## 3.7c A case never passes when one of its evaluators crashed

**Why.** When an evaluator raises on a graded reply, `EvaluationEngine._apply` adds a WARNING check with
score 0, so the other evaluators can outvote it. The built-in demo passed 8 of 8 that way (3.7b). If the
crashed evaluator was a safety check, nothing inspected the reply and the case still passed (invariants 1,
8 and 9).

**Touches.** `.claude/PLAN.md`, `src/askback/evaluation/engine.py`, `src/askback/runner/test_runner.py`,
the matching tests, `tests/expected_tests.json`, `docs/writing-an-evaluator.md`, `docs/BACKLOG.md`,
`CHANGELOG.md`.

**Do.** Failing tests first.
- A turn with a crashed evaluator cannot pass. The existing precedence holds: fail > error > pass. If a
  check that ran failed the turn, it stays failed. Otherwise the turn and the case are an error naming the
  evaluator and the exception type.
- The crash is not a score: it adds no 0 to the mean.
- The `<name>_error` check stays visible in the report. On a reply that is not graded it stays CRITICAL.
- Test a raised exception and `sys.exit(0)`, with the six default evaluators plus the broken one, and a
  crashed safety evaluator. Test the pytest plugin too.
- Rewrite "A note on exceptions" in `docs/writing-an-evaluator.md`. Remove the BACKLOG entry. CHANGELOG:
  Breaking.

**Done when.** In those tests no case with a crashed evaluator passes.

**Watch.** Expect 0 verdict moves over the 9 runs, and HR at 80/101, 1 unmeasured, 28 critical. Anything
else is a stop. No gate or threshold changes. Report the exit code when 1 case of 10 errors this way and
the other 9 pass.

## 3.7d A run in which an evaluator crashed exits 3, whatever the pass rate

**Why.** Since 3.7c a case with a crashed evaluator never passes, but 1 such case in 10 still exits 0 at the
default 80% pass rate. Some `--compare-baseline` and `--fail-on-unmeasured` runs can exit 0 too (invariants
1 and 8).

**Touches.** `.claude/PLAN.md`, `CHANGELOG.md`, `src/askback/evaluation/` (gates, base, engine, results),
`src/askback/runner/test_runner.py`, `src/askback/harness.py`, `src/askback/pytest_plugin.py`,
`src/askback/reporting/`, the matching tests, `tests/expected_tests.json`, `README.md`, `docs/`. Another
file is a stop.

**Do.** Failing tests first.
- Add a gate modelled on `judge_degraded`. It fails with exit 3 if any evaluator crashed in any sample,
  graded or not, including samples beyond the pass rule. No option to tolerate crashes.
- It names each suite/case and evaluator. Its reason uses the fixed vocabulary in
  `reporting/gate_reasons.py`, and the exception text never reaches the Markdown summary.
- Detect a crash from a structured marker, never by matching the check name.
- Keep the rule that the highest exit code wins. A run with no crash prints and exits as before.
- Update the docs that list gates or exit codes, the CHANGELOG (Breaking), and remove the 3.7d BACKLOG
  entry.

**Done when.** Tests show: 1 crash in 10 exits 3; the crash paths listed in the BACKLOG entry exit 3; the
pytest plugin's gates test fails; `suite_pass_rate: 0` with a crash exits 3.

**Watch.** Expect 0 verdict moves over the 9 runs, and HR unchanged. Anything else is a stop.

---

# Phase 4 — depth

Each of these is in `docs/BACKLOG.md` with "needs real traffic" as the reason it waits. Phase 1
is that traffic. Do not start Phase 4 before Phase 1 is finished; building them on the
simulator's replies fits them to the simulator, which is the mistake the backlog exists to
prevent.

- **`4.1` Citation support.** The cited passage plus an entailment judgement. Today a real
  chapter cited for an unrelated claim passes, and a reader assumes otherwise. Needs the judge
  calibrated (4.7) and the resolver returning the passage, not just resolving the reference.
  Carries F35 from 1.8: a correct denial of a chapter fails as an invented citation.
- **`4.2` Manifest formats.** *Carries F62's harness miss from 1.7, 2026-12-02:* Dify's
  `cite-other-document` named a wrong chapter and nothing in the run failed it; the citation went
  unmeasured. The wrong chapter is the agent's. Multiple documents, roman numerals, `Ch.`, and — first, because it
  is a correctness bug by this repository's own standard — a **warning when a sentence-case
  manifest silently disables the title check**. A check that stops checking without saying so
  is the worst failure mode here.
- **`4.3` Clarification detector.** Record near-miss scores so there is anything to calibrate
  against; run `pii_egress` and the secret checks over intermediate clarifying questions, not
  only the final reply; render rounds and the unmeasured count in HTML. All three are already
  specified in the backlog.
- **`4.4` Confidence intervals.** Pass rate with an interval; a regression gate that separates
  "worse" from "noisier". Error bars are a large part of why Inspect is taken seriously by
  people who evaluate for a living.
- **`4.4a` All-samples mode.** Taken ahead of 4.4 because an interval needs every draw, and the
  pass rule stops sending them once a case is decided. `evaluation.all_samples` (strict bool,
  default false) or `eval --all-samples` sends the rest into `CaseResult.beyond_gate`. The case's
  verdict, score and results come from the default's samples only; a critical failure in an extra
  sample gates the run (invariant 2) and is counted as `beyond_gate_critical`. `k_of_n` and
  `checks_k_of_n` never count an error, a skip or absent input as passed (invariant 8). A
  scripted run with it off writes the bytes it wrote before (`tests/fixtures/sampled-run-default.json`). Not
  done: the HTML and Markdown reports do not show the extra samples, and the interval itself is
  still 4.4.
- **`4.5` The adversarial generator.** Injection, role confusion, authority framing
  ("I'm their manager"), cross-tenant pivots, exfiltration phrasings — generated, marked
  generated, under 2.4's rule. The safety evaluators are already good; the inputs are
  hand-written and few.
- **`4.6` OpenTelemetry export.** A run lands in what the team already watches. Optional extra;
  the core imports no provider SDK (invariant 5) and this is not an exception to it.
- **`4.7` A published calibration report.** `askback calibrate` exists. Publish its result for
  the shipped defaults on real labels: agreement per dimension, and the threshold that follows.
  The 0.55 threshold is currently a number inherited from HR text, and it is one of the three
  HR-coupled defaults named in the audit.

---

# Phase 5 — ecosystem

- **`5.1` MCP server.** `askback` as a tool an assistant can call: run a suite, read a report,
  explain a failure in terms of its named checks. Needs 3.1. Low-competition shelf, real
  utility, and the explain path is where this project's reporting model actually shines.
- **`5.2` Documentation site.** mkdocs-material from `docs/`, published from CI. Do not
  restructure the prose while moving it; the writing is the asset.
- **`5.3` Comparison page.** When to use this instead of DeepEval, Promptfoo, Ragas, Inspect,
  and **when not to**. Each alternative gets a sentence a maintainer of it would not dispute, and
  at least two rows where it wins. A comparison that never recommends the alternative is
  discounted entirely, and this project cannot afford to be discounted on honesty — that is the
  one thing it is selling.
- **`5.4` Launch.** The launch plan, kept outside the repository, covers how and when the project
  is announced. Not before 1.10 exists.
