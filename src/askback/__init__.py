"""An evaluation framework for conversational agents.

Drives an agent through test conversations, grades the replies with layered
evaluators, and gates on the result. The agent is reached through an adapter
(`askback.adapters`), so the same suite grades a deployed service over HTTP or
the `askback_sim` fixture in this process. This package never imports `askback_sim`.

Running it from Python (docs/api.md says what is stable):
    askback.evaluate(config)        run a suite; returns a RunReport, which is not a verdict
    askback.gate(report, config)    decide whether it passed

Extension points:
    Adapter       askback.adapters.base.AgentAdapter
    Evaluator     askback.evaluation.base.Evaluator
    LLM provider  askback.providers.base.LLMProvider
"""

from __future__ import annotations

from .core.config import AppConfig
from .core.contracts import ChatRequest, ChatResponse, ResponseStatus
from .core.errors import AskbackError
from .core.logging import setup_logging
from .evaluation.results import RunReport
from .harness import Decision, RunPlan, evaluate, gate

__version__ = "0.12.1"

__all__ = [
    "AppConfig",
    "AskbackError",
    "ChatRequest",
    "ChatResponse",
    "Decision",
    "ResponseStatus",
    "RunPlan",
    "RunReport",
    "__version__",
    "evaluate",
    "gate",
    "setup_logging",
]
