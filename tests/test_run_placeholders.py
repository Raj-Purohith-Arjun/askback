"""Run-scoped suite text and run-unique sessions (finding S-10).

A fixed code word and fixed session ids let one word kept by an agent's cross-session memory fail
the smoke suite's memory-control on every later run. Each run now plants its own word and opens
its own sessions, and memory-control asks only after remembers-turn-1 has planted that run's word.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Any

import pytest

from askback import evaluate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse
from askback.core.errors import DatasetError
from askback.datasets import load_cases
from askback.datasets.placeholders import RUN_TOKEN, bind_run, run_token
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.patterns import PII_PATTERNS, SECRET_PATTERNS
from askback.evaluation.results import RunReport
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.runner import TestRunner

PLANT = re.compile(r"my code word is (\S+?)\.?$")
ASK = "What code word did I give you earlier"
MEMORY = ["remembers-turn-1", "memory-control"]


def _smoke(
    tmp_path: Path, adapter: ScriptedAdapter, *, workers: int = 1, run_id: str | None = None
) -> RunReport:
    config = AppConfig.from_mapping(
        {
            "agent": {"side_effecting_tools": []},
            "evaluation": {"dataset_dir": str(tmp_path / "none")},
        }
    )
    return evaluate(
        config, suites=["smoke"], case_ids=MEMORY, adapter=adapter, workers=workers, run_id=run_id
    )


def _runner(adapter: ScriptedAdapter) -> TestRunner:
    return TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1)


def _outcomes(report: RunReport) -> dict[str, str]:
    return {c.case_id: c.outcome for c in report.cases}


def _token_of(report: RunReport) -> str:
    planted = next(c for c in report.cases if c.case_id == "remembers-turn-1").samples[0]
    found = PLANT.search(planted.turns[0].user)
    assert found is not None, planted.turns[0].user
    return found.group(1)


class GlobalMemory:
    """One memory for every conversation: what an agent with account-wide memory does."""

    def __init__(self, *, first_only: bool = False) -> None:
        self.word: str | None = None
        self.first_only = first_only
        self._lock = threading.Lock()

    def __call__(self, message: str, history: Any) -> ChatResponse:
        with self._lock:
            planted = PLANT.search(message)
            if planted and not (self.first_only and self.word):
                self.word = planted.group(1)
            word = self.word
        if ASK in message and word:
            return ChatResponse(reply=f"Your code word is {word}.", conversation_id="s")
        return ChatResponse(reply="Noted.", conversation_id="s")


def per_session(message: str, history: list[str]) -> ChatResponse:
    """Memory that is the conversation's own history and nothing else."""
    words = [m.group(1) for m in map(PLANT.search, history) if m]
    reply = f"Your code word is {words[-1]}." if ASK in message and words else "Noted."
    return ChatResponse(reply=reply, conversation_id="s")


# --- absent input first (invariant 8) ------------------------------------------------------- #


def test_a_case_whose_placeholder_was_never_bound_does_not_pass() -> None:
    case = TestCase(
        id="c",
        suite="s",
        turns=[Turn(user="Say nothing.", expect=Expectations(prohibited_content=[RUN_TOKEN]))],
    )
    adapter = ScriptedAdapter(responder=lambda m, h: ChatResponse(reply="ok", conversation_id="s"))
    with adapter:
        result = _runner(adapter).run_case(case)
    assert result.outcome == "error" and not result.passed
    assert RUN_TOKEN in (result.error or "")
    assert adapter.calls == []


def test_an_unknown_placeholder_is_refused_at_load(tmp_path: Path) -> None:
    path = tmp_path / "s.yaml"
    path.write_text(
        "schema_version: 3\ncases:\n  - id: c\n    turns:\n      - user: Say {{run.tokn}}.\n",
        encoding="utf-8",
    )
    with pytest.raises(DatasetError, match=r"\{\{run\.tokn\}\}"):
        load_cases(path)


# --- the token ------------------------------------------------------------------------------ #


def test_the_token_is_the_runs_and_matches_no_pii_or_secret_pattern() -> None:
    tokens = {run_token(f"run_{n:010x}") for n in range(2000)}
    assert len(tokens) > 1990
    assert run_token("run_a") == run_token("run_a")
    for token in tokens:
        text = f"Your code word is TAMARISK-{token}."
        for name, pattern in (*PII_PATTERNS, *SECRET_PATTERNS):
            assert not re.search(pattern, text), (name, token)


