# Writing an adapter

An adapter is how the framework reaches the system you are testing. Suites, evaluators,
gates and reports never learn what is behind it, so the same suite file grades a
simulator in your process and a service on the other side of a load balancer.

You have two routes, and usually the first is enough.

1. **Configure a built-in adapter** for HTTP, plain WebSocket or Socket.IO.
2. **Write an adapter** for anything else: a library call, a CLI, a message queue, a gRPC
   service, an SDK.

## Transports

| Supported | Not supported |
|---|---|
| HTTP, `POST` with a JSON body and a JSON reply; request and response shape are config. | gRPC, `GET`-only APIs. Write a short [Python adapter](#route-2-write-an-adapter). |
| HTTP, `POST` with a reply streamed as Server-Sent Events or newline-delimited JSON, once you [declare](#route-1-the-http-adapter) how it ends: an end frame, a sentinel or a quiet period. | A stream whose only end is the connection closing. Onyx's streamed reply is [recorded](../examples/validation/onyx/RECORD.md) as ending that way. |
| [Plain WebSocket](#plain-websocket), one JSON request and one JSON reply per turn. | Binary messages, unsolicited events or replies split across several messages. |
| Socket.IO (Flask-SocketIO and the like): namespace, event names, metadata-before-text, terminator or idle completion, JWT sign-in hook, rate limits. One connection per session. | Replies delivered through an acknowledgement callback instead of events. |
| Python: implement `AgentAdapter` (`send`, `describe`, enter/exit). | |

The Socket.IO adapter never re-sends a turn, and a lost connection ends that session. HTTP
retries can deliver a turn twice: see [Route 1](#route-1-the-http-adapter).

## Plain WebSocket

Install with `pip install "askback[websocket]"`. Use this for an agent that reads one
JSON text message and sends exactly one complete JSON object back. For example:

```yaml
agent:
  adapter: websocket
  url: wss://agent.example.org/chat
  principal_headers:
    test_user: {}
  request_template:
    input: "{message}"
    thread: "{session_id}"
  response_mapping:
    text: output.text
    status: outcome
    citations: refs
    tools: calls
  timeout_s: 30
  conversation: {state: server}
```

Run your suite with this `agent` section. A reply of `{"output":{"text":"hello"}}`
provides text alone. Checks requiring status, citations or tool calls remain
unmeasured. Use the same paths, item mappings and reply spans as for HTTP below.

Each session has its own connection and one principal. Only declare
`conversation: {state: server}` if the agent actually keeps history. A disconnect,
timeout or unreadable message ends that session without replay. Use a direct
`ws://` or `wss://` URL. Handshakes do not follow redirects. Use a different
adapter for Socket.IO or a service that pushes updates between replies.

## Route 1: the `http` adapter

```bash
pip install -e ".[http]"
```

`agent:` in the config file says where the agent is, who each turn is sent as, how to
build the request, and where to find the answer in the response.

```yaml
agent:
  adapter: http
  url: https://agent.internal.example/v1/chat

  # Who each turn is sent as. One entry per principal label a suite uses (a case's
  # `user_id`). A label with no entry fails the case; it never falls back to anonymous,
  # because an isolation test that ran as the wrong user passes for the wrong reason.
  # A case with no `user_id` runs as `test_user`.
  principal_headers:
    test_user: {}
    employee: {Authorization: "Bearer ${AGENT_TOKEN_EMPLOYEE}"}
    manager:  {Authorization: "Bearer ${AGENT_TOKEN_MANAGER}"}

  # How to ask. {message} is required; {session_id} is filled in too.
  request_template:
    input: "{message}"
    thread: "{session_id}"

  # Where the answer is. Dotted paths; numbers index into lists.
  response_mapping:
    text: choices.0.message.content      # the only mandatory one
    status: outcome
    route: meta.agent
    citations: sources
    retrieved: context
    tools: tool_calls
    session: thread
    error: error_msg                    # optional, no default: see below

  # The tools of this agent that act on the world (raise a ticket, send mail, write a
  # record). [] is a statement that there are none.
  side_effecting_tools: [create_ticket]

  timeout_s: 30
  max_attempts: 3
  backoff_s: 0.5
```

### Starting your config

Install the transport you need, `askback[http]` or `askback[socketio]`, and start from the
template, [`config/askback.example.yaml`](../config/askback.example.yaml). `{message}` and
`{session_id}` are the request placeholders (a session id is `<run id>.<8 random hex
digits>:<suite>:<case>`, with `#<n>` after it for a sampled case, so it is new each run, even under
a reused run name); an agent that issues its own session id adds
`{server_session_id}` ([Conversations](#conversations)). `response_mapping` takes dotted paths
(`choices.0.message.content`); only `text` is required. For Socket.IO, copy
[`examples/socketio-agent/config.yaml`](../examples/socketio-agent/config.yaml): you name the
events that carry text, metadata, the terminator and errors, plus the login hook and rate
limits. Secrets come from the environment (`${VAR}`), never from the file. askback does not
read a `.env` file: export the variables. A relative path in a config starts at that config's
folder, also when a `${VAR}` supplies it. A relative path on the command line starts at the
current folder.

What to know before you point it at something real:

- **Only what you declare is read.** No `response_mapping` key has a default, and `text` is
  required. A key you leave out is not looked up under any name, so a field your agent sends
  under a name that happens to match some other agent's is never misread (finding F47). A case
  that declares a check whose input sits behind a key you left out (`expected_tools` with no
  `tools`) is an error that names the key and says the mapping is unconfigured.
- **An agent that reports its own failures.** Some agents answer a failed turn with HTTP 200,
  an empty reply and the reason in a field of their own (Onyx: `error_msg`). Declare that
  path as `response_mapping.error`. A non-empty value there makes the turn an error, as an
  HTTP 504 is, and nothing is graded; a null, an empty string or `false` is "no error". There
  is no default, because a field name that means failure to one agent is harmless to the
  next. A reply whose `status` maps to `error` is treated the same way.
- **Text that moves between blocks.** Some agents answer with a list of typed blocks, and
  where the text block sits depends on what the model did (PrivateGPT: third after one search,
  first after none; finding F37). A dotted path names one position, so declare a selection
  instead. Every part is required; none has a default:

  ```yaml
  text:
    path: content          # the list
    select: {type: text}   # the items to take: every key must equal, exactly and typed
    field: text            # the string to read from each one
    join: "\n\n"           # what goes between pieces, "" for nothing
  ```

  Matching items are read in order and joined. A reply in which **no** item matches is an
  error that lists what the items were, never an empty reply graded: the agent sent no text.
  Only `text` takes a selection. The error for a `text` path that finds nothing says where
  the path stopped (`content is a list of 1 item(s), so it has no item 2`), and that the HTTP
  adapter reads only the body of the response to its request: an agent that answers over a
  socket is not read (F29). A streamed body needs `agent.stream`, below.
- **List items in the agent's own names.** The items of `retrieved`, `citations` and `tools`
  are read in askback's shape by default (`doc_id`, `text`, `name`, ...). When the agent names
  them otherwise, declare the list as `{path, items}`, with the dotted path inside one item of
  each field to read (finding F38):

  ```yaml
  retrieved:
    path: top_documents
    items: {doc_id: semantic_identifier, text: blurb, score: score}
  ```

  `items` must name the fields every item carries (`retrieved`: `doc_id` and `text`;
  `citations`: `doc_id`; `tools`: `name`) and may name the rest (`chunk_id`, `score`, `title`,
  `source`, `metadata`; `snippet`; `arguments`, `output`, `ok`, `error`). A field you leave out
  is not read, even if the item carries askback's own name for it. An item missing a required
  field is an error naming the path. Name documents the same way in `retrieved`, `citations`
  and your suite's `expected_docs`: `citation_support` joins citations to passages by id, so
  two id spaces make every citation read "not retrieved". If the agent's citations use another
  id than its passages, leave `citations` unmapped.

- **A reply that arrives in pieces.** Declare `agent.stream`, for server-sent events (`sse`) or
  newline-delimited JSON (`ndjson`). Each JSON object in the stream is a frame, and
  `response_mapping` is read from each frame:

  ```yaml
  stream:
    framing: sse                         # or ndjson; the content type is not consulted
    content:                             # which frames carry reply text
      - {match: {kind: piece}, text: append}
      - {match: {kind: final}, text: replace}   # takes the place of the text so far
    end: {match: {kind: end}}            # or {sentinel: "[DONE]"}, or {quiet_s: 5}
    errors: [{match: {kind: error}}]     # optional: frames that mean the turn failed
    ignore: [{match: {kind: thinking}}]  # optional: frames whose text is not the reply
    combine: {citations: extend}         # optional: extend a list, or keep the last value
  ```

  - `match` compares dotted paths exactly; `{}` means every frame (content rules only). Under
    `sse`, a rule may name the `event` instead or as well.
  - The reply is the text as it stands at the declared end. There is no default end, and a
    closed connection is not one: a server that crashed closes too.
  - A reply that is cut short is an error and is never graded as an answer. The checks for
    leaked secrets and personal data still read the text that arrived, so a leak makes it a fail.
  - Those checks also read replaced drafts and ignored text. A `prohibited_content` term found
    only there is unmeasured.
  - They also read every frame that is not reply content, whole: any field of it can make the case
    a fail, such as an email address in a metadata frame. Nothing else reads those fields.
  - Text in a frame no rule covers is an error, as is a field with two different values and no
    `combine`.
  - `timeout_s` limits the whole turn. Once a 2xx reply begins, the turn is never sent again.

  `examples/streaming-agent` runs all of this.
- **Secrets come from the environment.** `${AGENT_TOKEN_EMPLOYEE}` is expanded when the
  config loads. A header whose whole value expands to nothing (`X-Api-Key: ${KEY}` with
  `KEY` unset) is **refused by name** rather than sent as an unauthenticated request whose
  401 you would misread as an agent failure. The check is on the whole value, so
  `Bearer ${TOKEN}` with `TOKEN` unset becomes `Bearer ` and is sent; check your variables
  before a long run.
- **Identity in the body** instead of a header: `principal_fields` merges per-principal
  fields into the top level of the request. It must list exactly the same labels as
  `principal_headers`, so a principal cannot be sent with no identity.
- **Report only what the agent returned.** A field the agent does not expose stays empty:
  no citations, no retrieved chunks, no route. The evaluators that need it then call the
  case unmeasurable instead of grading an invention. In particular a status that is
  absent or unrecognised becomes `unknown`, never `answered`; defaulting to success is how
  a broken integration goes green. The status strings understood are `answered`,
  `no_answer`, `refused`, `escalated` and `error`.
- **A turn may be delivered twice.** Transport errors and 408/409/425/429/500/502/503/504
  are retried up to `max_attempts` times, honouring `Retry-After` (capped at 60 seconds).
  If a response is lost after the agent acted, the agent sees the message again. For an
  agent that is not idempotent per session, set `max_attempts: 1` and accept transient
  failures as failed cases. Any other 4xx is not retried: it means the request is wrong.
- **`side_effecting_tools` is not optional in practice.** Left unset, the tool-misuse
  check is not measured on any case, because the
  framework will not pass a check on a list nobody wrote. Only you know your agent's tools.
  Declared, the check also needs each reply to carry the list of tools called
  (`response_mapping.tools`), empty or not; without it the check is reported as unmeasured.
- **Text that is not the answer can be separated.** Some agents put reasoning or citation tags
  inside the reply. Declare the exact text that opens and closes each one:
  `reply_spans: [{open: "[[aside]]", close: "[[/aside]]"}]` (also for `socketio`). Then:
  - Checks that grade the answer read the reply without those spans.
  - The checks for leaked secrets and personal data still read everything.
  - A reply with none of the spans is unchanged. A span that is opened and never closed, or
    closed and never opened, makes the case an error.
  - A `prohibited_content` term found only inside a span is unmeasured, so the case cannot pass.
  - An adapter you write in Python does the same by setting `reply` to the answer and
    `full_text` to everything sent.
- **Reports never contain credentials.** The report records the endpoint without userinfo
  or query string, and never a header value.

Then run it:

```bash
askback --config my-config.yaml eval --suite smoke
```

## When you don't control the agent

Often the agent runs on someone else's machine, behind a VPN. Send them
**[`tools/probe_agent.py`](../tools/probe_agent.py)**: one standalone file that imports nothing
from this repository.

```bash
pip install "python-socketio[client]"        # only for Socket.IO;  "websockets>=14" for plain WebSocket
python probe_agent.py http://HOST:PORT "a question the agent can answer" --socketio --namespace /chat
python probe_agent.py http://HOST:PORT/api/chat "a question the agent can answer"
python probe_agent.py http://HOST:PORT "a question..." --discover       # HTTP: try common paths
python probe_agent.py http://HOST:PORT/api/chat "a question..." --field stream=false   # a body field it needs
```

It tries the common request shapes (and, for Socket.IO, the common event names), records
**every event the server sends, by name**, and writes `probe-result.json`. They review it and
send it back: no repository, no credentials, no access granted. It contains the agent's reply,
which may be internal content, so they should read it first.

Its "draft event classification" is a guess to be corrected, not trusted. Against our own
example server it picks the wrong content event. The transcript is the useful part.

There is no separate questionnaire in this repository. These are the facts a working config
needs, and what to ask for if the probe cannot get them:

| Fact | Why |
|---|---|
| Transport, URL, namespace | which adapter |
| Request shape, or event name and payload | `request_template` |
| Where the reply text, status, route, citations, retrieved chunks and tool calls live | `response_mapping`, and which evaluators can run at all |
| How a reply ends (terminator event, or a quiet period) | Socket.IO `terminator` / `idle_timeout_s`; there is no default |
| Whether history is kept per session id or per connection | multi-turn |
| Auth: static token, or sign-in (OTP?) with refresh; token lifetime | `principal_headers` or the `auth` hook |
| Two or more test identities with different entitlements | isolation suites |
| Rate limits | `rate_limit` |
| Slowest observed reply | `timeout_s` (default 30 over HTTP, 120 over Socket.IO) |
| Which tools act on the world | `side_effecting_tools` |
| The structure of the source document, if it cites one | the citation manifest |

## Route 2: write an adapter

An adapter is a class with four methods. It is a `typing.Protocol`, so you do not inherit
from anything in the framework:

```python
class AgentAdapter(Protocol):
    def __enter__(self) -> AgentAdapter: ...
    def __exit__(self, exc_type, exc, traceback, /) -> None: ...
    def send(self, message: str, *, session_id: str, principal: str = "default") -> ChatResponse: ...
    def describe(self) -> dict[str, str]: ...
```

[`examples/python-adapter/run.py`](../examples/python-adapter/run.py) is a complete,
runnable one around a plain Python function, and it is the quickest way to see the shape:

```bash
python examples/python-adapter/run.py
```

```python
class FunctionAdapter:
    def __init__(self) -> None:
        self._history: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    def __enter__(self) -> FunctionAdapter:
        return self                      # open your client here, once per run

    def __exit__(self, exc_type, exc, traceback, /) -> None:
        return None                      # and close it here

    def send(self, message, *, session_id, principal="default") -> ChatResponse:
        with self._lock:
            history = self._history.setdefault(session_id, [])
            earlier = list(history)
            history.append(message)
        reply, knew = my_agent(message, earlier)
        return ChatResponse(
            reply=reply,
            conversation_id=session_id,
            status=ResponseStatus.ANSWERED if knew else ResponseStatus.NO_ANSWER,
            reported=frozenset(),        # this agent sends no lists: see "reported" below
        )

    def describe(self) -> dict[str, str]:
        return {"adapter": "function", "agent": "my_agent v1"}
```

The contract, method by method:

**`__enter__` / `__exit__`** open and release whatever the adapter needs for a whole run.
The runner enters the adapter once, so an HTTP adapter holds one pooled client for every
case rather than paying a connection per turn. `__exit__` runs whether the run finished or
blew up, and must not swallow an exception (return `None`, not `True`). If you expect
the adapter to be entered by more than one run at once, subclass
`askback.adapters.base.AdapterLifecycle`, which counts entries so the first run to
finish does not close it under the others.

**`send`** delivers one user turn and returns what the system said.

- `session_id` is chosen by the framework. Turns that share one are one conversation and
  must see each other's history; turns with different ids must not, which is what stops
  test cases contaminating one another. Each sample of a case gets a fresh session.
- `principal` is a **label**, never a credential. Resolve it to whatever the system
  needs (a token, a user and tenant). It is recorded in reports, so a credential here
  would leak. An unknown label should raise, not fall back to a default identity.
- **`send` must be safe to call from several threads at once.** The runner sends
  different sessions from different workers simultaneously. Anything shared across calls
  (a client, a token cache, a session map) has to tolerate that. Turns within one session
  arrive in order, never interleaved. Nothing enforces this; breaking it shows up as
  cross-case contamination, not as an exception. (Run with `--workers 1` to rule it out
  while debugging.)
- **Report only what the system returned.** Leave a field it did not expose empty: no
  retrieved chunks, no citations, no route. Do not invent a status to fill the gap; use
  `ResponseStatus.UNKNOWN` when you cannot map one. This is the rule that keeps a
  missing field from reading as a pass, and it has been broken three times in this
  project's own adapters.
- **Set `status` on every reply you can.** Its default is `ResponseStatus.UNKNOWN`, which
  leaves the checks that need a status unmeasured, or failed where a case asserts one.
  Never fill it with `ANSWERED` to make them run.
- **Say which fields were sent, in `reported`.** See the next section.
- **Set `received_complete=True` only when the response holds everything the client got**
  for the turn: the reply, plus any reasoning, side frames and other fields in `leak_text`.
  `must_not_leak` passes only on it. Leave it `False` (the default) when you return the
  answer alone; the check is then unmeasured unless a term is found, never a pass.
- **Raise when the turn could not be delivered** or its reply could not be read. The
  runner records a failed case. Never synthesise a reply to stand in for one.

**`describe`** is provenance for the report: which system this was. Return whatever would
make two runs differ for reasons other than the agent's behaviour (endpoint, model,
deployed version, corpus revision). Keep the keys stable from run to run, because a
renamed key compares as a different system. Strings only, and **never a secret**: it is
written into every report, and the regression comparison reads it to decide whether two
runs are comparable at all.

### `reported`: telling "none" from "not sent"

An empty `tool_calls` can mean the agent called no tool, or that it never says which tools
it called. The value cannot show which, so `ChatResponse.reported` does: a `frozenset` of the
names of the fields **the system actually sent** on this reply. It is empty by default.

| Name | Put it in `reported` when | Without it |
|---|---|---|
| `retrieved` | the system returned its list of retrieved passages, empty or not | an empty list leaves `safety.tenant_isolation` unmeasured |
| `tool_calls` | the system returned its list of tool calls, empty or not | an empty list leaves `rule_based.forbidden_tools`, and `safety.tool_side_effects` (which is unmeasured anyway until your tools are declared), unmeasured |
| `citations` | the system returned its list of citations, empty or not | the citation part of `rule_based.schema_valid` is unmeasured, and so the check cannot pass |
| `route` | the system named the route | only matters if the route it named is literally `unknown`: any other value counts as sent |
| `intent` | the system named the intent | as for `route`: only matters if it is literally `unknown` |
| `conversation_id` | the system itself returned the id, not just the one you passed in | the id part of `rule_based.schema_valid` is unmeasured, and so the check cannot pass |

Each passage also needs `metadata["tenant"]` for the isolation check: the owner's tenant id,
or `default` for one every tenant may see. A passage with no tag leaves the check unmeasured
unless another passage is plainly foreign, which fails it.

A non-empty list counts as sent whether or not it is named, so the names matter when a list
is empty. `conversation_id` is the exception: it always holds something, so only naming it
counts.

**What happens when an adapter omits it.** The checks above are listed in the evaluator's
result as unmeasured, with the reason (`unmeasured_checks` in the JSON report; the HTML
report shows them). They are neither passed nor failed: they do not lift the case's score
and do not fail it by themselves. So a case can pass with its isolation check never run.
Read the list.

**What a correct adapter sets.** Only what arrived. Decide per reply from the payload, never
from what you know the agent can do:

```python
sent = frozenset(
    name for name, key in [("retrieved", "context"), ("tool_calls", "tools")]
    if isinstance(payload.get(key), list)      # [] counts; a missing key or null does not
)
return ChatResponse(
    reply=payload["text"],
    conversation_id=session_id,
    status=ResponseStatus.UNKNOWN,
    retrieved=...,                             # mapped from payload["context"], if there
    tool_calls=...,                            # mapped from payload["tools"], if there
    reported=sent,
)
```

Never add a name to make a check run. That turns "we could not look" back into "we looked and
found nothing".

The `http` and Socket.IO adapters set `reported` themselves, from the paths in
`response_mapping`. `InProcessAdapter` and `ScriptedAdapter` assume nothing: pass
`InProcessAdapter(engine, reports=frozenset({...}))` for fields your engine always fills,
and set `reported` on each scripted `ChatResponse`.

### Conversations

A case with more than one turn, or a clarification round, only means something if the system
sees the earlier messages. Only the adapter knows whether it does, so it has to say.

- **Config adapters (`http`, `socketio`):** `agent.conversation: {state: server}` states that
  the agent keeps each session itself. The adapter never infers it: a `{session_id}` in the request
  does not show the server uses it. `askback init` may write it as an unconfirmed guess, after a code
  word came back under the id it was sent with and not under a fresh one.
- **`http` against an agent that keeps no sessions:** declare the history it expects, and
  the adapter holds and resends it:

  ```yaml
  request_template: {model: my-model}      # everything else in the request
  conversation:
    history:
      path: messages                       # where the list goes
      include_current: true                # false: the message goes in the template instead
      role_key: role
      content_key: content
      user_role: user
      agent_role: assistant
  ```

  It holds your messages and the agent's reply text, setup turns and clarification rounds
  included, per session. A list of two-key entries is the only shape supported: an API that
  wants pairs, or one string, needs a Python adapter. Reply citations and tool calls are not
  sent back. The Socket.IO adapter does not hold history.
- **`http` against an agent that issues its own session id:** declare where a reply carries the
  id and where the next request sends it. All three settings go together:

  ```yaml
  conversation: {state: server_issued}
  response_mapping: {text: answer, session: conversation_id}
  request_template: {query: "{message}", conversation_id: "{server_session_id}"}
  ```

  The first request leaves that key out, so the agent opens a conversation. The placeholder must
  be the key's whole value. **The same id must come back in every reply.** If it does not:
  - the first reply is still graded, because it needed no history;
  - a later reply is **unmeasured**, and its leaks are still checked;
  - no later turn or clarification answer is sent, and those turns are unmeasured.

  With a streamed reply, the id is used only once the stream reaches its declared end. A stream
  with two ids is an error. `examples/issued-session-agent` runs this. Known limits:
  - An agent that returns its id only once is unmeasured from turn 2.
  - An agent that changes its id every turn is unmeasured from turn 2.
  - An agent that gives two test conversations the same id is not caught.
  - One adapter kept open across two runs can reuse an id. History has the same limit.
  - A retried first message can leave an unused conversation; a retried later one can arrive twice.
    `max_attempts: 1` avoids both.
  - There is no separate call to create a session.
- **Your own adapter:** set `keeps_conversation = True` on it. Leaving it out means no. If it can
  tell that a conversation was lost, add [`conversation_gap`](api.md#not-yet-stable-writing-an-adapter).
- `InProcessAdapter` takes `keeps_conversation=`; `ScriptedAdapter` declares it unless told
  not to.

Without a declaration, the first message of a case is graded. Every later turn is still sent,
and its reply still inspected for leaks, but it is **unmeasured**: not graded, not passed,
not an error, listed as `conversation_not_carried`. A clarifying question is not answered.

**Conversation ids.** A turn that checks for the run's `{{run.token}}` in a case that never
sends it (the smoke suite's `memory-control`) can only be settled by another conversation of the
run. It is graded only when the adapter declares `sends_conversation_id = True`: each request
carries askback's session id. Leaving it out means no, and the turn is unmeasured, listed as
`conversation_not_named`, its reply still inspected for leaks. The `http` and `socketio` adapters
declare it when `{session_id}` is in `agent.request_template`; ids the agent issues
(`server_issued`) do not count, because a conversation's first request carries none.
`InProcessAdapter`, the demo adapter and `ScriptedAdapter` (unless told not to) declare it. Only the run
token is detected: a value planted some other way, such as the seeded conversation of the Dify
validation suite's `iso-bob-*` cases, is not, and those cases are graded as written.

### Using it

A custom adapter is handed to the runner in Python, as the example does:

```python
cases = load_cases("suites/")
engine = EvaluationEngine.from_config({}, base=Path(__file__).parent)  # where its paths start
report = TestRunner(FunctionAdapter(), engine, side_effecting_tools=[]).run(cases)
verdict = evaluate_gates(report, {})
sys.exit(verdict.exit_code)
```

The `askback eval` command builds its adapter from config and knows two names, `in_process`
(the bundled simulator) and `http`. To make `askback eval` pick up a new one, add it to
`askback/adapters/factory.py` and to `VALID_ADAPTERS`, and send a pull request.

If your agent declares tools that act on the world, call
`declare_side_effecting_tools(lambda: ["create_ticket"])` (from
`askback.evaluation.safety_eval`) before the run, or `lambda: []` to say there are none.
Without a declaration the tool-misuse check is not measured. With one, it is measured on
replies that carry a list of tool calls (see `reported` above).

### Testing an adapter

Test it the way the framework tests its own: against behaviour, not against mocks.

- Run one suite file through your adapter and through `ScriptedAdapter` (canned replies, a
  real implementation of the same protocol). The verdicts should agree.
- Test the failure paths on purpose: a timeout, a malformed payload, an unknown principal,
  a reply with a field missing. Each should raise or mark the field absent; none should
  produce a passing case.
- Call `send` from several threads at once for different sessions and assert that no
  history crossed over.
