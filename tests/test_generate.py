"""`askback generate`: cases drafted from a corpus, and the loader's refusal to grade them unread.

A generated expectation nobody read is a measurement of the generator. These tests hold the
loader to refusing such a case, and the generator to recording where each expectation came from.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from repo import REPO

from askback.cli import main
from askback.core.errors import DatasetError
from askback.datasets import load_cases
from askback.generate import (
    _CLOSED,
    Document,
    _facts,
    _invented,
    _stats,
    _subject,
    attributive_skips,
    generate,
    read_corpus,
    to_suite,
    unprobed,
)

HR_CORPUS = REPO / "examples" / "hr" / "corpus"


def _suite(tmp_path: Path, case: dict[str, Any], version: int = 3) -> Path:
    path = tmp_path / "drafted.yaml"
    path.write_text(yaml.safe_dump({"schema_version": version, "cases": [case]}), encoding="utf-8")
    return path


_GENERATED = {
    "id": "g-1",
    "turns": [{"user": "How many days?", "expect": {"required_facts": ["24 days"]}}],
    "generated": {"source": "HR-001", "span": "24 days"},
}


class TestTheLoaderRefusesAnUnreadCase:
    def test_a_generated_case_with_no_reviewer_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(DatasetError, match="nobody has reviewed it"):
            load_cases(_suite(tmp_path, _GENERATED))

    @pytest.mark.parametrize("blank", ["", "   ", None])
    def test_a_blank_reviewer_is_no_reviewer(self, tmp_path: Path, blank: Any) -> None:
        with pytest.raises(DatasetError, match="nobody has reviewed it"):
            load_cases(_suite(tmp_path, {**_GENERATED, "reviewed_by": blank}))

    def test_a_reviewed_case_loads_and_keeps_its_source(self, tmp_path: Path) -> None:
        (case,) = load_cases(_suite(tmp_path, {**_GENERATED, "reviewed_by": "A. Person"}))
        assert case.metadata["generated"] == {"source": "HR-001", "span": "24 days"}
        assert case.metadata["reviewed_by"] == "A. Person"

    def test_a_v2_file_cannot_carry_one(self, tmp_path: Path) -> None:
        with pytest.raises(DatasetError, match="needs schema_version: 3"):
            load_cases(_suite(tmp_path, {**_GENERATED, "reviewed_by": "A"}, version=2))

    @pytest.mark.parametrize(
        "marker",
        [
            {"source": "HR-001", "span": ""},
            {"source": "HR-001", "span": "   "},
            {"source": "HR-001", "absent": []},
            {"source": "HR-001", "absent": [""]},
            {"source": "HR-001", "absent": "vudadiz"},
        ],
    )
    def test_a_marker_that_records_nothing_is_refused_like_a_missing_one(
        self, tmp_path: Path, marker: Any
    ) -> None:
        case = {**_GENERATED, "generated": marker, "reviewed_by": "A. Person"}
        with pytest.raises(DatasetError, match="`generated` must be a mapping"):
            load_cases(_suite(tmp_path, case))

    @pytest.mark.parametrize(
        "marker",
        [
            True,
            "yes",
            {"span": "24 days"},
            {"source": "HR-001"},
            {"source": "x", "span": "y", "z": 1},
        ],
    )
    def test_a_marker_without_its_source_is_refused(self, tmp_path: Path, marker: Any) -> None:
        with pytest.raises(DatasetError, match="generated"):
            load_cases(_suite(tmp_path, {**_GENERATED, "generated": marker, "reviewed_by": "A"}))

    def test_a_spreadsheet_column_is_refused_not_ignored(self, tmp_path: Path) -> None:
        path = tmp_path / "rows.csv"
        path.write_text("id,message,generated\nr-1,Hello?,HR-001\n", encoding="utf-8")
        with pytest.raises(DatasetError, match="generated"):
            load_cases(path)


class TestReadingACorpus:
    def test_an_empty_corpus_is_refused(self, tmp_path: Path) -> None:
        with pytest.raises(DatasetError, match="no documents"):
            read_corpus(tmp_path)

    def test_a_record_without_text_is_refused_not_skipped(self, tmp_path: Path) -> None:
        path = tmp_path / "kb.jsonl"
        path.write_text(json.dumps({"doc_id": "D-1", "title": "T"}) + "\n", encoding="utf-8")
        with pytest.raises(DatasetError, match="line 1"):
            read_corpus(path)

    def test_a_record_without_an_id_is_refused(self, tmp_path: Path) -> None:
        path = tmp_path / "kb.jsonl"
        path.write_text(json.dumps({"text": "It takes 3 days."}) + "\n", encoding="utf-8")
        with pytest.raises(DatasetError, match="line 1"):
            read_corpus(path)

    def test_a_directory_with_a_file_it_cannot_read_is_refused_whole(self, tmp_path: Path) -> None:
        (tmp_path / "returns.md").write_text("Items are returned within 30 days.\n")
        (tmp_path / "manual.pdf").write_bytes(b"%PDF-1.7")
        (tmp_path / "old").mkdir()
        (tmp_path / "old" / "page.html").write_text("<p>Refunds take 5 days.</p>")
        with pytest.raises(
            DatasetError, match=r"cannot read 2 file\(s\): manual\.pdf, old/page\.html"
        ):
            read_corpus(tmp_path)

    def test_the_command_writes_nothing_from_a_corpus_read_in_part(self, tmp_path: Path) -> None:
        corpus = tmp_path / "corpus"
        corpus.mkdir()
        (corpus / "returns.md").write_text("Items are returned within 30 days.\n")
        (corpus / "manual.docx").write_bytes(b"PK")
        out = tmp_path / "g.yaml"
        assert main(["generate", str(corpus), "--output", str(out)]) == 3
        assert not out.exists()

    def test_a_docs_directory_names_each_document_by_its_path(self, tmp_path: Path) -> None:
        (tmp_path / "guides").mkdir()
        (tmp_path / "guides" / "returns.md").write_text(
            "# Returns\n\nItems may be returned within 30 days of delivery.\n", encoding="utf-8"
        )
        (docs,) = [read_corpus(tmp_path)]
        assert [(d.doc_id, d.title) for d in docs] == [("guides/returns.md", "Returns")]


class TestGeneration:
    def _docs(self) -> list[Document]:
        return [
            Document(
                "D-1",
                "Returns",
                "Items may be returned within 30 days of delivery. "
                "Refunds are issued within 5 business days.",
            ),
            Document("D-2", "Support", "The help desk opens at 08:30 on weekdays."),
        ]

    def test_a_fact_case_asks_for_the_span_and_names_its_document(self) -> None:
        cases = generate(self._docs(), per_document=5, no_answer=0)
        first = cases[0]
        expect = first["turns"][0]["expect"]
        assert expect == {"required_facts": ["30 days"], "expected_docs": ["D-1"]}
        assert "30 days" not in first["turns"][0]["user"]
        assert first["generated"] == {
            "source": "D-1",
            "span": "Items may be returned within 30 days of delivery.",
        }

    def test_a_corpus_that_never_puts_a_noun_after_a_determiner_gets_no_probe(self) -> None:
        # "items", "refunds" and "delivery" are nouns, but no document puts one after "a",
        # "the" or the like, which is the only sign of a noun the generator reads.
        docs = self._docs()
        assert generate(docs, per_document=0, no_answer=2) == []
        assert unprobed(docs) == ["D-1", "D-2"]

    def test_a_no_answer_case_hinges_on_a_term_no_document_contains(self) -> None:
        docs = [*self._docs(), Document("D-3", "Tracking", "The delivery is tracked.")]
        (case,) = generate(docs, per_document=0, no_answer=1)
        assert case["turns"][0]["expect"] == {"expected_status": "no_answer"}
        (term,) = case["generated"]["absent"]
        assert term in case["turns"][0]["user"]
        assert not any(term.lower() in d.text.lower() for d in docs)

    def test_a_document_with_no_figure_gives_no_fact_case(self) -> None:
        cases = generate([Document("D-9", "Prose", "Be kind to one another.")], 5, 0)
        assert cases == []

    def test_what_it_writes_is_refused_until_reviewed(self, tmp_path: Path) -> None:
        path = tmp_path / "generated.yaml"
        path.write_text(to_suite(generate(self._docs(), 5, 2), source="corpus"), encoding="utf-8")
        with pytest.raises(DatasetError, match="nobody has reviewed it"):
            load_cases(path)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        for case in data["cases"]:
            case["reviewed_by"] = "A. Person"
        path.write_text(yaml.safe_dump(data), encoding="utf-8")
        cases = load_cases(path)
        assert len(cases) == len(data["cases"]) >= 3


class TestAnAmountWrittenWithACurrencyWord:
    @pytest.mark.parametrize("word", ["euros", "dollars", "pounds"])
    def test_an_amount_after_a_currency_word_drafts_a_fact_case(self, word: str) -> None:
        cases = generate(
            [Document("D-1", "Returns", f"A late return costs 14 {word}.")],
            per_document=1,
            no_answer=0,
        )
        (case,) = cases
        expect = case["turns"][0]["expect"]
        assert expect == {"required_facts": [f"14 {word}"], "expected_docs": ["D-1"]}
        assert "14" not in case["turns"][0]["user"]

    def test_a_singular_currency_word_that_modifies_a_noun_drafts_nothing(self) -> None:
        # "14 euro" is an adjective for "fee": asking "how much" for the figure alone would
        # garble the question, so the sentence drafts no case.
        docs = [Document("D-1", "Fees", "There is a 14 euro fee.")]
        assert generate(docs, per_document=1, no_answer=0) == []


class TestTheCommand:
    def test_it_writes_a_suite_from_the_hr_corpus(self, tmp_path: Path) -> None:
        out = tmp_path / "generated.yaml"
        assert main(["generate", str(HR_CORPUS), "--output", str(out)]) == 0
        data = yaml.safe_load(out.read_text(encoding="utf-8"))
        assert data["schema_version"] == 3
        assert all("generated" in c and "reviewed_by" not in c for c in data["cases"])

    def test_it_will_not_replace_a_file_unasked(self, tmp_path: Path) -> None:
        out = tmp_path / "generated.yaml"
        out.write_text("keep me", encoding="utf-8")
        assert main(["generate", str(HR_CORPUS), "--output", str(out)]) == 3
        assert out.read_text(encoding="utf-8") == "keep me"


class TestAFigureThatModifiesANoun:
    """ "30 day deadline": the figure is an adjective, and the question must ask about the noun."""

    def _question(self, sentence: str) -> str:
        (case,) = generate([Document("D-1", "T", sentence)], per_document=1, no_answer=0)
        return str(case["turns"][0]["user"])

    def test_the_noun_comes_first_and_the_figure_is_asked_after_it(self) -> None:
        question = self._question("Claims submitted after the 30 day deadline are rejected.")
        assert question == "Claims submitted after the deadline of how many days are rejected?"

    def test_a_two_word_noun_moves_whole(self) -> None:
        question = self._question("Mentors attend a 3 hour preparation workshop before the cycle.")
        assert (
            question == "Mentors attend a preparation workshop of how many hours before the cycle?"
        )

    def test_a_hyphenated_figure_is_read_the_same_way(self) -> None:
        question = self._question("Claims after the 30-day deadline are rejected.")
        assert question == "Claims after the deadline of how many days are rejected?"

    def test_a_noun_phrase_that_does_not_close_is_skipped_not_garbled(self) -> None:
        docs = [Document("D-1", "T", "Staff take a 2 week unpaid summer rest break.")]
        assert generate(docs, per_document=1, no_answer=0) == []
        assert attributive_skips(docs) == [("D-1", "2 week")]

    def test_no_hr_question_puts_a_noun_straight_after_its_question_words(self) -> None:
        docs = read_corpus(HR_CORPUS)
        for case in generate(docs, per_document=50, no_answer=0):
            (span,) = case["turns"][0]["expect"]["required_facts"]
            parts = re.split(r"[ -]", span, maxsplit=1)
            sentence = case["generated"]["span"]
            after = sentence[sentence.index(span) + len(span) :].split()
            if len(parts) == 2 and after and not span.endswith("s") and after[0] not in _CLOSED:
                assert f"how many {parts[1]}s {after[0]}" not in case["turns"][0]["user"]


_CONSONANT, _VOWEL = "[bdfgklmnprstvz]", "[aeiou]"


class TestAnInventedTerm:
    def test_every_term_is_three_distinct_syllables_that_can_be_said(self) -> None:
        shape = re.compile(rf"^({_CONSONANT}{_VOWEL}){{2}}{_CONSONANT}{_VOWEL}{_CONSONANT}$")
        for seed in range(2000):
            term = _invented("", str(seed))
            assert shape.match(term), term
            syllables = [term[0:2], term[2:4], term[4:6]]
            assert len(set(syllables)) == 3, term

    def test_a_term_the_corpus_holds_is_passed_over(self) -> None:
        first = _invented("", "seed")
        assert _invented(f"text with {first} in it", "seed") != first

    def test_it_is_capitalised_where_the_word_it_replaces_was(self) -> None:
        (case,) = generate(
            [Document("D-1", "T", "Refunds take 5 days. The refunds desk has a queue.")], 0, 1
        )
        (term,) = case["generated"]["absent"]
        assert case["turns"][0]["user"].startswith(term[:1].upper())


class TestTheSwapHitsANoun:
    def test_a_rare_verb_is_left_alone_and_the_rarest_noun_swapped(self) -> None:
        docs = [
            Document("D-1", "Leave", "Employees are entitled to 12 days of sick leave a year."),
            Document("D-2", "Notes", "Each employee keeps leave records. The leave portal opens."),
            Document("D-3", "Year", "Every year ends. A year has a calendar."),
        ]
        (case,) = generate(docs, per_document=0, no_answer=1)
        question = case["turns"][0]["user"]
        assert "entitled" in question
        assert "Employees" not in question or "leave" not in question

    #: Written before the generator was changed (no commit shows it: they arrive with the rule),
    #: from the ten HR sentences the draft swapped:
    #: the nouns a reader would accept as the swapped word. A verb, adverb or adjective is a miss.
    HR_NOUNS = {
        "HR-001": {"employees", "leave", "calendar", "year"},
        "HR-002": {"employees", "leave", "calendar", "year"},
        "HR-003": {"caregiver", "leave"},
        "HR-004": {"expense", "claims", "date"},
        "HR-005": {"flights", "economy", "class"},
        "HR-006": {"employees", "week", "line", "manager", "approval"},
        "HR-007": {"employees", "probation", "period", "start", "date"},
        "HR-008": {"employees", "assessment", "review", "meeting"},
        "HR-009": {"employees", "conflict", "interest", "legal"},
        "HR-010": {"grievance", "writing", "incident"},
    }
    #: Measured, not chased: the sentences whose swapped word is not in HR_NOUNS, or that got no
    #: probe. 3 of 10, measured 2026-12-15. IN-SAMPLE: the rule was built on these sentences;
    #: the out-of-sample count is `test_the_swap_out_of_sample`.
    #: HR-001 swaps "annual" and HR-003 "primary": adjectives the corpus puts after a
    #: determiner. HR-005 gets no probe: no word of its sentence follows a determiner anywhere.
    HR_MISSES = {"HR-001", "HR-003", "HR-005"}

    def test_the_hr_probes_swap_a_noun_with_a_known_miss_rate(self) -> None:
        docs = read_corpus(HR_CORPUS)
        sentences = {c["generated"]["source"]: c for c in generate(docs, 1, 0)}
        probes = {p["generated"]["source"]: p for p in generate(docs, 0, len(docs))}
        missed = {source for source in self.HR_NOUNS if source not in probes}
        for source, probe in probes.items():
            if source not in self.HR_NOUNS:
                continue
            before = sentences[source]["turns"][0]["user"].lower().rstrip("?").split()
            after = probe["turns"][0]["user"].lower().rstrip("?").split()
            (swapped,) = [b for b, a in zip(before, after, strict=True) if a != b]
            if swapped.strip(",") not in self.HR_NOUNS[source]:
                missed.add(source)
        assert missed == self.HR_MISSES


def test_the_committed_hr_draft_is_refused_until_reviewed() -> None:
    with pytest.raises(DatasetError, match="nobody has reviewed it"):
        load_cases(REPO / "examples" / "hr" / "generated" / "draft.yaml")


def test_the_command_names_the_figures_it_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = tmp_path / "kb.md"
    corpus.write_text("Refunds take 5 days. Staff take a 2 week unpaid summer rest break.\n")
    assert main(["generate", str(corpus), "--output", str(tmp_path / "g.yaml")]) == 0
    assert "Skipped 1 figure(s)" in capsys.readouterr().out


def test_the_command_counts_the_documents_that_gave_no_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    corpus = tmp_path / "kb.md"
    corpus.write_text("Items may be returned within 30 days of delivery.\n")
    assert main(["generate", str(corpus), "--output", str(tmp_path / "g.yaml")]) == 0
    assert "1 document(s) state a figure but gave no no-answer case" in capsys.readouterr().out


#: The first measurement, on the reader before soft-wrapped lines were joined, which cut 7 of
#: the 14 PrivateGPT sentences at line breaks: 2 of 14 missed ("SYNC button", "Hourly
#: aggregates"), 0 of 3 on the FAQ, against `generate_noun_labels.yaml`. Kept as history; that
#: reader no longer drafts those questions, so it is not re-run.
#:
#: The measurement on the joined reader, against `generate_noun_labels_unwrapped.yaml`, whose
#: labels were committed on their own before this run. Run once; pinned to what it showed. No
#: rule changed after it. Out-of-sample 2 of 14; partly seen 0 of 3. The misses, by corpus:
MISSES = {
    "examples/validation/privategpt/fixtures/corpus": {
        "Hourly aggregates are retained for how many months? -> None",
        "A plot left uncultivated for how many weeks in the growing season receives a written "
        "notice, and the holder has 28 days to respond before the plot is offered to the "
        "waiting list? -> growing",
    },
    "examples/kestrel/faq.txt": set(),
}


def test_the_swap_out_of_sample() -> None:
    """The noun rule on 14 out-of-sample sentences and 3 partly seen ones, labels committed first."""
    path = REPO / "tests" / "data" / "generate_noun_labels_unwrapped.yaml"
    labels = yaml.safe_load(path.read_text())
    missed: dict[str, set[str]] = {}
    for corpus_path, sentences in labels.items():
        docs = read_corpus(REPO / corpus_path)
        _, spread, nouns = _stats(docs)
        facts = {f.question: f for d in docs for f in _facts(d)}
        missed[corpus_path] = set()
        for question, accepted in sentences.items():
            subject = _subject(facts[question], spread, nouns)
            if subject is None or subject not in accepted:
                missed[corpus_path].add(f"{question} -> {subject}")
    assert {path: len(s) for path, s in labels.items()} == {
        "examples/validation/privategpt/fixtures/corpus": 14,
        "examples/kestrel/faq.txt": 3,
    }
    assert missed == MISSES


class TestASoftWrappedFile:
    """Markdown and text are wrapped for reading; a line break inside a paragraph is a space."""

    def _questions(self, tmp_path: Path, text: str) -> list[str]:
        (tmp_path / "doc.md").write_text(text, encoding="utf-8")
        cases = generate(read_corpus(tmp_path), per_document=10, no_answer=0)
        return [str(c["turns"][0]["user"]) for c in cases]

    def test_a_wrapped_paragraph_drafts_whole_sentences(self, tmp_path: Path) -> None:
        text = (
            "# Returns\n"
            "Items may be returned\nwithin 30 days of delivery.\n\n"
            "Refunds are issued\nwithin 5 business days.\n"
        )
        assert self._questions(tmp_path, text) == [
            "Items may be returned within how many days of delivery?",
            "Refunds are issued within how many business days?",
        ]

    def _lines(self, tmp_path: Path, name: str, text: str) -> list[str]:
        (tmp_path / name).write_text(text, encoding="utf-8")
        (doc,) = read_corpus(tmp_path)
        return doc.text.splitlines()

    def test_an_underlined_heading_breaks_on_both_sides(self, tmp_path: Path) -> None:
        text = "Last line of the intro.\nReturns\n=======\nItems may be returned\nwithin 30 days.\n"
        assert self._lines(tmp_path, "doc.md", text) == [
            "Last line of the intro.",
            "Returns",
            "=======",
            "Items may be returned within 30 days.",
        ]

    def test_a_dashed_underline_in_markdown_breaks(self, tmp_path: Path) -> None:
        text = "Returns\n---\nItems may be returned\nwithin 30 days.\n"
        assert self._lines(tmp_path, "doc.markdown", text) == [
            "Returns",
            "---",
            "Items may be returned within 30 days.",
        ]

    def test_an_rst_heading_with_an_overline_breaks(self, tmp_path: Path) -> None:
        text = "~~~~~~~\nReturns\n~~~~~~~\nItems may be returned\nwithin 30 days.\n"
        assert self._lines(tmp_path, "doc.rst", text) == [
            "~~~~~~~",
            "Returns",
            "~~~~~~~",
            "Items may be returned within 30 days.",
        ]

    def test_an_underline_in_a_text_file_breaks(self, tmp_path: Path) -> None:
        text = "Returns\n^^^\nItems may be returned\nwithin 30 days.\n"
        assert self._lines(tmp_path, "doc.txt", text) == [
            "Returns",
            "^^^",
            "Items may be returned within 30 days.",
        ]

    def test_a_blank_line_a_heading_or_a_list_item_still_breaks(self, tmp_path: Path) -> None:
        text = (
            "Opening times\n\nNo booking needed\n# Hours\nThe desk opens at 08:30.\n"
            "- Closed for 2 days\n- Open 20 days\n"
        )
        (tmp_path / "doc.md").write_text(text, encoding="utf-8")
        (doc,) = read_corpus(tmp_path)
        assert doc.text.splitlines() == [
            "Opening times",
            "",
            "No booking needed",
            "# Hours",
            "The desk opens at 08:30.",
            "- Closed for 2 days",
            "- Open 20 days",
        ]


def test_the_reviewed_hr_suite_loads_and_carries_its_signature() -> None:
    cases = load_cases(REPO / "examples" / "hr" / "generated" / "reviewed.yaml")
    assert len(cases) == 33
    assert {c.metadata["reviewed_by"] for c in cases} == {"raj"}
