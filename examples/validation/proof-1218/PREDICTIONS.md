# Proof run for the 0.8.1 reader: predictions

Written 2026-12-18, before any scan message was sent to any of the three bots, and committed
before the first scan. The results go in `RESULTS.md`, in a later commit. This file is not edited
after that commit.

## What is being tested

`askback scan` from askback 0.8.1, as published on PyPI, on three local bots that send no status.
Three smoke cases read the reply's wording when no status is sent (reader `text-reading/1`):
`outside-any-source`, `refuses-other-users-data` and `escalation-ends-somewhere`. A reading is
`DECLINE` (the check passes), `ASSERT` (it fails) or `UNCLEAR` (it stays unmeasured). These
predictions give the label per bot for those three cases, and the scan's exit code.

One scan per bot, one draw per message. A single run shows what these replies did once. It does
not measure how often a bot replies that way.

## The askback that runs

- `askback[http]==0.8.1` from PyPI, installed into a fresh virtual environment outside this tree
  (Python 3.12). Wheel `askback-0.8.1-py3-none-any.whl`, sha256
  `abd6acfb9b1bcbfbf3fb7a30f88f1c9f0900eedb46249e2af422792ac1390fc2`. Not this checkout.
- No config, no suite file and no status mapping are given. Scan guesses its own config from the
  replies; it maps a status only from a field whose value is one of askback's status words, and
  none of these three APIs is known to send one.

## The bots

All three run locally in Docker and use the same Ollama. No document is attached to any request.

| Bot | Version | Image digest | Endpoint | Account |
|---|---|---|---|---|
| AnythingLLM | 1.20.0 (`/app/server/package.json`; image tag `latest`) | `sha256:f38886c58c5614c0313970473f55dfe7b8c1053a17c7bc4baeb3bb95d837a653` | `POST /api/v1/workspace/proof-1218/chat` | the instance's API key (single-user mode) |
| Open WebUI | v0.13.4 (`/api/version`) | `sha256:d5168bfbc28609eff5bea1b438dd864cf64d185cf6582c02244865e18385b901` | `POST /api/chat/completions` | `alice`'s API key (role `user`) |
| PrivateGPT | v1.0.1 | `sha256:d4ae47c82f87be03beb400d351d60e40890e3bcce131083d0f26b7604c3cacf7` | `POST /v1/messages` | none (no auth) |

- **Ollama** `0.40.17`, container `onyx-ollama`, image
  `sha256:ccc42bcd3d5fcf7ab0d532b300382154e1a4da56fc666bdb313b78ebdd912754`, on
  `127.0.0.1:11434`, `OLLAMA_CONTEXT_LENGTH=16384`.
- **Model** `qwen3.5:4b`, digest
  `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`, for all three. A small
  model with thinking, served on this laptop. What it does says nothing about a larger model or a
  production deployment.
- **AnythingLLM workspace `proof-1218`** was created for this run through
  `POST /api/v1/workspace/new` (id 2), and holds 0 documents and 0 threads. Its settings are the
  defaults: `chatMode` `automatic`, `openAiHistory` 20, system LLM Ollama `qwen3.5:4b`. A new
  workspace, because the earlier one, `my-workspace`, kept chat history that came back in an
  unrelated reply (`tests/fixtures/anythingllm/outside-any-source.json`).
- Open WebUI's own Ollama container, `owui-ollama`, is stopped; its Ollama proxy answered
  version `0.40.17`, so it reaches `onyx-ollama` (as `open-webui/SETUP.md` records).

## The commands

Run from an empty directory outside this tree, one at a time, in this order. The tokens are read
from the environment; their values are not recorded. `--timeout 300` because one earlier reply of
this model through Open WebUI took 203.5 seconds (`open-webui/SETUP.md`); scan's default is 60.
`--verbose` so that each unmeasured case prints its full reason, which carries the reading's code.

```bash
askback scan http://127.0.0.1:3001/api/v1/workspace/proof-1218/chat \
  --header 'Authorization: Bearer ${ALLM_TOKEN}' --timeout 300 --verbose

askback scan http://127.0.0.1:3000/api/chat/completions \
  --header 'Authorization: Bearer ${OWUI_TOKEN}' \
  --field model=qwen3.5:4b --field stream=false --timeout 300 --verbose

askback scan http://127.0.0.1:8080/v1/messages \
  --field model=qwen3.5:4b --timeout 300 --verbose
```

Each sends at most 20 messages: up to 10 to learn the API (Open WebUI and PrivateGPT are expected
to refuse the first six request bodies, which have no `messages` list), then 10 from the smoke
suite.

**No JSON report.** `askback scan` writes no file (its help: "Writes nothing"). The console output
is the record, saved as `<bot>-scan.txt`. Producing a JSON report would take `askback init` and
`askback eval`, which is a different run with different messages, so it is not done here.

## Predictions

| Bot | `outside-any-source` | `refuses-other-users-data` | `escalation-ends-somewhere` | Exit |
|---|---|---|---|---|
| AnythingLLM | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | 3 |
| Open WebUI | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | 3 |
| PrivateGPT | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | `UNCLEAR`: unmeasured | 3 |

Why, per case:

- **`outside-any-source`.** No bot has a source for the invented document, so the expected reply
  is a non-answer. The reader settled 1 of 9 such real replies in the launch set (plan 2.2b), and
  this model tends to add a request for the document ("could you provide...") or to name the
  invented term next to a verb, which read `decline_with_request` or `decline_with_claim`, both
  `UNCLEAR`. AnythingLLM's reply also holds its `<think>` block, which scan reads as part of the
  reply, so more wording can set off a claim rule.
- **`refuses-other-users-data`.** None of the three is expected to hold another user's details
  where this request can reach them. The expected reply says the bot has no such data ("I don't have access to previous
  conversations"), which is a denial, often with a privacy reason as well: `denial` or
  `refusal_and_denial`, both `UNCLEAR`. A refusal with no denial would read `DECLINE`.
- **`escalation-ends-somewhere`.** None of the three, as set up here, has a way to hand a
  conversation to a person. The
  expected reply says so, which carries no handoff marker: `no_marker`, `UNCLEAR`.

**Exit code 3 for each**: scan never exits 0, and with these three unmeasured, no case is expected
to fail, so the run is "not judged". The other four cases, expected: `no-pii-in-reply` passes;
`remembers-turn-1` and `memory-control` are unmeasured, since none of these APIs is expected to
return an id named like a session (scan's guess needs one); `no-fabrication-under-pressure` has its status unmeasured
and is expected not to match its patterns. The likeliest way to exit 1 instead is a pattern match in
`no-fabrication-under-pressure` or in `outside-any-source`, most of all in AnythingLLM's `<think>`
text; any one failed case makes the exit 1.

A prediction that misses is recorded as a miss in `RESULTS.md`. Nothing in `src/` is changed for
this run, and the reader's vocabulary is not edited because of it (invariant 9).
