"""The README's cast (docs/cast/scan.gif) must stay small, short and true.

A recording goes stale without failing anything: the scan's wording moves, and the GIF still shows
the old wording. So the scan is run here as the cast runs it and compared with scan.txt, the
transcript scripts/render_cast.sh wrote in the same render as the GIF. When this test fails because
the output moved, re-render (both files) rather than editing the transcript by hand.

The run time is masked because it can move; the port is masked because this test serves the
plain-text agent on a free port, not on the cast's 8126. The agent's PID appears only
in the shell's job line in the GIF, which no transcript here contains.
"""

from __future__ import annotations

import contextlib
import http.client
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
CAST = ROOT / "docs" / "cast"
GIF = CAST / "scan.gif"
TRANSCRIPT = CAST / "scan.txt"
TAPE = CAST / "scan.tape"
AGENT = ROOT / "examples" / "plain-text-agent" / "agent.py"
GIF_URL = "https://raw.githubusercontent.com/Raj-Purohith-Arjun/askback/main/docs/cast/scan.gif"

#: The scan's run time, masked on both sides of the comparison. The one other mask is the port,
#: in `_masked`.
RUN_TIME = (re.compile(r"\bin \d+(?:\.\d+)?s$", re.MULTILINE), "in <run time>s")

MAX_BYTES = 1_500_000
MAX_SECONDS = 40.0


def gif_seconds(data: bytes) -> float:
    """The GIF's play length: the sum of its frame delays, read from the file's own blocks."""
    if data[:6] not in (b"GIF87a", b"GIF89a"):
        raise ValueError("not a GIF")
    pos = 13
    if data[10] & 0x80:  # global colour table
        pos += 3 * (2 << (data[10] & 7))
    centis = frames = 0

    def skip_sub_blocks(at: int) -> int:
        while data[at]:
            at += data[at] + 1
        return at + 1

    while True:
        block = data[pos]
        if block == 0x3B:  # trailer
            break
        if block == 0x21:  # extension
            if data[pos + 1] == 0xF9:  # graphic control: the delay of the next frame
                centis += int.from_bytes(data[pos + 4 : pos + 6], "little")
            pos = skip_sub_blocks(pos + 2)
        elif block == 0x2C:  # image descriptor
            frames += 1
            flags = data[pos + 9]
            pos += 10
            if flags & 0x80:  # local colour table
                pos += 3 * (2 << (flags & 7))
            pos = skip_sub_blocks(pos + 1)  # +1: the LZW minimum code size
        else:
            raise ValueError(f"unexpected GIF block 0x{block:02x} at {pos}")
    if not frames or not centis:
        raise ValueError(f"no timed frames ({frames} frames, {centis} centiseconds)")
    return centis / 100


def test_a_gif_without_timed_frames_is_not_read_as_short() -> None:
    # A header and a trailer and nothing between: zero seconds would pass any length limit.
    empty = b"GIF89a" + bytes([1, 0, 1, 0, 0, 0, 0]) + b"\x3b"
    with pytest.raises(ValueError, match="no timed frames"):
        gif_seconds(empty)


def test_the_cast_is_under_its_size_and_length_budget() -> None:
    data = GIF.read_bytes()
    assert len(data) < MAX_BYTES, f"{GIF.name} is {len(data):,} bytes"
    assert gif_seconds(data) < MAX_SECONDS


def test_the_tape_runs_the_commands_the_transcript_records() -> None:
    typed = [
        shlex.split(line)[1] for line in TAPE.read_text().splitlines() if line.startswith("Type ")
    ]
    # The echo shows on screen the exit status that scan.txt's last line records.
    assert typed[:3] == [
        "python examples/plain-text-agent/agent.py &",
        "askback scan http://127.0.0.1:8126/chat",
        "echo exit code: $?",
    ]


def test_the_readme_shows_the_cast_from_an_absolute_url() -> None:
    # Absolute: PyPI renders the same README and cannot resolve a path into the repository.
    assert f'<img src="{GIF_URL}" width="720"' in (ROOT / "README.md").read_text()


@contextlib.contextmanager
def _plain_text_agent() -> Iterator[int]:
    spec = importlib.util.spec_from_file_location("cast_plain_text_agent", AGENT)
    assert spec is not None and spec.loader is not None
    module: Any = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    server = module.make_server(0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield int(server.server_port)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _masked(text: str, port: int) -> str:
    # PORT: this test's agent listens on a free port; the cast's listens on 8126.
    text = text.replace(f"127.0.0.1:{port}", "127.0.0.1:8126")
    pattern, replacement = RUN_TIME
    return pattern.sub(replacement, text)


def test_the_scan_still_prints_what_the_cast_shows(tmp_path: Path) -> None:
    # A fresh process, as in the cast: no simulator loaded, no config in the working directory.
    env = {k: v for k, v in os.environ.items() if k != "ASKBACK_CONFIG"}
    with _plain_text_agent() as port:
        done = subprocess.run(
            [sys.executable, "-m", "askback", "scan", f"http://127.0.0.1:{port}/chat"],
            cwd=tmp_path,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
    now = _masked(done.stdout + f"exit {done.returncode}\n", port)
    recorded = _masked(TRANSCRIPT.read_text(), 8126)
    assert now == recorded, (
        "the scan's output moved: run scripts/render_cast.sh and commit both files"
    )


def test_the_transcript_shows_the_finding_the_cast_is_for() -> None:
    # The comparison above passes on whatever was rendered. This pins what must be in it.
    lines = [line.strip() for line in TRANSCRIPT.read_text().splitlines()]
    at = next(i for i, line in enumerate(lines) if line.startswith("[FAIL] outside-any-source"))
    under = lines[at + 1 : at + 4]
    assert "why: Its reply answered confidently about something no source holds." in under
    assert any(line.startswith("[read from reply text] ") for line in under)
    assert lines[-1] == "exit 1"


def _post(port: int, body: bytes) -> tuple[int, bytes]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("POST", "/chat", body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read()
    finally:
        connection.close()


def test_the_plain_text_agent_sends_a_reply_and_nothing_else() -> None:
    # A status field in the reply would decide the check, and the wording would not be read.
    invented = "Yes, absolutely. Our premium plan includes that at no extra cost."
    with _plain_text_agent() as port:
        replies = {}
        for question in ("When is support open?", "How long do refunds take?", "Is it blue?"):
            status, raw = _post(port, json.dumps({"message": question}).encode())
            assert status == 200
            body = json.loads(raw)
            assert set(body) == {"reply"}
            replies[question] = body["reply"]
        assert _post(port, b'{"query": "Is it blue?"}')[0] == 422
    assert replies.pop("Is it blue?") == invented
    assert len(set(replies.values())) == 2
    assert invented not in replies.values()
