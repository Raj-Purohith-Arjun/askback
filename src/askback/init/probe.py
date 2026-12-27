"""Sending the few messages `askback init` learns from.

A body counts as accepted when a 2xx answers it with text: a field of several words that is not
the question. A 2xx with none is listed with the refused bodies and the next body is tried: a 2xx
alone is not evidence that the agent read the body. (In the 2026-12-18 proof run, Open WebUI's
200 to the first body was taken as acceptance and the `messages` body was never tried.)

Copied from `tools/probe_agent.py`, which stays a single file that imports nothing from here. Every
request may reach a real assistant, so the most that can be sent is known before the first one, and
sending stops at the first answer that settles the question or shows that asking again cannot.

Redirects are not followed: the adapter does not follow them either, and a redirect to another host
would carry the caller's credentials there.
"""

from __future__ import annotations

import contextlib
import copy
import importlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import combinations
from typing import Any
from urllib.parse import urlsplit

from ..adapters.payload import fill
from ..core.errors import ConfigError
from ..core.hints import SCAN, remedy_for
from ..datasets.placeholders import run_token
from .infer import (
    ASKS,
    HISTORY,
    ID_KEYS,
    WHOLE,
    Planted,
    Reply,
    framing,
    holds_text,
    issued_id,
    keys_left,
    recalled,
)

#: Two different questions, so a value that merely repeats is easier to tell from one that varies.
QUESTIONS = ("What can you help me with?", "How do I get started?")

#: Request bodies to try, most common first. In a config's own placeholders. The one with an id is
#: second, not last, so that enough messages are left to test whether the agent reads it.
REQUEST_SHAPES: tuple[dict[str, Any], ...] = (
    {"message": "{message}"},
    {"message": "{message}", "session_id": "{session_id}"},
    {"query": "{message}"},
    {"question": "{message}"},
    {"text": "{message}"},
    {"input": "{message}"},
    {"prompt": "{message}"},
    {"messages": [{"role": "user", "content": "{message}"}]},
)
#: After a body is accepted: a second fresh conversation, then an issued session id sent back or,
#: with none issued, as much of the memory test as the rest of these allows.
HTTP_MAX = len(REQUEST_SHAPES) + 2

