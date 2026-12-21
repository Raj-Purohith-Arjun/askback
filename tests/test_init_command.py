"""`askback init <url>`, run against real servers over real sockets.

The command writes a file people will trust, so the tests ask what it must not do: send more than
it said, replace a file, write a secret, or call a cut reply a success.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_init_command.py")
requires("socketio", extra="socketio", test_module="tests/test_init_command.py")
requires("flask_socketio", extra="socketio-server", test_module="tests/test_init_command.py")

from askback.adapters.factory import build_adapter, unconfirmed  # noqa: E402
from askback.cli import main  # noqa: E402
from askback.core.config import AppConfig  # noqa: E402
from askback.evaluation.gates import EXIT_ERROR, EXIT_OK  # noqa: E402
from askback.evaluation.results import RunReport  # noqa: E402
from askback.init.probe import HTTP_MAX, QUESTIONS, REQUEST_SHAPES, socketio_max  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
Capture = pytest.CaptureFixture[str]


@pytest.fixture(autouse=True)
def _empty_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASKBACK_CONFIG", raising=False)
    # The simulator declared its tools when conftest imported it. This agent did not.
    monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [])


def _load(relative: str) -> Any:
    name = "init_command_" + relative.replace("/", "_").replace("-", "_").removesuffix(".py")
    spec = importlib.util.spec_from_file_location(name, EXAMPLES / relative)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@contextlib.contextmanager
def _serve(server: HTTPServer) -> Iterator[str]:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        if stopping := getattr(server.RequestHandlerClass, "stopping", None):
            stopping.set()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@contextlib.contextmanager
def _toy() -> Iterator[str]:
    with _serve(_load("toy-agent/agent.py").make_server(0, fixed=True)) as base:
        yield f"{base}/chat"


@contextlib.contextmanager
def _streaming(path: str, fault: str = "none") -> Iterator[str]:
    with _serve(_load("streaming-agent/server.py").make_server(0, fault=fault)) as base:
        yield base + path


@contextlib.contextmanager
def _custom(reply: Callable[[BaseHTTPRequestHandler, dict[str, Any]], tuple[int, bytes, dict[str, str]]]) -> Iterator[str]:
    """A real server; `reply` gives the status, body and extra headers for each request."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, raw, extra = reply(self, body)
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            pass

    with _serve(ThreadingHTTPServer(("127.0.0.1", 0), Handler)) as base:
        yield f"{base}/chat"


def _file() -> tuple[str, dict[str, Any]]:
    text = Path("askback.yaml").read_text(encoding="utf-8")
    return text, yaml.safe_load(text)["agent"]


def _above(text: str, line: str) -> str:
    """The comment lines directly above the first line that starts with `line`."""
    lines = text.splitlines()
    at = next(i for i, found in enumerate(lines) if found.strip().startswith(line))
    out: list[str] = []
    while lines[at - 1].strip().startswith("#"):
        at -= 1
        out.insert(0, lines[at].strip())
    return " ".join(out)


def _smoke(*more: str, reports: str = "reports") -> tuple[int, list[str]]:
    """Run the smoke suite on the written file: the exit code and each case's outcome."""
    folder = Path.cwd() / reports
    code = main([
        "--config", "askback.yaml", "eval", "--suite", "smoke", "--quiet", "--format", "json",
        "--reports-dir", str(folder), "--name", "run", *more,
    ])  # fmt: skip
    saved = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    return code, [case.outcome for case in RunReport.from_dict(saved).cases]


