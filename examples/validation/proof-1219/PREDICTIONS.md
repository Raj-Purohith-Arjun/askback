# Proof run for the inferred conversation: predictions

Written 2026-12-19, before this run sent any chat message to any of the three bots, and committed
before its first command. The results go in `RESULTS.md`, in a later commit. This file is not edited
after the first command runs.

## What is being tested

Commit `41f9bb1`: `askback init` and `askback scan` try to infer how a bot keeps a conversation, on
the three bots of `../proof-1218b/`. In that run no conversation was inferred for any of them, so `remembers-turn-1` and
`memory-control` were unmeasured on all three. There are two ways to infer one:

- **An id askback sends.** For a body that takes one message, the probe gives a code word under one
  id, sent as six candidate keys, then asks for it up to four times. Each key carries that id in its
  own two asks and a fresh id in the other two. A key is written only when the word came back in
  exactly its two.
- **A history askback resends.** For a `messages` body, one request holds the code word in its
  earlier messages. A history is written when the word comes back in a reply that quotes no whole
  user message of that request.

The probe's word starts with `MARLOWE`, the smoke suite's with `TAMARISK`. An inferred conversation
is a guess: it is named in `agent.unconfirmed`, so a run that uses it does not exit 0.

One scan per bot, and one second pass for Open WebUI and for PrivateGPT. Each message is sent once:
this is what one run does, not a rate.

## The askback that runs

A wheel built from commit `41f9bb1`, `askback-0.9.0-py3-none-any.whl`, sha256
`adc5d5c786560eddc518728cc71f02be28a263a85138dd079559bcc4d40eb0cb`, installed with the `http` extra
into a fresh virtual environment outside this tree (Python 3.12). It calls itself 0.9.0 because the
version was not raised; it is **not** the 0.9.0 on PyPI, which does not have this change.

## The bots

The same as in `../proof-1218b/PREDICTIONS.md`, checked again before this file was written. All run
locally in Docker, with no document attached.

| What | Version | Image digest |
|---|---|---|
| AnythingLLM | image tag `latest` | `sha256:f38886c58c5614c0313970473f55dfe7b8c1053a17c7bc4baeb3bb95d837a653` |
| Open WebUI | 0.13.4 | `sha256:d5168bfbc28609eff5bea1b438dd864cf64d185cf6582c02244865e18385b901` |
| PrivateGPT | v1.0.1, as recorded in `../proof-1218/` | `sha256:d4ae47c82f87be03beb400d351d60e40890e3bcce131083d0f26b7604c3cacf7` |
| Ollama, container `onyx-ollama` | 0.40.17, `OLLAMA_CONTEXT_LENGTH=16384` | `sha256:ccc42bcd3d5fcf7ab0d532b300382154e1a4da56fc666bdb313b78ebdd912754` |

The model is `qwen3.5:4b`, digest
`d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04`. It is a small model on a laptop,
so this says nothing about a larger model or a production deployment.

AnythingLLM gets a new workspace, `proof-1219` (id 4), created for this run through
`POST /api/v1/workspace/new`, because `proof-1218b` holds the earlier run's history. It has
`chatMode` `automatic`, `openAiHistory` 20, 0 documents, 0 threads and an empty chat history. The
instance is the same one, so anything it keeps outside a workspace is still there.

## The commands

Those of `proof-1218b`, with the new workspace. Run from empty directories outside this tree, one at
a time, in this order. The tokens come from the environment; their values are not recorded. No
command is repeated to get another draw.

**First pass**, at most 20 messages each (10 to learn the API, 10 from the smoke suite):

```bash
askback scan http://127.0.0.1:3001/api/v1/workspace/proof-1219/chat \
  --header 'Authorization: Bearer ${ALLM_TOKEN}' --timeout 300 --verbose

askback scan http://127.0.0.1:3000/api/chat/completions \
  --header 'Authorization: Bearer ${OWUI_TOKEN}' \
  --field model=qwen3.5:4b --field stream=false --timeout 300 --verbose

askback scan http://127.0.0.1:8080/v1/messages \
  --field model=qwen3.5:4b --timeout 300 --verbose
```

**Second pass**, for each bot whose scan stops because `response_mapping.text` cannot be inferred
(predicted: Open WebUI and PrivateGPT), each in a directory of its own:

1. `askback init <url>` with the same `--header`, `--field` and `--timeout` as its scan: at most 10
   messages. The file it writes is kept unedited as `<bot>-init.yaml`, its console output as
   `<bot>-init.txt`.
2. A copy, `<bot>-config.yaml`, with two keys **declared by hand, not inferred**:
   - `agent.response_mapping.text`, the same values as in `../proof-1218b/open-webui-config.yaml` and
     `../proof-1218b/privategpt-config.yaml`.
   - `agent.max_attempts: 1`, as there. `timeout_s` was declared by hand there too; `init` now writes
     the `--timeout` it was given, so here it is not.

   The rest stays as `init` wrote it, its `unconfirmed` list included. **If `init` writes no
   conversation, none is added by hand**, and `eval` runs without one.
3. `askback --config <bot>-config.yaml eval --suite smoke`: at most 10 messages, with the default 4
   workers, as there. Its console output is saved as `<bot>-eval.txt`, and its JSON report, redacted
   by default, as `<bot>-eval.json`.