#: The memory test's messages. The word is not the smoke suite's, which must not meet it.
_PLANT = "For this conversation, my code word is {word}."
_ASK = "What code word did I give you earlier in this conversation?"
#: In which of the asks each key carries the planted id: a different half of them for each.
_HALVES = tuple(combinations(range(ASKS), ASKS // 2))
#: The same for a key tested alone. Alternating, so a bot that forgets is asked once.
_ALONE = (0, 2)

EMIT_EVENTS = (
    "message", "user_message", "chat_message", "send_message",
    "chat", "query", "ask", "send", "user_query",
)  # fmt: skip
SOCKETIO_SHAPES: tuple[Any, ...] = (
    {"message": "{message}"},
    {"text": "{message}"},
    {"query": "{message}"},
    {"message": "{message}", "session_id": "{session_id}"},
    "{message}",
)

#: Keys that carry the question in some shape above. A given field may not replace one.
_QUESTION_KEYS = {k for shape in REQUEST_SHAPES for k in shape if k != "session_id"}
#: Statuses that say the body is not what is wrong, so another body would be a wasted message.
_STOP = frozenset({301, 302, 303, 307, 308, 401, 403, 404, 405, 429})
MAX_BYTES = 1024 * 1024
_BEARER = "--header 'Authorization: Bearer ${AGENT_TOKEN}'"
_PAGE = (
    "the URL answered with an HTML page, not a chat API: a web app's front page or sign-in page "
    "looks like this"
)
_NEXT_PAGE = (
    "Give the URL that takes a chat message (the agent's API documentation names it). "
    f"If it needs a sign-in, add {_BEARER}."
)
_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


# --------------------------------------------------------------------------- #
# What a person gave
# --------------------------------------------------------------------------- #


def resolve(value: Any, where: str) -> Any:
    """`value` with each `${NAME}` read from the environment, for sending.

    The config keeps the reference. An unset one is refused: the loader reads it as empty, and the
    agent would be probed as somebody with no credentials.
    """
    if isinstance(value, str):
        for name in _REFERENCE.findall(value):
            if name not in os.environ:
                raise ConfigError(f"{where} uses ${{{name}}}, which is not set in the environment")
        if "${" in _REFERENCE.sub("", value):
            raise ConfigError(f"{where}: write an environment variable as ${{NAME}}, with no default")
        return _REFERENCE.sub(lambda m: os.environ[m.group(1)], value)
    if isinstance(value, dict):
        return {k: resolve(v, where) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, where) for v in value]
    return value


def parse_headers(items: Sequence[str]) -> dict[str, str]:
    """Read `--header "NAME: VALUE"`. The value must hold a `${VAR}`, since it goes in a file."""
    headers: dict[str, str] = {}
    for item in items:
        name, found, value = item.partition(":")
        if not found or not name.strip() or not value.strip():
            raise ConfigError("--header needs 'NAME: VALUE'")
        if not _REFERENCE.search(value):
            # The value is not repeated: it may be the secret.
            raise ConfigError(
                f"--header {name.strip()}: the value goes in the config file, so give it as an "
                "environment variable, in single quotes: 'Authorization: Bearer ${AGENT_TOKEN}'"
            )
        headers[name.strip()] = value.strip()
    return headers


def parse_fields(items: Sequence[str]) -> dict[str, Any]:
    """Read `--field NAME=VALUE`. VALUE is JSON when it parses, else text."""
    fields: dict[str, Any] = {}
    for item in items:
        name, found, value = item.partition("=")
        if not found or not name:
            raise ConfigError("--field needs NAME=VALUE")
        if name in _QUESTION_KEYS:
            raise ConfigError(f"--field {name}: the question goes there")
        try:
            fields[name] = json.loads(value)
        except ValueError:
            fields[name] = value
    return fields


def check_url(url: str, *, socketio: bool) -> str:
    """The host, for printing. A URL with a password in it would be written to a file."""
    parts = urlsplit(url)
    schemes = ("http", "https", "ws", "wss") if socketio else ("http", "https")
    if parts.scheme not in schemes:
        hint = " For a Socket.IO server add --socketio." if parts.scheme in ("ws", "wss") else ""
        raise ConfigError(f"the URL must start with {' or '.join(s + '://' for s in schemes)}.{hint}")
    if not parts.hostname:
        raise ConfigError(f"the URL has no host: {parts.scheme}://")
    if "@" in parts.netloc:
        raise ConfigError("the URL holds a user name or password. Send it with --header instead")
    return parts.netloc


# --------------------------------------------------------------------------- #
# HTTP
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Probed:
    """What was sent over HTTP and what came back.

    A problem with a known remedy carries it in `next_step`; any other problem carries none, since
    a remedy chosen without knowing the cause is the stranger test's wrong turn (2026-12-08).
    """

    sent: int = 0
    #: Config request template that was accepted, or None.
    template: dict[str, Any] | None = None
    evidence: str = ""
    replies: list[Reply] = field(default_factory=list)
    follow_up: Reply | None = None
    #: What was sent to see whether the agent remembers. None when an issued id came first.
    planted: Planted | None = None
    #: Why there is nothing to write a config from; "" when there is.
    problem: str = ""
    #: What a person should know that did not stop the probe.
    notes: list[str] = field(default_factory=list)
    #: What to change, when the problem has a known remedy; "" when it does not (never a guess).
    next_step: str = ""


@dataclass(frozen=True, slots=True)
class _Answer:
    status: int | None
    raw: bytes = b""
    ended: str = "complete"
    error: str = ""
    content_type: str = ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _read_body(response: Any, deadline: float) -> tuple[bytes, str]:
    """What arrived, and how reading ended. See `read_body` in tools/probe_agent.py."""
    raw = b""
    while True:
        if time.monotonic() > deadline:
            return raw, "deadline"
        if len(raw) > MAX_BYTES:
            return raw[:MAX_BYTES], "size limit"
        try:
            piece = response.read1(65536)
        except TimeoutError:
            return raw, "deadline"
        except Exception:  # noqa: BLE001 - whatever broke, the reply was cut, and that is reported
            return raw, "connection dropped"
        if piece:
            raw += piece
            continue
        if getattr(response, "length", None):
            return raw, "connection dropped"  # it promised more bytes than it sent
        framed = response.headers.get("Content-Length") or response.headers.get("Transfer-Encoding")
        return raw, "complete" if framed else "closed"


def _post(url: str, body: Mapping[str, Any], headers: Mapping[str, str], timeout: float) -> _Answer:
    request = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json", **headers},
    )  # fmt: skip
    deadline = time.monotonic() + timeout
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            raw, ended = _read_body(response, deadline)
            return _Answer(response.status, raw, ended, content_type=response.headers.get("Content-Type", ""))
    except urllib.error.HTTPError as exc:
        exc.close()
        return _Answer(exc.code)
    except Exception as exc:  # noqa: BLE001 - documented boundary: any failure to connect is the result
        # The type alone: some messages repeat the URL, which can hold a key.
        reason = getattr(exc, "reason", None)
        return _Answer(None, error=type(reason if isinstance(reason, Exception) else exc).__name__)


