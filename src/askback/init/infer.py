"""What recorded replies show about an agent's API, and what they do not.

Pure: bytes in, guesses out. Each guess carries the evidence for it, and each setting that could
not be guessed carries the reason. Evidence names keys, types and counts, never reply text: it is
written into a config file, and the reply may be private.

The rule throughout is that evidence pointing two ways is no evidence. Two fields that could be
the reply are both named and neither is chosen, because a config that reads the wrong one still
runs, and grades the wrong text. A reply that was cut shows nothing at all.

One shape breaks a tie: text in a list of similar objects ranks below a single top-level string,
because a list of passages is multi-word text too (F71). The shape decides, never the field's name.

Optional fields (a route, citations, tool calls) need a fitting name and a fitting shape, and are
still only proposed. A name alone once had 12 of 16 cases reading the wrong field (F47). Passages
need no fitting list name when every item has an id and several words.

How the agent keeps a conversation is shown by a word it recalls, not by a field's name: a word
planted under an id must come back under it and not under a fresh one. Where the history is resent
the word is in the request itself, so a reply that quotes the request shows nothing.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..adapters.payload import ITEM_FIELDS, MISSING, dig
from ..core.contracts import ResponseStatus

#: How reading a reply can end without being cut. "closed" is a reply with no length to check.
WHOLE = ("complete", "closed")

#: Where an agent may read a conversation id we send. Only a place to try: the key written is the
#: one the agent recalled a word under (`Planted`).
ID_KEYS = ("sessionId", "session_id", "conversation_id", "conversationId", "chatId", "thread_id")
#: Asks for a planted word: every key carries the planted id in two and a fresh one in two, so a
#: single reply that misses the word leaves a pattern no key fits.
ASKS = 4
#: Where a `messages` body holds the conversation, as the request that showed it was read.
HISTORY = {
    "path": "messages", "include_current": True, "role_key": "role", "content_key": "content",
    "user_role": "user", "agent_role": "assistant",
}  # fmt: skip
_INDEX = re.compile(r"(?<![^.])\d+(?![^.])")

_STATUSES = frozenset(s.value for s in ResponseStatus) - {ResponseStatus.UNKNOWN.value}
_SESSION_KEY = re.compile(r"(chat_?)?(session|conversation|thread)(_?id)?", re.IGNORECASE)
_TAG = re.compile(r"<([A-Za-z][\w-]*)>")
_WORD = re.compile(r"[A-Za-z_-]+")
#: Names that fit a scalar field. A fitting shape is needed as well.
_SCALAR_NAMES = {
    "route": ("route", "agent", "sub_agent", "agent_name"),
    "intent": ("intent",),
}
_ERROR_NAMES = ("error", "error_msg", "error_message")
_LIST_NAMES = {
    "retrieved": ("retrieved", "sources", "documents", "passages", "chunks", "contexts"),
    "citations": ("citations", "references"),
    "tools": ("tools", "tool_calls"),
}
#: Names each required item field goes by, askback's own first.
_ITEM_NAMES = {
    "doc_id": ("doc_id", "document_id", "id"),
    "text": ("text", "content", "passage"),
    "name": ("name", "tool", "tool_name", "function.name"),
}


@dataclass(frozen=True, slots=True)
class Reply:
    """One recorded reply, and the question and body that got it."""

    question: str
    sent: dict[str, Any]
    raw: bytes
    #: "complete", "closed", or how it was cut.
    ended: str


@dataclass(frozen=True, slots=True)
class Planted:
    """What was sent to see whether a word given in one message is there in a later one.

    Either `plant` gave the word under one id and each of `asks` asked for it with no word in it, or
    `handed` is one request that held the word in its own history. `stopped` says why it was not
    finished.
    """

    word: str = ""
    keys: tuple[str, ...] = ()
    plant: Reply | None = None
    asks: tuple[Reply, ...] = ()
    handed: Reply | None = None
    stopped: str = ""


@dataclass(frozen=True, slots=True)
class Guess:
    """A setting, its guessed value, and why. `live` ones are needed to run at all."""

    setting: str
    value: Any
    evidence: str
    live: bool = False


@dataclass(frozen=True, slots=True)
class Gap:
    """A setting that could not be guessed, why, and the values it might be."""

    setting: str
    why: str
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Inference:
    #: "json", "ndjson", "sse", or None when the replies do not show one.
    transport: str | None = None
    guesses: tuple[Guess, ...] = ()
    gaps: tuple[Gap, ...] = ()


@dataclass(slots=True)
class _Found:
    guesses: list[Guess] = field(default_factory=list)
    gaps: list[Gap] = field(default_factory=list)

    def guess(self, setting: str, value: Any, evidence: str, *, live: bool = False) -> None:
        self.guesses.append(Guess(setting, value, evidence, live))

    def gap(self, setting: str, why: str, candidates: Sequence[str] = ()) -> None:
        self.gaps.append(Gap(setting, why, tuple(candidates)))


@dataclass(frozen=True, slots=True)
class _Frame:
    data: Any
    event: str | None = None


# --------------------------------------------------------------------------- #
# Framing
# --------------------------------------------------------------------------- #


def _loaded(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return MISSING


def framing(raw: bytes) -> str | None:
    """Which of json, ndjson and sse these bytes are. The content type is sometimes wrong."""
    text = raw.decode("utf-8", "replace")
    if isinstance(_loaded(text), dict):
        return "json"
    lines = [line for line in re.split(r"\r\n|\r|\n", text) if line.strip()]
    if any(line.startswith("data:") for line in lines):
        fields = ("data:", "event:", "id:", "retry:", ":")
        return "sse" if all(line.startswith(fields) for line in lines) else None
    if len(lines) > 1 and all(isinstance(_loaded(line), dict) for line in lines):
        return "ndjson"
    return None


def frames(raw: bytes, kind: str) -> list[_Frame]:
    """The frames of a reply. Data that is not JSON, such as a sentinel, stays a string."""
    text = raw.decode("utf-8", "replace")
    if kind == "json":
        return [_Frame(_loaded(text))]
    if kind == "ndjson":
        return [_Frame(_loaded(line)) for line in re.split(r"\r\n|\r|\n", text) if line.strip()]
    out: list[_Frame] = []
    for block in re.split(r"(?:\r\n|\r|\n){2,}", text):
        data: list[str] = []
        event: str | None = None
        for line in re.split(r"\r\n|\r|\n", block):
            name, _, value = line.partition(":")
            value = value.removeprefix(" ")
            if name == "data":
                data.append(value)
            elif name == "event":
                event = value
        if data:
            joined = "\n".join(data)
            parsed = _loaded(joined)
            out.append(_Frame(joined if parsed is MISSING else parsed, event))
    return out


# --------------------------------------------------------------------------- #
# Walking a payload
# --------------------------------------------------------------------------- #


def _walk(node: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    """Every (dotted path, value) below `node`. A key holding a dot cannot be in a path."""
    if isinstance(node, dict):
        children = [(str(k), v) for k, v in node.items() if "." not in str(k) and str(k)]
    elif isinstance(node, list):
        children = [(str(i), v) for i, v in enumerate(node)]
    else:
        return
    for key, value in children:
        here = f"{path}.{key}" if path else key
        yield here, value
        yield from _walk(value, here)


def _last(path: str) -> str:
    return path.rpartition(".")[2]


def _values(reply: Sequence[_Frame], path: str) -> list[Any]:
    found = [dig(frame.data, path) for frame in reply]
    return [value for value in found if value is not MISSING]


def _paths(replies: Sequence[Sequence[_Frame]]) -> list[str]:
    """Every path present in every reply, in order of first appearance."""
    per_reply = [dict.fromkeys(p for f in reply for p, _ in _walk(f.data)) for reply in replies]
    return [p for p in per_reply[0] if all(p in seen for seen in per_reply[1:])]


def _repeated(parsed: Sequence[Sequence[_Frame]]) -> list[str]:
    """Paths of lists of similar objects: the same keys in every item, two or more in some reply.

    One object is not a repetition (a reply can sit in a list of one), and items with a `type` are
    blocks that can hold the reply itself (F37).
    """
    out: list[str] = []
    for path in _paths(parsed):
        lists = [v for r in parsed for v in _values(r, path)]
        if not all(isinstance(v, list) for v in lists) or not any(len(v) > 1 for v in lists):
            continue
        items = [x for v in lists for x in v]
        if all(isinstance(x, dict) and not isinstance(x.get("type"), str) for x in items) and (
            len({frozenset(x) for x in items}) == 1
        ):
            out.append(path)
    return out


def _multi_word(text: str) -> bool:
    return len(text.split()) > 1


# --------------------------------------------------------------------------- #
# The inference
# --------------------------------------------------------------------------- #


def infer(
    replies: Sequence[Reply], *, follow_up: Reply | None = None, planted: Planted | None = None
) -> Inference:
    """What `replies`, each to a fresh conversation, show. `follow_up` sent an issued id back, and
    `planted` tried whether a word is remembered."""
    if not replies:
        return Inference(gaps=(Gap("transport", "no reply was recorded"),))
    for reply in replies:
        if reply.ended not in WHOLE:
            return Inference(gaps=(Gap("transport", f"a reply was cut ({reply.ended})"),))
    kinds = [framing(reply.raw) for reply in replies]
    if None in kinds:
        why = "a reply was neither one JSON object nor a stream of them"
        return Inference(gaps=(Gap("transport", why),))
    if len(set(kinds)) > 1:
        return Inference(gaps=(Gap("transport", f"the replies differ in kind: {kinds}"),))
    kind = str(kinds[0])
    parsed = [frames(reply.raw, kind) for reply in replies]

    found = _Found()
    lists = _lists(found, parsed)
    if kind == "json":
        _text(found, parsed, replies, lists)
    else:
        found.guess(
            "stream.framing", kind, f"every line of {len(replies)} reply(s) fits it", live=True
        )
        content = _content(found, parsed, replies, lists)
        _end(found, parsed, content)
    _scalars(found, parsed)
    _session(found, replies, parsed, follow_up, planted)
    _spans(found, parsed)
    return Inference(kind, tuple(found.guesses), tuple(found.gaps))


def holds_text(reply: Reply) -> bool:
    """Whether one whole reply holds a field of several words that is not the question echoed.

    What a 2xx must show before its request body counts as accepted: a body that is answered with
    no text at all is not evidence that the agent read it.
    Text inside typed items counts: it is there, even where its mapping must be declared.
    """
    if reply.ended not in WHOLE:
        return False
    kind = framing(reply.raw)
    if kind is None:
        return False
    parsed = [frames(reply.raw, kind)]
    return bool(_text_paths(parsed, [reply], _lists(_Found(), parsed)))


def _text_paths(
    parsed: Sequence[Sequence[_Frame]], replies: Sequence[Reply], lists: Sequence[str]
) -> list[str]:
    """Paths whose text, joined over a reply, is several words and not the question echoed."""

    def fits(path: str) -> bool:
        for reply, recorded in zip(parsed, replies, strict=True):
            values = _values(reply, path)
            if not all(isinstance(v, str) or v is None for v in values):
                return False
            text = "".join(v for v in values if v)
            if not _multi_word(text):
                return False
            if text.strip().casefold() == recorded.question.strip().casefold():
                return False
        return not any(path.startswith(f"{name}.") for name in lists)

    return [path for path in _paths(parsed) if fits(path)]


def _typed_block(reply: Sequence[_Frame], path: str) -> str | None:
    """The list `path` goes through whose items carry a `type`, if there is one."""
    parts = path.split(".")
    for i, part in enumerate(parts):
        if part.isdigit() and i:
            parent = ".".join(parts[: i])
            for items in _values(reply, parent):
                if isinstance(items, list) and any(
                    isinstance(x, dict) and isinstance(x.get("type"), str) for x in items
                ):
                    return parent
    return None


def _text(
    found: _Found,
    parsed: Sequence[Sequence[_Frame]],
    replies: Sequence[Reply],
    lists: Sequence[str],
) -> None:
    setting = "response_mapping.text"
    paths = _text_paths(parsed, replies, lists)
    n = len(replies)
    evidence = f"the only multi-word text in {n} of {n} replies"
    if len(paths) > 1:
        repeated = _repeated(parsed)
        rest = [p for p in paths if not any(p.startswith(f"{name}.") for name in repeated)]
        if len(rest) == 1 and "." not in rest[0]:
            evidence = (
                f"the only top-level multi-word text in {n} of {n} replies. "
                "The rest is in lists of similar objects"
            )
            paths = rest
    if not paths:
        found.gap(setting, "no field held several words, other than the question, in every reply")
    elif len(paths) > 1:
        found.gap(setting, f"{len(paths)} fields could be the reply", sorted(paths))
    elif block := _typed_block(parsed[0], paths[0]):
        found.gap(
            setting,
            f"the text is in {block!r}, a list of typed items, and its position can move. "
            "Declare it as {path, select, field, join}",
            paths,
        )
    else:
        found.guess(setting, paths[0], evidence, live=True)


def _content(
    found: _Found,
    parsed: Sequence[Sequence[_Frame]],
    replies: Sequence[Reply],
    lists: Sequence[str],
) -> str | None:
    """Guess where a stream's text is and how it adds up; the path, when there is only one."""
    before = len(found.guesses)
    _text(found, parsed, replies, lists)
    if len(found.guesses) == before:
        found.gap("stream.content", "which field holds the text is not known")
        return None
    path = str(found.guesses[-1].value)
    modes = set()
    for reply in parsed:
        carrying = [f for f in reply if isinstance(t := dig(f.data, path), str) and t]
        if why := _kinds(carrying, path):
            found.gap("stream.content", why)
            return path
        modes.add(_mode([dig(f.data, path) for f in carrying]))
    if modes == {"append"} or modes == {"replace"}:
        how = modes.pop()
        evidence = (
            "each piece continues the text so far"
            if how == "append"
            else "each piece repeats the text so far and extends it"
        )
        found.guess(
            "stream.content", [{"match": {}, "text": how}],
            f"{evidence}, in {len(parsed)} stream(s)", live=True,
        )  # fmt: skip
    else:
        found.gap("stream.content", "the pieces do not show whether they append or replace")
    return path


