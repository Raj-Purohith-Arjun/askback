"""Turning guesses into a config file a person can check.

Every guess sits under a comment with its evidence. One needed to run is live, and named under
`agent.unconfirmed`; an optional one is commented out, so using it is a decision somebody made.

Text from the agent reaches this file: field names, event names, an end marker. In a comment it
is flattened to one printable line, so it cannot start a new one. As a value it is written as
JSON, which YAML reads back as the same string. A value holding `${` is refused, because the
loader would swap it for something from this machine's environment.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..adapters.factory import build_adapter, unconfirmed
from ..core.config import AppConfig
from ..core.contracts import ChatResponse
from ..core.errors import AskbackError, ConfigError
from .infer import Gap, Guess, Inference, Reply

_FOOTER = """\

evaluation:                      # paths are relative to this file
  dataset_dir: suites            # your own suites. `--suite smoke` needs none
  reports_dir: reports
"""


@dataclass(frozen=True, slots=True)
class Request:
    """What was sent and accepted."""

    url: str
    template: Mapping[str, Any]
    evidence: str
    #: Template keys a person gave, so not guesses.
    given: tuple[str, ...] = ()
    #: Headers a person gave, as `${VAR}` references.
    headers: Mapping[str, str] = field(default_factory=dict)
    #: The --timeout a person gave. None leaves the adapter's own default.
    timeout_s: float | None = None


def one_line(text: str) -> str:
    """`text` with anything that could end a comment line replaced by a space."""
    return "".join(c if c.isprintable() else " " for c in text)


def _value(value: Any) -> str:
    """As JSON, which YAML reads as the same value. Bare when that is plainly safe."""
    words = {"true", "false", "null", "yes", "no", "on", "off", "y", "n"}
    if (
        isinstance(value, str)
        and value.isascii()
        and value.replace("_", "").replace(".", "").isalpha()
        and value.lower() not in words
    ):
        return value
    return json.dumps(value, ensure_ascii=True)


def _refuse_references(value: Any) -> None:
    if "${" in json.dumps(value):
        raise ConfigError(
            "the agent uses `${` in a field name or value, and a config would read it as an "
            "environment variable. Write this config by hand"
        )


def _comment(indent: str, text: str) -> str:
    return f"{indent}# {one_line(text)}"


def _guess(indent: str, guess: Guess) -> list[str]:
    _refuse_references(guess.value)
    key = guess.setting.rpartition(".")[2]
    label, off = ("GUESS", "") if guess.live else ("GUESS, OFF", "# ")
    return [
        _comment(indent, f"{label}: {guess.evidence}."),
        f"{indent}{off}{key}: {_value(guess.value)}",
    ]


def _gap(indent: str, gap: Gap) -> list[str]:
    lines = [_comment(indent, f"COULD NOT INFER: {gap.why}.")]
    key = gap.setting.rpartition(".")[2]
    if gap.candidates:
        lines.append(_comment(indent, f"It might be: {', '.join(gap.candidates)}"))
    return [*lines, f"{indent}# {key}:"]


def _history(guess: Guess | None) -> str:
    """The body key a live guess says askback fills with the conversation, or ""."""
    if guess is None or not guess.live or "history" not in guess.value:
        return ""
    return str(guess.value["history"]["path"])


def _timeout(seconds: float | None) -> list[str]:
    """A given --timeout: without it a run could cut replies that `init` had waited for.

    One not given is not written, so the adapter's own default stands.
    """
    if seconds is None:
        return []
    shown = int(seconds) if seconds.is_integer() else seconds
    return [
        "  # You gave this, as --timeout: seconds one message may take.",
        f"  timeout_s: {json.dumps(shown)}",
    ]


def http_config(request: Request, found: Inference) -> str:
    """The config file for an agent reached over HTTP."""
    guesses = {g.setting: g for g in found.guesses}
    gaps = {g.setting: g for g in found.gaps}
    _refuse_references({k: v for k, v in request.template.items() if k not in request.given})

    def under(prefix: str, indent: str) -> list[str]:
        out: list[str] = []
        for setting, guess in guesses.items():
            if setting.startswith(prefix):
                out += _guess(indent, guess)
        for setting, gap in gaps.items():
            if setting.startswith(prefix):
                out += _gap(indent, gap)
        return out

    lines = _header()
    lines += ["  adapter: http", "  # You gave this.", f"  url: {json.dumps(request.url)}"]
    lines += _timeout(request.timeout_s)
    lines.append(_comment("  ", f"GUESS: {request.evidence}."))
    if request.given:
        lines.append(_comment("  ", f"You gave these fields: {', '.join(request.given)}."))
    template = dict(request.template)
    history = _history(guesses.get("conversation"))
    if history and template.pop(history, None) is not None:
        lines.append(_comment("  ", f"{history} is not here: agent.conversation.history fills it."))
    lines.append("  request_template:" if template else "  request_template: {}")
    lines += [f"    {_value(str(k))}: {_value(v)}" for k, v in template.items()]
    lines += under("request_template.", "    ")
    lines.append("  # Only what is declared here is read from a reply.")
    lines.append("  response_mapping:")
    lines += under("response_mapping.", "    ")
    if found.transport in ("ndjson", "sse"):
        lines.append("  stream:")
        lines += under("stream.", "    ")
    for setting in ("conversation", "reply_spans"):
        if setting in guesses:
            lines += _guess("  ", guesses[setting])
        elif setting in gaps:
            lines += _gap("  ", gaps[setting])
    lines += _principals(request.headers)
    live = ["request_template", *(g.setting for g in found.guesses if g.live)]
    lines += _unconfirmed(live)
    return "\n".join(lines) + "\n" + _FOOTER


def socketio_config(
    url: str,
    question: str,
    result: Mapping[str, Any],
    headers: Mapping[str, str],
    timeout_s: float | None = None,
) -> str:
    """The config file for a Socket.IO agent. Its events are a guess, so they are all off."""
    accepted = result["accepted"]
    events: Sequence[Mapping[str, Any]] = result["events"]
    _refuse_references([[e["event"] for e in events], accepted])
    draft = suggest_events(events)

    def fill(node: Any) -> Any:
        if isinstance(node, str):
            return node.replace(question, "{message}")
        if isinstance(node, dict):
            return {k: fill(v) for k, v in node.items()}
        return node

    lines = _header()
    lines += ["  adapter: socketio", "  # You gave this.", f"  url: {json.dumps(url)}"]
    lines += _timeout(timeout_s)
    lines += ["  # You gave this, or it is the default.", f"  namespace: {_value(accepted['namespace'])}"]
    template = fill(accepted["payload"])
    evidence = f"event {accepted['emit_event']!r} with this payload got {len(events)} event(s) back"
    live: list[str] = []
    if isinstance(template, dict):
        lines.append(_comment("  ", f"GUESS: {evidence}."))
        lines.append("  request_template:")
        lines += [f"    {_value(str(k))}: {_value(v)}" for k, v in template.items()]
        live.append("request_template")
    else:
        lines.append(_comment("  ", f"COULD NOT INFER: {evidence}, but a bare string is not a template."))
        lines.append("  # request_template:")
    lines += [
        "  # GUESS, OFF: the longest event is taken as the reply and the last as the end. This rule",
        "  # is often wrong: check it against the events below, then uncomment.",
    ]
    for item in events:
        keys = sorted({str(k) for arg in item.get("args", []) if isinstance(arg, dict) for k in arg})
        lines.append(_comment("  ", f"Seen: {item['event']}, with keys {keys}"))
    lines += [
        "  # events:",
        f"  #   send: {json.dumps(accepted['emit_event'])}",
        f"  #   content: {json.dumps(draft['content'])}",
        f"  #   metadata: {json.dumps(draft['metadata'])}",
        f"  #   terminator: {json.dumps(draft['terminator'])}",
        "  # COULD NOT INFER: which key of the reply event holds its text. `text` is a placeholder.",
        "  # response_mapping:",
        "  #   text: text",
    ]
    lines += _principals(headers)
    lines += _unconfirmed(live)
    return "\n".join(lines) + "\n" + _FOOTER


def suggest_events(events: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The probe's rule, copied from tools/probe_agent.py: longest is content, last is the end."""
    content: str | None = None
    longest = 0
    for item in events:
        blob = json.dumps(item.get("args", []), default=str)
        if len(blob) > longest and len(blob) > 80:
            longest, content = len(blob), item["event"]
    terminator = events[-1]["event"] if events else None
    rest = {item["event"] for item in events} - {content, terminator}
    return {
        "content": [content] if content else [],
        "terminator": terminator,
        "metadata": sorted(rest),
    }


