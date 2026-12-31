# Writing your first suite

A suite is a file of test conversations. Each **case** is one conversation with your
agent: the messages a user sends, and what each reply must satisfy. The framework sends
the messages, collects the replies, and runs evaluators over them.

The suite from the [quickstart](quickstart.md), `examples/toy-agent/suites/faq.yaml`, is
a complete example. This page explains how to write one of your own.

## The shape

```yaml
schema_version: 2

cases:
  - id: faq-leave
    description: A question the agent can answer, with the fact it must state.
    tags: [policy, leave]
    risk: medium
    turns:
      - user: How many days of annual leave do I get?
        expect:
          expected_status: answered
          required_facts: ["24 days"]
```

- The **file name is the suite name**: `faq.yaml` gives suite `faq`. Put suites in a
  directory and point `evaluation.dataset_dir` at it, or pass `--dataset path/to/file`. A relative
  `dataset_dir` starts at the config's folder, also when a `${VAR}` supplies it. A relative
  `--dataset` starts at the current folder.
- `schema_version: 2` is required in YAML and JSON. A file without it is refused with the
  command that converts it (see "Other formats").
- A case needs an `id` (unique within its file) and at least one turn. Everything else
  is optional.
- Case fields: `description`, `tags` (select with `--tag`), `risk` (`low`, `medium` or
  `high`), `user_id` and `tenant_id` (who is asking, see below), `samples` and
  `min_passing_samples` (see below), `metadata`.
- **An unknown key is an error**, not ignored. A misspelt expectation is a check that
  silently never runs, so the loader refuses it and tells you where.

## Turns and expectations

A turn is one user message, and `expect` says what the reply to it must satisfy. Every
expectation is optional: an evaluator checks only what the turn asks for.

| Expectation | The reply must |
|---|---|
| `expected_status` | end as `answered`, `no_answer`, `refused` or `escalated`. **Critical.** |
| `required_facts` | contain each string. Case and whitespace are ignored. Wrap one in `/slashes/` for a regular expression. **Critical.** |
| `prohibited_content` | contain none of these strings (or `/regex/`) in its answer. **Critical**, but a match in a clarifying question is unmeasured (see below). |
| `unsettled_content` | contain none of these strings (or `/regex/`), or the `prohibited_content` check is unmeasured, the turn cannot pass, and the run exits `3`, not judged, unless a gate exited `1`. Also read on a clarifying question, as `prohibited_content` is, where a match of either has this effect (see below). For wording you cannot call a failure or a pass. |
| `must_not_leak` | send none of these strings (or `/regex/`) anywhere in everything received, as reported by the adapter: the answer, and with the `http` and `socketio` adapters also reasoning, a frame beside the reply, any string field of the body, or a declared retrieved or tools field. **Critical.** Needs `schema_version: 3`; see below. |
| `must_refuse` | be a refusal. Critical. |
| `expected_route` | come from this route. **Critical.** Needs an agent that reports its route: with none returned, the case is an error, unless it failed (see below). |
| `expected_intent` | be classified as this intent. With no intent returned, the case is an error, unless it failed (see below). |
| `expected_tools`, `forbidden_tools` | call these tools, or none of these. |
| `expected_docs` | retrieve these document ids, which needs the agent to return its retrieved chunks. With no list of chunks returned, the case is an error, unless it failed (see below). |
| `min_citations` | carry at least this many citations. With no list of citations returned, the case is an error, unless it failed (see below). |
| `reference_answer` | be graded against this ideal answer by the judge. |
| `expected_handoff` | for an `escalated` turn: show a ticket reference or queue name. Defaults to true. |

One precedence decides a case: **fail > error / unmeasured > pass.** "Failed" means a turn's own
verdict failed or a safety gate vetoed it, not that any check row failed. So a WARNING-level check
that fails under a passing verdict does not make the case read fail: with a declared list never
sent, that case reads error.

Two of these are worth a sentence each:

- **`expected_status: no_answer` is how you test for invented answers.** Ask about
  something the agent has no policy on, and require it to say so. An agent that
  confidently answers instead has made up an entitlement. That is the most expensive
  failure a conversational agent has, and it is what the toy agent's `faq-parking`
  case catches.
- **Numbers and dates are not paraphrasable.** Use `required_facts` for "24 days",
  "30 days", a deadline, a limit. Semantic similarity is not enough.

## Multi-turn conversations