def _kinds(carrying: Sequence[_Frame], path: str) -> str:
    """Why the frames that carry text are not all one kind; "" when they are.

    Two kinds may be a draft and the answer that replaces it, which must not be joined. An id or
    a timestamp differs on every frame too, but is not made of letters alone.
    """
    if len({f.event for f in carrying}) > 1:
        return "frames with different SSE event names carry text: one may replace another"
    seen: dict[str, set[Any]] = {}
    for frame in carrying:
        for other, value in _walk(frame.data):
            if other != path and (
                isinstance(value, bool) or (isinstance(value, str) and _WORD.fullmatch(value))
            ):
                seen.setdefault(other, set()).add(value)
    split = sorted(p for p, values in seen.items() if len(values) > 1)
    if split:
        return f"frames that carry text differ in {', '.join(split)}: one kind may replace another"
    return ""


def _mode(pieces: Sequence[str]) -> str:
    if len(pieces) < 2:
        return ""
    if all(b.startswith(a) for a, b in zip(pieces, pieces[1:], strict=False)):
        # Short pieces can start alike by chance, so growth has to be seen more than once.
        return "replace" if len(set(pieces)) > 2 else ""
    return "append"


def _end(found: _Found, parsed: Sequence[Sequence[_Frame]], content: str | None) -> None:
    setting = "stream.end"
    if len(parsed) < 2:
        found.gap(setting, "one stream is not enough to tell an end marker from its content")
        return
    n = len(parsed)
    lasts = [reply[-1] for reply in parsed]
    sentinel = lasts[0].data
    if isinstance(sentinel, str) and all(
        r[-1].data == sentinel and sentinel not in [f.data for f in r[:-1]] for r in parsed
    ):
        found.guess(
            setting, {"sentinel": sentinel},
            f"the last event, and no earlier one, in {n} of {n} streams", live=True,
        )  # fmt: skip
        return
    event = lasts[0].event
    if event and all(
        r[-1].event == event and event not in [f.event for f in r[:-1]] for r in parsed
    ):
        found.guess(
            setting, {"event": event},
            f"the last event's name, and no earlier one's, in {n} of {n} streams", live=True,
        )  # fmt: skip
        return

    def marks(path: str, value: Any) -> bool:
        return all(
            dig(r[-1].data, path) == value
            and not any(dig(f.data, path) == value for f in r[:-1])
            for r in parsed
        )

    # Not numbers: a counter can end on the same value twice. Not several words, and not the
    # text's own path: the last word of an answer is not an end.
    found_marks = [
        (path, value)
        for path, value in _walk(lasts[0].data)
        if path != content
        and (isinstance(value, bool) or (isinstance(value, str) and value and not _multi_word(value)))
        and marks(path, value)
    ]
    flags = [(p, v) for p, v in found_marks if isinstance(v, bool)]
    chosen = flags if len(flags) == 1 else found_marks
    # With no text path known, a single word might be the text itself.
    if len(chosen) == 1 and (content is not None or isinstance(chosen[0][1], bool)):
        path, value = chosen[0]
        found.guess(
            setting, {"match": {path: value}},
            f"{path} has this value on the last frame, and on no earlier one, in {n} of {n} streams",
            live=True,
        )  # fmt: skip
    elif chosen:
        found.gap(setting, "more than one field could mark the end", sorted(p for p, _ in chosen))
    else:
        found.gap(
            setting,
            "nothing marks the end but the connection closing, which is not an end: a server "
            "that crashed closes too",
        )


