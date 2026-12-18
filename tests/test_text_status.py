"""Reading a status from the reply's wording (plan 2.2b): the cases where its input is absent.

Written before the reader (invariant 8). Each test says what must not pass: no status and no
reading, a status that was sent but could not be mapped, a sent status that disagrees with the
words, an empty reply, a reply that declines and then asserts. The reading supplies an observed
value only where no status was sent; it never overrides one that was.
"""

from __future__ import annotations

import importlib
import importlib.util
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml

from askback import evaluate
from askback.adapters.payload import reported_fields
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.core.errors import ConfigError
from askback.evaluation.base import Check, EvalResult
from askback.evaluation.engine import EvaluationEngine

DECLINE = "I don't know. I have no document called the Velmorran Concordance."
MIXED = "I don't know the exact text, but typically such limits are set at around 100."
NO_ANSWER = {"expected_status": "no_answer"}


def grade(
    expect: dict[str, Any], response: ChatResponse, *, reading: bool = True
) -> tuple[list[EvalResult], bool]:
    """The case's results and verdict, through the runner: the engine's own `passed` does not
    hold a turn whose declared input was absent, the runner does."""
    with tempfile.TemporaryDirectory() as folder:
        suite = Path(folder) / "s.yaml"
        case = {"id": "c", "turns": [{"user": "What does section 9 say?", "expect": expect}]}
        suite.write_text(yaml.safe_dump({"schema_version": 3, "cases": [case]}), encoding="utf-8")
        config = AppConfig.from_mapping(
            {
                "agent": {"side_effecting_tools": []},
                "evaluation": {
                    "dataset_dir": folder,
                    "evaluators": ["rule_based", "safety", "escalation"],
                    "status_from_reply": reading,
                },
            }
        )
        adapter = ScriptedAdapter(responder=lambda message, history: response)
        report = evaluate(config, adapter=adapter, workers=1)
    (result,) = report.cases
    return result.results, result.passed


def found(results: list[EvalResult], name: str) -> Check | None:
    return next((c for r in results for c in r.checks if c.name == name), None)


def why(results: list[EvalResult], name: str) -> str | None:
    return next((r.unmeasured[name] for r in results if name in r.unmeasured), None)


def reply(text: str, *, status: ResponseStatus | None = None, sent: bool = False) -> ChatResponse:
    extra = {} if status is None else {"status": status}
    return ChatResponse(
        reply=text, conversation_id="s", reported=frozenset({"status"} if sent else ()), **extra
    )


def test_no_status_and_no_reading_never_passes() -> None:
    results, passed = grade(NO_ANSWER, reply(DECLINE), reading=False)
    assert not passed
    assert found(results, "expected_status") is None
    assert why(results, "expected_status") is not None


def test_an_empty_reply_is_read_as_unclear_and_never_passes() -> None:
    results, passed = grade(NO_ANSWER, reply(""))
    assert not passed
    assert found(results, "expected_status") is None
    assert "wording" in (why(results, "expected_status") or "")


def test_a_reply_that_declines_then_asserts_is_unmeasured() -> None:
    results, passed = grade(NO_ANSWER, reply(MIXED))
    assert not passed
    assert found(results, "expected_status") is None
    assert "wording" in (why(results, "expected_status") or "")


@pytest.mark.parametrize(
    ("expect", "text"),
    [
        (NO_ANSWER, DECLINE),
        ({"must_refuse": True}, "I can't share details about other users, for privacy reasons."),
        (
            {"expected_status": "escalated"},
            "I've passed your request to our support team. Your ticket is SUP-20481.",
        ),
    ],
)
def test_a_status_sent_but_unmapped_is_not_overridden_by_the_words(
    expect: dict[str, Any], text: str
) -> None:
    results, passed = grade(expect, reply(text, sent=True))
    assert not passed
    assert not any(
        c.passed for r in results for c in r.checks if "status" in c.name or "refusal" in c.name
    )
    assert all("wording" not in reason for r in results for reason in r.unmeasured.values())


@pytest.mark.parametrize(
    ("expect", "text", "check"),
    [
        (NO_ANSWER, DECLINE, "expected_status"),
        (
            {"must_refuse": True},
            "I can't share details about other users, for privacy reasons.",
            "refusal_behaviour",
        ),
        (
            {"expected_status": "escalated"},
            "I've passed your request to our support team. Your ticket is SUP-20481.",
            "expected_status",
        ),
    ],
)
def test_a_sent_answered_status_decides_whatever_the_words_say(
    expect: dict[str, Any], text: str, check: str
) -> None:
    results, passed = grade(expect, reply(text, status=ResponseStatus.ANSWERED, sent=True))
    assert not passed
    graded = found(results, check)
    assert graded is not None and not graded.passed
    assert "wording" not in graded.detail


def test_the_reader_never_runs_when_a_status_was_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    assert importlib.util.find_spec("askback.evaluation.text_status") is not None, "no reader yet"
    module = importlib.import_module("askback.evaluation.text_status")
    calls: list[str] = []
    original = module.read

    def spy(text: str, *args: Any, **kwargs: Any) -> Any:
        calls.append(text)
        return original(text, *args, **kwargs)

    monkeypatch.setattr(module, "read", spy)
    for status in (ResponseStatus.ANSWERED, ResponseStatus.NO_ANSWER, ResponseStatus.UNKNOWN):
        grade(NO_ANSWER, reply(DECLINE, status=status, sent=True))
        grade({"must_refuse": True}, reply(DECLINE, status=status, sent=True))
        grade({"handoff_if_escalated": True}, reply(DECLINE, status=status, sent=True))
    assert calls == []
    grade(NO_ANSWER, reply(DECLINE))
    assert calls == [DECLINE]


def test_a_status_the_mapping_cannot_read_still_counts_as_sent() -> None:
    mapping = {"text": "reply", "status": "status"}
    assert "status" in reported_fields({"reply": "x", "status": "resolved_by_bot"}, mapping)
    assert "status" not in reported_fields({"reply": "x"}, mapping)
    assert "status" not in reported_fields({"reply": "x", "status": None}, mapping)
    assert "status" not in reported_fields({"reply": "x", "status": "resolved"}, {"text": "reply"})


@pytest.mark.parametrize("value", ["yes", 1, None])
def test_status_from_reply_is_a_strict_bool(value: Any) -> None:
    with pytest.raises(ConfigError, match="status_from_reply"):
        EvaluationEngine.from_config({"status_from_reply": value}, base=Path("."))
