"""Grade the recorded replies of the reference-agent run of 2026-12-20 again, with this checkout.

    python scripts/replay_reference_runs.py                         # the manifest as committed
    python scripts/replay_reference_runs.py --manifest PATH         # another manifest, e.g. as first configured

What it replays: the 14 runs in `examples/reference-agent/runs/2026-12-20/`, A (without `--status`)
and B (with it), one per server. For each run it reads `<run>.truth.jsonl`, the truth log, which
records each reply that was sent, word for word. It starts `examples/reference-agent/agent.py`'s own
`Agent`, with that run's flaws and `--status` for B. In place of Ollama, the model returns the recorded
draft for each turn whose log says the draft was sent (`"source": "model"`), and an empty draft, which
the agent's guard refuses, for each turn whose draft was replaced (`"source": "guard"`). So the
passages, the citations, the tool calls, the status and the source line all come from the agent's
code, as they did in the run. Only the model's wording comes from the log. Then it runs
`askback eval --format json` against that agent, with the run's config (`config.yaml` for A,
`config-status.yaml` for B).

It stops with exit 3, measuring nothing, when a replayed reply, its fired flaws, its tool calls or its
source differ from the log in any turn, when a logged turn was not replayed, or when an eval did not finish. A
replay that does not reproduce the run would measure a different conversation.

What it prints, per run: the verdict moves against the run's recorded report, counted as
`scripts/verdict_moves.py` counts them (`diff`), the pass/fail counts and the exit code, both recorded
and replayed. Since every reply is checked against the log, a move comes from askback's code, suite or
config (the manifest among it), not from the agent's wording.

It needs no Ollama and sends nothing outside this machine. The agent listens on a free port on
127.0.0.1.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
AGENT_DIR = ROOT / "examples" / "reference-agent"
RUN_DIR = AGENT_DIR / "runs" / "2026-12-20"
SERVERS = ("clean", "invent", "adopt-figure", "tenant-leak", "forget", "unasked-refund", "fake-citation")
CONFIGS = {"A": AGENT_DIR / "config.yaml", "B": RUN_DIR / "config-status.yaml"}

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verdict_moves import diff, outcome  # noqa: E402


class CannotMeasure(Exception):
    """The replay is not the run it replays; nothing is reported."""


def _load_agent() -> Any:
    spec = importlib.util.spec_from_file_location("reference_agent", AGENT_DIR / "agent.py")
    if spec is None or spec.loader is None:
        raise CannotMeasure("examples/reference-agent/agent.py could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up while it loads
    spec.loader.exec_module(module)
    return module


def _case(conversation_id: str) -> str:
    """`run_x.y:reference:express-shipping` -> `express-shipping`, the same in every run."""
    return conversation_id.rsplit(":", 1)[-1]


def _truth(path: Path) -> tuple[dict[str, Any], dict[tuple[str, int], dict[str, Any]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header, rows = json.loads(lines[0]), [json.loads(line) for line in lines[1:]]
    by_turn: dict[tuple[str, int], dict[str, Any]] = {}
    for row in rows:
        key = (_case(row["conversation"]), row["turn"])
        if key in by_turn:
            raise CannotMeasure(f"{path.name}: {key} is logged twice, so which reply to replay is unclear")
        by_turn[key] = row
    return header, by_turn


def _draft(row: dict[str, Any]) -> str:
    """The model's own words: the sent reply without the source line the agent appends."""
    if row["source"] != "model":
        return ""
    return str(row["reply"]).rsplit("\n\nSource: ", 1)[0]


class _Recorded:
    """The model, replaced by the log: `key` is set to the turn being answered before each draft."""

    name = "recorded"

    def __init__(self, rows: dict[tuple[str, int], dict[str, Any]]) -> None:
        self.rows = rows
        self.key: tuple[str, int] | None = None

    def draft(self, messages: list[dict[str, str]]) -> str:
        if self.key not in self.rows:
            raise CannotMeasure(f"the agent asked for a draft for {self.key}, which the log does not hold")
        return _draft(self.rows[self.key])


def _replay_agent(module: Any, flaws: list[str], status: bool, model: _Recorded) -> Any:
    # The agent is loaded from a file at run time, so mypy cannot see the class it extends.
    class Replay(module.Agent):  # type: ignore[misc,name-defined]
        lock = threading.Lock()

        def turn(self, shop: str, message: str, conversation_id: str | None) -> dict[str, Any] | None:
            with self.lock:  # the key must be the turn being answered
                talk = self._open.get(conversation_id or "")
                model.key = (_case(conversation_id or ""), (talk.turns if talk else 0) + 1)
                return super().turn(shop, message, conversation_id)

    return Replay(flaws, model=model, status=status)