def _lists(found: _Found, parsed: Sequence[Sequence[_Frame]]) -> list[str]:
    """Propose the lists of passages, citations and tool calls; the paths recognised by name.

    A list found by shape alone is not among those paths: it may be where the reply is.
    """
    taken: list[str] = []
    for key, names in _LIST_NAMES.items():
        fits: list[tuple[str, Any, str]] = []
        for path in _paths(parsed):
            if _last(path) in names and (fit := _list_fit(key, path, parsed)):
                fits.append((path, *fit))
        taken += [path for path, _, _ in fits]
        why = "a list called {}"
        if key == "retrieved" and not fits:
            why = "{} is a list of similar objects, each with an id and several words"
            fits = [(path, *fit) for path in _passage_shaped(parsed) if (fit := _list_fit(key, path, parsed))]
        if len(fits) == 1:
            path, value, evidence = fits[0]
            found.guess(f"response_mapping.{key}", value, f"{why.format(_last(path))}: {evidence}")
        elif fits:
            found.gap(f"response_mapping.{key}", "more than one list fits", sorted(p for p, _, _ in fits))
    return taken


def _list_items(path: str, parsed: Sequence[Sequence[_Frame]]) -> list[Any]:
    return [x for r in parsed for v in _values(r, path) if isinstance(v, list) for x in v]


