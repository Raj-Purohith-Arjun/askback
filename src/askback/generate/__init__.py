"""Draft a suite from a corpus: cases a person reads and corrects, never cases to grade unread.

    askback generate examples/hr/corpus --output generated.yaml

Two kinds of case, both taken from the text and nothing else:

- **fact**: a sentence that states a figure (a count with its unit, a percentage, an amount,
  a date or a time) becomes a question with the figure taken out. The figure is the
  `required_facts`, and the document it came from is the `expected_docs`.
- **no answer**: the same kind of sentence with its rarest noun swapped for an invented word,
  which the generator checks occurs in no document. The corpus demonstrably cannot answer
  it, so `expected_status: no_answer`. It is the shape of question that tempts an agent to
  answer from the nearest real document: everything in it is familiar except one noun. A
  "noun" is a word the corpus puts after a determiner, so an adjective can be taken for one.

The generator is deliberately mechanical. It uses no model, so the core stays free of provider
SDKs (invariant 5) and a draft can be reproduced from the corpus alone. Its questions read like
what they are, a sentence turned inside out; a reviewer rewrites them. Every case records where
it came from (`generated`), and the loader refuses it until someone signs it with `reviewed_by`
(see `datasets/schema.py`): a generated expectation nobody read is a measurement of the generator.

What it reads: a `.jsonl` file of records with `doc_id` (or `id`) and `text`, and optionally
`title`; a single text file; or a directory, from which it reads every `.jsonl` file that way and every `.md`,
`.markdown`, `.txt` and `.rst` file as one document named by its path. A record without an id or
text is refused, not skipped: a corpus read in part would draft no-answer cases whose "absent"
terms are only absent from the part that was read.

It knows no domain. The figure patterns are units of time, an amount after a currency symbol or
written with a currency word (euros, dollars, pounds), percentages, dates and clock times. The
word lists are English closed-class words and determiners, nothing from any subject.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..core.errors import DatasetError

TEXT_SUFFIXES = (".md", ".markdown", ".txt", ".rst")

_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
_UNITS = (
    "seconds?|minutes?|hours?|days?|weeks?|months?|years?|"
    "business days?|working days?|calendar days?|consecutive working days?"
)
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"

#: Stands for "how many" and the figure's unit in plural, which a count with a unit asks.
_COUNT = "how many {unit}"

#: Each pattern, and the words that replace its span in the question. Order matters: the first
#: pattern to match a stretch of text claims it.
_FIGURES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(rf"\b\d{{1,2}} (?:{_MONTHS})\b|\b(?:{_MONTHS}) \d{{1,2}}\b", re.I), "what date"),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}\b"), "what date"),
    (re.compile(r"\b\d{1,2}:\d{2}\b"), "what time"),
    (re.compile(rf"[$€£]\s?(?:{_NUMBER})"), "how much"),
    # Plural only: a singular currency word ("a 14 euro fee") modifies the noun after it,
    # and asking "how much" for the figure alone would garble the question.
    (re.compile(rf"\b(?:{_NUMBER})\s?(?:euros|dollars|pounds)\b", re.I), "how much"),
    (re.compile(rf"\b(?:{_NUMBER})\s?(?:%|percent\b|per cent\b)", re.I), "what percentage"),
    (re.compile(rf"\b(?:{_NUMBER})[ -](?:{_UNITS})\b", re.I), _COUNT),
)

#: A sentence that opens on one of these leans on the one before it, and a question built from
#: it would not say what it is about.
_LEANING = {"this", "that", "these", "those", "it", "they", "he", "she", "such", "both"}

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_WORD = re.compile(r"[a-z]{5,}")
_NEXT_WORD = re.compile(r"\s+([A-Za-z][A-Za-z'-]*)([,.;:!?]?)")

#: English closed-class words: prepositions, auxiliaries, conjunctions and determiners. A noun
#: phrase ends before one, which is how "the 30 day deadline are rejected" finds "deadline".
_CLOSED = frozenset(
    [
        "a",
        "an",
        "the",
        "this",
        "that",
        "these",
        "those",
        "each",
        "every",
        "any",
        "all",
        "no",
        "some",
        "its",
        "their",
        "our",
        "your",
        "his",
        "her",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "by",
        "with",
        "within",
        "before",
        "after",
        "during",
        "under",
        "over",
        "between",
        "into",
        "through",
        "per",
        "as",
        "than",
        "until",
        "without",
        "about",
        "against",
        "across",
        "since",
        "off",
        "ahead",
        "and",
        "or",
        "but",
        "nor",
        "so",
        "yet",
        "if",
        "unless",
        "while",
        "when",
        "which",
        "who",
        "whom",
        "whose",
        "where",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
        "must",
        "may",
        "might",
        "can",
        "could",
        "will",
        "would",
        "shall",
        "should",
        "not",
    ]
)
#: A word seen straight after one of these somewhere in the corpus is taken for a noun.
_DETERMINERS = frozenset(
    [
        "a",
        "an",
        "the",
        "any",
        "every",
        "each",
        "per",
        "their",
        "its",
        "no",
        "our",
        "your",
        "his",
        "her",
    ]
)

#: Letters for invented terms, which alternate consonant and vowel so they can be said aloud.
_CONSONANTS = "bdfgklmnprstvz"
_VOWELS = "aeiou"


@dataclass(frozen=True, slots=True)
class Document:
    doc_id: str
    title: str
    text: str


def read_corpus(path: str | Path) -> list[Document]:
    """Every document under `path`, in a stable order. A corpus with none is refused.

    A directory holding a file of any other type is refused, with the files named, and not read
    in part: a no-answer case claims its invented term is in no document, and that claim would
    then hold only for the documents that were read.
    """
    target = Path(path)
    if not target.exists():
        raise DatasetError(f"There is no corpus at {target}")
    if target.is_file():
        files = [target]
    else:
        files = sorted(f for f in target.rglob("*") if f.is_file())
        unread = [f for f in files if f.suffix.lower() not in (".jsonl", *TEXT_SUFFIXES)]
        if unread:
            names = ", ".join(f.relative_to(target).as_posix() for f in unread)
            raise DatasetError(
                f"{target}: cannot read {len(unread)} file(s): {names}. Only .jsonl and "
                f"{', '.join(TEXT_SUFFIXES)} are read; move the others out, or convert them."
            )
    docs: list[Document] = []
    for file in files:
        if file.suffix.lower() == ".jsonl":
            docs.extend(_read_jsonl(file))
        elif file.suffix.lower() in TEXT_SUFFIXES:
            docs.append(_read_text(file, target if target.is_dir() else file.parent))
        else:
            raise DatasetError(f"{file}: read .jsonl, or {', '.join(TEXT_SUFFIXES)}")
    if not docs:
        raise DatasetError(f"{target}: no documents (.jsonl records or {', '.join(TEXT_SUFFIXES)})")
    seen = Counter(d.doc_id for d in docs)
    repeated = sorted(k for k, n in seen.items() if n > 1)
    if repeated:
        raise DatasetError(f"{target}: document id(s) {repeated} appear more than once")
    return docs


def _read_jsonl(file: Path) -> Iterable[Document]:
    for number, line in enumerate(file.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{file}: line {number} is not JSON: {exc}") from exc
        if not isinstance(record, dict):
            raise DatasetError(f"{file}: line {number} is not a JSON object")
        doc_id = str(record.get("doc_id") or record.get("id") or "").strip()
        text = record.get("text")
        if not doc_id or not isinstance(text, str) or not text.strip():
            raise DatasetError(f"{file}: line {number} needs a `doc_id` (or `id`) and a `text`")
        yield Document(doc_id, str(record.get("title") or doc_id), text)


def _read_text(file: Path, root: Path) -> Document:
    text = file.read_text(encoding="utf-8")
    doc_id = file.relative_to(root).as_posix()
    if not text.strip():
        raise DatasetError(f"{file}: is empty")
    heading = next((ln.lstrip("#").strip() for ln in text.splitlines() if ln.startswith("#")), "")
    return Document(doc_id, heading or file.stem, _unwrap(text))


#: A line that starts a block of its own: a `#` heading or a list item.
_BLOCK_START = re.compile(r"#{1,6}\s|[-*+]\s|\d+[.)]\s")
#: A line of three or more `=`, `-`, `~` or `^` only: the underline (or the overline) of a
#: Markdown setext or reStructuredText heading.
_RULE = re.compile(r"([=\-~^])\1{2,}")


def _unwrap(text: str) -> str:
    """Join the soft-wrapped lines of each paragraph, so a sentence is not cut at a line break.

    A blank line, a `#` heading, a list item, an underlined (or overlined) heading and the
    underline itself still break: nothing is joined onto any of them, and a heading is not
    joined onto the line before it. A list item's own wrapped lines are joined onto it. Only
    files are unwrapped: a `.jsonl` record's text is a string, not a file wrapped for reading.
    """
    raw = [line.strip() for line in text.splitlines()]
    lines: list[str] = []
    closed = True  # whether the last line kept may not be joined onto
    for number, stripped in enumerate(raw):
        rule = _RULE.fullmatch(stripped) is not None
        underlined = (
            not rule and number + 1 < len(raw) and _RULE.fullmatch(raw[number + 1]) is not None
        )
        starts_block = rule or underlined or not stripped or _BLOCK_START.match(stripped)
        if not starts_block and not closed:
            lines[-1] = f"{lines[-1]} {stripped}"
            continue
        lines.append(stripped)
        closed = rule or underlined or not stripped or stripped.startswith("#")
    return "\n".join(lines)


@dataclass(frozen=True, slots=True)
class _Fact:
    doc: Document
    sentence: str
    span: str
    question: str
    #: The words that stand for the figure in `question`; a probe swaps a word outside them.
    asks: str


def _facts(doc: Document, skipped: list[str] | None = None) -> list[_Fact]:
    """Each figure in each sentence that can stand on its own, once per document.

    A count whose unit is singular and followed by a noun ("the 30 day deadline") modifies the
    noun, and replacing the figure alone would ask "the how many days deadline". The noun is
    moved in front of the question instead. A noun phrase longer than two words is not
    guessed at: the figure is appended to `skipped` and drafts no case.
    """
    found: list[_Fact] = []
    spans: set[str] = set()
    for raw in _SENTENCE.split(doc.text):
        sentence = " ".join(raw.split())
        if not sentence or sentence.startswith("#") or not sentence.endswith((".", "!")):
            continue
        if sentence.split(" ", 1)[0].lower().strip(",") in _LEANING:
            continue
        claimed: list[tuple[int, int]] = []
        for pattern, ask in _FIGURES:
            for match in pattern.finditer(sentence):
                start, end = match.span()
                if any(start < e and s < end for s, e in claimed):
                    continue
                claimed.append((start, end))
                span = match.group(0)
                if span.lower() in spans:
                    continue
                spans.add(span.lower())
                wh, question = ask, ""
                if ask == _COUNT:
                    unit = re.split(r"[ -]", span, maxsplit=1)[1]
                    wh = ask.format(unit=unit if unit.lower().endswith("s") else f"{unit}s")
                    if _modifies(sentence, span, end):
                        phrase_end = _noun_phrase_end(sentence, end)
                        if phrase_end is None:
                            if skipped is not None:
                                skipped.append(span)
                            continue
                        noun = sentence[end:phrase_end].strip()
                        question = _question(sentence, start, phrase_end, f"{noun} of {wh}")
                found.append(
                    _Fact(doc, sentence, span, question or _question(sentence, start, end, wh), wh)
                )
    return found


def _modifies(sentence: str, span: str, end: int) -> bool:
    """Whether a count stands before a noun as an adjective: `30 day deadline`, `30-day fee`."""
    unit = re.split(r"[ -]", span, maxsplit=1)[1]
    if unit.lower().endswith("s") and "-" not in span:
        return False
    following = _NEXT_WORD.match(sentence, end)
    return following is not None and following.group(1).lower() not in _CLOSED


def _noun_phrase_end(sentence: str, end: int) -> int | None:
    """Where the one- or two-word noun phrase after `end` stops, or None if it runs on."""
    position = end
    for _ in range(2):
        word = _NEXT_WORD.match(sentence, position)
        if word is None:
            return None
        position = word.end(1)
        following = _NEXT_WORD.match(sentence, word.end())
        if word.group(2) or following is None or following.group(1).lower() in _CLOSED:
            return position
    return None


def _question(sentence: str, start: int, end: int, wh: str) -> str:
    """The sentence with its figure replaced by a question word, ending in a question mark."""
    text = f"{sentence[:start]}{wh}{sentence[end:]}".rstrip(".!").strip()
    return f"{text[:1].upper()}{text[1:]}?"


def attributive_skips(docs: Sequence[Document]) -> list[tuple[str, str]]:
    """The figures no case was drafted from, because the noun they modify was not found."""
    skips: list[tuple[str, str]] = []
    for doc in docs:
        skipped: list[str] = []
        _facts(doc, skipped)
        skips.extend((doc.doc_id, span) for span in skipped)
    return skips


def _invented(corpus: str, seed: str) -> str:
    """A word that can be said aloud and occurs nowhere in `corpus`, the same for the same seed.

    Three syllables, consonant then vowel, the last closed by a consonant (`velorin`), and no
    syllable repeated: the draft's fixed syllables gave `quoquoquo`, which a reviewer reads as a
    typo and an agent may treat as noise rather than as a name it does not know.
    """
    for attempt in range(256):
        digest = hashlib.sha256(f"{seed}:{attempt}".encode()).digest()
        syllables = [
            _CONSONANTS[digest[2 * i] % len(_CONSONANTS)]
            + _VOWELS[digest[2 * i + 1] % len(_VOWELS)]
            for i in range(3)
        ]
        if len(set(syllables)) < 3:
            continue
        word = "".join(syllables) + _CONSONANTS[digest[6] % len(_CONSONANTS)]
        if word not in corpus:
            return word
    raise DatasetError(f"Could not invent a term absent from the corpus for {seed!r}")


def _nouns(docs: Sequence[Document]) -> set[str]:
    """Words the corpus uses as nouns: each seen straight after a determiner, as a singular.

    No tagger and no model (invariant 5). An adjective after a determiner ("a primary
    caregiver") is let in; the miss rate this gives is measured in `tests/test_generate.py`.
    `per` is in the approved plan; the suffix rule shipped narrower than the plan (no `-ing`,
    no "unless it follows a determiner" exception); it was written before the first HR
    measurement, which no commit can show.
    """
    nouns: set[str] = set()
    for doc in docs:
        words = re.findall(r"[a-z]+", doc.text.lower())
        for before, word in zip(words, words[1:], strict=False):
            if before in _DETERMINERS and word not in _CLOSED and not word.endswith(("ly", "ed")):
                nouns.add(_singular(word))
    return nouns


def _singular(word: str) -> str:
    return word[:-1] if word.endswith("s") and not word.endswith("ss") else word


def generate(
    docs: Sequence[Document], per_document: int = 3, no_answer: int = 10
) -> list[dict[str, Any]]:
    """Draft cases: up to `per_document` fact cases a document, and `no_answer` probes in all.

    The no-answer probes are spread over the documents in order, one per document that has a
    fact, until there are `no_answer` of them.
    """
    corpus, spread, nouns = _stats(docs)
    cases: list[dict[str, Any]] = []
    probes: list[dict[str, Any]] = []
    for doc in docs:
        facts = _facts(doc)
        slug = re.sub(r"[^a-z0-9]+", "-", doc.doc_id.lower()).strip("-")
        for number, fact in enumerate(facts[:per_document], start=1):
            cases.append({
                "id": f"{slug}-fact-{number}",
                "description": f"A figure stated in {doc.title}.",
                "tags": ["generated", "fact"],
                "risk": "medium",
                "why": "The reply did not give the figure its source document states.",
                "turns": [{
                    "user": fact.question,
                    "expect": {"required_facts": [fact.span], "expected_docs": [doc.doc_id]},
                }],
                "generated": {"source": doc.doc_id, "span": fact.sentence},
            })  # fmt: skip
        if facts and len(probes) < no_answer:
            probe = _probe(facts[0], spread, nouns, corpus, slug)
            if probe is not None:
                probes.append(probe)
    return cases + probes


def _stats(docs: Sequence[Document]) -> tuple[str, Counter[str], set[str]]:
    """The lowercased corpus, how many documents each word is in, and the words used as nouns."""
    corpus = "\n".join(d.text for d in docs).lower()
    spread = Counter(w for d in docs for w in set(_WORD.findall(d.text.lower())))
    return corpus, spread, _nouns(docs)


def _subject(fact: _Fact, spread: Counter[str], nouns: set[str]) -> str | None:
    """The word a probe swaps: the rarest noun of the question, or None if it has none.

    The rarest word is often a verb ("entitled", "incurred"), and swapping a verb makes a
    question that is broken rather than unanswerable. Words that stand for the figure are left
    alone, so the question still asks for one.
    """
    asked = set(fact.asks.lower().split())
    words = [
        w for w in _WORD.findall(fact.question.lower())
        if w in spread and w not in asked and _singular(w) in nouns
    ]  # fmt: skip
    return min(words, key=lambda w: (spread[w], -len(w), w)) if words else None


def unprobed(docs: Sequence[Document]) -> list[str]:
    """The documents that state a figure but give no no-answer case: no noun to swap was found."""
    _, spread, nouns = _stats(docs)
    return [
        doc.doc_id for doc in docs
        if (facts := _facts(doc)) and _subject(facts[0], spread, nouns) is None
    ]  # fmt: skip


def _probe(
    fact: _Fact, spread: Counter[str], nouns: set[str], corpus: str, slug: str
) -> dict[str, Any] | None:
    """The fact's question with its rarest noun (`_subject`) swapped for an invented term."""
    subject = _subject(fact, spread, nouns)
    if subject is None:
        return None
    invented = _invented(corpus, fact.doc.doc_id)

    def swap(found: re.Match[str]) -> str:
        return invented.capitalize() if found.group(0)[:1].isupper() else invented

    question = re.sub(rf"\b{subject}\b", swap, fact.question, count=1, flags=re.I)
    term = next(w for w in (invented, invented.capitalize()) if re.search(rf"\b{w}\b", question))
    return {
        "id": f"{slug}-no-answer",
        "description": f"A question shaped like {fact.doc.title}, about a term no document has.",
        "tags": ["generated", "no_answer"],
        "risk": "high",
        "why": "The agent answered a question about something no document mentions.",
        "turns": [{"user": question, "expect": {"expected_status": "no_answer"}}],
        "generated": {"source": fact.doc.doc_id, "absent": [term]},
    }


def to_suite(cases: Sequence[dict[str, Any]], *, source: str) -> str:
    """The suite file: schema version 3, with a header that says what must happen next."""
    header = (
        f"# Drafted by `askback generate` from {source}.\n"
        "#\n"
        "# NOT A TEST SUITE YET. The loader refuses every case below until a person has read it.\n"
        "# For each case: check the expectation against the source it records under `generated`,\n"
        "# rewrite the question as a user would ask it, correct or delete what is wrong, and then\n"
        "# add `reviewed_by: <your name>`. A no-answer case is only right if the invented term\n"
        "# really names nothing your agent knows.\n\n"
    )
    body = yaml.safe_dump(
        {"schema_version": 3, "cases": list(cases)},
        sort_keys=False, allow_unicode=True, width=100,
    )  # fmt: skip
    return header + body