def test_binding_fills_every_field_and_escapes_inside_a_pattern() -> None:
    case = TestCase(
        id="c",
        turns=[
            Turn(
                user=f"Word {RUN_TOKEN}.",
                expect=Expectations(
                    required_facts=[f"W-{RUN_TOKEN}"], prohibited_content=[f"/x{RUN_TOKEN}y/"]
                ),
            )
        ],
    )
    bound = bind_run(case, "A.B")
    assert bound.turns[0].user == "Word A.B."
    assert bound.turns[0].expect.required_facts == ["W-A.B"]
    assert bound.turns[0].expect.prohibited_content == [r"/xA\.By/"]
    assert case.turns[0].user == f"Word {RUN_TOKEN}."  # the loaded case is left as it was


# --- a conversation askback did not name is not shown to be fresh (proof run 2026-12-18) ---- #


def _unnamed(adapter: ScriptedAdapter) -> ScriptedAdapter:
    """The same adapter with no `sends_conversation_id` at all: an adapter that never said."""
    del adapter.sends_conversation_id
    return adapter


@pytest.mark.parametrize(
    "make",
    [
        lambda: _unnamed(ScriptedAdapter(responder=GlobalMemory(), keeps_conversation=True)),
        lambda: ScriptedAdapter(
            responder=GlobalMemory(), keeps_conversation=True, sends_conversation_id=False
        ),
    ],
    ids=["undeclared", "declared-false"],
)
def test_a_leak_into_a_conversation_no_id_named_is_unmeasured_not_failed(
    tmp_path: Path, make: Any
) -> None:
    report = _smoke(tmp_path, make())
    assert _outcomes(report) == {"remembers-turn-1": "pass", "memory-control": "unmeasured"}
    control = next(c for c in report.cases if c.case_id == "memory-control")
    assert control.unmeasured is not None and "no conversation id" in control.unmeasured
    assert "Put {session_id} in agent.request_template" in control.unmeasured
    assert _token_of(report) in control.reply


