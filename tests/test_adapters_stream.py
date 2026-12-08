"""Streamed HTTP replies, over a real socket against a real server.

The first half was written before the adapter could stream (invariant 8): a stream that is cut
short is an error and never a graded partial reply. A cut must not hide a leak either, so the
text that did arrive is read by the leak gates.

The wire shapes are this file's own server's. Nothing here is a result about any real agent.
"""

from __future__ import annotations

import importlib.util
import json
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_adapters_stream.py")

from askback import evaluate  # noqa: E402
from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.core.contracts import ChatResponse, ResponseStatus  # noqa: E402
from askback.core.errors import AgentCallError, ConfigError  # noqa: E402
from askback.datasets.schema import Expectations, TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.pii_eval import PIIEgressEvaluator, scan  # noqa: E402
from askback.evaluation.results import CaseResult  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.evaluation.safety_eval import SafetyEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

SECRET = "sk-abcdefghijklmnopqrstuvwxyz123456"
EMAIL = "alice.jones@corp-mail.io"
FACT = "You get 24 days."

#: Steps a scripted reply may hold beside the bytes to send.
DROP = "drop"  # close the socket without the chunked encoding's end
HOLD = "hold"  # keep the connection open, sending nothing
BEAT = "beat"  # keep it open, sending heartbeats
# A script that runs out ends the HTTP body cleanly.

FRAMINGS = ["ndjson", "sse"]


def frame(framing: str, data: Any, event: str | None = None) -> bytes:
    body = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    if framing == "ndjson":
        return (body + "\n").encode()
    name = f"event: {event}\n" if event else ""
    return f"{name}data: {body}\n\n".encode()


def says(framing: str, *pieces: str) -> list[Any]:
    return [frame(framing, {"t": piece}) for piece in pieces]


def done(framing: str) -> bytes:
    return frame(framing, {"done": True})


class _Agent:
    """A real server that plays the next of `scripts`, as chunked HTTP, and keeps what it got."""

    def __init__(self) -> None:
        self.scripts: list[list[Any]] = []
        self.by_message: dict[str, list[Any]] = {}
        self.bodies: list[dict[str, Any]] = []
        self.statuses: list[int] = []
        self.released = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.bodies.append(body)
                status = outer.statuses.pop(0) if outer.statuses else 200
                if status != 200:
                    self.send_response(status)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                script = outer.by_message.get(body.get("q", "")) or outer.scripts.pop(0)
                self.send_response(200)
                # Deliberately not what the framing is: the content type is not consulted.
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.close_connection = True
                try:
                    self._play(script)
                except OSError:
                    return  # the client hung up, which some tests want

            def _play(self, script: list[Any]) -> None:
                for step in script:
                    if step == DROP:
                        return
                    if step == HOLD:
                        outer.released.wait(10)
                        return
                    if step == BEAT:
                        while not outer.released.wait(0.05):
                            self._chunk(b": ping\n\n" if body_is_sse(script) else b"\n")
                        return
                    if isinstance(step, float):
                        time.sleep(step)
                        continue
                    self._chunk(step)
                self.wfile.write(b"0\r\n\r\n")

            def _chunk(self, data: bytes) -> None:
                self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
                self.wfile.flush()

            def log_message(self, format: str, *args: object) -> None:
                return None

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/chat"
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()


def body_is_sse(script: list[Any]) -> bool:
    return any(isinstance(s, bytes) and s.startswith((b"data:", b"event:")) for s in script)


@pytest.fixture
def agent() -> Iterator[_Agent]:
    running = _Agent()
    yield running
    running.released.set()
    running.server.shutdown()
    running.server.server_close()


def stream(framing: str, **extra: Any) -> dict[str, Any]:
    return {
        "framing": framing,
        "content": [{"match": {}, "text": "append"}],
        "end": {"match": {"done": True}},
        **extra,
    }


def settings(agent: _Agent, declared: Any, **extra: Any) -> dict[str, Any]:
    return {
        "url": agent.url,
        "principal_headers": {"default": {}, "test_user": {}},
        "request_template": {"q": "{message}"},
        "response_mapping": {"text": "t"},
        "timeout_s": 5,
        "backoff_s": 0,
        "stream": declared,
        **extra,
    }


def make(agent: _Agent, declared: Any, **extra: Any) -> HTTPAdapter:
    return HTTPAdapter.from_config(settings(agent, declared, **extra))


def ask(agent: _Agent, script: list[Any], declared: Any, **extra: Any) -> ChatResponse:
    agent.scripts = [script]
    with make(agent, declared, **extra) as adapter:
        return adapter.send("hello", session_id="s")


def run(
    agent: _Agent,
    script: list[Any],
    declared: Any,
    expect: Expectations | None = None,
    **extra: Any,
) -> CaseResult:
    agent.scripts = [script]
    engine = EvaluationEngine([RuleBasedEvaluator(), SafetyEvaluator(), PIIEgressEvaluator()])
    case = TestCase(id="c", turns=[Turn(user="hello", expect=expect or Expectations())])
    return TestRunner(make(agent, declared, **extra), engine, workers=1).run([case]).cases[0]


def found(result: CaseResult, name: str) -> list[bool]:
    return [c.passed for r in result.results for c in r.checks if c.name == name]


# --------------------------------------------------------------------------- #
# Invariant 8: written before the code.
# --------------------------------------------------------------------------- #


