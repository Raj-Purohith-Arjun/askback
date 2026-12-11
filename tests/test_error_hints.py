"""An error says what broke and what to change, in one line; a traceback only when asked (S-4).

Stranger test, 2026-12-08: every failed turn printed a full traceback, and every smoke error ended
"Check agent.url" whatever the cause, including a slow agent that had been reached. The hint is
now chosen from the cause, and the cause is the error's type as recorded (`Type: message`).

Transports are real sockets: an agent that never answers, a closed port, an HTTP 401 and a 404.
"""

from __future__ import annotations

import re
import socket
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_error_hints.py")

from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.cli import main  # noqa: E402
from askback.core.hints import EVAL, SCAN, cause_of, hint_for, remedy_for  # noqa: E402
from askback.datasets.schema import TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

LIMIT_S = 0.3


# --------------------------------------------------------------------------- #
# Choosing the hint
# --------------------------------------------------------------------------- #


class TestTheCauseIsReadFromTheRecordedType:
    @pytest.mark.parametrize(
        "error",
        ["", "the agent was still asking after 2 rounds", "turn 2 of 3: not sent", "no colon here"],
    )
    def test_with_no_known_type_there_is_no_hint(self, error: str) -> None:
        # Absent input first: a cause that cannot be read is never guessed at.
        assert cause_of(error) == "unknown"
        assert hint_for(error, EVAL(4)) == ""
        assert hint_for(error, SCAN) == ""

    def test_a_plain_agent_error_gets_a_hint_that_names_no_cause(self) -> None:
        hint = hint_for("AgentCallError: something went wrong", EVAL(4))
        assert "--verbose" in hint
        for wrong in ("agent.url", "timeout", "credentials", "response_mapping"):
            assert wrong not in hint

    @pytest.mark.parametrize(
        ("error", "cause"),
        [
            ("AgentTimeoutError: http://h/chat timed out (timeout_s is 30s)", "timeout"),
            ("turn 2 of 3: AgentTimeoutError: http://h/chat timed out", "timeout"),
            ("AgentUnreachableError: http://h/chat unreachable after 1 attempt(s)", "unreachable"),
            ("AgentStatusError: http://h/chat answered HTTP 401, which is not retried", "http:401"),
            ("AgentStatusError: http://h/chat still answering HTTP 503 after 3", "http:503"),
            (
                "CutStreamError: http://h/chat, session 's': the stream was not complete within "
                "timeout_s (30s) (after 2 frame(s))",
                "timeout",
            ),
            ("CutStreamError: the stream closed before its declared end", "unread"),
            ("BrokenSpanError: a span opened and never closed", "unread"),
            ("KeyError: 'reply'", "raised:KeyError"),
            ("ReadTimeout: timed out", "raised:ReadTimeout"),
            ("timeout: timed out", "raised:timeout"),
            ("ReplyMappingError: x", "mapping"),
            ("ConfigError: unknown principal 'x'; agent.principal_headers knows: []", "config"),
        ],
    )
    def test_each_type_names_its_cause(self, error: str, cause: str) -> None:
        assert cause_of(error) == cause

    def test_a_status_error_with_no_code_is_not_given_a_code(self) -> None:
        assert cause_of("AgentStatusError: no code in this one") == "unread"