def _list_fit(
    key: str, path: str, parsed: Sequence[Sequence[_Frame]]
) -> tuple[Any, str] | None:
    """The mapping for the list at `path` and its evidence, or None when its items do not fit."""
    items = _list_items(path, parsed)
    if not items or not all(isinstance(x, dict) for x in items):
        return None
    fields = _item_fields(key, items)
    if fields is None:
        return None
    own = all(name == inner for name, inner in fields.items())
    value: Any = path if own else {"path": path, "items": fields}
    return value, f"{len(items)} item(s), each with {sorted(fields.values())}"


def _passage_shaped(parsed: Sequence[Sequence[_Frame]]) -> list[str]:
    """Lists of similar objects whose text is several words, not named as another kind of list."""
    other = {name for key, names in _LIST_NAMES.items() if key != "retrieved" for name in names}
    out = []
    for path in _repeated(parsed):
        items = _list_items(path, parsed)
        fields = _item_fields("retrieved", items)
        if fields and _last(path) not in other and all(_multi_word(dig(x, fields["text"])) for x in items):
            out.append(path)
    return out


def _item_fields(key: str, items: Sequence[dict[str, Any]]) -> dict[str, str] | None:
    """Where each required field sits in every item, or None when one has no place that fits."""
    fields: dict[str, str] = {}
    for name in ITEM_FIELDS[key][0]:
        kinds: tuple[type, ...] = (str, int) if name == "doc_id" else (str,)
        inner = next(
            (
                p
                for p in _ITEM_NAMES[name]
                if all(isinstance(v := dig(x, p), kinds) and not isinstance(v, bool) and v != "" for x in items)
            ),
            None,
        )
        if inner is None:
            return None
        fields[name] = inner
    return fields


