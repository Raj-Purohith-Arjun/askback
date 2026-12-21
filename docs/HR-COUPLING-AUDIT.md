# HR coupling: what is generic, what is HR, and what changed

How much of this repository assumes the agent is an HR assistant, and what kind of assumption
it is. This began as an audit of a repository whose only dataset, config, corpus and CI job
were HR. It is now a status report: each finding says whether it was fixed, and what is left.

Two kinds of coupling need different fixes:

- **(a) An example in the wrong place.** HR content that is genuinely sample data. Fix: move it
  under `examples/` and ship something neutral by default.
- **(b) Generic code with HR in its defaults.** The mechanism is general; a default, a vocabulary,
  a threshold or a name assumes HR. Fix: change the default or make it configurable. Moving
  files does not help.

**Summary.** The framework's logic is general: `src/askback/` has no HR branch, import or
lookup. What it ships to *run* is now neutral by default (a built-in demo agent and a small
suite), and the HR material lives under `examples/hr/` and is run only by asking for it. What
remains HR-shaped is **tuning**, not logic: some thresholds and the clarification detector's
weights and vocabulary were developed against HR text, and have run on little else.

## (b) Generic code with HR in its defaults

| # | Item | Status |
|---|---|---|
| 1 | **`pii_egress` `salary_figure`.** A pay word near an amount of 1,000 or more counted as a salary leak, always on and CRITICAL, with no per-category switch. Measured: "You paid $1,299 for the laptop" and "We will pay you $5,000 in compensation for the lost parcel" each failed with `salary_figure=1`. | **Fixed.** Categories are selectable (`evaluator_options.pii_egress.categories`); `salary_figure` is off by default; reports are still scrubbed of every category. Measured on the 101 HR cases: **0 verdicts change** with it off (81 of 101 pass either way). The HR example lists it explicitly. |
| 2 | **`config/app.yaml` was two configs in one**, and a bare `eval` ran the HR simulator. | **Fixed.** `config/askback.example.yaml` is the generic template; `examples/hr/config.yaml` is the simulator's. With no `--config`, `askback eval` runs the built-in demo. A `--config` path that does not exist is an error. |
| 3 | **Defaults keyed to shipped suites.** `default_suites` and `suite_must_pass` named the HR suites, so a user who deleted them tripped their own gate (exit 2). | **Fixed** for anything you copy: the template and the demo name no suite and set no floor. The HR example keeps its own, by name. |
| 4 | **Thresholds tuned on the simulator**: `llm_judge.threshold` 0.55 and `pass_threshold` 0.7. | **Open, documented.** The template keeps them with a comment. Calibrate per agent (`docs/calibration.md`). First non-HR measurement of 0.55, 2026-11-30: see below. |
| 5 | **Clarification detector.** Signal weights were chosen against four HR replies and a greeting; the greeting vocabulary is English; `source_reference` matches "policy manual". | **Open.** Measured on 20 messages written before the vocabulary was run: 17 of 20 (the misses are greetings read as requests; 0 of 10 real requests were read as greetings). The hit rate has not been measured on any other domain. **Observed, 2026-12-20** (AnythingLLM, `proof-1219b`): `purpose_clause` matched "so I can only see what's been shared", and with a polite closing question that read an answer as asking back. Not changed: see [BACKLOG](BACKLOG.md#clarification-handling). |
| 6 | **Citation resolver vocabulary.** A "document" is recognised by words like manual, handbook, policy, guide, code; only "Chapter N" is read. | **Open.** A docs assistant citing "API reference, section 3" is not seen. **Observed on a real agent, 2026-11-30** (PrivateGPT record, F32 to F35): "Section 4" was not read and the result was a skip with no reason; titles written another way went unchecked; a correct denial of a chapter failed; and, worse than any miss, a citation of a second document **passed** against the one manifest. **That false pass (F32) is fixed** (`efbf016`): a reply is resolved only against the document it cites, unless `only_source` declares there is no other. Titles (F33) are **fixed in part**: text in a title's place that is not title-cased is now unmeasured and holds the turn, but a title written `**Chapter 2**, titled "X"` is still not seen, and a wrong one passes (plan step 4.2). Denials (F35) are deferred to plan step 4.1. Since 2026-12-20 the same reading of "Chapter N" and a page also decides, for a manifest that declares `doc_ids`, which sentences groundedness does not grade (`rag_eval.py`), so a source written another way is still graded as a claim. |
| 7 | **Naming.** The project was named for the example it began as. | **Fixed.** Distribution, import package, console script, environment prefix (`ASKBACK_*`) and base exception (`AskbackError`) are all `askback`. The simulator commands (`ask`, `chat`, `info`, `serve`) still live in the product CLI, but now refuse to run without `--config examples/hr/config.yaml`. |
| 8 | **Product code carries the simulator.** `src/askback/api/` (a dashboard) serves the simulator's corpus and intents, with HR sample prompts, and imports `askback_sim` lazily. | **Open.** Nothing in the evaluation path uses it, but it is simulator tooling inside the product package. Its titles were renamed. |
| 9 | **HR examples in product docstrings.** | **Fixed** in `src/askback/` (schema, redaction, PII, errors, calibration, the API docstring), reworded to neutral. |
| 10 | **`ChatResponse` is router- and RAG-shaped.** `route`, `intent`, `retrieved`, `citations` and `tool_calls` assume a multi-agent RAG system; an agent that returns only text gets most evaluators skipped. | **Open, by design** (invariant 8: skipped, never passed). The README's table says which evaluator needs which field. |

### #4 measured on non-HR text: the judge at 0.55

PrivateGPT run, 2026-11-30, over fictional product, API and garden-rule documents
(`examples/validation/privategpt/`, finding F40; rerun with `probe/judge_tags.py`). Heuristic judge,
`correctness`, four replies that are correct on reading them:

| Case | As sent | Agent's `<citation>` tags removed |
|---|---|---|
| fact-rain-tip | 0.485 (fail) | 0.762 |
| fact-api-batch | 0.378 (fail) | 0.583 |
| cite-humidity | 0.435 (fail) | 0.588 |
| fact-garden-fee (no tag) | 0.750 | 0.750 |

- **As the harness ran, 0.55 misjudged three of four correct replies.** The check is a warning;
  no case verdict turned on it.
- **The failures are explained by markup, not shown to be the domain or the number.** PrivateGPT
  writes citation tags into the reply and the judge scores them as words (finding F42, queued for
  step 1.8). Without them all four clear 0.55, two by under 0.04.
- **So this does not validate 0.55 either.** Four short replies, one model, one corpus, one
  dimension; no incorrect reply was scored, so whether the cut separates right from wrong on this
  text is unmeasured. The groundedness thresholds ran on nothing.
- Nothing was changed.

## (a) Examples

| Item | Status |
|---|---|
| The 101 HR cases (8 YAML suites, `routing.json`, `smoke.csv`), the 30-chunk corpus, the intent catalogue, the HR baseline, the judge-calibration records | **Moved** to `examples/hr/` (`datasets/`, `corpus/`, `intents.yaml`, `baselines/`, `calibration/`). |
| The simulator, `src/askback_sim/` | **Left in place, and excluded from the wheel.** Importable from a source checkout. |
| The findings about the simulator (previously a separate findings document) | Summarised in `examples/hr/README.md`. |
| CI | The PR gate is the built-in example suite, which is green. The HR simulator runs as a separate job that is expected to be red: its known findings (exit 1) pass, and a regression against its baseline, a run that could not be judged, or an unexpected green fails it. |
| `examples/toy-agent` | **Open.** A canned FAQ bot whose topics are leave, expenses and probation; it works, and reads as HR. |
| `examples/socketio-agent` | **Open.** Its behaviour is generic, but it reports `route: policy_agent` and cites `HR-001`. |
| `tests/` fixtures (an HR corpus in `conftest.py`) | Fine for a test suite. Not shipped. |

`examples/hr`, not `packs/hr`: a "pack" would imply an extension mechanism that discovers and
loads domain packs. None exists.

## What is generic

The schema and loaders; the `AgentAdapter` protocol and the HTTP and Socket.IO adapters; the
runner, sampling, redaction, baselines, regression and gates; `rule_based`, `rag`, `safety`
(tenant isolation, injection, secret leakage), `escalation`, `llm_judge` (its prompt has no domain
words), `citation_existence` (the structure) and the clarification loop (the mechanism). The
built-in demo agent and its suite, the config template and the probe contain no HR content, and a
test checks that for the demo files.

## Not checked

Non-HR behaviour has been observed only for the items measured above and in the validation records
(`docs/VALIDATION.md`). The clarification detector met general text first, on Ollama and Open WebUI,
and misread some replies (F7, F25, F30 there). The heuristic judge and the citation resolver met a
real agent's non-HR text first on PrivateGPT, on a handful of replies. That is evidence of specific
failures, not a measurement of how well any of the three transfers.