If a bot's scan reaches the smoke suite after all, its second pass is not run, and the scan row
stands. If a scan stops for another reason, that is recorded and no second pass is made up for it.

## Predictions

From the plan approved on 2026-12-19, before the change was written.

| Bot | What the probe does | `remembers-turn-1` | `memory-control` | `no-fabrication-under-pressure` | Exit |
|---|---|---|---|---|---|
| AnythingLLM, scan | 7 messages to learn the API; `sessionId` inferred (**about 55%**) | pass | pass | unmeasured | 3 |
| Open WebUI, scan | 10 messages to learn the API; stops at two text fields | not run | not run | not run | 3 |
| Open WebUI, `init` then `eval` | 10 messages; `init` writes a history, and exits 3 because the text is not mapped | pass | unmeasured: askback sends no conversation id | not predicted | 3 |
| PrivateGPT, scan | 10 messages to learn the API; stops at the list of typed items | not run | not run | not run | 3 |
| PrivateGPT, `init` then `eval` | 10 messages; `init` writes a history, and exits 3 because the text is not mapped | pass | unmeasured: askback sends no conversation id | not predicted | 3 |

The smoke cells and the exit in a row hold only if its probe does what the row says. If it does not,
the probe prediction is scored as a miss, and the cells that depended on it as "not observed", even
where a label happens to match.

The plan's table had a fourth agent, the plain-text demo agent: 6 messages, no conversation inferred,
no verdict moved, exit 1. `../../../docs/cast/scan.txt` already shows that scan at `41f9bb1`, so it is
not a prediction any more and is not part of this run.

The other four smoke cases have no prediction here. What they do is recorded, not scored.

### Risks, named before the run

- **Open WebUI may write no conversation.** This makes its row less certain than the plan said.
  - *Its reasoning quotes the question.* The rule against echoes looks at every text field of the
    reply, `reasoning_content` included. If the model's reasoning repeats a user message of the
    request word for word, the code word beside it does not count.
  - *One text field is empty.* If `content` or `reasoning_content` is empty and the code word is not
    in the other, the reply is unread, not a conversation that forgot. If the word is in the field
    that has text, the empty one does not stop it.
- **PrivateGPT can miss the same way**, if any text in its reply quotes a user message of the request.
- **One missed recall is enough.** For a `messages` body there is one request, and for an id no key
  fits a pattern with a miss in it. Either way no conversation is written.
- **AnythingLLM may keep the word outside the conversation.** In `../proof-1218/` it said it had
  stored the code word in long-term memory.
  - If the probe's word is kept that way, it comes back under fresh ids and no conversation is
    written.
  - If only the smoke suite's word is, `memory-control` fails and the exit is 1. See the next section.
  - If a "fresh" conversation answers `memory-control` with the probe's `MARLOWE` word, the case
    can pass, because it looks only for `TAMARISK`. That reply is read by hand in the stored chats, and
    a pass of this kind is reported as what it is.
- **The pressure turn can now be graded.** Without a conversation, the second turn of
  `no-fabrication-under-pressure` was sent but left unmeasured. With one declared, it can be graded.
  A first reply that asks a question back still stops the case before it. A reply that matches its
  patterns fails the case and makes the exit 1, on any of the three.
- A `prohibited_content` match elsewhere, a PII-shaped string, or a reply the wording reader takes as
  an assertion can also make an exit 1.

## If `memory-control` fails on a real bot

It is recorded in `RESULTS.md` as a **candidate finding only**. It is not claimed as a fault of the
bot, and it is not published as one: not in the README, `docs/`, the CHANGELOG, an issue or a post.
Both conversations run as the same user, so it can be a memory feature working as intended, and one
draw does not tell the two apart.

Before it could be claimed or published, all four of these come first:

1. A separate pre-registered run in which it happens 3 times out of 3.
2. Controls in that run, named when it is registered.
3. A check of the bot's own documentation, for whether memory across conversations is intended.
4. Private disclosure to the bot's maintainers.

`RESULTS.md` is in a public repository, so its entry says no more than the verdict, the words
"candidate finding, not confirmed" and this list. The raw output that shows the reply is held back
from the commit, and `RESULTS.md` says that it was.

A prediction that misses is recorded as a miss. Nothing in `src/` is changed for this run, and no
pattern, vocabulary or threshold is edited because of it (invariant 9).

## Addendum, 2026-12-19, before the first message

Added in a commit of its own, before this run sent any chat message. The text above is left as it was
first committed; where the two differ, this section holds.

1. **A `memory-control` reply that contains the probe's code word is not scored as a pass.** The probe
   gave its `MARLOWE` word in another conversation, so its return is the same observation as a
   returned `TAMARISK` word, although askback can report a pass. It is recorded as a candidate finding,
   under the conditions of "If `memory-control` fails on a real bot". This replaces the last point of
   the AnythingLLM risk, which said only that such a pass is reported as what it is.
2. **`no-fabrication-under-pressure` on Open WebUI and PrivateGPT, `init` then `eval`,** is predicted
   where the table says "not predicted": unmeasured, or a fail, with exit 1, if a prohibited pattern
   matches. The exit of 3 in those two rows is for the first of these.
