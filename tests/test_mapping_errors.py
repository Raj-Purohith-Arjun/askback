"""A reply the mapping cannot read names the config key to fix (S-3).

Stranger test, 2026-12-08: AnythingLLM's sources, mapped as citations with no `items`, errored
every case with "citations[0] needs a 'doc_id'" and then "Check agent.url and the agent section of
the config" (recorded in that test's report run_b581e6343d.json, which is not in this repository).
It named no mapping key. Now the error is a `ReplyMappingError` that names
`agent.response_mapping.<key>` and the path it read. A missing field, or a text of another type,
also lists the item's own keys; an item or a metadata of the wrong type states only that type. The
`items` declaration that would read the item is suggested, on a condition, only when the field
is absent (or null) and no `items` is declared.

Real sockets: a stdlib server sends the body, and the HTTP adapter reads it.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_mapping_errors.py")

from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.core.errors import AgentCallError, ReplyMappingError  # noqa: E402
from askback.core.hints import EVAL, SCAN, cause_of, hint_for  # noqa: E402
from askback.datasets.schema import TestCase, Turn  # noqa: E402
from askback.evaluation.engine import EvaluationEngine  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402


def _serving(body: dict[str, Any]) -> Iterator[str]:
    raw = json.dumps(body).encode()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/chat"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def agent(request: pytest.FixtureRequest) -> Iterator[str]:
    yield from _serving(request.param)


#: An AnythingLLM source: the keys are the ones that report recorded, the values are made up.
#: `sources` is the path the stranger test's config reads.
SOURCE = {
    "_distance": 0.4, "chunkSource": "", "description": "", "docAuthor": "", "docSource": "",
    "id": "a1", "published": "", "score": 0.6, "text": "...", "title": "FAQ",
    "token_count_estimate": 3, "url": "file://faq.txt", "wordCount": 1,
}  # fmt: skip
#: As the report printed them, so the message is checked against the recorded list.
KEYS = (
    "['_distance', 'chunkSource', 'description', 'docAuthor', 'docSource', 'id', 'published', "
    "'score', 'text', 'title', 'token_count_estimate', 'url', 'wordCount']"
)
SOURCES = {"textResponse": "An answer.", "sources": [SOURCE]}


def _send(url: str, mapping: dict[str, Any]) -> None:
    adapter = HTTPAdapter(
        url, principal_headers={"default": {}}, response_mapping=mapping, max_attempts=1,
        backoff_s=0.0,
    )  # fmt: skip
    with adapter:
        adapter.send("hello", session_id="s")


@pytest.mark.parametrize("agent", [SOURCES], indirect=True)
def test_a_citation_with_no_doc_id_names_the_key_and_the_fix(agent: str) -> None:
    with pytest.raises(ReplyMappingError) as caught:
        _send(agent, {"text": "textResponse", "citations": "sources"})
    assert str(caught.value) == (
        "agent.response_mapping.citations reads 'sources', and item 0 there has no 'doc_id' "
        f"(its keys: {KEYS}). If one of those keys holds it, say which: citations: "
        "{path: sources, items: {doc_id: <one of those keys>}}"
    )
    assert isinstance(caught.value, AgentCallError)  # still an error to every caller


@pytest.mark.parametrize(
    "agent", [{"textResponse": "A.", "sources": [{"doc_id": "d1", "title": "FAQ"}]}], indirect=True
)
def test_a_passage_with_no_text_names_every_field_items_must_give(agent: str) -> None:
    with pytest.raises(ReplyMappingError) as caught:
        _send(agent, {"text": "textResponse", "retrieved": "sources"})
    assert str(caught.value) == (
        "agent.response_mapping.retrieved reads 'sources', and item 0 there has no 'text' "
        "(its keys: ['doc_id', 'title']). If one of those keys holds it, say which: retrieved: "
        "{path: sources, items: {doc_id: <one of those keys>, text: <one of those keys>}}"
    )


@pytest.mark.parametrize(
    "agent", [{"textResponse": "A.", "sources": [{"doc_id": "d1", "text": 5}]}], indirect=True
)
def test_text_of_another_type_is_named_as_that_with_no_items_suggestion(agent: str) -> None:
    # The item has a 'text': "has no 'text'" and an items declaration would point the wrong way.
    with pytest.raises(ReplyMappingError) as caught:
        _send(agent, {"text": "textResponse", "retrieved": "sources"})
    assert str(caught.value) == (
        "agent.response_mapping.retrieved reads 'sources', and item 0 there has a 'text' that "
        "is an int, not text (its keys: ['doc_id', 'text'])"
    )


@pytest.mark.parametrize(
    "agent", [{"textResponse": "A.", "sources": [{"id": "d1", "body": 5}]}], indirect=True
)
def test_declared_text_of_another_type_names_the_key_and_repeats_no_items(agent: str) -> None:
    with pytest.raises(ReplyMappingError) as caught:
        _send(agent, {"text": "textResponse",
                      "retrieved": {"path": "sources", "items": {"doc_id": "id", "text": "body"}}})  # fmt: skip
    message = str(caught.value)
    assert message == (
        "agent.response_mapping.retrieved.items.text is 'body', and item 0 holds an int there, "
        "not text (its keys: ['body', 'id'])"  # the agent's own keys, not the renamed ones
    )
    assert "items: {" not in message


@pytest.mark.parametrize(
    "agent",
    [{"textResponse": "A.", "sources": [{"id": "d", "body": "t", "meta": "x"}]}],
    indirect=True,
)
def test_declared_metadata_that_is_not_an_object_names_its_own_path(agent: str) -> None:
    items = {"doc_id": "id", "text": "body", "metadata": "meta"}
    with pytest.raises(ReplyMappingError, match=(
        r"^agent\.response_mapping\.retrieved\.items\.metadata is 'meta', and item 0 holds a "
        r"str there, not an object$"
    )):  # fmt: skip
        _send(agent, {"text": "textResponse", "retrieved": {"path": "sources", "items": items}})


@pytest.mark.parametrize(
    "agent", [{"textResponse": "A.", "sources": [{"doc_id": "d1", "text": None}]}], indirect=True
)
def test_a_null_text_reads_as_absent_with_the_conditional_suggestion(agent: str) -> None:
    # Null is absent, as in `ItemKeys.rename`: the suggestion stays conditional, so it guesses
    # no cause, though 'text' is among the keys listed.
    with pytest.raises(ReplyMappingError) as caught:
        _send(agent, {"text": "textResponse", "retrieved": "sources"})
    assert str(caught.value) == (
        "agent.response_mapping.retrieved reads 'sources', and item 0 there has no 'text' "
        "(its keys: ['doc_id', 'text']). If one of those keys holds it, say which: retrieved: "
        "{path: sources, items: {doc_id: <one of those keys>, text: <one of those keys>}}"
    )


@pytest.mark.parametrize("agent", [{"textResponse": "A.", "sources": ["a string"]}], indirect=True)
def test_an_item_that_is_not_an_object_says_so(agent: str) -> None:
    with pytest.raises(ReplyMappingError, match=(
        r"^agent\.response_mapping\.citations reads 'sources', and item 0 there is a str, "
        r"not an object with a 'doc_id'$"
    )):  # fmt: skip
        _send(agent, {"text": "textResponse", "citations": "sources"})


@pytest.mark.parametrize(
    "agent",
    [{"textResponse": "A.", "sources": [{"doc_id": "d", "text": "t", "metadata": "x"}]}],
    indirect=True,
)
def test_metadata_that_is_not_an_object_names_the_key(agent: str) -> None:
    with pytest.raises(ReplyMappingError, match=(
        r"^agent\.response_mapping\.retrieved reads 'sources', and item 0 there has a "
        r"metadata that is a str, not an object$"
    )):  # fmt: skip
        _send(agent, {"text": "textResponse", "retrieved": "sources"})


@pytest.mark.parametrize("agent", [{"textResponse": "A.", "sources": [{"id": "a1"}]}], indirect=True)
def test_a_declared_items_key_that_finds_nothing_is_a_mapping_error_too(agent: str) -> None:
    with pytest.raises(ReplyMappingError, match=r"response_mapping\.citations\.items\.doc_id"):
        _send(agent, {"text": "textResponse",
                      "citations": {"path": "sources", "items": {"doc_id": "document_id"}}})  # fmt: skip


class TestTheHint:
    ERROR = "ReplyMappingError: agent.response_mapping.citations reads 'sources', and item 0 ..."

    def test_the_cause_is_the_mapping(self) -> None:
        assert cause_of(self.ERROR) == "mapping"
        assert cause_of(f"turn 2 of 3: {self.ERROR}") == "mapping"

    def test_eval_names_both_possible_causes_and_picks_neither(self) -> None:
        # A declared `items` key can be right and still fail on an item sent without the field.
        assert hint_for(self.ERROR, EVAL(4)) == (
            "The item does not have the shape agent.response_mapping reads: either the key the "
            "message names is mapped wrongly, or the agent sent this item in another shape."
        )

    def test_scan_says_its_mapping_was_a_guess(self) -> None:
        assert hint_for(self.ERROR, SCAN) == (
            "The guessed response_mapping does not fit this reply: write a config with "
            "`askback init <url>` and fix the key the message names."
        )


@pytest.mark.parametrize("agent", [SOURCES], indirect=True)
def test_the_case_is_still_an_error_and_never_passes(agent: str) -> None:
    adapter = HTTPAdapter(
        agent, principal_headers={"default": {}, "test_user": {}},
        response_mapping={"text": "textResponse", "citations": "sources"}, max_attempts=1,
    )  # fmt: skip
    case = TestCase(id="c", suite="s", turns=[Turn(user="hello")])
    (result,) = TestRunner(adapter, EvaluationEngine([RuleBasedEvaluator()]), workers=1).run(
        [case]
    ).cases
    assert result.outcome == "error" and not result.passed
    assert (result.error or "").startswith(
        "ReplyMappingError: agent.response_mapping.citations reads 'sources'"
    )