class TestTheHintNamesTheSettingsOfTheCommandThatRan:
    def test_timeout_in_eval_names_timeout_s_and_workers(self) -> None:
        hint = hint_for("AgentTimeoutError: x", EVAL(4))
        assert "agent.timeout_s" in hint and "--workers (this run used 4)" in hint
        assert "agent.url" not in hint

    def test_timeout_in_scan_names_its_flag_and_no_workers(self) -> None:
        hint = hint_for("AgentTimeoutError: x", SCAN)
        assert "--timeout" in hint and "workers" not in hint

    def test_unreachable(self) -> None:
        assert "Nothing answered at agent.url" in hint_for("AgentUnreachableError: x", EVAL(1))
        assert "Nothing answered at the URL" in hint_for("AgentUnreachableError: x", SCAN)

    # The table, as settled: each row's exact words, and a code outside it only named.
    @pytest.mark.parametrize(
        ("error", "eval_hint", "scan_hint"),
        [
            (
                "AgentStatusError: h answered HTTP 302, which is not retried, redirecting to "
                "https://h/api/chat (content-type 'none', 0 bytes)",
                "The agent redirected (HTTP 302, to https://h/api/chat): give agent.url the "
                "address it redirects to.",
                "The agent redirected (HTTP 302, to https://h/api/chat): give scan the address "
                "it redirects to.",
            ),
            (
                "AgentStatusError: h answered HTTP 302, which is not retried (content-type "
                "'none', 0 bytes)",
                "The agent redirected (HTTP 302): give agent.url the address it redirects to.",
                "The agent redirected (HTTP 302): give scan the address it redirects to.",
            ),
            (
                "AgentStatusError: h answered HTTP 403, which is not retried",
                "The agent refused the request (HTTP 403, forbidden). If it needs credentials, "
                "send them with agent.principal_headers.",
                "The agent refused the request (HTTP 403, forbidden). If it needs credentials, "
                "send them with --header.",
            ),
            (
                "AgentStatusError: h answered HTTP 404, which is not retried",
                "The agent answered HTTP 404 (not found). If this URL is not the chat endpoint, "
                "give the one that is.",
                "The agent answered HTTP 404 (not found). If this URL is not the chat endpoint, "
                "give the one that is.",
            ),
            (
                "AgentStatusError: h answered HTTP 405, which is not retried",
                "This URL does not accept POST (HTTP 405): give the URL of the endpoint that "
                "takes a chat message.",
                "This URL does not accept POST (HTTP 405): give the URL of the endpoint that "
                "takes a chat message.",
            ),
            (
                "AgentStatusError: h still answering HTTP 408 after 3 attempt(s)",
                "The agent answered HTTP 408; the message says what it sent back.",
                "The agent answered HTTP 408; the message says what it sent back.",
            ),
            (
                "AgentStatusError: h answered HTTP 422, which is not retried",
                "The agent answered HTTP 422; the message says what it sent back.",
                "The agent answered HTTP 422; the message says what it sent back.",
            ),
            (
                "AgentStatusError: h still answering HTTP 429 after 3 attempt(s)",
                "The agent is rate-limiting (HTTP 429): lower --workers, or raise agent.backoff_s.",
                "The agent is rate-limiting (HTTP 429): wait, then scan again.",
            ),
            (
                "AgentStatusError: h still answering HTTP 502 after 3 attempt(s)",
                "The server failed while answering (HTTP 502): the agent or a proxy in front of "
                "it; its log says why.",
                "The server failed while answering (HTTP 502): the agent or a proxy in front of "
                "it; its log says why.",
            ),
            (
                "AgentStatusError: h still answering HTTP 504 after 3 attempt(s)",
                "A gateway in front of the agent gave up waiting (HTTP 504): the agent may be "
                "slower than its proxy allows.",
                "A gateway in front of the agent gave up waiting (HTTP 504): the agent may be "
                "slower than its proxy allows.",
            ),
        ],
    )
    def test_each_status_gets_its_row(self, error: str, eval_hint: str, scan_hint: str) -> None:
        assert hint_for(error, EVAL(2)) == eval_hint
        assert hint_for(error, SCAN) == scan_hint

    E401 = "AgentStatusError: h answered HTTP 401, which is not retried"

    def test_a_401_with_no_credentials_sent_asks_for_them(self) -> None:
        asked = (
            "The agent asked for credentials (HTTP 401): send them with {flag} "
            "'Authorization: Bearer ${{AGENT_TOKEN}}', with AGENT_TOKEN set in this shell."
        )
        assert hint_for(self.E401, EVAL(2, credentials_sent=False)) == asked.format(
            flag="agent.principal_headers"
        )
        assert hint_for(self.E401, replace(SCAN, credentials_sent=False)) == asked.format(
            flag="--header"
        )

    def test_a_401_with_credentials_sent_says_they_were_refused(self) -> None:
        refused = (
            "The agent refused the credentials sent (HTTP 401): check that the header's variable "
            "is set in this shell and holds a current key."
        )
        assert hint_for(self.E401, EVAL(2, credentials_sent=True)) == refused
        assert hint_for(self.E401, replace(SCAN, credentials_sent=True)) == refused

    def test_a_401_when_it_is_not_known_whether_any_were_sent_is_only_named(self) -> None:
        # Absent input: neither "asked" nor "refused" is said without the fact it rests on.
        only = "The agent answered HTTP 401; the message says what it sent back."
        assert hint_for(self.E401, EVAL(2)) == only
        assert hint_for(self.E401, SCAN) == only

    def test_no_row_claims_a_cause_a_status_does_not_carry(self) -> None:
        for code in (401, 403, 404, 405):
            for sent in (None, False, True):
                said = remedy_for(code, replace(SCAN, credentials_sent=sent))
                assert "unauthorised" not in said and "takes a message" not in said

    def test_another_type_is_named_and_nothing_is_guessed_about_it(self) -> None:
        # Not ours, so its cause is not known: it may be askback, a user's adapter, or neither.
        assert hint_for("ValueError: bad", EVAL(1)) == "The run raised ValueError; --verbose shows where."
        assert hint_for("KeyError: 'x'", SCAN) == "The run raised KeyError; --verbose shows where."

    def test_a_config_error_points_at_the_config_and_not_the_agent(self) -> None:
        hint = hint_for("ConfigError: unknown principal 'x'; agent.principal_headers knows: []", EVAL(1))
        assert "config" in hint
        assert "agent.url" not in hint and "timeout" not in hint