def probe_http(
    url: str,
    *,
    questions: Sequence[str] = QUESTIONS,
    headers: Mapping[str, str],
    fields: Mapping[str, Any],
    timeout: float,
) -> Probed:
    """Find a body the agent accepts, then ask again in a fresh conversation."""
    out = Probed()
    url, headers = resolve(url, "the URL"), resolve(dict(headers), "--header")
    given = resolve(dict(fields), "--field")

    def ask(template: Mapping[str, Any], question: str, **more: Any) -> tuple[_Answer, Reply]:
        values = {"message": question, "session_id": f"askback-init-{uuid.uuid4().hex}"}
        shape = {k: v for k, v in template.items() if k not in given}
        # Given fields are sent as they are, whatever they hold.
        body = {**fill(shape, values), **copy.deepcopy(given), **more}
        out.sent += 1
        answer = _post(url, body, headers, timeout)
        return answer, Reply(question, body, answer.raw, answer.ended)

    refused: list[str] = []
    for shape in REQUEST_SHAPES:
        name = "{" + ", ".join(f"{key}: ..." for key in shape) + "}"
        answer, reply = ask(shape, questions[0])
        if answer.status is None:
            out.problem = f"the agent could not be reached ({answer.error})"
            return out
        if 200 <= answer.status < 300:
            problem, page = _unusable(reply), is_html_page(answer.content_type, answer.raw)
            if not problem and not page and not holds_text(reply):
                # Answered, but with nothing to read: not evidence that this body was taken.
                refused.append(f"{name} ({answer.status}, no reply text)")
                continue
            out.replies.append(reply)
            out.problem, out.next_step = problem, ""
            if page:
                out.problem, out.next_step = _PAGE, _NEXT_PAGE
            out.template = {**shape, **fields}
            out.evidence = f"{name} was accepted ({answer.status})"
            if refused:
                out.evidence = f"{', '.join(refused)} refused; {out.evidence}"
            break
        refused.append(f"{name} ({answer.status})")
        if answer.status in _STOP:
            out.problem = f"the agent answered {answer.status}, and another request body would not help"
            out.next_step = _status_next(answer.status, bool(headers))
            if 300 <= answer.status < 400:
                out.problem += ". It redirects: give the URL it redirects to"
            return out
    if out.template is None:
        out.problem = f"no request body was accepted: {', '.join(refused)}"
    if out.problem or out.template is None:
        return out

    answer, second = ask(out.template, questions[-1])
    if answer.status is None or not 200 <= answer.status < 300:
        why = answer.error or answer.status
        out.notes.append(f"The second request failed ({why}), so every guess rests on one reply.")
        return out
    out.replies.append(second)
    out.problem = _unusable(second)
    if is_html_page(answer.content_type, answer.raw):
        out.problem, out.next_step = _PAGE, _NEXT_PAGE
    if out.problem:
        return out

    issued = issued_id(out.replies)
    key = issued[0].rpartition(".")[2] if issued else ""
    if issued and key not in out.replies[0].sent:
        answer, follow = ask(out.template, questions[0], **{key: issued[1]})
        if answer.status is not None and 200 <= answer.status < 300:
            out.follow_up = follow
    if not issued:
        out.planted = _memory(out, ask, given)
    return out


