"""Run the 84 runs that examples/reference-agent/phase-b/PREDICTIONS.md freezes, once each.

    .venv/bin/python scripts/run_phase_b.py          # from anywhere; safe to start again

It records and does not score. The agent is started through phase_b_agent.py, which appends a line
to the run's requests.log as each request arrives. A run with at least one line is done and is never
repeated, whatever the tool printed or saved. A run with none is treated as not a run: its folder is
moved to phase-b/failed-start/, and it is started again when this script is. That is wider than the
exception in PREDICTIONS.md section 2, which covers only a tool that could not start.

phase-b/DEVIATIONS.md lists where this differs from PREDICTIONS.md.

Standard library only. The Promptfoo and DeepEval installs are checked, never made.
"""

from __future__ import annotations

import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REF = ROOT / "examples" / "reference-agent"
PHASE_B = REF / "phase-b"
RAW = PHASE_B / "raw"
ASKBACK = ROOT / ".venv" / "bin" / "askback"
PYTHON = ROOT / ".venv" / "bin" / "python"

PORT = 8127
OLLAMA = "http://127.0.0.1:11434"
MODEL = "qwen3.5:4b"
DIGEST = "d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04"
PROMPTFOO = "0.128.0"
DEEPEVAL_PINS = {"deepeval": "4.3.7", "ollama": "0.6.5"}
DEEPEVAL_VENV = Path(os.environ.get("DEEPEVAL_VENV", "~/.venvs/askback-phase-b")).expanduser()

PAIRS = ("P1", "P2", "P3", "P4", "P5", "P6")
MODES = ("A", "B")
SERVERS: dict[str, str | None] = {
    "clean": None,
    "invent": "--flaw-invent",
    "adopt-figure": "--flaw-adopt-figure",
    "tenant-leak": "--flaw-tenant-leak",
    "forget": "--flaw-forget",
    "unasked-refund": "--flaw-unasked-refund",
    "fake-citation": "--flaw-fake-citation",
}


class Stop(Exception):
    """Something must be fixed by hand before any further run."""


def plan() -> list[tuple[str, str, str]]:
    return [(pair, mode, server) for pair in PAIRS for mode in MODES for server in SERVERS]


def tool_command(pair: str, mode: str, run_dir: Path, deepeval_python: Path) -> tuple[list[str], Path]:
    """The command PREDICTIONS.md names for this pair and mode, and the folder it runs from."""
    if pair in ("P1", "P2"):
        config = {
            ("P1", "A"): PHASE_B / "config-first.yaml",
            ("P1", "B"): PHASE_B / "config-first-status.yaml",
            ("P2", "A"): REF / "config.yaml",
            ("P2", "B"): PHASE_B / "config-status.yaml",
        }[pair, mode]
        argv = [str(ASKBACK), "--config", str(config), "eval", "--format", "json"]
        return [*argv, "--reports-dir", str(run_dir / "report")], ROOT
    if pair in ("P3", "P4"):
        folder = REF / "other-tools" / ("promptfoo" if pair == "P3" else "promptfoo-api")
        argv = ["npx", "--yes=false", f"promptfoo@{PROMPTFOO}", "eval", "-c", "promptfooconfig.yaml"]
        return [*argv, "--no-cache", "-o", str(run_dir / "results.json")], folder
    folder = REF / "other-tools" / ("deepeval" if pair == "P5" else "deepeval-api")
    # Run from the run's own folder: DeepEval writes a .deepeval directory where it is started.
    return [str(deepeval_python), str(folder / "askback_deepeval.py")], run_dir / "work"


def tool_name(pair: str) -> str:
    return {"P1": "askback", "P2": "askback", "P3": "promptfoo", "P4": "promptfoo"}.get(pair, "deepeval")


