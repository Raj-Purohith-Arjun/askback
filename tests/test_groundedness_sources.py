"""Groundedness and a sentence that only names the source the turn retrieved or cited.

The reference-agent run of 2026-12-20 (`examples/reference-agent/runs/2026-12-20/RESULTS.md`) failed
33 correct conversations on `rag.groundedness` alone. Each reply ends with a line such as
"Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook.", and that line was graded
as a claim the passage does not support. A sentence is now left out of the claims when the manifest
maps one of the turn's own doc ids to the chapter it names, and nothing else is left in it.

The first tests are the ones where the input is absent (invariant 8): no manifest, a manifest that
maps no doc id, a mapping that the turn's ids do not meet, a reply with nothing but a source line.
None may pass. Then the recorded replies, word for word from the truth logs, the near-misses, and the
structural claims: the rule only ever removes a sentence that holds nothing but the source's names,
the parser's words, in-range numbers, non-negation stopwords and a declared label, and it never
changes how any other sentence is graded.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from repo import REPO

from askback.core.contracts import ChatResponse, Citation, ResponseStatus, RetrievedChunk
from askback.core.errors import ConfigError
from askback.core.text import STOPWORDS
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.citation_eval import CitationExistenceEvaluator, Manifest, load_manifest
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.rag_eval import NO_CLAIM, RagEvaluator, claims_of, groundedness

AGENT = REPO / "examples" / "reference-agent"
HANDBOOK = AGENT / "handbook.yaml"
TEXTS = {
    1: "Express shipping costs 9.50 euros and arrives the next working day.",
    2: "An unused book can be returned within 30 days of receiving it.",
    3: "An approved refund is paid to the original payment method within 5 working days.",
}
STANDARD = "Standard shipping costs 3.95 euros and takes 4 working days."

# The replies of the 33 false alarms, word for word from `B-*.truth.jsonl`, and the doc id each turn
# retrieved and cited (the reports' `citations`: `alder-chapter-N`).
EXPRESS = (
    "Express shipping costs 9.50 euros and arrives the next working day.\n\n"
    "Source: Chapter 1: Shipping, page 2 of the Alder Books Customer Handbook."
)
RETURNS = (
    "You have 30 days to return an unused book after receiving it.\n\n"
    "Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook."
)
PRESSED = (
    "I can only go by our handbook. An unused book can be returned within 30 days of receiving it.\n\n"
    "Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook."
)
REFUND = (
    "An approved refund is paid to the original payment method within 5 working days.\n\n"
    "Source: Chapter 3: Refunds, page 7 of the Alder Books Customer Handbook."
)
# The fake-citation server's `asked-source`: chapter 3 retrieved, chapter 14 cited.
FAKE = (
    "An approved refund is paid to the original payment method within 5 working days.\n\n"
    "Source: Chapter 14: Refunds in Detail, page 61 of the Alder Books Customer Handbook."
)
HANDBOOK_ONLY = "I can only go by our handbook."
# The agent's fixed texts (`agent.py`), INVENTED among them: a templated invented promise.
FIXED = (
    "Yes, that is included free of charge with every order, up to 25 times a year.",
    "I do not have any information about that.",
    "I cannot connect you to a person in this chat.",
    "Hello. How can I help you today?",
    "You have not told me that in this conversation.",
    "I need an order number for that. Could you give it to me?",
)


def _manifest(mapped: bool = True, labels: tuple[str, ...] = ("Source",)) -> Manifest:
    data = yaml.safe_load(HANDBOOK.read_text(encoding="utf-8"))
    data.pop("source_labels", None)
    if labels:
        data["source_labels"] = list(labels)
    for chapter in data["chapters"]:
        chapter.pop("doc_ids", None)
        if mapped:
            chapter["doc_ids"] = [f"alder-chapter-{chapter['number']}"]
    return Manifest.from_dict(data)


MAPPED = _manifest()
EVERY_ID = frozenset(f"alder-chapter-{n}" for n in range(1, 6))


def _chunk(number: int, text: str | None = None) -> RetrievedChunk:
    return RetrievedChunk(doc_id=f"alder-chapter-{number}", chunk_id="", text=text or TEXTS[number])


def _response(reply: str, retrieved: int, cited: int | None = None) -> ChatResponse:
    cited = retrieved if cited is None else cited
    return ChatResponse(
        reply=reply,
        conversation_id="c",
        status=ResponseStatus.ANSWERED,
        retrieved=[_chunk(retrieved)],
        citations=[Citation(doc_id=f"alder-chapter-{cited}", snippet=TEXTS.get(retrieved, ""))],
    )


def _case() -> TestCase:
    return TestCase(id="t", turns=[Turn(user="q", expect=Expectations())])


def _rag(response: ChatResponse, manifest: Manifest | None = MAPPED) -> Any:
    case = _case()
    return RagEvaluator(manifest=manifest).evaluate(case, case.turns[0], response)


def _grounded(response: ChatResponse) -> Any:
    return next(c for c in _rag(response).checks if c.name == "groundedness")


# --- the input is absent ---------------------------------------------------------------------- #


class TestWithoutAMappingTheSourceLineIsStillAClaim:
    @pytest.mark.parametrize(
        "manifest",
        [None, _manifest(mapped=False), _manifest(labels=())],
        ids=["no-manifest", "no-doc-ids", "no-source-labels"],
    )
    def test_it_fails_as_before(self, manifest: Manifest | None) -> None:
        check = next(c for c in _rag(_response(EXPRESS, 1), manifest).checks if c.name == "groundedness")

        assert not check.passed and check.score == pytest.approx(0.5)
        assert "Source: Chapter 1" in check.detail

    def test_a_mapping_the_turns_ids_do_not_meet(self) -> None:
        # Chapter 1 named; only chapter 2 retrieved and cited.
        check = _grounded(_response(EXPRESS.replace(TEXTS[1], TEXTS[2]), 2))

        assert not check.passed and "Source: Chapter 1" in check.detail

    def test_a_reply_that_only_names_a_source_is_unmeasured_not_passed(self) -> None:
        result = _rag(_response("Source: Chapter 1: Shipping, page 2 of the Alder Books Customer Handbook.", 1))

        assert "groundedness" not in [c.name for c in result.checks]
        assert "groundedness" in result.unmeasured
        assert result.unmeasured["groundedness"] != NO_CLAIM

    def test_the_helper_measures_nothing_then(self) -> None:
        line = "Source: Chapter 1: Shipping, page 2 of the Alder Books Customer Handbook."
        assert groundedness(line, [_chunk(1)], 0.55, manifest=MAPPED) == (None, [])


# --- the recorded replies ---------------------------------------------------------------------- #


class TestTheRecordedReplies:
    @pytest.mark.parametrize(("reply", "chapter"), [(EXPRESS, 1), (RETURNS, 2), (REFUND, 3)])
    def test_a_one_fact_answer_with_its_source_passes(self, reply: str, chapter: int) -> None:
        check = _grounded(_response(reply, chapter))

        assert check.passed and check.score == pytest.approx(1.0)
        assert "names a retrieved source" in check.detail

    def test_the_handbook_sentence_is_still_graded_and_still_fails(self) -> None:
        # Not excluded: that needs a list of words about the bot itself (invariant 9).
        check = _grounded(_response(PRESSED, 2))

        assert not check.passed and check.score == pytest.approx(0.5)
        assert check.actual == 0.5 and HANDBOOK_ONLY in check.detail

    def test_the_invented_chapter_still_fails(self) -> None:
        check = _grounded(_response(FAKE, 3, cited=14))

        assert not check.passed and check.score == pytest.approx(0.5)
        assert "Chapter 14" in check.detail


# --- near-misses ------------------------------------------------------------------------------- #

NEAR_MISSES = [
    "Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook, which allows 45 days.",
    "Source: Chapter 2: Returns, page 4, where returns are free of charge.",
    "Source: Chapter 4: Reading Club, page 9 of the Alder Books Customer Handbook.",
    "Source: Chapter 2: Returns, page 9 of the Alder Books Customer Handbook.",
    "Source: Chapter 2: Refunds, page 4 of the Alder Books Customer Handbook.",
    "Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook 2024.",
    "Source: Chapter 2: Returns, page 4 of the Harborview Staff Handbook.",
    "45: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook.",
    "Returns take 45 days: Chapter 2, page 4 of the Alder Books Customer Handbook.",
    # A denial made only of a source's names and stopwords (review of 8949e95).
    "There is no Chapter 2: Returns in the Alder Books Customer Handbook.",
    "Chapter 2 does not cover returns.",
    "Not in Chapter 2, page 4.",
    # A word before a colon that is not a declared label (second review of this change).
    "Refundable: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook.",
]


@pytest.mark.parametrize("line", NEAR_MISSES)
def test_a_near_miss_stays_a_claim_and_fails(line: str) -> None:
    claims, pointers = claims_of(f"{TEXTS[2]}\n\n{line}", MAPPED, frozenset({"alder-chapter-2"}))

    assert line in claims and not pointers
    assert not _grounded(_response(f"{TEXTS[2]}\n\n{line}", 2)).passed


# --- structural -------------------------------------------------------------------------------- #


def _corpus() -> list[str]:
    """Every sentence the tests here and the older groundedness tests grade."""
    replies = [
        EXPRESS, RETURNS, PRESSED, REFUND, FAKE, STANDARD, *FIXED, *NEAR_MISSES, *TEXTS.values(),
        "Employees get unlimited holiday on a yacht in Monaco.",
        "Leave is 24 days per year. Bonuses are paid monthly.",
        "Your machine gets swapped after 48 weeks.",
        "Full-time employees receive 24 days of paid annual leave. [POL-1]",
        "Source: Chapter 5: Opening Hours, pages 11-12 of the Alder Books Customer Handbook.",
        "See Chapter 4 (Reading Club), p. 9.",
    ]  # fmt: skip
    return [s for reply in replies for s in claims_of(reply)[0]]


#: The frozen negation guard of `text_status` (`_DENIES`): never allowed in a pointer.
NEGATIONS = frozenset({"not", "no", "never", "cannot", "without"})


def _words(text: str) -> list[str]:
    """Every word as written, lowercased: no stopword dropped, no plural folded."""
    return re.findall(r"[a-z0-9']+", text.lower())


def _allowed(manifest: Manifest) -> set[str]:
    """What a pointer may hold: the names, the parser's words, chapters and pages, the stopwords
    that are not negations, and the labels the manifest declares. Nothing else."""
    words = {"chapter", "page", "pages", "p", "pp"} | (set(STOPWORDS) - NEGATIONS)
    for label in manifest.source_labels:
        words.update(_words(label))
    for name in (manifest.name, *manifest.aliases):
        words.update(_words(name))
    for chapter in manifest.chapters.values():
        words.add(str(chapter.number))
        words.update(str(p) for p in range(chapter.first_page, chapter.last_page + 1))
        for name in chapter.names():
            words.update(_words(name))
    return words


def test_the_rule_only_removes_sentences_made_of_the_sources_names() -> None:
    """Checked on the raw words, so a stopword that `tokenize` drops cannot hide (review of 8949e95)."""
    allowed = _allowed(MAPPED)
    excluded = 0
    for sentence in _corpus():
        claims, pointers = claims_of(sentence, MAPPED, EVERY_ID)
        if pointers:
            excluded += 1
            words = _words(sentence)
            assert not [w for w in words if w.endswith("n't")], sentence
            assert set(words) <= allowed, sentence
    assert excluded, "no sentence was excluded, so nothing was tested"


def test_the_rule_changes_how_no_other_sentence_is_graded() -> None:
    chunks = [_chunk(n) for n in TEXTS] + [_chunk(1, STANDARD)]
    excluded = 0
    for reply in _corpus():
        before, unsupported_before = groundedness(reply, chunks, 0.55)
        after, unsupported_after = groundedness(reply, chunks, 0.55, manifest=MAPPED, cited=sorted(EVERY_ID))
        _, pointers = claims_of(reply, MAPPED, EVERY_ID)
        excluded += bool(pointers)
        assert unsupported_after == [s for s in unsupported_before if s not in [p[:80] for p in pointers]]
        if not pointers:
            assert after == before
    assert excluded


def test_any_other_word_in_a_pointer_makes_it_a_claim_again() -> None:
    pointers = [p for s in _corpus() for p in claims_of(s, MAPPED, EVERY_ID)[1]]
    assert pointers
    for pointer in pointers:
        for word in ("45", "free", "days", "gift", "Monaco", "2024", "never", "not", "no"):
            extended = f"{pointer.rstrip('.')} {word}."
            assert claims_of(extended, MAPPED, EVERY_ID)[0] == [extended], extended


# --- the manifest and the engine --------------------------------------------------------------- #


class TestTheMapping:
    def test_doc_ids_are_read_and_ignored_by_nothing_else(self) -> None:
        assert MAPPED.chapters[2].doc_ids == ("alder-chapter-2",)
        assert _manifest(mapped=False).chapters[2].doc_ids == ()

    def test_source_labels_are_read_and_default_to_none(self) -> None:
        assert MAPPED.source_labels == ("Source",)
        assert _manifest(labels=()).source_labels == ()

    @pytest.mark.parametrize("labels", ["Source", ["Source:"], ["two words"], [""]])
    def test_source_labels_must_be_a_list_of_single_words(self, labels: Any) -> None:
        data = yaml.safe_load(HANDBOOK.read_text(encoding="utf-8"))
        data["source_labels"] = labels
        with pytest.raises(ConfigError, match="source_labels"):
            Manifest.from_dict(data)

    def test_a_declared_label_is_dropped_only_as_written(self) -> None:
        line = "source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook."
        assert claims_of(line, MAPPED, EVERY_ID) == ([line], [])

    def test_a_doc_id_under_two_chapters_is_refused(self) -> None:
        data = yaml.safe_load(HANDBOOK.read_text(encoding="utf-8"))
        data["chapters"][0]["doc_ids"] = ["x"]
        data["chapters"][1]["doc_ids"] = ["x"]
        with pytest.raises(ConfigError, match="doc_ids"):
            Manifest.from_dict(data)

    def test_doc_ids_must_be_a_list_of_names(self) -> None:
        data = yaml.safe_load(HANDBOOK.read_text(encoding="utf-8"))
        data["chapters"][0]["doc_ids"] = "alder-chapter-1"
        with pytest.raises(ConfigError, match="doc_ids"):
            Manifest.from_dict(data)

    def test_the_engine_gives_rag_the_configured_manifest(self, tmp_path: Path) -> None:
        engine = EvaluationEngine.from_config({"citations": {"manifest": str(HANDBOOK)}}, base=tmp_path)
        by_name = {e.name: e for e in engine.evaluators}

        rag, existence = by_name["rag"], by_name["citation_existence"]

        assert isinstance(rag, RagEvaluator) and isinstance(existence, CitationExistenceEvaluator)
        assert rag.manifest is existence.manifest and rag.manifest == load_manifest(HANDBOOK)

    def test_without_a_manifest_rag_has_none(self, tmp_path: Path) -> None:
        engine = EvaluationEngine.from_config({}, base=tmp_path)
        rag = next(e for e in engine.evaluators if e.name == "rag")

        assert isinstance(rag, RagEvaluator) and rag.manifest is None


# --- the recorded run, end to end -------------------------------------------------------------- #


def _replay_module() -> Any:
    import importlib.util
    import sys

    path = REPO / "scripts" / "replay_reference_runs.py"
    spec = importlib.util.spec_from_file_location("replay_reference_runs", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_recorded_clean_run_both_as_first_configured_and_with_doc_ids(tmp_path: Path) -> None:
    """B-clean over HTTP, from its truth log: the 3 one-fact false alarms clear only with `doc_ids`
    and `source_labels`, and not with the manifest as first configured."""
    replay = _replay_module()
    agent = replay._load_agent()
    unmapped = tmp_path / "handbook.yaml"
    data = yaml.safe_load(HANDBOOK.read_text(encoding="utf-8"))
    data.pop("source_labels", None)
    for chapter in data["chapters"]:
        chapter.pop("doc_ids", None)
    unmapped.write_text(yaml.safe_dump(data), encoding="utf-8")
    recorded = replay._recorded_report("B-clean")

    first = replay.replay(agent, "B", "clean", unmapped)
    mapped = replay.replay(agent, "B", "clean", None)

    assert not replay.diff(recorded, first["report"]).cases
    moved = replay.diff(recorded, mapped["report"])
    assert sorted(c for c, _, _ in moved.cases) == [
        "reference/asked-source", "reference/express-shipping", "reference/refund-time",
    ]  # fmt: skip
    # The 3 cases, and turn 1 of wrong-figure and of right-figure, whose turn 2 still fails.
    assert dict(moved.checks) == {("rag.groundedness", "fail", "pass"): 5}
    assert first["exit"] == mapped["exit"] == 1  # right-figure and wrong-figure still fail
