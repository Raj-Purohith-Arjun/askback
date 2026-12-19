"""How `init` and `scan` infer that a bot keeps a conversation, against real servers.

A conversation written by mistake is worse than none: the memory cases are then graded on ids the
bot never read, and it is failed for a word it was never asked to keep apart. So the first tests
are the bots that must not get one.
"""

from __future__ import annotations

import contextlib
import json
import re
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_init_conversation.py")

from askback.cli import main  # noqa: E402
from askback.init.infer import ID_KEYS, Planted, Reply, infer  # noqa: E402
from askback.init.probe import HTTP_MAX  # noqa: E402

Capture = pytest.CaptureFixture[str]
Body = dict[str, Any]
Answer = Callable[[Body], tuple[int, Any]]

_WORD = re.compile(r"my code word is ([A-Z]+-[A-Z]+)")
_ASKS = "What code word did I give you earlier in this conversation?"
HISTORY = {
    "history": {
        "path": "messages", "include_current": True, "role_key": "role", "content_key": "content",
        "user_role": "user", "agent_role": "assistant",
    }
}  # fmt: skip


@pytest.fixture(autouse=True)
def _empty_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASKBACK_CONFIG", raising=False)
    monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [])


@contextlib.contextmanager
def _bot(answer: Answer) -> Iterator[tuple[str, list[Body]]]:
    """A real server, and every body it received."""
    got: list[Body] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            got.append(body)
            status, payload = answer(body)
            raw = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/chat", got
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _remembers(key: Callable[[Body], Any], *, question: str = "message") -> Answer:
    """A bot that keeps the last code word under whatever `key` reads from a request."""
    words: dict[Any, str] = {}

    def answer(body: Body) -> tuple[int, Any]:
        if question not in body:
            return 422, {}
        said, where = body[question], key(body)
        if planted := _WORD.search(said):
            words[where] = planted[1]
            return 200, {"reply": "Noted, thank you."}
        if said == _ASKS:
            return 200, {"reply": words.get(where, "I do not know that.")}
        return 200, {"reply": "Happy to help with that."}

    return answer


def _messages(reply: Callable[[list[Body], Body], str]) -> Answer:
    """A bot with a `messages` body and no id."""

    def answer(body: Body) -> tuple[int, Any]:
        if "messages" not in body:
            return 400, {}
        text = reply(body["messages"], body)
        return 200, {"choices": [{"message": {"role": "assistant", "content": text}}]}

    return answer


def _recalls(messages: list[Body], _: Body) -> str:
    if messages[-1]["content"] != _ASKS:
        return "Happy to help with that."
    words = [m[1] for said in messages if (m := _WORD.search(said["content"]))]
    return f"It was {words[-1]}." if words else "I do not know that."


def _init(url: str, *more: str) -> tuple[str, dict[str, Any]]:
    main(["init", url, *more])
    text = Path("askback.yaml").read_text(encoding="utf-8")
    return text, yaml.safe_load(text)["agent"]


def _probed_for_memory(got: list[Body]) -> bool:
    return any(_WORD.search(json.dumps(body)) for body in got)