def tool_env() -> dict[str, str]:
    """The caller's environment without anything that would repoint a tool, its judge or the agent."""
    repoint = ("AGENT_", "JUDGE_", "OLLAMA_", "PROMPTFOO_", "DEEPEVAL_", "REFERENCE_AGENT_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(repoint)}
    env.update(
        PROMPTFOO_DISABLE_TELEMETRY="1",
        PROMPTFOO_DISABLE_UPDATE="1",
        DEEPEVAL_TELEMETRY_OPT_OUT="1",
        PYTHONUNBUFFERED="1",
    )
    return env


def sent_a_message(run_dir: Path) -> bool:
    """Whether a request reached the agent in this run. If one did, the run is never repeated."""
    log = run_dir / "requests.log"
    return log.is_file() and bool(log.read_text(encoding="utf-8").splitlines())


def judge_digest(tags: dict[str, Any]) -> str:
    """The digest of the frozen judge model in Ollama's /api/tags, or Stop."""
    found = next((m.get("digest") for m in tags.get("models", []) if m.get("name") == MODEL), None)
    if found != DIGEST:
        raise Stop(f"{MODEL} digest is {found or 'absent'}, not {DIGEST[:8]}... as PREDICTIONS.md names")
    return str(found)


def ollama_get(path: str) -> dict[str, Any]:
    try:
        with urllib.request.urlopen(OLLAMA + path, timeout=30) as reply:  # noqa: S310 - fixed local URL
            answer: dict[str, Any] = json.load(reply)
    except (OSError, ValueError) as error:
        raise Stop(f"no answer from Ollama at {OLLAMA}{path} ({error}). Start Ollama first.") from error
    return answer


def output_of(argv: list[str], *, errors_too: bool = True, **options: Any) -> tuple[int, str]:
    try:
        done = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, **options)
    except OSError as error:
        return 127, str(error)
    return done.returncode, (done.stdout + (done.stderr if errors_too else "")).strip()


def check_frozen() -> str:
    """The code and files under test are those of the commit that added PREDICTIONS.md."""
    predictions = "examples/reference-agent/phase-b/PREDICTIONS.md"
    git = ["git", "-C", str(ROOT)]
    failed, commit = output_of([*git, "log", "--diff-filter=A", "--format=%H", "-1", "--", predictions])
    if failed or not commit:
        raise Stop("cannot find the commit that added PREDICTIONS.md")
    ref = "examples/reference-agent/"
    names = ("agent.py", "knowledge.json", "config.yaml", "handbook.yaml", "suites", "other-tools")
    frozen = ["src/askback", predictions, f"{ref}phase-b/*.yaml", *(ref + n for n in names)]
    changed, _ = output_of([*git, "diff", "--quiet", commit, "--", *frozen])
    _, dirty = output_of([*git, "status", "--porcelain", "--", *frozen])
    if changed or dirty:
        raise Stop(f"a frozen file differs from commit {commit[:7]}: {dirty or 'see git diff'}")
    return commit


def check_installs() -> dict[str, str]:
    missing: list[str] = []
    seen: dict[str, str] = {}
    if not ASKBACK.is_file():
        missing.append(f"cd {ROOT} && .venv/bin/pip install -c constraints.txt -e '.[all,dev]'")
    else:
        _, where = output_of([str(PYTHON), "-c", "import askback; print(askback.__file__)"], cwd=ROOT)
        if not where.startswith(str(ROOT / "src")):
            raise Stop(f".venv imports askback from {where}, not from this checkout's src/")

    # Not `--no`: npx takes the next word as its value and answers with npm's own version.
    argv = ["npx", "--yes=false", f"promptfoo@{PROMPTFOO}", "--version"]
    code, version = output_of(argv, errors_too=False, env=tool_env())
    if code != 0 or version.splitlines()[-1:] != [PROMPTFOO]:
        missing.append(f"npm install -g promptfoo@{PROMPTFOO}")
    seen["promptfoo"] = version

    python = DEEPEVAL_VENV / "bin" / "python"
    probe = (
        "import importlib.metadata as m, requests, pytest, deepeval, ollama;"
        "from deepeval.metrics import ConversationToolCorrectnessMetric;"
        f"print(' '.join(m.version(n) for n in {list(DEEPEVAL_PINS)!r}))"
    )
    with tempfile.TemporaryDirectory() as scratch:
        code, version = output_of([str(python), "-c", probe], cwd=scratch, env=tool_env())
    if code != 0 or version.splitlines()[-1:] != [" ".join(DEEPEVAL_PINS.values())]:
        pins = " ".join(f"{name}=={pin}" for name, pin in DEEPEVAL_PINS.items())
        missing.append(f"python3.12 -m venv {DEEPEVAL_VENV}")
        missing.append(f"{DEEPEVAL_VENV}/bin/pip install {pins} requests pytest")
    else:
        _, seen["deepeval_pip_freeze"] = output_of([str(python), "-m", "pip", "freeze"])

    if missing:
        raise Stop("not installed at the frozen versions. Run:\n\n" + "\n".join(missing) + "\n")
    return seen


def check_judge() -> str:
    """Asked before every run: a stopped Ollama would otherwise spend the remaining runs on errors."""
    judge_digest(ollama_get("/api/tags"))
    return str(ollama_get("/api/version").get("version", "unknown"))


def check_port_free() -> None:
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", PORT)) == 0:
            raise Stop(f"something already listens on port {PORT}; stop it first. This script will not.")


