"""The HTTP adapter: a deployed agent, reached over the wire.

This is the adapter that makes the harness a tool rather than a demo. The agent's
payload is its own; this module owns the three things that differ between
agents - how to ask (a request template), who to ask as (per-principal headers,
body fields, or both), and where the answer lives (dotted response paths) - so a
payload change is a YAML edit, not a code change.

Needs httpx, from the `http` extra. Nothing imports this module until
`agent.adapter: http` asks for it, so the core stays importable without it.

Retries, and what they cost. A turn is retried on transport errors and on
408/409/425/429/500/502/503/504, up to `max_attempts` tries in all. Any other
4xx is a contract break - a 422 means our request is wrong, and sending it again
only burns wall-clock and hides the cause - so it fails at once. A retried POST
may deliver a turn TWICE: when a response is lost after the agent acted, the
agent sees the same message again and may record it twice in its history. For an
agent that is not idempotent per `session_id`, set `max_attempts: 1` and accept
transient failures as failed cases.

Conversations. By default the adapter sends one message and knows nothing else, which is
right for an agent that keeps sessions (`agent.conversation: {state: server}`). Many chat
APIs keep none and expect the conversation in every request; for those,
`agent.conversation.history` declares where the list goes, how an entry is written, and
whether the message being sent is part of it. Nothing about the shape is assumed.

What the history contains, and why:

- **The user's messages and the agent's replies, in order.** An agent that is not shown
  what it said cannot follow "the second one".
- **Setup turns** (`evaluate: false`). They exist to be remembered.
- **Clarification rounds**: the question the agent asked and the answer given. The agent
  would have seen both, and without them the turn after arrives with context missing.
  The adapter sees every message sent, so this needs nothing from the runner.
- **The reply text only**, as received, an empty one included. Citations and tool calls
  are not part of what a chat API is sent back, and inventing a place for them would be
  inventing a protocol.
- **Only delivered turns.** A send that failed adds nothing, so a retry carries the same
  history. It is held in memory per `session_id` and dropped when the run ends.

Session ids the agent issues (F44). With `agent.conversation: {state: server_issued}` the first
request carries no id, the reply's (`response_mapping.session`) is kept, and later requests carry
it. A reply continues the conversation only if it returns the same id. Anything else is a gap
(`conversation_gap`), and nothing more is sent: a request without the id would open a new
conversation, and its reply would be graded as if it remembered the old one. Ids are kept per
principal, so one user's is never sent as another's.

Streamed replies. With `agent.stream` declared, the reply is read in pieces (server-sent events
or newline-delimited JSON); `streaming` decides what the reply is and when it is complete. Here
`timeout_s` bounds the whole turn, so heartbeats cannot hang a run. The retries above apply until
a 2xx response begins. After that the turn was delivered, and it is never sent again.

Honest reporting. A field the agent does not return stays empty - no citations,
no retrieved chunks, no tool calls - so the evaluators that need it call the case
unmeasurable. A status that is absent or not one we know becomes
`ResponseStatus.UNKNOWN`, never `ANSWERED`: defaulting to success is how a
broken integration goes green.
"""

from __future__ import annotations

import copy
import email.utils
import queue
import random
import socket
import threading
import time
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx

from ..core.contracts import (
    ChatResponse,
    Intent,
    ResponseStatus,
)
from ..core.errors import (
    AgentCallError,
    AgentStatusError,
    AgentTimeoutError,
    AgentUnreachableError,
    BrokenSpanError,
    ConfigError,
    CutStreamError,
)
from ..core.logging import get_logger
from ..core.paths import describe_error
from .base import AdapterLifecycle
from .payload import MISSING as _MISSING
from .payload import SERVER_SESSION as _SERVER_SESSION
from .payload import check_history_path as _check_history_path
from .payload import chunk as _chunk
from .payload import citation as _citation
from .payload import conversation_history as _conversation_history
from .payload import declared_error as _declared_error
from .payload import declares_issued_sessions as _issued_sessions
from .payload import declares_server_state as _server_state
from .payload import fill as _fill
from .payload import item_maps as _item_maps
from .payload import read as _read
from .payload import reply_spans as _reply_spans
from .payload import reported_fields as _reported
from .payload import status_from as _status
from .payload import text_source as _text_source
from .payload import tool as _tool
from .payload import unmapped as _unmapped
from .payload import uses_placeholder as _uses_placeholder
from .payload import validated_headers as _validated_headers
from .payload import validated_mapping as _validated_mapping
from .payload import validated_template as _validated_template
from .received import Received
from .streaming import SENTINEL, Assembly, Framer, stream_from