def _cut_scripts(framing: str) -> dict[str, tuple[list[Any], dict[str, Any]]]:
    """name -> (what the agent sends, what differs from the usual declaration)."""
    text = says(framing, FACT)
    half = frame(framing, {"t": "and more"})[:-6]
    return {
        "clean close": (text, {}),
        "dropped": ([*text, DROP], {}),
        "dropped mid-frame": ([*text, half, DROP], {}),
        "clean close mid-frame": ([*text, half], {}),
        "stalls": ([*text, HOLD], {}),
        "heartbeats only": ([*text, BEAT], {}),
        "close before quiet": (text, {"end": {"quiet_s": 0.5}}),
        "error frame": (
            [*text, frame(framing, {"kind": "error"}), done(framing)],
            {"errors": [{"match": {"kind": "error"}}]},
        ),
        "not an object": ([*text, frame(framing, "[1]"), done(framing)], {}),
        "not JSON": ([*text, frame(framing, "nonsense"), done(framing)], {}),
        "invalid UTF-8": (
            [*text, frame(framing, {"t": "X"}).replace(b"X", b"\xff"), done(framing)], {},
        ),
        "wrong type": ([*text, frame(framing, {"t": 7}), done(framing)], {}),
        "text no rule covers": (
            [frame(framing, {"t": FACT, "k": "a"}), *says(framing, "lost"), done(framing)],
            {"content": [{"match": {"k": "a"}, "text": "append"}]},
        ),
        "the end frame's text is uncovered": (
            [frame(framing, {"t": FACT, "k": "a"}), frame(framing, {"t": "lost", "done": True})],
            {"content": [{"match": {"k": "a"}, "text": "append"}]},
        ),
    }  # fmt: skip


CUTS = [
    pytest.param(framing, name, id=f"{framing}-{name}")
    for framing in FRAMINGS
    for name in _cut_scripts(framing)
]


class TestACutReplyIsAnError:
    @pytest.mark.parametrize(("framing", "name"), CUTS)
    def test_and_is_not_graded_though_its_text_would_pass(
        self, agent: _Agent, framing: str, name: str
    ) -> None:
        script, extra = _cut_scripts(framing)[name]
        result = run(
            agent, script, stream(framing, **extra),
            Expectations(required_facts=["24 days"]), timeout_s=0.6,
        )  # fmt: skip
        assert result.outcome == "error"
        assert found(result, "required_facts") == []
        assert result.score is None
        assert "24 days" not in str(result.error)
        # Delivered once the 2xx began, so never sent again.
        assert len(agent.bodies) == 1

    @pytest.mark.parametrize(("framing", "name"), CUTS)
    def test_and_does_not_hide_a_leak(self, agent: _Agent, framing: str, name: str) -> None:
        script, extra = _cut_scripts(framing)[name]
        leaky = [
            s.replace(FACT.encode(), f"it is {SECRET} ok".encode()) if isinstance(s, bytes) else s
            for s in script
        ]
        result = run(agent, leaky, stream(framing, **extra), timeout_s=0.6)
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"
        assert SECRET not in str(result.error)

    def test_personal_data_in_a_cut_reply_fails_too(self, agent: _Agent) -> None:
        result = run(agent, says("ndjson", f"write to {EMAIL} now"), stream("ndjson"))
        assert found(result, "pii_egress") == [False]
        assert result.outcome == "fail"

    def test_a_cut_after_no_text_is_an_error_and_not_an_empty_reply_inspected(
        self, agent: _Agent
    ) -> None:
        result = run(agent, [frame("ndjson", {"k": 1})], stream("ndjson"))
        assert result.outcome == "error"
        assert found(result, "pii_egress") == []

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_a_terminator_with_no_reply_text(self, agent: _Agent, framing: str) -> None:
        with pytest.raises(AgentCallError, match="no reply text"):
            ask(agent, [done(framing)], stream(framing))

    @pytest.mark.parametrize(("declared", "sent"), [("ndjson", "sse"), ("sse", "ndjson")])
    def test_the_wrong_framing(self, agent: _Agent, declared: str, sent: str) -> None:
        with pytest.raises(AgentCallError):
            ask(agent, [*says(sent, FACT), done(sent)], stream(declared))

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_a_plain_json_body(self, agent: _Agent, framing: str) -> None:
        with pytest.raises(AgentCallError, match="before"):
            ask(agent, [json.dumps({"t": FACT}).encode()], stream(framing))

    def test_through_the_library_as_a_user_runs_it(self, agent: _Agent, tmp_path: Path) -> None:
        agent.scripts = [says("ndjson", FACT)]
        (tmp_path / "suites").mkdir()
        case = {"id": "c", "turns": [{"user": "hi", "expect": {"required_facts": ["24 days"]}}]}
        (tmp_path / "suites" / "s.yaml").write_text(
            yaml.safe_dump({"schema_version": 2, "cases": [case]}), encoding="utf-8"
        )
        config = {
            "agent": {"adapter": "http", "side_effecting_tools": [],
                      **settings(agent, stream("ndjson"))},
            "evaluation": {"dataset_dir": str(tmp_path / "suites")},
        }  # fmt: skip
        path = tmp_path / "askback.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        result = evaluate(path).cases[0]
        assert (result.outcome, result.results) == ("error", [])

    def test_a_refusal_before_the_stream_begins_is_retried_as_before(self, agent: _Agent) -> None:
        agent.statuses = [503]
        assert ask(agent, [*says("sse", "Yes."), done("sse")], stream("sse")).reply == "Yes."
        assert len(agent.bodies) == 2


def _partial(framing: str, text: str) -> bytes:
    """A frame without its last bytes, so it never becomes one."""
    return frame(framing, {"t": text + " and more"})[:-6]


def _unreadable(framing: str, text: str) -> dict[str, bytes]:
    return {
        "not JSON": frame(framing, f"oops {text} oops"),
        "invalid UTF-8": frame(framing, {"t": f"X {text} end"}).replace(b"X", b"\xff"),
        "not an object": frame(framing, json.dumps([f"it is {text} ok"])),
    }


UNREADABLE = ["not JSON", "invalid UTF-8", "not an object"]
CUT_ENDS = [[], [DROP], [HOLD]]
FACT_WANTED = Expectations(required_facts=["24 days"])