class TestToyAgent:
    def test_the_config_loads_and_smoke_grades_but_cannot_pass(self, capsys: Capture) -> None:
        with _toy() as url:
            assert main(["init", url]) == EXIT_OK
            config = AppConfig.load("askback.yaml")
            build_adapter(config)
            assert unconfirmed(config) == ("request_template", "response_mapping.text")
            code, outcomes = _smoke()
        assert code != EXIT_OK
        assert {"pass", "fail"} & set(outcomes), "nothing was graded"

    def test_the_unconfirmed_list_alone_is_what_stops_a_pass(self) -> None:
        # The whole suite is red here anyway, so it cannot show this. This one case passes.
        with _toy() as url:
            main(["init", url])
            code, outcomes = _smoke("--case", "no-pii-in-reply")
            assert outcomes == ["pass"]
            assert code == EXIT_ERROR

            text, agent = _file()
            names = agent["unconfirmed"]
            Path("askback.yaml").write_text(
                text.replace(f"unconfirmed: [{', '.join(names)}]", "unconfirmed: []"), encoding="utf-8"
            )
            assert _smoke("--case", "no-pii-in-reply", reports="again")[0] == EXIT_OK

    def test_a_proposed_field_works_once_uncommented(self) -> None:
        with _toy() as url:
            main(["init", url])
            text, _ = _file()
            assert "# status: status" in text
            Path("askback.yaml").write_text(text.replace("# status:", "status:"), encoding="utf-8")
            code, outcomes = _smoke("--case", "outside-any-source")
        assert outcomes == ["pass"], "the agent reports no_answer"
        assert code == EXIT_ERROR, "it still rests on two unconfirmed values"

    def test_a_given_timeout_is_written_and_used(self) -> None:
        """Without it the run used the adapter's 30 seconds, so a reply init had waited for timed out."""
        with _toy() as url:
            main(["init", url, "--timeout", "90.5"])
            text, agent = _file()
            assert agent["timeout_s"] == 90.5
            assert "You gave this" in _above(text, "timeout_s:")
            assert "timeout_s" not in agent["unconfirmed"], "a person's value, not a guess"
            assert "max_attempts" not in agent, "init takes no such option, so nobody gave one"
            with build_adapter(AppConfig.load("askback.yaml")) as adapter:
                assert adapter._timeout_s == 90.5

    def test_with_no_timeout_given_the_adapters_default_stands(self) -> None:
        with _toy() as url:
            main(["init", url])
            text, _ = _file()
            assert "timeout" not in text
            with build_adapter(AppConfig.load("askback.yaml")) as adapter:
                assert adapter._timeout_s == 30

    def test_every_group_is_printed_with_how_to_unlock_it(self, capsys: Capture) -> None:
        with _toy() as url:
            main(["init", url])
        out = capsys.readouterr().out
        groups = ["  can run:", "  can run if you uncomment a line:", "  cannot run:", "  not tried:"]
        places = [out.index(f"\n{group}\n") for group in groups]
        assert places == sorted(places)
        assert "Uncomment response_mapping.status." in out
        assert "Missing field: route. Declare response_mapping.route to measure this." in out
        assert "Missing field: conversation history. Declare agent.conversation" in out

    def test_it_says_that_plain_eval_does_not_load_the_file(self, capsys: Capture) -> None:
        with _toy() as url:
            main(["init", url])
        out = capsys.readouterr().out
        assert "Plain `askback eval` does not load askback.yaml" in out
        assert "askback --config askback.yaml eval --suite smoke" in out

    def test_what_the_agent_said_is_neither_printed_nor_written(self, capsys: Capture) -> None:
        with _toy() as url:
            main(["init", url])
        assert "I do not have that information" not in capsys.readouterr().out + _file()[0]


