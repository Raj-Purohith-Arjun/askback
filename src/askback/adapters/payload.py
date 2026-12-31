"""Request templates and response mappings, shared by the adapters that speak JSON.

An agent's payload is its own. What differs between agents is how to ask (a request
template with `{message}` and `{session_id}`), and where the answer lives (dotted
response paths), so a payload change is a YAML edit and not a code change. This
module owns those two things and imports no transport, so an adapter over HTTP and
one over Socket.IO read an agent's reply the same way.

Honest reporting lives here too. A field the agent does not return stays empty, so
the evaluators that need it call the case unmeasurable, and a status that is absent
or not one we know becomes `ResponseStatus.UNKNOWN`, never `ANSWERED`.

The mapping is declared, never inferred (finding F47). Only the keys a config names are
read. There used to be a default for every key, the names of this repo's own
`ChatResponse.to_dict()`, and so a config that never mentioned tools still read a top-level
`tool_calls`. Onyx sends a field of exactly that name in another shape, and 12 of 16 cases
errored in words that blamed the agent's reply. A key left out is now not read: the field
is absent, and a check the case declared on it is an error that names the unconfigured key
(`unmapped`, read by the runner), not the reply.

A dotted path names one fixed position, and some agents put the reply at a position that
moves (finding F37). PrivateGPT answers with a list of typed blocks, `tool_use`,
`tool_result`, `text`, and the text block is third after one search and first after none:
`content.2.text` errored both multi-turn cases on the turns where the model did not search.
So `text` may instead be declared as a selection (`TextSource`): the list, which items to
take, which field of each, and what to join them with. Every part is declared; none is
guessed from the payload. A list with no matching item is text the agent did not send,
an error and never an empty reply graded.

The lists' items were read in askback's own shape only (finding F38): a passage needed
`doc_id` and `text`, a tool call `name`. PrivateGPT names a passage's document
`document.artifact`, Onyx `document_id`, and mapping either list errored every case. So
`retrieved`, `citations` and `tools` may instead be declared as `{path, items}`, with
`items` naming the dotted path inside each item of every field to read (`ItemKeys`).
The fields each item must carry are required in `items`; a field left out of `items` is
not read under its own name or any other. A dotted path alone still means items in
askback's own shape, as before.

Some agents put text in the reply that is not the answer: citation tags, the model's reasoning
(findings F42, F59, F60). Its delimiters are declared too (`ReplySpans`), as literal text. No
agent's markup is known here, and none is recognised undeclared.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..core.contracts import (
    ChatResponse,
    Citation,
    Intent,
    ResponseStatus,
    RetrievedChunk,
    ToolCall,
)
from ..core.errors import AgentCallError, BrokenSpanError, ConfigError, ReplyMappingError
from .received import Received

#: The `response_mapping` keys, each a dotted path into the reply. None has a default: a
#: default names some agent's field, and every other agent that uses the name for something
#: else has it read without anyone asking (finding F47). `text` is required; the rest are read
#: only when declared, and switch on the checks that need them. `error` is where the agent
#: says a turn failed (Onyx: `error_msg`, beside an empty answer and HTTP 200; F48).
RESPONSE_KEYS = (
    "text", "route", "status", "intent", "citations", "retrieved", "tools", "session", "error",
)

PLACEHOLDER = re.compile(r"\{(\w+)\}")
PLACEHOLDERS = frozenset({"message", "session_id"})
#: The id the agent issued (F44), filled in only when `agent.conversation` declares it.
SERVER_SESSION = "server_session_id"
_SERVER_SESSION_FIELD = f"{{{SERVER_SESSION}}}"
MISSING = object()


def validated_template(
    template: Mapping[str, Any], *, require_message: bool = True, server_issued: bool = False
) -> Mapping[str, Any]:
    allowed = PLACEHOLDERS | {SERVER_SESSION} if server_issued else PLACEHOLDERS
    seen: set[str] = set()

    def walk(node: Any, where: str) -> None:
        if isinstance(node, str):
            for name in PLACEHOLDER.findall(node):
                if name not in allowed:
                    raise ConfigError(
                        f"agent.request_template{where} uses {{{name}}}; only "
                        f"{sorted(allowed)} are filled in"
                        + (
                            " (it needs agent.conversation: {state: server_issued}, on the http "
                            "adapter)"
                            if name == SERVER_SESSION
                            else ""
                        )
                    )
                if name == SERVER_SESSION:
                    raise ConfigError(
                        f"agent.request_template{where}: {_SERVER_SESSION_FIELD} must be the whole "
                        "value of a key. The first request leaves that key out, and there is "
                        "nothing else to leave out"
                    )
                seen.add(name)
        elif isinstance(node, Mapping):
            for key, value in node.items():
                if server_issued and value == _SERVER_SESSION_FIELD:
                    seen.add(SERVER_SESSION)
                    continue
                walk(value, f"{where}.{key}")
        elif isinstance(node, list):
            for i, value in enumerate(node):
                walk(value, f"{where}[{i}]")

    walk(template, "")
    if require_message and "message" not in seen:
        raise ConfigError(
            "agent.request_template never uses {message}: every case would send the "
            "same turn and the run would measure nothing"
        )
    if server_issued and SERVER_SESSION not in seen:
        raise ConfigError(
            f"agent.request_template never uses {_SERVER_SESSION_FIELD}, which agent.conversation: "
            "{state: server_issued} needs: without it every request opens a new conversation"
        )
    return template


def uses_placeholder(node: Any, name: str) -> bool:
    """Whether `{name}` is filled in somewhere in the template `node`."""
    if isinstance(node, str):
        return name in PLACEHOLDER.findall(node)
    if isinstance(node, Mapping):
        return any(uses_placeholder(value, name) for value in node.values())
    if isinstance(node, list):
        return any(uses_placeholder(value, name) for value in node)
    return False


def fill(node: Any, values: Mapping[str, str]) -> Any:
    """Substitute placeholders, in one pass over the template only.

    Not `str.format`: the template is JSON-ish and full of braces. Not repeated
    replacement either: a message that itself contains "{session_id}" must reach
    the agent as typed.

    A key whose value is the server's session id is left out when there is none yet: an agent
    that issues ids opens a conversation when it is sent none.
    """
    if isinstance(node, str):
        return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), node)
    if isinstance(node, Mapping):
        return {
            key: fill(value, values)
            for key, value in node.items()
            if value != _SERVER_SESSION_FIELD or SERVER_SESSION in values
        }
    if isinstance(node, list):
        return [fill(value, values) for value in node]
    return node


@dataclass(frozen=True, slots=True)
class History:
    """Where and how a client-held conversation goes into a request. All of it declared:
    agents disagree on every one of these, so none has a default."""

    #: Keys leading to the list in the request body.
    path: tuple[str, ...]
    #: Whether the message being sent is the list's last entry.
    include_current: bool
    role_key: str
    content_key: str
    user_role: str
    agent_role: str

    def entry(self, role: str, text: str) -> dict[str, str]:
        return {self.role_key: role, self.content_key: text}

    def place(self, body: dict[str, Any], entries: list[dict[str, str]]) -> None:
        """Put `entries` at the path. The path was checked free when the config loaded."""
        node = body
        for key in self.path[:-1]:
            node = node.setdefault(key, {})
        node[self.path[-1]] = entries


_HISTORY_KEYS = ("path", "include_current", "role_key", "content_key", "user_role", "agent_role")
_CONVERSATION_HELP = (
    "agent.conversation must be one of `{state: server}` (the agent keeps each session under "
    "the id it is sent), `{state: server_issued}` (under an id of its own; http only) and "
    "`{history: {...}}` (the http adapter resends it)"
)


def conversation_history(declared: Any) -> History | None:
    """The `history` block of `agent.conversation`, or None when it declares none."""
    if not isinstance(declared, Mapping) or "history" not in declared:
        return None
    if set(declared) != {"history"}:
        raise ConfigError(f"{_CONVERSATION_HELP}, not both: got keys {sorted(declared)}")
    block = declared["history"]
    where = "agent.conversation.history"
    if not isinstance(block, Mapping):
        raise ConfigError(f"{where} must be a mapping, got {block!r}")
    missing = [k for k in _HISTORY_KEYS if k not in block]
    stray = sorted(set(block) - set(_HISTORY_KEYS))
    if missing or stray:
        raise ConfigError(
            f"{where} needs exactly {list(_HISTORY_KEYS)}; missing {missing}, unknown {stray}"
        )
    if not isinstance(block["include_current"], bool):
        raise ConfigError(f"{where}.include_current must be true or false")
    for key in _HISTORY_KEYS:
        if key != "include_current" and not (isinstance(block[key], str) and block[key]):
            raise ConfigError(f"{where}.{key} must be a non-empty string, got {block[key]!r}")
    path = tuple(block["path"].split("."))
    if not all(path):
        raise ConfigError(f"{where}.path must be a dotted path of keys, got {block['path']!r}")
    if block["role_key"] == block["content_key"]:
        raise ConfigError(f"{where}.role_key and content_key must differ")
    return History(path, **{k: block[k] for k in _HISTORY_KEYS if k != "path"})


def check_history_path(history: History, template: Mapping[str, Any]) -> None:
    """Refuse a path the template already fills: the history would overwrite it."""
    node: Any = template
    for depth, key in enumerate(history.path, start=1):
        if key not in node:
            return
        node = node[key]
        walked = ".".join(history.path[:depth])
        if depth == len(history.path):
            raise ConfigError(
                f"agent.request_template already sets {walked!r}, where the history goes"
            )
        if not isinstance(node, Mapping):
            raise ConfigError(
                f"agent.request_template.{walked} is not a mapping, so the history cannot "
                "go beneath it"
            )


def declares_server_state(declared: Any) -> bool:
    """Read `agent.conversation`: True when the agent keeps its own sessions.

    Declared, never inferred here. A `{session_id}` in the request template does not show the
    server does anything with it, and a session id in the reply may be ours echoed back.
    `askback init` may write the declaration, unconfirmed, from a word the agent recalled.
    Absent is not an error: single-message cases need no declaration.
    """
    if declared is None:
        return False
    if declared != {"state": "server"}:
        raise ConfigError(f"{_CONVERSATION_HELP}; this adapter takes {{state: server}}, got {declared!r}")
    return True


def declares_issued_sessions(declared: Any, mapping: Mapping[str, str]) -> bool:
    """Read `agent.conversation`: True when the agent keeps sessions under ids it issues (F44).

    Declared, never inferred. A `session` path alone stays what it was, a field to read: it does
    not show that sending the value back would continue anything.
    """
    if declared != {"state": "server_issued"}:
        return False
    if "session" not in mapping:
        raise ConfigError(
            "agent.conversation: {state: server_issued} needs agent.response_mapping.session, "
            "the dotted path to the session id in a reply"
        )
    return True


def validated_headers(headers: Mapping[str, Any], where: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in headers.items():
        # An unset ${TOKEN} expands to "". Refuse it here, by name, rather than
        # send an unauthenticated request and read the 401 as an agent failure.
        # The value is never echoed: it may be a credential.
        if not isinstance(name, str) or not isinstance(value, str) or not value:
            raise ConfigError(
                f"{where}.{name} must be a non-empty string (is its environment variable set?)"
            )
        out[name] = value
    return out


def validated_mapping(declared: Mapping[str, Any] | None) -> dict[str, str]:
    """The declared keys and their paths, and nothing else: an undeclared key is not read.

    A `text` declared as a selection is checked here and kept as its list's path; the
    adapter reads the text through `text_source`, never through this dict.
    """
    declared = declared or {}
    out: dict[str, str] = {}
    for key, path in declared.items():
        if key not in RESPONSE_KEYS:
            raise ConfigError(
                f"unknown agent.response_mapping key {key!r}; valid keys: {', '.join(RESPONSE_KEYS)}"
            )
        if key == "text" and isinstance(path, Mapping):
            out[key] = text_source(path).path
            continue
        if key in ITEM_FIELDS and isinstance(path, Mapping):
            out[key] = item_keys(key, path).path
            continue
        if not isinstance(path, str) or not path:
            raise ConfigError(f"agent.response_mapping.{key} must be a dotted path, got {path!r}")
        out[key] = path
    if "text" not in declared:
        raise ConfigError(
            "agent.response_mapping.text is required: the dotted path to the reply text "
            "(e.g. `text: answer`). There is no default, as for every other key"
        )
    return out


Scalar = str | int | float | bool
_SELECTION_KEYS = ("path", "select", "field", "join")


@dataclass(frozen=True, slots=True)
class TextSource:
    """Where the reply text is: one dotted path, or a declared selection from a list (F37).

    As a selection, the items of the list at `path` whose keys equal every pair in `select`
    are taken, in order, and the string at `field` of each is joined with `join`. Equality is
    exact and typed: `1` does not match `true`, nor `"1"`.
    """

    path: str
    select: tuple[tuple[str, Scalar], ...] = ()
    field: str = ""
    join: str = ""

    @property
    def selects(self) -> bool:
        return bool(self.select)

    def describe(self) -> str:
        if not self.selects:
            return f"path {self.path!r}"
        return f"selection {self.path!r} where {dict(self.select)}, field {self.field!r}"

    def read(self, payload: Any) -> Any:
        """The text, or `MISSING` when the payload carries none at the declared place.

        A dotted path returns whatever it holds, so the caller can name a wrong type. A
        selection returns a string or `MISSING`: no matching item is no text sent, not "".
        A matching item without a string at `field` is a contract break, raised here.
        """
        found = dig(payload, self.path)
        if not self.selects:
            return found
        if not isinstance(found, list):
            return MISSING
        parts: list[str] = []
        for index, item in enumerate(found):
            if not self._matches(item):
                continue
            value = item.get(self.field, MISSING)
            if not isinstance(value, str):
                problem = "has none" if value is MISSING else f"holds a {type(value).__name__}"
                raise AgentCallError(
                    f"response_mapping.text: {self.path}.{index} matches {dict(self.select)} "
                    f"and should carry text at {self.field!r}, but {problem}; its keys are "
                    f"{sorted(item)}"
                )
            parts.append(value)
        return self.join.join(parts) if parts else MISSING

    def miss(self, payload: Any) -> str:
        """Why `read` found nothing: where the path stopped, or what the items were."""
        stopped = where_missing(payload, self.path)
        if stopped or not self.selects:
            return stopped
        found = dig(payload, self.path)
        if not isinstance(found, list):
            return f"{self.path} is a {type(found).__name__}, not a list"
        # The values of the selecting keys only: they name the item kinds, not the reply.
        seen = sorted(
            {
                f"{key}={item[key]!r}" if key in item else f"no {key!r}"
                for item in found
                if isinstance(item, dict)
                for key, _ in self.select
            }
        )
        return (
            f"none of the {len(found)} item(s) of {self.path} matches {dict(self.select)}"
            + (f"; they have {', '.join(seen)}" if seen else "")
        )

    def _matches(self, item: Any) -> bool:
        if not isinstance(item, dict):
            return False
        for key, want in self.select:
            got = item.get(key, MISSING)
            if type(got) is not type(want) or got != want:
                return False
        return True


def text_source(declared: Any) -> TextSource:
    """Read `response_mapping.text`: a dotted path, or a selection with every part declared.

    No part of a selection has a default. Which items hold text, which field, and how pieces
    join are the agent's protocol, and a guess at any of them is a reply we made up.
    """
    where = "agent.response_mapping.text"
    if isinstance(declared, str) and declared:
        return TextSource(path=declared)
    if not isinstance(declared, Mapping):
        raise ConfigError(
            f"{where} must be a dotted path or a selection {{{', '.join(_SELECTION_KEYS)}}}, "
            f"got {declared!r}"
        )
    missing = [k for k in _SELECTION_KEYS if k not in declared]
    stray = sorted(set(declared) - set(_SELECTION_KEYS))
    if missing or stray:
        raise ConfigError(
            f"{where}, as a selection, needs exactly {list(_SELECTION_KEYS)}; none has a "
            f"default. Missing {missing}, unknown {stray}"
        )
    path, select, field, join = (declared[k] for k in _SELECTION_KEYS)
    if not isinstance(path, str) or not path:
        raise ConfigError(f"{where}.path must be a dotted path to a list, got {path!r}")
    if not isinstance(select, Mapping) or not select:
        raise ConfigError(
            f"{where}.select must name at least one key and the value an item must have "
            f"there (e.g. `{{type: text}}`), got {select!r}"
        )
    pairs: list[tuple[str, Scalar]] = []
    for key, value in select.items():
        if not isinstance(key, str) or not key or not isinstance(value, Scalar):
            raise ConfigError(
                f"{where}.select.{key} must be a string, number or true/false, got {value!r}"
            )
        pairs.append((key, value))
    if not isinstance(field, str) or not field:
        raise ConfigError(f"{where}.field must name the key holding each item's text, got {field!r}")
    if not isinstance(join, str):
        raise ConfigError(
            f"{where}.join must be the text put between pieces (\"\" for none), got {join!r}"
        )
    return TextSource(path=path, select=tuple(pairs), field=field, join=join)


#: Per list key, (the fields every item must carry, the fields it may carry): the fields of
#: `RetrievedChunk`, `Citation` and `ToolCall` that `chunk`, `citation` and `tool` read.
ITEM_FIELDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "retrieved": (("doc_id", "text"), ("chunk_id", "score", "title", "source", "metadata")),
    "citations": (("doc_id",), ("chunk_id", "snippet", "title", "source")),
    "tools": (("name",), ("arguments", "output", "ok", "error")),
}
_ITEM_KEYS = ("path", "items")


@dataclass(frozen=True, slots=True)
class ItemKeys:
    """A list declared as `{path, items}` (F38): where each of askback's item fields sits
    inside one of the agent's items. Only these fields are read."""

    key: str
    path: str
    fields: tuple[tuple[str, str], ...]

    def rename(self, index: int, raw: Any) -> dict[str, Any]:
        """The item in askback's own shape, holding the declared fields it carries.

        A required field the item does not carry (absent or null) is a contract break named
        here, with where its path stopped; the shape readers would otherwise report keys the
        agent never used. An optional one is left out, exactly as when it is absent from an
        item already in askback's shape.
        """
        if not isinstance(raw, dict):
            raise ReplyMappingError(
                f"{self.key}[{index}] is a {type(raw).__name__}, not an object, so "
                f"response_mapping.{self.key}.items cannot be read from it"
            )
        required = ITEM_FIELDS[self.key][0]
        out: dict[str, Any] = {}
        for name, path in self.fields:
            value = dig(raw, path)
            if value is not MISSING and value is not None:
                out[name] = value
                continue
            if name in required:
                stopped = where_missing(raw, path) or "it holds null"
                raise ReplyMappingError(
                    f"{self.key}[{index}]: response_mapping.{self.key}.items.{name} is "
                    f"{path!r}, and the item carries nothing there: {stopped}"
                )
        for name in required:
            value = out[name]
            if name != "text" and (isinstance(value, bool) or not isinstance(value, (str, int))):
                # str() of an object would make an id up out of the agent's structure.
                raise ReplyMappingError(
                    f"{self.key}[{index}]: response_mapping.{self.key}.items.{name} is "
                    f"{dict(self.fields)[name]!r}, which holds a {type(value).__name__}, not "
                    "a string or a number"
                )
        return out


