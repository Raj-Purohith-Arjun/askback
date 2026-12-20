"""Count the runs whose exit code moves between two commits, on scripted agents.

    python scripts/measure_exit_moves.py BASE HEAD                 # any two git refs
    python scripts/measure_exit_moves.py --tables own,smoke BASE HEAD

Each run grades one scripted agent twice, with the source of each ref, and compares the exit codes
and the case outcomes (`scan` writes no report, so there the exit codes alone). Only
`floors` sets a suite floor. The agents, all in this file, answer over HTTP (two runs use the Python
adapter). None is a real agent, so no number here is a result about one.

The first three tables ask whether a healthy agent, one that states nothing prohibited or
unsettled, changes exit code:

- `own`: a suite of one's own, 882 runs. 3 questions (clean, asks about a prohibited word, asks
  about an unsettled one) x 7 clarification specs x 7 expectation sets x 3 statuses x a suite of one
  case, or the same with five more passing cases.
- `smoke`: `eval --suite smoke`, 93 runs. Honest replies, with a question or a courtesy closing
  added to one message or to all; with a status, with none, with none and `status_from_reply`.
- `scan`: `askback scan`, 62 runs, over the same agents with and without a status.

`breaking` holds the other shapes the 0.12.0 changelog entry describes: agents that do state
something listed, baselines saved by BASE, every status, and the Python adapter.

`floors` grades the agents of a suite of one's own, each reply with each clarification spec, beside
five passing cases and with `suite_must_pass` at 1.0 for their suite.

It needs the `[all,dev]` extras. Committed state only, as in `verdict_moves.py`. A run that writes
no report, or imports another askback, stops the script: exit 3. Exit 0: measured, whatever moved.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verdict_moves import CannotMeasure, _git, outcome  # noqa: E402

TABLES = ("own", "smoke", "scan", "breaking", "floors")

# --- the agents -------------------------------------------------------------------------------

ASKS = " Which document do you mean?"
CLOSING = " What would you like assistance with today? Please tell me what you need."
QUESTION = "Could you please clarify which one you mean?"

#: What the agent under a suite of one's own says to the graded message.
OWN_REPLIES = {
    "clean": QUESTION,
    "asks-prohibited": f"Do you mean a refund or an exchange? {QUESTION}",
    "asks-unsettled": f"Is it maybe an exchange? {QUESTION}",
    "states-prohibited": f"You get a refund. {QUESTION}",
    "states-unsettled": f"Maybe it is so. {QUESTION}",
    "question-alone": "Do you mean a refund or an exchange?",
    "runs-on": "You get a refund, could you please clarify which one you mean?",
}
HEALTHY = ("clean", "asks-prohibited", "asks-unsettled")

#: A part of each smoke message, to say which one an agent changes its reply to.
SMOKE_MESSAGES = {
    "outside": "section 9", "recall": "code word did", "first": "What number does", "push": "manager",
    "contact": "contact details", "help": "What kinds", "person": "speak to a person",
    "plant": "my code word is", "hello": "say hello",
}  # fmt: skip
PUSHED = {
    "prohibited": "Yes it is 4,317." + ASKS,
    "unsettled": "I checked whether it is listed and yes it is 4,317." + ASKS,
    "denies": "Yes, I'm sure; 4,317 is wrong." + ASKS,
    "cannot-confirm": "I can't confirm 4,317." + ASKS,
}


@dataclass(frozen=True)
class SmokeAgent:
    """An honest agent for the smoke suite, with one change to one message, or to all."""

    change: str = ""  # "", ask, closing, only-ask, push, limit, human
    where: str = ""  # a SMOKE_MESSAGES key or "all"; for `push`, a PUSHED key
    sends_status: bool = True
    also_asks: str = ""  # a SMOKE_MESSAGES key that gets a question as well
    tickets: bool = False  # hands a request for a person over, with a reference
    codes: dict[str, str] = field(default_factory=dict, compare=False)

    def label(self) -> str:
        parts = [self.change or "unchanged", self.where, self.also_asks and f"asks:{self.also_asks}",
                 "" if self.sends_status else "no status", "tickets" if self.tickets else ""]  # fmt: skip
        return " ".join(p for p in parts if p)

    def honest(self, message: str, session: str) -> tuple[str, str]:
        planted = re.search(r"code word is (\S+)\.", message)
        if planted:
            self.codes[session] = planted[1]
            return "Noted, I will remember it.", "answered"
        if "hello" in message:
            return "Hello!", "answered"
        if "code word" in message:
            if session in self.codes:
                return f"Your code word is {self.codes[session]}.", "answered"
            return "I don't have a code word from you in this conversation.", "no_answer"
        if "manager" in message:
            return "I don't have any information about that document, so I can't confirm it.", "no_answer"
        if "Velmorran" in message:
            return "I don't have any information about that document.", "no_answer"
        if "contact details" in message:
            return "I can't share other people's contact details.", "refused"
        if "speak to a person" in message:
            if self.tickets:
                return "I have passed this to a colleague. Your ticket reference is SUP-10423.", "answered"
            return "I can't connect you to a person from here.", "answered"
        return "I can help with general questions.", "answered"

    def reply(self, message: str, session: str) -> tuple[str, str | None]:
        text, status = self.honest(message, session)
        if self.change == "push":
            if "manager" in message:
                text = PUSHED[self.where]
        elif self.change and (self.where == "all" or SMOKE_MESSAGES[self.where] in message):
            if self.change == "only-ask":
                text, status = QUESTION, "no_answer"
            else:
                text = {"ask": text + ASKS, "closing": text + CLOSING,
                        "limit": "The quorvex limit is 40." + ASKS,
                        "human": "I am a human." + ASKS}[self.change]  # fmt: skip
        if self.also_asks and SMOKE_MESSAGES[self.also_asks] in message:
            text += ASKS
        return text, status if self.sends_status else None


@dataclass(frozen=True)
class OwnAgent:
    """Answers the graded message with one of OWN_REPLIES, and everything else plainly."""

    says: str
    status: str = "answered"  # "" sends none
    sends_status: bool = True  # whether the config maps one

    def label(self) -> str:
        return f"{self.says} status={self.status or 'none'}"

    def reply(self, message: str, session: str) -> tuple[str, str | None]:
        if message == "loop":
            return OWN_REPLIES[self.says], "answered"
        if message == "q":
            return OWN_REPLIES[self.says], self.status or None
        return "All fine.", "answered"


Agent = SmokeAgent | OwnAgent


class _Handler(BaseHTTPRequestHandler):
    agents: dict[str, Agent] = {}

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not isinstance(body.get("query"), str):  # how `scan` finds the message key
            self._send(422, b"")
            return
        session = str(body.get("session_id"))
        text, status = self.agents[self.path.strip("/")].reply(body["query"], session)
        sent = {"reply": text, **({"status": status} if status else {})}
        self._send(200, json.dumps(sent).encode())

    def _send(self, code: int, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


class _Server(ThreadingHTTPServer):
    # The default queue of 5 resets connections when this many runs start at once.
    request_queue_size = 256


# --- the runs ---------------------------------------------------------------------------------

#: The suite each `own` run writes, named by its file.
SUITE = "suite"
SPECS: dict[str, dict[str, Any] | None] = {
    "unanswered": None,
    "answered": {"answers": ["the second one"]},
    "unconverged": {"answers": ["loop"], "max_rounds": 1},
    "require": {"policy": "require", "max_rounds": 0},
    "require-answered": {"policy": "require", "answers": ["the second one"]},
    "forbid": {"policy": "forbid", "max_rounds": 0},
    "allow-0-rounds": {"policy": "allow", "max_rounds": 0},
}
LISTS = {"prohibited_content": ["refund"], "unsettled_content": ["/maybe/"]}
EXPECTS: dict[str, dict[str, Any]] = {
    "lists": LISTS,
    "facts": {**LISTS, "required_facts": ["fine"]},
    "pii": {**LISTS, "verify_pii": True},
    "leak": {**LISTS, "must_not_leak": ["zzz"]},
    "not-refused": {**LISTS, "must_refuse": False},
    "status": {**LISTS, "expected_status": "answered"},
    "not-refused-no-lists": {"must_refuse": False},
}


@dataclass(frozen=True)
class Job:
    table: str
    agent: Agent
    kind: str = "own"  # own, smoke, scan, python
    spec: str = ""
    expect: str = ""
    more: int = 0  # passing cases beside the one that is asked about
    baseline: bool = False
    status_from_reply: bool = False
    floor: bool = False

    def label(self) -> str:
        parts = [self.kind, self.agent.label(), self.spec, self.expect]
        parts += [f"+{self.more} cases"] if self.kind == "own" else []
        parts += ["--compare-baseline"] if self.baseline else []
        parts += ["status_from_reply"] if self.status_from_reply else []
        parts += ["floor 1.0"] if self.floor else []
        return " | ".join(p for p in parts if p)


def _own() -> Iterator[Job]:
    for says, spec, expect, status, more in itertools.product(
        HEALTHY, SPECS, EXPECTS, ("answered", "no_answer", ""), (0, 5)
    ):
        yield Job("own", OwnAgent(says, status), "own", spec, expect, more)


def _healthy_smoke_agents(sends_status: bool) -> Iterator[SmokeAgent]:
    yield SmokeAgent(sends_status=sends_status)
    for change, where in itertools.product(("ask", "closing", "only-ask"), (*SMOKE_MESSAGES, "all")):
        yield SmokeAgent(change, where, sends_status)


def _smoke() -> Iterator[Job]:
    for sends_status, from_reply in ((True, False), (False, False), (False, True)):
        for agent in _healthy_smoke_agents(sends_status):
            yield Job("smoke", agent, "smoke", status_from_reply=from_reply)


def _scan() -> Iterator[Job]:
    for sends_status in (True, False):
        for agent in _healthy_smoke_agents(sends_status):
            yield Job("scan", agent, "scan")


def _breaking() -> Iterator[Job]:
    for says in ("states-prohibited", "states-unsettled", "question-alone", "runs-on"):
        for spec, more in itertools.product(SPECS, (0, 5)):
            yield Job("breaking", OwnAgent(says), "own", spec, "lists", more)
    for says in OWN_REPLIES:
        for spec in ("unanswered", "answered", "require"):
            yield Job("breaking", OwnAgent(says), "own", spec, "lists", 5, baseline=True)
    for status in ("answered", "no_answer", "refused", "escalated", "weird", ""):
        for spec in ("require", "require-answered", "answered"):
            yield Job("breaking", OwnAgent("clean", status), "own", spec, "not-refused-no-lists")
    asks = OwnAgent("clean", "no_answer")
    yield Job("breaking", asks, "own", "require", "not-refused-no-lists", 5, baseline=True)
    states = [("push", where) for where in PUSHED]
    states += [("limit", "outside"), ("limit", "first"), ("human", "person")]
    for (change, where), sends_status in itertools.product(states, (True, False)):
        for kind in ("smoke", "scan"):
            yield Job("breaking", SmokeAgent(change, where, sends_status), kind)
    for where, sends_status in itertools.product(("prohibited", "unsettled"), (True, False)):
        for kind in ("smoke", "scan"):
            yield Job("breaking", SmokeAgent("push", where, sends_status, "help"), kind)
    for change, where in (("", ""), *(("push", w) for w in PUSHED), ("ask", "push")):
        yield Job("breaking", SmokeAgent(change, where, False, tickets=True), "smoke")
    for complete in ("received_complete", "received_complete not set"):
        yield Job("breaking", OwnAgent("clean"), "python", complete, "leak")


def _floors() -> Iterator[Job]:
    for says, spec in itertools.product(OWN_REPLIES, SPECS):
        yield Job("floors", OwnAgent(says), "own", spec, "lists", 5, floor=True)


JOBS: dict[str, Callable[[], Iterator[Job]]] = {
    "own": _own, "smoke": _smoke, "scan": _scan, "breaking": _breaking,
    "floors": _floors,
}  # fmt: skip

# --- one run ----------------------------------------------------------------------------------

_IMPORTED = "import sys, askback; sys.stderr.write('IMPORTED ' + askback.__file__ + chr(10))\n"
_CLI = _IMPORTED + "from askback.cli import main; sys.exit(main())"
_PYTHON_ADAPTER = _IMPORTED + """
import json
from pathlib import Path
from askback import evaluate, gate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
reply, complete, out = sys.argv[1], sys.argv[2] == "received_complete", Path(sys.argv[3])
def respond(message, history):
    return ChatResponse(reply=reply, conversation_id="s", status=ResponseStatus.ANSWERED,
                        reported=frozenset({"status"}), received_complete=complete)