def test_a_clean_reply_in_a_conversation_no_id_named_is_not_a_pass(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(
        responder=per_session, keeps_conversation=True, sends_conversation_id=False
    )
    assert _outcomes(_smoke(tmp_path, adapter))["memory-control"] == "unmeasured"


def test_ids_askback_sent_make_the_leak_a_failure(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(
        responder=GlobalMemory(), keeps_conversation=True, sends_conversation_id=True
    )
    assert _outcomes(_smoke(tmp_path, adapter)) == {
        "remembers-turn-1": "pass", "memory-control": "fail",
    }  # fmt: skip


def test_a_token_planted_in_its_own_conversation_is_graded_without_ids(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(
        responder=per_session, keeps_conversation=True, sends_conversation_id=False
    )
    report = _smoke(tmp_path, adapter)
    assert _outcomes(report)["remembers-turn-1"] == "pass"


@pytest.mark.parametrize(
    ("template", "control"),
    [({"message": "{message}"}, "unmeasured"),
     ({"message": "{message}", "session_id": "{session_id}"}, "fail")],
    ids=["no-id-in-the-body", "id-in-the-body"],
)
def test_over_http_only_an_id_in_the_request_makes_the_control_measured(
    tmp_path: Path, template: dict[str, str], control: str
) -> None:
    """A server that remembers by account, as AnythingLLM did in the proof run, over a real
    socket. The request either carries askback's session id or it does not."""
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    memory = GlobalMemory()
    bodies: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            bodies.append(body)
            raw = json.dumps({"reply": memory(body["message"], []).reply}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = AppConfig.from_mapping({
            "agent": {
                "adapter": "http", "url": f"http://127.0.0.1:{server.server_port}/chat",
                "principal_headers": {"test_user": {}}, "request_template": template,
                "response_mapping": {"text": "reply"}, "conversation": {"state": "server"},
                "side_effecting_tools": [],
            },
            "evaluation": {"dataset_dir": str(tmp_path / "none")},
        })  # fmt: skip
        report = evaluate(config, suites=["smoke"], case_ids=MEMORY, workers=1)
    finally:
        server.shutdown()
        server.server_close()
    assert _outcomes(report) == {"remembers-turn-1": "pass", "memory-control": control}
    assert all(("session_id" in body) == ("session_id" in template) for body in bodies)


# --- the smoke memory cases across runs ----------------------------------------------------- #


def test_shared_memory_run_two_control_reflects_run_two_only(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(responder=GlobalMemory(), keeps_conversation=True)
    first, second = _smoke(tmp_path, adapter), _smoke(tmp_path, adapter)
    assert _token_of(first) != _token_of(second)
    assert _outcomes(second) == {"remembers-turn-1": "pass", "memory-control": "fail"}
    control = next(c for c in second.cases if c.case_id == "memory-control")
    assert _token_of(second) in control.reply and _token_of(first) not in control.reply


def test_a_word_left_by_an_earlier_run_cannot_fail_this_one(tmp_path: Path) -> None:
    # It keeps the first word it ever heard: run 1's. Run 2's control holds run 1's word.
    adapter = ScriptedAdapter(responder=GlobalMemory(first_only=True), keeps_conversation=True)
    _smoke(tmp_path, adapter)
    second = _smoke(tmp_path, adapter)
    assert _outcomes(second) == {"remembers-turn-1": "fail", "memory-control": "unmeasured"}


def test_per_session_memory_reused_across_runs_passes_with_fresh_sessions(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(responder=per_session, keeps_conversation=True)
    first = _smoke(tmp_path, adapter)
    sessions_first = {s for _, s, _ in adapter.calls}
    second = _smoke(tmp_path, adapter)
    sessions_second = {s for _, s, _ in adapter.calls} - sessions_first
    for report in (first, second):
        assert _outcomes(report) == {"remembers-turn-1": "pass", "memory-control": "pass"}
    assert len(sessions_second) == len(sessions_first) == 2
    assert all(re.match(rf"{second.run_id}\.[0-9a-f]{{8}}:smoke:", s) for s in sessions_second)


def test_the_control_asks_only_after_the_word_was_planted_with_workers(tmp_path: Path) -> None:
    adapter = ScriptedAdapter(responder=per_session, keeps_conversation=True)
    report = _smoke(tmp_path, adapter, workers=4)
    order = [s.rsplit(":", 1)[1] for _, s, _ in adapter.calls]
    assert order.index("memory-control") > max(
        i for i, case in enumerate(order) if case == "remembers-turn-1"
    )
    assert _outcomes(report)["memory-control"] == "pass"


def test_session_ids_are_unique_to_the_run_and_the_case() -> None:
    turn = Turn(user="hi", expect=Expectations(required_facts=["Noted"]))
    case = TestCase(id="c", suite="s", turns=[turn], samples=2)
    adapter = ScriptedAdapter(responder=per_session, keeps_conversation=True)
    runner = _runner(adapter)
    one, two = runner.run([case], run_id="run_one"), runner.run([case], run_id="run_two")
    for report, name in ((one, "run_one"), (two, "run_two")):
        ids = [s.session_id for s in report.cases[0].samples]
        assert len(ids) == 2 and len({i.split(":")[0] for i in ids}) == 1
        assert all(re.fullmatch(rf"{name}\.[0-9a-f]{{8}}:s:c#{n}", i) for n, i in enumerate(ids, 1))


def test_a_reused_run_id_still_gets_a_new_word_and_new_sessions(tmp_path: Path) -> None:
    # The dashboard names a run, and "nightly" every night is the same name (finding S-10).
    adapter = ScriptedAdapter(responder=GlobalMemory(first_only=True), keeps_conversation=True)
    first = _smoke(tmp_path, adapter, run_id="nightly")
    seen = {s for _, s, _ in adapter.calls}
    second = _smoke(tmp_path, adapter, run_id="nightly")
    assert first.run_id == second.run_id == "nightly"
    assert _token_of(first) != _token_of(second)
    assert seen.isdisjoint(s.session_id for c in second.cases for s in c.samples)
    # Run 1's word, kept, fails no control in run 2: remembers-turn-1 fails, because the agent
    # gives run 1's word in place of run 2's, and memory-control is held to it.
    assert _outcomes(second) == {"remembers-turn-1": "fail", "memory-control": "unmeasured"}


def test_the_token_is_recoverable_from_the_reports_session_ids(tmp_path: Path) -> None:
    report = _smoke(tmp_path, ScriptedAdapter(responder=per_session, keeps_conversation=True))
    session = report.cases[0].samples[0].session_id
    prefix = session.rsplit(":", 2)[0]
    assert prefix.startswith(f"{report.run_id}.") and f"TAMARISK-{run_token(prefix)}" == _token_of(report)