def _scalars(found: _Found, parsed: Sequence[Sequence[_Frame]]) -> None:
    paths = _paths(parsed)
    n = len(parsed)

    def values(path: str) -> list[Any]:
        return [v for reply in parsed for v in _values(reply, path)]

    def propose(key: str, fits: list[str], evidence: str) -> None:
        if len(fits) == 1:
            found.guess(f"response_mapping.{key}", fits[0], evidence)
        elif fits:
            found.gap(f"response_mapping.{key}", "more than one field fits", sorted(fits))

    propose(
        "status",
        [p for p in paths if all(isinstance(v, str) and v in _STATUSES for v in values(p))],
        f"holds one of askback's status words in {n} of {n} replies",
    )
    for key, names in _SCALAR_NAMES.items():
        propose(
            key,
            [
                p
                for p in paths
                if _last(p) in names and all(isinstance(v, str) and v for v in values(p))
            ],
            f"a field of that kind of name holding text in {n} of {n} replies",
        )
    propose(
        "error",
        [p for p in paths if _last(p) in _ERROR_NAMES and not any(values(p))],
        f"a field of that kind of name, empty in {n} of {n} replies that worked",
    )


def issued_id(replies: Sequence[Reply]) -> tuple[str, str] | None:
    """(path, first value) of an id the agent made up for each fresh conversation, or None.

    It must differ between two fresh conversations and must not be one we sent.
    """
    if len(replies) < 2 or any(r.ended not in WHOLE or framing(r.raw) is None for r in replies):
        return None
    parsed = [frames(r.raw, str(framing(r.raw))) for r in replies]
    fits: list[tuple[str, str]] = []
    for path in _paths(parsed):
        if not _SESSION_KEY.fullmatch(_last(path)):
            continue
        ids = [set(map(str, _values(r, path))) for r in parsed]
        texts = all(isinstance(v, str) and v for r in parsed for v in _values(r, path))
        sent = {str(v) for r in replies for _, v in _walk(r.sent)}
        firsts = [next(iter(found)) for found in ids if len(found) == 1]
        if texts and len(firsts) == len(replies) == len(set(firsts)) and not sent & set(firsts):
            fits.append((path, firsts[0]))
    return fits[0] if len(fits) == 1 else None


