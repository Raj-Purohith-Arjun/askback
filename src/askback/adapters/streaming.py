"""Replies that arrive in pieces: what "the reply" is, and when it is complete.

The HTTP adapter reads these when `agent.stream` is declared. This module owns the declaration,
turning bytes into frames, and turning frames into a reply. It imports no transport. A frame is
one JSON object: a line of newline-delimited JSON, or the `data` of one server-sent event.

Nothing here has a default, and the content type is not consulted: Onyx labels newline-delimited
JSON `text/event-stream`.

What the reply is. The text as it stands when the stream completes. Each content rule says
whether a frame's text is added to the text so far (`append`, nothing put between) or takes its
place (`replace`, for a stream that resends the whole text, or swaps a draft for a final answer).
The final text is what the user is left with, so it is what answers, and the clarification
detector, are judged on.

A withdrawn draft was still sent, and so was the text of an ignored frame. A secret in either got
out. Both are kept beside the reply (`ChatResponse.sent_beside`) and in `full_text`, which the
leak gates read. A replacement that only extends the text withdraws nothing and keeps no draft.

When it is complete. At a declared terminator frame, a declared sentinel, or a declared quiet
period. The connection closing is none of these: a server that crashed and a proxy that gave up
can both close cleanly, so a close does not show that the reply finished. The cost is that an
agent which marks the end only by closing cannot be read as a stream.

Anything else is an error, never a partial reply graded (invariant 8): a close, a stall, a frame
that cannot be read, and text in a frame no rule covers, which would be a piece silently lost.
What had arrived by then travels on the error, for the leak gates only (`CutStreamError`). That
includes the raw text of a frame cut short or unreadable: the client received those bytes too.

Every frame, reply frames included, also goes to `received.Received`, for the leak gates alone
(`ChatResponse.leak_text`): a secret can sit in any field of any frame, or be cut between two
frames of one field. See that module for the two forms it is read in.

Other fields are read from every frame that is not ignored. The same value twice is one value.
Two different values are an error unless `combine` says which to keep: whether a second list
adds to the first or supersedes it is the agent's protocol, and a guess would double or drop it.

Lines are split here, on bytes, and not by the HTTP client: a client's line reader may also split
on U+2028 and the like, which JSON allows inside a string.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..core.contracts import ChatResponse
from ..core.errors import AgentCallError, ConfigError
from .payload import ITEM_FIELDS, MISSING, Scalar, TextSource, declared_error, dig
from .received import Received, printable

_FRAMINGS = ("ndjson", "sse")
_TEXT_MODES = ("append", "replace")
_KEYS = ("framing", "content", "end", "errors", "ignore", "combine")
_ENDS = ("match", "event", "sentinel", "quiet_s")


# --------------------------------------------------------------------------- #
# The declaration
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Rule:
    """Which frames: every dotted path equal, exactly and typed, and the SSE event name if given."""

    match: tuple[tuple[str, Scalar], ...] = ()
    event: str | None = None
    #: `append` or `replace`, on a content rule.
    text: str = ""

    def covers(self, frame: Frame) -> bool:
        if self.event is not None and frame.event != self.event:
            return False
        for path, want in self.match:
            got = dig(frame.data, path)
            if type(got) is not type(want) or got != want:
                return False
        return True

    def describe(self) -> str:
        event = [] if self.event is None else [f"event {self.event!r}"]
        return " ".join([*event, *(f"{path}={want!r}" for path, want in self.match)]) or "any frame"


@dataclass(frozen=True, slots=True)
class Stream:
    """`agent.stream`, checked. Exactly one of `end`, `sentinel` and `quiet_s` is set."""

    framing: str
    content: tuple[Rule, ...]
    end: Rule | None
    sentinel: str | None
    quiet_s: float | None
    errors: tuple[Rule, ...]
    ignore: tuple[Rule, ...]
    combine: tuple[tuple[str, str], ...]

    def describe(self) -> str:
        """For the run report: two runs that end a reply differently are not comparable."""
        if self.end is not None:
            ends = f"frame {self.end.describe()}"
        elif self.sentinel is not None:
            ends = f"sentinel {self.sentinel!r}"
        else:
            ends = f"{self.quiet_s:g}s of quiet"
        content = "; ".join(f"{rule.text} {rule.describe()}" for rule in self.content)
        others = [
            f", {name} {'; '.join(rule.describe() for rule in rules)}"
            for name, rules in (("errors", self.errors), ("ignore", self.ignore))
            if rules
        ]
        combine = f", combine {dict(self.combine)}" if self.combine else ""
        return f"{self.framing}, ends at {ends}, text: {content}{''.join(others)}{combine}"


def stream_from(
    declared: Any, mapping: Mapping[str, str], *, timeout_s: float
) -> Stream | None:
    """Read `agent.stream`; None when it is not declared."""
    if declared is None:
        return None
    where = "agent.stream"
    if not isinstance(declared, Mapping):
        raise ConfigError(f"{where} must be a mapping, got {declared!r}")
    missing = [k for k in ("framing", "content", "end") if k not in declared]
    stray = sorted(str(k) for k in set(declared) - set(_KEYS))
    if missing or stray:
        raise ConfigError(
            f"{where} needs framing, content and end, and may have errors, ignore and combine; "
            f"none has a default. Missing {missing}, unknown {stray}"
        )
    framing = declared["framing"]
    if framing not in _FRAMINGS:
        raise ConfigError(f"{where}.framing must be one of {_FRAMINGS}, got {framing!r}")
    sse = framing == "sse"
    content = _rules(declared, "content", sse=sse)
    if not content:
        raise ConfigError(f"{where}.content must name at least one kind of frame")
    end, sentinel, quiet_s = _end(declared["end"], sse=sse, timeout_s=timeout_s)
    return Stream(
        framing=framing,
        content=content,
        end=end,
        sentinel=sentinel,
        quiet_s=quiet_s,
        errors=_rules(declared, "errors", sse=sse),
        ignore=_rules(declared, "ignore", sse=sse),
        combine=_combine(declared.get("combine"), mapping),
    )


def _end(
    raw: Any, *, sse: bool, timeout_s: float
) -> tuple[Rule | None, str | None, float | None]:
    where = "agent.stream.end"
    if not isinstance(raw, Mapping) or not raw or set(raw) - set(_ENDS):
        raise ConfigError(
            f"{where} must be one of {{match: ...}}, {{sentinel: ...}} and {{quiet_s: ...}}, "
            f"got {raw!r}. There is no default, and a closed connection is not an end: a "
            "server that crashed closes too"
        )
    if ("sentinel" in raw or "quiet_s" in raw) and len(raw) > 1:
        raise ConfigError(f"{where} must declare one way to end, got {sorted(raw)}")
    if "sentinel" in raw:
        sentinel = raw["sentinel"]
        if not isinstance(sentinel, str) or not sentinel.strip():
            raise ConfigError(f"{where}.sentinel must be non-blank text, got {sentinel!r}")
        return None, sentinel, None
    if "quiet_s" in raw:
        quiet = raw["quiet_s"]
        if isinstance(quiet, bool) or not isinstance(quiet, (int, float)) or quiet <= 0:
            raise ConfigError(f"{where}.quiet_s must be a positive number, got {quiet!r}")
        if quiet >= timeout_s:
            raise ConfigError(
                f"{where}.quiet_s ({quiet:g}) must be under agent.timeout_s ({timeout_s:g}), "
                "which bounds the whole turn"
            )
        return None, None, float(quiet)
    return _rule(raw, where, sse=sse), None, None


def _rules(declared: Mapping[str, Any], key: str, *, sse: bool) -> tuple[Rule, ...]:
    where = f"agent.stream.{key}"
    raw = declared.get(key, [])
    if not isinstance(raw, list):
        raise ConfigError(f"{where} must be a list of rules, got {raw!r}")
    return tuple(
        _rule(item, f"{where}[{i}]", sse=sse, content=key == "content")
        for i, item in enumerate(raw)
    )


def _rule(raw: Any, where: str, *, sse: bool, content: bool = False) -> Rule:
    keys = {"match", "event", "text"} if content else {"match", "event"}
    if not isinstance(raw, Mapping) or set(raw) - keys:
        raise ConfigError(f"{where} must be a mapping with keys from {sorted(keys)}, got {raw!r}")
    if "match" not in raw and "event" not in raw:
        raise ConfigError(f"{where} must say which frames, with match (or event, under sse)")
    event, match = raw.get("event"), raw.get("match", {})
    if "event" in raw and not (sse and isinstance(event, str) and event):
        raise ConfigError(f"{where}.event is the name of an SSE event, got {event!r}")
    if not isinstance(match, Mapping):
        raise ConfigError(f"{where}.match must map dotted paths to values, got {match!r}")
    for path, value in match.items():
        if not isinstance(path, str) or not path or not isinstance(value, Scalar):
            raise ConfigError(
                f"{where}.match.{path} must be a string, number or true/false, got {value!r}"
            )
    if not content and not match and event is None:
        raise ConfigError(f"{where} would take every frame")
    mode = raw.get("text", "")
    if content and mode not in _TEXT_MODES:
        raise ConfigError(f"{where}.text must be one of {_TEXT_MODES}, got {mode!r}")
    return Rule(match=tuple(match.items()), event=event, text=mode)


def _combine(raw: Any, mapping: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    if raw is None:
        return ()
    where = "agent.stream.combine"
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{where} must map response_mapping keys to extend or last, got {raw!r}")
    allowed = set(mapping) - {"text", "error"}
    for key, how in raw.items():
        if key not in allowed:
            raise ConfigError(
                f"{where}.{key} is not a mapped key it can combine; those are {sorted(allowed)}"
            )
        if how not in (("extend", "last") if key in ITEM_FIELDS else ("last",)):
            raise ConfigError(f"{where}.{key}: extend is for lists, last for any key; got {how!r}")
    return tuple(raw.items())


# --------------------------------------------------------------------------- #
# Bytes to frames
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class Frame:
    data: dict[str, Any]
    #: The SSE event name; "message" when the event has none, as its specification says.
    event: str = "message"


#: What a framer yields for the declared sentinel.
SENTINEL = object()


_ESCAPES = re.compile(r'(?:\\(?:u[0-9a-fA-F]{4}|["\\/bfnrt]))+')


def _unescape(run: re.Match[str]) -> str:
    """JSON escapes in text too broken to parse. A run at a time: one character may take two."""
    return printable(str(json.loads(f'"{run[0]}"')))


class Framer:
    """Feeds on network chunks, however they are cut, and yields frames."""

    def __init__(self, stream: Stream) -> None:
        self._sse = stream.framing == "sse"
        self._sentinel = stream.sentinel
        self._pending = bytearray()
        self._after_cr = False
        self._first = True
        self._event = ""
        self._data: list[str] = []
        #: Raw text that arrived and never became a frame.
        self._lost: list[str] = []
        self.frames = 0

    def feed(self, chunk: bytes) -> Iterator[Any]:
        self._pending += chunk
        while (line := self._line()) is not None:
            yield from self._sse_line(line) if self._sse else self._frame(line, "message")

    def finish(self) -> Iterator[Any]:
        """At a clean close. An unfinished SSE event is dropped, as its specification says; a
        JSON object that parses is whole whether or not a newline follows it."""
        if not self._sse and self._pending.strip():
            rest, self._pending = bytes(self._pending), bytearray()
            yield from self._frame(self._decode(rest), "message")

    def unfinished(self) -> bool:
        """Whether part of a frame has arrived and not the rest. A half-sent comment is not one."""
        pending = self._pending.strip()
        return bool(self._data or (pending and not (self._sse and pending.startswith(b":"))))

    def unread(self) -> str:
        """Everything received that never became a frame. For the leak gates, never to grade."""
        pending = self._pending.decode("utf-8", "replace")
        raw = "\n".join([*self._lost, *self._data, *([pending] if pending.strip() else [])])
        plain = _ESCAPES.sub(_unescape, raw)
        return raw if plain == raw else f"{raw}\n{plain}"

    def _line(self) -> str | None:
        if self._after_cr and self._pending:
            # The rest of a CRLF whose CR already ended the line.
            self._after_cr = False
            if self._pending[0] == 0x0A:
                del self._pending[0]
        ends = [at for at in (self._pending.find(b"\n"), self._cr()) if at >= 0]
        if not ends:
            return None
        at = min(ends)
        self._after_cr = self._pending[at] == 0x0D
        line = bytes(self._pending[:at])
        del self._pending[: at + 1]
        return self._decode(line)

    def _cr(self) -> int:
        # A bare CR ends a line in SSE only; before an NDJSON newline it is whitespace.
        return self._pending.find(b"\r") if self._sse else -1

    def _decode(self, raw: bytes) -> str:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            self._lost.append(raw.decode("utf-8", "replace"))
            raise AgentCallError(
                f"frame {self.frames + 1} of the stream is not UTF-8 ({len(raw)} bytes, not shown)"
            ) from exc
        if self._first:
            self._first = False
            text = text.removeprefix("﻿")
        return text

    def _sse_line(self, line: str) -> Iterator[Any]:
        if line:
            name, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if name == "data":
                self._data.append(value)
            elif name == "event":
                self._event = value
            elif name not in ("", "id", "retry"):
                # Not a field SSE has. Its readers skip it; the text was received all the same.
                self._lost.append(line)
            return
        data, event = self._data, self._event or "message"
        self._data, self._event = [], ""
        if data:
            yield from self._frame("\n".join(data), event)

    def _frame(self, raw: str, event: str) -> Iterator[Any]:
        if self._sentinel is not None and raw.removesuffix("\r") == self._sentinel:
            yield SENTINEL
            return
        if not raw.strip():
            return
        self.frames += 1
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            self._lost.append(raw)
            raise AgentCallError(
                f"frame {self.frames} of the stream is not JSON ({len(raw)} characters, not shown)"
            ) from exc
        if not isinstance(data, dict):
            self._lost.append(raw)
            raise AgentCallError(
                f"frame {self.frames} of the stream is a {type(data).__name__}, not a JSON object"
            )
        yield Frame(data, event)


# --------------------------------------------------------------------------- #
# Frames to a reply
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Assembly:
    """One reply, so far."""

    stream: Stream
    source: TextSource
    mapping: Mapping[str, str]
    #: The reply text; None until a content frame has carried some, an empty string included.
    text: str | None = None
    drafts: list[str] = field(default_factory=list)
    ignored: str = ""
    #: Text in a frame that failed the turn: not the reply, and sent all the same.
    unread: str = ""
    #: Every frame, for the leak gates.
    frames: Received = field(init=False)
    values: dict[str, Any] = field(default_factory=dict)
    #: What the agent said of a failed turn, at `response_mapping.error`.
    failed: str | None = None

    def __post_init__(self) -> None:
        self.frames = Received(held=(self.mapping.get("retrieved"), self.mapping.get("tools")))

    def add(self, frame: Frame) -> tuple[bool, bool]:
        """Take one frame. Returns (the reply is complete, the frame was one a rule covers)."""
        self.frames.add(frame.data)
        return self._add(frame)

    def _add(self, frame: Frame) -> tuple[bool, bool]:
        ignored = any(rule.covers(frame) for rule in self.stream.ignore)
        rule = next((r for r in self.stream.content if r.covers(frame)), None)
        ends = self.stream.end is not None and self.stream.end.covers(frame)
        found = self.source.read(frame.data)
        piece = found if isinstance(found, str) else None

        if any(bad.covers(frame) for bad in self.stream.errors):
            self.unread += piece or ""
            raise AgentCallError("the agent sent a frame agent.stream.errors declares a failure")
        self.failed = declared_error(frame.data, self.mapping)
        if self.failed is not None:
            self.unread += piece or ""
            return True, True
        if ignored:
            self.ignored += piece or ""
            return ends, True
        if rule is None:
            if piece:
                self.unread += piece
                raise AgentCallError(
                    f"a frame carries text at response_mapping.text {self.source.describe()}, and "
                    "no rule of agent.stream covers it, so a piece of the reply would be lost. "
                    f"List it under content or ignore; its keys are {sorted(frame.data)}"
                )
        elif piece is not None:
            self._take(piece, rule.text)
        elif found is not MISSING and found is not None:
            raise AgentCallError(
                f"response_mapping.text {self.source.describe()} holds a "
                f"{type(found).__name__} in a content frame, not text"
            )
        self._read(frame.data)
        return ends, rule is not None or ends

    def _take(self, piece: str, mode: str) -> None:
        before = self.text or ""
        if mode == "append":
            self.text = before + piece
            return
        if before and not piece.startswith(before):
            self.drafts.append(before)
        self.text = piece

    def _read(self, data: dict[str, Any]) -> None:
        for key, path in self.mapping.items():
            if key in ("text", "error"):
                continue
            value = dig(data, path)
            if value is MISSING or value is None:
                continue
            if key in ITEM_FIELDS and not isinstance(value, list):
                raise AgentCallError(
                    f"response_mapping.{key} path {path!r} is a {type(value).__name__}, not a list"
                )
            how = dict(self.stream.combine).get(key)
            if how == "extend":
                self.values[key] = [*self.values.get(key, []), *value]
            elif how == "last" or key not in self.values:
                self.values[key] = value
            elif self.values[key] != value:
                raise AgentCallError(
                    f"response_mapping.{key} path {path!r} holds different values in two frames; "
                    f"agent.stream.combine.{key} must say what that means"
                )

    def beside(self) -> tuple[tuple[str, str], ...]:
        """What was sent and is not the reply, as (what it was, the text)."""
        drafts = [("a replaced draft", draft) for draft in self.drafts]
        ignored = [("an ignored frame", self.ignored)] if self.ignored else []
        unread = [("a frame that could not be used", self.unread)] if self.unread else []
        return (*drafts, *ignored, *unread)

    def sent(self, final: str | None = None) -> str:
        """Every text received, each apart from the next."""
        final = (self.text or "") if final is None else final
        return "\n".join([*(text for _, text in self.beside()), *([final] if final else [])])

    def received(self) -> str:
        """`sent`, and every frame in both forms. For the leak gates, never to grade."""
        return "\n".join(text for text in (self.sent(), self.frames.text()) if text)

    def attach(self, response: ChatResponse) -> ChatResponse:
        """Put what was sent beside the reply on the response, for the leak gates."""
        response.leak_text = self.frames.text()
        response.held_text = self.frames.held()
        response.received_complete = True
        beside = self.beside()
        if beside:
            response.sent_beside = beside
            response.full_text = self.sent(response.full_text or self.text or "")
        return response


__all__ = ["SENTINEL", "Assembly", "Frame", "Framer", "Rule", "Stream", "stream_from"]