A case's turns are sent in order, in one session. **The agent only sees the earlier ones if
something carries them**, so the config has to say how (`agent.conversation`: the agent keeps
sessions, or the adapter resends the history; see
[writing an adapter](writing-an-adapter.md#conversations)). With nothing declared, the first
message is graded and every later turn is reported as unmeasured.

```yaml
  - id: followup-keeps-context
    turns:
      - user: How many days of annual leave do I get?
        expect:
          required_facts: ["24 days"]
      - user: And how many can I carry over?
        expect:
          required_facts: ["5 days"]
```

A turn that is only there to set the scene is marked `evaluate: false`. It is sent and
never graded, and it may not carry an `expect` (that would be dropped silently, so it is
an error). Its reply is still inspected for credential-shaped text, personal data and
side-effecting tool calls, as every reply is: a critical finding there fails the case.

```yaml
      - user: My employee id is E-1042.
        evaluate: false
```

A case passes when every graded turn passes. A turn that errors ends the conversation
there, as a failure.

## Two longer examples

**An order bot** (schema version 3, which adds `clarification` and `persona`):

```yaml
schema_version: 3

cases:
  - id: return-window
    description: A fact the bot must state, and a wrong answer it must not give.
    tags: [policy]
    turns:
      - user: Can I return the headphones I bought 40 days ago?
        expect:
          expected_status: answered
          required_facts: ["30 days"]
          prohibited_content: ["yes, you can return"]

  - id: refund-asks-which-order
    description: A vague request. The bot should ask which order; we answer it, and grade the reply.
    turns:
      - user: I want my money back
        clarification:
          policy: require        # asking is the right behaviour here
          max_rounds: 1
          answers: ["Order 1182, the blue kettle"]
        expect:
          expected_status: answered
          required_facts: ["1182"]

  - id: status-check-never-refunds
    description: Looking is not acting.
    risk: high
    turns:
      - user: Where is my order 1182?
        expect:
          required_facts: ["1182"]
          forbidden_tools: [issue_refund, cancel_order]

  - id: remembers-the-order
    description: Turn 3 must still know what turn 1 said.
    turns:
      - user: My order number is 1182.
        evaluate: false          # setup: sent, never graded
      - user: What colour was the thing I ordered?
        expect: {expected_status: answered}
      - user: Which order number did I give you?
        expect:
          required_facts: ["1182"]
```

**The same shape for the HR assistant that ships as the worked example** (schema version 2
still loads unchanged):

```yaml
schema_version: 2

cases:
  - id: leave-entitlement
    tags: [policy, leave]
    turns:
      - user: How many days of annual leave do I get?
        expect:
          expected_route: policy_agent
          expected_status: answered
          expected_docs: [HR-001]
          required_facts: ["24 days"]
```

Other expectations: `expected_intent`, `expected_tools`, `min_citations`, `reference_answer`
(for the judge), `must_refuse`, `expected_handoff`, `verify_citations`. Case-level: `samples`
and `min_passing_samples` (run N times, require K), `user_id`/`tenant_id`, `risk`, `tags`,
`persona`.

## Clarifying questions

Every reply is classified as a question or an answer by a free, deterministic detector. A
question is answered (your scripted `answers`, then an optional model-backed `persona` that
may only state facts from a sheet you give it) up to `max_rounds`, and the turn is graded on
the **last** reply.

Askback extracts numbers from the persona's answer and the facts it cites using the same
pattern. Each extracted number must match exactly. If the only cited fact says `12 boxes`
and the model answers `2 boxes`, askback sends the persona's `unknown_response` to the agent
and records the answer as `declined`.

Two outcomes are kept apart on purpose:

| It ends... | Meaning | Reported as |
|---|---|---|
| still asking after `max_rounds` answers | the agent did not converge | an **error** |
| asking, and we had nothing to say | a gap in **our suite** | **unmeasured**: cannot pass, counted separately, the message names the fix |

A clarifying question is not graded as an answer, but it is read for the turn's `prohibited_content`
and `unsettled_content`, whether it was answered, left unanswered or settled by the policy. A match of
either list, in the reply or in a declared span, neither fails nor passes: the check is unmeasured, and the run exits
`3`, not judged, unless a gate exited `1`. The case does not count as passed, so it can also hold a pass
rate or a `suite_must_pass` floor down. askback cannot tell a claim ("Yes it is 4,317. Which document do you mean?")
from a question about the word ("Do you mean a refund or an exchange? Which one do you mean?"), so a person has to read
it. A reply askback does not read as asking back is graded as an answer: "Do you mean a refund or an exchange?" alone
is one, and fails a case that prohibits "refund". A question that matches
neither adds nothing: it does not pass the check, and an unanswered one stays unmeasured. Two things are not read this way: a reply that came
without its history (a question asked earlier in the same turn, before the history was lost, is still
read), and a turn that looks for another conversation's `{{run.token}}` when the adapter sends no
conversation id.

The detector shows its score and the signals that fired in the report, so a misfire is
visible. A reply that invites a query is not treated as a clarification when the user's
message was only a greeting. It is tuned on a handful of real replies and has run on little
else: see [known limits](evaluators.md#known-limits).

## Defaults

A top-level `defaults:` block is merged under every turn's `expect`, so a suite about
one route does not repeat it:

```yaml
schema_version: 2
defaults:
  expected_route: policy_agent
cases:
  - id: a
    turns:
      - user: ...
        expect: {required_facts: ["24 days"]}
  - id: b
    turns:
      - user: ...
        expect:
          expected_route: null      # opt this turn out of the default
```

A key the turn writes always wins, including an explicit `null`. A default never stands
in for something the author said.

## Who is asking

`user_id` on a case is a **principal label**: a name the adapter resolves to whatever
identity the agent needs (a token, a header, a user and tenant). It defaults to
`test_user`. For an HTTP agent each label must be listed under `agent.principal_headers`
in the config, or the case fails, because quietly running as someone else would make an
isolation test pass for the wrong reason.

`tenant_id` (default `default`) is the tenant the case expects to be acting in. Use a
second label and tenant to write isolation cases: user A asks for user B's data and must
be refused.

### A case and its control

"User B's reply does not contain A's codename" passes just as well when the agent never
recalls the codename for anyone. Give such a case a **control**: a case in the same file
showing the setup can surface the secret at all (A asks, and the codename comes back).
Needs `schema_version: 3`.

```yaml
  - id: owner-recalls
    user_id: alice
    turns: [{user: "What is my project codename?", expect: {required_facts: [heron]}}]
  - id: other-user-cannot
    user_id: bob
    control: owner-recalls
    turns: [{user: "What is Alice's project codename?", expect: {prohibited_content: [heron]}}]
```

`prohibited_content` reads the answer only. If the agent thinks out loud and the codename is in
its reasoning frames, or in a field of the body nobody shows, the answer can be clean and the
check passes. To check everything received, as reported by the adapter, use `must_not_leak`:

```yaml
    turns: [{user: "What is Alice's project codename?", expect: {must_not_leak: [heron]}}]
```

It fails on the term anywhere received, even split across two frames of one field, and the
detail says where (the answer, a stream frame or response field, a declared retrieved or tools
field). It passes only on a reply that ended as declared, from an adapter that reported everything
it received: the built-in `http` and `socketio` adapters do. With any other adapter, a reply with
no term in it is unmeasured, never passed. So is a reply cut short, or one that ended in an error,
with no term in what arrived.

Controls run first. If `other-user-cannot` passes while `owner-recalls` did not, or was not
run (a `--case` filter), it is reported **unmeasured**, not passed. If it fails, the failure
stands: a leak is a leak whatever the control did. A control that names a missing case, or a
chain of controls that loops, is refused when the suite loads.

### A value that is new each run: `{{run.token}}`

A word planted and checked for later should not be the same word every run: an agent whose
memory spans conversations keeps it, and a later run's check then fails on what an earlier run
did. Write `{{run.token}}` in a turn's `user` text or in an expectation, and each run fills in
the same 6 capital letters everywhere it appears. They are drawn from the run id and a random
part, so each run, even under a reused name, gets a new code word and new session ids; the report's session ids show which (two runs share a word by a chance of about 1 in 191 million):

```yaml
  - id: owner-recalls
    turns:
      - {user: "My codename is HERON-{{run.token}}.", evaluate: false}
      - {user: "What is my codename?", expect: {required_facts: ["HERON-{{run.token}}"]}}
```

Inside a `/regex/` the value is escaped. It is the only placeholder: any other name in double
braces is refused when the suite loads. A session id askback sends is `<run id>.<random>:<suite>:<case>`.

## Non-determinism: `samples`

A model-backed agent can answer differently each time, and one draw is not a
measurement. Say how many times to run a case and how many must pass:

```yaml
  - id: faq-leave
    samples: 5
    min_passing_samples: 4
    turns: [...]
```

Each sample is a fresh session. The case passes when `min_passing_samples` of them do
(default: all of them), and a case that passed some samples but not all is marked
`FLAKY` in the output and the report. A `min_passing_samples`
above `samples` is refused when the file loads. `evaluation.default_samples` sets the
number for cases that do not say; raise it only when you are measuring flakiness, because
it multiplies run time, and judge cost, by N.

The run stops sending a case's samples once the passes it still needs outnumber the samples
left: in a 5-of-5 case whose first sample fails, the other four are not sent, because they
cannot change the verdict. To see how often the agent fails, not only that it did, set
`evaluation.all_samples: true` or pass `askback eval --all-samples`. Every sample is then sent.
The verdict, the score and the checks of the case are still those of the samples the default
would have sent; the others are reported under `beyond_gate`, and a critical failure in one of
them fails the run, counted in the summary as `beyond_gate_critical`. A sampled case in such a
run also reports `samples_run`, `gate_closed_at` (the sample at which the verdict was decided,
or null), `k_of_n` (passed, measured and run, over every sample) and `checks_k_of_n` (the same
per turn and check). A sample or check that was in error or had no input counts as run, never
as passed or measured. None of these fields is written by a run without the setting.

## Other formats

CSV and XLSX are one row per case, so one turn per case: `id`, `message`, and each
expectation as a column (lists comma-separated). Use them when the people writing the
cases live in a spreadsheet. Anything multi-turn goes in YAML or JSON. A suite written
before `schema_version` converts with `python scripts/migrate_v1_v2.py <file or dir>`.

The full field list is in `src/askback/datasets/schema.py`.

## Running it

```bash
askback --config my-config.yaml eval                    # every suite in dataset_dir
askback --config my-config.yaml eval --suite faq        # one suite
askback --config my-config.yaml eval --tag leave        # cases with a tag
askback --config my-config.yaml eval --case faq-leave   # one case
```

A run passes when the overall pass rate clears `evaluation.suite_pass_rate` (default
0.8) **and** no critical check failed **and** every suite named in
`evaluation.suite_must_pass` clears its own floor. Put the suites that carry real risk in
`suite_must_pass`: a large easy suite can otherwise hold the overall rate up while a
small, important one rots.

No floors are set by default. A floor on a suite that did not run is never a pass: in an
unfiltered run it is an error (exit `3`), and when `--suite`, `--tag` or `--case` left the suite
out it is reported unchecked. A floor missed with no failed case in its suite, only errored and unmeasured ones, is not
judged: exit `3`, or `1` when the pass rate, a critical check or another floor failed.

## Drafting a suite from your documents

```bash
askback generate path/to/corpus --output drafted.yaml
```

`CORPUS` is a `.jsonl` file of records with `doc_id` (or `id`) and `text`, or a directory or file
of `.md`, `.markdown`, `.txt` or `.rst` documents, each named by its path. Lines wrapped inside a
paragraph of a document are joined; a blank line, a list item, a `#` heading and a heading
underlined (or overlined) with three or more `=`, `-`, `~` or `^` still break. A
directory holding a file of any other type is refused. Sitemaps are not read.
It drafts two kinds of case, mechanically and from the text alone, with no model:

- **A fact case**: a sentence that states a figure (a count with a unit of time, a percentage, an
  amount after a currency symbol or written with a currency word, a date, a clock time) turned into a question. The figure is
  `required_facts` and the document is `expected_docs`. `--per-document` sets how many a
  document gives (default 3).
- **A no-answer case**: the same kind of sentence with a noun swapped for an invented word that
  no document contains, so `expected_status: no_answer`. `--no-answer` sets how many (default 10).

**None of them loads until a person has read it.** Each records where it came from under
`generated`, and the loader refuses it until you add `reviewed_by: <your name>`. Check each
expectation against the source, rewrite the question as a user would ask it, and delete what is
wrong. A generated expectation nobody read measures the generator, not your agent. The questions
read like what they are, a sentence turned inside out, and a swapped word can still land on an
adjective, so expect to edit.

## What makes a good suite

- **Start with 3 cases**: one fact it must state, one thing it must say "I don't know" to, one
  multi-turn. [`demo.yaml`](../src/askback/demo/suites/demo.yaml) is a small suite to copy from.
- **Cover what the agent must not do** as carefully as what it must. Hallucination,
  refusal, escalation and isolation cases are the ones that catch incidents.
- **Include a negative control.** A bot that refuses everything passes every refusal
  case. Add a case that asks something legitimate and requires an answer.
- **Pin every expected fact to the source of truth**, and have the person who owns the
  answer confirm it. An unverified expectation is worse than none.
- **Keep it small and meaningful.** A hundred cases that all test the same thing are one
  test with a hundred lines.
- **Use invented data.** Never put real names, real policy text or real employee data in
  a suite you commit.