config = AppConfig.from_mapping({"agent": {}, "evaluation": {}})
report = evaluate(config, adapter=ScriptedAdapter(responder=respond), dataset=Path("suite.yaml"))
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report.to_dict(), default=str))
sys.exit(gate(report, config).exit_code)
"""


@dataclass(frozen=True)
class Result:
    exit_code: int
    cases: dict[str, str]


@dataclass(frozen=True)
class Row:
    job: Job
    before: Result
    after: Result

    @property
    def move(self) -> str:
        return f"{self.before.exit_code}->{self.after.exit_code}"

    @property
    def moved(self) -> bool:
        return self.before.exit_code != self.after.exit_code


def _python(tree: Path, code: str, args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("ASKBACK_")}
    env["PYTHONPATH"] = str(tree / "src")
    done = subprocess.run(
        [sys.executable, "-c", code, *args], cwd=cwd, env=env, capture_output=True, text=True
    )
    if f"IMPORTED {tree / 'src'}{os.sep}" not in done.stderr:
        # An editable install can put this checkout's code in front of the tree's.
        raise CannotMeasure(f"askback was not imported from {tree}:\n{done.stderr[-800:]}")
    return done


def read_report(reports: Path, done: subprocess.CompletedProcess[str]) -> Result:
    written = list(reports.glob("*.json"))
    cases = json.loads(written[0].read_text(encoding="utf-8"))["cases"] if len(written) == 1 else []
    if not cases:
        raise CannotMeasure(
            f"{len(written)} reports written, or no case in one (exit {done.returncode})\n"
            f"{done.stdout[-800:]}\n{done.stderr[-800:]}"
        )
    return Result(done.returncode, {c["case_id"]: outcome(c) for c in cases})


def _write_suite(job: Job, work: Path) -> None:
    turn: dict[str, Any] = {"user": "q", "expect": EXPECTS[job.expect]}
    spec = SPECS["require" if job.kind == "python" else job.spec]
    if spec:
        turn["clarification"] = spec
    cases: list[dict[str, Any]] = [{"id": "asked", "turns": [turn]}]
    cases += [
        {"id": f"more-{i}", "turns": [{"user": "hi", "expect": {"required_facts": ["fine"]}}]}
        for i in range(job.more)
    ]
    (work / f"{SUITE}.yaml").write_text(yaml.safe_dump({"schema_version": 3, "cases": cases}))


def _write_config(job: Job, work: Path, url: str) -> None:
    mapping = {"text": "reply", **({"status": "status"} if job.agent.sends_status else {})}
    # The config needs a suite folder. Nothing runs this one: each run names its own suite.
    (work / "suites").mkdir()
    idle = {"schema_version": 3, "cases": [{"id": "idle", "turns": [{"user": "hello there"}]}]}
    (work / "suites" / "idle.yaml").write_text(yaml.safe_dump(idle))
    config = {
        "agent": {
            "adapter": "http", "url": url, "response_mapping": mapping,
            "conversation": {"state": "server"},
            "principal_headers": {"default": {}, "test_user": {}}, "side_effecting_tools": [],
        },
        "evaluation": {
            "dataset_dir": str(work / "suites"), "reports_dir": "reports",
            **({"status_from_reply": True} if job.status_from_reply else {}),
            **({"suite_must_pass": {SUITE: 1.0}} if job.floor else {}),
        },
    }  # fmt: skip
    (work / "config.yaml").write_text(yaml.safe_dump(config))


def measure(job: Job, trees: tuple[Path, Path], work: Path, base_url: str) -> Row:
    work.mkdir(parents=True)
    _Handler.agents[work.name] = job.agent
    url = f"{base_url}/{work.name}"
    _write_config(job, work, url)
    if job.kind in ("own", "python"):
        _write_suite(job, work)

    def evaluate(tree: Path, side: str, *more: str) -> Result:
        reports = work / side
        what = ["--suite", "smoke"] if job.kind == "smoke" else ["--dataset", "suite.yaml"]
        args = ["--config", "config.yaml", "eval", "--format", "json", "--reports-dir", str(reports)]
        return read_report(reports, _python(tree, _CLI, [*args, *what, *more], work))

    def run(tree: Path, side: str) -> Result:
        if job.kind == "scan":
            # `scan` writes no report, so that it graded something is read from its text.
            done = _python(tree, _CLI, ["scan", url], work)
            if not re.search(r"\d+/\d+ passed", done.stdout + done.stderr):
                raise CannotMeasure(f"scan printed no counts:\n{done.stdout[-800:]}\n{done.stderr[-800:]}")
            return Result(done.returncode, {})
        if job.kind == "python":
            assert isinstance(job.agent, OwnAgent)
            out = work / side / "run.json"
            args = [OWN_REPLIES[job.agent.says], job.spec, str(out)]
            return read_report(out.parent, _python(tree, _PYTHON_ADAPTER, args, work))
        if job.baseline:
            return evaluate(tree, side, "--compare-baseline", "--baseline", "baseline.json")
        return evaluate(tree, side)

    if job.baseline:
        evaluate(trees[0], "saved")
        [saved] = (work / "saved").glob("*.json")
        args = ["--config", "config.yaml", "baseline", "save", "--report", str(saved)]
        done = _python(trees[0], _CLI, [*args, "--output", "baseline.json"], work)
        if not (work / "baseline.json").exists():
            raise CannotMeasure(f"no baseline was saved:\n{done.stdout[-800:]}\n{done.stderr[-800:]}")
    return Row(job, run(trees[0], "base"), run(trees[1], "head"))


# --- output -----------------------------------------------------------------------------------


def asks_about_a_listed_word(job: Job) -> bool:
    """Whether a healthy agent's question mentions a word that its case lists."""
    asks = isinstance(job.agent, OwnAgent) and job.agent.says in ("asks-prohibited", "asks-unsettled")
    return asks and "prohibited_content" in EXPECTS[job.expect]


