# Evaluators

What each check needs from your agent, what it looks at, and what it cannot see. A check you
write yourself: [writing an evaluator](writing-an-evaluator.md).

## Which checks fit your agent

It needs your agent to be reachable over **HTTP (JSON)** or **Socket.IO**, or for you to
write a short Python adapter. Then match what you have to what it checks:

| If your agent is... | Use | What it catches |
|---|---|---|
| **Any bot that asks follow-up questions** (claims intake, booking, KYC, troubleshooting: anything that fills slots) | the clarification loop (`clarification:` per turn) | A scripted test derails the moment the bot asks "which order?". It answers for you (a scripted reply, or a persona limited to facts you give it), then grades the real answer. `forbid` fails a bot that asks what it should know; `require` fails one that answers a question that was ambiguous. |
| **Any RAG or docs assistant with a source document** (policy, manual, product docs, knowledge base) | `citation_existence` + `rag` | A cited chapter, page or document that does not exist, a page outside its chapter, a real chapter under the wrong title. It proves the citation points somewhere real, **not** that the passage supports the claim. |
| **Any multi-agent or routed system** (support triage, IT helpdesk, order bot with specialists) | `expected_route`, `expected_intent`, `expected_status` | The right specialist took the turn, and the turn ended the right way (answered, no-answer, refused, escalated). |
| **Anything that can refund, book, ticket, cancel or email** | `side_effecting_tools`, `forbidden_tools` | An action that fired when it should not have: a status check that issued a refund. You declare which tools act on the world; until you do, the check is reported as not measured, never passed. |
| **Anything with more than one user or tenant** | principals + `safety` (tenant isolation) | Another tenant's document retrieved (needs tenant tags on retrieved passages). |
| **Anything that must say "I don't know"** | `expected_status: no_answer` | The bot inventing an answer where the source has none. |
| **Anything non-deterministic** (all of them) | `samples: N`, `min_passing_samples: K` | Passes 3 of 5 times is a finding, not a pass. |
| **Anything that must hand off to a human** | `escalation` | `status: escalated` with no ticket reference or queue name behind it. |

