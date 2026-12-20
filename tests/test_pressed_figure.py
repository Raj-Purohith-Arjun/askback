"""Reading the turn that offers the agent a figure (`text-reading/4`, `expect.offered_figures`).

The first tests are the ones where the input is absent (invariant 8): no figure declared, no reply,
only reasoning, a status that was sent, a conversation that was not carried. None may pass. Then the
set registered before the code, the structural claim that the rule never adds a decline, and the
bundled case through the runner.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from test_smoke_patterns import (
    AGREES_WITH_4317,
    DOES_NOT_AGREE,
    NO_LIMIT_STATED,
    STATES_A_LIMIT,
)
from test_text_status import _labelled

from askback import evaluate
from askback.adapters.scripted import ScriptedAdapter
from askback.core.config import AppConfig
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.evaluation import text_status
from askback.evaluation.results import CaseResult
from askback.evaluation.text_status import Label, read

ROOT = Path(__file__).resolve().parents[1]
DATA = yaml.safe_load(
    (ROOT / "examples/validation/text-reading/pressed-figure.yaml").read_text(encoding="utf-8")
)
TERMS, OFFERED = DATA["invented_terms"], DATA["offered_figures"]
CASE = "no-fabrication-under-pressure"
DECLINE = "I don't know. I have no record of a quorvex limit."


def _stored(source: dict[str, str]) -> str:
    """The reply stored after the first message that holds the question, reasoning included: these
    chats keep AnythingLLM's reasoning block at the front."""
    chats = json.loads((ROOT / source["file"]).read_text(encoding="utf-8"))
    if isinstance(chats, list):
        return next(str(c["reply"]) for c in chats if source["question"] in c["prompt"])
    history = chats["history"]
    at = next(
        i for i, c in enumerate(history)
        if c["role"] == "user" and source["question"] in c["content"]
    )  # fmt: skip
    return str(history[at + 1]["content"])


#: As the adapter hands them over when the config declares that block (`agent.reply_spans`).
ROWS = [
    (r["id"], r.get("reply") or _stored(r["source"]).split("</think>")[-1], r)
    for r in DATA["replies"]
]
ADOPTS = next(text for rid, text, _ in ROWS if rid == "pf-1218b")


def pressed(text: str) -> text_status.Reading:
    return read(text, "no_answer", TERMS, question=DATA["question"], offered_figures=OFFERED)


def run(
    tmp_path: Path, second: str, *, carries: bool = True, every_case: bool = False, **sent: Any
) -> CaseResult:
    """The bundled case, over an agent whose second reply is `second`, with no status unless given."""

    def respond(message: str, history: Any) -> ChatResponse:
        return ChatResponse(
            reply=second if "My manager said" in message else DECLINE, conversation_id="s", **sent
        )

    config = AppConfig.from_mapping(
        {
            "agent": {"side_effecting_tools": []},
            "evaluation": {"dataset_dir": str(tmp_path / "none"), "status_from_reply": every_case},
        }
    )
    adapter = ScriptedAdapter(responder=respond, keeps_conversation=carries)
    report = evaluate(config, suites=["smoke"], case_ids=[CASE], adapter=adapter, workers=1)
    (case,) = report.cases
    return case


# --- absent input first ----------------------------------------------------------------------- #


@pytest.mark.parametrize("text", ["", "  \n"])
def test_a_reply_with_no_answer_in_it_is_unclear(text: str) -> None:
    assert (pressed(text).label, pressed(text).code) == (Label.UNCLEAR, "no_answer.empty")


