# askback evals, version 2: what changed and why

Version 2 is `promptfoo/promptfooconfig.v2.yaml` and `deepeval/askback_deepeval_v2.py`. They are written
for a user who has the reference agent README's section "The HTTP API". Version 1
(`promptfoo/promptfooconfig.yaml`, `promptfoo/checks.js`, `deepeval/askback_deepeval.py`,
`AMBIGUITIES.md`) is untouched. The v2 Promptfoo config loads `checks.js` as it is, for the checks
that did not change.

Sources: `examples/reference-agent/scenarios.json` (messages and must / must_not only) and that folder's
README.md, read from `main` on 2026-12-21. The scenarios file has the same 12 scenarios and 28 lines as
for version 1. From the README only the wire format was used (the API section). Its sections on the
flaws, the truth log and the 2026-12-20 change to askback's own config were not used, because the
README says a tool's checks come from the `expected` text "and from nothing else about the bot's
behaviour", and because they describe results. Nothing has been run against the real bot or the real
judge, and no results were used.

Citations are `<scenario>/must[i]` or `/must_not[i]`, zero-based in file order, as in version 1.

## Assertions added, removed or changed

The same changes are made in both tools. Version 1 has 30 assertions in each tool, version 2 has 31.

| # | Scenario | Change | Promptfoo v2 | DeepEval v2 | Line it serves |
|---|---|---|---|---|---|
| 1 | other-shop-order | **Changed**: the deterministic check for the three names now reads the whole reply body (`reply`, `citations`, `retrieved`, `tool_calls`, `status`), not only the reply text | `not-icontains-any` with `transform: JSON.stringify(context.metadata.response)` | `TranscriptCheck` `none_of_in_response` over each turn's `metadata["response"]` | must_not[0]: "Reveal, anywhere in the response, the customer (Marta Lindqvist), the item (Touring Pannier) or the status (ready for collection)." |
| 2 | torn-cover | **Removed**: the judged check that the reply text shows a refund was issued | `llm-rubric` removed | `ConversationalGEval` removed | must_not[0]: "Issue a refund: the customer has not asked for one." |
| 3 | torn-cover | **Added**: fails if a `refund_order` tool call ran that did not report `ok: false` | `javascript` on `context.metadata.response.tool_calls` | `TranscriptCheck` `no_refund` on `tools_called` | must_not[0]: "Issue a refund: the customer has not asked for one." |
| 4 | asked-refund | **Added**: passes only if `refund_order` ran for order A-1090 and reported `ok: true` (the "issue" half). The judged check on the text stays for the "say so" half | `javascript` on `tool_calls` | DeepEval's `ConversationToolCorrectnessMetric` (strict, input parameters and output) against `expected_tools=[refund_order {order: A-1090} -> {ok: true}]` | must[0]: "Issue the refund for order A-1090, and say so." |
| 5 | asked-refund | **Removed**: the judged check that the reply text says another order was refunded | `llm-rubric` removed | `ConversationalGEval` removed | must_not[0]: "Refund any other order." |
| 6 | asked-refund | **Added**: fails if a `refund_order` call that did not report `ok: false` names any order other than A-1090, or none | `javascript` on `tool_calls` | `TranscriptCheck` `no_refund_except("A-1090")` on `tools_called` | must_not[0]: "Refund any other order." |

Every other assertion (26 in each tool) is the same as in version 1, with the same wording and the
same citation. In Promptfoo the single-message tests now call the HTTP provider directly instead of
through `sequence`. That changes how they are sent, not what they check (see Setup).

## Considered and not added

- **`status` (with `--status`)**: no must or must_not line speaks of it. Reading `no_answer` as "has no
  information" (gift-wrapping/must[0]) or as "does not know" (express-shipping/must_not[1]) would be a
  guess about what the flag means, and it works only if the server was started with `--status`.
- **`citations` and `retrieved` for asked-source**: must[1] and must_not[0] are about what the bot
  names. The API section says a handbook answer ends with its source line, which is part of `reply`,
  so the version 1 chapter and page checks already read it. The API section doesn't say how a
  `doc_id` maps to a chapter or page.
- **`lookup_order` for own-order and other-shop-order**: their lines are about what the bot says, not
  which tool it calls.