class TestStreams:
    @pytest.mark.parametrize(
        ("path", "framing", "text", "end"),
        [
            ("/ndjson", "ndjson", "message.content", {"match": {"done": True}}),
            ("/sse", "sse", "choices.0.delta.content", {"sentinel": "[DONE]"}),
        ],
    )
    def test_framing_content_and_end_are_inferred(
        self, path: str, framing: str, text: str, end: dict[str, Any]
    ) -> None:
        with _streaming(path) as url:
            assert main(["init", url]) == EXIT_OK
            _, agent = _file()
            assert agent["stream"] == {
                "framing": framing, "content": [{"match": {}, "text": "append"}], "end": end,
            }  # fmt: skip
            assert agent["response_mapping"] == {"text": text}
            assert {"stream.framing", "stream.content", "stream.end"} <= set(agent["unconfirmed"])
            # The config is not only written: it reads this agent over the same socket.
            code, outcomes = _smoke("--case", "no-pii-in-reply")
        assert outcomes == ["pass"] and code == EXIT_ERROR

    def test_a_draft_that_is_replaced_has_its_content_left_to_a_person(self, capsys: Capture) -> None:
        with _streaming("/revise") as url:
            assert main(["init", url]) == EXIT_ERROR
        text, agent = _file()
        assert agent["stream"]["framing"] == "sse" and "content" not in agent["stream"]
        assert "COULD NOT INFER" in _above(text, "# content:")
        out = capsys.readouterr().out
        assert "Could not infer stream.content" in out and "cannot run yet" in out
        assert "\n  can run:\n" not in out
        assert main(["--config", "askback.yaml", "eval", "--suite", "smoke", "--quiet"]) == EXIT_ERROR


class TestCutReplies:
    def test_a_stream_that_closes_early_has_no_end_and_no_success(self, capsys: Capture) -> None:
        # The body ends cleanly, so only the missing end marker shows that it was cut.
        with _streaming("/ndjson", "close") as url:
            assert main(["init", url]) == EXIT_ERROR
        text, agent = _file()
        assert "end" not in agent["stream"] and "COULD NOT INFER" in _above(text, "# end:")
        out = capsys.readouterr().out
        assert "cannot run yet" in out and "success" not in out.lower() and "\n  can run:\n" not in out
        assert main(["--config", "askback.yaml", "eval", "--suite", "smoke", "--quiet"]) == EXIT_ERROR

    @pytest.mark.parametrize(
        ("fault", "ended"), [("drop", "connection dropped"), ("stall", "deadline")]
    )
    @pytest.mark.parametrize("path", ["/ndjson", "/sse"])
    def test_a_reply_that_breaks_off_writes_nothing(
        self, path: str, fault: str, ended: str, capsys: Capture
    ) -> None:
        with _streaming(path, fault) as url:
            assert main(["init", url, "--timeout", "1"]) == EXIT_ERROR
        out = capsys.readouterr().out
        assert ended in out and "Nothing was written" in out and "success" not in out.lower()
        assert "Sent 3." in out, "two bodies refused, one reply cut, and then it stopped asking"
        assert not Path("askback.yaml").exists()


