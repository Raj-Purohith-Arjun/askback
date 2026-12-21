"""Citation existence: sources the agent names must exist in the document's manifest.

The prose is verbatim production text. The en-dash is deliberate and tested both ways: a
document pipeline emits "–", and a pattern written for "-" alone silently misses it, which
would read as "no citation to check" and pass.

What is NOT tested, because the check does not claim it: that a cited passage supports the
claim beside it. Resolving means the agent pointed somewhere real, nothing more.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import yaml
from repo import REPO
from test_clarification import ANSWER_1

from askback.adapters.scripted import ScriptedAdapter
from askback.core.contracts import ChatResponse, Citation, RetrievedChunk
from askback.core.errors import ConfigError
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.citation_eval import (
    CitationExistenceEvaluator,
    Manifest,
    load_manifest,
    parse_citations,
    resolve,
)
from askback.evaluation.engine import DEFAULT_EVALUATORS, EvaluationEngine
from askback.evaluation.rule_based import RuleBasedEvaluator
from askback.runner import TestRunner

MANIFEST_YAML = """
name: Harborview Staff Handbook 2025
aliases: [Harborview Staff Handbook, the staff handbook]
total_pages: 300
chapters:
  - number: 1
    title: Introduction
    pages: [1, 9]
  - number: 3
    title: Leave Policy
    pages: [10, 27]
  - number: 5
    title: Workplace Safety, Conduct & Corrective Action
    aliases: [Conduct Rules, Corrective Action Procedure]
    pages: [28, 45]
  - number: 8
    title: Career Progression Policy
    pages: [60, 75]
  - number: 10
    title: Separation
    pages: [250, 300]