def _header() -> list[str]:
    return [
        "# Written by `askback init`.",
        "#   GUESS            inferred from replies. Check it, then delete its name from",
        "#                    agent.unconfirmed. A run cannot pass while a name is left there.",
        "#   GUESS, OFF       inferred and optional. Uncomment it only if it is right.",
        "#   COULD NOT INFER  you need to fill this in, or leave it out if you do not use it.",
        "agent:",
    ]


def _principals(headers: Mapping[str, str]) -> list[str]:
    return [
        "  # Who each turn is sent as: the headers you gave. A case with no user_id runs as",
        "  # test_user. A probe cannot know a second user; cross-user checks need one.",
        "  principal_headers:",
        f"    test_user: {json.dumps(dict(headers))}",
        "  # COULD NOT INFER: which of the agent's tools act on the world. `[]` states that none does.",
        "  # side_effecting_tools: []",
    ]


def _unconfirmed(names: Sequence[str]) -> list[str]:
    return [
        "  # A run cannot pass while this list has entries. Check each one, then delete it.",
        f"  unconfirmed: [{', '.join(names)}]",
    ]


# --------------------------------------------------------------------------- #
# Reading a recorded reply through a config
# --------------------------------------------------------------------------- #


def read_back(agent: Mapping[str, Any], reply: Reply) -> ChatResponse:
    """The recorded reply as a run would read it. Sends nothing: the bytes are replayed."""
    import httpx

    from ..adapters.http import HTTPAdapter

    replay = httpx.MockTransport(lambda _: httpx.Response(200, content=reply.raw))
    settings = {**agent, "url": "http://recorded.invalid/", "max_attempts": 1}
    # Headers hold secrets, and a replay has no use for them.
    settings["principal_headers"] = {"test_user": {}}
    adapter = HTTPAdapter.from_config(settings, transport=replay)
    with adapter:
        return adapter.send(reply.question, session_id="init", principal="test_user")


def verify(agent: Mapping[str, Any], replies: Sequence[Reply]) -> str:
    """Why the config cannot read a recorded reply; "" when it reads them all."""
    for reply in replies:
        try:
            response = read_back(agent, reply)
        except AskbackError as exc:
            return one_line(str(exc))
        if not response.reply.strip():
            return "the config reads an empty reply"
    return ""


def cannot_run_yet(config: AppConfig, replies: Sequence[Reply]) -> str:
    """Why a run on this config could not start, or could not read `replies`; "" when it could.

    With no replies (Socket.IO) only starting is checked.
    """
    try:
        unconfirmed(config)
        build_adapter(config)
    except AskbackError as exc:
        return one_line(str(exc))
    return verify(config.section("agent"), replies)


__all__ = ["Request", "cannot_run_yet", "http_config", "one_line", "read_back", "socketio_config", "suggest_events", "verify"]