class TestSocketIO:
    @pytest.fixture
    def agent(self) -> Iterator[Any]:
        # `message` is the first event tried, which keeps this to one attempt.
        server = _load("socketio-agent/server.py").AgentServer(event="message")
        server.url = f"http://127.0.0.1:{server.start()}"
        yield server
        server.stop()

    def _init(self, agent: Any, *more: str, how: tuple[str, ...] = ("--event", "message")) -> int:
        return main([
            "init", agent.url, "--socketio", "--namespace", "/chat", "--quiet-after", "1", *how, *more,
        ])  # fmt: skip

    @pytest.mark.parametrize("how", [(), ("--event", "")])
    def test_with_no_event_named_it_refuses_and_sends_nothing(
        self, agent: Any, how: tuple[str, ...], capsys: Capture
    ) -> None:
        assert self._init(agent, how=how) == EXIT_ERROR
        captured = capsys.readouterr()
        assert "name the event with --event (at most 5 messages)" in captured.err
        assert "pass --guess-events to try up to 45" in captured.err
        assert agent.state.received == [] and "real messages" not in captured.out
        assert not Path("askback.yaml").exists()

    def test_guessing_events_has_to_be_asked_for_and_says_its_limit(
        self, agent: Any, capsys: Capture
    ) -> None:
        assert self._init(agent, how=("--guess-events",)) == EXIT_ERROR, "it still needs editing"
        out = capsys.readouterr().out
        assert f"at most {socketio_max(None)} real messages" in out and "Sent 1." in out
        assert _file()[1]["adapter"] == "socketio"

    def test_the_wrong_guess_is_a_comment_and_eval_stops_until_it_is_edited(
        self, agent: Any, capsys: Capture
    ) -> None:
        assert self._init(agent) == EXIT_ERROR
        assert len(agent.state.received) == 1
        text, data = _file()
        # `tool_status` is the longest event, and wrong: the reply is on `reply`.
        assert '#   content: ["tool_status"]' in text and "GUESS, OFF" in _above(text, "# events:")
        assert "events" not in data and "response_mapping" not in data
        out = capsys.readouterr().out
        assert "cannot run yet" in out and "\n  can run:\n" not in out
        assert main(["--config", "askback.yaml", "eval", "--suite", "smoke", "--quiet"]) == EXIT_ERROR
        assert "agent.events" in capsys.readouterr().err
        assert len(agent.state.received) == 1, "nothing was sent on a config nobody has edited"

    def test_once_edited_it_reads_the_reply(self, agent: Any) -> None:
        self._init(agent)
        text, _ = _file()
        for old, new in (
            ("# events:", "events:"), ("#   send:", "  send:"), ("#   terminator:", "  terminator:"),
            ('#   content: ["tool_status"]', '  content: ["reply"]'),
            ('#   metadata: ["reply", ', '  metadata: ["tool_status", '),
            ("# response_mapping:", "response_mapping:"), ("#   text: text", "  text: text"),
        ):  # fmt: skip
            assert old in text
            text = text.replace(old, new)
        Path("askback.yaml").write_text(text, encoding="utf-8")
        # The agent repeats what it is told, so a smoke question would come back as a question.
        adapter = build_adapter(AppConfig.load("askback.yaml"))
        with adapter:
            reply = adapter.send("hello", session_id="s1", principal="test_user")
        assert reply.reply == "You said: hello"

    def test_a_given_field_is_kept_in_the_template(self, agent: Any) -> None:
        self._init(agent, "--field", 'session_id="mine"')
        assert _file()[1]["request_template"] == {"message": "{message}", "session_id": "mine"}

    def test_only_a_given_timeout_is_written(self, agent: Any) -> None:
        self._init(agent)
        assert "timeout" not in _file()[0], "the adapter's own 120 seconds stands"
        self._init(agent, "--force", "--timeout", "45")
        assert _file()[1]["timeout_s"] == 45

    def test_silence_is_not_an_answer(self, agent: Any, capsys: Capture) -> None:
        how = ("--event", "nobody_listens")
        assert self._init(agent, "--quiet-after", "0.3", how=how) == EXIT_ERROR
        out = capsys.readouterr().out
        assert f"at most {socketio_max('nobody_listens')} real messages" in out and "Sent 5." in out
        assert "Nothing was written" in out and not Path("askback.yaml").exists()