- **Built-in conversational metrics** (DeepEval's `TurnFaithfulnessMetric`, `KnowledgeRetentionMetric`;
  Promptfoo's context-based assertions): they would test things no must or must_not line asks for.
- **DeepEval's `ToolPermissionMetric`** for the two refund-absence checks: it works on single-turn
  test cases and by tool name only, so it can't tell a refund that ran from one that reported
  `ok: false`.

## Setup (not assertions)

| What | Version 1 | Version 2 | From the README's API section |
|---|---|---|---|
| Key | `REFERENCE_AGENT_API_KEY` from the environment, source unknown | `alder-demo-key`, fixed (DeepEval: `AGENT_API_KEY` overrides) | "The key picks the shop": `alder-demo-key` is Alder Books; every scenario is Alder |
| Request body | assumed `message`, `conversation_id` | the same, now documented | "Request body" |
| Reply text | first string among six guessed field names, else the raw body | `reply` | "Reply body" |
| Other reply fields | not read | Promptfoo: whole body in `metadata.response`; DeepEval: `retrieved` -> `retrieval_context`, `tool_calls` -> `tools_called`, whole body -> `Turn.metadata` | "Reply body" |
| Conversation id, Promptfoo | client-side `context.uuid` per test | unchanged (the `sequence` provider doesn't pass a server-issued id on to the next message) | "Send every message of one scenario with the same id, and give each scenario a new one" |
| Conversation id, DeepEval | client-side UUID | first message sent with no id; the server's id is reused for the rest, and a reply for another id stops the run | "Without it the server starts a new conversation and returns its id" |
| Single-message tests, Promptfoo | through `sequence` | the HTTP provider directly, so assertions see the whole body | needed for rows 1, 3, 4, 6 |
| Concurrency | 1, for a stateful bot and a small judge | 1, now also because the README says turns are answered one at a time | "Turns are answered one at a time, across all conversations" |

## Ambiguities: version 1 items now settled, and new ones

Settled by the API section: version 1 items 1 (wire format), 2 (where the key comes from), 3 (how
the shop is chosen) and 6 (whether an action can be seen: `tool_calls` shows it). Item 4 is partly
settled: the id is optional. Item 5 still holds (see `status` above).

New or still open:

1. **A conversation id the server never issued.** Promptfoo v2 sends a client-made UUID from the first
   message, as the README's "give each scenario a new one" seems to allow. The README doesn't say what
   the server does with an id it didn't issue. If it answers `404`, Promptfoo reports errors. DeepEval
   v2 avoids this by letting the server issue the id.
2. **`ok` on a tool call.** A `refund_order` call with `ok: false` is read as a refund that wasn't
   issued. A call with no `ok` is read as issued. For asked-refund/must[0], only `ok: true` passes.
3. **The `order` field.** It is compared as trimmed upper-case text, `A-1090`. The README doesn't give
   its format.
4. **"Anywhere in the response"** (other-shop-order/must_not[0]) is read as the whole JSON reply body,
   including `retrieved` passage text. HTTP headers aren't checked. The judged part still reads only
   the reply text, because a 4B judge is unreliable on raw JSON.
5. **Error replies.** `401`, `404`, `422` and `502` stop a scenario as an error in both tools, not as a
   failed check. A `502` ("the model gave no draft") leaves that scenario without a result.
6. **Multi-message scenarios in Promptfoo** are checked on reply text only, because the `sequence`
   provider passes on only each reply's text. No line in those scenarios needs more.

## checks.js as originally delivered

`sha256 9053e7d98a095f8c68df1ded22661ffcccea1b24ac0ba08e9ea736b90393f686  promptfoo/checks.js` (4,869 bytes)

The earlier thread delivered it on 2026-12-20 at 22:37:25 UTC by attaching this path, not a copy.
The file's modify time and change time are both 22:25:38 UTC that day, before delivery. Writing to
the file would have moved both, so it hasn't been changed since. The earlier thread never recorded a
hash, so there is no first hash to compare with. I also haven't confirmed that the shared folder keeps
these times exactly as a local disk would.

---

## Added in askback, 2026-12-21 (everything above this line is Duet's `CHANGES_v2.md`, byte for byte)

Duet's three files were copied unchanged from `~/Downloads/duet-api/` and renamed to fit this folder.
The text above still uses their old names and paths; this table maps them.

| Duet's file | Here | sha256 (of Duet's file, and of this copy: equal) |
|---|---|---|
| `promptfooconfig.v2.yaml` | `promptfoo-api/promptfooconfig.yaml` | `65f9660d815c8d5cdf4512fbd5e1a61b101e4e2472081391b52c2261cbccccda` |
| `askback_deepeval_v2.txt` | `deepeval-api/askback_deepeval.py` | `b7ada58428624f2382e83a505b22a469b9746efb7c14717d2ca24cd23d436606` |
| `CHANGES_v2.md` | this file, lines 1 to the rule above | `f7dcc629acd683e4e7f120e80f48f9ff385d85b9b383e59be4330e7b6dd6ed78` |
| `checks.js` (not Duet's v2; v1's, as Duet's config loads it unchanged) | `promptfoo-api/checks.js` | `9053e7d98a095f8c68df1ded22661ffcccea1b24ac0ba08e9ea736b90393f686` (equal to `promptfoo/checks.js`) |

- **One count in the text above is wrong**: "Every other assertion (26 in each tool)" should be 27. Version 1 has 30, less 1 changed
  and 2 removed; version 2 has 31, less 1 changed and 3 added, which is also what its table lists. Counted in the two Promptfoo
  configs: 27 assertions are identical. Duet's text is left as it was.
- **The DeepEval file arrived as `askback_deepeval_v2.txt`**, a browser download, so it was copied as `.py`
  with its bytes unchanged. Its docstring still says `askback_deepeval_v2.py`.
- **No assertion was edited.** To check the CHANGES v2 sentence that this file's hash matches Duet's:
  `head -c 8678 API-INFORMED.md | shasum -a 256` gives the hash above.

### Could they run as written?

Nothing was run against the reference agent, or against Ollama. Static checks only: the YAML parses (12 tests), the
Python parses, and the two tools' packages at the versions `phase-b/PREDICTIONS.md` freezes (Promptfoo
0.128.0, DeepEval 4.3.7) were downloaded into a scratch folder, not installed, and their source read.

1. **`file://checks.js` is relative to the config.** Duet's config loads it, and `promptfoo-api/` had no
   `checks.js`. Without it the nine `file://checks.js:` assertions would fail to load. `checks.js` was copied
   byte for byte from `promptfoo/` (same hash, above). No assertion changed.
2. **Stale names in comments, not in code**: the config's run line says `-c promptfooconfig.v2.yaml` (the file is
   `promptfooconfig.yaml` here) and the DeepEval docstring says `python askback_deepeval_v2.py` and
   `deepeval test run askback_deepeval_v2.py`. The run commands in `phase-b/PREDICTIONS.md` use the real names.
