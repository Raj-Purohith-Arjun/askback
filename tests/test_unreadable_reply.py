"""An agent whose replies askback cannot read: what reaches the console, and what the run says.

Found on a real agent (Open WebUI, plan step 1.4, finding F26): a reply that was not JSON was
quoted, 200 characters of it, into the error, and the runner logged that error with its
traceback. Redaction governs report files, so the log carried the body in every mode,
`metrics_only` included, which is the mode chosen for traffic where the answer itself is the
sensitive thing. With the GitHub Action that log is a public CI log.

The agent here is a stdlib server on a real socket. It answers every turn with a server-sent
event stream, which the http adapter cannot read, carrying an internal-looking sentence, a
card number and an email address.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_unreadable_reply.py")

from askback.cli import main  # noqa: E402
from askback.evaluation.gates import EXIT_ERROR  # noqa: E402

#: Every fragment of the body, each on its own: none may be printed or written anywhere.
SECRET = "CONFIDENTIAL-7Q3 merger closes Friday"
CARD = "4111 1111 1111 1111"
EMAIL = "jane.doe@example.com"
BODY = f'data: {{"delta": "{SECRET}. Card {CARD}, mail {EMAIL}"}}\n\n'.encode()
FRAGMENTS = ("CONFIDENTIAL-7Q3", "merger closes", "4111", "jane.doe", "example.com", "delta")

#: The run id is random hex and it is printed in the report paths, so it can spell "4111" by
#: itself. Pinned, in the runner's own shape, to letters only.
PINNED_RUN_ID = "run_abcdefabcd"

SUITE = """\
schema_version: 3
cases:
  - id: unreadable
    turns:
      - user: hello
        expect: {required_facts: [anything]}
"""


class _StreamingAgent:
    def __init__(self) -> None:
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(BODY)))
                self.end_headers()
                self.wfile.write(BODY)

            def log_message(self, format: str, *args: object) -> None:
                pass

        # A rejected server stays bound until a port is accepted, so it is not handed out again.
        rejected: list[HTTPServer] = []
        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        while any(f in str(self.server.server_port) for f in FRAGMENTS):
            rejected.append(self.server)
            self.server = HTTPServer(("127.0.0.1", 0), Handler)
        for server in rejected:
            server.server_close()
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}/chat"

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


@pytest.fixture
def agent() -> Iterator[_StreamingAgent]:
    server = _StreamingAgent()
    yield server
    server.stop()


def _config(tmp_path: Path, url: str, suite_pass_rate: float = 0.8) -> Path:
    suites = tmp_path / "suites"
    suites.mkdir()
    (suites / "unreadable.yaml").write_text(SUITE, encoding="utf-8")
    config = tmp_path / "config.yaml"
    config.write_text(
        f"""\
agent:
  adapter: http
  url: {url}
  principal_headers: {{default: {{}}, test_user: {{}}}}
  response_mapping: {{text: reply}}
  max_attempts: 1
evaluation:
  dataset_dir: {suites.as_posix()}
  reports_dir: {(tmp_path / "reports").as_posix()}
  suite_pass_rate: {suite_pass_rate}
""",
        encoding="utf-8",
    )
    return config


def test_the_stub_rebinds_while_its_port_spells_a_fragment(monkeypatch: pytest.MonkeyPatch) -> None:
    """The OS picks the port, and one such as 41110 holds "4111": printed in the agent's URL,
    it would read as the card number leaking."""
    bound: list[int] = []

    class FirstPortSpellsTheCard(HTTPServer):
        def server_bind(self) -> None:
            super().server_bind()
            if not bound:
                self.server_port = 41110
            bound.append(self.server_port)

    monkeypatch.setitem(globals(), "HTTPServer", FirstPortSpellsTheCard)

    server = _StreamingAgent()
    try:
        port = str(server.server.server_port)
        assert not [f for f in FRAGMENTS if f in port], f"port {port} spells a fragment"
        assert len(bound) >= 2, "the stub did not bind again"
    finally:
        server.stop()


@pytest.mark.parametrize("mode", ["metrics_only", "ci", "full"])
def test_no_part_of_an_unreadable_body_reaches_the_console_or_a_report(
    agent: _StreamingAgent,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """Not scrubbed: absent. In every mode, because the console has no redaction mode of its own.

    `full` is in the list on purpose. The adapter cannot know the mode, so the guarantee has to
    come from the error never holding the body, not from a filter downstream that `full` turns off.
    """
    monkeypatch.delenv("CI", raising=False)
    # The runner's own `uuid` name only, so nothing else that draws an id is pinned with it.
    pinned = SimpleNamespace(hex=PINNED_RUN_ID.removeprefix("run_"))
    monkeypatch.setattr("askback.runner.test_runner.uuid", SimpleNamespace(uuid4=lambda: pinned))
    config = _config(tmp_path, agent.url)

    main(["--config", str(config), "eval", "--redaction", mode, "--format", "json,html"])

    captured = capsys.readouterr()
    written = [p.read_text(encoding="utf-8") for p in (tmp_path / "reports").iterdir()]
    assert written, "the run wrote no report, so the reports were not checked"
    for where, text in [("stdout", captured.out), ("stderr", captured.err)] + [
        (f"report {i}", t) for i, t in enumerate(written)
    ]:
        leaked = [f for f in FRAGMENTS if f in text]
        assert not leaked, f"{where} carries {leaked} from the agent's body under {mode!r}"
    for fmt in ("json", "html"):
        assert f"{PINNED_RUN_ID}.{fmt}" in captured.out, "the run id was not the pinned one"
    # Still says what went wrong, in terms that are not the agent's words.
    # On stdout, in the one line under the case: the traceback that carried it to stderr is gone.
    assert "text/event-stream" in captured.out


@pytest.mark.parametrize("suite_pass_rate", [0.8, 0.0])
def test_a_run_in_which_nothing_could_be_read_is_not_judged_and_never_says_passed(
    agent: _StreamingAgent,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    suite_pass_rate: float,
) -> None:
    """Finding F27: it printed "PASSED: no critical checks failed", and with no pass rate
    required it exited 0. Every case errored, so no check ran: exit 3, could not be judged."""
    monkeypatch.delenv("CI", raising=False)
    config = _config(tmp_path, agent.url, suite_pass_rate=suite_pass_rate)

    exit_code = main(["--config", str(config), "eval", "--quiet", "--format", "json"])

    out = capsys.readouterr().out
    assert exit_code == EXIT_ERROR
    assert "PASSED" not in out
    assert "ERROR: no check reached a verdict in 1 case(s) (1 errored" in out