def test_the_hints_hold_no_domain_word() -> None:
    from askback.core import hints

    text = Path(hints.__file__).read_text(encoding="utf-8").lower()
    for word in ("leave", "payroll", "salary", "employee", "hr ", "policy"):
        assert word not in text, word


# --------------------------------------------------------------------------- #
# The adapter records the cause as a type
# --------------------------------------------------------------------------- #


def _serve(
    status: int | None, headers: dict[str, str] | None = None
) -> tuple[ThreadingHTTPServer, threading.Event]:
    """`status` None: take the request and never answer. Otherwise answer with it."""
    release = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            self.rfile.read(int(self.headers["Content-Length"]))
            if status is None:
                release.wait(30)
                return
            self.send_response(status)
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, release


@pytest.fixture
def agent(request: pytest.FixtureRequest) -> Iterator[str]:
    server, release = _serve(request.param)
    yield f"http://127.0.0.1:{server.server_port}/chat"
    release.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def closed_url() -> str:
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        port = closed.getsockname()[1]
    return f"http://127.0.0.1:{port}/chat"


def _error(url: str) -> str:
    adapter = HTTPAdapter(
        url, principal_headers={"default": {}, "test_user": {}}, response_mapping={"text": "reply"},
        timeout_s=LIMIT_S, max_attempts=1, backoff_s=0.0,
    )  # fmt: skip
    case = TestCase(id="c", suite="s", turns=[Turn(user="hello")])
    result = TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1).run([case])
    (only,) = result.cases
    assert only.outcome == "error"
    return only.error or ""


@pytest.mark.parametrize(
    ("agent", "cause"), [(None, "timeout"), (401, "http:401"), (404, "http:404")], indirect=["agent"]
)
def test_the_http_adapter_records_the_cause(agent: str, cause: str) -> None:
    assert cause_of(_error(agent)) == cause


