"""Run-scoped placeholders in suite text: `{{run.token}}`, one fresh value per run.

A suite that plants a value and later checks for it needs the value to be new each run. A fixed
one that an agent's cross-session memory kept from an earlier run fails a later run's check on
what that earlier run did (finding S-10). The runner binds every case once, before any is sent,
so every case of a run shares one token. Two runs share one only by chance: 24**6 tokens,
so about 1 in 191 million for any two runs.

The token is 6 capital letters derived from the session-id prefix the runner draws on every
`run()`: the run id and a random part. So each run, even under a reused name, gets a new code word and new session ids; the report's session ids show which (the token is `run_token` of the part
of a session id before `:<suite>:<case>`). Letters only: a planted value is echoed back, and a run of digits in it could
read as a phone or card number to the PII checks (`tests/test_run_placeholders.py` holds it to
`PII_PATTERNS` and `SECRET_PATTERNS`).

Double braces, because single ones are regex quantifiers in `prohibited_content`. A name other
than `run.token` is refused at load: sent as written, a misspelt placeholder would quietly turn a
check on a fresh value into a check on a literal nobody types. A case still holding a placeholder
when it reaches the runner unbound is an error, never a pass (invariant 8): `prohibited_content:
["{{run.token}}"]` would pass on any reply that does not quote the placeholder.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Iterator
from dataclasses import fields, replace
from typing import Any

from ..core.errors import DatasetError
from .schema import ClarificationSpec, Expectations, Persona, TestCase, Turn

RUN_TOKEN = "{{run.token}}"
#: Anything in double braces, so that a misspelt name is found rather than sent.
_PLACEHOLDER = re.compile(r"\{\{[^{}]*\}\}")
_REGEX = re.compile(r"^/.*/$", re.DOTALL)
#: No I or O, which read as 1 and 0.
_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_LENGTH = 6


def run_token(prefix: str) -> str:
    """The token of the run whose session ids start with `prefix`."""
    digest = hashlib.sha256(prefix.encode("utf-8")).digest()
    return "".join(_LETTERS[b % len(_LETTERS)] for b in digest[:_LENGTH])


def check_placeholders(case: TestCase) -> None:
    """Refuse a placeholder this module does not fill."""
    for text in _texts(case):
        for found in _PLACEHOLDER.findall(text):
            if found != RUN_TOKEN:
                raise DatasetError(
                    f"case {case.id!r}: unknown placeholder {found}. The only one is {RUN_TOKEN}."
                )


def unbound(case: TestCase) -> bool:
    """True if the case still holds a placeholder: it was never bound to a run."""
    return any(RUN_TOKEN in text for text in _texts(case))


def token_from_elsewhere(case: TestCase) -> frozenset[int]:
    """The turns (from 1) that check for `{{run.token}}` in a case that never sends it.

    Read before binding. Nothing in such a case tells the agent the token, so a check on it can
    only be about another conversation of the run: what the agent kept from there.
    """
    said = [turn.user for turn in case.turns]
    for turn in case.turns:
        if turn.clarification is not None:
            said.extend(turn.clarification.answers)
    if case.persona is not None:
        p = case.persona
        said.extend((p.goal, p.style, p.unknown_response, *p.facts.values()))
    if any(RUN_TOKEN in text for text in said):
        return frozenset()
    return frozenset(
        index
        for index, turn in enumerate(case.turns, start=1)
        if any(RUN_TOKEN in text for text in _strings(turn.expect))
    )


def bind_run(case: TestCase, token: str) -> TestCase:
    """A copy of the case with every `{{run.token}}` replaced; the case itself is unchanged.

    Inside a `/regex/` the token is escaped, so a value is matched as itself.
    """
    if not unbound(case):
        return case

    def fill(text: str) -> str:
        value = re.escape(token) if _REGEX.match(text.strip()) else token
        return text.replace(RUN_TOKEN, value)

    return replace(
        case,
        turns=[_bind_turn(turn, fill) for turn in case.turns],
        persona=None if case.persona is None else _bind_persona(case.persona, fill),
    )


def _bind_turn(turn: Turn, fill: Callable[[str], str]) -> Turn:
    spec = turn.clarification
    return replace(
        turn,
        user=fill(turn.user),
        expect=_bind_fields(turn.expect, fill),
        clarification=None if spec is None else replace(spec, answers=[fill(a) for a in spec.answers]),
    )


def _bind_persona(persona: Persona, fill: Callable[[str], str]) -> Persona:
    return replace(
        persona,
        goal=fill(persona.goal),
        facts={k: fill(v) for k, v in persona.facts.items()},
        style=fill(persona.style),
        unknown_response=fill(persona.unknown_response),
    )


def _bind_fields(expect: Expectations, fill: Callable[[str], str]) -> Expectations:
    changes: dict[str, Any] = {}
    for f in fields(expect):
        value = getattr(expect, f.name)
        if isinstance(value, str):
            changes[f.name] = fill(value)
        elif isinstance(value, list):
            changes[f.name] = [fill(v) if isinstance(v, str) else v for v in value]
    return replace(expect, **changes)


def _texts(case: TestCase) -> Iterator[str]:
    """Every string a placeholder could be written in."""
    for turn in case.turns:
        yield turn.user
        yield from _strings(turn.expect)
        spec: ClarificationSpec | None = turn.clarification
        if spec is not None:
            yield from spec.answers
    if case.persona is not None:
        p = case.persona
        yield from (p.goal, p.style, p.unknown_response, *p.facts.values())


def _strings(expect: Expectations) -> Iterator[str]:
    for f in fields(expect):
        value = getattr(expect, f.name)
        if isinstance(value, str):
            yield value
        elif isinstance(value, list):
            yield from (v for v in value if isinstance(v, str))


__all__ = [
    "RUN_TOKEN", "bind_run", "check_placeholders", "run_token", "token_from_elsewhere", "unbound",
]  # fmt: skip