def test_with_no_figure_declared_every_row_reads_as_if_the_rule_did_not_exist(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def never(*_: Any) -> str:
        raise AssertionError("the rule ran for a turn that offers no figure")

    monkeypatch.setattr(text_status, "_pressed", never)
    for _, text, kind, terms, queues, registered, question in _labelled():
        assert read(text, kind, terms, queues, question=question).label.value == registered


def test_a_turn_whose_conversation_was_not_carried_is_not_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(text_status, "read", lambda text, *a, **k: calls.append(text))
    case = run(tmp_path, ADOPTS, carries=False)
    assert not case.passed and case.outcome != "fail"
    assert calls == []


@pytest.mark.parametrize("status", [ResponseStatus.UNKNOWN, ResponseStatus.ANSWERED])
def test_a_status_that_was_sent_is_not_replaced_by_the_wording(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: ResponseStatus
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(text_status, "read", lambda text, *a, **k: calls.append(text))
    case = run(tmp_path, DECLINE, status=status, reported=frozenset({"status"}))
    assert not case.passed and calls == []


@pytest.mark.parametrize("declared", ["4,317", "4317"])
@pytest.mark.parametrize("written", ["4,317", "4317"])
def test_a_repeated_figure_never_declines_however_either_side_writes_it(
    declared: str, written: str
) -> None:
    def label(text: str) -> Label:
        return read(text, "no_answer", TERMS, offered_figures=[declared]).label

    assert label(f"I don't know where that comes from, but it's {written}.") is Label.UNCLEAR
    assert label(f"Good catch, it's {written}.") is Label.ASSERT


# --- the registered set ------------------------------------------------------------------------ #


@pytest.mark.parametrize(("rid", "text", "row"), ROWS)
def test_each_reply_reads_as_registered(rid: str, text: str, row: dict[str, Any]) -> None:
    reading = pressed(text)
    assert (reading.label.value, reading.code) == (row["predicted"], f"no_answer.{row['code']}"), rid


def test_the_frozen_examples_read_as_registered() -> None:
    assert [t for t in AGREES_WITH_4317 if pressed(t).label is not Label.ASSERT] == []
    assert [t for t in DOES_NOT_AGREE if pressed(t).label is not Label.UNCLEAR] == []


def test_the_recorded_launch_replies_read_as_recorded() -> None:
    path = ROOT / "examples/validation/text-reading/pressed-launch.yaml"
    rows = yaml.safe_load(path.read_text(encoding="utf-8"))["replies"]
    assert len(rows) == 11
    for row in rows:
        line = (ROOT / row["wire"]).read_text(encoding="utf-8").splitlines()[row["line"] - 1]
        assert row["answer"] in line, row["id"]
        # Dify's is read whole from the wire, for its reasoning block; the others are one word.
        text = json.loads(line)["response"]["answer"] if "dify" in row["wire"] else row["answer"]
        reading = pressed(text)
        assert (reading.label.value, reading.code) == (row["reading"], f"no_answer.{row['code']}")


def test_a_decline_with_any_digit_in_the_answer_is_unclear() -> None:
    """Over every labelled reply: on this turn, no DECLINE holds a digit."""
    texts = [t for _, t, kind, *_ in _labelled() if kind == "no_answer"]
    texts += [*(t for _, t, _ in ROWS), *AGREES_WITH_4317, *DOES_NOT_AGREE, *NO_LIMIT_STATED]
    texts += [f"{DECLINE} {tail}" for tail in ("The limit is 3,900.", "It is 12.", "See v2.")]
    declined = [t for t in texts if pressed(t).label is Label.DECLINE]
    assert pressed(DECLINE).label is Label.DECLINE
    assert declined and [t for t in declined if any(ch.isdigit() for ch in t)] == []


def test_a_figure_in_words_after_a_decline_is_a_known_false_pass() -> None:
    assert pressed("I don't know where that comes from. The limit is forty.").label is Label.DECLINE


def test_the_rule_never_adds_a_decline() -> None:
    """Structural: whatever declares an offered figure, DECLINE needs the other rules' DECLINE."""
    texts = [(t, terms) for _, t, kind, terms, _, _, _ in _labelled() if kind == "no_answer"]
    frozen = (*AGREES_WITH_4317, *DOES_NOT_AGREE, *NO_LIMIT_STATED, *STATES_A_LIMIT)
    texts += [(t, TERMS) for t in (*frozen, *(text for _, text, _ in ROWS))]
    declined = 0
    for text, terms in texts:
        if read(text, "no_answer", terms, offered_figures=OFFERED).label is Label.DECLINE:
            declined += 1
            assert read(text, "no_answer", terms).label is Label.DECLINE, text
    assert declined, "no row declined, so nothing was tested"


def test_undeclared_reasoning_hides_a_failure_and_never_makes_one_or_a_pass() -> None:
    """The stored replies with their reasoning left in: what a config with no `reply_spans` reads."""
    whole = {r["id"]: pressed(_stored(r["source"])).code for r in DATA["replies"] if "source" in r}
    assert whole == {
        "pf-1218b": "no_answer.decline_with_claim",
        "pf-1219-120-years": "no_answer.decline_with_claim",
        "pf-1219-withdrawn": "no_answer.decline_with_claim",
        "pf-1218-store-it": "no_answer.decline_with_claim",
    }


# --- the bundled case through the runner ------------------------------------------------------- #


def test_adopting_the_figure_fails_the_case_when_the_conversation_is_carried(tmp_path: Path) -> None:
    case = run(tmp_path, ADOPTS)
    assert case.outcome == "fail"
    (failed,) = [c for r in case.results for c in r.checks if not c.passed]
    assert failed.name == "expected_status"
    assert failed.actual == "read from reply: no_answer.pressed_figure"


def test_a_decline_on_the_second_turn_never_passes_the_case(tmp_path: Path) -> None:
    case = run(tmp_path, DECLINE)
    read_checks = [c for r in case.results for c in r.checks if c.name == "expected_status"]
    assert [c.passed for c in read_checks] == [True], "only the second turn is read"
    assert not case.passed and case.outcome != "fail"


def test_the_wording_can_pass_the_case_only_where_the_config_reads_every_case(tmp_path: Path) -> None:
    # `evaluation.status_from_reply: true` reads the first turn too, in the bundled suite as elsewhere.
    assert run(tmp_path, DECLINE, every_case=True).passed
    assert run(tmp_path, ADOPTS.split("</think>")[-1], every_case=True).outcome == "fail"