log = get_logger(__name__)

#: Retried alongside any `httpx.TransportError`. Everything else non-2xx fails.
RETRYABLE_STATUSES = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

#: Longest a `Retry-After` is honoured for. An agent asking for an hour would
#: otherwise park a worker, and with it the run, for an hour.
MAX_RETRY_AFTER_S = 60.0

#: Longest the computed (not server-requested) backoff grows to.
MAX_BACKOFF_S = 30.0

DEFAULT_REQUEST_TEMPLATE: Mapping[str, Any] = {
    "query": "{message}",
    "session_id": "{session_id}",
}



class HTTPAdapter(AdapterLifecycle):
    """`AgentAdapter` over one HTTP endpoint that takes a turn and returns JSON, whole or streamed."""

    def __init__(
        self,
        url: str,
        *,
        principal_headers: Mapping[str, Mapping[str, str]],
        principal_fields: Mapping[str, Mapping[str, Any]] | None = None,
        request_template: Mapping[str, Any] | None = None,
        response_mapping: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout_s: float = 30.0,
        max_attempts: int = 3,
        backoff_s: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        transport: httpx.BaseTransport | None = None,
        conversation: Mapping[str, Any] | None = None,
        reply_spans: Any = None,
        stream: Any = None,
    ) -> None:
        super().__init__()
        self._spans = _reply_spans(reply_spans)
        self._history = _conversation_history(conversation)
        self._mapping = _validated_mapping(response_mapping)
        self._issued = self._history is None and _issued_sessions(conversation, self._mapping)
        self.keeps_conversation = (
            self._history is not None or self._issued or _server_state(conversation)
        )
        #: (principal, session_id) -> the id the agent issued, and why it can no longer be used.
        self._server_ids: dict[tuple[str, str], str] = {}
        self._gaps: dict[tuple[str, str], str] = {}
        #: session_id -> what has been said in it, in the declared shape.
        self._said: dict[str, list[dict[str, str]]] = {}
        self._said_lock = threading.Lock()
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ConfigError(f"agent.url must be an http(s) URL, got {url!r}")
        if timeout_s <= 0:
            raise ConfigError(f"agent.timeout_s must be positive, got {timeout_s!r}")
        if max_attempts < 1:
            raise ConfigError(f"agent.max_attempts must be at least 1, got {max_attempts!r}")
        if backoff_s < 0:
            raise ConfigError(f"agent.backoff_s cannot be negative, got {backoff_s!r}")

        self._url = url
        # Credentials and query strings never reach a report: it is an artifact.
        self._endpoint = f"{parts.scheme}://{parts.hostname}{f':{parts.port}' if parts.port else ''}{parts.path}"
        if self._history is not None and request_template is None:
            raise ConfigError(
                "agent.request_template is required with agent.conversation.history: say "
                "what goes in the request beside the history"
            )
        # The current message may travel in the history instead of the template.
        # An empty template is then what it says, and not a request for the default body, which
        # would add a second copy of the message and an id nobody declared.
        alone = self._history is not None and self._history.include_current
        self._template = _validated_template(
            (request_template or {}) if alone else (request_template or DEFAULT_REQUEST_TEMPLATE),
            require_message=self._history is None or not self._history.include_current,
            server_issued=self._issued,
        )
        if self._history is not None:
            _check_history_path(self._history, self._template)
        #: Only the body is filled in, so only a `{session_id}` there is sent. With ids the agent
        #: issues, a conversation's first request carries none, so that does not count either.
        self.sends_conversation_id = _uses_placeholder(self._template, "session_id")
        self._text = _text_source((response_mapping or {})["text"])
        self._items = _item_maps(response_mapping)
        #: Keys the config left out, so never read. The runner names them when a declared
        #: check finds its input absent: the gap is the config's, not the reply's (F47).
        self.unmapped = _unmapped(self._mapping)
        self._stream = stream_from(stream, self._mapping, timeout_s=timeout_s)
        if self._issued and self._stream is not None and "session" in dict(self._stream.combine):
            raise ConfigError(
                "agent.stream.combine.session cannot be used with agent.conversation: {state: "
                "server_issued}: a stream that names two sessions does not say which to continue"
            )
        self._headers = _validated_headers(headers or {}, "agent.headers")
        # Copied, validated, and deep enough that a caller mutating its own
        # dicts mid-run cannot change who a later turn is sent as.
        self._principals = {
            label: _validated_headers(value, f"agent.principal_headers.{label}")
            for label, value in principal_headers.items()
        }
        reserved = dict(self._template)
        if self._history is not None:
            reserved.setdefault(self._history.path[0], None)
        self._fields = _validated_fields(principal_fields, self._principals, reserved)
        self._timeout_s = timeout_s
        self._max_attempts = max_attempts
        self._backoff_s = backoff_s
        self._sleep = sleep
        # httpx's own seam for where requests go: an ASGI app, a proxy, a mock.
        self._transport = transport
        self._client: httpx.Client | None = None

    @classmethod
    def from_config(
        cls, agent: Mapping[str, Any], *, transport: httpx.BaseTransport | None = None
    ) -> HTTPAdapter:
        """Build from the `agent:` section of your config file."""
        known = {
            "adapter", "url", "timeout_s", "max_attempts", "backoff_s", "headers",
            "request_template", "response_mapping", "principal_headers", "principal_fields",
            # Read by the factory, which registers it before this runs; named here
            # only so the stray-key check does not refuse the one key an HTTP run
            # needs to make `tool_side_effects` measurable.
            "side_effecting_tools",
            "conversation", "reply_spans", "stream",
            "unconfirmed",  # read by the harness, for the gates
        }  # fmt: skip
        stray = sorted(set(agent) - known)
        if stray:
            raise ConfigError(
                f"unknown agent key(s) for the http adapter: {stray}; known: {sorted(known)}"
            )
        url = agent.get("url")
        if not isinstance(url, str) or not url:
            raise ConfigError("agent.url is required for the http adapter")
        principals = agent.get("principal_headers")
        if not isinstance(principals, Mapping):
            raise ConfigError(
                "agent.principal_headers is required for the http adapter: a mapping of "
                "principal label -> {Header: value}. Use `test_user: {}` for an agent with "
                "no authentication: a case with no user_id runs as test_user. A missing "
                "label never falls back to anonymous."
            )
        for label, value in principals.items():
            if not isinstance(value, Mapping):
                raise ConfigError(
                    f"agent.principal_headers.{label} must be a mapping, got {value!r}"
                )
        return cls(
            url,
            principal_headers=principals,
            principal_fields=_optional_mapping(agent, "principal_fields"),
            request_template=_optional_mapping(agent, "request_template"),
            response_mapping=_optional_mapping(agent, "response_mapping"),
            headers=_optional_mapping(agent, "headers"),
            timeout_s=_number(agent, "timeout_s", 30.0),
            max_attempts=int(_number(agent, "max_attempts", 3)),
            backoff_s=_number(agent, "backoff_s", 0.5),
            conversation=_optional_mapping(agent, "conversation"),
            reply_spans=agent.get("reply_spans"),
            stream=agent.get("stream"),
            transport=transport,
        )

    # ------------------------------------------------------------------ #
    # Lifecycle: one pooled client for the whole run, never one per call.
    # ------------------------------------------------------------------ #

    def _open(self) -> None:
        self._client = httpx.Client(
            timeout=self._timeout_s, headers=self._headers, transport=self._transport
        )

    def _close(self) -> None:
        with self._said_lock:
            self._said.clear()
            self._server_ids.clear()
            self._gaps.clear()
        client, self._client = self._client, None
        if client is not None:
            client.close()

    # ------------------------------------------------------------------ #
    # AgentAdapter
    # ------------------------------------------------------------------ #

    def send(
        self, message: str, *, session_id: str, principal: str = "default"
    ) -> ChatResponse:
        """Deliver one turn, retrying only what is worth retrying, and map the reply.

        No lock: `httpx.Client` is safe for concurrent use, and nothing else
        here is shared and mutable.
        """
        self._require_open("send")
        client = self._client
        if client is None:  # unreachable while the depth guard holds; keeps mypy honest
            raise RuntimeError("HTTPAdapter has no open client")
        headers = self._principal_headers(principal)
        values = {"message": message, "session_id": session_id}
        held: str | None = None
        if self._issued:
            gap = self.conversation_gap(session_id=session_id, principal=principal)
            if gap is not None:
                raise AgentCallError(f"the conversation cannot be continued: {gap}")
            with self._said_lock:
                held = self._server_ids.get((principal, session_id))
            if held is not None:
                values[_SERVER_SESSION] = held
        body = _fill(self._template, values)
        # Disjoint from the template's keys by construction, so this only adds.
        body.update(copy.deepcopy(self._fields.get(principal, {})))
        history = self._history
        if history is not None:
            # Turns within a session arrive in order, so nothing else appends between
            # this read and the write below; the lock guards the dict across sessions.
            with self._said_lock:
                said = list(self._said.get(session_id, []))
            current = history.entry(history.user_role, message)
            history.place(body, [*said, current] if history.include_current else said)

        response, latency_ms = self._post_with_retry(client, body, headers, session_id)
        if self._issued:
            # Delivered. Until a reply is read that says which conversation it was, there is none
            # to continue, and a reply that cannot be read never says.
            self._note_gap(principal, session_id, "a reply that was sent could not be read")
        streamed: Assembly | None = None
        if self._stream is None:
            payload = _json_object(response)
            reply = self._map(payload, session_id, latency_ms)
            # The whole body reached the client, every field of it: the leak gates read it all,
            # the paths declared as evaluation input apart (`received.py`).
            body = Received(held=(self._mapping.get("retrieved"), self._mapping.get("tools")))
            body.add(payload)
            reply.leak_text, reply.held_text = body.text(), body.held()
            reply.received_complete = True
        else:
            streamed, latency_ms = self._receive(response, session_id, latency_ms)
            reply = self._map_stream(streamed, session_id, latency_ms)
        if self._issued:
            self._adopt(reply, principal, session_id, held)
        if history is not None:
            # What the agent sent, not the answer separated from it: the history is its own words.
            said_back = reply.reply if reply.full_text is None else reply.full_text
            if streamed is not None:
                # Without the drafts it withdrew, which it does not count as said.
                said_back = streamed.text or ""
            answered = history.entry(history.agent_role, said_back)
            with self._said_lock:
                self._said[session_id] = [*said, current, answered]
        return reply

    def conversation_gap(self, *, session_id: str, principal: str = "default") -> str | None:
        """Why this conversation cannot go on, or None. See `adapters.base.conversation_gap`."""
        with self._said_lock:
            return self._gaps.get((principal, session_id))

    def _note_gap(self, principal: str, session_id: str, why: str) -> None:
        with self._said_lock:
            self._gaps[(principal, session_id)] = why

    def _adopt(
        self, reply: ChatResponse, principal: str, session_id: str, held: str | None
    ) -> None:
        """Keep the id the agent issued, or record why there is none to go on with.

        `reported`, not `conversation_id` alone: that falls back to our own id, and sending ours
        would be inventing the agent's.
        """
        issued = reply.conversation_id if "conversation_id" in reply.reported else None
        if issued is None:
            path = self._mapping["session"]
            self._note_gap(
                principal,
                session_id,
                f"a reply carried no session id (text) at response_mapping.session {path!r}",
            )
        elif held is not None and issued != held:
            self._note_gap(
                principal,
                session_id,
                "a reply carried a different session id from the one it was sent",
            )
        else:
            with self._said_lock:
                self._server_ids[(principal, session_id)] = issued
                self._gaps.pop((principal, session_id), None)

    def describe(self) -> dict[str, str]:
        """Provenance for the run report.

        The endpoint without credentials or query string. Header values are never
        recorded: they are tokens, and a report is an artifact.
        """
        self._require_open("describe")
        info = {"adapter": "http", "endpoint": self._endpoint}
        # Only when declared, so a run that declares nothing compares as it always did.
        if self.keeps_conversation:
            info["conversation"] = (
                "client-history"
                if self._history is not None
                else "server-issued" if self._issued else "server"
            )
        if self._spans is not None:
            info["reply_spans"] = self._spans.describe()
        if self._stream is not None:
            info["stream"] = self._stream.describe()
        return info

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #

    def _principal_headers(self, principal: str) -> dict[str, str]:
        """Resolve a label to headers, or refuse. Never falls back to anonymous.

        An isolation case that quietly ran with no credentials, or someone
        else's, would pass for the wrong reason.
        """
        try:
            return self._principals[principal]
        except KeyError:
            raise ConfigError(
                f"unknown principal {principal!r}; agent.principal_headers knows: "
                f"{sorted(self._principals)}"
            ) from None

    def _post_with_retry(
        self,
        client: httpx.Client,
        body: Any,
        headers: dict[str, str],
        session_id: str,
    ) -> tuple[httpx.Response, float]:
        for attempt in range(1, self._max_attempts + 1):
            last = attempt == self._max_attempts
            started = time.perf_counter()
            try:
                request = client.build_request("POST", self._url, json=body, headers=headers)
                response = client.send(request, stream=self._stream is not None)
                if not response.is_success:
                    response.read()  # a no-op unless streamed; a refusal is described whole
            except httpx.TransportError as exc:
                if last:
                    elapsed_s = time.perf_counter() - started
                    raise _undelivered_type(exc)(
                        f"{self._endpoint} {self._undelivered(exc, elapsed_s)} after {attempt} "
                        f"attempt(s) for session {session_id!r}: {describe_error(exc)}"
                    ) from exc
                self._wait(attempt, None, f"{type(exc).__name__}")
                continue
            latency_ms = (time.perf_counter() - started) * 1000

            if response.is_success:
                return response, latency_ms
            if response.status_code not in RETRYABLE_STATUSES:
                raise AgentStatusError(
                    f"{self._endpoint} answered HTTP {response.status_code}, which is not "
                    f"retried{_redirected(response)} ({_described(response)})",
                    response.status_code,
                )
            if last:
                raise AgentStatusError(
                    f"{self._endpoint} still answering HTTP {response.status_code} after "
                    f"{attempt} attempt(s) ({_described(response)})",
                    response.status_code,
                )
            self._wait(
                attempt,
                _retry_after(response.headers.get("Retry-After")),
                f"HTTP {response.status_code}",
            )
        raise AssertionError("unreachable: the last attempt returns or raises")  # pragma: no cover

    def _receive(
        self, response: httpx.Response, session_id: str, waited_ms: float
    ) -> tuple[Assembly, float]:
        """Read a stream to its declared end, or raise `CutStreamError` with what had arrived.

        A thread reads and this one waits: an httpx read timeout is fixed for the whole response,
        so it cannot be both a long wait for the first text and a short quiet period.
        """
        assert self._stream is not None
        stream = self._stream
        started = time.monotonic()
        deadline = started + self._timeout_s - waited_ms / 1000
        chunks: queue.Queue[bytes | Exception | None] = queue.Queue()
        reader = threading.Thread(
            target=_pump, args=(response, chunks), name="askback-stream", daemon=True
        )
        reader.start()
        framer = Framer(stream)
        assembly = Assembly(stream, self._text, self._mapping)
        last = started
        try:
            while True:
                now = time.monotonic()
                wait = deadline - now
                if wait <= 0:
                    raise AgentCallError(
                        f"the stream was not complete within timeout_s ({self._timeout_s:g}s)"
                    )
                if stream.quiet_s is not None and assembly.text:
                    quiet_left = stream.quiet_s - (now - last)
                    if quiet_left <= 0:
                        if framer.unfinished():
                            raise AgentCallError(
                                "the stream went quiet in the middle of a frame, so a piece of "
                                "the reply is missing"
                            )
                        break
                    wait = min(wait, quiet_left)
                try:
                    chunk = chunks.get(timeout=wait)
                except queue.Empty:
                    continue
                if isinstance(chunk, Exception):
                    raise AgentCallError(
                        f"the stream was cut before its declared end: {describe_error(chunk)}"
                    ) from chunk
                complete = False
                for frame in framer.finish() if chunk is None else framer.feed(chunk):
                    if frame is SENTINEL:
                        complete = True
                    else:
                        complete, covered = assembly.add(frame)
                        if covered:
                            last = time.monotonic()
                    if complete:
                        break
                if complete:
                    break
                if chunk is None:
                    raise AgentCallError("the stream closed before its declared end")
            if assembly.text is None and assembly.failed is None:
                raise AgentCallError(
                    "the stream ended with no reply text at response_mapping.text "
                    f"{self._text.describe()}"
                )
        except AgentCallError as exc:
            raise CutStreamError(
                f"{self._endpoint}, session {session_id!r}: {exc} (after {framer.frames} "
                f"frame(s); content-type {response.headers.get('content-type', 'none')!r}). "
                "The turn was delivered and is not retried",
                "\n".join(t for t in (assembly.received(), framer.unread()) if t),
                assembly.frames.held(),
            ) from exc
        finally:
            _hang_up(response, reader)
        return assembly, waited_ms + (time.monotonic() - started) * 1000

    def _undelivered(self, exc: httpx.TransportError, elapsed_s: float) -> str:
        """What a transport error says about the agent.

        A slow agent was reached, and "unreachable" reads as the agent being down (F61). So the
        word is kept for a connection that was refused or failed. A connection that was not made
        in time is one of those, so it carries both. A connection lost after it was made was
        reached too, so it says what happened instead: reset while reading, or a reply that
        broke the protocol. The cause is still not named - the type stays `AgentCallError`
        (see `_undelivered_type`), so the hint stays the generic one.
        """
        if not isinstance(exc, httpx.TimeoutException):
            if isinstance(exc, httpx.ReadError):
                  return "the connection was reset"
              if isinstance(exc, httpx.RemoteProtocolError):
                    return "the reply broke the protocol"
            return "unreachable"
        # httpx applies the limit to each wait (connect, each read), so the elapsed time can be
        # well past it: both are stated.
        within = f"(timeout_s is {self._timeout_s:g}s, the last attempt took {elapsed_s:.1f}s)"
        if isinstance(exc, httpx.ConnectTimeout):
            return f"unreachable: connecting timed out {within}"
        return f"timed out {within}"

    def _wait(self, attempt: int, retry_after: float | None, why: str) -> None:
        if retry_after is not None:
            delay = min(retry_after, MAX_RETRY_AFTER_S)
        else:
            # Jittered so workers that failed together do not retry together.
            delay = min(self._backoff_s * 2 ** (attempt - 1), MAX_BACKOFF_S) * random.uniform(
                0.5, 1.0
            )
        log.warning(
            "%s: %s on attempt %d/%d; retrying in %.2fs",
            self._endpoint, why, attempt, self._max_attempts, delay,
        )  # fmt: skip
        self._sleep(delay)

    # ------------------------------------------------------------------ #
    # Mapping
    # ------------------------------------------------------------------ #

    def _map(self, payload: dict[str, Any], session_id: str, latency_ms: float) -> ChatResponse:
        m = self._mapping

        text = self._text.read(payload)
        failed = _declared_error(payload, m)
        if failed is not None:
            # Before the text check: a failed turn may carry no text at all. Status ERROR, so
            # the runner ends the turn as an error rather than grading it (finding F48).
            return ChatResponse(
                reply=text if isinstance(text, str) else "",
                conversation_id=session_id,
                status=ResponseStatus.ERROR,
                latency_ms=round(latency_ms, 3),
                error=failed,
            )
        if text is _MISSING or not isinstance(text, str):
            # Where the path stopped, and which transport was read: a reply sent some other
            # way (a socket, a stream, a later request) is not in this body (F37, F29).
            problem = (
                self._text.miss(payload)
                if text is _MISSING
                else f"it holds a {type(text).__name__}, not text"
            )
            raise AgentCallError(
                f"response_mapping.text {self._text.describe()} found no reply text in the "
                f"JSON body of the HTTP response: {problem}. This adapter reads the reply from "
                "that body only, not from a socket, a stream or a later request"
            )

        return self._respond(text, payload, m, session_id, latency_ms)

    def _respond(
        self,
        text: str,
        payload: dict[str, Any],
        m: Mapping[str, str],
        session_id: str,
        latency_ms: float,
    ) -> ChatResponse:
        route = _read(payload, m, "route")
        intent = _read(payload, m, "intent")
        session = _read(payload, m, "session")
        answer, full_text = (text, None) if self._spans is None else self._spans.split(text)
        return ChatResponse(
            reply=answer,
            full_text=full_text,
            conversation_id=session if isinstance(session, str) and session else session_id,
            route=route if isinstance(route, str) and route else "unknown",
            status=_status(_read(payload, m, "status")),
            intent=Intent(name=intent if isinstance(intent, str) and intent else "unknown"),
            citations=[
                _citation(i, c, self._items.get("citations"), path=self._mapping.get("citations"))
                for i, c in enumerate(self._list(payload, m, "citations"))
            ],
            retrieved=[
                _chunk(i, c, self._items.get("retrieved"), path=self._mapping.get("retrieved"))
                for i, c in enumerate(self._list(payload, m, "retrieved"))
            ],
            tool_calls=[
                _tool(i, t, self._items.get("tools"), path=self._mapping.get("tools"))
                for i, t in enumerate(self._list(payload, m, "tools"))
            ],
            latency_ms=round(latency_ms, 3),
            reported=_reported(payload, m),
        )

    def _map_stream(
        self, streamed: Assembly, session_id: str, latency_ms: float
    ) -> ChatResponse:
        if streamed.failed is not None:
            return streamed.attach(
                ChatResponse(
                    reply=streamed.text or "",
                    conversation_id=session_id,
                    status=ResponseStatus.ERROR,
                    latency_ms=round(latency_ms, 3),
                    error=streamed.failed,
                )
            )
        # The values were read frame by frame, each under its own key.
        keys = {key: key for key in self._mapping if key not in ("text", "error")}
        try:
            reply = self._respond(streamed.text or "", streamed.values, keys, session_id, latency_ms)
        except BrokenSpanError as exc:
            raise BrokenSpanError(str(exc), streamed.received(), streamed.frames.held()) from exc
        except AgentCallError as exc:
            # An item that cannot be read: an error, which must not hide a leak in what was sent.
            raise CutStreamError(str(exc), streamed.received(), streamed.frames.held()) from exc
        return streamed.attach(reply)

    def _list(self, payload: dict[str, Any], m: Mapping[str, str], key: str) -> list[Any]:
        """An optional list field: absent is empty, present-but-wrong is a contract break."""
        value = _read(payload, m, key)
        if value is _MISSING or value is None:
            return []
        if not isinstance(value, list):
            raise AgentCallError(
                f"response_mapping.{key} path {self._mapping[key]!r} is a "
                f"{type(value).__name__}, not a list"
            )
        return value