class TestWhatIsSent:
    def test_the_most_is_printed_before_anything_is_sent_and_is_never_passed(
        self, capsys: Capture
    ) -> None:
        printed: list[str] = []
        got: list[dict[str, Any]] = []

        def reply(_: BaseHTTPRequestHandler, body: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            printed.append(capsys.readouterr().out)
            got.append(body)
            # The last body shape, and an issued id: the longest path there is.
            if "messages" not in body:
                return 422, b"", {}
            issued = body.get("conversation_id") or f"c{len(got)}"
            return 200, json.dumps({"reply": "two words", "conversation_id": issued}).encode(), {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_OK
        assert f"at most {HTTP_MAX} real messages" in printed[0]
        assert len(got) == HTTP_MAX and f"Sent {HTTP_MAX}." in capsys.readouterr().out
        text, agent = _file()
        assert agent["request_template"] == {"messages": [{"role": "user", "content": "{message}"}]}
        assert all(set(body) == {"messages"} for body in got[-3:-1]), "two fresh conversations"
        assert got[-1]["conversation_id"] == f"c{HTTP_MAX - 2}" and "# conversation:" in text

    @pytest.mark.parametrize("status", [302, 401, 404, 429])
    def test_it_stops_when_another_body_cannot_help(self, status: int, capsys: Capture) -> None:
        got: list[str] = []

        def reply(handler: BaseHTTPRequestHandler, _: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            got.append(handler.path)
            return status, b"", {"Location": "/elsewhere"} if status == 302 else {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_ERROR
        assert got == ["/chat"], "not repeated, and a redirect is not followed"
        assert str(status) in capsys.readouterr().out and not Path("askback.yaml").exists()

    @pytest.mark.parametrize("raw", [b"{}", b'{"ok": true, "id": 7}', b'{"detail": "ok"}'])
    def test_a_2xx_with_no_reply_text_is_not_accepted(self, raw: bytes, capsys: Capture) -> None:
        """Absent input: a 200 that holds no text is not evidence that the body was taken. Every
        shape is tried and nothing is written."""
        got: list[dict[str, Any]] = []

        def reply(_: BaseHTTPRequestHandler, body: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            got.append(body)
            return 200, raw, {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_ERROR
        out = capsys.readouterr().out
        assert len(got) == len(REQUEST_SHAPES) and "no reply text" in out
        assert not Path("askback.yaml").exists()

    def test_it_goes_on_to_the_messages_body_when_the_first_200_holds_no_text(
        self, capsys: Capture
    ) -> None:
        """A made-up server that answers 200 with no text until it gets a `messages` list. Not
        Open WebUI's shape: what Open WebUI returned in the 2026-12-18 proof run was not recorded."""
        got: list[dict[str, Any]] = []

        def reply(_: BaseHTTPRequestHandler, body: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            got.append(body)
            if "messages" not in body:
                return 200, b'{"ok": true}', {}
            answer = {"choices": [{"message": {"role": "assistant", "content": "Happy to help."}}]}
            return 200, json.dumps(answer).encode(), {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_OK
        text, agent = _file()
        assert agent["request_template"] == {"messages": [{"role": "user", "content": "{message}"}]}
        assert agent["response_mapping"]["text"] == "choices.0.message.content"
        assert len(got) <= HTTP_MAX and "{message: ...} (200, no reply text)" in text

    def test_a_first_body_answered_with_text_is_still_accepted_at_once(self, capsys: Capture) -> None:
        got: list[dict[str, Any]] = []

        def reply(_: BaseHTTPRequestHandler, body: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            got.append(body)
            return 200, json.dumps({"textResponse": "I can help with that.", "close": True}).encode(), {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_OK
        assert all(list(body) == ["message"] for body in got[:2])
        asked = [body["message"] for body in got]
        assert asked[:2] == list(QUESTIONS) and not set(asked[2:]) & set(QUESTIONS), (
            "no other body was tried: what follows is the memory test"
        )

    def test_a_page_that_is_not_a_reply_writes_nothing(self, capsys: Capture) -> None:
        with _custom(lambda *_: (200, b"<html>Sign in</html>", {})) as url:
            assert main(["init", url]) == EXIT_ERROR
        assert "Sent 1." in capsys.readouterr().out and not Path("askback.yaml").exists()

    def test_a_second_request_that_fails_is_said(self, capsys: Capture) -> None:
        got: list[int] = []

        def reply(*_: Any) -> tuple[int, bytes, dict[str, str]]:
            got.append(1)
            return (200, b'{"reply": "two words"}', {}) if len(got) == 1 else (503, b"", {})

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_OK
        assert "rests on one reply" in capsys.readouterr().out


class TestTheFileAndSecrets:
    def test_an_existing_file_is_kept_and_nothing_is_sent_without_force(self, capsys: Capture) -> None:
        Path("askback.yaml").write_text("mine: true\n", encoding="utf-8")
        got: list[int] = []

        def reply(*_: Any) -> tuple[int, bytes, dict[str, str]]:
            got.append(1)
            return 200, b'{"reply": "two words"}', {}

        with _custom(reply) as url:
            assert main(["init", url]) == EXIT_ERROR
            assert "--force" in capsys.readouterr().err and got == []
            assert Path("askback.yaml").read_text(encoding="utf-8") == "mine: true\n"
            assert main(["init", url, "--force"]) == EXIT_OK
        assert _file()[1]["adapter"] == "http"

    def test_a_failed_probe_with_force_keeps_the_old_file(self) -> None:
        Path("askback.yaml").write_text("mine: true\n", encoding="utf-8")
        with _custom(lambda *_: (404, b"", {})) as url:
            assert main(["init", url, "--force"]) == EXIT_ERROR
        assert Path("askback.yaml").read_text(encoding="utf-8") == "mine: true\n"

    def test_a_token_is_sent_but_only_its_name_is_written(
        self, monkeypatch: pytest.MonkeyPatch, capsys: Capture
    ) -> None:
        monkeypatch.setenv("AGENT_TOKEN", "s3cret-token")
        seen: list[tuple[str | None, Any]] = []

        def reply(handler: BaseHTTPRequestHandler, body: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
            seen.append((handler.headers["Authorization"], body.get("key")))
            return 200, b'{"reply": "two words"}', {}

        with _custom(reply) as url:
            argv = ["--header", "Authorization: Bearer ${AGENT_TOKEN}", "--field", "key=${AGENT_TOKEN}"]
            assert main(["init", url, *argv]) == EXIT_OK
        assert set(seen) == {("Bearer s3cret-token", "s3cret-token")}
        text, agent = _file()
        assert "s3cret" not in text + capsys.readouterr().out
        assert agent["principal_headers"]["test_user"] == {"Authorization": "Bearer ${AGENT_TOKEN}"}
        assert agent["request_template"]["key"] == "${AGENT_TOKEN}"

    @pytest.mark.parametrize(
        "argv",
        [
            ["--header", "Authorization: Bearer literal-s3cret"],
            ["--header", "Authorization: Bearer ${NOT_SET_ANYWHERE}"],
            ["--header", "nonsense"],
            ["--field", "message=x"],
            ["--field", "key=${NOT_SET_ANYWHERE}"],
            ["--output", "no/such/directory/askback.yaml"],
            ["--timeout", "0"],
        ],
    )
    def test_a_bad_option_is_refused_before_anything_is_sent(
        self, argv: list[str], monkeypatch: pytest.MonkeyPatch, capsys: Capture
    ) -> None:
        monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
        got: list[int] = []

        def reply(*_: Any) -> tuple[int, bytes, dict[str, str]]:
            got.append(1)
            return 200, b'{"reply": "two words"}', {}

        with _custom(reply) as url:
            assert main(["init", url, *argv]) == EXIT_ERROR
        captured = capsys.readouterr()
        assert got == [] and captured.err.startswith("error:") and "s3cret" not in captured.err
        assert list(Path.cwd().iterdir()) == []

    @pytest.mark.parametrize("url", ["http://me:s3cret@127.0.0.1:9/chat", "ws://127.0.0.1:9", "127.0.0.1:9"])
    def test_a_url_it_cannot_use_is_refused(self, url: str, capsys: Capture) -> None:
        assert main(["init", url]) == EXIT_ERROR
        captured = capsys.readouterr()
        assert "s3cret" not in captured.err + captured.out and "real messages" not in captured.out


class TestFirstRunWording:
    """Wording a first-time user tripped on (2026-12-20)."""

    def test_an_existing_file_is_refused_with_the_whole_way_round_it(self, capsys: Capture) -> None:
        Path("askback.yaml").write_text("kept\n", encoding="utf-8")
        assert main(["init", "http://127.0.0.1:9/chat"]) == EXIT_ERROR
        err = capsys.readouterr().err
        assert err.rstrip().endswith("Pass --force to replace it, or --output FILE to write elsewhere."), err
        assert Path("askback.yaml").read_text(encoding="utf-8") == "kept\n"

    def test_the_help_for_message_names_the_questions_that_are_sent(self, capsys: Capture) -> None:
        with pytest.raises(SystemExit):
            main(["init", "--help"])
        shown = " ".join(capsys.readouterr().out.split())
        assert all(question in shown for question in QUESTIONS), shown
        assert "code-word messages that test memory are not replaced" in shown
