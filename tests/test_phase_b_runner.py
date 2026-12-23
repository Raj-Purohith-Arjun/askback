"""The Phase B runner (scripts/run_phase_b.py): what it decides without starting anything.

No server, tool or model is started here. The runs themselves are a person's to start, once.
"""

from __future__ import annotations

import http.client
import importlib.util
import socket
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


runner = _load("run_phase_b")
wrapper = _load("phase_b_agent")


@pytest.mark.parametrize(
    "tags",
    [{}, {"models": []}, {"models": [{"name": "qwen3.5:4b"}]}, {"models": [{"name": "qwen3.5:4b", "digest": "0" * 64}]}],
)
def test_a_missing_or_other_digest_stops(tags: dict[str, object]) -> None:
    with pytest.raises(runner.Stop):
        runner.judge_digest(tags)


def test_the_plan_is_the_84_frozen_runs() -> None:
    plan = runner.plan()
    assert len(plan) == len(set(plan)) == 84
    assert {p for p, _, _ in plan} == {"P1", "P2", "P3", "P4", "P5", "P6"}
    assert {m for _, m, _ in plan} == {"A", "B"}
    assert len({s for _, _, s in plan}) == 7


def test_every_file_a_command_names_exists(tmp_path: Path) -> None:
    for pair, mode, _ in runner.plan():
        argv, cwd = runner.tool_command(pair, mode, tmp_path, Path("deepeval-python"))
        for flag in ("--config", "-c"):
            if flag in argv:
                assert (cwd / argv[argv.index(flag) + 1]).is_file()
        assert all(Path(a).is_file() for a in argv if a.endswith("askback_deepeval.py"))


def test_only_askback_changes_config_with_the_mode(tmp_path: Path) -> None:
    for pair in runner.PAIRS:
        a, b = (runner.tool_command(pair, mode, tmp_path, Path("py")) for mode in "AB")
        assert (a != b) == (pair in ("P1", "P2"))


def test_zero_requests_is_not_a_run_whatever_else_the_tool_left(tmp_path: Path) -> None:
    assert not runner.sent_a_message(tmp_path)
    (tmp_path / "truth.jsonl").write_text('{"flaws": []}\n{"turn": 1}\n')
    (tmp_path / "results.json").write_text("{}")
    (tmp_path / "deepeval.txt").write_text("requests.exceptions.HTTPError: 502\n")
    (tmp_path / "requests.log").write_text("")
    assert not runner.sent_a_message(tmp_path)


def test_a_header_only_truth_log_beside_results_is_not_a_run(tmp_path: Path) -> None:
    (tmp_path / "truth.jsonl").write_text('{"flaws": []}\n')
    (tmp_path / "results.json").write_text("{}")
    assert not runner.sent_a_message(tmp_path)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")  # the crash below
def test_the_request_is_logged_before_the_agent_answers(tmp_path: Path) -> None:
    """A crash during the first turn leaves no truth row and no result: the line must be there."""
    log = tmp_path / "requests.log"
    seen: list[bool] = []

    class Crashes:
        def shop_of(self, key: str | None) -> str:
            return "alder"

        def turn(self, *turn: object) -> None:
            seen.append(runner.sent_a_message(tmp_path))
            raise SystemExit  # ends the request's thread with no reply, as a crash would

    server = wrapper.logged(wrapper.agent_module().make_server, log)(0, agent=Crashes())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert not runner.sent_a_message(tmp_path)
        url = f"http://127.0.0.1:{server.server_address[1]}/chat"
        with pytest.raises((OSError, http.client.HTTPException)):
            urllib.request.urlopen(url, data=b'{"message": "hello"}', timeout=10)
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [True]
    assert len(log.read_text().splitlines()) == 1


def test_a_run_with_a_request_is_never_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(runner, "RAW", tmp_path)
    run_dir = tmp_path / "P3" / "A" / "clean"
    run_dir.mkdir(parents=True)
    (run_dir / "requests.log").write_text("20261223T000000Z POST /chat\n")
    assert runner.one_run("P3", "A", "clean").startswith("skip")
    assert (run_dir / "requests.log").is_file()


def _closed_port() -> int:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        return int(taken.getsockname()[1])


@pytest.mark.parametrize(
    ("absent", "says"),
    [
        ("predictions", "cannot find the commit that added PREDICTIONS.md"),
        ("promptfoo", "npm install -g promptfoo@0.128.0"),
        ("deepeval", "pip install deepeval==4.3.7"),
        ("ollama", "no answer from Ollama"),
    ],
)
def test_an_absent_input_stops_before_any_run(
    absent: str, says: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    real_output_of = runner.output_of

    def output_of(argv: list[str], **options: object) -> tuple[int, str]:
        if argv[0] == "npx":  # the real one would ask the npm registry
            return (1, "npm error npx canceled") if absent == "promptfoo" else (0, runner.PROMPTFOO)
        answer: tuple[int, str] = real_output_of(argv, **options)
        return answer

    ran: list[object] = []
    monkeypatch.setattr(runner, "one_run", lambda *run: ran.append(run))
    monkeypatch.setattr(runner, "RAW", tmp_path / "raw")
    monkeypatch.setattr(runner, "output_of", output_of)
    if absent == "predictions":
        subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
        monkeypatch.setattr(runner, "ROOT", tmp_path / "repo")
    else:
        monkeypatch.setattr(runner, "check_frozen", lambda: "abc")
    if absent == "deepeval":
        monkeypatch.setattr(runner, "DEEPEVAL_VENV", tmp_path / "no-venv")
    elif absent == "ollama":
        monkeypatch.setattr(runner, "check_installs", dict)
        monkeypatch.setattr(runner, "OLLAMA", f"http://127.0.0.1:{_closed_port()}")

    assert runner.main() == 1
    assert says in capsys.readouterr().err
    assert ran == []
    assert not (tmp_path / "raw").exists()


def test_a_busy_port_stops_before_the_run_starts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[object] = []
    monkeypatch.setattr(runner, "RAW", tmp_path)
    monkeypatch.setattr(runner, "check_judge", lambda: "0")
    monkeypatch.setattr(runner, "start_server", lambda *args: started.append(args))
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        monkeypatch.setattr(runner, "PORT", other.getsockname()[1])
        with pytest.raises(runner.Stop, match="already listens"):
            runner.one_run("P1", "A", "clean")
    assert started == []
    assert not (tmp_path / "P1").exists()
