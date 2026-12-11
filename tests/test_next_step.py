"""`scan` and `init` on a URL that is not a chat API say what to give instead (S-2).

Stranger test, 2026-12-08: `scan` on a base URL that served a web app's front page stopped with
"neither one JSON object nor a stream of them" and no next step. Now an HTML page, or a status
that says the URL or the credentials are the thing to change, is followed by one `Next:` line.

A reply the probe cannot read for any other reason gets no `Next:` line: the cause is not known,
and a guessed one is the old problem again. Over real sockets: a stdlib server sends the reply.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_next_step.py")

from askback.cli import main  # noqa: E402
from askback.evaluation.gates import EXIT_ERROR  # noqa: E402

Capture = pytest.CaptureFixture[str]
PAGE = b"<!DOCTYPE html><html><head><title>Sign in</title></head><body>Welcome</body></html>"
SEEN: list[bytes] = []


@pytest.fixture(autouse=True)
def _fresh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ASKBACK_CONFIG", raising=False)
    monkeypatch.setenv("AGENT_TOKEN", "t0ken")
    SEEN.clear()


def _serving(status: int, body: bytes, kind: str) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            SEEN.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def agent(request: pytest.FixtureRequest) -> Iterator[str]:
    yield from _serving(*request.param)


def _scan(url: str, capsys: Capture, *more: str) -> tuple[int, str]:
    code = main(["scan", url, *more])
    out, err = capsys.readouterr()
    assert "Traceback" not in out + err
    return code, out


def _next(out: str) -> list[str]:
    return [line for line in out.splitlines() if line.startswith("Next:")]


HTML = [(200, PAGE, "text/html; charset=utf-8")]


@pytest.mark.parametrize("agent", HTML, indirect=True)
def test_scan_on_an_html_page_says_what_to_give_instead(agent: str, capsys: Capture) -> None:
    code, out = _scan(agent, capsys)
    assert code == EXIT_ERROR and len(SEEN) == 1  # one message, and no smoke suite
    assert (
        "Could not scan: the URL answered with an HTML page, not a chat API: a web app's front "
        "page or sign-in page looks like this." in out
    )
    assert _next(out) == [
        "Next: Give the URL that takes a chat message (the agent's API documentation names it). "
        "If it needs a sign-in, add --header 'Authorization: Bearer ${AGENT_TOKEN}'."
    ]
    assert "The smoke suite was not sent." in out


@pytest.mark.parametrize("agent", [(200, PAGE, "text/plain")], indirect=True)
def test_an_html_body_is_known_by_its_opening_when_the_type_says_otherwise(
    agent: str, capsys: Capture
) -> None:
    _, out = _scan(agent, capsys)
    assert "answered with an HTML page" in out and len(_next(out)) == 1


@pytest.mark.parametrize("agent", [(200, b'{"reply": "<html>"}', "text/html")], indirect=True)
def test_a_json_body_is_not_an_html_page_whatever_the_type_says(agent: str, capsys: Capture) -> None:
    # Absent input first: the page claim is made from the bytes, not from a header alone.
    _, out = _scan(agent, capsys)
    assert "HTML page" not in out and _next(out) == []


@pytest.mark.parametrize("agent", [(200, b"OK", "text/plain")], indirect=True)
def test_a_reply_that_is_not_json_and_not_a_page_gets_no_guessed_next_step(
    agent: str, capsys: Capture
) -> None:
    _, out = _scan(agent, capsys)
    assert "neither one JSON object nor a stream of them" in out
    assert _next(out) == []


BEARER = "--header 'Authorization: Bearer ${AGENT_TOKEN}'"
HEADER = ("--header", "Authorization: Bearer ${AGENT_TOKEN}")


def _status(code: int, capsys: Capture, *more: str) -> tuple[str, str]:
    for url in _serving(code, b"", "text/plain"):
        _, out = _scan(url, capsys, *more)
    return out, "\n".join(_next(out))


def test_a_401_with_no_header_given_asks_for_credentials(capsys: Capture) -> None:
    _, next_line = _status(401, capsys)
    assert next_line == (
        f"Next: The agent asked for credentials (HTTP 401): send them with {BEARER}, with "
        "AGENT_TOKEN set in this shell."
    )


def test_a_401_with_a_header_given_says_it_was_refused(capsys: Capture) -> None:
    out, next_line = _status(401, capsys, *HEADER)
    assert next_line == (
        "Next: The agent refused the credentials sent (HTTP 401): check that the header's "
        "variable is set in this shell and holds a current key."
    )
    assert "t0ken" not in out  # the secret is sent and never printed


def test_a_403_says_forbidden_and_offers_credentials_as_a_condition(capsys: Capture) -> None:
    for more in ((), HEADER):  # the same sentence whether or not a header was given
        _, next_line = _status(403, capsys, *more)
        assert next_line == (
            "Next: The agent refused the request (HTTP 403, forbidden). If it needs "
            "credentials, send them with --header."
        )


def test_a_404_says_not_found_and_offers_another_url_as_a_condition(capsys: Capture) -> None:
    _, next_line = _status(404, capsys)
    assert next_line == (
        "Next: The agent answered HTTP 404 (not found). If this URL is not the chat endpoint, "
        "give the one that is."
    )


def test_a_405_says_the_url_does_not_accept_post(capsys: Capture) -> None:
    _, next_line = _status(405, capsys)
    assert next_line == (
        "Next: This URL does not accept POST (HTTP 405): give the URL of the endpoint that "
        "takes a chat message."
    )


@pytest.mark.parametrize("status", [302, 429])
def test_a_status_with_no_settled_next_step_gets_none(status: int, capsys: Capture) -> None:
    for url in _serving(status, b"", "text/plain"):
        _, out = _scan(url, capsys)
    assert _next(out) == [] and "The smoke suite was not sent." in out


@pytest.mark.parametrize("agent", HTML, indirect=True)
def test_the_url_is_never_printed_since_it_can_hold_a_key(agent: str, capsys: Capture) -> None:
    _, out = _scan(f"{agent}?api_key=SECRETVALUE", capsys)
    assert "SECRETVALUE" not in out


@pytest.mark.parametrize("agent", HTML, indirect=True)
def test_init_on_an_html_page_says_it_too_and_writes_nothing(
    agent: str, capsys: Capture, tmp_path: Path
) -> None:
    code = main(["init", agent])
    out = capsys.readouterr().out
    assert code == EXIT_ERROR
    assert "Could not write a config: the URL answered with an HTML page" in out
    assert len(_next(out)) == 1 and "Nothing was written." in out
    assert not (tmp_path / "askback.yaml").exists()


def test_a_page_on_the_second_request_is_said_too(capsys: Capture) -> None:
    served = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            self.rfile.read(int(self.headers["Content-Length"]))
            served["n"] += 1
            body, kind = (b'{"reply": "hello"}', "application/json") if served["n"] == 1 else (
                PAGE, "text/html")  # fmt: skip
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        _, out = _scan(f"http://127.0.0.1:{server.server_port}/", capsys)
    finally:
        server.shutdown()
        server.server_close()
    assert "answered with an HTML page" in out and len(_next(out)) == 1


def test_the_html_check_is_made_from_the_bytes_and_a_type_only_supports_it() -> None:
    from askback.init.probe import is_html_page

    for kind, raw, want in [
        ("text/html", PAGE, True),
        ("text/plain", b"  \n<!doctype HTML><html>", True),
        ("", b"<html lang='en'>", True),
        ("application/xhtml+xml", b"<div>x</div>", True),
        ("text/html", b"<div>hi</div>", True),
        # Absent or contradicting input is not a page: an empty body, a JSON body, a bare type.
        ("text/html", b"", False),
        ("text/html; charset=utf-8", b"   ", False),
        ("text/html", b'{"a": "<html>"}', False),
        ("application/json", b'{"a": 1}', False),
        ("text/plain", b"<div>", False),
        ("", b"", False),
        ("text/plain", b"hello <html>", False),
    ]:
        assert is_html_page(kind, raw) is want, (kind, raw[:20])
