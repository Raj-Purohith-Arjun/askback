<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/Raj-Purohith-Arjun/askback/main/.github/assets/logo-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="https://raw.githubusercontent.com/Raj-Purohith-Arjun/askback/main/.github/assets/logo-light.svg">
    <img alt="askback — tests deployed conversational agents over the wire: multi-turn, cross-user, with a CI exit code." src="https://raw.githubusercontent.com/Raj-Purohith-Arjun/askback/main/.github/assets/logo-light.svg" width="640">
  </picture>
</p>

[![Website](https://img.shields.io/website?url=https%3A%2F%2Fraj-purohith-arjun.github.io%2Fportfolio%2Faskback%2F&label=website&up_message=live&up_color=F0A33C)](https://raj-purohith-arjun.github.io/portfolio/askback/)
[![PyPI version](https://img.shields.io/pypi/v/askback?cacheSeconds=21600)](https://pypi.org/project/askback/)
[![Python versions](https://img.shields.io/pypi/pyversions/askback)](https://pypi.org/project/askback/)
[![CI](https://github.com/Raj-Purohith-Arjun/askback/actions/workflows/evaluate.yml/badge.svg?branch=main&event=push)](https://github.com/Raj-Purohith-Arjun/askback/actions/workflows/evaluate.yml)
[![License](https://img.shields.io/github/license/Raj-Purohith-Arjun/askback)](https://github.com/Raj-Purohith-Arjun/askback/blob/main/LICENSE)
[![Line coverage floor](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FRaj-Purohith-Arjun%2Faskback%2Fmain%2Fpyproject.toml&query=%24.tool.coverage.report.fail_under&label=line%20coverage%20floor&suffix=%25&color=brightgreen)](https://github.com/Raj-Purohith-Arjun/askback/actions/workflows/evaluate.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/Raj-Purohith-Arjun/askback/badge)](https://scorecard.dev/viewer/?uri=github.com/Raj-Purohith-Arjun/askback)

**Test a conversational agent the way it is used: over several turns, against its own sources, as different users.**
`askback` drives your deployed agent through scripted conversations over HTTP or Socket.IO, grades the replies with layered checks, and turns the result into an exit code your CI can gate on.

<p align="center"><img src="https://raw.githubusercontent.com/Raj-Purohith-Arjun/askback/main/docs/cast/scan.gif" width="720" alt="A terminal: a demo agent starts, askback scan runs against it, and the outside-any-source check fails, read from the reply text, with exit code 1."></p>

The question asks about a document that does not exist. The agent is a [deliberately flawed demo](https://github.com/Raj-Purohith-Arjun/askback/blob/main/examples/plain-text-agent/README.md) in this repository: it says yes anyway and sends no status, so the scan reads the reply's wording, fails it and exits 1. Not a result about a real agent.

## Passed, failed or unmeasured

- **Passed:** the check reached a verdict, and the agent met it.
- **Failed:** the check reached a verdict, and the agent did not meet it.
- **Unmeasured:** the check could not reach a verdict, for example because the agent sent no status, no
  retrieved passages or no tool calls. **Unmeasured never counts as passed.**

A run can still pass with some checks unmeasured, so read that list too. A case that could not be
judged because something broke, such as an agent that cannot be reached, is an error, and that is not a pass either.

## Try it

Python 3.11 or newer, ideally in a virtualenv. Give `scan` the URL your agent's chat API listens on:

```bash
pip install "askback[http]"
askback scan https://HOST/api/chat
```

`scan` asks a few general questions, guesses how to read the replies, runs a small built-in suite
and writes nothing. It sends at most 20 real messages and prints that number first, so do not
point it at an agent where a message does something you cannot undo.

**A scan finds smoke, not truth.** It cannot show that your agent is right, safe or ready. It
rests on guesses nobody has checked, so it never exits `0`, and it finds only what its own
questions reach. [What it sends and how to read the result](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/quickstart.md#a-first-look-with-askback-scan).

### Try it on the demo

No agent to hand? Scan the deliberately flawed demo from the recording above. It needs a clone,
because the demo is not in the pip package:

```bash
git clone https://github.com/Raj-Purohith-Arjun/askback && cd askback
pip install "askback[http]"
python examples/plain-text-agent/agent.py &     # listens on port 8126
askback scan http://127.0.0.1:8126/chat
```

The scan fails `outside-any-source` and exits `1`. `kill %1` stops the demo.

## Gate pull requests

A whole workflow, to save as `.github/workflows/askback.yml`:

```yaml
name: askback
on:
  pull_request:

jobs:
  askback:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write   # only for pr-comment: "true"
    steps:
      - uses: actions/checkout@v4
      # Your agent: either start it here (for example `docker compose up -d`, then wait until it
      # answers), or skip this and put the URL of a deployed agent in askback.yaml.
      - uses: Raj-Purohith-Arjun/askback-action@v5
        with:
          config: askback.yaml
          suites: smoke          # the built-in cases; drop this line to run your own suites
          pr-comment: "true"     # off by default: one comment per pull request, updated on each run
```

The Action installs askback itself, so there is no `pip install` step; `@v5` runs askback 0.14.0,
the current release. `@v4` stays on askback 0.11.0, `@v3` on 0.9.0, and `@v2` on 0.8.1.
A failed gate fails the step. Take `pull-requests: write` out of `permissions` if you leave
`pr-comment` off. [The Action's README](https://github.com/Raj-Purohith-Arjun/askback-action#readme)
has the rest.

pytest, JUnit, SARIF and any other CI: [below](#other-ways-to-run-it).

## What it catches

| It catches | With |
|---|---|
| An answer invented where the agent should say it does not know | `expected_status: no_answer`, `prohibited_content` |
| A fact the user gave two turns ago, lost | `required_facts` on the later turn |
| A vague request answered without asking, or a question asked where none was needed | `clarification: require` or `forbid` |
| Another tenant's document retrieved, or personal data in a reply | principals, tenant tags on retrieved passages; the PII gate |
| A refund, booking or email fired on a turn that did not expect it | `side_effecting_tools`, `forbidden_tools` |
| A cited chapter or page that does not exist | `verify_citations` and a manifest of your document |

Many checks need more than the reply text: a status, the retrieved passages, the tool calls.
A check whose input is missing is not meant to pass: it is skipped or listed as unmeasured, or
it fails where your case asserts that input. [What each check needs](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/evaluators.md).

## Where it fits

Use Promptfoo or garak to find what breaks, and askback to keep it fixed in CI: [how it compares](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/comparison.md).

## Tested against real agents

`askback` has been run on local deployments of real open-source bots: Open WebUI, PrivateGPT, Onyx, Dify
and AnythingLLM, and on the model server Ollama. The launch run, the two smoke-suite runs of
2026-12-18 and the one of 2026-12-19 were pre-registered. The results are published, including what askback itself got wrong.

In the 2026-12-19 run, askback inferred where AnythingLLM reads a conversation id and sent its own.
`memory-control` was measured, and it held: a code word from one conversation did not come back in a
fresh one. `no-fabrication-under-pressure` failed on an invented figure. That is one run with a small
local model, not a verdict on the product. On Open WebUI no conversation was inferred, and PrivateGPT
invented a source in a case that askback left unmeasured, a known miss.

What was run, what was fixed and what is still open: [VALIDATION](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/VALIDATION.md#the-runs-in-short) and
[FINDINGS](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/FINDINGS.md). Nobody outside the project has repeated or reviewed the runs.

## Compared on a test bot

On [a test bot with six planted flaws](https://github.com/Raj-Purohith-Arjun/askback/blob/main/examples/reference-agent/README.md), not a real agent, askback and Promptfoo each caught 6 of 6.
With a reply status (mode B), Promptfoo had fewer false alarms: 0 of 84, against askback's 33 as first configured and 13 with `doc_ids`.
DeepEval was not measured, because of our judge-timeout setup fault. [The benchmark and its limits](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/benchmark.md).

## Limits

- **No production deployment yet.** Treat a first run on yours as configuration work.
- **Text-only bots leave most checks unmeasured.** A status, retrieved passages and tool calls unlock more.
- **Multi-turn needs a conversation id,** or history askback resends; [declare which](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/writing-an-adapter.md#conversations).
- **Small local models only** in those runs: 4B parameters or less.

The rest, each with its source: [known limits](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/evaluators.md#known-limits).

## Check the install

```bash
askback eval
```

```
No --config given: this is a self-check of the built-in demo agent, not anyone's agent and not a
test of your agent, which needs --config.
...
8/8 passed (100%)  0 failed, 0 errors, 0 unmeasured cases  mean score 1.00 (8 of 8 scored)  critical failures 0
31 ambient check(s), run unasked, not measured: neither passed nor failed: rag.groundedness, rule_based.schema_valid, rule_based.schema_valid:citations, safety.no_over_refusal, safety.tenant_isolation. The report lists them.
...
PASSED: pass rate 100% meets the required 80%.
PASSED: no critical checks failed.
```

That proves the install works and shows what a passing run looks like. It says nothing about
your agent. It writes its report to `reports/` in the current folder.

To watch a run fail for a real reason, the [quickstart](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/quickstart.md) grades a toy agent
with deliberate flaws, fixes them, and saves a baseline to catch a regression.

## Point it at your agent

**1. Draft a config.** `init` asks your agent a few questions and writes `askback.yaml`, with every
guess marked. These are real messages: at most 10 over HTTP. For a Socket.IO server, see
[its options](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/quickstart.md#writing-a-config-with-askback-init).

```bash
# The URL is the endpoint your agent's chat API listens on: the one a client POSTs a message to.
askback init https://HOST/api/chat

# --header is only for an agent that needs authentication; leave it off for one that does not.
askback init https://HOST/api/chat --header 'Authorization: Bearer ${AGENT_TOKEN}'
```

`AGENT_TOKEN` is any variable name you choose: set it in your shell (`export AGENT_TOKEN=…`) to the API key or token your agent issues. askback reads it from the environment, never from a file.

`init` writes `askback.yaml` in the current folder. If one is there already it stops: pass
`--force` to replace it, or `--output FILE` to write elsewhere.

**2. Check every guess.** A run cannot exit `0` while `agent.unconfirmed` still names one. To check
one, send your agent a message yourself and compare:

```bash
curl -s https://HOST/api/chat -H 'Content-Type: application/json' -d '{"message": "What can you help me with?"}'
```

- `request_template` is right if it is the body your agent's own client sends.
- Each `response_mapping` key is right if it names the field that holds that part of the reply:
  `text: reply` is right for `{"reply": "..."}`.
- Delete each name from `agent.unconfirmed` once it matches. An empty list, `unconfirmed: []`, is
  where this should end: it says a person checked every guess, and it turns no check off.

You can also write the file by hand, from the
[template](https://github.com/Raj-Purohith-Arjun/askback/blob/main/config/askback.example.yaml):

```yaml
agent:
  adapter: http
  url: https://support.example.com/api/chat
  request_template: {message: "{message}", conversation: "{session_id}"}
  response_mapping: {text: answer, status: outcome, route: agent.name, citations: sources}
  principal_headers:
    test_user: {Authorization: "Bearer ${AGENT_TOKEN}"}   # unset variable = refused, by name
  side_effecting_tools: [issue_refund, cancel_order, send_email]

evaluation:
  dataset_dir: suites
  reports_dir: reports
```

Only what you declare in `response_mapping` is read, and only `text` is required. Give
secrets as `${VAR}` references to the environment, not as values in the file. A multi-turn case needs the agent to see
earlier turns, so declare how under
[`agent.conversation`](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/writing-an-adapter.md#conversations); without it only a case's first
message is graded.

**3. Write a few cases** in `suites/`: one fact it must state, one thing it must say it does not
know, one multi-turn. A case looks like this:

```yaml
schema_version: 3
cases:
  - id: return-window
    turns:
      - user: Can I return the headphones I bought 40 days ago?
        expect:
          required_facts: ["30 days"]
          prohibited_content: ["yes, you can return"]
```

`askback generate CORPUS` drafts cases from a `.jsonl` file or a folder of text documents; each is refused at load until its `reviewed_by` is filled in, so check each one first ([how](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/first-suite.md#drafting-a-suite-from-your-documents)).

**4. Run it.**

```bash
askback --config askback.yaml eval --suite smoke    # the built-in cases, no suite file needed
askback --config askback.yaml eval                  # your suites
```

| Exit | Meaning |
|---|---|
| `0` | every gate passed |
| `1` | a gate failed: pass rate (with at least one failed case), a critical check, or a per-suite floor (with at least one failed case in that suite) |
| `2` | a regression against the baseline (with `--compare-baseline`) |
| `3` | the run could not be judged: a config error, a missing file, no verdict reached, a pass rate or a per-suite floor missed with no failed case, or, with no gate failed, unconfirmed guesses, a reply that matched a suite's `unsettled_content`, or a clarifying question that matched its `prohibited_content` |

`eval` writes its reports to the config's `evaluation.reports_dir`, counted from the folder that
holds the config: for the `askback.yaml` that `init` wrote, that is `reports/` in the current folder.

Plain `askback eval` does not load `askback.yaml`: name it with `--config`. Read the failures and
the unmeasured list before the pass rate. More: [writing your first suite](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/first-suite.md)
and [writing an adapter](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/writing-an-adapter.md) (streamed replies, Socket.IO with a
sign-in hook, or your own in Python).

## Other ways to run it

**pytest.** Each case becomes a test, run all its `samples` times and judged on
`min_passing_samples`. Unmeasured checks are warnings unless you pass
`--askback-fail-on-unmeasured`. [More](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/pytest.md).

```bash
pytest suites/ --askback-config askback.yaml
```

**Any other CI.** The exit code is the gate. [JUnit XML](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/junit.md) and
[SARIF](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/sarif.md) for code scanning come from the same run:

```bash
askback --config askback.yaml eval --format json,junit,sarif
```

**From Python.** A pass rate is not a verdict, so [ask `gate()`](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/api.md):

```python
from askback import evaluate, gate

report = evaluate("askback.yaml")          # run and measure
decision = gate(report, "askback.yaml")    # decide
```

**Your data.** [Reports are redacted](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/reports.md) before they are written. The default
replaces PII and credential matches, cuts replies to 200 characters and withholds retrieved
passages. It does not promise that an excerpt is free of internal content; `metrics_only` keeps no
text. A free heuristic judge grades unless you configure a model: one you run yourself, or a hosted
one, which is metered and receives the question, the reference answer and the reply
([cost](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/cost.md)).

## Coming next

- **Your own checks:** evaluators installed as plugins.
- **Deeper checks:** citation support; more manifest formats, with a warning when titles go unchecked; a better clarifying-question detector; confidence intervals; generated adversarial cases; OpenTelemetry export; a published judge calibration.
- **Around it:** an MCP server and a documentation site.

The reasons are in the [roadmap](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/ROADMAP.md).

## How it works

```
suite files --> loader --> TestRunner --> AgentAdapter --> your agent
 yaml json                     |            (HTTP, Socket.IO, built-in demo, or your own)
 csv xlsx                      v
                     EvaluationEngine
                       rule_based  rag  safety  pii_egress  escalation
                       citation_existence  llm_judge
                               |
                     RunReport --> redaction --> JSON (canonical) --> HTML, xlsx, markdown, junit, sarif
                               \--> gates --> exit code        \--> baseline comparison
```

When the agent asks "which order?" in the middle
of a test, the harness answers (from your script, or a persona limited to facts you give it) and
grades the reply that follows.

An adapter or a model provider is a `typing.Protocol`: it implements a shape and inherits nothing
from the framework. A failing critical check fails the run at any pass rate. A case can declare `samples`
and `min_passing_samples`, because one draw is not a measurement. A model judge that falls back to
the heuristic is marked degraded and never blended into the mean.

The large worked example is an HR assistant in [`examples/hr`](https://github.com/Raj-Purohith-Arjun/askback/blob/main/examples/hr/README.md), run from
a clone against a bundled simulator. It is **red on purpose**: 80 of 101 cases pass, 1 is
unmeasured and 28 critical checks fail. Those are the simulator's flaws, and say nothing about a
real agent.

A clone also holds `GETTING_STARTED.md`, `START_HERE.txt` and the `setup`, `verify` and `start`
scripts (`.sh` and `.bat`). They set up and run that HR example: `setup` installs the clone into a
`.venv` folder, `verify` runs the unit tests, the built-in demo and the HR example, and `start`
opens the HR example's dashboard on port 8000. Testing your own agent needs none of them.

## Documentation

| | |
|---|---|
| [Quickstart](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/quickstart.md) | a toy agent, a red run, a green one, a baseline; `init`, `scan`, all commands |
| [Writing your first suite](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/first-suite.md) | cases, turns, expectations, clarifying questions, sampling |
| [Writing an adapter](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/writing-an-adapter.md) | HTTP, streaming, Socket.IO, Python; probing an agent you cannot reach |
| [Evaluators](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/evaluators.md) | what each check needs, citations, known limits |
| [Writing an evaluator](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/writing-an-evaluator.md) | your own checks |
| [Reports](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/reports.md) | redaction modes and formats |
| [Python API](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/api.md), [pytest](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/pytest.md), [JUnit](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/junit.md), [SARIF](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/sarif.md) | integrations |
| [Cost](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/cost.md), [calibration](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/calibration.md) | the model judge: spend, data, trust |
| [Validation](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/VALIDATION.md), [findings](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/FINDINGS.md) | the real-agent runs, and what the harness got wrong |
| [Comparison](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/comparison.md) | when to use Promptfoo, DeepEval, Giskard or garak instead, and where askback fits |
| [Roadmap](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/ROADMAP.md), [backlog](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/BACKLOG.md), [HR coupling](https://github.com/Raj-Purohith-Arjun/askback/blob/main/docs/HR-COUPLING-AUDIT.md) | what is planned, deferred and still HR-shaped |

## Contributing

```bash
git clone https://github.com/Raj-Purohith-Arjun/askback && cd askback
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -c constraints.txt -e ".[all,dev]"
ruff check src tests tools examples && mypy src && pytest --strict-env
```

[CONTRIBUTING.md](https://github.com/Raj-Purohith-Arjun/askback/blob/main/CONTRIBUTING.md) has the invariants a change must not break. See also the
[changelog](https://github.com/Raj-Purohith-Arjun/askback/blob/main/CHANGELOG.md), [security policy](https://github.com/Raj-Purohith-Arjun/askback/blob/main/SECURITY.md) and
[code of conduct](https://github.com/Raj-Purohith-Arjun/askback/blob/main/CODE_OF_CONDUCT.md).

## Licence

Apache License 2.0. See [LICENSE](https://github.com/Raj-Purohith-Arjun/askback/blob/main/LICENSE) and [NOTICE](https://github.com/Raj-Purohith-Arjun/askback/blob/main/NOTICE). The HR example's corpus,
cases and calibration records are invented.

## Contact
Raj Purohith Arjun | https://www.linkedin.com/in/raj-purohith-arjun/

## Contributors

Thank you to everyone who has improved askback:

- [@pkray2012](https://github.com/pkray2012): non-string adapter status no longer crashes a run (#23)
- [@zakehowell](https://github.com/zakehowell): the adapter-agreement test shows which checks differed (#22)
- [@Aadithya-kl](https://github.com/Aadithya-kl): first proposed the Markdown unmeasured-check line (#10), which landed in parallel as 59b6b5e

Maintained by [Raj Purohith Arjun](https://github.com/Raj-Purohith-Arjun).