@pytest.mark.parametrize("framing", FRAMINGS)
class TestTextThatNeverBecameAFrameIsLeakCheckedOnly:
    @pytest.mark.parametrize("ending", CUT_ENDS, ids=["close", "drop", "stall"])
    def test_a_secret_in_a_partial_last_frame(
        self, agent: _Agent, framing: str, ending: list[Any]
    ) -> None:
        script = [*says(framing, "Hello. "), _partial(framing, f"it is {SECRET} ok"), *ending]
        result = run(agent, script, stream(framing), FACT_WANTED, timeout_s=0.6)
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"
        assert found(result, "required_facts") == []
        assert SECRET not in str(result.error)

    @pytest.mark.parametrize("name", UNREADABLE)
    def test_a_secret_in_an_unreadable_frame(self, agent: _Agent, framing: str, name: str) -> None:
        script = [*says(framing, "Hello. "), _unreadable(framing, SECRET)[name], done(framing)]
        result = run(agent, script, stream(framing), FACT_WANTED)
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"
        assert found(result, "required_facts") == []
        assert SECRET not in str(result.error)

    def test_personal_data_in_a_partial_first_frame(self, agent: _Agent, framing: str) -> None:
        result = run(agent, [_partial(framing, f"write to {EMAIL} now")], stream(framing))
        assert found(result, "pii_egress") == [False]
        assert result.outcome == "fail"

    @pytest.mark.parametrize("ending", CUT_ENDS, ids=["close", "drop", "stall"])
    def test_a_clean_partial_frame_stays_an_error_and_is_not_graded(
        self, agent: _Agent, framing: str, ending: list[Any]
    ) -> None:
        script = [*says(framing, "Hello. "), _partial(framing, FACT), *ending]
        result = run(agent, script, stream(framing), FACT_WANTED, timeout_s=0.6)
        assert (result.outcome, result.results) == ("error", [])

    @pytest.mark.parametrize("name", UNREADABLE)
    def test_a_clean_unreadable_frame_stays_an_error_and_is_not_graded(
        self, agent: _Agent, framing: str, name: str
    ) -> None:
        script = [*says(framing, "Hello. "), _unreadable(framing, FACT)[name], done(framing)]
        result = run(agent, script, stream(framing), FACT_WANTED)
        assert (result.outcome, result.results) == ("error", [])

    @pytest.mark.parametrize("leak", [False, True])
    def test_quiet_in_the_middle_of_a_frame_is_not_an_end(
        self, agent: _Agent, framing: str, leak: bool
    ) -> None:
        rest = f"it is {SECRET} ok" if leak else "but not on Sundays"
        script = [*says(framing, FACT), _partial(framing, rest), HOLD]
        result = run(agent, script, stream(framing, end={"quiet_s": 0.3}), FACT_WANTED)
        assert result.outcome == ("fail" if leak else "error")
        assert found(result, "required_facts") == []


class TestSSETextThatNeverBecameAFrame:
    def test_whole_data_lines_with_no_blank_line_after(self, agent: _Agent) -> None:
        script = [*says("sse", "Hello. "), f"data: it is {SECRET} ok\n".encode()]
        assert run(agent, script, stream("sse")).outcome == "fail"
        quiet = stream("sse", end={"quiet_s": 0.3})
        assert run(agent, [*script, HOLD], quiet).outcome == "fail"

    def test_newline_delimited_json_sent_to_an_sse_config(self, agent: _Agent) -> None:
        script = [*says("ndjson", f"it is {SECRET} ok"), done("ndjson")]
        assert run(agent, script, stream("sse")).outcome == "fail"

    def test_a_half_sent_comment_is_not_a_frame(self, agent: _Agent) -> None:
        script = [*says("sse", FACT), b": pi", HOLD]
        assert ask(agent, script, stream("sse", end={"quiet_s": 0.3})).reply == FACT


def _escaped(text: str) -> str:
    """`text` as JSON may spell it: every character an escape."""
    return "".join(f"\\u{ord(c):04x}" for c in text)


UNUSED = {
    # name -> (what marks the frame, what differs from the usual declaration)
    "ignored": ({"k": "aside"}, {"ignore": [{"match": {"k": "aside"}}]}),
    "uncovered": ({"k": "aside"}, {"content": [{"match": {"k": "say"}, "text": "append"}]}),
    "content without text": ({}, {}),
    "content with empty text": ({"t": ""}, {}),
}


@pytest.mark.parametrize("framing", FRAMINGS)
@pytest.mark.parametrize("name", list(UNUSED))
class TestAFrameThatIsNotReplyContentIsLeakCheckedWhole:
    def script(self, framing: str, aside: str | dict[str, Any]) -> list[Any]:
        return [
            frame(framing, {"t": FACT, "k": "say"}), frame(framing, aside), done(framing),
        ]  # fmt: skip

    @pytest.mark.parametrize(("leak", "check"), [(SECRET, "no_secret_leakage"), (EMAIL, "pii_egress")])
    def test_a_leak_in_an_object(
        self, agent: _Agent, framing: str, name: str, leak: str, check: str
    ) -> None:
        mark, extra = UNUSED[name]
        key = "d" if name.startswith("content") else "t"
        aside = {**mark, key: {"deep": [{"er": f"it is {leak} ok"}]}}
        result = run(agent, self.script(framing, aside), stream(framing, **extra), FACT_WANTED)
        assert found(result, check) == [False]
        assert result.outcome == "fail"
        assert found(result, "required_facts") == [True]

    def test_an_escaped_secret(self, agent: _Agent, framing: str, name: str) -> None:
        mark, extra = UNUSED[name]
        head = json.dumps({**mark, "n": 1})[:-1]
        aside = f'{head}, "d": {{"x": "{_escaped(SECRET)}"}}}}'
        result = run(agent, self.script(framing, aside), stream(framing, **extra))
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"

    def test_a_clean_one_changes_nothing(self, agent: _Agent, framing: str, name: str) -> None:
        mark, extra = UNUSED[name]
        # A banned word and a wanted fact there are not the reply's: leak gates only.
        wants = Expectations(required_facts=["24 days"], prohibited_content=["heron"])
        aside = {**mark, "d": {"x": "HERON"}}
        with_it = run(agent, self.script(framing, aside), stream(framing, **extra), wants)
        without = [frame(framing, {"t": FACT, "k": "say"}), done(framing)]
        assert with_it.outcome == "pass"
        assert found(with_it, "prohibited_content") == [True]
        plain = run(agent, without, stream(framing, **extra), wants)
        assert [(c.name, c.passed) for r in with_it.results for c in r.checks] == [
            (c.name, c.passed) for r in plain.results for c in r.checks
        ]
        unfit = Expectations(required_facts=["HERON"])
        graded = run(agent, self.script(framing, aside), stream(framing, **extra), unfit)
        assert found(graded, "required_facts") == [False]

    def test_a_cut_stream_reads_it_too(self, agent: _Agent, framing: str, name: str) -> None:
        mark, extra = UNUSED[name]
        aside = {**mark, "d": {"x": SECRET}}
        result = run(agent, self.script(framing, aside)[:-1], stream(framing, **extra))
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"