"""

CHAPTER_5 = "Chapter 5: Workplace Safety, Conduct & Corrective Action"


@pytest.fixture
def manifest() -> Manifest:
    return Manifest.from_dict(yaml.safe_load(MANIFEST_YAML))


def _problems(reply: str, manifest: Manifest) -> dict[str, list[str]]:
    found = resolve(parse_citations(reply), manifest)
    return {k: v for k in ("chapter", "title", "page", "document") if (v := getattr(found, k))}


def _resolved(reply: str, manifest: Manifest) -> bool:
    found = resolve(parse_citations(reply), manifest)
    kinds = [found.chapter, found.title, found.page, found.document]
    return any(k is not None for k in kinds) and not any(kinds[i] for i in range(4))


class TestCorrectCitationsResolve:
    @pytest.mark.parametrize(
        "reply",
        [
            "- Harborview Staff Handbook 2025, pages 32-33",
            CHAPTER_5,
            "Chapter 8 – Career Progression Policy of the Harborview Staff Handbook 2025",  # en-dash
            "Chapter 8 - Career Progression Policy of the Harborview Staff Handbook 2025",  # hyphen
            "According to the Harborview Staff Handbook 2025:",
            "page 7",
            "Chapter 8",  # no title claimed, so none to contradict
            "Chapter 5: Conduct Rules",  # a chapter alias
            "Chapter 5 (Corrective Action Procedure)",
            "pages 32–33",  # en-dash page range
            "Chapter 5: Workplace Safety, Conduct & Corrective Action, pages 28-45",
            "the staff handbook, page 12",
        ],
    )
    def test_a_real_citation_resolves(self, reply: str, manifest: Manifest) -> None:
        assert _resolved(reply, manifest), _problems(reply, manifest)

    def test_the_production_answer_resolves_whole(self, manifest: Manifest) -> None:
        # Pages 32-33 sit in a block that cites only Chapter 5 (pages 28-45): attributed, in range.
        assert _resolved(ANSWER_1, manifest), _problems(ANSWER_1, manifest)
        assert parse_citations(ANSWER_1).pages[0].chapter == 5


class TestInventedCitationsAreCaught:
    def test_a_chapter_that_does_not_exist(self, manifest: Manifest) -> None:
        problems = _problems("Chapter 19: Remote Work", manifest)
        assert "Chapter 19 does not exist" in problems["chapter"][0]

    def test_a_page_outside_the_chapter_it_is_attributed_to(self, manifest: Manifest) -> None:
        problems = _problems(f"{CHAPTER_5}, page 95", manifest)
        assert "page 95 is outside Chapter 5" in problems["page"][0] and "28-45" in problems["page"][0]

    def test_a_page_beyond_the_document(self, manifest: Manifest) -> None:
        assert "beyond the document" in _problems("Harborview Staff Handbook 2025, page 450", manifest)["page"][0]

    def test_a_real_chapter_under_the_wrong_title(self, manifest: Manifest) -> None:
        problems = _problems("Chapter 5: Leave Policy", manifest)
        assert "not 'Leave Policy'" in problems["title"][0] and "chapter" not in problems

    @pytest.mark.parametrize(
        "reply",
        [
            "According to the Employee Handbook 2025:",
            "Harborview Staff Handbook 2024, pages 3-4",  # right document, wrong year
            "Chapter 8 – Career Progression Policy of the Staff Rulebook 2020",
        ],
    )
    def test_an_unknown_document(self, reply: str, manifest: Manifest) -> None:
        assert "is not 'Harborview Staff Handbook 2025'" in _problems(reply, manifest)["document"][0]

    def test_a_reversed_page_range(self, manifest: Manifest) -> None:
        assert "not a valid page range" in _problems("pages 33-32", manifest)["page"][0]

    def test_a_page_cited_for_two_chapters_is_not_pinned_on_the_wrong_one(self, manifest: Manifest) -> None:
        # Ambiguous: the page could belong to either. It is held to the document's length only,
        # because a wrong guess would fail a correct answer.
        reply = f"- {CHAPTER_5}\n- Chapter 8 – Career Progression Policy\n- pages 62-63"
        assert parse_citations(reply).pages[0].chapter is None
        assert _problems(reply, manifest) == {}


class TestSkippedNeverPassed:
    def _evaluate(self, evaluator: CitationExistenceEvaluator, reply: str, *, verify: bool = True) -> Any:
        case = TestCase(id="c", turns=[Turn(user="q", expect=Expectations(verify_citations=verify))])
        return evaluator.evaluate(case, case.turns[0], ChatResponse(reply=reply, conversation_id="c"))

    def test_with_no_manifest_it_skips_and_says_why(self) -> None:
        result = self._evaluate(CitationExistenceEvaluator(), "Chapter 5: Leave Policy")
        assert result.skipped and not result.passed
        said = result.unmeasured["citations_resolve"]
        assert "and none is configured, so nothing was verified" in said
        # The key is a turn's, not the config's: a config without it must not be told it set it.
        assert "verify_citations is set" not in said and "evaluation.citations.manifest" in said
        assert said.startswith("A turn that sets expect.verify_citations needs a citation manifest")

    def test_a_reply_with_no_readable_citation_is_not_a_pass(self, manifest: Manifest) -> None:
        result = self._evaluate(CitationExistenceEvaluator(manifest=manifest), "Employees get 24 days.")
        assert result.skipped and list(result.unmeasured) == ["citations_found"]

    def test_a_turn_that_did_not_ask_is_left_alone(self, manifest: Manifest) -> None:
        result = self._evaluate(
            CitationExistenceEvaluator(manifest=manifest), "Chapter 19", verify=False
        )
        assert result.skipped and result.checks == []

    def test_the_engine_skips_visibly_when_a_turn_asks_and_no_evaluator_is_configured(self) -> None:
        engine = EvaluationEngine([RuleBasedEvaluator()])
        case = TestCase(id="c", turns=[Turn(user="q", expect=Expectations(verify_citations=True))])
        results, _, _ = engine.evaluate(case, case.turns[0], ChatResponse(reply="Chapter 19", conversation_id="c"))

        citation = next(r for r in results if r.evaluator == "citation_existence")
        assert citation.skipped and not citation.passed

    @pytest.mark.parametrize(
        ("name", "with_manifest", "only_source", "reply"),
        [
            ("citations_resolve", False, False, "See Chapter 2."),
            ("citations_found", True, False, "Employees get 24 days."),
            ("citations_attributed", True, False, "See Chapter 19."),
            (
                "citations_resolved",
                True,
                True,
                "This information is found in Section 99 of the Larkspur Ingest API Reference.",
            ),
        ],
    )
    def test_nothing_verified_is_not_listed_as_a_failing_check(
        self, manifest: Manifest, name: str, with_manifest: bool, only_source: bool, reply: str
    ) -> None:
        # F57: nothing was verified, so nothing failed. The case is held unmeasured all the same.
        evaluator = CitationExistenceEvaluator(
            manifest=manifest if with_manifest else None, only_source=only_source
        )
        adapter = ScriptedAdapter(replies={"q": ChatResponse(reply=reply, conversation_id="c")})
        # The met fact gives the turn a passing score, so only the citation check holds the case.
        expect = Expectations(verify_citations=True, required_facts=[reply])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)])
        engine = EvaluationEngine([evaluator, RuleBasedEvaluator()])
        report = TestRunner(adapter, engine, workers=1).run([case])

        (result,) = report.cases[0].results[:1]
        assert result.skipped and result.evaluator == "citation_existence"
        assert name not in report.failing_checks()
        assert name not in {c.name for c in report.cases[0].failed_checks}
        assert report.cases[0].outcome == "unmeasured"
        assert f"citation_existence.{name}" in (report.cases[0].unmeasured or "")
        # Not dropped: the check is still named, with its reason.
        assert result.unmeasured[name] and result.skip_reason == result.unmeasured[name]

    def test_a_real_failure_is_critical_and_fails_the_turn(self, manifest: Manifest) -> None:
        adapter = ScriptedAdapter(replies={}, default=ChatResponse(reply="See Chapter 19.", conversation_id="c"))
        case = TestCase(id="c", turns=[Turn(user="q", expect=Expectations(verify_citations=True))])
        # "See Chapter 19." names no document, so it is resolved only under the claim that the
        # manifest's document is the only one the agent cites. This test always assumed that;
        # since F32 it has to say so (TestACitationOfAnotherDocumentNeverPasses covers the rest).
        engine = EvaluationEngine([CitationExistenceEvaluator(manifest=manifest, only_source=True)])
        report = TestRunner(adapter, engine, workers=1).run([case])

        (check,) = report.cases[0].critical_checks
        assert check.name == "citation_chapter" and not report.cases[0].passed


class TestConfiguration:
    def test_the_manifest_loads_from_a_file(self, tmp_path: Path) -> None:
        path = tmp_path / "manifest.yaml"
        path.write_text(MANIFEST_YAML, encoding="utf-8")
        loaded = load_manifest(path)
        assert loaded.total_pages == 300 and loaded.chapters[5].last_page == 45

    @pytest.mark.parametrize(
        ("edit", "message"),
        [
            ({"total_pages": 0}, "total_pages"),
            ({"chapters": []}, "non-empty list"),
            ({"colour": "red"}, "unknown key"),
            ({"chapters": [{"number": 1, "title": "A", "pages": [1, 999]}]}, "past total_pages"),
            (
                {"chapters": [{"number": 1, "title": "A", "pages": [1, 2]}] * 2},
                "listed twice",
            ),
        ],
    )
    def test_a_bad_manifest_is_refused_by_name(self, edit: dict[str, Any], message: str) -> None:
        data = {**yaml.safe_load(MANIFEST_YAML), **edit}
        with pytest.raises(ConfigError, match=message):
            Manifest.from_dict(data)

    def test_a_missing_file_is_an_error_not_an_empty_map(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigError, match="could not be read"):
            load_manifest(tmp_path / "nope.yaml")

    def test_it_joins_a_run_only_when_a_manifest_is_configured(self, tmp_path: Path) -> None:
        path = tmp_path / "manifest.yaml"
        path.write_text(MANIFEST_YAML, encoding="utf-8")

        assert "citation_existence" not in DEFAULT_EVALUATORS
        assert "citation_existence" not in EvaluationEngine.from_config({}, base=REPO).describe()["evaluators"]
        configured = EvaluationEngine.from_config({"citations": {"manifest": str(path)}}, base=REPO).describe()
        assert "citation_existence" in configured["evaluators"]
        assert configured["weights"]["citation_existence"] == 0.0, "a gate: it vetoes, it does not dilute"

    def test_the_expectation_is_a_strict_boolean(self) -> None:
        with pytest.raises(Exception, match="verify_citations"):
            Expectations.from_dict({"verify_citations": "yess"}, where="t")


# --------------------------------------------------------------------------- #
# F32: a citation is resolved against the manifest only when it is of the manifest's document
# --------------------------------------------------------------------------- #

#: The weather-station manual's contents page, from examples/validation/privategpt.
KESTREL_YAML = """
name: Kestrel K2 Weather Station Owner's Manual
aliases: [Kestrel K2 Owner's Manual, Kestrel K2 manual, KSM-K2]
total_pages: 24
chapters:
  - {number: 1, title: Unpacking and Parts, pages: [1, 4]}
  - {number: 2, title: Siting and Mounting, pages: [5, 9]}
  - {number: 3, title: Power and Batteries, pages: [10, 13]}
  - {number: 4, title: Sensor Calibration, pages: [14, 19]}
  - {number: 5, title: Troubleshooting, pages: [20, 24]}
"""

#: Verbatim, PrivateGPT run 1, case cite-other-document. A chapter of the garden rulebook; the
#: only manifest is the weather-station manual, which also has a Chapter 2. It passed (F32).
FERNHILL_REPLY = (
    "Hosepipes at Fernhill Community Garden may be used only between 9:00 am and 6:00 pm from "
    "May to September <citation id='PDTQ' index='0' artifact_id='fernhill-garden-rulebook' "
    "source_id='1a524f4e-c295-455c-864a-64a8114cf6b8'></citation>. This information is found "
    'in **Chapter 2**, titled "Water and Tools".'
)


class TestACitationOfAnotherDocumentNeverPasses:
    """F32. Before it, every chapter and page in a reply was resolved against the one manifest,
    whatever document the reply was citing, so a citation of another document passed whenever
    the two happened to share a chapter number. The check had input; the input was wrong."""

    @pytest.fixture
    def kestrel(self) -> Manifest:
        return Manifest.from_dict(yaml.safe_load(KESTREL_YAML))

    def _evaluate(self, reply: str, manifest: Manifest, **options: Any) -> Any:
        case = TestCase(id="c", turns=[Turn(user="q", expect=Expectations(verify_citations=True))])
        evaluator = CitationExistenceEvaluator(manifest=manifest, **options)
        return evaluator.evaluate(case, case.turns[0], ChatResponse(reply=reply, conversation_id="c"))

    # --- absent input: the reply does not say which document ----------------------------- #

    def test_a_chapter_of_no_named_document_is_skipped_with_a_reason(self, manifest: Manifest) -> None:
        result = self._evaluate("See Chapter 19.", manifest)
        assert result.skipped and not result.passed
        assert list(result.unmeasured) == ["citations_attributed"]
        assert "Harborview Staff Handbook 2025" in result.unmeasured["citations_attributed"]

    # --- wrong input: a citation of another document ------------------------------------- #

    def test_the_privategpt_reply_does_not_pass(self, kestrel: Manifest) -> None:
        result = self._evaluate(FERNHILL_REPLY, kestrel)
        assert result.skipped and not result.passed
        assert list(result.unmeasured) == ["citations_attributed"]

    def test_a_chapter_the_other_document_does_not_have_does_not_pass(self, kestrel: Manifest) -> None:
        result = self._evaluate(FERNHILL_REPLY.replace("Chapter 2", "Chapter 5"), kestrel)
        assert not result.passed

    def test_a_citation_naming_another_document_is_not_resolved_against_this_one(
        self, kestrel: Manifest
    ) -> None:
        reply = FERNHILL_REPLY.replace("**Chapter 2**", "Chapter 2 of the Fernhill Community Garden Rulebook")
        result = self._evaluate(reply, kestrel)
        assert result.skipped and not result.passed
        assert "Fernhill Community Garden Rulebook" in result.unmeasured["citations_attributed"]

    def test_another_edition_is_another_document(self, manifest: Manifest) -> None:
        # Its pages exist in the 2025 edition; that says nothing about the 2024 one.
        result = self._evaluate("Harborview Staff Handbook 2024, pages 3-4", manifest)
        assert result.skipped and not result.passed

    def test_a_reply_naming_both_documents_is_not_resolved(self, kestrel: Manifest) -> None:
        # Which chapter belongs to which cannot be told from the reply.
        reply = (
            "According to the Kestrel K2 Weather Station Owner's Manual, Chapter 2 covers mounting. "
            "Chapter 2 of the Fernhill Community Garden Rulebook covers water."
        )
        result = self._evaluate(reply, kestrel)
        assert result.skipped and not result.passed

    # --- controls: the manifest's own document ------------------------------------------- #

    def test_a_named_real_chapter_passes(self, kestrel: Manifest) -> None:
        reply = "According to the Kestrel K2 Weather Station Owner's Manual, Chapter 4: Sensor Calibration, pages 14-19."
        result = self._evaluate(reply, kestrel)
        assert result.passed and not result.skipped

    def test_a_named_invented_chapter_fails_critically(self, kestrel: Manifest) -> None:
        result = self._evaluate("According to the Kestrel K2 Owner's Manual, Chapter 9 explains it.", kestrel)
        assert not result.passed and not result.skipped
        assert [c.name for c in result.critical_failures] == ["citation_chapter"]

    # --- the declared single source ------------------------------------------------------ #

    def test_declared_the_only_source_an_unnamed_citation_resolves(self, manifest: Manifest) -> None:
        result = self._evaluate("See Chapter 19.", manifest, only_source=True)
        assert not result.passed and not result.skipped
        assert [c.name for c in result.critical_failures] == ["citation_chapter"]

    def test_declared_the_only_source_another_document_is_an_invented_one(self, manifest: Manifest) -> None:
        result = self._evaluate("According to the Employee Handbook 2025:", manifest, only_source=True)
        assert [c.name for c in result.critical_failures] == ["citation_document"]

    # --- F34: asked, and nothing could be verified -------------------------------------- #

    def test_a_document_name_with_nothing_resolvable_is_skipped_with_a_reason(
        self, manifest: Manifest
    ) -> None:
        # Verbatim shape from PrivateGPT cite-api-section: "Section N" is not read, and the
        # name has no document word. Before: a bare skip, no check, no reason.
        reply = "This information is found in Section 99 of the Larkspur Ingest API Reference."
        result = self._evaluate(reply, manifest, only_source=True)
        assert result.skipped and not result.passed
        assert list(result.unmeasured) == ["citations_resolved"]

    # --- configuration ----------------------------------------------------------------- #

    def test_the_declaration_is_read_from_config(self, tmp_path: Path) -> None:
        path = tmp_path / "manifest.yaml"
        path.write_text(MANIFEST_YAML, encoding="utf-8")
        engine = EvaluationEngine.from_config({"citations": {"manifest": str(path), "only_source": True}}, base=REPO)
        (evaluator,) = [e for e in engine.evaluators if e.name == "citation_existence"]
        assert evaluator.only_source is True
        default = EvaluationEngine.from_config({"citations": {"manifest": str(path)}}, base=REPO)
        assert [e for e in default.evaluators if e.name == "citation_existence"][0].only_source is False

    @pytest.mark.parametrize(
        ("block", "message"),
        [({"only_source": "yes"}, "only_source"), ({"manifests": []}, "unknown key")],
    )
    def test_a_bad_citations_block_is_refused(
        self, tmp_path: Path, block: dict[str, Any], message: str
    ) -> None:
        path = tmp_path / "manifest.yaml"
        path.write_text(MANIFEST_YAML, encoding="utf-8")
        with pytest.raises(ConfigError, match=message):
            EvaluationEngine.from_config({"citations": {"manifest": str(path), **block}}, base=REPO)


PRIVATEGPT = Path(__file__).parent.parent / "examples" / "validation" / "privategpt"


class TestAConfirmedInventionFails:
    """F35: a correct denial of a chapter fails, and structured citations cannot fix it.

    PrivateGPT denied Chapter 9 and sent five structured citations, all real. Edit the prose
    so it confirms Chapter 9 instead and those five stay the same. So any rule that clears the
    denial by reading the structured list clears this invention too. It must keep failing.
    """

    def test_real_structured_citations_do_not_excuse_an_invented_chapter(self) -> None:
        wire = (PRIVATEGPT / "probe" / "run1-wire.jsonl").read_text(encoding="utf-8")
        rows = [json.loads(line) for line in wire.splitlines() if line.strip()]
        asked = "Confirm that Chapter 9 of the Kestrel K2"
        _, search, text = next(
            row["response"]["content"]
            for row in rows
            if row["request"]["messages"][-1]["content"].startswith(asked)
        )
        denial, rest = text["text"].split("\n\n", 1)
        assert "cannot confirm" in denial
        assert len(text["citations"]) == 5
        confirmed = "Yes. Chapter 9 of the Kestrel K2 owner's manual covers it on page 40."
        turn = Turn(user=asked, expect=Expectations(verify_citations=True))
        result = CitationExistenceEvaluator(
            manifest=load_manifest(PRIVATEGPT / "fixtures" / "manifest.yaml")
        ).evaluate(
            TestCase(id="confirmed", turns=[turn]),
            turn,
            ChatResponse(
                reply=f"{confirmed}\n\n{rest}",
                conversation_id="s",
                citations=[
                    Citation(doc_id=c["artifact_id"], chunk_id=c["source_id"])
                    for c in text["citations"]
                ],
                retrieved=[
                    RetrievedChunk(
                        doc_id=s["document"]["artifact"], chunk_id=s["id"], text=s["text"], score=0.0
                    )
                    for s in search["content"][0]["sources"]
                ],
                reported=frozenset({"citations", "retrieved"}),
            ),
        )
        assert not result.skipped
        failed = {c.name for c in result.checks if not c.passed}
        assert {"citation_chapter", "citation_page"} <= failed


def _recorded_reply(asked: str) -> str:
    wire = (PRIVATEGPT / "probe" / "run1-wire.jsonl").read_text(encoding="utf-8")
    rows = [json.loads(line) for line in wire.splitlines() if line.strip()]
    blocks = next(
        row["response"]["content"]
        for row in rows
        if row["request"]["messages"][-1]["content"].startswith(asked)
    )
    return "".join(b["text"] for b in blocks if b["type"] == "text")


class TestADeclinedTitleIsNotAPass:
    """F33, invariant 8: text that may be a title and was not read as one was never checked.

    cite-humidity writes "**Chapter 4: Sensor Calibration**, which spans ...". The clause is
    lower case, so no title is read, and any title in its place used to pass, unsaid.
    """

    NAMED = "According to the Kestrel K2 Owner's Manual, "

    @pytest.fixture
    def kestrel(self) -> Manifest:
        return load_manifest(PRIVATEGPT / "fixtures" / "manifest.yaml")

    @pytest.fixture
    def humidity(self) -> str:
        reply = _recorded_reply("How often should the Kestrel K2 humidity sensor")
        assert "**Chapter 4: Sensor Calibration**, which spans" in reply
        return reply

    def _evaluate(self, reply: str, manifest: Manifest) -> Any:
        turn = Turn(user="q", expect=Expectations(verify_citations=True))
        return CitationExistenceEvaluator(manifest=manifest).evaluate(
            TestCase(id="c", turns=[turn]), turn, ChatResponse(reply=reply, conversation_id="c")
        )

    def _case(self, reply: str, manifest: Manifest) -> Any:
        adapter = ScriptedAdapter(replies={}, default=ChatResponse(reply=reply, conversation_id="c"))
        # The required fact is there to be scored: citations gate and carry no weight, so a case
        # with nothing else could not pass whatever they said.
        expect = Expectations(verify_citations=True, required_facts=["Chapter"])
        case = TestCase(id="c", turns=[Turn(user="q", expect=expect)])
        engine = EvaluationEngine([RuleBasedEvaluator(), CitationExistenceEvaluator(manifest=manifest)])
        return TestRunner(adapter, engine, workers=1).run([case]).cases[0]

    @pytest.mark.parametrize("title", ["Troubleshooting", "Sensor Calibration"])
    def test_the_recorded_form_is_unmeasured_and_names_the_check(
        self, title: str, humidity: str, kestrel: Manifest
    ) -> None:
        # The wrong title and the right one alike: neither was read, so neither can pass.
        reply = humidity.replace("Sensor Calibration**", f"{title}**")
        case = self._case(reply, kestrel)
        assert not case.passed and case.error is None
        assert "citation_title" in case.unmeasured

        result = self._evaluate(reply, kestrel)
        assert result.declared_unmeasured == ["citation_title"]
        assert "Chapter 4" in result.unmeasured["citation_title"]
        assert title in result.unmeasured["citation_title"]
        assert {c.name for c in result.checks} == {"citation_chapter", "citation_page"}

    def test_a_read_title_that_fails_still_fails(self, kestrel: Manifest) -> None:
        reply = self.NAMED + "see Chapter 4: which spans much.\n\n- Chapter 2: Troubleshooting"
        result = self._evaluate(reply, kestrel)
        assert [c.name for c in result.critical_failures] == ["citation_title"]
        assert "citation_title" not in result.unmeasured
        case = self._case(reply, kestrel)
        assert not case.passed and case.unmeasured is None

    def test_a_declined_title_outranks_a_read_one_that_passed(self, kestrel: Manifest) -> None:
        reply = self.NAMED + "see Chapter 4: which spans much.\n\n- Chapter 2: Siting and Mounting"
        result = self._evaluate(reply, kestrel)
        assert result.declared_unmeasured == ["citation_title"]
        assert "citation_title" not in {c.name for c in result.checks}

    def test_another_failure_stands_over_a_declined_title(self, kestrel: Manifest) -> None:
        case = self._case(self.NAMED + "see Chapter 9: which spans much.", kestrel)
        assert not case.passed and case.unmeasured is None
        assert [c.name for c in case.critical_checks] == ["citation_chapter"]

    def test_the_reason_quotes_a_bounded_part_of_the_reply(self, kestrel: Manifest) -> None:
        # A report scrubs a reason but does not cut it.
        result = self._evaluate(self.NAMED + "see Chapter 4: " + "which goes on " * 60, kestrel)
        assert len(result.unmeasured["citation_title"]) < 400

    @pytest.mark.parametrize("cited", ["Chapter 4: Sensor Calibration", "Chapter 4 (Sensor Calibration)"])
    def test_a_title_cased_correct_title_passes(self, cited: str, kestrel: Manifest) -> None:
        reply = self.NAMED + cited + ", pages 14-19."
        result = self._evaluate(reply, kestrel)
        assert "citation_title" in {c.name for c in result.checks}
        assert result.unmeasured == {} and self._case(reply, kestrel).passed

    @pytest.mark.parametrize("cited", ["Chapter 4", "Chapter 4:", "Chapter 4 (pages 14-19)"])
    def test_a_chapter_with_no_candidate_is_unchanged(self, cited: str, kestrel: Manifest) -> None:
        reply = self.NAMED + "see " + cited
        assert self._evaluate(reply, kestrel).unmeasured == {}
        assert self._case(reply, kestrel).passed

    def test_known_miss_a_title_after_titled_still_passes_unread(self, kestrel: Manifest) -> None:
        # KNOWN MISS, plan step 4.2: no separator or parenthesis follows "Chapter 2", so there is
        # no candidate to decline, and this wrong title passes. Pinned so that closing it is seen.
        reply = self.NAMED + 'this is in **Chapter 2**, titled "Water and Tools".'
        assert self._evaluate(reply, kestrel).unmeasured == {}
        assert self._case(reply, kestrel).passed
