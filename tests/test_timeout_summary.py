"""When most cases timed out, the summary says so once, with the settings to change (S-5).

Stranger test, 2026-12-08: a slow agent timed out on most turns, and the only word on it was one
error line per case, each ending "Check agent.url". The per-case line now names the cause; this is
the one line under the summary that says it about the run.

The limit it quotes is read from the recorded errors, never from a default: a value the errors do
not carry, or that they disagree on, is left out (invariant 8).
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from askback.cli import main
from askback.core.hints import EVAL, SCAN, most_timed_out

SLOW = (
    "AgentTimeoutError: http://127.0.0.1:1/chat timed out (timeout_s is 30s, the last attempt "
    "took 30.0s) after 1 attempt(s) for session 's': ReadTimeout: timed out"
)
CUT = "CutStreamError: the stream was not complete within timeout_s (30s)"
REFUSED = "AgentStatusError: http://127.0.0.1:1/chat answered HTTP 401, which is not retried"


class TestTheLine:
    def test_no_cases_say_nothing(self) -> None:
        assert most_timed_out([], EVAL(4)) == ""

    def test_half_is_not_most(self) -> None:
        assert most_timed_out([SLOW, SLOW, None, None], EVAL(4)) == ""

    def test_other_errors_are_not_timeouts(self) -> None:
        assert most_timed_out([SLOW, REFUSED, REFUSED, None], EVAL(4)) == ""

    def test_most_in_eval_names_timeout_s_and_workers(self) -> None:
        assert most_timed_out([SLOW, CUT, f"turn 2 of 3: {SLOW}", None], EVAL(4)) == (
            "Most cases timed out (3 of 4): the agent was reached but answered slower than "
            "agent.timeout_s (30s). Raise agent.timeout_s, or lower --workers (this run used 4)."
        )

    def test_most_in_scan_names_its_flag_and_no_workers(self) -> None:
        assert most_timed_out([SLOW, SLOW, SLOW, None], SCAN) == (
            "Most cases timed out (3 of 4): the agent was reached but answered slower than "
            "--timeout (30s). Raise --timeout."
        )

    def test_a_limit_the_errors_do_not_carry_is_not_made_up(self) -> None:
        bare = "AgentTimeoutError: timed out"
        assert most_timed_out([bare, bare, None], EVAL(1)) == (
            "Most cases timed out (2 of 3): the agent was reached but answered slower than "
            "agent.timeout_s. Raise agent.timeout_s, or lower --workers (this run used 1)."
        )

    def test_limits_that_disagree_are_not_quoted(self) -> None:
        other = SLOW.replace("timeout_s is 30s", "timeout_s is 5s")
        assert "slower than agent.timeout_s. Raise" in most_timed_out([SLOW, other], EVAL(2))


# --------------------------------------------------------------------------- #
# In the console, over a real socket
# --------------------------------------------------------------------------- #

LIMIT_S = 0.3


@pytest.fixture
def agent() -> Iterator[str]:
    """Answers at once, except to a message with "slow" in it, which it never answers."""
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            body = self.rfile.read(int(self.headers["Content-Length"]))
            if b"slow" in body:
                release.wait(30)
                return
            reply = json.dumps({"reply": "hello"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/chat"
    release.set()
    server.shutdown()
    server.server_close()


def _eval(tmp_path: Path, url: str, slow: int) -> None:
    suites = tmp_path / "suites"
    suites.mkdir()
    cases = "".join(
        f"  - id: case-{i}\n    turns:\n      - user: {'slow' if i < slow else 'quick'} {i}\n"
        "        expect: {required_facts: [hello]}\n"
        for i in range(4)
    )
    (suites / "four.yaml").write_text(f"schema_version: 2\ncases:\n{cases}", encoding="utf-8")
    config = tmp_path / "askback.yaml"
    config.write_text(
        f"agent:\n  adapter: http\n  url: {url}\n  timeout_s: {LIMIT_S}\n  max_attempts: 1\n"
        "  response_mapping: {text: reply}\n  principal_headers: {default: {}, test_user: {}}\n"
        "  side_effecting_tools: []\n"
        "evaluation:\n  dataset_dir: suites\n  parallel_workers: 4\n",
        encoding="utf-8",
    )
    main(["--config", str(config), "eval", "--format", "json",
          "--reports-dir", str(tmp_path / "reports")])  # fmt: skip


def test_three_of_four_timing_out_is_said_once(
    agent: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _eval(tmp_path, agent, slow=3)
    out = capsys.readouterr().out
    lines = [ln for ln in out.splitlines() if ln.startswith("Most cases timed out")]
    assert lines == [
        "Most cases timed out (3 of 4): the agent was reached but answered slower than "
        f"agent.timeout_s ({LIMIT_S:g}s). Raise agent.timeout_s, or lower --workers "
        "(this run used 4)."
    ]


def test_two_of_four_is_left_to_the_case_lines(
    agent: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _eval(tmp_path, agent, slow=2)
    out = capsys.readouterr().out
    assert "Most cases timed out" not in out
    assert out.count("raise agent.timeout_s") == 2  # the per-case hints still say it
