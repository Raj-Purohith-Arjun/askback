"""A session id the server issues (F44), over a real socket against examples/issued-session-agent.

Written before the code. The first class is invariant 8: adoption is declared and the id is
missing or wrong, so no later turn may be sent without one or graded as a conversation. The
assertions read what the SERVER received, because "not sent" is a claim about the wire.

Nothing here is a result about any real agent.
"""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_issued_sessions.py")

from askback import evaluate  # noqa: E402
from askback.adapters.base import conversation_gap  # noqa: E402
from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.adapters.scripted import ScriptedAdapter  # noqa: E402
from askback.core.config import AppConfig  # noqa: E402
from askback.core.contracts import ChatResponse  # noqa: E402
from askback.core.errors import AgentCallError, ConfigError  # noqa: E402
from askback.datasets.schema import ClarificationSpec, Expectations, TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.pii_eval import PIIEgressEvaluator  # noqa: E402
from askback.evaluation.results import CaseResult  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "issued-session-agent"
TELL, ASK = "My order number is 4417.", "What is my order number?"
EMAIL = "alice.jones@corp-mail.io"


def _example() -> Any:
    spec = importlib.util.spec_from_file_location("issued_session_server", EXAMPLE / "server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SERVER = _example()


class Running:
    def __init__(self, agent: Any) -> None:
        self.agent = agent
        self.server = SERVER.make_server(0, agent=agent)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def queries(self) -> list[str]:
        return [body["query"] for body in self.agent.received]

    @property
    def sent_ids(self) -> list[str | None]:
        """The id in each request; None when the key was not in it at all."""
        assert all(body.get("conversation_id", "x") for body in self.agent.received)
        return [body.get("conversation_id") for body in self.agent.received]


@pytest.fixture
def start() -> Iterator[Callable[..., Running]]:
    running: list[Running] = []

    def _start(ids: str = "always", *, agent: Any = None) -> Running:
        running.append(Running(agent or SERVER.Agent(ids)))
        return running[-1]

    yield _start
    for one in running:
        one.server.shutdown()
        one.server.server_close()


class FixedId(SERVER.Agent):  # type: ignore[misc]  # loaded from a path, so mypy sees Any
    """Answers as the example does, with a scripted id field per reply. `...` leaves it out."""

    def __init__(self, *ids: Any, prefix: str = "") -> None:
        super().__init__()
        self._ids = list(ids)
        self._prefix = prefix

    def turn(self, body: dict[str, Any], user: str) -> dict[str, Any] | None:
        self.received.append(body)
        reply: dict[str, Any] = {"answer": f"{self._prefix}Your order number is 4417."}
        given = self._ids.pop(0)
        if given is not ...:
            reply["conversation_id"] = given
        return reply


def settings(running: Running, **extra: Any) -> dict[str, Any]:
    return {
        "url": f"{running.base}/chat",
        "principal_headers": {"default": {"X-User": "d"}, "test_user": {"X-User": "t"}},
        "conversation": {"state": "server_issued"},
        "response_mapping": {"text": "answer", "session": "conversation_id"},
        "request_template": {"query": "{message}", "conversation_id": "{server_session_id}"},
        "max_attempts": 1,
        **extra,
    }


def make(running: Running, **extra: Any) -> HTTPAdapter:
    return HTTPAdapter.from_config(settings(running, **extra))


def facts(*wanted: str) -> Expectations:
    return Expectations(required_facts=list(wanted))


def run(running: Running, *turns: Turn, workers: int = 1, **case: Any) -> CaseResult:
    engine = EvaluationEngine([RuleBasedEvaluator(), PIIEgressEvaluator()])
    one = TestCase(id="c", turns=list(turns), **case)
    return TestRunner(make(running), engine, workers=workers).run([one]).cases[0]


ABSENT = [
    pytest.param(..., id="no key"),
    pytest.param(None, id="null"),
    pytest.param("", id="empty"),
    pytest.param(7, id="a number"),
    pytest.param({"id": "x"}, id="an object"),
]


# --------------------------------------------------------------------------- #
# Invariant 8: written before the code.
# --------------------------------------------------------------------------- #


class TestAnIdThatDoesNotComeBack:
    @pytest.mark.parametrize("missing", ABSENT)
    def test_later_turns_are_not_sent_and_are_unmeasured(self, start: Any, missing: Any) -> None:
        # Every reply states the fact, so a turn 2 that was sent and graded would pass.
        running = start(agent=FixedId(missing, missing, missing))
        result = run(
            running,
            Turn(user=TELL, expect=facts("4417")),
            Turn(user=ASK, expect=facts("4417")),
            Turn(user="And again?", expect=facts("4417")),
        )
        assert running.queries == [TELL]
        assert result.outcome == "unmeasured"
        assert result.score is None
        first, *later = result.samples[0].turns
        assert first.passed
        assert [t.unmeasured is not None and not t.passed for t in later] == [True, True]
        assert [t.reply for t in later] == ["", ""]
        assert all(r.skipped for t in later for r in t.results)

    def test_after_a_setup_turn_too(self, start: Any) -> None:
        running = start("never")
        result = run(running, Turn(user=TELL, evaluate=False), Turn(user=ASK, expect=facts("not told")))
        assert running.queries == [TELL]
        assert result.outcome == "unmeasured"

    def test_a_setup_turn_that_could_not_be_sent_leaves_the_rest_unmeasured(self, start: Any) -> None:
        running = start("never")
        result = run(
            running, Turn(user=TELL), Turn(user=TELL, evaluate=False), Turn(user=ASK, expect=facts("not told"))
        )
        assert running.queries == [TELL]
        assert result.outcome == "unmeasured"

    def test_a_measured_failure_still_fails(self, start: Any) -> None:
        running = start("never")
        result = run(running, Turn(user=TELL, expect=facts("9999")), Turn(user=ASK))
        assert result.outcome == "fail"
        assert running.queries == [TELL]

    def test_a_question_is_not_answered(self, start: Any) -> None:
        running = start("never")
        spec = ClarificationSpec(policy="allow", max_rounds=2, answers=["4417", "4417"])
        result = run(running, Turn(user="Cancel it.", clarification=spec, expect=facts("4417")))
        assert running.queries == ["Cancel it."]
        assert result.outcome == "unmeasured"

    def test_the_adapter_refuses_by_itself(self, start: Any) -> None:
        running = start("never")
        with make(running) as adapter:
            adapter.send(TELL, session_id="s")
            with pytest.raises(AgentCallError, match="conversation"):
                adapter.send(ASK, session_id="s")
        assert running.queries == [TELL]

    def test_nor_after_a_delivered_turn_whose_reply_could_not_be_read(self, start: Any) -> None:
        running = start()
        with make(running, response_mapping={"text": "nope", "session": "conversation_id"}) as adapter:
            with pytest.raises(AgentCallError, match="found no reply text"):
                adapter.send(TELL, session_id="s")
            with pytest.raises(AgentCallError, match="conversation"):
                adapter.send(ASK, session_id="s")
        assert running.queries == [TELL]


class TestAReplyFromAnotherConversation:
    """The request carried the id; the reply does not say it continued that conversation."""

    @pytest.mark.parametrize("second", [*ABSENT, pytest.param("other", id="another id")])
    def test_is_unmeasured_and_nothing_more_is_sent(self, start: Any, second: Any) -> None:
        running = start(agent=FixedId("one", second, "one"))
        result = run(
            running,
            Turn(user=TELL, expect=facts("4417")),
            Turn(user=ASK, expect=facts("4417")),
            Turn(user="And again?", expect=facts("4417")),
        )
        assert running.sent_ids == [None, "one"]
        assert result.outcome == "unmeasured"
        turns = result.samples[0].turns
        assert [t.passed for t in turns] == [True, False, False]
        # It was received, so it is shown, and not graded.
        assert "4417" in turns[1].reply
        assert all(r.skipped for r in turns[1].results)

    def test_would_have_failed_is_unmeasured_as_well(self, start: Any) -> None:
        running = start(agent=FixedId("one", "other"))
        result = run(running, Turn(user=TELL), Turn(user=ASK, expect=facts("9999")))
        assert result.outcome == "unmeasured"

    def test_does_not_hide_a_leak(self, start: Any) -> None:
        running = start(agent=FixedId("one", "other", prefix=f"Ask {EMAIL}. "))
        result = run(running, Turn(user=TELL, evaluate=False), Turn(user=ASK))
        assert result.outcome == "fail"
        assert any(c.name.startswith("pii") for r in result.results for c in r.critical_failures)

    def test_in_answer_to_our_clarification_is_unmeasured(self, start: Any) -> None:
        class Asks(FixedId):
            def turn(self, body: dict[str, Any], user: str) -> dict[str, Any] | None:
                reply = super().turn(body, user)
                if reply is not None and len(self.received) == 1:
                    reply["answer"] = SERVER.WHICH
                return reply

        running = start(agent=Asks("one", "other"))
        spec = ClarificationSpec(policy="allow", max_rounds=2, answers=["4417", "4417"])
        result = run(running, Turn(user="Cancel it.", clarification=spec, expect=facts("4417")))
        assert running.sent_ids == [None, "one"]
        assert result.outcome == "unmeasured"

    def test_a_server_that_returns_its_id_once_is_unmeasured_from_turn_2(self, start: Any) -> None:
        # A known limit, not a wish: docs/writing-an-adapter.md lists it.
        running = start("once")
        result = run(running, Turn(user=TELL, evaluate=False), Turn(user=ASK, expect=facts("4417")))
        assert running.queries == [TELL, ASK]
        assert result.outcome == "unmeasured"


def test_no_message_quotes_an_id(start: Any) -> None:
    running = start(agent=FixedId("secret-one", "secret-two"))
    with make(running) as adapter:
        adapter.send(TELL, session_id="s")
        adapter.send(ASK, session_id="s")
        gap = conversation_gap(adapter, session_id="s", principal="default")
        assert gap and "secret" not in gap
        with pytest.raises(AgentCallError) as refused:
            adapter.send(ASK, session_id="s")
        assert "secret" not in str(refused.value)


# --------------------------------------------------------------------------- #
# A conversation that is carried.
# --------------------------------------------------------------------------- #


class TestACarriedConversation:
    def test_the_second_turn_needs_the_first_and_passes(self, start: Any) -> None:
        running = start()
        result = run(
            running,
            Turn(user=TELL, evaluate=False),
            Turn(user=ASK, expect=facts("4417")),
            Turn(user=ASK, expect=facts("4417")),
        )
        assert result.outcome == "pass"
        first, second, third = running.sent_ids
        assert first is None and second is not None and second == third

    def test_a_clarification_answer_goes_into_it(self, start: Any) -> None:
        running = start()
        spec = ClarificationSpec(policy="allow", max_rounds=1, answers=["4417"])
        result = run(running, Turn(user="Cancel it.", clarification=spec, expect=facts("4417")))
        assert result.outcome == "pass"
        assert running.sent_ids[0] is None and running.sent_ids[1] is not None

    def test_samples_do_not_share_one(self, start: Any) -> None:
        running = start()
        result = run(
            running, Turn(user=ASK, expect=facts("not told")), Turn(user=TELL, expect=facts("4417")),
            samples=3, min_passing_samples=3,
        )
        assert result.outcome == "pass"
        assert running.sent_ids[::2] == [None] * 3
        assert len(set(running.sent_ids[1::2])) == 3

    def test_an_issued_id_that_looks_like_a_phone_is_not_personal_data(self, start: Any) -> None:
        # Issue #12: the phone pattern read this id's three all-digit groups as a number, and the
        # case failed its critical PII gate.
        issued = "3c5760ff-5443-4806-8057-ee1babc5b587"
        running = start(agent=FixedId(issued, issued))
        result = run(running, Turn(user=TELL, evaluate=False), Turn(user=ASK, expect=facts("4417")))
        assert running.sent_ids == [None, issued]
        assert result.outcome == "pass"

    def test_nor_do_parallel_cases(self, start: Any) -> None:
        running = start()
        cases = [
            TestCase(
                id=f"c{n}",
                turns=[
                    Turn(user=f"My order number is {n}.", evaluate=False),
                    Turn(user=ASK, expect=facts(str(n))),
                ],
            )
            for n in range(1000, 1024)
        ]
        engine = EvaluationEngine([RuleBasedEvaluator()])
        report = TestRunner(make(running), engine, workers=4).run(cases)
        assert [c.outcome for c in report.cases] == ["pass"] * len(cases)

    def test_nor_do_two_principals_under_one_session_id(self, start: Any) -> None:
        running = start()
        with make(running) as adapter:
            adapter.send(TELL, session_id="s", principal="test_user")
            other = adapter.send(ASK, session_id="s", principal="default")
        assert "not told" in other.reply
        assert running.sent_ids == [None, None]

    def test_nothing_outlives_the_run(self, start: Any) -> None:
        running = start()
        adapter = make(running)
        for _ in range(2):
            with adapter:
                adapter.send(TELL, session_id="s")
        assert running.sent_ids == [None, None]

    def test_the_key_may_be_nested(self, start: Any) -> None:
        running = start()
        template = {"query": "{message}", "meta": {"thread": "{server_session_id}", "v": 1}}
        with make(running, request_template=template) as adapter:
            adapter.send(TELL, session_id="s")
            # This server reads only `conversation_id`, so it opens another: that is fine here.
            adapter.send(ASK, session_id="s")
        assert running.agent.received[0]["meta"] == {"v": 1}
        assert set(running.agent.received[1]["meta"]) == {"thread", "v"}

    def test_a_message_that_holds_the_placeholder_is_sent_as_typed(self, start: Any) -> None:
        running = start()
        with make(running) as adapter:
            adapter.send("{server_session_id}", session_id="s")
        assert running.queries == ["{server_session_id}"]

    def test_the_run_says_so(self, start: Any) -> None:
        with make(start()) as adapter:
            assert adapter.describe()["conversation"] == "server-issued"


# --------------------------------------------------------------------------- #
# The declaration, and the seam.
# --------------------------------------------------------------------------- #


class TestTheDeclaration:
    @pytest.mark.parametrize(
        ("extra", "match"),
        [
            ({"response_mapping": {"text": "answer"}}, "response_mapping.session"),
            ({"request_template": {"query": "{message}"}}, "server_session_id"),
            ({"conversation": None}, "server_session_id"),
            ({"conversation": {"state": "server"}}, "server_session_id"),
            ({"request_template": {"query": "{message}", "c": "id {server_session_id}"}}, "whole value"),
            ({"request_template": {"query": "{message}", "c": ["{server_session_id}"]}}, "whole value"),
            ({"conversation": {"state": "server_issued", "history": {}}}, "not both"),
            ({"conversation": {"state": "issued"}}, "server_issued"),
            ({"principal_fields": {"default": {"conversation_id": "x"}, "test_user": {}}}, "collides"),
        ],
    )
    def test_anything_less_is_refused(self, start: Any, extra: dict[str, Any], match: str) -> None:
        with pytest.raises(ConfigError, match=match):
            make(start(), **extra)

    @pytest.mark.parametrize(
        "extra",
        [
            {"conversation": {"state": "server_issued"}},
            {"request_template": {"q": "{message}", "c": "{server_session_id}"}},
        ],
    )
    def test_socketio_takes_none_of_it(self, extra: dict[str, Any]) -> None:
        pytest.importorskip("socketio")
        from askback.adapters.socketio_adapter import SocketIOAdapter

        with pytest.raises(ConfigError, match="conversation|server_session_id"):
            SocketIOAdapter.from_config(
                {
                    "url": "http://127.0.0.1:1",
                    "events": {"send": "ask", "content": ["reply"], "terminator": "done"},
                    "principal_headers": {"default": {}},
                    "response_mapping": {"text": "t"},
                    **extra,
                }
            )


class TestTheOptionalMethod:
    def test_an_adapter_without_it_has_no_gap(self) -> None:
        adapter = ScriptedAdapter(replies={})
        assert conversation_gap(adapter, session_id="s", principal="default") is None

    def test_anything_but_none_is_a_gap(self) -> None:
        class Odd:
            def conversation_gap(self, *, session_id: str, principal: str) -> object:
                return False

        assert conversation_gap(Odd(), session_id="s", principal="default")

    def test_a_python_adapter_can_declare_one(self, start: Any) -> None:
        class Mine(ScriptedAdapter):
            def conversation_gap(self, *, session_id: str, principal: str) -> str | None:
                return "the session was lost"

        adapter = Mine(default=ChatResponse(reply="Done.", conversation_id="s"), replies={})
        engine = EvaluationEngine([RuleBasedEvaluator()])
        case = TestCase(id="c", turns=[Turn(user="a"), Turn(user="b")])
        result = TestRunner(adapter, engine, workers=1).run([case]).cases[0]
        assert result.unmeasured is not None and "the session was lost" in result.unmeasured


def test_the_example_passes_and_its_faults_do_not(start: Any, tmp_path: Path) -> None:
    for ids, want in [("always", "pass"), ("never", "unmeasured"), ("once", "unmeasured"), ("changing", "unmeasured")]:
        running = start(ids)
        config = yaml.safe_load((EXAMPLE / "config.yaml").read_text(encoding="utf-8"))
        config["agent"]["url"] = f"{running.base}/chat"
        config["evaluation"]["dataset_dir"] = str(EXAMPLE / "suites")
        config["evaluation"]["reports_dir"] = str(tmp_path / ids)
        report = evaluate(AppConfig.from_mapping(config))
        outcomes = {c.case_id: c.outcome for c in report.cases}
        assert outcomes == {"recalls-order": want, "new-conversation-knows-nothing": "pass"}, ids


# --------------------------------------------------------------------------- #
# Streamed replies.
# --------------------------------------------------------------------------- #

SSE = {
    "framing": "sse",
    "content": [{"match": {}, "text": "append"}],
    "end": {"sentinel": "[DONE]"},
}


def streamed(running: Running, **extra: Any) -> HTTPAdapter:
    return make(running, **{"url": f"{running.base}/sse", "stream": SSE, "timeout_s": 2, **extra})


def run_streamed(running: Running, *turns: Turn) -> CaseResult:
    engine = EvaluationEngine([RuleBasedEvaluator(), PIIEgressEvaluator()])
    case = TestCase(id="c", turns=list(turns))
    return TestRunner(streamed(running), engine, workers=1).run([case]).cases[0]


class TestStreamed:
    def test_a_conversation_is_carried(self, start: Any) -> None:
        running = start()
        result = run_streamed(
            running, Turn(user=TELL, evaluate=False), Turn(user=ASK, expect=facts("4417"))
        )
        assert result.outcome == "pass"
        first, second = running.sent_ids
        assert first is None and second is not None

    def test_no_id_in_any_frame_is_no_id(self, start: Any) -> None:
        running = start("never")
        result = run_streamed(running, Turn(user=TELL), Turn(user=ASK, expect=facts("4417")))
        assert running.queries == [TELL]
        assert result.outcome == "unmeasured"

    @pytest.mark.parametrize(
        "events",
        [
            # The id arrived, and the reply never reached its end.
            pytest.param([{"answer": "Noted", "conversation_id": "one"}], id="cut"),
            # Two ids: which one to continue would be a guess.
            pytest.param(
                [
                    {"answer": "No", "conversation_id": "one"},
                    {"answer": "ted", "conversation_id": "two"},
                    "[DONE]",
                ],
                id="two ids",
            ),
        ],
    )
    def test_a_stream_that_is_an_error_adopts_nothing(
        self, start: Any, monkeypatch: pytest.MonkeyPatch, events: list[Any]
    ) -> None:
        lines = [e if isinstance(e, str) else json.dumps(e) for e in events]
        monkeypatch.setattr(
            SERVER, "_events", lambda reply: "".join(f"data: {x}\n\n" for x in lines).encode()
        )
        running = start()
        result = run_streamed(running, Turn(user=TELL, evaluate=False), Turn(user=ASK))
        assert result.outcome == "error"
        assert running.queries == [TELL]
        with streamed(running) as adapter:
            with pytest.raises(AgentCallError):
                adapter.send(TELL, session_id="s")
            with pytest.raises(AgentCallError, match="cannot be continued"):
                adapter.send(ASK, session_id="s")

    def test_keeping_the_last_of_two_ids_is_refused(self, start: Any) -> None:
        with pytest.raises(ConfigError, match="combine.session"):
            streamed(start(), stream={**SSE, "combine": {"session": "last"}})

    def test_and_is_still_allowed_where_nothing_is_adopted(self, start: Any) -> None:
        streamed(
            start(),
            stream={**SSE, "combine": {"session": "last"}},
            conversation=None,
            request_template={"query": "{message}"},
        )