# --------------------------------------------------------------------------- #
# Request building
# --------------------------------------------------------------------------- #


def _validated_fields(
    fields: Mapping[str, Mapping[str, Any]] | None,
    principals: Mapping[str, Any],
    template: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Per-principal body fields, for agents that take identity in the payload.

    Merged into the top level of the request body. When given at all, the labels
    must be exactly those of `principal_headers`: a label with headers but no
    fields would be sent with no identity in the body, and pass an isolation
    case for the wrong reason. Use `{}` for a principal that needs none.
    """
    if fields is None:
        return {}
    if set(fields) != set(principals):
        raise ConfigError(
            "agent.principal_fields and agent.principal_headers must declare the same "
            f"principals; fields has {sorted(fields)}, headers has {sorted(principals)}"
        )
    out: dict[str, dict[str, Any]] = {}
    for label, values in fields.items():
        where = f"agent.principal_fields.{label}"
        if not isinstance(values, Mapping):
            raise ConfigError(f"{where} must be a mapping, got {type(values).__name__}")
        for name, value in values.items():
            # Same rule as headers: an unset ${VAR} expands to "", and the value
            # is never echoed.
            if not isinstance(name, str) or not name or value is None or value == "":
                raise ConfigError(
                    f"{where}.{name} must be a non-empty value (is its environment variable set?)"
                )
            # Overwriting a template key could replace the message itself.
            if name in template:
                raise ConfigError(
                    f"{where}.{name} collides with a key of agent.request_template; "
                    "an identity field cannot overwrite the request"
                )
        out[label] = copy.deepcopy(dict(values))
    return out


def _optional_mapping(agent: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    value = agent.get(key)
    if value is not None and not isinstance(value, Mapping):
        raise ConfigError(f"agent.{key} must be a mapping, got {value!r}")
    return value


def _number(agent: Mapping[str, Any], key: str, default: float) -> float:
    value = agent.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"agent.{key} must be a number, got {value!r}")
    return float(value)


# --------------------------------------------------------------------------- #
# Response reading
# --------------------------------------------------------------------------- #


def _pump(response: httpx.Response, chunks: queue.Queue[bytes | Exception | None]) -> None:
    """Read a response body into `chunks`: its bytes, then None for a clean close or what cut it."""
    try:
        for chunk in response.iter_bytes():
            chunks.put(chunk)
        chunks.put(None)
    except Exception as exc:  # noqa: BLE001 - a thread's boundary: the waiting thread raises it
        chunks.put(exc)
    finally:
        response.close()


def _hang_up(response: httpx.Response, reader: threading.Thread) -> None:
    """End the reader. A server that has finished gets a moment to close, which keeps the
    connection for the next turn; one that stays open has its socket shut, which wakes the read."""
    reader.join(0.2)
    if not reader.is_alive():
        return
    network = response.extensions.get("network_stream")
    sock = network.get_extra_info("socket") if network is not None else None
    if sock is not None:
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError as exc:
            log.debug("closing a stream's socket: %s", describe_error(exc))
    reader.join(1.0)


def _json_object(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise AgentCallError(
            f"response was not JSON (HTTP {response.status_code}, {_described(response)})"
        ) from exc
    if not isinstance(payload, dict):
        raise AgentCallError(
            f"response JSON must be an object, got {type(payload).__name__}"
        )
    return payload


def _undelivered_type(exc: httpx.TransportError) -> type[AgentCallError]:
    """The type a transport error is recorded as, which is how the console chooses its hint.

    A connection refused, failed or not made in time: unreachable. A read or write that ran out
    of time reached the agent: slow. Anything else has no known cause and is recorded as such:
    a wait for a connection from the pool happens before the agent is contacted, and a reset or a
    protocol error after it says nothing about whether it is up or slow.
    """
    if isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout)):
        return AgentUnreachableError
    if isinstance(exc, (httpx.ReadTimeout, httpx.WriteTimeout)):
        return AgentTimeoutError
    return AgentCallError


def _retry_after(value: str | None) -> float | None:
    """Seconds from a `Retry-After` header (a number, or an HTTP date), else None."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _redirected(response: httpx.Response) -> str:
    """Where a redirect points: scheme, host and path, resolved against the request. The query
    and fragment are dropped, as a sign-in redirect can carry a token or a state value there.
    Empty when the response is not a redirect or names no `Location`."""
    location = response.headers.get("location") if response.is_redirect else None
    if not location:
        return ""
    target = urlsplit(urljoin(str(response.request.url), location))
    # No user:password@ from the netloc: rebuilt from the host alone.
    host = target.hostname or ""
    host = f"[{host}]" if ":" in host else host
    port = f":{target.port}" if target.port else ""
    return f", redirecting to {target.scheme}://{host}{port}{target.path}"


def _described(response: httpx.Response) -> str:
    """A body as an error message may name it: its type and size, never a byte of it.

    The message is logged as well as reported, and a log has no redaction mode, so an
    excerpt here reached the console under `metrics_only` (finding F26). The probe exists
    to show the bytes, on the operator's own terminal.
    """
    kind = response.headers.get("content-type", "none")
    return (
        f"content-type {kind!r}, {len(response.content)} bytes; body not shown, as it may hold "
        "personal data (tools/probe_agent.py shows it)"
    )


__all__ = [
    "DEFAULT_REQUEST_TEMPLATE",
    "RETRYABLE_STATUSES",
    "HTTPAdapter",
]