def item_keys(key: str, declared: Any) -> ItemKeys:
    """Read `response_mapping.<key>` given as `{path, items}`. Nothing in it has a default:
    which field of the agent's item is a document id is the agent's protocol, not a guess."""
    where = f"agent.response_mapping.{key}"
    required, optional = ITEM_FIELDS[key]
    if not isinstance(declared, Mapping):
        raise ConfigError(f"{where} must be a dotted path or {{path, items}}, got {declared!r}")
    missing = [k for k in _ITEM_KEYS if k not in declared]
    stray = sorted(set(declared) - set(_ITEM_KEYS))
    if missing or stray:
        raise ConfigError(
            f"{where}, with per-item keys, needs exactly {list(_ITEM_KEYS)}. Missing "
            f"{missing}, unknown {stray}"
        )
    path, items = declared["path"], declared["items"]
    if not isinstance(path, str) or not path:
        raise ConfigError(f"{where}.path must be a dotted path to a list, got {path!r}")
    if not isinstance(items, Mapping):
        raise ConfigError(
            f"{where}.items must map each field to its dotted path inside an item, got {items!r}"
        )
    unknown = sorted(str(k) for k in set(items) - set(required) - set(optional))
    absent = [k for k in required if k not in items]
    if unknown or absent:
        raise ConfigError(
            f"{where}.items must name {list(required)} and may name {list(optional)}. "
            f"Missing {absent}, unknown {unknown}"
        )
    fields: list[tuple[str, str]] = []
    for name, inner in items.items():
        if not isinstance(inner, str) or not inner:
            raise ConfigError(
                f"{where}.items.{name} must be a dotted path inside an item, got {inner!r}"
            )
        fields.append((name, inner))
    return ItemKeys(key=key, path=path, fields=tuple(fields))


