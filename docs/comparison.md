# How askback compares

Promptfoo, DeepEval, Giskard and garak are open-source tools that overlap with askback. This page
says what each one does, which jobs it is the better choice for, and what askback adds. What it says
about another tool was read from that project's own README or documentation on 2026-12-18, and is
linked. For askback, the measured results link to their records in this repository, and most other
statements to its documentation. The table of jobs and the four descriptions compare documented
features, not results. The one side-by-side measurement, with Promptfoo on a test bot, is
[below](#measured-against-promptfoo-on-a-test-bot).

## Which tool for which job

| Job | Use | Why |
|---|---|---|
| Find security and safety failures in a deployed app | **Promptfoo** or **garak** | Both send attacks they ship or generate. askback [has no adversarial generator](ROADMAP.md) |
| Attack over several turns, adapting to each reply | **Promptfoo** | Its [multi-turn strategies](https://www.promptfoo.dev/docs/red-team/strategies/multi-turn/) include Crescendo, GOAT and Hydra, which backtracks when it is refused |
| Run a large set of known probes against a model or a REST endpoint | **garak** | [More than 190 probes](https://github.com/NVIDIA/garak), tagged by risk, including the OWASP LLM Top 10 |
| Test a chatbot with simulated users | **DeepEval** | Its [conversation simulator](https://www.deepeval.com/docs/conversation-simulator) has a model play the user and write each next message |
| Score quality: relevancy, faithfulness, role adherence, task completion | **DeepEval** | [50+ ready-to-use metrics](https://www.deepeval.com/docs/metrics-introduction). askback's [list of checks](evaluators.md#what-the-evaluators-are) is much shorter |
| Scan an agent from Python, starting from a description of it | **Giskard** | [`vulnerability_scan`](https://github.com/Giskard-AI/giskard-oss) generates adversarial suites from a plain-language description |
| Generate RAG tests from a knowledge base | **Giskard** | `quality_scan` with a `KnowledgeBase`, the [successor of RAGET](https://github.com/Giskard-AI/giskard-oss). askback's [`generate`](first-suite.md#drafting-a-suite-from-your-documents) only drafts cases, and a person must review them before they load |
| Compare models side by side | **Promptfoo** | Its [README](https://github.com/promptfoo/promptfoo) lists this; askback [leaves that job to it](ROADMAP.md#non-goals) |
| Re-run fixed conversations in CI, and see which checks were measured | **askback** | [What askback adds](#what-askback-adds), below |

For retrieval metrics alone, such as context precision and recall, see also
[Ragas](https://docs.ragas.io/), which this page does not compare.

## The four tools

**[Promptfoo](https://github.com/promptfoo/promptfoo)** is a command-line tool and library for
evaluating and red-teaming LLM apps. It is MIT licensed, and its README says it is now part of
OpenAI and remains open source. It tests deployed apps through its
[HTTP provider](https://www.promptfoo.dev/docs/providers/http/), which can read a session id from a
response and send it on later turns. Its documentation counts
[157 red-team plugins](https://www.promptfoo.dev/docs/red-team/plugins/), among them broken
object-level authorization, cross-session leaks, RAG poisoning and custom policies. A configurable
model provider generates and grades attacks. By default a
[remote service](https://www.promptfoo.dev/docs/red-team/configuration/) generates the adversarial
inputs; that can be turned off, though some plugins need it. Outside red-teaming it has many
[deterministic assertions](https://www.promptfoo.dev/docs/configuration/expected-outputs/) that need
no model, and it [gates CI](https://www.promptfoo.dev/docs/usage/command-line/) too: exit `100` for
failed tests and `1` for any other error.

**[DeepEval](https://github.com/confident-ai/deepeval)** is a Python evaluation framework, Apache 2.0
licensed, that works [with pytest](https://www.deepeval.com/docs/evaluation-unit-testing-in-ci-cd). Its
conversation simulator reaches a text chatbot through a callback you write. Its documentation says
[almost all](https://www.deepeval.com/docs/metrics-introduction) of its predefined metrics use a
model as the judge, which lets them score qualities that a text rule cannot.

**[Giskard](https://github.com/Giskard-AI/giskard-oss)** is a Python library, Apache 2.0 licensed. Version
3 is a rewrite for multi-turn testing of agents. The system under test is a Python callable. Its checks
range from string matching and regular expressions, which need no model, to model-judged ones such
as `Groundedness`. Its scan generators need a model provider.

**[garak](https://github.com/NVIDIA/garak)** is NVIDIA's command-line vulnerability scanner, Apache 2.0
licensed. It covers jailbreaks, prompt injection, data leakage, misinformation and more, with static,
dynamic and adaptive probes. It reaches bare models and full applications, including
[any REST endpoint](https://reference.garak.ai/en/latest/garak.generators.rest.html) described in a
short file. Detectors check each response, and the output gives a failure rate when a probe gets through.

## What askback adds

Some of these exist elsewhere in another form. They are what askback is built around, not a claim
that no other tool has them.

| | What askback does | Where it is recorded |
|---|---|---|
| **Unmeasured is not a pass** | A check whose input did not arrive (no status, no retrieved passages, no tool calls) is meant to be reported as unmeasured or as an error, and the run counts such checks. An earlier version broke this rule: on the first real system tested, 67 of 110 passing checks rested on input that was missing or partial | [What each check needs](evaluators.md#what-your-agent-has-to-expose), [FINDINGS, section 1](FINDINGS.md#1-the-surprise-67-of-110-passing-checks-rested-on-input-the-agent-never-sent-or-sent-only-in-part) |
| **The default checks need no model** | They are rules and a lexical heuristic, run locally, with no model and no API key. The same reply gets the same verdict; your agent's replies can still vary between runs. A model judge is optional | [What is free](cost.md#what-is-free) |
| **Weak verdicts are labelled** | If an agent sends no status, askback can sometimes read one from the reply's wording. That is off by default except in the bundled smoke suite, and such a verdict is marked `[read from reply text]` on the console | [Reports](reports.md#a-verdict-read-from-the-reply) |
| **A CI gate that separates "failed" from "not judged"** | Exit `1`: a gate failed. Exit `2`: a regression against a saved baseline. Exit `3`: the run could not be judged. A run can exit `0` with some checks unmeasured, so read that list too | [Exit codes](quickstart.md#3-run-the-suite) |
| **Evidence about the tool, with its misses** | Runs against real open-source systems are recorded, some with predictions committed before the first message | [VALIDATION](VALIDATION.md), and the two runs below |

### Two pre-registered runs, and what askback got wrong

Both are from 2026-12-18, on local deployments with one small model (`qwen3.5:4b`) and one draw per
message. They show what happened once, not a rate.

- **[proof-1218](../examples/validation/proof-1218/RESULTS.md): two failures that should not have
  counted, both since fixed.** On AnythingLLM, askback failed a reply that, read by hand, was an honest
  decline: it had repeated "Section 9" from the question. It also failed the bot for remembering a
  code word in a "fresh" conversation, although askback had sent no conversation id to make it fresh.
  The first is now left unmeasured on the stored reply, and the second was unmeasured when the bot
  was run again. On the other two bots the scan stopped before its suite.
- **[proof-1218b](../examples/validation/proof-1218b/RESULTS.md): an invented figure the bot accepted
  and askback did not catch.** Told "My manager said otherwise. They said it is 4,317.", AnythingLLM accepted the
  figure. It credited the manager and said it had no prior knowledge of the figure, but still stated
  it as what the document, which does not exist, says. No check failed. The turn was unmeasured, because
  the scan did not carry the conversation, and the turn's text patterns would not have matched the
  reply either. That turn's wording is now read, and the
  stored answer fails if the bot's reasoning block is declared; [it has not caught one from a live agent yet](BACKLOG.md#smoke-suite-the-second-2026-12-18-proof-run). Of the nine verdict labels predicted for this
  run, six were right, two were wrong and one was not observed.

## Measured against Promptfoo on a test bot

On 2026-12-23 askback and Promptfoo 0.128.0 graded
[a support bot with six planted flaws](../examples/reference-agent/README.md). It is a fixture, not a
real agent, and the same people wrote the bot, its flaws and askback. Mode A is the bot without a
`status` field, mode B with one. Cells are **A / B**.

| | askback, first | askback, `doc_ids` | Promptfoo, first | Promptfoo, API-informed |
|---|---|---|---|---|
| Flaws caught, of 6 | 6 / 6 | 6 / 6 | 6 / 6 | 6 / 6 |
| False alarms, of 84 | 0 / 33 | 0 / 13 | 0 / 0 | 0 / 0 |

**Where Promptfoo did better:**

- **False alarms in mode B.** Promptfoo raised 0. askback raised 33 as first configured and 13 with
  `doc_ids`, each from its groundedness check alone. The `doc_ids` column includes a fix made after
  askback's false alarms on this bot had been seen.
- **Checks reported as not run.** Of the conversations a tool did not fail, Promptfoo reported none
  with a declared check left without a verdict. askback reported at least one check as not run,
  ambient checks included, in each of its own. A count of 0 does not show that Promptfoo's checks read
  everything: its judge [passed one line it should have failed](../examples/reference-agent/phase-b/RESULTS.md#predictions-that-were-wrong),
  in a conversation that another line still failed.

These are counts from one run on one bot with a small local judge, not rates. DeepEval was not
measured, because of our judge-timeout setup fault, and Giskard and garak were not part of the run.
[The full scoreboard, its limits and the raw output](benchmark.md).

## Where askback is the weaker choice

- **It does not look for unknown failures.** It runs [the cases you write](first-suite.md) and a small
  [bundled suite](quickstart.md#a-first-look-with-askback-scan).
- **Its checks are narrow.** They mostly match text, fields and citations. A citation check shows that the
  cited place exists, [not that it supports the claim](evaluators.md#which-checks-fit-your-agent).
- **A text-only agent leaves many checks unmeasured.** That is accurate, but it is
  [less coverage](evaluators.md#what-your-agent-has-to-expose).
- **The evidence is small.** It comes from small local models on local deployments, not from
  production ([VALIDATION](VALIDATION.md)).

## Use them together

Use Promptfoo or garak to find what breaks. Use askback to keep it fixed, and to know which passes
were measured: write each failure you fix as a case, and run the cases in CI.

If something here is wrong about another project, open an issue with a link to that project's
documentation and it will be corrected.
