"""A slow agent is not an unreachable one (F61, found on Dify).

A reply that exceeded `timeout_s` was reported as "unreachable", which reads as the agent being
down. Real sockets: one agent accepts the turn and never answers within the limit, the other
refuses the connection. Either way the case is an error: only the words differ.
"""

from __future__ import annotations

import re
import socket
import struct
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_agent_timeout.py")

from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.core.hints import EVAL, cause_of, hint_for  # noqa: E402
from askback.datasets.schema import TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.results import CaseResult  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

LIMIT_S = 0.3


@pytest.fixture
def silent_url() -> Iterator[str]:
    """An agent that takes the whole request and then says nothing."""
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            self.rfile.read(int(self.headers["Content-Length"]))
            release.wait(30)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/chat"
    release.set()
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture
def refusing_url() -> str:
    """A port just closed. One held without listening is not enough: macOS ignores the connection
    there instead of refusing it, which is a connect timeout."""
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    return f"http://127.0.0.1:{port}/chat"


def run(url: str, max_attempts: int = 1) -> CaseResult:
    adapter = HTTPAdapter(
        url, principal_headers={"default": {}, "test_user": {}}, response_mapping={"text": "reply"},
        timeout_s=LIMIT_S, max_attempts=max_attempts, backoff_s=0.0,
    )  # fmt: skip
    case = TestCase(id="c", suite="s", turns=[Turn(user="hello")])
    engine = EvaluationEngine([RuleBasedEvaluator()])
    return TestRunner(adapter, engine, workers=1).run([case]).cases[0]


@pytest.mark.parametrize("attempts", [1, 2])
def test_no_reply_within_the_limit_reads_as_a_timeout(silent_url: str, attempts: int) -> None:
    result = run(silent_url, attempts)

    assert result.outcome == "error" and not result.passed
    error = result.error or ""
    assert "unreachable" not in error
    assert f"timed out (timeout_s is {LIMIT_S:g}s" in error
    assert f"after {attempts} attempt(s)" in error
    took = re.search(r"the last attempt took (\d+\.\d)s", error)
    assert took and LIMIT_S <= float(took[1]) < 10


def test_a_refused_connection_still_reads_as_unreachable(refusing_url: str) -> None:
    result = run(refusing_url)

    assert result.outcome == "error" and not result.passed
    error = result.error or ""
    assert "unreachable after 1 attempt(s)" in error and "ConnectError" in error
    assert "timed out" not in error


def _serve_partial(reset: bool) -> ThreadingHTTPServer:
        """An agent that sends a reply's headers and its first bytes, then drops the connection.

            `reset` True: the socket is reset, so the client sees the connection torn down. False: a
                clean close, so the client sees a reply that stops mid-body.
                    """

    class Handler(BaseHTTPRequestHandler):
                def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
                                self.rfile.read(int(self.headers["Content-Length"]))
                                body = b'{"reply": "You get 24 days'
                                self.send_response(200)
                                self.send_header("Content-Type", "application/json")
                                self.send_header("Content-Length", "60")
                                self.end_headers()
                                self.wfile.write(body)
                                self.wfile.flush()
                                if reset:
                                                    self.connection.setsockopt(
                                                                            socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0)
                                                    )
                                                self.connection.close()

                def log_message(self, format: str, *args: object) -> None:
                                pass

            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def closing_url() -> Iterator[str]:
    """An agent that closes the connection in the middle of its reply."""
        server = _serve_partial(reset=False)
    yield f"http://127.0.0.1:{server.server_port}/chat"
    server.shutdown()
    server.server_close()


@pytest.fixture
def resetting_url() -> Iterator[str]:
    """An agent that resets the connection in the middle of its reply."""
    server = _serve_partial(reset=True)
    yield f"http://127.0.0.1:{server.server_port}/chat"
    server.shutdown()
    server.server_close()


def test_a_reply_cut_off_mid_body_says_the_protocol_broke(closing_url: str) -> None:
    """A reply that stops mid-body was reached: "unreachable" reads as the agent being down."""
    result = run(closing_url)

    assert result.outcome == "error" and not result.passed
    error = result.error or ""
    assert "unreachable" not in error
    assert "the reply broke the protocol" in error
    assert "RemoteProtocolError" in error
    assert cause_of(error) == "unread"
    assert (
                hint_for(error, EVAL(1)) == "The message says what failed; --verbose adds the traceback."
    )


def test_a_reset_connection_says_it_was_reset(resetting_url: str) -> None:
    """A connection reset after the agent was reached is not the agent being down."""
    result = run(resetting_url)

    assert result.outcome == "error" and not result.passed
        error = result.error or ""
    assert "unreachable" not in error
    assert "the connection was reset" in error
    assert "ReadError" in error
    assert cause_of(error) == "unread"
    assert (
                hint_for(error, EVAL(1)) == "The message says what failed; --verbose adds the traceback."
    )
