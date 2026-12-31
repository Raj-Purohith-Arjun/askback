"""Drive real frames through the factory and the evaluator, with no external agent."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from optional_deps import requires

requires("websockets", extra="websocket", test_module="tests/test_adapters_websocket.py")

from websockets.sync.server import ServerConnection, serve  # noqa: E402

from askback.adapters.factory import build_adapter  # noqa: E402
from askback.adapters.scripted import ScriptedAdapter  # noqa: E402
from askback.core.config import AppConfig  # noqa: E402
from askback.core.contracts import ChatResponse, ResponseStatus  # noqa: E402
from askback.core.errors import AgentCallError, ConfigError, CutStreamError  # noqa: E402
from askback.datasets.schema import Expectations, TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402


@pytest.fixture
def endpoint() -> Iterator[str]:
    def handle(ws: ServerConnection) -> None:
        for count, frame in enumerate(ws, 1):
            assert ws.request is not None
            assert ws.request.headers["X-Test"] == "local-only"
            req = json.loads(frame)
            message = req["input"]
            if message == "drop":
                return
            if message == "binary":
                ws.send(b"not-text")
            elif message == "no-text":
                ws.send('{"debug":"canary"}')
            elif message == "array":
                ws.send('["canary"]')
            elif message == "bad":
                ws.send("not-json")
            elif message == "error":
                ws.send('{"failure":"do not log"}')
            elif message == "missing":
                ws.send('{"output":{"text":"hello"},"extra":"canary"}')
            elif message == "invalid":
                ws.send('{"output":{"text":"hello"},"refs":"canary"}')
            else:
                ws.send(
                    json.dumps(
                        {
                            "output": {"text": f"{req['thread']} {message} {count}"},
                            "outcome": "answered",
                            "calls": [],
                            "refs": [],
                        }
                    )
                )

    with serve(handle, "127.0.0.1", 0) as server:
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            yield f"ws://127.0.0.1:{server.socket.getsockname()[1]}/agent?key=hidden"
        finally:
            server.shutdown()
            worker.join(timeout=3)
            assert not worker.is_alive()


def adapter(url: str, **options: Any) -> Any:
    agent = {
        "adapter": "websocket",
        "url": url,
        "conversation": {"state": "server"},
        "principal_headers": {"default": {"X-Test": "local-only"}, "other": {}},
        "request_template": {"input": "{message}", "thread": "{session_id}"},
        "response_mapping": {
            "text": "output.text",
            "status": "outcome",
            "tools": "calls",
            "citations": "refs",
            "error": "failure",
        },
        **options,
    }
    return build_adapter(AppConfig(raw={"agent": agent}))


def test_absent_status_is_unmeasured(endpoint: str) -> None:
    with adapter(endpoint) as agent:
        reply = agent.send("missing", session_id="a")
    assert reply.status == ResponseStatus.UNKNOWN
    assert not reply.reported
    assert "canary" in reply.leak_text and reply.received_complete
    turn = Turn(user="q", expect=Expectations(expected_status="answered"))
    result = RuleBasedEvaluator().evaluate(TestCase(id="a", turns=[turn]), turn, reply)
    assert "expected_status" in result.unmeasured
    assert not any(c.name == "expected_status" for c in result.checks)


def test_one_connection_per_session(endpoint: str) -> None:
    with adapter(endpoint) as agent:
        assert "hidden" not in str(agent.describe()) and "local-only" not in str(agent.describe())
        assert agent.keeps_conversation and agent.sends_conversation_id
        first = agent.send("你好", session_id="a")
        assert first.reply == "a 你好 1" and first.status == ResponseStatus.ANSWERED
        assert first.reported == {"status", "citations", "tool_calls"}
        assert agent.send("hi", session_id="b").reply == "b hi 1"
        assert agent.send("hi", session_id="a").reply == "a hi 2"
        with pytest.raises(ConfigError):
            agent.send("hi", session_id="a", principal="other")
        with pytest.raises(ConfigError):
            agent.send("hi", session_id="c", principal="absent")
    with agent:
        assert agent.send("hi", session_id="a").reply == "a hi 1"


def test_dropped_session_is_never_replayed(endpoint: str) -> None:
    with adapter(endpoint) as agent:
        with pytest.raises(AgentCallError, match="WebSocket"):
            agent.send("drop", session_id="a")
        with pytest.raises(AgentCallError, match="lost"):
            agent.send("hi", session_id="a")
        assert agent.send("hi", session_id="b").reply == "b hi 1"


@pytest.mark.parametrize(
    "message,received",
    [
        ("invalid", "canary"),
        ("bad", "not-json"),
        ("binary", "not-text"),
        ("no-text", "canary"),
        ("array", "canary"),
    ],
)
def test_unreadable_reply_preserves_leak_evidence(
    endpoint: str, message: str, received: str
) -> None:
    with adapter(endpoint) as agent, pytest.raises(CutStreamError) as error:
        agent.send(message, session_id="a")
    assert received in error.value.text
    assert received not in str(error.value)


def test_explicit_failure_without_text(endpoint: str) -> None:
    with adapter(endpoint) as agent:
        response = agent.send("error", session_id="a")
    assert response.status == ResponseStatus.ERROR
    assert "do not log" not in response.error


@pytest.mark.parametrize(
    "options",
    [
        {"url": "https://example.org"},
        {"timeout_s": 0},
        {"timeout_s": True},
        {"unknown": "option"},
        {"principal_headers": {"default": {"X-Test": ""}}},
        {"response_mapping": {}},
        {"request_template": {}},
    ],
)
def test_invalid_config(options: dict[str, Any]) -> None:
    with pytest.raises(ConfigError):
        adapter(**{"url": "ws://localhost", **options})


def test_same_case_as_scripted_adapter(endpoint: str) -> None:
    case = TestCase(
        id="check", turns=[Turn(user="hello", expect=Expectations(expected_status="answered"))]
    )
    scripted = ScriptedAdapter(
        replies={
            "hello": ChatResponse(
                reply="hello",
                conversation_id="s",
                status=ResponseStatus.ANSWERED,
                reported=frozenset({"status"}),
            ),
        }
    )
    live = adapter(endpoint, principal_headers={"test_user": {"X-Test": "local-only"}})
    for subject in (scripted, live):
        runner = TestRunner(subject, EvaluationEngine([RuleBasedEvaluator()]), workers=1)
        assert runner.run([case]).cases[0].passed