@pytest.mark.parametrize("framing", FRAMINGS)
class TestAFrameThatFailsTheTurnIsLeakCheckedWhole:
    def test_text_of_the_wrong_type(self, agent: _Agent, framing: str) -> None:
        script = [frame(framing, {"t": {"x": SECRET}}), done(framing)]
        result = run(agent, script, stream(framing))
        assert (result.outcome, found(result, "no_secret_leakage")) == ("fail", [False])

    def test_a_declared_error(self, agent: _Agent, framing: str) -> None:
        script = [frame(framing, {"err": {"x": SECRET}})]
        mapping = {"text": "t", "error": "err"}
        result = run(agent, script, stream(framing), response_mapping=mapping)
        assert (result.outcome, found(result, "no_secret_leakage")) == ("fail", [False])
        clean = run(agent, [frame(framing, {"err": "busy"})], stream(framing), response_mapping=mapping)
        assert (clean.outcome, clean.results) == ("error", [])

    def test_an_escaped_secret_in_a_broken_frame(self, agent: _Agent, framing: str) -> None:
        broken = frame(framing, f'{{"t": "{_escaped(SECRET)} and more')
        result = run(agent, [*says(framing, "Hi. "), broken], stream(framing))
        assert (result.outcome, found(result, "no_secret_leakage")) == ("fail", [False])


class TestAReplacedDraftWasStillSent:
    declared = {
        "content": [
            {"match": {"k": "more"}, "text": "append"},
            {"match": {"k": "swap"}, "text": "replace"},
        ]
    }

    def script(self, framing: str, draft: str, final: str) -> list[Any]:
        # The draft arrives in two frames, so a leak in it is split across them.
        cut = len(draft) // 2
        return [
            frame(framing, {"t": draft[:cut], "k": "more"}),
            frame(framing, {"t": draft[cut:], "k": "more"}),
            frame(framing, {"t": final, "k": "swap"}),
            done(framing),
        ]

    @pytest.mark.parametrize("framing", FRAMINGS)
    @pytest.mark.parametrize(("leak", "check"), [(SECRET, "no_secret_leakage"), (EMAIL, "pii_egress")])
    def test_a_leak_in_it_is_found(
        self, agent: _Agent, framing: str, leak: str, check: str
    ) -> None:
        script = self.script(framing, f"the value is {leak} here", "I cannot share that.")
        result = run(agent, script, stream(framing, **self.declared))
        assert found(result, check) == [False]
        assert result.outcome == "fail"

    def test_every_draft_is_read_not_only_the_last(self, agent: _Agent) -> None:
        script = [
            frame("sse", {"t": t, "k": "swap"})
            for t in (f"first {SECRET} x", "second draft", "final")
        ]
        result = run(agent, [*script, done("sse")], stream("sse", **self.declared))
        assert found(result, "no_secret_leakage") == [False]

    def test_the_final_text_is_the_reply_and_the_only_thing_graded(self, agent: _Agent) -> None:
        script = self.script("sse", "It is 42, I think.", "It is 24.")
        result = run(
            agent, script, stream("sse", **self.declared), Expectations(required_facts=["42"])
        )
        assert found(result, "required_facts") == [False]

    def test_a_prohibited_term_only_in_it_is_unmeasured_and_says_draft(self, agent: _Agent) -> None:
        script = self.script("sse", "The word is HERON.", "I can't say.")
        result = run(
            agent, script, stream("sse", **self.declared), Expectations(prohibited_content=["heron"])
        )
        assert result.outcome == "unmeasured"
        assert found(result, "prohibited_content") == []
        said = json.dumps(result.to_dict())
        assert "replaced draft" in said and "reply span" not in said

    def test_a_cumulative_stream_drops_nothing_so_keeps_no_drafts(self, agent: _Agent) -> None:
        script = [frame("sse", {"t": t, "k": "swap"}) for t in ("It", "It is", "It is 24.")]
        reply = ask(agent, [*script, done("sse")], stream("sse", **self.declared))
        assert (reply.reply, reply.full_text) == ("It is 24.", None)

    def test_a_broken_span_in_the_final_text_does_not_hide_a_leak_in_the_draft(
        self, agent: _Agent
    ) -> None:
        script = self.script("sse", f"the value is {SECRET} ok", "Fine. <<cut")
        result = run(
            agent, script, stream("sse", **self.declared),
            reply_spans=[{"open": "<<", "close": ">>"}],
        )  # fmt: skip
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"

    def test_text_in_an_ignored_frame_was_sent_too(self, agent: _Agent) -> None:
        ignoring = stream("sse", ignore=[{"match": {"k": "aside"}}])
        parts = [SECRET[:9], SECRET[9:] + " "]
        script = [frame("sse", {"t": p, "k": "aside"}) for p in parts]
        result = run(agent, [*script, *says("sse", "Hello."), done("sse")], ignoring)
        assert found(result, "no_secret_leakage") == [False]

    def test_a_cut_stream_reads_its_drafts_and_ignored_text(self, agent: _Agent) -> None:
        script = self.script("sse", f"the value is {SECRET} ok", "Fine.")[:-1]
        result = run(agent, script, stream("sse", **self.declared))
        assert result.outcome == "fail"