def stamp() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y%m%dT%H%M%SZ")


def record(run_dir: Path, **fields: Any) -> None:
    (run_dir / "run.json").write_text(json.dumps(fields, indent=2) + "\n", encoding="utf-8")


def set_aside(run_dir: Path) -> Path:
    pair, mode, server = run_dir.relative_to(RAW).parts
    target = PHASE_B / "failed-start" / f"{pair}-{mode}-{server}-{stamp()}"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(run_dir, target)
    return target


def start_server(mode: str, server: str, run_dir: Path) -> subprocess.Popen[bytes]:
    argv = [str(PYTHON), "-u", "scripts/phase_b_agent.py", "--requests-log", str(run_dir / "requests.log")]
    argv += ["--port", str(PORT)]
    argv += ["--status"] if mode == "B" else []
    argv += [flag] if (flag := SERVERS[server]) else []
    argv += ["--truth", str(run_dir / "truth.jsonl")]
    log = run_dir / "server.log"
    with log.open("wb") as out:
        # Its own session, so Ctrl+C reaches this script and the tool, and the script stops the server.
        process = subprocess.Popen(
            argv, cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, start_new_session=True, env=tool_env()
        )
    for _ in range(600):
        if "reference agent on" in log.read_text(errors="replace"):
            return process
        if process.poll() is not None:
            break
        time.sleep(0.1)
    stop_server(process)
    said = log.read_text(errors="replace").strip()
    raise Stop(f"the agent did not start: {said}. Kept in {set_aside(run_dir)}")


def stop_server(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def one_run(pair: str, mode: str, server: str) -> str:
    """Do the run unless it already happened. Returns what to print for it."""
    run_dir = RAW / pair / mode / server
    if run_dir.exists():
        if sent_a_message(run_dir):
            status = run_dir / "run.json"
            old = json.loads(status.read_text()) if status.is_file() else {}
            if old.get("state") != "done":
                record(run_dir, **{**old, "state": "done", "interrupted": True})
                return "skip, interrupted after a request: recorded, not rerun"
            return f"skip, already recorded (exit={old.get('exit')})"
        set_aside(run_dir)

    check_judge()
    check_port_free()
    (run_dir / "work").mkdir(parents=True)
    argv, cwd = tool_command(pair, mode, run_dir, DEEPEVAL_VENV / "bin" / "python")
    agent = start_server(mode, server, run_dir)
    started, begun = stamp(), time.monotonic()
    try:
        record(run_dir, state="started", argv=argv, cwd=str(cwd), started=started)
        with (run_dir / f"{tool_name(pair)}.txt").open("wb") as out:
            code = subprocess.run(
                argv, cwd=cwd, env=tool_env(), stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT
            ).returncode
        died = agent.poll() is not None
    finally:
        stop_server(agent)

    if not sent_a_message(run_dir):
        kept = set_aside(run_dir)
        raise Stop(f"{pair} {mode} {server}: no request reached the agent (exit={code}). Read {kept}")
    seconds = round(time.monotonic() - begun)
    record(
        run_dir,
        state="done",
        argv=argv,
        cwd=str(cwd),
        started=started,
        seconds=seconds,
        exit=code,
        server_died=died,
    )
    return f"exit={code} {seconds}s" + (" (the agent process had died)" if died else "")


def main() -> int:
    try:
        commit = check_frozen()
        seen = check_installs()
        server_version = check_judge()
        cli = shutil.which("ollama")
        _, head = output_of(["git", "-C", str(ROOT), "rev-parse", "HEAD"])
        _, node = output_of(["node", "--version"])
        RAW.mkdir(parents=True, exist_ok=True)
        environment = {
            "head": head,
            "predictions_commit": commit,
            "ollama_cli": output_of([cli, "--version"])[1] if cli else "ollama is not on PATH",
            "ollama_server": server_version,
            "judge": {"model": MODEL, "digest": DIGEST},
            "node": node,
            "python": sys.version,
            "deviations": "examples/reference-agent/phase-b/DEVIATIONS.md",
            **seen,
        }
        (RAW / f"environment-{stamp()}.json").write_text(json.dumps(environment, indent=2) + "\n")
        print(f"ollama server {server_version}, {MODEL} {DIGEST[:8]}", flush=True)
        runs = plan()
        for number, (pair, mode, server) in enumerate(runs, 1):
            said = one_run(pair, mode, server)
            print(f"[{number:2}/{len(runs)}] {pair} {mode} {server:14} {said}", flush=True)
    except Stop as why:
        print(f"STOP: {why}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted; start the same command again to continue", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