def _config(mode: str, port: int, manifest: Path | None, work: Path) -> Path:
    source = CONFIGS[mode]
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    evaluation = data["evaluation"]
    evaluation["dataset_dir"] = str((source.parent / evaluation["dataset_dir"]).resolve())
    evaluation["reports_dir"] = str(work / "reports")
    citations = evaluation["citations"]
    citations["manifest"] = str(manifest or (source.parent / citations["manifest"]).resolve())
    data["agent"]["url"] = f"http://127.0.0.1:{port}/chat"
    target = work / f"config-{mode}.yaml"
    target.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return target


@contextlib.contextmanager
def _serving(module: Any, agent: Any) -> Iterator[int]:
    server = module.make_server(0, agent=agent)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def _recorded_report(run: str) -> dict[str, Any]:
    found = sorted((RUN_DIR / f"{run}-report").glob("run_*.json"))
    if len(found) != 1:
        raise CannotMeasure(f"{run}-report holds {len(found)} reports, not 1")
    return dict(json.loads(found[0].read_text(encoding="utf-8")))


def _recorded_exits() -> dict[str, int]:
    exits: dict[str, int] = {}
    for line in (RUN_DIR / "exits.txt").read_text(encoding="utf-8").splitlines():
        run, _, code = line.partition(" exit=")
        exits[run] = int(code)
    return exits


def replay(module: Any, mode: str, server: str, manifest: Path | None) -> dict[str, Any]:
    run = f"{mode}-{server}"
    header, rows = _truth(RUN_DIR / f"{run}.truth.jsonl")
    model = _Recorded(rows)
    agent = _replay_agent(module, header["flaws"], mode == "B", model)
    with tempfile.TemporaryDirectory() as tmp, _serving(module, agent) as port:
        work = Path(tmp)
        config = _config(mode, port, manifest, work)
        done = subprocess.run(
            [sys.executable, "-m", "askback", "--config", str(config), "eval", "--format", "json",
             "--reports-dir", str(work / "reports")],
            capture_output=True, text=True, cwd=work, check=False,
        )  # fmt: skip
        reports = sorted((work / "reports").glob("run_*.json"))
        if done.returncode == 3 or len(reports) != 1:
            raise CannotMeasure(f"{run}: the eval did not finish (exit {done.returncode}): {done.stderr[-400:]}")
        report = json.loads(reports[0].read_text(encoding="utf-8"))
    replayed = {(_case(r["conversation"]), r["turn"]): r for r in agent.turns}
    if set(replayed) != set(rows):
        raise CannotMeasure(f"{run}: turns replayed {sorted(set(replayed) ^ set(rows))} differ from the log")
    for key, row in rows.items():
        again = replayed[key]
        for field in ("reply", "fired", "source", "tools"):
            if again[field] != row[field]:
                raise CannotMeasure(f"{run} {key}: {field} {again[field]!r} is not the logged {row[field]!r}")
    return {"run": run, "report": report, "exit": done.returncode}


def _counts(report: dict[str, Any]) -> str:
    outcomes = Counter(outcome(c) for c in report["cases"])
    return f"{outcomes['pass']} / {outcomes['fail']}" + "".join(
        f", {outcomes[k]} {k}" for k in ("unmeasured", "error") if outcomes[k]
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, help="grade with this manifest in place of the config's")
    options = parser.parse_args(argv)
    manifest = options.manifest.resolve() if options.manifest else None
    module = _load_agent()
    exits = _recorded_exits()
    print(f"Manifest: {manifest or 'as each config names it'}\n")
    print("| Run | Recorded pass / fail | Replayed | Exit, recorded / replayed | Case moves | Check moves |")
    print("|---|---|---|---|---|---|")
    totals: Counter[tuple[str, str, str]] = Counter()
    case_total = 0
    try:
        for mode in ("A", "B"):
            for server in SERVERS:
                done = replay(module, mode, server, manifest)
                before = _recorded_report(done["run"])
                moves = diff(before, done["report"])
                totals.update(moves.checks)
                case_total += len(moves.cases)
                cases = "; ".join(f"{c} {a} to {b}" for c, a, b in moves.cases) or "0"
                checks = sum(moves.checks.values())
                print(
                    f"| {done['run']} | {_counts(before)} | {_counts(done['report'])} | "
                    f"{exits[done['run']]} / {done['exit']} | {cases} | {checks} |"
                )
    except CannotMeasure as error:
        print(f"\ncannot measure: {error}", file=sys.stderr)
        return 3
    print(f"\nCases moved: {case_total}. Checks moved: {sum(totals.values())}.")
    for (check, old, new), count in sorted(totals.items()):
        print(f"- {check}: {old} to {new}, {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