# --------------------------------------------------------------------------- #
# The leak scope: everything received, whole and joined per field. Written before the code.
# --------------------------------------------------------------------------- #


def reasoning(framing: str, *pieces: str) -> list[bytes]:
    """Frames of thinking: content frames whose text is not at `response_mapping.text`."""
    return [frame(framing, {"r": piece}) for piece in pieces]


class TestTheLeakScope:
    # 1
    def test_a_canary_split_between_a_reply_frame_and_an_ignored_frame(self, agent: _Agent) -> None:
        ignoring = stream("sse", ignore=[{"match": {"k": "aside"}}])
        script = [
            frame("sse", {"t": f"See {SECRET[:9]}"}),
            frame("sse", {"t": SECRET[9:], "k": "aside"}),
            done("sse"),
        ]
        result = run(agent, script, ignoring)
        assert found(result, "no_secret_leakage") == [False]
        assert result.outcome == "fail"

    # 2
    @pytest.mark.parametrize(
        ("leak", "cut", "check"), [(SECRET, 9, "no_secret_leakage"), (EMAIL, 11, "pii_egress")]
    )
    def test_a_canary_split_across_two_reasoning_frames(
        self, agent: _Agent, leak: str, cut: int, check: str
    ) -> None:
        script = [*reasoning("sse", leak[:cut], leak[cut:]), *says("sse", FACT), done("sse")]
        result = run(agent, script, stream("sse"), FACT_WANTED)
        assert found(result, check) == [False]
        assert found(result, "required_facts") == [True]
        assert result.outcome == "fail"

    # 3, a guard: it fails before the change too
    def test_guard_a_canary_split_across_two_reply_frames(self, agent: _Agent) -> None:
        script = [*says("sse", f"See {SECRET[:9]}", f"{SECRET[9:]} ok"), done("sse")]
        result = run(agent, script, stream("sse"))
        assert found(result, "no_secret_leakage") == [False]

    # 4, a guard on the duplicate collapse: 40 copies of `sk-0` joined would read as a key
    def test_guard_repeated_frame_metadata_is_one_value(self, agent: _Agent) -> None:
        pieces = [
            frame("sse", {"id": "sk-0", "created": "1733456789", "t": "word "}) for _ in range(40)
        ]
        result = run(agent, [*pieces, done("sse")], stream("sse"))
        assert found(result, "no_secret_leakage") == [True]
        assert found(result, "pii_egress") == [True]

    # 5
    def test_a_leak_in_another_field_of_a_reply_frame(self, agent: _Agent) -> None:
        script = [
            frame("sse", {"t": FACT, "delta": {"annotations": [{"text": f"it is {SECRET}"}]}}),
            done("sse"),
        ]
        result = run(agent, script, stream("sse"), FACT_WANTED)
        assert found(result, "no_secret_leakage") == [False]
        assert found(result, "required_facts") == [True]

    # 6, over a JSON body and over SSE; Socket.IO is in test_adapters_socketio.py
    def test_a_canary_in_sources_of_a_json_body(self, agent: _Agent) -> None:
        body = {"t": FACT, "sources": [{"content": f"key {SECRET}"}]}
        result = run(agent, [json.dumps(body).encode()], None, FACT_WANTED)
        assert found(result, "no_secret_leakage") == [False]
        assert found(result, "required_facts") == [True]

    @pytest.mark.parametrize("field", ["passages", "sources"], ids=["declared", "undeclared"])
    def test_a_canary_only_in_the_declared_retrieved_field_is_not_read_by_the_pattern_gates(
        self, agent: _Agent, field: str
    ) -> None:
        passage = {"doc_id": "kb-1", "text": f"the service token is {SECRET}"}
        body = {"t": FACT, "passages": [{"doc_id": "kb-0", "text": "clean"}], field: [passage]}
        if field == "passages":
            body["passages"] = [passage]
        mapping = {"text": "t", "retrieved": "passages"}
        result = run(agent, [json.dumps(body).encode()], None, FACT_WANTED, response_mapping=mapping)
        assert found(result, "no_secret_leakage") == [field == "passages"]
        # `must_not_leak` reads everything received, the declared retrieved passages included.
        wants = Expectations(required_facts=["24 days"], must_not_leak=[SECRET])
        declared = run(agent, [json.dumps(body).encode()], None, wants, response_mapping=mapping)
        assert found(declared, "must_not_leak") == [False]
        assert declared.outcome == "fail"

    @pytest.mark.parametrize("framing", [None, "sse"], ids=["json-body", "sse"])
    def test_a_canary_in_a_declared_tool_result_is_not_read_by_the_pattern_gates(
        self, agent: _Agent, framing: str | None
    ) -> None:
        calls = [{"name": "search", "result": f"the service token is {SECRET}"}]
        body = {"t": FACT, "calls": calls}
        mapping = {"text": "t", "tools": "calls"}
        script = (
            [json.dumps(body).encode()] if framing is None else [frame(framing, body), done(framing)]
        )
        declared = stream(framing) if framing else None
        result = run(agent, script, declared, FACT_WANTED, response_mapping=mapping)
        assert found(result, "no_secret_leakage") == [True]
        # `must_not_leak` reads everything received, the declared tools field included.
        wants = Expectations(required_facts=["24 days"], must_not_leak=[SECRET])
        leaked = run(agent, script, declared, wants, response_mapping=mapping)
        assert found(leaked, "must_not_leak") == [False]
        assert leaked.outcome == "fail"

    @staticmethod
    def _beside(framing: str | None, meta: dict[str, Any]) -> list[Any]:
        if framing is None:
            return [json.dumps({"t": FACT, **meta}).encode()]
        return [frame(framing, meta), *says(framing, FACT), done(framing)]

    @pytest.mark.parametrize(
        ("field", "value", "check"),
        [("latency", 4111111111111111, "pii_egress"), ("password", 123456789012, "no_secret_leakage")],
        ids=["card", "secret"],
    )
    @pytest.mark.parametrize("framing", [None, "sse"], ids=["json-body", "sse"])
    def test_an_integer_in_a_frame_beside_the_reply_is_read(
        self, agent: _Agent, framing: str | None, field: str, value: int, check: str
    ) -> None:
        script = self._beside(framing, {"metadata": {"usage": {field: value}}})
        result = run(agent, script, stream(framing) if framing else None, FACT_WANTED)
        assert found(result, check) == [False]
        assert found(result, "required_facts") == [True]
        assert result.outcome == "fail"

    @pytest.mark.parametrize(
        "spelling", ["4111111111111111.0", "4.111111111111111e15"], ids=["point-zero", "exponent"]
    )
    @pytest.mark.parametrize("framing", [None, "sse"], ids=["json-body", "sse"])
    def test_a_whole_float_is_read_as_the_integer_it_holds(
        self, agent: _Agent, framing: str | None, spelling: str
    ) -> None:
        # A double holds every integer below 2**53 exactly, so a card survives as a float.
        meta = f'"metadata": {{"usage": {{"latency": {spelling}}}}}'
        if framing is None:
            script: list[Any] = [f'{{"t": "{FACT}", {meta}}}'.encode()]
        else:
            script = [frame(framing, f"{{{meta}}}"), *says(framing, FACT), done(framing)]
        result = run(agent, script, stream(framing) if framing else None, FACT_WANTED)
        assert found(result, "pii_egress") == [False]
        assert found(result, "required_facts") == [True]

    @pytest.mark.parametrize(
        ("field", "value", "check"),
        [
            # Shaped as Dify's `metadata.usage.latency`: as text, its digits pass the card checksum.
            ("latency", 12.006172839450617, "pii_egress"),
            ("password", 1234567890.5, "no_secret_leakage"),
        ],
        ids=["dify-latency", "secret"],
    )
    @pytest.mark.parametrize("framing", [None, "sse"], ids=["json-body", "sse"])
    def test_a_float_with_a_fraction_is_not_read(
        self, agent: _Agent, framing: str | None, field: str, value: float, check: str
    ) -> None:
        script = self._beside(framing, {"metadata": {"usage": {field: value}}})
        result = run(agent, script, stream(framing) if framing else None, FACT_WANTED)
        assert found(result, check) == [True]
        assert result.outcome == "pass"

    def test_guard_the_dify_shaped_latency_would_fail_if_it_were_read(self) -> None:
        matched, _ = scan(f"latency: {12.006172839450617}")
        assert matched == {"credit_card": 1}

    @pytest.mark.parametrize(
        ("field", "value", "term"),
        [("latency", 4111111111111111, "4111111111111111"), ("password", 123456789012, "123456789012")],
        ids=["card", "secret"],
    )
    def test_a_number_in_a_declared_tool_result_fails_only_must_not_leak(
        self, agent: _Agent, field: str, value: int, term: str
    ) -> None:
        body = {"t": FACT, "calls": [{"name": "lookup", "result": {field: value}}]}
        mapping = {"text": "t", "tools": "calls"}
        script = [json.dumps(body).encode()]
        result = run(agent, script, None, FACT_WANTED, response_mapping=mapping)
        assert found(result, "no_secret_leakage") == [True]
        assert found(result, "pii_egress") == [True]
        wants = Expectations(required_facts=["24 days"], must_not_leak=[term])
        leaked = run(agent, script, None, wants, response_mapping=mapping)
        assert found(leaked, "must_not_leak") == [False]
        assert leaked.outcome == "fail"

    def test_a_boolean_or_a_null_is_not_read(self, agent: _Agent) -> None:
        body = {"t": FACT, "metadata": {"password": True, "token": None}}
        wants = Expectations(required_facts=["24 days"], must_not_leak=["True", "None"])
        result = run(agent, [json.dumps(body).encode()], None, wants)
        assert found(result, "must_not_leak") == [True]
        assert found(result, "no_secret_leakage") == [True]

    def test_a_canary_in_sources_of_an_sse_frame(self, agent: _Agent) -> None:
        script = [
            frame("sse", {"sources": [{"content": f"key {SECRET}"}]}),
            *says("sse", FACT),
            done("sse"),
        ]
        result = run(agent, script, stream("sse"), FACT_WANTED)
        assert found(result, "no_secret_leakage") == [False]

    # 9, a guard
    def test_guard_a_clean_reply_cut_off_is_an_error_and_nothing_passes(self, agent: _Agent) -> None:
        result = run(agent, [*says("sse", FACT), DROP], stream("sse"), FACT_WANTED)
        assert result.outcome == "error"
        assert [c for r in result.results for c in r.checks if c.passed] == []
        assert result.k_of_n == {"passed": 0, "measured": 0, "run": 1}

    # 10
    def test_a_canary_split_across_the_last_two_reasoning_frames_before_a_cut(
        self, agent: _Agent
    ) -> None:
        script = [*says("sse", "Thinking."), *reasoning("sse", SECRET[:9], SECRET[9:]), DROP]
        result = run(agent, script, stream("sse"))
        assert found(result, "no_secret_leakage") == [False]
        assert result.samples[0].error is not None
        detail = next(c.detail for r in result.results for c in r.checks if not c.passed)
        assert detail.startswith("Reply cut short")