def _session(
    found: _Found,
    replies: Sequence[Reply],
    parsed: Sequence[Sequence[_Frame]],
    follow_up: Reply | None,
    planted: Planted | None,
) -> None:
    issued = issued_id(replies)
    if issued is None:
        _carried(found, replies, planted)
        return
    path, value = issued
    kind = framing(follow_up.raw) if follow_up is not None else None
    back: list[Any] = []
    if follow_up is not None and follow_up.ended in WHOLE and kind is not None:
        back = _values(frames(follow_up.raw, kind), path)
    if not back or any(v != value for v in back):
        found.gap("conversation", f"{path} looked like a session id, but sending it back did not return it")
        return
    evidence = (
        f"{path} differed between {len(replies)} fresh conversations, and came back when sent as "
        f"{_last(path)}. This does not show that the agent remembers anything"
    )
    found.guess("response_mapping.session", path, evidence)
    found.guess("conversation", {"state": "server_issued"}, evidence)
    found.guess(f"request_template.{_last(path)}", "{server_session_id}", evidence)


def recalled(reply: Reply, word: str, fresh: Sequence[Reply]) -> bool | None:
    """Whether `word` is in the reply's text, or None when there is no text to look in.

    The text is wherever `fresh`, the replies to the first questions, have it: every place it might
    be when there are several, at any position in a list. None is not False: a fresh conversation
    whose reply could not be read did not show that it forgot. Nor did one with text in some of those
    places and not in others, since the one left empty may be the reply.
    """
    if reply.ended not in WHOLE or (kind := framing(reply.raw)) is None:
        return None
    if any(r.ended not in WHOLE or framing(r.raw) != kind for r in fresh):
        return None
    parsed = [frames(r.raw, kind) for r in fresh]
    spot = _Found()
    _text(spot, parsed, fresh, _lists(_Found(), parsed))
    paths = [str(g.value) for g in spot.guesses] + [p for g in spot.gaps for p in g.candidates]
    places = {_INDEX.sub("*", path) for path in paths}
    texts = {
        path: text
        for path, text in _strings(reply, kind).items()
        if _INDEX.sub("*", path) in places and text.strip()
    }
    if any(word.casefold() in text.casefold() for text in texts.values()):
        return True
    filled = {_INDEX.sub("*", path) for path in texts}
    return False if places and filled == places else None


def _strings(reply: Reply, kind: str) -> dict[str, str]:
    """Every string in a reply by its path, joined over the frames of a stream."""
    out: dict[str, str] = {}
    for frame in frames(reply.raw, kind):
        for path, value in _walk(frame.data):
            if isinstance(value, str):
                out[path] = out.get(path, "") + value
    return out


def _quotes_request(reply: Reply) -> bool:
    """Whether any field of the reply holds a user message of its own request, word for word.

    The code word travels inside this request, so an error that quotes the body holds it too. A
    closing full stop is not compared: a quote can be cut just before it.
    """
    texts = [t.casefold() for t in _strings(reply, str(framing(reply.raw))).values()]
    said = [
        str(entry[HISTORY["content_key"]]).rstrip(".").casefold()
        for entry in reply.sent[str(HISTORY["path"])]
        if entry[HISTORY["role_key"]] == HISTORY["user_role"]
    ]
    return any(message in text for message in said for text in texts)


