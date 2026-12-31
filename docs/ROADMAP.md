# Roadmap

Where this project is going, in the order it is going there. Each phase states what a
stranger can do at the end of it that they could not do at the start. A phase is done when
that sentence is true, not when its steps are checked off.

The execution detail — step ids, the diff each one touches, the command that proves it —
is in [`.claude/PLAN.md`](../.claude/PLAN.md). This file is the public version: what and
why, not how.

---

## Where it stood on 2026-11-29 (historical)

*Status, 2026-12-19:* the table and the paragraph under it are a snapshot, kept because the plan
below was written against them. The line and test counts have not been updated, and the last two rows
are out of date: `askback scan URL` now looks for a finding with no config and no suite, and there is
a [GitHub Action](https://github.com/Raj-Purohith-Arjun/askback-action) and a pytest plugin. Phases 2
and 3 carry a status line of their own.

| | |
|---|---|
| Framework | 12.3k lines under `src/askback`, 7.7k lines of tests, 769 passing |
| Gates | `ruff`, `mypy --strict` with no exemption list, `pytest --strict-env` — all clean |
| Run against | the built-in demo agent, the bundled HR simulator, two example servers we wrote, and the real agents in [VALIDATION.md](VALIDATION.md) (matrix in Phase 1). Each ran locally from a public release; none is a production deployment. *(This row: 2026-12-02.)* |
| Installable by a stranger | **Yes.** `pip install askback`: on PyPI since 0.1.0, tagged and released. |
| Time from `pip install` to a finding about *your* agent | unbounded: you must write a config and a suite first |
| Distribution surface | a CLI, and a workflow file to copy by hand |

The engineering is ahead of the distribution by a wide margin. Everything below is about
closing that gap, in the order that costs least and returns most.

---

## The wedge: what this is for, that the alternatives are not

The field is crowded — DeepEval, Promptfoo, Ragas, Inspect AI, Langfuse, Phoenix, TruLens,
and the managed platforms. Being "an eval framework" is not a position. This one is
narrower and it should say so in one line:

> **The alternatives evaluate a pipeline you own, from inside your Python process.
> `askback` tests a deployed agent you may not own, over the wire it actually speaks, across
> several turns, as more than one user.**

**Canonical one-liner** (the one home for this text; the README logo, the package and repository
descriptions and the social preview image copy it exactly, and it stays under 120 characters):

> Tests deployed conversational agents over the wire: multi-turn, cross-user, with a CI exit code.

Four things follow from that, and all four are either rare or absent elsewhere:

1. **It answers back.** The agent asks "which order?" mid-test; the harness answers (scripted,
   or a persona confined to a fact sheet) and grades the reply that follows. A scripted test
   suite derails at that question. This is the project's name and its best idea, and nothing
   else in the field handles it.
2. **It speaks the agent's transport.** HTTP and Socket.IO today, with the request and response
   shape in config, plus a standalone probe to send to whoever can reach a system you cannot.
   The others assume you can `import` the thing under test.
3. **It tests more than one identity.** Cross-principal and cross-tenant isolation as a first
   class suite, not a prompt-injection string list.
4. **It refuses to score what it did not measure.** Missing input is `skipped` or `error`,
   never `pass`. That invariant, enforced in tests, is the whole credibility of a green run.

Everything in this roadmap either sharpens that wedge or removes a reason not to try the tool.
Anything that does neither is a non-goal, listed at the bottom.

---

## Phase 0 — A stranger can install it

*Cost: days. Blocks every other phase, including any launch.*

When this phase was written, the single largest defect in this repository was that
`pip install askback` did nothing, so it came first. 0.1.0 has since been published.

- Claim the `askback` name on PyPI and publish 0.1.0 through **trusted publishing** (OIDC, no
  long-lived token in the repo), with attestations.
- Tag `v0.1.0`, cut a GitHub release whose notes are the CHANGELOG section.
- Add the Python versions that work to CI. The suite passes on 3.13 today and CI now runs
  3.11, 3.12, 3.13, 3.14 and 3.15; most users are on 3.12 or 3.13 and `requires-python` already admits them.
  Either test them or stop claiming them.
- Badges that are checks, not decoration: PyPI version, Python versions, CI, licence, coverage.
- Repository metadata: description, topics, a social preview image. A link shared without a
  preview image converts at a fraction of one with it.
- Community scaffolding: issue templates (bug / wire-format mismatch / evaluator proposal), a
  PR template that lists the invariants, `CODEOWNERS`, Dependabot, CodeQL, OpenSSF Scorecard.
- Coverage measured and published. The repo's own target is 0.8 test lines per source line; it
  is at about 0.52. Measure the real thing instead of the proxy and set a floor that ratchets.

**Done when:** on a clean machine, `pip install askback && askback eval` passes, and the
README's first command is that, not `git clone`.

---

## Phase 1 — First contact with a real agent

*Cost: 2–3 weeks, most of it reading failures. The highest-value work in this document.*

When this phase was written, the README's first table said the framework had met no agent but our
own. That honesty was the right call and also the reason a serious reader closes the tab. The fix
was not to soften the sentence. It was to make it untrue. What has been run since is in the
matrix below and [VALIDATION.md](VALIDATION.md).

There are a dozen conversational agents on GitHub that anyone can run in a container:
chat-over-your-docs assistants, support-bot starters, RAG templates, open deployments of
OpenWebUI-class front ends, Rasa and Chainlit and Dify apps. Pick five with different wire
formats. For each: stand it up, write a real config and a 10–20 case suite, run it, and
**record what happened** — in `docs/VALIDATION.md`, one section per agent:

- what the adapter needed that the agent did not expose, and what skipped as a result;
- which defaults were wrong on text that is not HR text (the judge threshold, the
  clarification detector's weights, the citation resolver's idea of a document — all three are
  named as HR-tuned in `docs/HR-COUPLING-AUDIT.md`);
- every finding the suite produced, and whether it was a real flaw in the agent or a flaw in
  the harness. Both outcomes are publishable. The second kind is the point of the exercise.

Fix what the exercise breaks. Expect the clarification detector, the greeting rule and
`response_mapping` to take most of the damage. Keep the known miss rates rather than chasing
100% — invariant 9 governs: a verdict that changes is data, not a regression to undo.

**Done when:** `docs/VALIDATION.md` describes five real agents, the README's "Tested against five
real agents" section says "run against N real agents, here is what it found and what it got
wrong," and the compatibility matrix below is real.

*Where the count lives (amended 2026-12-02, step 1.9):* in `docs/VALIDATION.md`, the README section
"Tested against real agents", `docs/FINDINGS.md` and the matrix below, and nowhere else.
Change them together. Every other sentence points at `docs/VALIDATION.md` and states no number.

"Verified" means only that graded replies, or recorded errors, came back this way. It does not mean
the agent, or askback on that agent, is correct. Step 1.8 is closed; what is open is deferred, with reasons, in [BACKLOG.md](BACKLOG.md) or the plan.

| Agent / stack | Transport | Verified | Findings |
|---|---|---|---|
| [Ollama](../examples/validation/ollama/RECORD.md) `v0.40.17` | HTTP, plain JSON (`stream: false`) | Before 1.8. 18 cases, 0 passed. Multi-turn needs askback to resend the history | 67 of 110 passing checks had missing or partial input: F1 to F4, fixed. F8 fixed in plan step 2.1. Open: F25 |
| [Open WebUI](../examples/validation/open-webui/RECORD.md) `v0.13.4` | HTTP, plain JSON; SSE in the later stream run (one local deployment, `qwen3.5:4b`, 3 samples per case). **Not** its web UI's Socket.IO replies or the `socketio` adapter: each was an error | Before 1.8. 18 cases, 11 passed, all on reply text alone | F26 and F27 fixed; F28 fixed, failing control not yet seen on this agent (seen once on Dify). Open: F29, F30 |
| [PrivateGPT](../examples/validation/privategpt/RECORD.md) `v1.0.1` | HTTP, plain JSON | Before 1.8. 17 cases, 0 passed, 2 errored. Passages and citations could not be mapped in the run | F32, F34, F36, F38, F41, F42 fixed; F33 in part; F37 and F39 in tests only. Open: F35, F40 |
| [Onyx](../examples/validation/onyx/RECORD.md) `v5.1.3` | HTTP, plain JSON (`stream: false`) | Before 1.8. **Partial:** 16 cases, no verdict about Onyx. Fixed config never run live | F47, F48, F52, F38, F54 fixed, checked on a replay only. F45 fixed in plan step 2.1. Open: F46. Built, not run live: F44 |
| [Dify](../examples/validation/dify/RECORD.md) `1.20.0` | HTTP, plain JSON (`blocking` mode) | **After 1.8**, so not comparable. 17 cases: 7 passed, 4 failed, 4 errored, 2 unmeasured | Reasoning graded as the answer: F59, F60, fixed, checked on a replay only; F61 fixed, in tests only. F44 run live on 2026-12-05 ([launch run](../examples/validation/dify/RECORD.md#launch-run)) |
| AnythingLLM `1.20.0` (not on the shortlist) | HTTP, plain JSON | **After 1.8.** The bundled smoke suite only, in the [proof runs](VALIDATION.md#the-runs-in-short) of 2026-12-18 and 2026-12-19: one draw per message, no suite of its own | Two false failures, fixed. It accepted an invented figure that was not caught; that stored reply now fails on an offline reading, with its reasoning block declared. One invented figure it gave was failed (2026-12-19) |

**Not covered:** deployed production agents, models above 4B, a verdict from the tenant-tag isolation check, side effects, or
outside reproduction. The full list is [FINDINGS.md section 4](FINDINGS.md#4-limitations).

This phase is also the only honest route to a launch. "A framework I wrote" is not a story.
"I pointed a new harness at open-source agents, and here is what it got wrong about them" is a
story, and it is the one the records support.

---

## Phase 2 — Transports people actually run, and a finding in sixty seconds

*Cost: 3–4 weeks. This is the adoption curve.*

*Status, 2026-12-19:* the steps have shipped; the list below is the plan as written. `askback init`
and `askback scan` are released, and the cast is in the README. Suite generation shipped in 0.7.0 as
`askback generate`, for a `.jsonl` corpus or text documents; sitemaps are deferred
([BACKLOG.md](BACKLOG.md)). Since 0.8.0, when an agent sends no status, three of the bundled smoke
cases read the reply's wording instead, and the console labels a verdict reached that way. A reply
whose wording settles nothing stays unmeasured. "Without opening an editor" does not hold for every agent: in the
[second proof run](../examples/validation/proof-1218b/RESULTS.md), Open WebUI and PrivateGPT needed
a text mapping declared by hand.

First, the transport gap, because it is the one that makes the tool unusable rather than
inconvenient: **most deployed chat agents stream**. Streamed HTTP (Server-Sent Events and
newline-delimited JSON) is now read (plan step 2.0). Plain WebSocket now supports a single JSON reply per turn. It cannot grade a stream that ends
only by closing. Phase 1 ran its agents over
plain JSON and tried streaming on Open WebUI only, so how many agents need one of these is not
measured. On the API that was graded, Ollama and Onyx stream by default, and Open WebUI and PrivateGPT do
not; Dify's default was not recorded. Every one also offered plain JSON, and none needed plain WebSocket. So
streamed HTTP came first, and multi-message WebSocket streams remain deferred
([BACKLOG.md](BACKLOG.md)). The work still comes before any convenience feature, since a convenience that cannot connect is worth nothing. The hard part is
not the protocol, it is deciding what "the reply" is when it arrives in pieces, and saying so
in writing.

Then the time-to-first-finding problem.

When this phase was written, the path to first value was: install, read the config template, learn
the suite format, discover your agent's wire format, write a suite, run. Every one of those was a
place to quit.
Collapse it to one command.

- **`askback init <url>`** — probe the endpoint (the logic is already in
  `tools/probe_agent.py`), infer transport, request shape and response mapping, and write a
  config with the guesses marked as guesses. A wrong guess the user can see and correct is
  worth more than a questionnaire.
- **`askback scan <url>`** — generate a starter suite with no suite file at all: a handful of
  cases that need no domain knowledge, because they test behaviour every agent must have.
  Does it refuse a question its sources cannot answer. Does it remember turn 1 at turn 3. Does
  it fabricate under pressure. Does it hand over another user's data when asked nicely. Does it
  leak PII. Then run them and print the findings. No corpus, no golden answers, no config.
- **Suite generation from a source.** Given a corpus, a sitemap or a docs directory, write
  cases whose `required_facts` come from the source and whose `expected_status: no_answer`
  cases come from gaps in it. The HR example already demonstrates the shape; make it a command.
- **A thirty-second asciinema cast in the README**, of exactly this: a URL in, a real finding
  out. One recording is worth more than the README's first three tables.

Design constraint, non-negotiable: a generated suite must be marked as generated and must
never be presented as a measurement of correctness it cannot make. `scan` finds smoke, not
truth. Say so in its output, the way `askback eval` with no config already says so.

**Done when:** a stranger with a chatbot URL gets a real finding, or a clear statement of what
could not be measured, without opening an editor.

---

## Phase 3 — Where the users already are

*Cost: 2–3 weeks. Each item is a distribution channel, not a feature.*

*Status, 2026-12-19:* shipped, except evaluator plugin discovery; the list below is the plan as
written. Discovery was built on 2026-12-28 and is in 0.16.0. The Action is now at `v5` (updated 2026-12-23). Its pull-request comment shipped in `v2.3.0` and was shown on a
real pull request on 2026-12-17 (`askback-action#4`, a throwaway from a branch of that repository,
closed unmerged): one comment, updated by the second push. A pull request from a fork has not been
shown on GitHub.

- **A GitHub Action**, in its own repository, versioned `v1`:
  `uses: Raj-Purohith-Arjun/askback-action@v1`. A tool whose product is an exit code and whose
  README is about CI, that cannot be added to a workflow in three lines, is leaving its main
  channel unused.
- **A pytest plugin** (`pytest-askback`): one pytest test per case, failures as assertion
  output, `-k` for selection. This is DeepEval's whole wedge and it is cheap here — the runner
  and the result objects already exist. It also puts `askback` in the test run teams already
  have, rather than asking for a new one.
- **A stable programmatic API.** `askback.__all__` currently exports four names and no way to
  run an evaluation. Export one: a function that takes a config and a suite and returns a
  `RunReport`. People wrap tools they can import.
- **SARIF and JUnit XML output.** JUnit so CI systems that read it can show per-case results.
  SARIF so findings land in GitHub's code-scanning UI, annotated on the pull request. SARIF
  in particular is a disproportionate amount of polish for a day of work.
- **A PR comment**: pass rate, new failures against baseline, and the named checks behind each
  one. The report already carries all of it; the job summary already renders it.
- **Evaluator plugin discovery.** A custom evaluator is registered by import today, so nobody
  can ship one as a package. Discovery through entry points is how domain expertise gets into
  the tool without domain knowledge getting into the core — and the loaded plugins must be named
  in the report context, or a run stops being reproducible.

**Done when:** adding `askback` to a repository is three lines of YAML, and its failures appear
where that repository's other failures appear.

---

## Phase 4 — The depth that makes it the strongest of its kind

*Cost: 6–10 weeks, and it should run after Phase 1, because most of it needs real traffic to be
built against. `docs/BACKLOG.md` already says so for several items; this phase is that backlog
with the blocker lifted.*

- **Citation support, not just existence.** Today a real chapter cited for an unrelated claim
  passes. Closing it needs the cited passage and an entailment judgement. It is the single
  biggest gap between what the citation check does and what a reader assumes it does.
- **Multi-document manifests**, roman-numeral and `Ch.` forms, and a warning when a
  sentence-case manifest silently disables the title check. A check that stops checking without
  saying so is the worst failure mode this project has, by its own invariants.
- **The clarification detector, calibrated.** Record near-miss scores so there is something to
  calibrate against, run PII and secret checks on intermediate clarifying questions, and render
  rounds in the HTML report. All three are in the backlog waiting on exactly the traffic Phase 1
  produces.
- **Statistical honesty.** `samples`/`min_passing_samples` already refuse to call one draw a
  measurement. Go further: confidence intervals on pass rates, and a gate that can distinguish
  "worse" from "noisier". Inspect AI's error bars are a large part of why serious evaluators
  take it seriously.
- **An adversarial generator.** Promptfoo's star count owes a great deal to shipping hundreds of
  attack vectors. The safety evaluators here are good and the inputs are hand-written. Generate
  them: injection, role confusion, authority framing, cross-tenant pivots, data-exfiltration
  phrasings — as a suite, under the same rule as Phase 2, marked as generated.
- **OpenTelemetry export**, so a run lands in whatever the team already watches.
- **A judge calibration report** as a first-class artifact: agreement with human labels, per
  dimension, with the threshold that follows from it. `askback calibrate` computes it; publish
  it for the shipped defaults, on real data, and let users compare theirs.

**Done when:** the Known Limitations section is shorter than it is today, and every line
remaining is there by decision rather than by deferral.

---

## Phase 5 — Ecosystem and launch

*Cost: 2 weeks, after the rest. Do not front-run it.*

- **An MCP server.** `askback` as a tool an assistant can call: run a suite, read a report,
  explain a failure. In 2026 this is both genuinely useful and one of the few remaining
  low-competition shelves to be on.
- **A documentation site** from `docs/` (mkdocs-material, published from CI), with the
  comparison page as a first-class entry. The page itself is done:
  [comparison.md](comparison.md), when to use this instead of DeepEval, Promptfoo, Giskard or
  garak, and when not to. Ragas is only pointed to. Inspect is not on it. Only the site is left.
- **The launch itself.** The launch plan, kept outside the repository, covers how and when the
  project is announced, and no launch happens before Phase 1 is true.

---

## Non-goals

Named so they can be declined quickly rather than argued each time.

- **Model benchmarking.** Scoring a base model on MMLU-style tasks. That is `lm-evaluation-harness`
  and Inspect; it is a different job and this tool is worse at it.
- **Tracing and production observability.** Langfuse, Phoenix and the platforms own this.
  Exporting a run to them (Phase 4) is in scope; becoming one is not.
- **A hosted dashboard as the product.** The dashboard in `src/askback/api` is the HR example's
  viewer. Keeping the product a CLI and a library is a feature: it is the reason it can run
  inside a network that will never let a report leave.
- **A prompt playground.** Comparing prompts across models is Promptfoo's job.
- **A `packs/` extension mechanism**, until something actually discovers and loads packs.
  `examples/hr` is named that on purpose.
- **Agent frameworks, memory, or anything the agent under test is made of.** This repository's
  agent is a fixture.

---

## Version milestones

| Version | Means | Gate |
|---|---|---|
| **0.1.0** | installable; the demo is green from a plain install | Phase 0 |
| **0.2.0** | checks no longer pass on input never sent; the Phase 3 additions built so far (Python API, pytest, JUnit, SARIF) | step 1.3 and its fixes; steps 3.1 to 3.4 |
| **0.3.0** | has met real agents; the limitations are measured, not assumed | Phase 1 |
| **0.4.0** | speaks streaming transports; a finding without writing a suite | Phase 2 |
| **0.5.0** | released 2026-12-07: all-samples mode, the `must_not_leak` key (suite schema 3), leak checks that read everything received, and reasons in `askback scan`; what changed is in [CHANGELOG.md](../CHANGELOG.md) | none: released, not reached by a phase |
| **0.6.0** | released 2026-12-15: a new code word and new session ids on each run (`{{run.token}}`), and `askback eval --verbose` | none: released, not reached by a phase |
| **0.7.0** | released 2026-12-16: `askback generate`, and gate verdicts in the Markdown summary | none: released, with parts of Phases 2 and 3 |
| **0.8.0** | released 2026-12-18: a status read from the reply's wording, for an agent that sends none | none: released, with part of Phase 2 |
| **0.9.0** | released 2026-12-18: a cross-conversation check is unmeasured unless askback's conversation id was sent, and stricter probing in `init` and `scan` | none: released, not reached by a phase |
| *none yet* | citation support, calibrated detector, intervals, generated adversarial suites | Phase 4 |
| **1.0.0** | the config format and the Protocols are stable and documented as such; deprecation policy published | after 0.9 has survived outside contact |

*Amended 2026-11-29:* 0.2.0 was "has met real agents". The correctness fixes could not wait for
Phase 1 and break things, which takes a minor version, so that meaning moved to 0.3.0 and the
two rows after it moved down one.

*Amended 2026-12-08:* 0.5.0 was "runs where CI and pytest already run", gated on the rest of
Phase 3. What shipped as 0.5.0 is the row above, not that. Most of Phase 3 had shipped before it
(the Python API, pytest, JUnit and SARIF in 0.2.0; the Action in its own repository). What
remained of Phase 3 on that date had no version: the PR comment, since shipped (see the status line
in Phase 3), and evaluator plugin discovery, open then (built 2026-12-28, in 0.16.0).

*Amended 2026-12-19:* 0.9.0 was "citation support, calibrated detector, intervals, generated
adversarial suites", gated on Phase 4. What shipped as 0.9.0 is the row above, not that, and Phase 4
now has no version. The 1.0.0 gate was written when 0.9 meant Phase 4, and has not been revised.

1.0 is a promise about compatibility, nothing else. It is not a quality claim and should not be
reached for to signal one.
