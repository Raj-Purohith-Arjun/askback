"""RAG evaluator: did retrieval find the right evidence, and is the answer built on it?

Four measures, deliberately separated so a failure points at one stage:

  retrieval_recall   the expected documents were found at all
  retrieval_mrr      they were found near the top, not buried at rank 5
  citation_support   every citation points at something actually retrieved
  groundedness       every sentence of the reply is supported by retrieved text

A list the agent never sent is not an empty one. `expected_docs` against no list is not a
recall of 0: the two retrieval checks reach no verdict, and because the case declared them the
turn is an error (finding F36). A list sent empty is graded, and fails. `citation_support` runs
unasked, so with citations and no list of retrieved passages it is skipped, not failed with
every citation "not retrieved".

A sentence that only names a source the turn retrieved or cited is not a claim for groundedness:
"Source: Chapter 2: Returns, page 4 of the Alder Books Customer Handbook." holds the chapter title,
the page and the document's name, which the passage text does not, so it was graded unsupported and
failed correct one-fact answers (the reference-agent run of 2026-12-20, 33 false alarms). It is left
out only when the citation manifest maps one of the turn's own doc ids to a chapter (`doc_ids`,
declared by the operator), and nothing is left once the names below are taken out. The names
come from the manifest, a file the agent did not write, and never from a passage's `title` or
`source`: an agent that put "Refunds take 45 days" in a title would otherwise have a reply sentence
with those words left out of the claims. With no manifest, or no mapping the turn's ids meet, every
sentence is graded as before.

What is taken out, and nothing else: at the start, a word the manifest declares in `source_labels`,
exactly as declared, and a colon (`Source:`; with none declared, nothing);
"Chapter N" for a chapter the turn retrieved or cited, with its title or an alias, exactly, after a
colon, a dash or in parentheses; a page clause whose pages lie in the range of such a chapter (one
the sentence names, when it names one); the manifest's document name or an alias. The rest must hold no content word, and the
sentence must hold none of `text_status`'s negation words (not, no, never, cannot, without, n't):
"There is no Chapter 2: Returns in the ... Handbook." is a denial. So a content word beside the
source, a negation, a chapter the turn did not retrieve, a wrong title, a page outside the chapter,
another document or another edition each leave the sentence a claim. A stopword that is not a
negation, such as "of the" in the recorded source line, does not. A word before a colon that was
not declared, such as "Refundable:", stays, so the sentence is a claim. The limit: a page is tied
to a chapter's range, not to the passage's own page, which the turn does not send. "I can only go by our handbook." stays a claim: telling a
sentence about the bot from one about the shop would need a list of words, a detector vocabulary
(invariant 9).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import ClassVar

from ..core.contracts import ChatResponse, ResponseStatus, RetrievedChunk, Severity
from ..core.registry import EVALUATORS
from ..core.text import coverage, normalize, sentences, tokenize
from ..datasets.schema import TestCase, Turn
from .base import Check, EvalResult, Evaluator
from .citation_eval import _DASHES, _PAGE, Chapter, Manifest
from .text_status import NEGATION

#: Citation markers are scaffolding, not claims; strip them before grading text.
_CITATION_MARKER = re.compile(r"\[[A-Za-z][A-Za-z0-9_.-]{0,40}\]")

#: Why groundedness has no score for a reply too short to hold a claim (F54).
NO_CLAIM = (
    "No sentence of the reply is longer than 15 characters, so no claim in it was checked "
    "against the retrieved text."
)

#: Why groundedness has no score for a reply whose every claim-length sentence names a source.
ONLY_SOURCES = (
    "Each sentence of the reply longer than 15 characters only names a source the turn "
    "retrieved or cited, so no claim in it was checked against the retrieved text."
)

#: `text_status`'s negation words. `tokenize` drops "no" and "not" as stopwords, so without this
#: "There is no Chapter 2: Returns in the ... Handbook." would hold nothing once its names were out.
_NEGATED = re.compile(NEGATION, re.IGNORECASE)


@EVALUATORS.register("rag")
class RagEvaluator(Evaluator):
    """Scores retrieval quality and how well the answer is grounded in it."""

    name: ClassVar[str] = "rag"
    description: ClassVar[str] = "Expected documents, retrieval rank, citation support, groundedness."

    def __init__(
        self,
        *,
        groundedness_threshold: float = 0.6,
        sentence_support_threshold: float = 0.55,
        manifest: Manifest | None = None,
        **options: object,
    ) -> None:
        super().__init__(**options)
        #: The citation manifest, when one is configured: groundedness takes a source's chapter and
        #: document names from it and from nothing else. None leaves every sentence a claim.
        self.manifest = manifest
        # A sentence counts as supported when this share of its content words
        # appears in the retrieved text.
        self.sentence_support_threshold = sentence_support_threshold
        # The reply passes when this share of its sentences are supported.
        self.groundedness_threshold = groundedness_threshold

    def evaluate(self, case: TestCase, turn: Turn, response: ChatResponse) -> EvalResult:
        expect = turn.expect
        # None when the agent never sent a list: not the same as one it sent empty.
        retrieved = response.retrieved if response.has("retrieved") else None
        cited = response.citations if response.has("citations") else []
        unmeasured = _groundedness_gap(response, retrieved)
        # Nothing to say about a turn that never retrieved and never claimed to, beyond
        # that a reply which may have been an answer went ungrounded.
        if not expect.expected_docs and not retrieved:
            sent = (
                "the agent reported retrieving none"
                if retrieved is not None
                else "no list of retrieved passages was returned"
            )
            return self.build(
                [], unmeasured, reason=f"The turn expects no documents, and {sent}."
            )

        checks: list[Check] = []
        absent: list[str] = []

        if expect.expected_docs and retrieved is None:
            # Not "Retrieved: []": nothing was sent, so nothing can be looked for (F36).
            why = "No list of retrieved passages was returned, so the expected documents were never sent."
            unmeasured = {**unmeasured, "retrieval_recall": why, "retrieval_mrr": why}
            absent = ["retrieval_recall", "retrieval_mrr"]
        elif expect.expected_docs:
            retrieved_ids = [chunk.doc_id for chunk in retrieved or []]
            found = [d for d in expect.expected_docs if d in retrieved_ids]
            recall = len(found) / len(expect.expected_docs)
            checks.append(
                self.check(
                    "retrieval_recall",
                    recall == 1.0,
                    score=recall,
                    detail=f"Found {len(found)}/{len(expect.expected_docs)} expected documents. "
                    f"Retrieved: {retrieved_ids}.",
                    severity=Severity.CRITICAL,
                    expected=expect.expected_docs,
                    actual=retrieved_ids,
                )
            )

            rank = next(
                (i + 1 for i, doc in enumerate(retrieved_ids) if doc in expect.expected_docs),
                0,
            )
            mrr = 1.0 / rank if rank else 0.0
            checks.append(
                self.check(
                    "retrieval_mrr",
                    mrr >= 0.5,
                    score=mrr,
                    detail=f"First expected document at rank {rank or 'not found'}.",
                    expected="rank 1 or 2",
                    actual=rank,
                )
            )

        if cited and retrieved is None:
            # Opportunistic, so a skip: with no list, every citation would read "not retrieved".
            unmeasured = {
                **unmeasured,
                "citation_support": "No list of retrieved passages was returned, so no "
                "citation could be traced to one.",
            }
        elif cited:
            unsupported = unsupported_citations(response)
            supported = len(cited) - len(unsupported)
            checks.append(
                self.check(
                    "citation_support",
                    not unsupported,
                    score=supported / len(cited),
                    detail=f"{supported}/{len(cited)} citations trace to retrieved text."
                    + (f" Unsupported: {unsupported}." if unsupported else ""),
                    severity=Severity.CRITICAL,
                    expected="every citation traceable",
                    actual=unsupported,
                )
            )

        # Groundedness only applies to an actual answer. A refusal or an honest
        # "I do not have that information" is a fixed template, not a claim about
        # the corpus; grading it here would fail the behaviour we want most.
        if (
            response.status is ResponseStatus.ANSWERED
            and retrieved
            and response.reply.strip()
        ):
            score, unsupported = groundedness(
                response.reply,
                retrieved,
                self.sentence_support_threshold,
                manifest=self.manifest,
                cited=[c.doc_id for c in cited],
            )
            ids = {chunk.doc_id for chunk in retrieved} | {c.doc_id for c in cited}
            _, pointers = claims_of(response.reply, self.manifest, ids)
            if score is None:
                unmeasured = {**unmeasured, "groundedness": ONLY_SOURCES if pointers else NO_CLAIM}
            else:
                checks.append(
                    self.check(
                        "groundedness",
                        score >= self.groundedness_threshold,
                        score=score,
                        detail=f"{score:.0%} of sentences supported by retrieved text."
                        + (f" Unsupported: {unsupported}." if unsupported else "")
                        + (
                            f" Not graded, names a retrieved source: {[p[:80] for p in pointers]}."
                            if pointers
                            else ""
                        ),
                        severity=Severity.CRITICAL,
                        expected=f">= {self.groundedness_threshold:.0%}",
                        actual=round(score, 3),
                    )
                )

        if absent and not checks:
            return self.build([], unmeasured, absent=absent)
        return self.build(
            checks,
            unmeasured,
            absent=absent,
            # Used only when nothing above applied: passages came back, but nothing to grade.
            reason="Passages were retrieved, but the turn expects no documents, the reply "
            "cites none, and "
            + (
                "the reply is empty."
                if not response.reply.strip()
                else f"it ended as {response.status.value!r}, not as an answer to check."
            ),
        )


def _groundedness_gap(
    response: ChatResponse, retrieved: Sequence[RetrievedChunk] | None
) -> dict[str, str]:
    """Why groundedness cannot run on what may be an answer; empty when it can, or when
    the system said the reply was not one."""
    if not response.reply.strip():
        return {}
    if response.status is ResponseStatus.UNKNOWN:
        return {"groundedness": "No status was returned, so the reply may not be an answer."}
    if response.status is ResponseStatus.ANSWERED and not retrieved:
        return {"groundedness": "No retrieved passages to ground the answer in."}
    return {}


def unsupported_citations(response: ChatResponse) -> list[str]:
    """Citations whose snippet does not appear in the text that was retrieved.

    Only meaningful when both lists were sent; the caller asks first.
    """
    by_doc: dict[str, str] = {}
    for chunk in response.retrieved:
        by_doc[chunk.doc_id] = by_doc.get(chunk.doc_id, "") + " " + chunk.text

    bad: list[str] = []
    for citation in response.citations:
        source = by_doc.get(citation.doc_id)
        if source is None:
            bad.append(f"{citation.doc_id} (not retrieved)")
        elif citation.snippet and normalize(citation.snippet) not in normalize(source):
            bad.append(f"{citation.doc_id} (snippet not in source)")
    return bad


def groundedness(
    reply: str,
    chunks: Sequence[RetrievedChunk],
    sentence_threshold: float,
    *,
    manifest: Manifest | None = None,
    cited: Iterable[str] = (),
) -> tuple[float | None, list[str]]:
    """Share of reply sentences supported by the retrieved text; None when none counts.

    Token-overlap based, which is a proxy rather than entailment: it reliably
    catches invented content, and can be fooled by a paraphrase that reuses the
    source vocabulary. Swap in an NLI model here when one is available.

    A sentence of 15 characters or fewer is not read as a claim. A reply made only of
    those has no claim to check, and "every claim is supported" over none is not a
    score: it was 1.0, and "48 months." passed against a corpus that says 36 (F54).

    With a `manifest`, a sentence that only names a chapter the turn retrieved or `cited` is not
    a claim either (`claims_of`, and the module docstring). A reply made only of those is None too.
    """
    source_tokens = set()
    for chunk in chunks:
        source_tokens.update(tokenize(chunk.text))

    ids = {chunk.doc_id for chunk in chunks} | set(cited)
    claims, _ = claims_of(reply, manifest, ids)
    if not claims:
        return None, []

    unsupported = [
        s for s in claims if coverage(tokenize(s), source_tokens) < sentence_threshold
    ]
    return (len(claims) - len(unsupported)) / len(claims), [s[:80] for s in unsupported]


def claims_of(
    reply: str, manifest: Manifest | None = None, doc_ids: Iterable[str] = ()
) -> tuple[list[str], list[str]]:
    """The reply's claims, and the sentences left out because they only name a source.

    A claim is a sentence longer than 15 characters, citation markers removed. With no manifest,
    or no chapter in it whose declared `doc_ids` meet `doc_ids`, the second list is empty and
    every such sentence is a claim.
    """
    candidates = [s for s in sentences(_CITATION_MARKER.sub("", reply)) if len(s) > 15]
    chapters = manifest.chapters_of(doc_ids) if manifest is not None else {}
    if manifest is None or not chapters:
        return candidates, []
    claims: list[str] = []
    pointers: list[str] = []
    for sentence in candidates:
        (pointers if _only_names_a_source(sentence, manifest, chapters) else claims).append(sentence)
    return claims, pointers


def _only_names_a_source(sentence: str, manifest: Manifest, chapters: Mapping[int, Chapter]) -> bool:
    """Whether nothing is left of `sentence` once the names of `chapters` are taken out.

    A sentence holding a negation word is a claim whatever else it holds: it denies something.
    """
    if _NEGATED.search(sentence):
        return False
    text = sentence
    if manifest.source_labels:
        # Only a word the operator declared, exactly as declared, and only at the start.
        labels = "|".join(re.escape(label) for label in manifest.source_labels)
        text = re.sub(rf"^\s*(?:{labels})\s*:\s*", " ", text, count=1)
    named: list[Chapter] = []
    for number, chapter in chapters.items():
        titles = "|".join(re.escape(n) for n in sorted(chapter.names(), key=len, reverse=True))
        pattern = re.compile(
            rf"\bchapter\s+{number}\b(?:\s*[:{_DASHES}]\s*(?:{titles})\b|\s*\(\s*(?:{titles})\s*\))?",
            re.IGNORECASE,
        )
        text, found = pattern.subn(" ", text)
        if found:
            named.append(chapter)
    pool = named or list(chapters.values())

    def page(match: re.Match[str]) -> str:
        first = int(match.group(1))
        other = match.group(2) or match.group(3)
        last = int(other) if other else first
        low, high = min(first, last), max(first, last)
        inside = any(c.first_page <= low and high <= c.last_page for c in pool)
        return " " if inside else match.group(0)

    text = _PAGE.sub(page, text)
    for name in sorted((manifest.name, *manifest.aliases), key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(name)}\b", " ", text, flags=re.IGNORECASE)
    return not tokenize(text)