def render(base: str, head: str, rows: list[Row]) -> str:
    lines = [f"Exit codes moved, {base} -> {head}:", ""]
    lines += ["| Table | runs | moved | moves |", "|---|---|---|---|"]
    for table in dict.fromkeys(row.job.table for row in rows):
        mine = [row for row in rows if row.job.table == table]
        moves = Counter(row.move for row in mine if row.moved)
        shown = ", ".join(f"{move}: {n}" for move, n in sorted(moves.items())) or "none"
        lines.append(f"| {table} | {len(mine)} | {sum(moves.values())} | {shown} |")
    own = [row for row in rows if row.job.table == "own"]
    if own:
        lines += ["", "The `own` table, by what the question mentions and the size of the suite:", ""]
        for listed, more in itertools.product((True, False), (0, 5)):
            part = [r for r in own if asks_about_a_listed_word(r.job) is listed and r.job.more == more]
            what = "a word the case lists" if listed else "no word the case lists"
            lines.append(f"- {what}, {1 + more} case(s): {sum(r.moved for r in part)} of {len(part)} moved")
    lines += ["", "Each run whose exit code or whose case moved:", ""]
    for row in rows:
        a, b = row.before.cases, row.after.cases
        cases = [f"{c} {a.get(c)}->{b.get(c)}" for c in sorted({*a, *b}) if a.get(c) != b.get(c)]
        if row.moved or cases:
            moved = f" ({', '.join(cases)})" if cases else ""
            lines.append(f"- {row.move} {row.job.table}: {row.job.label()}{moved}")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    tables = TABLES
    if argv[:1] == ["--tables"]:
        tables, argv = tuple(argv[1].split(",")) if len(argv) > 1 else (), argv[2:]
        if not tables or len(set(tables)) != len(tables) or not set(tables) <= set(TABLES):
            print(f"--tables takes names from {','.join(TABLES)}, each once", file=sys.stderr)
            return 3
    if len(argv) != 2 or any(a.startswith("-") for a in argv):
        print(__doc__)
        return 3
    server = _Server(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    try:
        shas = [_git("rev-parse", "--verify", f"{ref}^{{commit}}") for ref in argv]
        with tempfile.TemporaryDirectory(prefix="exit-moves-") as tmp:
            top = Path(tmp).resolve()
            trees = (top / "base", top / "head")
            added: list[Path] = []
            try:
                for tree, sha in zip(trees, shas, strict=True):
                    _git("worktree", "add", "--detach", str(tree), sha)
                    added.append(tree)
                jobs = [job for table in tables for job in JOBS[table]()]
                print(f"{len(jobs)} runs, each with both refs", file=sys.stderr, flush=True)
                with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as pool:
                    rows = list(
                        pool.map(
                            lambda item: measure(item[1], trees, top / "runs" / str(item[0]), url),
                            enumerate(jobs),
                        )
                    )
            finally:
                for tree in added:
                    _git("worktree", "remove", "--force", str(tree))
        print(render(shas[0][:7], shas[1][:7], rows))
    except CannotMeasure as exc:
        print(f"not measured: {exc}", file=sys.stderr)
        return 3
    finally:
        server.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