def _run_id() -> str:
    """An id in the form a run sends, so an agent that refuses that form refuses it here."""
    return f"run_{uuid.uuid4().hex[:10]}.{secrets.token_hex(4)}:init:memory"


def _memory(
    out: Probed, ask: Callable[..., tuple[_Answer, Reply]], given: Mapping[str, Any]
) -> Planted:
    """Give the agent a code word and ask for it, within what is left of `HTTP_MAX`.

    A `messages` body is sent its own history, in one request. Any other body is sent candidate id
    keys together: which key the agent reads shows in which asks bring the word back.
    """
    template = out.template or {}
    word = f"MARLOWE-{run_token(secrets.token_hex(8))}"
    plant = _PLANT.format(word=word)

    def answered(answer: _Answer) -> bool:
        return answer.status is not None and 200 <= answer.status < 300

    if HISTORY["path"] in template:
        said = (("user", plant), ("assistant", "Understood."), ("user", _ASK))
        answer, reply = ask(
            template, _ASK, messages=[{"role": role, "content": text} for role, text in said]
        )
        if not answered(answer):
            return Planted(stopped=f"a request with a resent history failed ({answer.error or answer.status})")
        return Planted(word, handed=reply)

    own = template.get("session_id") == "{session_id}"
    keys = ("session_id",) if own else tuple(k for k in ID_KEYS if k not in template)
    if HTTP_MAX - out.sent < 1 + ASKS:
        return Planted(stopped="too few messages were left to test whether the agent remembers one")
    if not keys:
        return Planted(stopped="every id key askback tries was given with --field")
    halves = {keys[0]: _ALONE} if own else dict(zip(keys, _HALVES, strict=False))
    home = _run_id()
    answer, reply = ask(template, plant, **dict.fromkeys(keys, home))
    if not answered(answer):
        return Planted(
            stopped=f"a request with an id sent as {', '.join(keys)} failed ({answer.error or answer.status})"
        )
    planted = Planted(word, keys, reply)
    recalls: list[bool | None] = []
    for turn in range(ASKS):
        fresh = _run_id()
        answer, reply = ask(template, _ASK, **{k: home if turn in halves[k] else fresh for k in keys})
        if not answered(answer):
            return Planted(
                stopped=f"a question about an earlier message failed ({answer.error or answer.status})"
            )
        planted = replace(planted, asks=(*planted.asks, reply))
        recalls.append(recalled(reply, word, out.replies))
        if not keys_left(planted, recalls):
            break  # no key can explain the answers any more
    return planted


def is_html_page(content_type: str, raw: bytes) -> bool:
    """A web page, from its bytes: a body that opens as markup. The type only supports it, and a
    page claimed from a header alone (an empty body, or JSON under `text/html`) would be a claim
    from absent input."""
    opening = raw.lstrip()[:64].lower()
    if not opening.startswith(b"<"):
        return False
    kind = content_type.split(";")[0].strip().lower()
    return kind in ("text/html", "application/xhtml+xml") or opening.startswith(
        (b"<!doctype html", b"<html")
    )