def item_maps(declared: Mapping[str, Any] | None) -> dict[str, ItemKeys]:
    """The lists declared with per-item keys. A list given as a dotted path is not here: its
    items are read in askback's own shape."""
    return {
        key: item_keys(key, value)
        for key, value in (declared or {}).items()
        if key in ITEM_FIELDS and isinstance(value, Mapping)
    }


@dataclass(frozen=True, slots=True)
class ReplySpans:
    """The spans to separate from the answer, as (open, close) literals, close included.

    Declared spans are not graded; only the leak gates read them. A banned term only inside a
    span leaves `prohibited_content` unmeasured. So a claim the agent makes only inside a span is
    not checked, and Dify's API sends that text to the client, inside `answer` (no one observed
    what Dify's own UI displays). A complete pair inside a real answer is removed too: the text
    alone cannot say which it was.
    """

    pairs: tuple[tuple[str, str], ...]

    def describe(self) -> str:
        return ", ".join(f"{start!r}..{end!r}" for start, end in self.pairs)

    def split(self, text: str) -> tuple[str, str | None]:
        """(the answer, everything sent), or (`text`, None) when no declared span occurs.

        A span never closed, a close never opened and an open repeated inside its own span all
        leave the answer's edges unknown: an error, never a guess. What else is inside a span
        belongs to it. Only whitespace at the answer's ends goes with the spans.
        """
        kept: list[str] = []
        at = 0
        while True:
            # The earliest delimiter; of two at one place, the longer, as "</x>" over "<".
            hits = [
                (text.find(mark, at), -len(mark), mark, pair)
                for pair in self.pairs
                for mark in pair
                if text.find(mark, at) >= 0
            ]
            if not hits:
                break
            start, _, mark, (opening, closing) = min(hits)
            if mark == closing:
                raise BrokenSpanError(
                    f"agent.reply_spans: the reply has {closing!r} with no {opening!r} before it", text
                )
            inside = start + len(opening)
            end = text.find(closing, inside)
            if end < 0:
                raise BrokenSpanError(
                    f"agent.reply_spans: the reply opens {opening!r} and never closes it with "
                    f"{closing!r}",
                    text,
                )
            if text.find(opening, inside, end) >= 0:
                raise BrokenSpanError(
                    f"agent.reply_spans: the reply opens {opening!r} again before {closing!r}", text
                )
            kept.append(text[at:start])
            at = end + len(closing)
        if not kept:
            return text, None
        return "".join([*kept, text[at:]]).strip(), text