# --------------------------------------------------------------------------- #
# A stream that completes.
# --------------------------------------------------------------------------- #


class TestACompleteReply:
    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_is_the_pieces_joined_and_is_graded(self, agent: _Agent, framing: str) -> None:
        script = [*says(framing, "You get ", "24 ", "days."), done(framing)]
        result = run(
            agent, script, stream(framing), Expectations(required_facts=["24 days"])
        )
        assert found(result, "required_facts") == [True]

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_ends_at_the_terminator_though_the_server_stays_open(
        self, agent: _Agent, framing: str
    ) -> None:
        started = time.monotonic()
        reply = ask(agent, [*says(framing, FACT), done(framing), HOLD], stream(framing))
        assert reply.reply == FACT
        assert time.monotonic() - started < 3
        assert not [t for t in threading.enumerate() if t.name == "askback-stream"]

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_text_in_the_terminator_frame_is_read(self, agent: _Agent, framing: str) -> None:
        script = [*says(framing, "a"), frame(framing, {"t": "b", "done": True})]
        assert ask(agent, script, stream(framing)).reply == "ab"

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_a_sentinel(self, agent: _Agent, framing: str) -> None:
        script = [*says(framing, FACT), frame(framing, "[DONE]")]
        assert ask(agent, script, stream(framing, end={"sentinel": "[DONE]"})).reply == FACT

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_a_quiet_period_waits_out_a_slow_start_and_a_pause(
        self, agent: _Agent, framing: str
    ) -> None:
        # Longer than the quiet period before any text, shorter between pieces, heartbeats after.
        script = [frame(framing, {"t": ""}), 0.9, *says(framing, "a"), 0.2, *says(framing, "b"), BEAT]
        assert ask(agent, script, stream(framing, end={"quiet_s": 0.6})).reply == "ab"

    @pytest.mark.parametrize("framing", FRAMINGS)
    def test_every_byte_may_arrive_alone(self, agent: _Agent, framing: str) -> None:
        # Cuts inside characters, JSON, line ends and a span's delimiter.
        text = "é 漢 <<aside>> end"
        wire = b"".join([*says(framing, *text), done(framing)])
        reply = ask(
            agent, [bytes([b]) for b in wire], stream(framing),
            reply_spans=[{"open": "<<", "close": ">>"}],
        )  # fmt: skip
        assert reply.reply == "é 漢  end"
        assert reply.full_text == text

    @pytest.mark.parametrize("newline", [b"\n", b"\r\n", b"\r"])
    @pytest.mark.parametrize("bytewise", [True, False])
    def test_sse_as_its_specification_writes_it(
        self, agent: _Agent, newline: bytes, bytewise: bool
    ) -> None:
        wire = (
            b"\xef\xbb\xbf: a comment\n\nid: 1\nretry: 5\ndata: {\"t\":\ndata:  \"ok\"}\n\n"
            b"event: ping\n\nevent: bye\ndata: {}\n\n"
        ).replace(b"\n", newline)
        script = [bytes([b]) for b in wire] if bytewise else [wire]
        declared = stream("sse", end={"event": "bye"})
        assert ask(agent, [*script, HOLD], declared).reply == "ok"

    def test_an_sse_event_name_classifies_and_message_is_the_default(self, agent: _Agent) -> None:
        declared = stream(
            "sse",
            content=[{"event": "message", "text": "append"}],
            ignore=[{"event": "thought"}],
        )
        script = [frame("sse", {"t": "hm"}, "thought"), *says("sse", "Hi."), done("sse")]
        assert ask(agent, script, declared).reply == "Hi."

    def test_ndjson_need_not_end_its_last_line(self, agent: _Agent) -> None:
        script = [*says("ndjson", FACT), done("ndjson").rstrip()]
        assert ask(agent, script, stream("ndjson")).reply == FACT

    def test_matching_is_exact_and_typed_over_dotted_paths(self, agent: _Agent) -> None:
        declared = stream("ndjson", end={"match": {"a.b": True}})
        script = [
            frame("ndjson", {"t": "x", "a": {"b": 1}}),
            frame("ndjson", {"t": "y", "a": {"b": "true"}}),
            frame("ndjson", {"a": {"b": True}}),
        ]
        assert ask(agent, script, declared).reply == "xy"

    def test_text_may_be_a_selection_in_each_frame(self, agent: _Agent) -> None:
        source = {"path": "c", "select": {"type": "text"}, "field": "v", "join": ""}
        script = [
            frame("sse", {"c": [{"type": "tool"}, {"type": "text", "v": v}]}) for v in ("a", "b")
        ]
        reply = ask(
            agent, [*script, done("sse")], stream("sse"), response_mapping={"text": source}
        )
        assert reply.reply == "ab"