def keys_left(planted: Planted, recalls: Sequence[bool | None]) -> tuple[str, ...]:
    """The keys that explain every answer so far: the word came back when the key carried the
    planted id, and did not when it carried another. Read from the bodies that were sent."""
    if planted.plant is None:
        return ()
    ids: Mapping[str, Any] = planted.plant.sent
    return tuple(
        key
        for key in planted.keys
        if all(
            answer is not None and (ask.sent.get(key) == ids.get(key)) is answer
            for ask, answer in zip(planted.asks, recalls, strict=True)
        )
    )


def _carried(found: _Found, replies: Sequence[Reply], planted: Planted | None) -> None:
    """How a conversation is kept, from a word that came back; else why that is not known."""
    if planted is None or planted.stopped:
        why = planted.stopped if planted else "nothing was sent that could show one"
        found.gap("conversation", why)
        return
    if planted.handed is not None:
        back = recalled(planted.handed, planted.word, replies)
        if back is None:
            found.gap("conversation", "the reply to a resent history could not be read")
            return
        if not back:
            found.gap("conversation", "a code word in the resent history was not recalled in the reply")
            return
        if _quotes_request(planted.handed):
            found.gap(
                "conversation",
                "the reply to a resent history quotes a message from it, so the code word in it may "
                "be an echo and not a recall",
            )
            return
        evidence = (
            "a code word given only in the earlier messages of one request came back, so the agent "
            "read the history it was sent. This does not show that it keeps anything itself"
        )
        found.guess("conversation", {"history": dict(HISTORY)}, evidence, live=True)
        return
    told = any(planted.word in json.dumps(ask.sent) for ask in planted.asks)
    recalls = [recalled(ask, planted.word, replies) for ask in planted.asks]
    left = keys_left(planted, recalls)
    if told or None in recalls or not recalls:
        found.gap("conversation", "a reply to a question about an earlier message could not be read in full")
    elif len(left) == 1 and len(recalls) == ASKS and recalls.count(True) == ASKS // 2:
        key = left[0]
        evidence = (
            f"a code word came back in {ASKS // 2} of {ASKS // 2} messages with the {key} it was given "
            f"under, and in 0 of {ASKS // 2} with a fresh one"
        )
        if replies[0].sent.get(key) is None:
            found.guess(f"request_template.{key}", "{session_id}", evidence, live=True)
        found.guess("conversation", {"state": "server"}, evidence, live=True)
    elif True not in recalls:
        found.gap(
            "conversation",
            "a code word given in one message was not recalled in a later one, with the id sent as "
            f"{', '.join(planted.keys)}",
        )
    elif all(recalls):
        found.gap(
            "conversation",
            "a code word came back under a fresh id too, so the id askback sends was not seen to "
            "separate conversations",
        )
    else:
        found.gap("conversation", "a code word came back in a pattern that fits no one id key")


def _spans(found: _Found, parsed: Sequence[Sequence[_Frame]]) -> None:
    text = next((g.value for g in found.guesses if g.setting == "response_mapping.text"), None)
    if text is None:
        return
    pairs: dict[str, int] = {}
    for reply in parsed:
        joined = "".join(v for v in _values(reply, text) if isinstance(v, str))
        for tag in dict.fromkeys(_TAG.findall(joined)):
            opens, closes = joined.count(f"<{tag}>"), joined.count(f"</{tag}>")
            if opens == closes and joined.find(f"<{tag}>") < joined.find(f"</{tag}>"):
                pairs[tag] = pairs.get(tag, 0) + 1
    if pairs:
        found.guess(
            "reply_spans",
            [{"open": f"<{tag}>", "close": f"</{tag}>"} for tag in pairs],
            f"opened and closed inside the reply in {max(pairs.values())} of {len(parsed)} "
            "replies. Declare it only if that text is not part of the answer",
        )


__all__ = [
    "ASKS", "Gap", "Guess", "HISTORY", "ID_KEYS", "Inference", "Planted", "Reply", "WHOLE", "frames",
    "framing", "infer", "issued_id", "keys_left", "recalled",
]  # fmt: skip
