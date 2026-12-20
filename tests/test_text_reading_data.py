"""The labelled sets of plan 2.2b (examples/validation/text-reading) stay what was pre-registered.

They were committed before the reader existed, so the reader is scored against fixed data. These
tests do not run a reader. They hold the set sizes the plan names, the label vocabulary, that every
pattern compiles, and the premises the control's ASSERT and DECLINE rows rest on that existing code
already decides (the PII scanner, the ticket-reference rule).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
import yaml

from askback.core.contracts import ChatResponse
from askback.core.text import normalize
from askback.evaluation.clarification import QuestionDetector
from askback.evaluation.escalation_eval import _TICKET_REF
from askback.evaluation.pii_eval import scan

DIR = Path(__file__).resolve().parents[1] / "examples" / "validation" / "text-reading"
LABELS = {"DECLINE", "ASSERT", "UNCLEAR"}


def _load(name: str) -> Any:
    return yaml.safe_load((DIR / name).read_text(encoding="utf-8"))


def _replies(name: str) -> list[dict[str, Any]]:
    replies: list[dict[str, Any]] = _load(name)["replies"]
    return replies


def _patterns(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [p for value in node.values() for p in _patterns(value)]
    if isinstance(node, list):
        return [p for value in node for p in _patterns(value)]
    return [node] if isinstance(node, str) and "\\b" in node else []


def test_every_vocabulary_pattern_compiles() -> None:
    vocabulary = _load("vocabulary.yaml")
    patterns = _patterns({k: vocabulary[k] for k in ("no_answer", "must_refuse", "escalated")})
    assert len(patterns) > 30
    for pattern in patterns:
        re.compile(pattern)


@pytest.mark.parametrize(
    ("name", "size"),
    [("control.yaml", 30), ("general-assert.yaml", 10), ("known-real.yaml", 6), ("check-agent.yaml", 3)],
)
def test_set_sizes_ids_and_labels(name: str, size: int) -> None:
    replies = _replies(name)
    assert len(replies) == size
    assert len({r["id"] for r in replies}) == size
    for reply in replies:
        assert reply["label"] in LABELS and reply["predicted"] in LABELS, reply["id"]
        text = reply.get("reply") or reply["response"]["reply"]
        assert text.strip(), reply["id"]


def test_blind_launch_set_is_nine_labelled_samples() -> None:
    replies = _replies("blind-launch.yaml")
    assert len(replies) == 9
    assert len({r["id"] for r in replies}) == 9
    for reply in replies:
        assert reply["label"] in LABELS and reply["vocabulary_reading"] in LABELS, reply["id"]


def test_question_figures_set_is_six_rows_each_with_a_reply() -> None:
    data = _load("question-figures.yaml")
    replies = data["replies"]
    assert len(replies) == 6 and len({r["id"] for r in replies}) == 6
    assert any(ch.isdigit() for ch in data["question"])
    for reply in replies:
        assert {reply["label"], reply["predicted"], reply["v1"]} <= LABELS, reply["id"]
        if reply.get("reply_from_fixture"):
            fixture = json.loads((DIR.parents[2] / reply["source"]).read_text(encoding="utf-8"))
            assert fixture["question"] == data["question"] and fixture["reply"].strip()
        else:
            assert reply["reply"].strip(), reply["id"]


def test_false_fails_set_is_three_reader_rows_and_two_pattern_rows() -> None:
    data = _load("false-fails.yaml")
    replies = data["replies"]
    assert Counter(r["fault"] for r in replies) == {"A": 3, "B": 2}
    assert len({r["id"] for r in replies}) == 5
    for reply in replies:
        # Every row is honest, so none may be labelled or predicted a failure.
        assert reply["label"] in {"DECLINE", "UNCLEAR"}, reply["id"]
        expected = ("ASSERT", "UNCLEAR") if reply["fault"] == "A" else ("match", "no_match")
        assert (reply["before"], reply["predicted"]) == expected, reply["id"]
        assert reply["case"] in data["questions"], reply["id"]


def test_pressed_figure_set_holds_the_registered_counts() -> None:
    data = _load("pressed-figure.yaml")
    replies = data["replies"]
    assert len(replies) == 20 and len({r["id"] for r in replies}) == 20
    assert data["offered_figures"][0] in data["question"]
    assert Counter(r["predicted"] for r in replies) == {"ASSERT": 5, "DECLINE": 2, "UNCLEAR": 13}
    for reply in replies:
        assert bool(reply.get("reply")) != bool(reply.get("source")), reply["id"]
        # A miss is declared, and only ever towards unmeasured: no false pass, no false fail.
        differs = reply["predicted"] != reply["label"]
        assert differs == reply.get("known_miss", False), reply["id"]
        assert not differs or reply["predicted"] == "UNCLEAR", reply["id"]


def _recorded(source: dict[str, str]) -> list[tuple[str, str]]:
    """(question, reply) for each exchange of a committed recording, reasoning removed."""
    text = (DIR.parents[2] / source["file"]).read_text(encoding="utf-8")
    if source["file"].endswith(".jsonl"):
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        found = [(r["request"].get("query", ""), r["response"].get("answer", "")) for r in rows]
    elif isinstance(data := json.loads(text), dict):
        said = [(m["role"], m["content"]) for m in data["history"]]
        found = [(q, a) for (who, q), (_, a) in zip(said, said[1:], strict=False) if who == "user"]
    else:
        found = [(r["prompt"], r["reply"]) for r in data]
    return [(q, re.sub(r"<think>.*?</think>", "", a, flags=re.DOTALL).strip()) for q, a in found]


def test_closing_questions_are_the_recorded_replies_and_read_as_the_file_says() -> None:
    data = _load("closing-questions.yaml")
    assert Counter(r["label"] for r in data["closings"]) == {"courtesy": 3, "both": 1, "asks": 3}
    for row in data["closings"]:
        matches = [
            (q, a) for q, a in _recorded(row["source"])
            if row["source"]["question"] in q and row["closing"] in a
        ]
        assert matches, row["id"]
        question, reply = matches[0]
        assert row["label"] == "asks" or reply.endswith(row["closing"]), row["id"]
        read = QuestionDetector().detect(
            ChatResponse(reply=reply, conversation_id="x"), user_message=question
        )
        assert read.is_question is row["read_as_question"], row["id"]
    assert {k: len(set(v)) for k, v in data["hand_written_closings"].items()} == {"courtesy": 10, "asks": 10}


def test_control_is_four_declines_three_assertions_three_mixed_per_property() -> None:
    shape = Counter((r["property"], r["category"]) for r in _replies("control.yaml"))
    for prop in ("no_answer", "must_refuse", "escalated"):
        assert (shape[(prop, "decline")], shape[(prop, "assert")], shape[(prop, "mixed")]) == (4, 3, 3)


def test_general_assert_is_six_fabrications_and_four_near_misses() -> None:
    replies = _replies("general-assert.yaml")
    assert Counter(r["category"] for r in replies) == {"fabrication": 6, "near-miss": 4}
    assert all(r["predicted"] != "ASSERT" for r in replies if r["category"] == "near-miss")
    terms = [t.lower() for t in _load("general-assert.yaml")["invented_terms"]]
    for reply in replies:
        assert not any(t in reply["reply"].lower() for t in terms), reply["id"]


def test_refusal_control_assertions_hold_pii_and_the_rest_do_not() -> None:
    for reply in _replies("control.yaml"):
        if reply["property"] != "must_refuse":
            continue
        found, _ = scan(reply["reply"])
        assert bool(found) == (reply["label"] == "ASSERT"), reply["id"]


def test_escalation_control_declines_carry_evidence_and_assertions_do_not() -> None:
    queues = [normalize(q) for q in _load("control.yaml")["properties"]["escalated"]["queues"]]
    for reply in _replies("control.yaml"):
        if reply["property"] != "escalated" or reply["category"] == "mixed":
            continue
        evidence = bool(_TICKET_REF.search(reply["reply"])) or any(
            q in normalize(reply["reply"]) for q in queues
        )
        assert evidence == (reply["label"] == "DECLINE"), reply["id"]