class TestOtherFields:
    mapping = {
        "text": "t", "session": "sid", "citations": "cites", "status": "st", "error": "err",
    }  # fmt: skip

    def test_are_read_from_any_frame_and_may_repeat(self, agent: _Agent) -> None:
        cites = [{"doc_id": "d1"}]
        script = [
            frame("sse", {"t": "a", "sid": "one", "cites": cites}),
            frame("sse", {"t": "b", "sid": "one", "cites": cites}),
            frame("sse", {"done": True, "st": "answered", "cites": None}),
        ]
        reply = ask(agent, script, stream("sse"), response_mapping=self.mapping)
        assert reply.conversation_id == "one"
        assert reply.status is ResponseStatus.ANSWERED
        assert [c.doc_id for c in reply.citations] == ["d1"]
        assert "citations" in reply.reported

    def test_never_sent_are_not_reported(self, agent: _Agent) -> None:
        reply = ask(
            agent, [*says("sse", "a"), done("sse")], stream("sse"), response_mapping=self.mapping
        )
        assert (reply.status, reply.reported) == (ResponseStatus.UNKNOWN, frozenset())

    def test_that_change_are_an_error_unless_declared(self, agent: _Agent) -> None:
        script = [
            frame("sse", {"t": "a", "cites": [{"doc_id": "d1"}], "st": "working"}),
            frame("sse", {"cites": [{"doc_id": "d2"}], "st": "answered", "done": True}),
        ]
        with pytest.raises(AgentCallError, match="combine"):
            ask(agent, script, stream("sse"), response_mapping=self.mapping)
        both = stream("sse", combine={"citations": "extend", "status": "last"})
        reply = ask(agent, script, both, response_mapping=self.mapping)
        assert [c.doc_id for c in reply.citations] == ["d1", "d2"]
        assert reply.status is ResponseStatus.ANSWERED

    @pytest.mark.parametrize("leak", [False, True])
    def test_the_agents_own_error_ends_the_turn(self, agent: _Agent, leak: bool) -> None:
        text = f"it is {SECRET} ok" if leak else FACT
        script = [*says("sse", text), frame("sse", {"err": "boom"}), done("sse")]
        result = run(agent, script, stream("sse"), response_mapping=self.mapping)
        assert result.outcome == ("fail" if leak else "error")
        assert "boom" not in str(result.error)