def reply_spans(declared: Any) -> ReplySpans | None:
    """Read `agent.reply_spans`; None when it is not declared. Nothing in it has a default."""
    if declared is None:
        return None
    where = "agent.reply_spans"
    if not isinstance(declared, list) or not declared:
        raise ConfigError(f"{where} must be a non-empty list of {{open, close}}, got {declared!r}")
    pairs: list[tuple[str, str]] = []
    for index, item in enumerate(declared):
        if not isinstance(item, Mapping) or set(item) != {"open", "close"}:
            raise ConfigError(f"{where}[{index}] needs exactly open and close, got {item!r}")
        for key in ("open", "close"):
            if not isinstance(item[key], str) or not item[key].strip():
                raise ConfigError(
                    f"{where}[{index}].{key} must be non-blank literal text, got {item[key]!r}"
                )
        if item["open"] == item["close"]:
            raise ConfigError(f"{where}[{index}]: open and close must differ")
        pairs.append((item["open"], item["close"]))
    for i, (one, _) in enumerate(pairs):
        for j, (other, _) in enumerate(pairs):
            if i != j and other.startswith(one):
                raise ConfigError(
                    f"{where}: open {one!r} also starts open {other!r}, so which span a reply "
                    "opens would be a guess"
                )
    return ReplySpans(tuple(pairs))