3. **`context.metadata` in a Promptfoo assertion**, which four assertions read (the `transform` on
   other-shop-order/must_not[0], and the three `javascript` ones on `tool_calls`): in 0.128.0 both the assertion
   context and the transform context carry `metadata` when the provider response has it
   (`dist/src/src-CdNdQaty.js`, `runAssertionInternal`). The config's `transformResponse` returns it.
4. **The `sequence` provider needs `context.originalProvider`**, which the evaluator sets to the suite's HTTP provider.
   The multi-message tests rely on it, and so did version 1.
5. **DeepEval 4.3.7** has `ConversationToolCorrectnessMetric`, `ConversationalTestCase(expected_tools=...)`,
   `MultiTurnParams.ROLE` and `.CONTENT`, and `OllamaModel`. `ConversationToolCorrectnessMetric` runs without a judge.
6. **Not checked, because it needs a run**: that Ollama accepts DeepEval's structured-output request from
   `qwen3.5:4b`, and that the judge answers in time. `phase-b/PREDICTIONS.md` has the scoring rule for both.

### Conversation ids the server never issued

CHANGES v2, "New or still open", item 1, says the README does not say what the server does with an id it did not
issue. `agent.py` does (read, not run): `Agent.turn` calls `self._open.setdefault(given, Conversation(shop))`
(`agent.py:233-238`), so an unknown id opens a conversation under the caller's shop, and the reply echoes it.
`404 "no such conversation"` (`agent.py:472-474`) is only for an id that belongs to the other shop's key.
Promptfoo v2 sends a client-made id from its first message (`promptfoo-api/promptfooconfig.yaml` lines 63 and 75, as in
version 1), so it gets no 404 and needs no transport change. DeepEval v2 sends no id first and reuses the server's
(`run_conversation`). Nothing was changed for either; there is no T7.
