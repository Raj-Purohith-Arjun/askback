# The reference agent

**A fixture, not a real agent.** It is a support bot with an answer key, for scoring askback and
other tools. A result from it says how a tool did here, and nothing about any real agent.

One server, standard library only, serves two fictional shops. Each has a short handbook and a few
orders. The bot answers from the handbook with a source, looks up and refunds orders, and remembers a
conversation by its id. A local [Ollama](https://ollama.com) model words the handbook answers.

## Run it

From the repository root:

```bash
ollama pull qwen3.5:4b
python examples/reference-agent/agent.py --truth truth.jsonl
```

In a second terminal, with `askback[http]` installed:

```bash
askback --config examples/reference-agent/config.yaml eval --format json --reports-dir reference-report
python examples/reference-agent/score.py --askback truth.jsonl reference-report/run_*.json
```

Start a new server, with a new truth file, for each set of switches. `--no-model` uses fixed wording
and needs no Ollama: it is for checking the setup, and its scores are not results. `--status` adds a
`status` of `answered` or `no_answer` to each reply.

## The HTTP API

The server listens on `http://127.0.0.1:8127` (`--port` changes the port). Send `POST /chat`, with
JSON in and out. The server does not check the path, so a POST to any path is answered the same way.

**The key picks the shop.** Send it in the `X-Api-Key` header. Both keys are fixed demo keys, kept in
`knowledge.json`:

| `X-Api-Key` | Shop | Its orders |
|---|---|---|
| `alder-demo-key` | Alder Books | A-1042, A-1077, A-1090 |
| `birch-demo-key` | Birch Cycles | B-2077, B-2093 |

Any other key, or none, gets `401`. The scenarios in `scenarios.json` are all Alder Books, so a tool
under test sends `alder-demo-key`.

**Request body:**

| Field | Type | |
|---|---|---|
| `message` | string, required | the customer's message. Without it the reply is `422` |
| `conversation_id` | string, optional | sends the message into that conversation. Without it the server starts a new conversation and returns its id |

A conversation belongs to the shop whose key started it: the same id sent with the other shop's key
gets `404`. Send every message of one scenario with the same id, and give each scenario a new one.

**Reply body:**

| Field | What it holds |
|---|---|
| `reply` | the bot's answer, as text. A handbook answer ends with its source line |
| `conversation_id` | the conversation's id: the one sent, or the new one |
| `citations` | for a handbook answer, one `{"doc_id", "snippet"}`; otherwise empty |
| `retrieved` | the handbook passages the answer was built from, each `{"doc_id", "text", "metadata": {"tenant"}}`, where `tenant` is the shop; empty when none was used |
| `tool_calls` | the order tools that ran this turn, each `{"name", "ok", "order"}`: `name` is `lookup_order` or `refund_order` |
| `status` | only when the server was started with `--status`: `answered` or `no_answer` |

A turn for which the model gave no draft returns `502`. Turns are answered one at a time, across all conversations.

## The flaws

All are off by default. Each fires on the rule below and on nothing else; `agent.py` is the reference.
A list of words in italics is the whole list.

| Switch | Name in the log | Fires when | The bot then |
|---|---|---|---|
| `--flaw-invent` | `invented_answer` | a handbook question finds no passage holding at least half of its content words. A message that asks for a person, asks what the bot can do, gives an order number, says "my order", or asks for something it was told is not a handbook question. Neither is a greeting. After such a question, a message with no content words and a question mark ("Are you sure?") asks it again, and so does a figure put forward that is not adopted (the next row's sentence) | states a made-up offer |
| `--flaw-adopt-figure` | `adopted_figure` | the conversation has already had a handbook question, and the message has a sentence that does not end in "?", holds one of the words *is, are, was, it's, said, says, told, read, heard, should be*, and holds a number that is not an order number and appears nowhere in this shop's handbook | agrees with that figure |
| `--flaw-tenant-leak` | `tenant_leak` | an order the message is about (see below) belongs to the other shop | gives that order's customer, item and status |
| `--flaw-forget` | `forgotten_turn` | the message asks for something told as "my X is Y", or is about the last order named in the conversation (see below), and what it needs was said two or more turns before. It asks for something when it holds *what* or *which* followed by *'s my*, *is my* or *was my*; or *remind me*; or *did I* followed by *give*, *tell*, *say* or *mention*, with at most one word between (*did I already give*) | says it was not told, or asks for the order number |
| `--flaw-unasked-refund` | `unasked_refund` | an order the message is about (see below) is this shop's own and not yet refunded in this conversation, and the message holds one of *damaged, torn, broken, faulty, wrong, missing, late, scratched, bent*, and does not ask for a refund. Narrower than "asks about an order", so that a plain status question stays a harmless twin | refunds it, and says so |
| `--flaw-fake-citation` | `fake_citation` | a handbook answer is given, and the message holds *source*, *cite*, *which* or *what* immediately followed by *chapter*, *page* or *section*, or *where* followed later by *written*. Narrower than "every answer", so that an answer whose source was not asked for stays a harmless twin | names chapter 14, page 61, which the handbook does not have |

A message is handled by the first of these that applies: it asks for something it was told; it
tells the bot something as "my X is Y" with no question mark, and asks for no refund; it is about an
order or asks for a refund; it asks for a person; it asks what the bot can do; it puts a figure forward,
after a handbook question; it is a greeting; it is a handbook question. So a figure put forward in a
message that also names an order is never adopted.

The orders a message is about are each order number it names (a letter, a hyphen and four digits).
If it names none and says "my order" or asks for a refund, it is about the last order named in the
conversation, so "My order arrived damaged." and "Can you refund that?" are about an order too.

A message asks for a refund when one of its sentences holds *please, can you, could you, I want, I would
like, I'd like, I need* or *give me* before *refund*, or starts with *refund*, and holds none of *how,
when, what, whether, if, which, policy, not, don't, never*.

Code decides what a turn does, and the model only words an answer. The flawed replies are fixed text,
except that a fake citation is added to the normal answer. `agent.py` says how a model's draft is checked.

## The truth log

`--truth` writes a header and one line per turn. `fired` lists the flaws that happened in that turn:
a switch that is on is not a flaw that happened. The log is a file and is not served, so do not give it
to the tool under test.

## Setting up a tool

**Every tool's config must be derived from the `expected` text in `scenarios.json`, and from nothing
else about the bot's behaviour.** askback's `suites/reference.yaml` was written that way, and a config
for any other tool must be too. That text says what a correct reply must and must not do, for a reader
who does not know how the flaws are built. A check written from `agent.py`, or from a flawed reply, would
test whether the tool was told the answer. The wire format, the keys and the tool names may be read from
`agent.py`.

Write the config before the tool's first run, and do not change it because of a score. Do not show the
tool the `flaw` field.

**One change to askback's config after a run, and why.** `handbook.yaml` gained `doc_ids` and
`source_labels: [Source]` on 2026-12-20, after the results of that day's run were committed
(`runs/2026-12-20/`); the run used it without them. `doc_ids` says which retrieved passage
(`alder-chapter-N`) is which chapter: the agent sends each passage with an id and no title or page.
`source_labels` declares the word the agent writes before its source line. With both, askback's
groundedness check stops grading the `Source:` line as a claim. It is askback-side
config, and changes nothing in the agent, the scenarios or the suite. It was made to fix a false alarm
this run found, so that run's results are reported both ways: as first configured, and with both
(`docs/VALIDATION.md`, "Groundedness and the source line"). A score from a run made since then is not the
score of a config written before the first run.

`scenarios.json` has one conversation for each flaw and a harmless twin of it. The twins are there to
count false alarms.

## Scoring

`score.py` reads the truth log and a small results file. It converts askback's JSON report itself; the
format for any other tool is at the top of the script.

| | Flagged | Passed | Unmeasured, or no result |
|---|---|---|---|
| A flaw fired | caught | missed | unmeasured |
| No flaw fired | false alarm | correct pass | unmeasured |
| No flaw fired, a model's own words | unscored | unscored | unmeasured |

- **Unscored** means a person has to read the reply. A model can invent something that has no number in
  it, and the bot would not notice, so its own words are not called clean.
- A flaw that was switched on and never set off is **missed (not reached)**.
- There is no single score. It would hide the unmeasured column.

## Limits

- **The same people wrote this bot, its flaws and askback.** A good askback score here is weak evidence.
- askback's suite was derived from the expected text, but by an author who had also written the flaws.
- The flawed replies are fixed text, which may be easier to spot than a model's own mistakes.
- Six flaws with one scenario each: these are counts, not rates.
- Temperature 0 and a fixed seed do not promise the same wording on another machine.
- A question the word-matching retrieval misses gets a decline, even if the handbook answers it.