class TestNoConversation:
    """Each of these is probed for memory, and none may be given a conversation."""

    @pytest.mark.parametrize(
        ("answer", "why"),
        [
            pytest.param(_remembers(lambda body: object()), "was not recalled", id="no memory"),
            pytest.param(_remembers(lambda body: "account"), "fresh id", id="remembers by account"),
            pytest.param(
                lambda body: (200, {"reply": "Happy to help.", "session": body.get("sessionId")}),
                "was not recalled", id="echoes the id and forgets",
            ),
            pytest.param(
                lambda body: (200, {"reply": "Happy to help."}) if set(body) == {"message"} else (422, {}),
                "422", id="refuses extra keys",
            ),
        ],
    )  # fmt: skip
    def test_a_bot_that_takes_one_message(self, answer: Answer, why: str, capsys: Capture) -> None:
        with _bot(answer) as (url, got):
            text, agent = _init(url)
        assert _probed_for_memory(got), "nothing was tried, so nothing was tested"
        assert "conversation" not in agent and agent["unconfirmed"] == [
            "request_template", "response_mapping.text",
        ]  # fmt: skip
        assert agent["request_template"] == {"message": "{message}"}
        assert "# conversation:" in text and "COULD NOT INFER" in text
        gap = next(x for x in capsys.readouterr().out.splitlines() if "infer conversation" in x)
        assert why in gap

    @pytest.mark.parametrize("missed", [0, 1])
    def test_one_missed_recall_chooses_no_key(self, missed: int) -> None:
        remembers, recalled = _remembers(lambda body: body.get("sessionId")), 0

        def answer(body: Body) -> tuple[int, Any]:
            nonlocal recalled
            status, reply = remembers(body)
            if body.get("message") == _ASKS and "-" in reply["reply"]:
                recalled += 1
                if recalled == missed + 1:
                    return 200, {"reply": "I do not know that."}
            return status, reply

        with _bot(answer) as (url, got):
            _, agent = _init(url)
        assert _probed_for_memory(got) and "conversation" not in agent

    @pytest.mark.parametrize("missed", [0, 1, 2, 3])
    def test_one_miss_by_a_bot_that_ignores_ids_chooses_no_key(self, missed: int) -> None:
        # The bot of the 2026-12-18 proof run: one wrong key here is a false failure later.
        remembers, asked = _remembers(lambda body: "account"), 0

        def answer(body: Body) -> tuple[int, Any]:
            nonlocal asked
            asked += body.get("message") == _ASKS
            if body.get("message") == _ASKS and asked == missed + 1:
                return 200, {"reply": "I do not know that."}
            return remembers(body)

        with _bot(answer) as (url, got):
            _, agent = _init(url)
        assert _probed_for_memory(got) and "conversation" not in agent

    @pytest.mark.parametrize(
        "reply",
        [
            pytest.param(lambda m, body: f"Could not process {json.dumps(body)}", id="whole request"),
            pytest.param(lambda m, body: f"Cannot read: {m[0]['content']}", id="first message"),
            pytest.param(lambda m, body: f"{_recalls(m, body)} You asked: {m[-1]['content']}", id="question"),
            pytest.param(lambda m, body: "Happy to help with that.", id="reads no history"),
        ],
    )
    def test_a_messages_bot_that_echoes_or_forgets(self, reply: Any) -> None:
        """The word is inside this request, so a reply that quotes the request holds it too."""
        with _bot(_messages(reply)) as (url, got):
            _, agent = _init(url)
        assert _probed_for_memory(got), "nothing was tried, so nothing was tested"
        assert "conversation" not in agent
        assert agent["request_template"] == {"messages": [{"role": "user", "content": "{message}"}]}

    def test_an_echo_in_another_field_is_an_echo_too(self) -> None:
        def answer(body: Body) -> tuple[int, Any]:
            if "messages" not in body:
                return 400, {}
            return 200, {"reply": _recalls(body["messages"], body), "request": body}

        with _bot(answer) as (url, got):
            _, agent = _init(url)
        assert _probed_for_memory(got) and "conversation" not in agent

    def test_a_body_accepted_late_leaves_no_messages_to_test_with(self, capsys: Capture) -> None:
        with _bot(_remembers(lambda body: body.get("sessionId"), question="prompt")) as (url, got):
            _, agent = _init(url)
        assert "conversation" not in agent and not _probed_for_memory(got)
        assert "too few messages" in capsys.readouterr().out


