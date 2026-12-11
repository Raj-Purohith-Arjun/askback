"""Exception hierarchy. Catch `AskbackError` to catch anything this package raises."""

from __future__ import annotations


class AskbackError(Exception):
    """Base class for every error raised by the framework."""


class ConfigError(AskbackError):
    """Configuration file is missing, malformed, or references unknown plugins."""


class RegistryError(AskbackError):
    """A component was requested by name but is not registered."""


class ProviderError(AskbackError):
    """An LLM provider failed (network, auth, quota, bad response)."""


class ToolError(AskbackError):
    """A tool failed while executing. Surfaced on ToolCall.error, not fatal."""


class AgentCallError(AskbackError):
    """A turn could not be delivered to the agent, or its reply could not be read.

    Raised by adapters. The runner records it as a failed case, so say what
    broke and where, but never include a payload value: replies may be personal data.
    """


class AgentTimeoutError(AgentCallError):
    """The agent was reached and did not answer within the limit.

    Its own type, because the fix (more time, fewer parallel messages) is not the fix for an
    agent that is down. Errors are recorded as `Type: message`, so the type is how the console
    chooses what to say (`core/hints.py`).
    """


class AgentUnreachableError(AgentCallError):
    """No connection was made: refused, failed, or not made in time."""


class AgentStatusError(AgentCallError):
    """The agent answered with an HTTP status that is not a success. `status` is that code."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


class ReplyMappingError(AgentCallError):
    """The reply arrived, and an item at a declared `agent.response_mapping` path does not have
    the shape the mapping reads, or is not an object. The message names the key (stranger test,
    2026-12-08: AnythingLLM's sources, mapped as citations with no `items`, gave "citations[0]
    needs a 'doc_id'" and "Check agent.url", recorded in that test's report run_b581e6343d.json)."""


class BrokenSpanError(AgentCallError):
    """The reply opens a declared span it does not close, or closes one it did not open.

    Where the answer starts or ends is then unknown, so nothing is graded. The text was still
    sent, so it travels here for the leak gates to inspect: never in the message. `held` is
    what arrived at the paths declared as evaluation input, as `ChatResponse.held_text`.
    """

    def __init__(self, message: str, text: str, held: str = "") -> None:
        super().__init__(message)
        self.text = text
        self.held = held


class CutStreamError(AgentCallError):
    """A streamed reply that did not complete as declared.

    A piece of a reply is not the reply, so nothing is graded. What arrived was still sent, so it
    travels here for the leak gates to inspect: never in the message. `held` is what arrived at
    the paths declared as evaluation input, as `ChatResponse.held_text`.
    """

    def __init__(self, message: str, text: str, held: str = "") -> None:
        super().__init__(message)
        self.text = text
        self.held = held


class DatasetError(AskbackError):
    """A test dataset could not be read or is missing required fields."""
