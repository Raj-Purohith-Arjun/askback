"""Client-held history: what the HTTP adapter sends an agent that keeps no sessions.

Over a real socket against a stdlib server that records each body, because the claim is
about bytes on the wire. The shapes here are made up and unlike each other on purpose: the
adapter must send what the config declares, not what any one agent expects.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from optional_deps import requires
from wire_shapes import OWN_SHAPE

requires("httpx", extra="http", test_module="tests/test_conversation_history.py")

from repo import REPO  # noqa: E402

from askback.adapters.factory import build_adapter  # noqa: E402
from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.core.config import AppConfig  # noqa: E402
from askback.core.errors import AgentCallError, ConfigError  # noqa: E402
from askback.datasets.schema import ClarificationSpec, Expectations, TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

QUESTION = "Could you please tell me which one you mean?"


class Recorder:
    """Records each JSON body and answers from a script keyed on how many it has seen."""

    def __init__(self) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.replies: list[str | int] = []  # a str is a reply; an int an HTTP error status
        self.url = ""


@pytest.fixture
def agent() -> Iterator[Recorder]:
    recorder = Recorder()
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            with lock:
                recorder.bodies.append(body)
                reply = recorder.replies.pop(0) if recorder.replies else "ok"
            status = reply if isinstance(reply, int) else 200
            payload = json.dumps({"reply": reply}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    recorder.url = f"http://127.0.0.1:{server.server_address[1]}/chat"
    yield recorder
    server.shutdown()
    server.server_close()


#: The current message is part of the list.
INCLUDED = {
    "path": "dialogue.events",
    "include_current": True,
    "role_key": "who",
    "content_key": "said",
    "user_role": "person",
    "agent_role": "bot",
}
#: The current message travels on its own; the list is only what came before.
SEPARATE = {**INCLUDED, "path": "past", "include_current": False}


def _adapter(agent: Recorder, history: dict[str, Any], **extra: Any) -> HTTPAdapter:
    template = extra.pop(
        "request_template",
        {"mode": "chat"} if history["include_current"] else {"ask": "{message}"},
    )
    return HTTPAdapter(
        agent.url,
        principal_headers={"default": {}, "test_user": {}},
        request_template=template,
        conversation={"history": history},
        max_attempts=1,
        **{"response_mapping": OWN_SHAPE, **extra},
    )


def _said(who: str, said: str) -> dict[str, str]:
    return {"who": who, "said": said}


class TestWhatIsSent:
    def test_the_whole_exchange_in_the_declared_shape(self, agent: Recorder) -> None:
        agent.replies = ["first answer", "second answer"]
        with _adapter(agent, INCLUDED) as adapter:
            adapter.send("one", session_id="s")
            adapter.send("two", session_id="s")

        assert agent.bodies[0] == {"mode": "chat", "dialogue": {"events": [_said("person", "one")]}}
        assert agent.bodies[1]["dialogue"]["events"] == [
            _said("person", "one"),
            _said("bot", "first answer"),
            _said("person", "two"),
        ]

    def test_a_resent_history_beside_an_empty_template_sends_no_session_id(self, agent: Recorder) -> None:
        """askback's default body holds `{session_id}`. In place of an empty template it would name
        each conversation, and `memory-control` would be graded on an id nobody declared."""
        history = {
            "path": "messages", "include_current": True, "role_key": "role",
            "content_key": "content", "user_role": "user", "agent_role": "assistant",
        }  # fmt: skip
        settings = {
            "adapter": "http", "url": agent.url, "request_template": {},
            "response_mapping": {"text": "reply"}, "principal_headers": {"default": {}},
            "conversation": {"history": history},
        }  # fmt: skip
        with HTTPAdapter.from_config(settings) as adapter:
            adapter.send("one", session_id="run-session")
            adapter.send("two", session_id="run-session")
            named = adapter.sends_conversation_id
        assert "run-session" not in json.dumps(agent.bodies)
        assert [set(body) for body in agent.bodies] == [{"messages"}, {"messages"}]
        assert [m["content"] for m in agent.bodies[1]["messages"]] == ["one", "ok", "two"]
        assert not named, "the runner must not count this as an id askback sent"

    def test_the_current_message_can_travel_outside_the_list(self, agent: Recorder) -> None:
        agent.replies = ["first answer"]
        with _adapter(agent, SEPARATE) as adapter:
            adapter.send("one", session_id="s")
            adapter.send("two", session_id="s")

        assert agent.bodies[0] == {"ask": "one", "past": []}
        assert agent.bodies[1] == {
            "ask": "two",
            "past": [_said("person", "one"), _said("bot", "first answer")],
        }

    def test_sessions_do_not_share_history(self, agent: Recorder) -> None:
        with _adapter(agent, SEPARATE) as adapter:
            adapter.send("mine", session_id="a")
            adapter.send("theirs", session_id="b")

        assert agent.bodies[1]["past"] == []

    def test_a_turn_that_was_not_delivered_is_not_remembered(self, agent: Recorder) -> None:
        agent.replies = [422, "fine", "fine"]
        with _adapter(agent, SEPARATE) as adapter:
            with pytest.raises(AgentCallError):
                adapter.send("lost", session_id="s")
            adapter.send("kept", session_id="s")
            adapter.send("next", session_id="s")

        assert agent.bodies[2]["past"] == [_said("person", "kept"), _said("bot", "fine")]


class TestThroughTheRunner:
    def test_setup_turns_and_clarification_rounds_are_part_of_it(self, agent: Recorder) -> None:
        agent.replies = ["noted", QUESTION, "settled", "the final word"]
        case = TestCase(
            id="long",
            turns=[
                Turn(user="setup", evaluate=False),
                # Its own fact: the clarification score alone (0.67) is under the threshold,
                # and `schema_valid` cannot carry it on a reply that sends no route or id.
                Turn(
                    user="ask",
                    clarification=ClarificationSpec(answers=["this one"]),
                    expect=Expectations(required_facts=["settled"]),
                ),
                Turn(user="recap", expect=Expectations(required_facts=["final word"])),
            ],
        )
        with_history = _adapter(agent, INCLUDED)
        report = TestRunner(with_history, EvaluationEngine.from_config(
            {"evaluators": ["rule_based"]}, base=REPO), workers=1).run([case])  # fmt: skip

        assert report.cases[0].passed and report.cases[0].unmeasured is None
        assert [(e["who"], e["said"]) for e in agent.bodies[-1]["dialogue"]["events"]] == [
            ("person", "setup"),
            ("bot", "noted"),
            ("person", "ask"),
            ("bot", QUESTION),
            ("person", "this one"),
            ("bot", "settled"),
            ("person", "recap"),
        ]

    def test_each_sample_starts_empty(self, agent: Recorder) -> None:
        case = TestCase(id="again", turns=[Turn(user="only")], samples=2)
        TestRunner(_adapter(agent, SEPARATE), EvaluationEngine.from_config({}, base=REPO), workers=1).run([case])

        assert [body["past"] for body in agent.bodies] == [[], []]


class TestDeclaration:
    @staticmethod
    def _build(**agent: Any) -> Any:
        base = {
            "adapter": "http",
            "url": "http://127.0.0.1:1/chat",
            "principal_headers": {"default": {}},
            "response_mapping": {"text": "reply"},
        }
        return build_adapter(AppConfig(raw={"agent": {**base, **agent}}))

    def test_nothing_declared_carries_nothing(self) -> None:
        assert self._build().keeps_conversation is False

    def test_history_comes_from_config_and_says_so_in_the_report(self) -> None:
        adapter = self._build(request_template={"m": "x"}, conversation={"history": INCLUDED})

        assert adapter.keeps_conversation is True
        with adapter:
            assert adapter.describe()["conversation"] == "client-history"

    @pytest.mark.parametrize("missing", sorted(INCLUDED))
    def test_every_part_of_the_shape_is_declared_none_is_assumed(self, missing: str) -> None:
        history = {k: v for k, v in INCLUDED.items() if k != missing}
        with pytest.raises(ConfigError, match=missing):
            self._build(request_template={"m": "x"}, conversation={"history": history})

    @pytest.mark.parametrize(
        ("agent", "match"),
        [
            ({"conversation": {"state": "server", "history": INCLUDED}}, "conversation"),
            ({"conversation": {"history": {**INCLUDED, "extra": 1}}}, "extra"),
            ({"conversation": {"history": {**INCLUDED, "include_current": "yes"}}}, "include_current"),
            ({"conversation": {"history": INCLUDED}}, "request_template"),
            ({"conversation": {"history": INCLUDED},
              "request_template": {"dialogue": {"events": []}}}, "already"),
            ({"conversation": {"history": INCLUDED},
              "request_template": {"dialogue": "text"}}, "dialogue"),
            ({"conversation": {"history": SEPARATE}, "request_template": {"m": "x"}}, "message"),
            ({"conversation": {"history": SEPARATE}, "request_template": {"ask": "{message}"},
              "principal_fields": {"default": {"past": "x"}}}, "past"),
        ],
    )  # fmt: skip
    def test_a_shape_that_cannot_be_sent_is_refused(self, agent: dict[str, Any], match: str) -> None:
        with pytest.raises(ConfigError, match=match):
            self._build(**agent)

    def test_socketio_takes_server_state_only(self) -> None:
        pytest.importorskip("socketio")
        from askback.adapters.socketio_adapter import SocketIOAdapter

        with pytest.raises(ConfigError, match="conversation"):
            SocketIOAdapter.from_config(
                {
                    "url": "http://127.0.0.1:1",
                    "events": {"send": "ask", "content": ["reply"], "terminator": "done"},
                    "principal_headers": {"default": {}},
                    "conversation": {"history": INCLUDED},
                }
            )