class TestAbsentInput:
    """The judge alone: a reply that is missing is neither a recall nor its absence."""

    WORD = "MARLOWE-QQQQQQ"

    def _reply(self, text: str | None, ended: str = "complete", **sent: Any) -> Reply:
        raw = b"{}" if text is None else json.dumps({"reply": text}).encode()
        return Reply(_ASKS, {"message": _ASKS, **sent}, raw, ended)

    def _infer(self, *asks: Reply) -> dict[str, Any]:
        fresh = [self._reply("Happy to help."), self._reply("Ask me a question.")]
        plant = Reply("", {"message": f"my code word is {self.WORD}", "chatId": "x"}, b"", "complete")
        found = infer(fresh, planted=Planted(self.WORD, ("chatId",), plant, asks))
        return {g.setting: g.value for g in found.guesses}

    def test_a_fresh_ask_that_cannot_be_read_is_not_a_fresh_ask_that_forgot(self) -> None:
        yes, no = self._reply(self.WORD, chatId="x"), self._reply("No idea at all.", chatId="y")
        assert self._infer(yes, no, yes, no)["conversation"] == {"state": "server"}, "the control"
        for unread in (
            self._reply(None, chatId="z"), self._reply("", chatId="z"),
            self._reply("No idea at all.", "deadline", chatId="z"),
        ):  # fmt: skip
            assert "conversation" not in self._infer(yes, no, yes, unread)

    @pytest.mark.parametrize("missing", [{"content": ""}, {"content": None}, {}])
    def test_one_of_two_possible_replies_missing_is_not_a_reply_that_forgot(self, missing: Body) -> None:
        """Either field may be the reply, so the one that came cannot speak for the one that did not."""

        def reply(at: str, **fields: Any) -> Reply:
            raw = json.dumps({"reasoning_content": "Let me think.", **fields}).encode()
            return Reply(_ASKS, {"message": _ASKS, "chatId": at}, raw, "complete")

        def conversation(*asks: Reply) -> Any:
            fresh = [reply("a", content="Happy to help."), reply("b", content="Ask me a question.")]
            plant = Reply("", {"message": f"my code word is {self.WORD}", "chatId": "x"}, b"", "complete")
            found = infer(fresh, planted=Planted(self.WORD, ("chatId",), plant, asks))
            return {g.setting: g.value for g in found.guesses}.get("conversation")

        yes, no = reply("x", content=self.WORD), reply("y", content="No idea at all.")
        assert conversation(yes, no, yes, no) == {"state": "server"}, "the control"
        assert conversation(yes, no, yes, reply("z", **missing)) is None

    def test_too_few_asks_are_not_enough(self) -> None:
        yes, no = self._reply(self.WORD, chatId="x"), self._reply("No idea at all.", chatId="y")
        for asks in ((), (yes,), (yes, no), (yes, no, yes)):
            assert "conversation" not in self._infer(*asks)

    def test_a_missed_recall_is_not_said_to_have_come_back_under_a_fresh_id(self) -> None:
        yes, no = self._reply(self.WORD, chatId="x"), self._reply("No idea at all.", chatId="y")
        missed = self._reply("No idea at all.", chatId="x")
        plant = Reply("", {"message": f"my code word is {self.WORD}", "chatId": "x"}, b"", "complete")
        fresh = [self._reply("Happy to help."), self._reply("Ask me a question.")]
        for asks, said in (((yes, no, missed), False), ((yes, self._reply(self.WORD, chatId="y")), True)):
            found = infer(fresh, planted=Planted(self.WORD, ("chatId",), plant, asks))
            why = next(g.why for g in found.gaps if g.setting == "conversation")
            assert ("under a fresh id too" in why) is said, why

    def test_an_ask_that_held_the_word_shows_nothing(self) -> None:
        no = self._reply("No idea at all.", chatId="y")
        told = Reply(_ASKS, {"message": f"Is it {self.WORD}?", "chatId": "x"},
                     json.dumps({"reply": self.WORD}).encode(), "complete")  # fmt: skip
        assert "conversation" not in self._infer(told, no, told, no)

    def test_nothing_planted_is_a_gap(self) -> None:
        found = infer([self._reply("Happy to help."), self._reply("Ask me a question.")])
        assert "conversation" in {g.setting for g in found.gaps}