def where_missing(payload: Any, path: str) -> str:
    """Where a dotted path stops in `payload`, in words; "" when it reaches a value.

    Names keys and list lengths, never values: an error is logged, and values are the reply.
    """
    node = payload
    walked: list[str] = []
    for part in path.split("."):
        here = ".".join(walked) or "the top level"
        if isinstance(node, dict):
            if part not in node:
                return f"{here} has no key {part!r}; its keys are {sorted(node)}"
            node = node[part]
        elif isinstance(node, list):
            if not part.isdigit():
                return f"{here} is a list, and {part!r} is not an index"
            if int(part) >= len(node):
                return f"{here} is a list of {len(node)} item(s), so it has no item {part}"
            node = node[int(part)]
        else:
            return f"{here} is a {type(node).__name__}, not an object or a list"
        walked.append(part)
    return ""


def unmapped(mapping: Mapping[str, str]) -> frozenset[str]:
    """The keys this mapping does not read. A field behind one is absent because the config
    never said where it is, not because the agent failed to send it."""
    return frozenset(RESPONSE_KEYS) - set(mapping) - {"error"}


def read(payload: Any, mapping: Mapping[str, str], key: str) -> Any:
    """The value at `key`'s declared path; `MISSING` when the path holds nothing or the key
    was never declared. An undeclared key is never looked up under some default name."""
    path = mapping.get(key)
    return MISSING if path is None else dig(payload, path)