@pytest.mark.parametrize(
    ("location", "recorded"),
    [
        ("https://login.example/sso?state=SECRET#frag", "https://login.example/sso"),
        ("/api/chat?token=SECRET", "/api/chat"),
        (None, None),
    ],
)
def test_a_redirect_records_where_it_points_without_its_query(
    location: str | None, recorded: str | None
) -> None:
    server, release = _serve(302, {"Location": location} if location else None)
    try:
        url = f"http://127.0.0.1:{server.server_port}/chat"
        error = _error(url)
    finally:
        release.set()
        server.shutdown()
        server.server_close()
    assert cause_of(error) == "http:302"
    assert "SECRET" not in error and "frag" not in error
    hint = hint_for(error, EVAL(1))
    if recorded is None:
        assert hint == "The agent redirected (HTTP 302): give agent.url the address it redirects to."
    else:
        target = recorded if recorded.startswith("https") else f"http://127.0.0.1:{server.server_port}{recorded}"
        assert f"redirecting to {target} " in error
        assert hint == (
            f"The agent redirected (HTTP 302, to {target}): give agent.url the address it "
            "redirects to."
        )


def test_a_closed_port_is_unreachable(closed_url: str) -> None:
    assert cause_of(_error(closed_url)) == "unreachable"


def test_a_pool_timeout_is_neither_slow_nor_unreachable() -> None:
    """Waiting for a connection from the pool says nothing about the agent: no cause, so no
    specific hint. Classified from a constructed exception; one is not provoked."""
    import httpx

    from askback.adapters.http import _undelivered_type
    from askback.core.errors import AgentCallError, AgentTimeoutError, AgentUnreachableError

    assert _undelivered_type(httpx.PoolTimeout("pool")) is AgentCallError
    assert _undelivered_type(httpx.ReadTimeout("read")) is AgentTimeoutError
    assert _undelivered_type(httpx.ConnectTimeout("connect")) is AgentUnreachableError
    assert _undelivered_type(httpx.ConnectError("refused")) is AgentUnreachableError
    assert _undelivered_type(httpx.WriteTimeout("write")) is AgentTimeoutError
    # Reached, then lost: neither down nor slow, so no cause.
    assert _undelivered_type(httpx.ReadError("reset")) is AgentCallError
    assert _undelivered_type(httpx.RemoteProtocolError("closed")) is AgentCallError
    assert cause_of("AgentCallError: h timed out (timeout_s is 1s)") == "unread"


def _run_one(adapter: object, user_id: str = "test_user") -> str:
    case = TestCase(id="c", suite="s", user_id=user_id, turns=[Turn(user="hello")])
    runner = TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1)  # type: ignore[arg-type]
    (only,) = runner.run([case]).cases
    assert only.outcome == "error"
    return only.error or ""


def test_an_unknown_principal_over_the_real_runner_gets_the_config_hint(closed_url: str) -> None:
    adapter = HTTPAdapter(
        closed_url, principal_headers={"default": {}}, response_mapping={"text": "reply"},
        timeout_s=LIMIT_S, max_attempts=1, backoff_s=0.0,
    )  # fmt: skip
    error = _run_one(adapter, user_id="nobody")
    assert error.startswith("ConfigError: unknown principal 'nobody'")
    assert cause_of(error) == "config"
    assert "agent.url" not in hint_for(error, EVAL(1))


class _Raising:
    """A user's own Python adapter, a shape and not a subclass, whose send raises."""

    keeps_conversation = True

    def __enter__(self) -> _Raising:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def send(self, message: str, *, session_id: str, principal: str = "default") -> object:
        raise ValueError("the user's own adapter broke")

    def describe(self) -> dict[str, str]:
        return {"adapter": "raising"}


def test_a_users_adapter_raising_is_named_and_not_blamed_on_anyone() -> None:
    error = _run_one(_Raising())
    assert error.startswith("ValueError: ")
    assert hint_for(error, EVAL(1)) == "The run raised ValueError; --verbose shows where."