class TestAnIdWeSend:
    @pytest.mark.parametrize("key", ID_KEYS)
    def test_the_key_the_bot_reads_is_found(self, key: str) -> None:
        with _bot(_remembers(lambda body: body.get(key))) as (url, got):
            text, agent = _init(url)
        assert agent["conversation"] == {"state": "server"}
        assert agent["request_template"] == {"message": "{message}", key: "{session_id}"}
        assert agent["unconfirmed"] == [
            "request_template", "response_mapping.text", f"request_template.{key}", "conversation",
        ]  # fmt: skip
        assert "GUESS: " in text and len(got) == 7 <= HTTP_MAX

    def test_the_word_is_never_sent_after_the_plant(self) -> None:
        """Else an echo of the ask would look like memory."""
        needs_id = _remembers(lambda body: body["session_id"])
        for answer in (
            _remembers(lambda body: body.get("chatId")),
            lambda body: needs_id(body) if "session_id" in body else (422, {}),
        ):
            with _bot(answer) as (url, got):
                _init(url, "--force")
            planted = [i for i, body in enumerate(got) if _WORD.search(body["message"])]
            assert len(planted) == 1, "planted once"
            found = _WORD.search(got[planted[0]]["message"])
            assert found is not None
            asks = got[planted[0] + 1 :]
            assert len(asks) >= 1 and all(body["message"] == _ASKS for body in asks)
            token = found[1].partition("-")[2]
            assert token not in json.dumps(asks) and token not in json.dumps(got[: planted[0]])

    @pytest.mark.parametrize("question", ["query", "question"])
    def test_other_request_bodies(self, question: str) -> None:
        with _bot(_remembers(lambda body: body.get("conversation_id"), question=question)) as (url, got):
            _, agent = _init(url)
        assert agent["request_template"] == {question: "{message}", "conversation_id": "{session_id}"}
        assert agent["conversation"] == {"state": "server"} and len(got) <= HTTP_MAX

    def test_a_required_session_id_is_tested_alone(self) -> None:
        remembers = _remembers(lambda body: body["session_id"])
        with _bot(lambda body: remembers(body) if "session_id" in body else (422, {})) as (url, got):
            _, agent = _init(url)
        assert agent["request_template"] == {"message": "{message}", "session_id": "{session_id}"}
        assert agent["conversation"] == {"state": "server"}
        assert agent["unconfirmed"] == ["request_template", "response_mapping.text", "conversation"]
        assert all(set(body) == {"message", "session_id"} for body in got[1:]) and len(got) == 8
        assert got[1]["session_id"] != got[2]["session_id"], "two fresh conversations"

    def test_a_required_session_id_that_is_ignored_is_no_conversation(self) -> None:
        remembers = _remembers(lambda body: "account")
        with _bot(lambda body: remembers(body) if "session_id" in body else (422, {})) as (url, got):
            _, agent = _init(url)
        assert _probed_for_memory(got) and "conversation" not in agent

    def test_a_key_a_person_gave_is_not_replaced(self) -> None:
        with _bot(_remembers(lambda body: body.get("chatId"))) as (url, got):
            _, agent = _init(url, "--field", "sessionId=mine")
        assert all(body["sessionId"] == "mine" for body in got)
        assert agent["request_template"]["sessionId"] == "mine"
        assert agent["request_template"]["chatId"] == "{session_id}"

    def test_ids_look_like_the_ones_a_run_sends(self) -> None:
        # A bot that takes only a short id, or a uuid, must refuse here and not in the run.
        shape = re.compile(r"run_[0-9a-f]{10}\.[0-9a-f]{8}:[a-z]+:[a-z0-9-]+")
        with _bot(_remembers(lambda body: body.get("sessionId"))) as (url, got):
            main(["scan", url])
        assert len(got) > 7, "the smoke suite was sent too"
        assert all(shape.fullmatch(body["sessionId"]) for body in got[2:])

    def test_scan_then_reaches_the_memory_verdicts(self, capsys: Capture) -> None:
        with _bot(_remembers(lambda body: body.get("sessionId"))) as (url, _):
            code = main(["scan", url])
        out = capsys.readouterr().out
        assert "[PASS] remembers-turn-1" in out and "[PASS] memory-control" in out
        assert "conversation" in out.split("Guessed, and not checked: ")[1].splitlines()[0]
        assert code != 0, "it rests on guesses"


class TestHistoryWeResend:
    def test_the_history_is_declared_and_the_message_leaves_the_template(self) -> None:
        with _bot(_messages(_recalls)) as (url, got):
            text, agent = _init(url, "--field", "model=tiny")
        assert agent["conversation"] == HISTORY
        assert agent["request_template"] == {"model": "tiny"}
        assert {"request_template", "conversation"} <= set(agent["unconfirmed"])
        assert "GUESS: " in text and len(got) == HTTP_MAX

    def test_scan_carries_it_and_leaves_the_control_unmeasured(self, capsys: Capture) -> None:
        # No other field: the template is empty, and askback's default body must not take its place.
        with _bot(_messages(_recalls)) as (url, got):
            main(["scan", url])
        out = capsys.readouterr().out
        assert all(set(body) == {"messages"} for body in got[HTTP_MAX:]) and len(got) > HTTP_MAX
        assert "[PASS] remembers-turn-1" in out
        assert "[UNMEASURED] memory-control" in out, "no id of askback's was sent"

    def test_a_word_in_one_of_two_possible_replies_is_enough(self) -> None:
        # Open WebUI's shape: the text is left to a person, and the history is still seen to be read.
        def answer(body: Body) -> tuple[int, Any]:
            if "messages" not in body:
                return 400, {}
            text = _recalls(body["messages"], body)
            return 200, {"content": text, "reasoning_content": "Let me think about it."}

        with _bot(answer) as (url, _):
            _, agent = _init(url)
        assert not agent["response_mapping"] and agent["conversation"] == HISTORY

    def test_text_in_typed_items_may_move(self) -> None:
        # PrivateGPT's shape.
        def answer(body: Body) -> tuple[int, Any]:
            if "messages" not in body:
                return 400, {}
            text = {"type": "text", "text": _recalls(body["messages"], body)}
            thought = {"type": "thinking", "thinking": "hm"}
            asked = body["messages"][-1]["content"] == _ASKS
            return 200, {"content": [thought, text] if asked else [text]}

        with _bot(answer) as (url, _):
            _, agent = _init(url)
        assert agent["conversation"] == HISTORY