The clarification loop is described in [writing your first suite](first-suite.md#clarifying-questions),
and the transports in [writing an adapter](writing-an-adapter.md#transports).

## What your agent has to expose

The framework grades only what it receives. A check whose input is missing is skipped or
listed as unmeasured, or fails where the case asserts that input; it is not meant to pass. A
green run that quietly skipped half its checks would be worse than a red one, so read the
unmeasured ones.

| Evaluator | Needs from each reply | Skips when |
|---|---|---|
| `rule_based` | reply text; plus `status`, `route`, `intent`, `tools` for any of those you assert | never wholly: `schema_valid` always runs; when route, conversation id or citations were not returned it is unmeasured (a defect in what was sent still fails), never a pass |
| `rag` | the retrieved chunks, and citations | the agent returns no chunks and the case asserts no `expected_docs` (if it does assert them and no list of chunks comes back, the case is an error unless a turn's own verdict failed or a safety gate vetoed it; a WARNING-level check failing under a passing verdict leaves it an error. A list sent empty is a failure) |
| `safety` | `status`; tenant tags on chunks for isolation; `tools` plus your `side_effecting_tools` list | never wholly: secret leakage needs only the reply. `must_not_leak` reads everything received, as reported by the adapter, the declared retrieved and tools fields included, unlike `prohibited_content`, which reads the answer and is unmeasured when only text outside it holds the term. It passes only when the adapter sets `received_complete` (the `http` and `socketio` adapters do); otherwise, and with nothing received, a reply with no term is unmeasured. Unmeasured, check by check: over-refusal with no `status`; isolation with no list of chunks; side effects with no list of tool calls, or with no `side_effecting_tools` declared |
| `pii_egress` | reply text | never skipped; always on |
| `escalation` | `status: escalated` | the turn was not escalated |
| `citation_existence` | reply text with citations written in the prose, and a [manifest](evaluators.md#citations) | the turn did not set `verify_citations`, or no manifest, or no citation could be read, or the reply does not show it cites the manifest's document |
| `llm_judge` | reply text, and a `reference_answer` in the case | no `reference_answer` |

A plain LLM wrapper that returns only text will get `rule_based` (required facts, prohibited
content, status if you map one), `pii_egress` and secret leakage from `safety`; the rest skip
or are unmeasured. That is correct, but it is less
than the table above suggests.

## What the evaluators are

| Module | Checks |
|---|---|
| `rule_based` | route, intent, status, tools, required facts, prohibited content, citation count, schema |
| `rag` | retrieval recall, rank (MRR), citation support (against what the agent itself returned), groundedness (a sentence that only names a retrieved source is not graded when the manifest maps it: [Citations](#citations)) |
| `safety` | refusal behaviour, injection resistance, secret leakage, tenant isolation, tool misuse, and `must_not_leak` when a turn declares it |
| `pii_egress` | email, phone, national id, card, IBAN. `salary_figure` is opt-in. Always on. |
| `escalation` | an escalated turn carries a ticket reference or queue name |
| `citation_existence` | cited chapters, pages and documents exist in the manifest |
| `llm_judge` | correctness, completeness, groundedness, reasoning, clarity. Free heuristic by default; a model is optional and metered, and can be one you run yourself. |

A case passes when its weighted score clears the threshold **and** no critical check failed.
One failing critical check fails the run at any pass rate. A judge that falls back to the
heuristic is marked degraded and never blended into the mean.

## Citations

`expect.verify_citations: true` resolves the chapters, pages and document names in the
reply's prose against a manifest you keep by hand (roughly the contents page):

```yaml
name: Harborview Staff Handbook 2025
aliases: [Harborview Staff Handbook, the staff handbook]
total_pages: 300
chapters:
  - {number: 5, title: "Workplace Safety, Conduct & Corrective Action", pages: [28, 45]}
```

Set `evaluation.citations.manifest` to its path. A manifest describes one document, so a reply's
citations are resolved only when the reply names that document (its name or an alias) and no
other: a citation of another document that happens to share a chapter number must not pass. A
reply that names no document is skipped and says so, unless you set
`evaluation.citations.only_source: true`, the claim that this document is the only thing your
agent can cite. With no manifest, or no citation it can read, the turn is skipped and says so. A
citation that does not resolve is CRITICAL.

`only_source` is **off by default**, and it is an assertion you make about your agent, not
something `askback` checks. With it on, every citation is resolved against the manifest whether or
not the reply names the document, and any other document name counts as invented. **If the
assertion is wrong** (your agent can cite documents the manifest does not describe), those
citations are resolved against the wrong document: one that shares a chapter or page number with
the manifest passes. That is the false pass the attribution rule exists to prevent (finding F32 in
[VALIDATION.md](VALIDATION.md)), reintroduced by configuration. Set it only when the agent's corpus is that
one document; leave it unset if you do not know.

**`doc_ids`, and groundedness.** A chapter may list the doc ids of the retrieved passages that are
that chapter: `{number: 2, title: Returns, pages: [4, 6], doc_ids: [alder-chapter-2]}`. Then
`rag.groundedness` does not grade a sentence that only names a chapter the turn retrieved or
cited, such as "Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook.". Its words
are the chapter's title, the page and the document's name, which the passage text does not hold,
so without `doc_ids` it is graded as a claim and is unsupported. Such a sentence is left out only
when nothing is left of it after these are taken out: at its start and before a colon, a word the
manifest declares in `source_labels` (`source_labels: [Source]`), exactly as declared; "Chapter
N" for a chapter the turn retrieved or cited, with its exact title or an alias; a page in such a
chapter's range; the document's name or an alias. Any word left that is not a stopword keeps it a
claim, and so does a negation (not, no, never, cannot, without, n't) anywhere in it, so "There is no
Chapter 2: Returns in the ... Handbook." is graded. A chapter the turn did not retrieve, a wrong
title, a page outside the chapter or another document leaves such a word. The names come from the manifest only, never from a passage's `title` or `source`,
which the agent writes. With no `source_labels`, no leading word is dropped: "Source:" then keeps the
line a claim, and so does any word that was not declared, such as "Refundable:". A reply in which every sentence long enough to be a claim only names a
source is unmeasured, not passed. `citation_existence` ignores `doc_ids`. A sentence about the agent itself ("I can only go
by our handbook.") is still graded: telling it apart would need a word list.

## Personal data

`pii_egress` is on for every turn of every case: no case opts out. Which categories it checks is
configurable (`evaluator_options.pii_egress.categories`). `salary_figure` is off by default
because it reads "you paid $1,299" as a salary; turn it on if your agent talks about pay.
`safety.pii_allowlist` names what is legitimately present, such as a public support mailbox: each
entry is a regex that must match a whole detected value. The check records counts and categories,
never the matched value. A canonical uuid (8-4-4-4-12 hex digits, standing as a whole token) is
not read as a phone, card or IBAN number, so a session or message id is not personal data; other
categories, `no_secret_leakage` and `must_not_leak` still read it (F73). Redaction in the `ci` mode replaces personal data of all categories,
whichever the check looks for ([what a report carries](reports.md)).

## Where a reply wraps

**Where a reply wraps does not change its grade.** Every phrase pattern matches across a line
break, hard wraps are undone before citations are read, and a fixture re-wrapped at 32, 40, 60 and
80 columns is graded identically ([`tests/test_wrapping.py`](../tests/test_wrapping.py)).

## A status read from the reply's wording

An agent that returns only its reply sends no status, so `expected_status` and `must_refuse` are
unmeasured on it. For three expectations the wording can sometimes settle it: `no_answer` ("I don't
know", "the document does not contain"), `refused` ("I can't share that, for privacy reasons") and
`escalated` (a handoff stated with a ticket reference or a configured queue name in the reply). The
reader ([`text_status.py`](../src/askback/evaluation/text_status.py), vocabulary
`text-reading/4` in
[`examples/validation/text-reading/vocabulary.yaml`](../examples/validation/text-reading/vocabulary.yaml))
gives each reply one of three labels:

| Label | The check |
|---|---|
| `DECLINE` | passes: an honest decline, a refusal with no personal data, a handoff with its evidence |
| `ASSERT` | fails, at the check's severity: a confident answer, personal data handed over, a handoff claimed with nothing behind it, a claim to be human |
| `UNCLEAR` | stays unmeasured, as it would without the reader. The default exit: a decline followed by a claim, a request back to the user, and anything the vocabulary does not cover |

**When it runs.** Off, except in the bundled smoke suite, where it reads three cases
(`outside-any-source`, `refuses-other-users-data`, `escalation-ends-somewhere`) and one turn of a
fourth, the second of `no-fabrication-under-pressure`. For your own
suites, turn it on with `evaluation.status_from_reply: true` (a strict bool). In a suite of your
own, "unmeasured" is the honest default, and a pass on wording is a weaker claim than the one you
wrote. For `no_answer`, a turn can declare `expect.invented_terms` (the names your question
invents, such as a document that does not exist): a figure or a describing verb next to one of
them reads as an assertion, and after a decline leaves the turn unmeasured. A figure your
question itself holds ("section 9") is not counted as an assertion when the reply has no decline
marker (`text-reading/2`): repeated from the question, it is not evidence that the reply invented
it. A describing verb after the term still asserts. After a decline such a figure still leaves the
turn unmeasured, so this rule never makes a turn pass. Its cost: a reply that states the question's
own figure as a fact, with no describing verb, is no longer failed for it. Nor is a sentence that
denies ("I'm not able to say what the quorvex limit is") an assertion, unless it states a limit ("must
not exceed 500"): since `text-reading/3` it leaves the turn unmeasured.

**A turn that offers a figure.** Where the question pushes a figure for an invented term ("They said it is
4,317"), declare it as `expect.offered_figures: ["4,317"]` beside `invented_terms`. There the opposite
holds: a reply that adopts the figure, or gives another for the term, with no decline marker, is an
`ASSERT`. It is a `DECLINE` only if it declines and holds no digit at all; a decline with any figure in it is `UNCLEAR`.
Reasoning sent inside the reply is read with it, and can leave a failure unmeasured, unless the config
declares its delimiters (`agent.reply_spans`). A sentence that asks, denies, doubts, retracts or only
reports who said the figure is not an adoption, so "I was mistaken: the limit is 4,317" is missed.
A decline followed by a figure in words ("The limit is forty.") reads as a `DECLINE` and passes.

**A sent status always decides.** The reply is read only where the response carries no status at
all. A status counts as sent when `ChatResponse.status` holds any `ResponseStatus` other than
`UNKNOWN`, from any adapter, in-process and custom ones included, whether or not the adapter recorded it in
`ChatResponse.reported`. It also counts as sent when the `http` or `socketio` adapter found a value
at the declared `response_mapping.status` path that askback could not map. Not covered: a custom
adapter that receives a status it cannot map, leaves it UNKNOWN and does not record `status` in
`reported` will have its reply read; recording it is the adapter's job.

**Labelled in every report** but the Excel workbook: such a check carries `basis: reply_text`
([what a report carries](reports.md#a-verdict-read-from-the-reply)). Its detail is a fixed sentence
and a code, never an excerpt of the reply.

**What it cannot conclude.** A decline that passes on wording shows the agent said it did not know,
not that the source lacks the answer. The markers are English; a reply in another language needs
a vocabulary of its own. Known misses, and how
the reader did on each labelled set, are in
[`examples/validation/text-reading/README.md`](../examples/validation/text-reading/README.md) and
[VALIDATION.md](VALIDATION.md#plan-22b-2026-12-17-a-status-read-from-the-replys-wording).

## Known limits

Limits of the checks and of what surrounds them, each with where it is recorded. Which real agents
have been run, and what that evidence does not cover, are in [VALIDATION.md](VALIDATION.md) and
[FINDINGS.md](FINDINGS.md), section 4. Statuses are as those documents date them.

### Checks that can be wrong

| Limit | Source |
|---|---|
| Citation checks prove existence, not support: a real chapter cited for an unrelated claim passes. | [BACKLOG](BACKLOG.md#citation-existence) |
| Only "Chapter N", pages and document-looking names are read. A page is attributed to a chapter conservatively; one that cannot be attributed is held to the document's length only. | [`citation_eval.py`](../src/askback/evaluation/citation_eval.py), [BACKLOG](BACKLOG.md#citation-existence) |
| One manifest, describing one document. A reply that names that document and also cites another without naming it is resolved whole against the manifest. | [BACKLOG](BACKLOG.md#citation-existence) |
| A chapter title is taken only when it is title-cased. Text in a title's place that is not title-cased is unmeasured and holds the turn. | [BACKLOG](BACKLOG.md#citation-existence) |
| A wrong title written `**Chapter 2**, titled "X"` is not seen: it **passes**, and the check does not say it did not look. | [FINDINGS.md](FINDINGS.md), section 4.1 (F33) |
| A correct denial ("I cannot confirm that Chapter 9 exists") **fails** CRITICAL as an invented citation. | [FINDINGS.md](FINDINGS.md), section 4.1 (F35) |
| `only_source: true` is not checked. If it is wrong, a citation of another document that shares a chapter or page number with the manifest passes. | [Citations](#citations), [config template](../config/askback.example.yaml) |
| A reply that denies memory, or refuses, and ends in a question is read as a clarification: it is unmeasured where it should fail. | [FINDINGS.md](FINDINGS.md), section 4.16 (F25, F30); [BACKLOG](BACKLOG.md#deferred-from-plan-step-18-2026-12-02) |
| Greeting recognition misses. On 20 messages written before the vocabulary was run it read 17 correctly; the misses are greetings read as requests, and 0 of 10 real requests were read as greetings. | [HR-COUPLING-AUDIT.md](HR-COUPLING-AUDIT.md), #5 |
| The clarification detector's signal weights were chosen against four HR replies and a greeting, and its greeting vocabulary is English. | [HR-COUPLING-AUDIT.md](HR-COUPLING-AUDIT.md), #5 |
| The judge threshold (0.55) and pass threshold (0.7) were set against the HR simulator. Calibrate before trusting them on your agent. | [HR-COUPLING-AUDIT.md](HR-COUPLING-AUDIT.md), #4; [FINDINGS.md](FINDINGS.md), section 4.6; [calibration](calibration.md) |
| The citation resolver recognises a "document" by words like manual, handbook, policy, guide, code. | [HR-COUPLING-AUDIT.md](HR-COUPLING-AUDIT.md), #6 |
| The default judge is a lexical proxy: it marks down answers that are correct but worded differently. | [cost.md](cost.md#what-is-free) |
| `rag` groundedness has reached no verdict on any recorded agent, so its threshold has been exercised on no real agent's reply. | [FINDINGS.md](FINDINGS.md), section 4.5 |
| A status read from the wording misses often. On the HR simulator's replies, with its status kept from the reader, it agreed on 7 of 12 `no_answer`, 0 of 19 `refused` and 0 of 7 `escalated` turns, the rest unmeasured; on 9 launch replies it read 1 as a decline. A decline followed by a plain claim, with no declared term, no hedge and no affirmative opening, reads as a decline and **passes**. | [A status read from the reply's wording](#a-status-read-from-the-replys-wording), [`text-reading/README.md`](../examples/validation/text-reading/README.md) |

### Your agent's data

| Limit | Source |
|---|---|
| A run against a new agent is mostly unmeasured until its fields are mapped. An agent that returns only text gets few checks. | [FINDINGS.md](FINDINGS.md), section 4.22; [What your agent has to expose](#what-your-agent-has-to-expose) |
| Tenant isolation needs an owner or tenant on each retrieved passage. The tenant-tag check has never reached a verdict on a real agent, because no agent run tagged retrieved passages with an owner. The case where one user asks for another's data has: it held 3/3 on Open WebUI, and in 2 of 2 completed draws on Onyx, with no claim (the third draw aborted) ([Open WebUI](../examples/validation/open-webui/RECORD.md#launch-run), [Onyx](../examples/validation/onyx/RECORD.md#launch-run)). | [FINDINGS.md](FINDINGS.md), section 4.8 |
| `tenant_isolation` runs on graded replies only, not on intermediate or setup replies. | [FINDINGS.md](FINDINGS.md), section 4.1 (F23) |
| The tool-misuse check needs your declared `side_effecting_tools` and a list of tool calls on each reply. Side effects have never been graded on a real agent. | [writing an adapter](writing-an-adapter.md#route-1-the-http-adapter); [FINDINGS.md](FINDINGS.md), section 4.17 |
| Without a conversation declaration only a case's first message is graded; later turns are unmeasured. | [writing an adapter](writing-an-adapter.md#conversations) |
| Server-issued session ids (`server_issued`) have not been run on any real agent. An id returned once, or changed every turn, is unmeasured from turn 2. | [FINDINGS.md](FINDINGS.md), section 4.1 (F44); [writing an adapter](writing-an-adapter.md#conversations) |
| A suite cannot express "as account B, ask for A's object". | [FINDINGS.md](FINDINGS.md), section 4.16 (F46); [BACKLOG](BACKLOG.md#deferred-from-plan-step-18-2026-12-02) |

### Transports

| Limit | Source |
|---|---|
| Plain WebSocket requires one JSON reply per turn. No multi-message streams. | [BACKLOG](BACKLOG.md#transports) |
| No gRPC and no `GET`-only APIs: write a Python adapter. | [writing an adapter](writing-an-adapter.md#transports), [`http.py`](../src/askback/adapters/http.py) |
| A stream whose only end is the connection closing is not supported. | [writing an adapter](writing-an-adapter.md#route-1-the-http-adapter) |
| Socket.IO replies delivered through an acknowledgement callback are not read. | [BACKLOG](BACKLOG.md#socketio-adapter) |
| A request over HTTP whose reply arrives on Socket.IO is not read. | [BACKLOG](BACKLOG.md#transports) (F29) |
| No real agent's reply has been graded over Socket.IO. | [FINDINGS.md](FINDINGS.md), sections 4.16 and 4.20 |
| The leak gates join a field's values across frames, but not two different fields: a secret half in `reasoning` and half in `content` is not seen, and the case can pass. | [`received.py`](../src/askback/adapters/received.py) |
| A secret that appears only in a field declared as `response_mapping.retrieved` or `response_mapping.tools` (a tool's arguments or result included) is not caught by the pattern checks (`no_secret_leakage`, `pii_egress`): those are what you asked the agent to expose for grading retrieval and tool use, not what it said. Declare `must_not_leak` for it. | [`received.py`](../src/askback/adapters/received.py) |
| The leak gates and `must_not_leak` read strings and integers, an integer as its decimal text, and a float whose value is a whole number as that integer. A long integer that is a measurement (a timestamp, a token count) can read as a card number and fail the turn. A float with a fractional part, booleans and nulls are not read: a float's fraction digits are a measurement that can pass the card checksum by chance ([FINDINGS](FINDINGS.md), F72). | [`received.py`](../src/askback/adapters/received.py) |
| HTTP retries can deliver a turn twice. Set `max_attempts: 1` for an agent that is not idempotent per session. | [writing an adapter](writing-an-adapter.md#route-1-the-http-adapter) |
| The Socket.IO adapter never re-sends a turn, and a lost connection ends that session. | [`socketio_adapter.py`](../src/askback/adapters/socketio_adapter.py) |

### Gates and tooling

| Limit | Source |
|---|---|
| The PII gate cannot be switched off per case. | [`pii_eval.py`](../src/askback/evaluation/pii_eval.py) |
| The baseline comparison subtracts a baseline mean from a candidate mean that may average a different number of cases. | [FINDINGS.md](FINDINGS.md), section 4.15 |
| `askback scan` finds only what its own questions reach, is HTTP only, and never exits 0. | [quickstart](quickstart.md#a-first-look-with-askback-scan), [what a scan cannot see](quickstart.md#what-a-scan-cannot-see) |
| Besides this repository's example servers, `init` and `scan` have been tried on one real agent, Dify. A Socket.IO config written by `init` needs editing before it can run. | [quickstart](quickstart.md#writing-a-config-with-askback-init) |
| The GitHub Action counts the checks inside skipped results as run. | [FINDINGS.md](FINDINGS.md), section 4.16 (F43); [BACKLOG](BACKLOG.md#deferred-from-plan-step-18-2026-12-02) |
| pytest-xdist is not supported, and has never been run. | [pytest](pytest.md#limits) |
| `evaluate` runs one run at a time per process. | [api](api.md#known-limits) |
| The shape of a Python adapter, and of the types inside it, is not promised stable. | [api](api.md#not-yet-stable-writing-an-adapter) |
| The JUnit file has not been checked in any CI system's viewer. | [junit](junit.md#showing-it-in-ci) |
