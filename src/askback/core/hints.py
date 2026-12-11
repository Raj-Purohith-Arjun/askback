"""What to change when a turn ended in an error: one sentence, chosen by the cause.

A stranger looped for two hours on errors that each ended "Check agent.url", including a
slow agent that had been reached (stranger test, 2026-12-08). The cause is the error's type,
which the runner records as `Type: message` (`core/paths.describe_error`), so it travels in
every report with no field of its own and can be read here from the text alone.

The words are the settings of the command that ran: `eval` reads a config, `scan` takes flags,
and a hint that names a key the reader does not have points the wrong way too. There is no
domain knowledge here, only config keys and flags.

Where the cause is not known, no hint names one: a guessed hint would be the old problem again.
An error with no readable type gets no hint. One of askback's own agent errors with no cause of
its own says only that its message names what failed. A `ReplyMappingError` points at the
`agent.response_mapping` key its message names. A `ConfigError` points at the config,
whose problem its message names. Any other type, whatever its name ends in, is only named ("The
run raised ReadTimeout; --verbose shows where"): it may come from askback, from a user's own
adapter, or from neither, and saying which would be a guess.

`most_timed_out` is the run's view of the same cause: one line for the summary when more than
half the cases timed out, so a slow agent is said once and not only case by case.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

#: The recorded type, after any "turn 2 of 3: " the runner puts in front of a later turn's error.
_TYPE = re.compile(r"^(?:turn \d+ of \d+: )?([A-Za-z_][A-Za-z0-9_]*): ")
_CODE = re.compile(r"\bHTTP (\d{3})\b")
#: Where a redirect points, as the HTTP adapter records it: scheme, host and path, no query.
_LOCATION = re.compile(r", redirecting to (\S+) \(")
#: Our own adapters' errors with no cause of their own. The message says what failed.
_UNREAD = {"AgentCallError", "CutStreamError", "BrokenSpanError", "AgentStatusError"}
#: The limit, as the HTTP adapter's timeout errors state it.
_LIMIT = re.compile(r"\btimeout_s(?: is |\s*\()(\d+(?:\.\d+)?)s\b")


@dataclass(frozen=True, slots=True)
class Settings:
    """The names, in the command that ran, of what a reader can change."""

    timeout: str
    url: str
    credentials: str
    #: The parallel workers a run used, or None when the command has no setting for them.
    workers: int | None
    #: What to do about a redirect, about a rate limit, and about a mapping that does not fit.
    redirect: str
    rate_limit: str
    mapping: str
    #: Whether the run sent any header of its own. None when that is not known: a 401 is then
    #: only named, because "asked for credentials" and "refused the ones sent" differ by it.
    credentials_sent: bool | None = None


def EVAL(  # noqa: N802 - read as a constant, like SCAN
    workers: int, credentials_sent: bool | None = None
) -> Settings:
    return Settings(
        timeout="agent.timeout_s",
        url="agent.url",
        credentials="agent.principal_headers",
        workers=workers,
        redirect="give agent.url the address it redirects to",
        rate_limit="lower --workers, or raise agent.backoff_s",
        # Both, because the error cannot tell them apart: a declared `items` key that is right
        # still fails on an item the agent sent without that field.
        mapping="The item does not have the shape agent.response_mapping reads: either the key "
        "the message names is mapped wrongly, or the agent sent this item in another shape.",
        credentials_sent=credentials_sent,
    )


SCAN = Settings(
    timeout="--timeout",
    url="the URL",
    credentials="--header",
    workers=None,
    redirect="give scan the address it redirects to",
    rate_limit="wait, then scan again",
    # Scan keeps no config, so the fix is to write one.
    mapping="The guessed response_mapping does not fit this reply: write a config with "
    "`askback init <url>` and fix the key the message names.",
)


def cause_of(error: str) -> str:
    """`timeout`, `unreachable`, `http:<code>`, `mapping`, `config`, `unread` (one of our agent errors with
    no cause of its own), `raised:<Type>` (any other type, whatever its name: cause not known) or
    `unknown` (no type could be read)."""
    match = _TYPE.match(error)
    if match is None:
        return "unknown"
    kind = match.group(1)
    if kind == "AgentTimeoutError":
        return "timeout"
    if kind == "AgentUnreachableError":
        return "unreachable"
    if kind == "ReplyMappingError":
        return "mapping"
    if kind == "ConfigError":
        return "config"
    if kind == "AgentStatusError":
        code = _CODE.search(error)
        if code is not None:
            return f"http:{code.group(1)}"
    if kind == "CutStreamError" and "not complete within timeout_s" in error:
        return "timeout"
    if kind in _UNREAD:
        return "unread"
    # The runner's own error texts open with a phrase ("the agent was still asking ..."), never
    # `Name: `, so anything left is an exception type, whatever its name ends in.
    return f"raised:{kind}"


def hint_for(error: str, where: Settings) -> str:
    """One sentence on what to change, or "" when the cause cannot be read."""
    cause = cause_of(error)
    if cause == "timeout":
        fewer = (
            f", or lower --workers (this run used {where.workers})"
            if where.workers is not None
            else ""
        )
        return f"The agent was reached but answered too slowly: raise {where.timeout}{fewer}."
    if cause == "unreachable":
        return (
            f"Nothing answered at {where.url}: check that the agent is running and that the host "
            "and port are right."
        )
    if cause.startswith("http:"):
        return _status_hint(int(cause[5:]), error, where)
    if cause == "unread":
        return "The message says what failed; --verbose adds the traceback."
    if cause == "mapping":
        return where.mapping
    if cause == "config":
        return "This is a config problem, and the message names it: check the config."
    if cause.startswith("raised:"):
        return f"The run raised {cause[7:]}; --verbose shows where."
    return ""


def most_timed_out(errors: Sequence[str | None], where: Settings) -> str:
    """One line for the summary when more than half the cases that ran timed out, else "".

    `errors` holds one entry per case, None for a case with no error. The limit is quoted only
    when every timeout states the same one: a limit read from a default would be one the run
    may not have used (S-5, stranger test, 2026-12-08)."""
    timed_out = [e for e in errors if e is not None and cause_of(e) == "timeout"]
    if 2 * len(timed_out) <= len(errors):
        return ""
    limits = {match.group(1) for e in timed_out for match in [_LIMIT.search(e)]
              if match is not None}  # fmt: skip
    said = len(limits) == 1 and all(_LIMIT.search(e) for e in timed_out)
    limit = f" ({limits.pop()}s)" if said else ""
    fewer = (
        f", or lower --workers (this run used {where.workers})" if where.workers is not None else ""
    )
    return (
        f"Most cases timed out ({len(timed_out)} of {len(errors)}): the agent was reached but "
        f"answered slower than {where.timeout}{limit}. Raise {where.timeout}{fewer}."
    )


def remedy_for(code: int, where: Settings) -> str:
    """The sentence for a status whose remedy is known well enough to say, else "".

    Settled by the strategy chat, 2026-12-11, after a review found that "refused as unauthorised"
    and "nothing here takes a message" named causes a 403 or a 404 does not carry: a 403 says only
    forbidden, and a 404 may be the right URL with the wrong app or model in it. Each sentence says
    what the status says, and a remedy only as a condition where the cause is open. A 401 needs to
    know whether credentials were sent; when that is not known it gets no sentence here. The
    probe's `Next:` line is this sentence, so the two cannot drift apart."""
    if code == 401 and where.credentials_sent is False:
        return (
            "The agent asked for credentials (HTTP 401): send them with "
            f"{where.credentials} 'Authorization: Bearer ${{AGENT_TOKEN}}', with AGENT_TOKEN set "
            "in this shell."
        )
    if code == 401 and where.credentials_sent is True:
        return (
            "The agent refused the credentials sent (HTTP 401): check that the header's variable "
            "is set in this shell and holds a current key."
        )
    if code == 403:
        return (
            "The agent refused the request (HTTP 403, forbidden). If it needs credentials, send "
            f"them with {where.credentials}."
        )
    if code == 404:
        return (
            "The agent answered HTTP 404 (not found). If this URL is not the chat endpoint, give "
            "the one that is."
        )
    if code == 405:
        return (
            "This URL does not accept POST (HTTP 405): give the URL of the endpoint that takes a "
            "chat message."
        )
    return ""


def _status_hint(code: int, error: str, where: Settings) -> str:
    """The settled table (stranger-test follow-up, 2026-12-11). A code it does not name is only
    named: 408, 409 or a 422 says nothing certain about which setting is wrong."""
    if 300 <= code < 400:
        found = _LOCATION.search(error)
        to = f", to {found.group(1)}" if found else ""
        return f"The agent redirected (HTTP {code}{to}): {where.redirect}."
    remedy = remedy_for(code, where)
    if remedy:
        return remedy
    if code == 429:
        return f"The agent is rate-limiting (HTTP 429): {where.rate_limit}."
    if code == 504:
        return (
            "A gateway in front of the agent gave up waiting (HTTP 504): the agent may be slower "
            "than its proxy allows."
        )
    if 500 <= code < 600:
        return (
            f"The server failed while answering (HTTP {code}): the agent or a proxy in front of "
            "it; its log says why."
        )
    return f"The agent answered HTTP {code}; the message says what it sent back."


__all__ = ["EVAL", "SCAN", "Settings", "cause_of", "hint_for", "most_timed_out", "remedy_for"]