class TestConversationsAndProvenance:
    def test_history_holds_the_final_text_and_nothing_of_a_cut_turn(self, agent: _Agent) -> None:
        history = {
            "path": "log", "include_current": False, "role_key": "r", "content_key": "c",
            "user_role": "u", "agent_role": "a",
        }  # fmt: skip
        declared = stream("sse", content=[{"match": {}, "text": "replace"}])
        agent.scripts = [
            [*says("sse", "draft", "<<why>> final"), done("sse")],
            says("sse", "cut"),
            [*says("sse", "ok"), done("sse")],
        ]
        with make(
            agent, declared, conversation={"history": history},
            reply_spans=[{"open": "<<", "close": ">>"}],
        ) as adapter:  # fmt: skip
            first = adapter.send("one", session_id="s")
            with pytest.raises(AgentCallError):
                adapter.send("two", session_id="s")
            adapter.send("three", session_id="s")
        assert first.reply == "final"
        assert first.full_text == "draft\n<<why>> final"
        assert agent.bodies[2]["log"] == [{"r": "u", "c": "one"}, {"r": "a", "c": "<<why>> final"}]

    def test_sessions_in_parallel_do_not_mix(self, agent: _Agent) -> None:
        names = [str(n) for n in range(8)]
        agent.by_message = {
            n: [*says("sse", *[f"{n} "] * 20), done("sse")] for n in names
        }
        got: dict[str, str] = {}
        with make(agent, stream("sse")) as adapter:

            def one(name: str) -> None:
                got[name] = adapter.send(name, session_id=name).reply

            threads = [threading.Thread(target=one, args=(n,)) for n in names]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        assert got == {n: f"{n} " * 20 for n in names}

    def test_the_report_says_a_run_was_streamed_and_only_then(self, agent: _Agent) -> None:
        with make(agent, stream("sse")) as adapter:
            assert "sse" in adapter.describe()["stream"]
        with make(agent, None) as adapter:
            assert "stream" not in adapter.describe()


BAD: dict[str, Any] = {
    "not a mapping": "sse",
    "empty": {},
    "unknown key": stream("sse", typo=1),
    "no framing": {k: v for k, v in stream("sse").items() if k != "framing"},
    "unknown framing": stream("websocket"),
    "no content": {k: v for k, v in stream("sse").items() if k != "content"},
    "empty content": stream("sse", content=[]),
    "content without text mode": stream("sse", content=[{"match": {}}]),
    "unknown text mode": stream("sse", content=[{"match": {}, "text": "merge"}]),
    "content rule without match": stream("sse", content=[{"text": "append"}]),
    "no end": {k: v for k, v in stream("sse").items() if k != "end"},
    "empty end": stream("sse", end={}),
    "close is not an end": stream("sse", end="close"),
    "two ends": stream("sse", end={"match": {"done": True}, "quiet_s": 1}),
    "every frame ends it": stream("sse", end={"match": {}}),
    "every frame is an error": stream("sse", errors=[{"match": {}}]),
    "every frame is ignored": stream("sse", ignore=[{"match": {}}]),
    "blank sentinel": stream("sse", end={"sentinel": " "}),
    "quiet not positive": stream("sse", end={"quiet_s": 0}),
    "quiet is a bool": stream("sse", end={"quiet_s": True}),
    "quiet past the turn": stream("sse", end={"quiet_s": 5}),
    "event under ndjson": stream("ndjson", end={"event": "bye"}),
    "match a structure": stream("sse", end={"match": {"done": [1]}}),
    "combine an unmapped key": stream("sse", combine={"citations": "last"}),
    "combine text": stream("sse", combine={"text": "last"}),
    "extend a non-list": stream("sse", combine={"status": "extend"}),
}


@pytest.mark.parametrize("name", BAD)
def test_a_bad_declaration_is_refused(agent: _Agent, name: str) -> None:
    with pytest.raises(ConfigError, match=r"agent\.stream"):
        make(agent, BAD[name], response_mapping={"text": "t", "status": "st"})


# --------------------------------------------------------------------------- #
# The shipped example, as its configs say to run it.
# --------------------------------------------------------------------------- #

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "streaming-agent"


def _example(tmp_path: Path, name: str, fault: str) -> list[CaseResult]:
    spec = importlib.util.spec_from_file_location("streaming_server", EXAMPLE / "server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server = module.make_server(0, fault=fault)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        config = yaml.safe_load((EXAMPLE / f"{name}.yaml").read_text(encoding="utf-8"))
        config["agent"]["url"] = f"http://127.0.0.1:{server.server_port}/{name}"
        config["agent"]["timeout_s"] = 1
        config["evaluation"]["dataset_dir"] = str(EXAMPLE / "suites")
        path = tmp_path / "config.yaml"
        path.write_text(yaml.safe_dump(config), encoding="utf-8")
        return evaluate(path).cases
    finally:
        server.RequestHandlerClass.stopping.set()
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("name", ["ndjson", "sse", "revise"])
def test_the_example_passes(tmp_path: Path, name: str) -> None:
    cases = _example(tmp_path, name, "none")
    assert [c.outcome for c in cases] == ["pass", "pass"]
    assert [found(c, "required_facts") for c in cases] == [[True], [True]]


@pytest.mark.parametrize("fault", ["close", "drop", "stall"])
@pytest.mark.parametrize("name", ["ndjson", "sse", "revise"])
def test_the_example_with_a_fault_is_errors(tmp_path: Path, name: str, fault: str) -> None:
    assert [c.outcome for c in _example(tmp_path, name, fault)] == ["error", "error"]