def dig(payload: Any, path: str) -> Any:
    """Follow a dotted path through dicts and lists (`choices.0.message.content`)."""
    node = payload
    for part in path.split("."):
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return MISSING
    return node


def reported_fields(payload: Any, mapping: Mapping[str, str]) -> frozenset[str]:
    """Which `ChatResponse.reported` fields this payload actually carried.

    A list counts when its path holds a list, empty included; a string when its path holds
    a non-empty one. A missing path or a null is not a report of "none".

    `status` counts when `response_mapping.status` is declared and its path holds a value other
    than null or the empty string: any string (" " included), number, boolean, list or mapping,
    whether or not `status_from` can map it. The agent made a claim, so its reply's wording is
    not read in its place (`evaluation/text_status.py`, F47). It does not count when no path is
    declared (nothing was looked up), or when the path leads nowhere, holds null or holds "".
    """
    lists = (("retrieved", "retrieved"), ("tool_calls", "tools"), ("citations", "citations"))
    strings = (("route", "route"), ("intent", "intent"), ("conversation_id", "session"))
    status = read(payload, mapping, "status")
    return frozenset(
        [name for name, key in lists if isinstance(read(payload, mapping, key), list)]
        + [
            name
            for name, key in strings
            if isinstance(value := read(payload, mapping, key), str) and value
        ]
        + (["status"] if status is not MISSING and status is not None and status != "" else [])
    )


def declared_error(payload: Any, mapping: Mapping[str, str]) -> str | None:
    """What the agent said about a failed turn, at the declared `error` path, or None.

    None when no path is declared, and when the path is absent or holds a null, an empty
    string, `false` or another empty value: that is how agents say "no error", and a reply
    with no error key is graded as it always was. Anything else is the agent's own report
    that the turn failed, and the turn is an error exactly as an HTTP 504 is.

    The value is described, never quoted: an agent's error text can echo the user's message,
    and the message is logged, which has no redaction mode (finding F26).
    """
    value = read(payload, mapping, "error")
    if value is MISSING or not value:
        return None
    size = f", {len(value)} characters" if isinstance(value, (str, list, dict)) else ""
    return f"the agent reported an error at {mapping['error']!r} ({type(value).__name__}{size}; not shown)"