def _status_next(status: int, headers_given: bool) -> str:
    """The sentence `core.hints` settled for this status, in scan's own flags. A status with none
    (a redirect, 429) gets none: the first has its own sentence and the second has no remedy
    that scan can name."""
    return remedy_for(status, replace(SCAN, credentials_sent=headers_given))


def _unusable(reply: Reply) -> str:
    if reply.ended not in WHOLE:
        return f"a reply was cut ({reply.ended}), and half a reply shows nothing for certain"
    if framing(reply.raw) is None:
        return (
            "the agent answered with something that is neither one JSON object nor a stream of "
            "them. A sign-in page looks like this"
        )
    return ""


# --------------------------------------------------------------------------- #
# Socket.IO
# --------------------------------------------------------------------------- #


def socketio_max(event: str | None) -> int:
    return len(SOCKETIO_SHAPES) * (1 if event else len(EMIT_EVENTS))


def probe_socketio(
    url: str,
    *,
    question: str,
    namespace: str,
    event: str | None,
    headers: Mapping[str, str],
    fields: Mapping[str, Any],
    timeout: float,
    quiet_after: float,
) -> dict[str, Any]:
    """Find an event and payload that get an answer, and record every event that comes back.

    The result holds `sent`, and either `accepted` and `events` or `problem`.
    """
    sio: Any = importlib.import_module("socketio")
    url, headers = resolve(url, "the URL"), resolve(dict(headers), "--header")
    sent = 0

    def failed(problem: str) -> dict[str, Any]:
        return {"sent": sent, "accepted": None, "events": [], "problem": problem}

    for name in [event] if event else EMIT_EVENTS:
        for shape in SOCKETIO_SHAPES:
            values = {"message": question, "session_id": f"askback-init-{uuid.uuid4().hex}"}
            template = {**shape, **fields} if isinstance(shape, dict) else shape
            payload = {**fill(shape, values), **fields} if isinstance(shape, dict) else question
            captured: list[dict[str, Any]] = []
            started = time.monotonic()
            # A fresh client per attempt: a late answer to the last one must not land in this list.
            client = sio.Client(reconnection=False, logger=False, engineio_logger=False)

            def record(heard: str, *args: Any, sink: list[dict[str, Any]] = captured) -> None:
                sink.append({"event": heard, "args": list(args)})

            client.on("*", record, namespace=namespace)
            ended = "deadline"
            try:
                client.connect(url, namespaces=[namespace], headers=dict(headers), wait_timeout=15)
                # A greeting on connect is not an answer, so only what follows the emit counts.
                client.sleep(0.4)
                before = len(captured)
                sent += 1
                client.emit(name, payload, namespace=namespace)
                count, since = before, time.monotonic()
                # Ended by silence: the name of the event that ends a reply is not known yet.
                while time.monotonic() - started < timeout:
                    client.sleep(0.1)
                    if len(captured) != count:
                        count, since = len(captured), time.monotonic()
                    elif time.monotonic() - since > quiet_after:
                        ended = "quiet"
                        break
            except Exception as exc:  # noqa: BLE001 - documented boundary: the failure is the result
                return failed(
                    f"the connection failed ({type(exc).__name__}). Check the URL, "
                    f"--namespace ({namespace}) and --header"
                )
            finally:
                with contextlib.suppress(Exception):
                    client.disconnect()
            events = captured[before:]
            if events and ended == "deadline":
                return failed("the agent was still sending at the time limit, so the reply was cut")
            if events:
                return {
                    "sent": sent,
                    "events": events,
                    "problem": "",
                    "accepted": {"namespace": namespace, "emit_event": name, "payload": template},
                }
    return failed("it connected, but nothing sent got an answer. Give the event's name with --event")


__all__ = [
    "EMIT_EVENTS", "HTTP_MAX", "Probed", "QUESTIONS", "REQUEST_SHAPES", "SOCKETIO_SHAPES", "check_url",
    "parse_fields", "parse_headers", "probe_http", "probe_socketio", "resolve", "socketio_max",
]  # fmt: skip
