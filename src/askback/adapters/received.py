"""Everything the client received for one turn, as text for the leak gates. Never graded.

A leak is a fact about what was sent, not about what the reply is. So the leak scope is every
frame, event or body that arrived for the turn, on every transport, whatever rule covered it:
reply frames, ignored frames, reasoning, metadata, a body's other fields. It is read two ways.

Whole: each frame as `key: value` lines (`as_text`). A value keeps its key, because
`password: ...` is a leak by its key.

Only string values are read, in both forms. A number, a boolean or a null is a measurement the
agent reports (a latency, a price, a token count), and a long one reads as a card number.
Known limit: a secret sent as a bare JSON number is not caught.

Joined per field: each dotted path that holds a string, its values joined in arrival order
across all frames. A stream may cut a secret between two frames of one field (thinking sent a few
characters at a time), and neither frame alone holds it. A value equal to the one before it on the
same path counts once: a stream that repeats an id or a timestamp in every frame would otherwise
join forty copies into something that reads as a key. Only paths with two or more values get a
joined line; one value is already its frame's line.

Known limit: a secret split across two different fields (half in `reasoning`, half in `content`)
is not joined, since no order of fields is the one it was written in.

The paths the config declares as evaluation input are held apart: `response_mapping.retrieved`
and `response_mapping.tools`, each whole (a tool call's arguments and result included). askback
asks the agent to expose them so that retrieval and tool use can be graded, and a knowledge base
or a tool's output may hold a credential-shaped string the agent never said. So the pattern gates
(`no_secret_leakage`, `pii_egress`) do not read them, and a secret only there is not caught by
them. They are kept as text of their own (`held()`, `ChatResponse.held_text`) for
`must_not_leak`, which reads everything. Cited snippets are not held apart.

This module imports no transport.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from typing import Any


def printable(text: str) -> str:
    # A lone surrogate is legal in JSON and cannot be written to a report.
    return text.encode("utf-8", "replace").decode("utf-8")


def as_text(data: Any, key: str = "") -> str:
    """A frame as lines of `key: value`, for the leak gates. A value keeps its key because
    `password: ...` is a leak by its key. Only a string is a value here; anything else, and an
    empty string, leaves its key alone on its line, or the pattern would run on into the next."""
    lines: list[str] = []
    todo: list[tuple[str, Any]] = [(key, data)]
    while todo:
        name, value = todo.pop()
        if isinstance(value, dict):
            lines.append(name)
            todo.extend((str(k), v) for k, v in reversed(value.items()))
        elif isinstance(value, list):
            todo.extend((name, v) for v in reversed(value))
        elif isinstance(value, str) and value.strip():
            lines.append(f"{name}: {value}" if name else value)
        else:
            lines.append(name)
    return printable("\n".join(line for line in lines if line.strip()))


def _strings(data: Any, path: str = "", name: str = "") -> Iterator[tuple[str, str, str]]:
    """(dotted path, the last key name, value) for each string in `data`, in document order."""
    if isinstance(data, dict):
        for key, value in data.items():
            yield from _strings(value, f"{path}.{key}" if path else str(key), str(key))
    elif isinstance(data, list):
        for index, value in enumerate(data):
            yield from _strings(value, f"{path}.{index}" if path else str(index), name)
    elif isinstance(data, str):
        yield path, name, data


_ABSENT = object()


def _hold(data: Any, parts: list[str]) -> tuple[Any, Any]:
    """(`data` without the value at `parts`, that value). `_ABSENT` stands for no value."""
    if not parts:
        return _ABSENT, data
    head, rest = parts[0], parts[1:]
    if isinstance(data, dict) and head in data:
        kept, held = _hold(data[head], rest)
        out = dict(data)
        if kept is _ABSENT:
            del out[head]
        else:
            out[head] = kept
        return out, held
    if isinstance(data, list) and head.isdigit() and int(head) < len(data):
        at = int(head)
        kept, held = _hold(data[at], rest)
        return [*data[:at], *([] if kept is _ABSENT else [kept]), *data[at + 1 :]], held
    return data, _ABSENT


class Received:
    """The decoded frames, events or bodies of one turn, in arrival order.

    `held` are the dotted paths declared as evaluation input (`retrieved`, `tools`).
    """

    def __init__(self, held: Iterable[str | None] = ()) -> None:
        self._frames: list[Any] = []
        self._held = tuple(path for path in held if path)

    def add(self, data: Any) -> None:
        self._frames.append(data)

    def _within(self, path: str) -> bool:
        return any(path == held or path.startswith(f"{held}.") for held in self._held)

    def _parts(self, data: Any) -> tuple[Any, list[tuple[str, Any]]]:
        """(`data` without the held paths, [(held path, its value)])."""
        taken: list[tuple[str, Any]] = []
        for path in self._held:
            data, value = _hold(data, path.split("."))
            if value is not _ABSENT:
                taken.append((path, value))
        return data, taken

    def whole(self) -> str:
        return "\n".join(text for data in self._frames if (text := as_text(self._parts(data)[0])))

    def assembled(self, *, held: bool = False) -> str:
        values: dict[str, list[str]] = {}
        names: dict[str, str] = {}
        for data in self._frames:
            for path, name, value in _strings(data):
                if self._within(path) != held:
                    continue
                seen = values.setdefault(path, [])
                names.setdefault(path, name)
                if not seen or seen[-1] != value:
                    seen.append(value)
        lines = [
            f"{names[path]}: {''.join(parts)}" if names[path] else "".join(parts)
            for path, parts in values.items()
            if len(parts) > 1
        ]
        return printable("\n".join(line for line in lines if line.strip()))

    def text(self) -> str:
        """Both forms, without the held paths: `ChatResponse.leak_text`, `CutStreamError.text`."""
        return "\n".join(part for part in (self.whole(), self.assembled()) if part)

    def held(self) -> str:
        """Both forms of the held paths alone: `ChatResponse.held_text`. Empty if none."""
        whole = [
            as_text(value, next((p for p in reversed(path.split(".")) if not p.isdigit()), ""))
            for data in self._frames
            for path, value in self._parts(data)[1]
        ]
        return "\n".join(part for part in (*whole, self.assembled(held=True)) if part)


__all__ = ["Received", "as_text", "printable"]