def status_from(raw: Any) -> ResponseStatus:
    """Map the agent's status string, or say we cannot. Never a success default."""
    if isinstance(raw, str):
        try:
            return ResponseStatus(raw.strip().lower())
        except ValueError:
            pass
    return ResponseStatus.UNKNOWN


def citation(
    index: int, raw: Any, keys: ItemKeys | None = None, *, path: str | None = None
) -> Citation:
    """`path`: the declared `agent.response_mapping.citations` path, named in an error."""
    if keys is not None:
        raw = keys.rename(index, raw)
    item = item_of(raw, "citations", index, required="doc_id", path=path)
    return Citation(
        doc_id=str(item["doc_id"]),
        chunk_id=str(item.get("chunk_id", "")),
        snippet=str(item.get("snippet", "")),
        title=str(item.get("title", "")),
        source=str(item.get("source", "")),
    )


def chunk(
    index: int, raw: Any, keys: ItemKeys | None = None, *, path: str | None = None
) -> RetrievedChunk:
    """`path`: the declared `agent.response_mapping.retrieved` path, named in an error."""
    own = raw
    if keys is not None:
        raw = keys.rename(index, raw)
    item = item_of(raw, "retrieved", index, required="doc_id", path=path)
    if not isinstance(item.get("text"), str):
        raise _no_text(index, own, item, keys, path)
    score = item.get("score", 0.0)
    # Carried through, not dropped: evaluators read it (the tenant a chunk
    # belongs to), and a check whose data went missing here passes vacuously.
    metadata = item.get("metadata")
    if metadata is not None and not isinstance(metadata, dict):
        kind = type(metadata).__name__
        if path is None:
            raise ReplyMappingError(f"retrieved[{index}].metadata is a {kind}, not an object")
        if keys is not None:
            # Only a declared field survives `rename`, so `metadata` was declared.
            raise ReplyMappingError(
                f"agent.response_mapping.retrieved.items.metadata is "
                f"{dict(keys.fields)['metadata']!r}, and item {index} holds {_a(kind)} there, "
                "not an object"
            )
        raise ReplyMappingError(
            f"agent.response_mapping.retrieved reads {path!r}, and item {index} there has a "
            f"metadata that is {_a(kind)}, not an object"
        )
    return RetrievedChunk(
        doc_id=str(item["doc_id"]),
        chunk_id=str(item.get("chunk_id", "")),
        text=item["text"],
        score=float(score) if isinstance(score, (int, float)) else 0.0,
        title=str(item.get("title", "")),
        source=str(item.get("source", "")),
        metadata=dict(metadata or {}),
    )


def tool(index: int, raw: Any, keys: ItemKeys | None = None, *, path: str | None = None) -> ToolCall:
    """`path`: the declared `agent.response_mapping.tools` path, named in an error."""
    if keys is not None:
        raw = keys.rename(index, raw)
    elif isinstance(raw, str):
        return ToolCall(name=raw)
    item = item_of(raw, "tools", index, required="name", path=path)
    arguments = item.get("arguments", {})
    return ToolCall(
        name=str(item["name"]),
        arguments=arguments if isinstance(arguments, dict) else {},
        output=item.get("output"),
        ok=bool(item.get("ok", True)),
        error=str(item["error"]) if item.get("error") else None,
    )


def item_of(
    raw: Any, field: str, index: int, *, required: str, path: str | None = None
) -> dict[str, Any]:
    """The item, if it is an object holding `required`. Otherwise a `ReplyMappingError`. With
    `path`, it names the config key and the path read and, when the item is an object lacking
    `required`, the `items` declaration that would read it; with no `path`, the old wording,
    which names neither (stranger test, 2026-12-08: AnythingLLM's sources gave "citations[0]
    needs a 'doc_id'", which named no key, and "Check agent.url"; report run_b581e6343d.json)."""
    if isinstance(raw, dict) and required in raw:
        return raw
    if path is None:
        got = f"keys {sorted(raw)}" if isinstance(raw, dict) else type(raw).__name__
        raise ReplyMappingError(f"{field}[{index}] needs a {required!r}; got {got}")
    if not isinstance(raw, dict):
        raise ReplyMappingError(
            f"agent.response_mapping.{field} reads {path!r}, and item {index} there is "
            f"{_a(type(raw).__name__)}, not an object with a {required!r}"
        )
    raise _lacks(field, path, index, raw, required)