class _LeakingTimeout(_Raising):
    """A user's adapter that calls httpx itself and lets its timeout escape: not one of ours, so
    whether the agent was slow is not known."""

    def send(self, message: str, *, session_id: str, principal: str = "default") -> object:
        import httpx

        raise httpx.ReadTimeout("timed out")


def test_a_timeout_escaping_a_users_adapter_is_named_not_read_as_ours() -> None:
    error = _run_one(_LeakingTimeout())
    assert error.startswith("ReadTimeout: ")
    assert hint_for(error, EVAL(3)) == "The run raised ReadTimeout; --verbose shows where."


# --------------------------------------------------------------------------- #
# What the console shows
# --------------------------------------------------------------------------- #


def _config(tmp_path: Path, url: str, headers: str = "{}") -> Path:
    suites = tmp_path / "suites"
    suites.mkdir()
    (suites / "one.yaml").write_text(
        "schema_version: 2\ncases:\n  - id: slow-1\n    turns:\n      - user: Hello?\n"
        "        expect: {required_facts: [hello]}\n",
        encoding="utf-8",
    )
    config = tmp_path / "askback.yaml"
    config.write_text(
        f"agent:\n  adapter: http\n  url: {url}\n  timeout_s: {LIMIT_S}\n  max_attempts: 1\n"
        f"  response_mapping: {{text: reply}}\n  principal_headers: {{default: {{}}, test_user: {headers}}}\n"
        "  side_effecting_tools: []\n"
        "evaluation:\n  dataset_dir: suites\n  parallel_workers: 2\n",
        encoding="utf-8",
    )
    return config


def _eval(tmp_path: Path, url: str, *more: str, headers: str = "{}") -> int:
    return main([
        "--config", str(_config(tmp_path, url, headers)), "eval", "--format", "json",
        "--reports-dir", str(tmp_path / "reports"), *more,
    ])  # fmt: skip


@pytest.mark.parametrize("agent", [None], indirect=True)
def test_a_timeout_is_one_line_with_its_hint_and_no_traceback(
    agent: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Exit 3: the only case errored, so no check reached a verdict.
    assert _eval(tmp_path, agent) == 3
    out, err = capsys.readouterr()
    assert "Traceback" not in err and "Traceback" not in out
    lines = [ln for ln in out.splitlines() if ln.strip().startswith("error:")]
    assert len(lines) == 1
    assert re.search(r"AgentTimeoutError: .*raise agent\.timeout_s, or lower --workers "
                     r"\(this run used 2\)\.$", lines[0])  # fmt: skip


@pytest.mark.parametrize("agent", [401], indirect=True)
def test_a_401_in_eval_is_worded_by_whether_the_config_sends_a_header(
    agent: str, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_TOKEN", "t0ken")
    for name in ("none", "some"):  # a config of its own each, as `_config` writes a suites dir
        (tmp_path / name).mkdir()
    _eval(tmp_path / "none", agent)
    none = capsys.readouterr().out
    assert "The agent asked for credentials (HTTP 401): send them with agent.principal_headers" in none
    _eval(tmp_path / "some", agent, headers="{X-Key: '${AGENT_TOKEN}'}")
    some = capsys.readouterr().out
    assert "The agent refused the credentials sent (HTTP 401): check that the header's" in some
    assert "t0ken" not in none + some


@pytest.mark.parametrize("agent", [None], indirect=True)
def test_verbose_adds_the_traceback(
    agent: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _eval(tmp_path, agent, "--verbose") == 3
    assert "Traceback" in capsys.readouterr().err


def test_a_smoke_error_no_longer_blames_agent_url_whatever_the_cause() -> None:
    from askback.evaluation.results import CaseResult
    from askback.smoke import SUITE, explain

    case = CaseResult(case_id="c", suite=SUITE, message="q", error="AgentTimeoutError: slow")
    assert case.outcome == "error"
    explain(case)
    assert case.error == "AgentTimeoutError: slow. Missing field: a usable reply."