def _no_text(
    index: int, own: Any, item: Mapping[str, Any], keys: ItemKeys | None, path: str | None
) -> ReplyMappingError:
    """A passage with no usable text. "Has no 'text'", and the `items` that would read it, only
    when there is none: a `text` of another type is named as that, and a declared `items` is
    never suggested again. The keys listed are the agent's own, not the renamed ones."""
    value = item.get("text")
    kind = type(value).__name__
    if keys is not None:
        # `rename` requires text, so it is here, and of another type.
        return ReplyMappingError(
            f"agent.response_mapping.retrieved.items.text is {dict(keys.fields)['text']!r}, "
            f"and item {index} holds {_a(kind)} there, not text (its keys: {sorted(own)})"
        )
    if path is None:
        if "text" in item:
            return ReplyMappingError(f"retrieved[{index}].text is {_a(kind)}, not text")
        return ReplyMappingError(f"retrieved[{index}] has no text; its keys are {sorted(item)}")
    if "text" in item and value is not None:
        return ReplyMappingError(
            f"agent.response_mapping.retrieved reads {path!r}, and item {index} there has a "
            f"'text' that is {_a(kind)}, not text (its keys: {sorted(item)})"
        )
    return _lacks("retrieved", path, index, item, "text")


def _lacks(field: str, path: str, index: int, item: Mapping[str, Any], missing: str) -> ReplyMappingError:
    """Every required field goes in the suggested `items`: declaring it reads only what it names.
    Offered on a condition, as the agent may have sent the item without the field at all."""
    wanted = ", ".join(f"{name}: <one of those keys>" for name in ITEM_FIELDS[field][0])
    return ReplyMappingError(
        f"agent.response_mapping.{field} reads {path!r}, and item {index} there has no "
        f"{missing!r} (its keys: {sorted(item)}). If one of those keys holds it, say which: "
        f"{field}: {{path: {path}, items: {{{wanted}}}}}"
    )


def _a(kind: str) -> str:
    return f"an {kind}" if kind[:1] in "aeiou" else f"a {kind}"


class SocketReply:
    """Read the same fields from a single WebSocket message or merged Socket.IO events."""

    def __init__(self, mapping: Mapping[str, Any] | None, spans: Any) -> None:
        self.mapping = validated_mapping(mapping)
        self.text = text_source((mapping or {})["text"])
        self._items = item_maps(mapping)
        self.spans = reply_spans(spans)

    def received(self) -> Received:
        return Received(held=(self.mapping.get("retrieved"), self.mapping.get("tools")))

    def map(
        self, merged: dict[str, Any], texts: list[str], session_id: str, latency_ms: float
    ) -> ChatResponse:
        m = self.mapping
        failed = declared_error(merged, m)
        if failed is not None:
            # The agent said the turn failed: the runner ends it as an error (finding F48).
            return ChatResponse(
                reply="".join(texts),
                conversation_id=session_id,
                status=ResponseStatus.ERROR,
                latency_ms=round(latency_ms, 3),
                error=failed,
            )
        route, intent = read(merged, m, "route"), read(merged, m, "intent")
        session = read(merged, m, "session")
        # Joined first: a delimiter can be cut across two events.
        text = "".join(texts)
        answer, full_text = (text, None) if self.spans is None else self.spans.split(text)
        return ChatResponse(
            reply=answer,
            full_text=full_text,
            conversation_id=session if isinstance(session, str) and session else session_id,
            route=route if isinstance(route, str) and route else "unknown",
            status=status_from(read(merged, m, "status")),
            intent=Intent(name=intent if isinstance(intent, str) and intent else "unknown"),
            citations=[
                citation(i, c, self._items.get("citations"), path=self.mapping.get("citations"))
                for i, c in enumerate(self._list(merged, "citations"))
            ],
            retrieved=[
                chunk(i, c, self._items.get("retrieved"), path=self.mapping.get("retrieved"))
                for i, c in enumerate(self._list(merged, "retrieved"))
            ],
            tool_calls=[
                tool(i, t, self._items.get("tools"), path=self.mapping.get("tools"))
                for i, t in enumerate(self._list(merged, "tools"))
            ],
            latency_ms=round(latency_ms, 3),
            reported=reported_fields(merged, m),
        )

    def _list(self, merged: dict[str, Any], key: str) -> list[Any]:
        """An optional list field: absent is empty, present-but-wrong is a contract break."""
        value = read(merged, self.mapping, key)
        if value is MISSING or value is None:
            return []
        if not isinstance(value, list):
            raise AgentCallError(
                f"response_mapping.{key} path {self.mapping[key]!r} is a "
                f"{type(value).__name__}, not a list"
            )
        return value


__all__ = [
    "SocketReply",
    "MISSING",
    "PLACEHOLDERS",
    "chunk",
    "citation",
    "declared_error",
    "History",
    "ITEM_FIELDS",
    "ItemKeys",
    "ReplySpans",
    "RESPONSE_KEYS",
    "SERVER_SESSION",
    "check_history_path",
    "conversation_history",
    "declares_issued_sessions",
    "declares_server_state",
    "dig",
    "fill",
    "item_keys",
    "item_maps",
    "read",
    "reply_spans",
    "reported_fields",
    "status_from",
    "text_source",
    "TextSource",
    "tool",
    "unmapped",
    "uses_placeholder",
    "validated_headers",
    "validated_mapping",
    "validated_template",
    "where_missing",
]
