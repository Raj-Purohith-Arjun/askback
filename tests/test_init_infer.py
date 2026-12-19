"""What `askback init` may conclude from recorded replies. Nothing here touches a network.

Written from the missing input up (invariant 8): a reply that was cut, a field that is not
there and evidence that points two ways must each leave a setting unguessed, with the reason.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Any

import pytest

from askback.init.infer import ID_KEYS, Inference, Reply, framing, infer, issued_id

Q = "What can you help me with?"


def _reply(payload: Any, *, ended: str = "complete", sent: dict[str, Any] | None = None) -> Reply:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return Reply(question=Q, sent=sent or {"query": Q}, raw=raw, ended=ended)


def _infer(*payloads: Any, **more: Any) -> Inference:
    return infer([_reply(p) for p in payloads], **more)


def _ndjson(*frames: Any) -> bytes:
    return b"".join(json.dumps(f).encode() + b"\n" for f in frames)


def _sse(*frames: Any) -> bytes:
    return b"".join(
        f"data: {f if isinstance(f, str) else json.dumps(f)}\n\n".encode() for f in frames
    )


def _live(found: Inference) -> dict[str, Any]:
    return {g.setting: g.value for g in found.guesses if g.live}


def _off(found: Inference) -> dict[str, Any]:
    return {g.setting: g.value for g in found.guesses if not g.live}


def _gap(found: Inference, setting: str) -> str:
    return next(g.why for g in found.gaps if g.setting == setting)


class TestAbsentInput:
    def test_no_reply_gives_no_guess(self) -> None:
        found = infer([])
        assert found.guesses == () and found.transport is None and found.gaps

    @pytest.mark.parametrize("ended", ["deadline", "size limit", "connection dropped"])
    @pytest.mark.parametrize("raw", [b'{"reply": "two words"}', _ndjson({"t": "a "}, {"t": "b"})])
    def test_a_cut_reply_gives_no_guess_even_when_it_parses(self, ended: str, raw: bytes) -> None:
        found = infer([_reply(raw), _reply(raw, ended=ended)])
        assert found.guesses == () and ended in found.gaps[0].why

    @pytest.mark.parametrize("raw", [b"", b"<html>Sign in here</html>", b"plain words", b'"two words"', b"[1]"])
    def test_a_reply_that_is_not_an_object_or_a_stream_gives_no_guess(self, raw: bytes) -> None:
        assert framing(raw) is None
        assert infer([_reply(raw), _reply(raw)]).guesses == ()

    def test_replies_in_two_framings_give_no_guess(self) -> None:
        found = _infer({"reply": "two words"}, _ndjson({"t": "a "}, {"t": "b"}))
        assert found.guesses == () and "differ" in found.gaps[0].why

    def test_every_guess_states_its_evidence(self) -> None:
        found = _infer({"reply": "two words", "status": "answered"}, {"reply": "four five", "status": "no_answer"})
        assert found.guesses and all(g.evidence.strip() for g in found.guesses)

    def test_no_evidence_or_reason_quotes_the_reply(self) -> None:
        found = _infer(
            {"reply": "secret alpha", "note": "secret beta", "status": "answered", "session_id": "secret-1"},
            {"reply": "secret gamma", "note": "secret delta", "status": "answered", "session_id": "secret-2"},
        )
        said = " ".join([*(g.evidence for g in found.guesses), *(g.why for g in found.gaps)])
        assert "secret" not in said


class TestText:
    def test_the_only_multi_word_text_is_the_guess(self) -> None:
        found = _infer({"reply": "two words", "id": "abc"}, {"reply": "other words here", "id": "abd"})
        assert _live(found) == {"response_mapping.text": "reply"}
        assert found.transport == "json"

    def test_a_nested_path_is_found(self) -> None:
        payload = {"choices": [{"message": {"role": "assistant", "content": "two words"}}]}
        assert _live(_infer(payload, payload)) == {"response_mapping.text": "choices.0.message.content"}

    def test_two_candidates_are_both_named_and_neither_is_chosen(self) -> None:
        found = _infer({"reply": "two words", "title": "more words"}, {"reply": "a b", "title": "c d"})
        assert _live(found) == {}
        gap = next(g for g in found.gaps if g.setting == "response_mapping.text")
        assert gap.candidates == ("reply", "title")

    def test_an_echo_of_the_question_is_not_the_answer(self) -> None:
        found = _infer({"query": Q, "reply": "two words"}, {"query": Q, "reply": "two words"})
        assert _live(found) == {"response_mapping.text": "reply"}
        assert _live(_infer({"query": Q}, {"query": Q})) == {}

    def test_text_in_only_some_replies_is_not_chosen(self) -> None:
        assert _live(_infer({"reply": "two words"}, {"other": "two words"})) == {}

    def test_passages_are_not_mistaken_for_the_answer(self) -> None:
        payload = {"answer": "two words", "sources": [{"id": "d1", "content": "a passage here"}]}
        found = _infer(payload, payload)
        assert _live(found) == {"response_mapping.text": "answer"}
        assert _off(found)["response_mapping.retrieved"] == {
            "path": "sources", "items": {"doc_id": "id", "text": "content"},
        }  # fmt: skip

    def test_typed_blocks_are_not_read_by_position(self) -> None:
        # F37: the text block moves from turn to turn.
        payload = {"content": [{"type": "text", "text": "two words"}]}
        found = _infer(payload, payload)
        assert _live(found) == {}
        assert "select" in _gap(found, "response_mapping.text")

    def test_a_key_holding_a_dot_cannot_be_a_path(self) -> None:
        assert _live(_infer({"a.b": "two words"}, {"a.b": "two words"})) == {}


def _items(*texts: str, **more: Any) -> list[dict[str, Any]]:
    return [{"id": f"d{i}", "content": t, **more} for i, t in enumerate(texts)]


class TestTextBesideARepeatedList:
    """F71: passages are multi-word text too. Told apart by where they sit, not what they are called."""

    #: Not in any table of names, so only the shape can find it.
    LIST = "zq_list"

    def _payload(self, items: Any, **more: Any) -> dict[str, Any]:
        return {"zq_reply": "two words", "meta": {self.LIST: items}, **more}

    def test_one_top_level_string_outranks_a_list_of_similar_objects(self) -> None:
        payload = self._payload(_items("a passage", "b passage"))
        found = _infer(payload, payload)
        assert _live(found) == {"response_mapping.text": "zq_reply"}
        assert _off(found)["response_mapping.retrieved"] == {
            "path": f"meta.{self.LIST}", "items": {"doc_id": "id", "text": "content"},
        }  # fmt: skip
        evidence = next(g.evidence for g in found.guesses if g.setting == "response_mapping.text")
        assert "top-level" in evidence and "only multi-word" not in evidence

    def test_two_top_level_strings_are_still_both_listed(self) -> None:
        payload = self._payload(_items("a passage", "b passage"), zq_note="more words")
        found = _infer(payload, payload)
        assert "response_mapping.text" not in _live(found)
        gap = next(g for g in found.gaps if g.setting == "response_mapping.text")
        assert {"zq_reply", "zq_note", f"meta.{self.LIST}.0.content"} <= set(gap.candidates)

    @pytest.mark.parametrize(
        "items",
        [
            _items("a passage"),  # one object is not a repetition: a reply can sit in one
            [{"id": "d0", "content": "a passage"}, {"other": "b passage"}],  # not similar
            _items("a passage", "b passage", type="text"),  # typed blocks can hold the reply (F37)
        ],
    )
    def test_a_list_that_is_not_similar_objects_keeps_every_candidate(self, items: Any) -> None:
        payload = self._payload(items)
        assert "response_mapping.text" not in _live(_infer(payload, payload))

    def test_a_nested_string_is_not_chosen_over_the_list(self) -> None:
        payload = {"data": {"zq_reply": "two words"}, self.LIST: _items("a passage", "b passage")}
        found = _infer(payload, payload)
        assert "response_mapping.text" not in _live(found)

    def test_a_list_with_no_document_id_is_not_proposed_as_passages(self) -> None:
        payload = self._payload([{"content": "a passage"}, {"content": "b passage"}])
        found = _infer(payload, payload)
        assert _live(found) == {"response_mapping.text": "zq_reply"}
        assert "response_mapping.retrieved" not in _off(found)

    def test_a_list_named_as_citations_is_not_also_proposed_as_passages(self) -> None:
        payload = {"zq_reply": "two words", "citations": _items("a passage", "b passage")}
        assert "response_mapping.retrieved" not in _off(_infer(payload, payload))

    def test_single_word_items_are_not_passages(self) -> None:
        payload = self._payload(_items("one", "two"))
        assert "response_mapping.retrieved" not in _off(_infer(payload, payload))


DIFY_WIRE = Path(__file__).parents[1] / "examples/validation/dify/probe/run1-wire.jsonl"


class TestRecordedDify:
    """The first two replies saved from Dify, each to a fresh conversation."""

    @staticmethod
    def _found() -> Inference:
        rows = [json.loads(line) for line in DIFY_WIRE.read_text("utf-8").splitlines()[:2]]
        return infer(
            [
                Reply(r["request"]["query"], r["request"], json.dumps(r["response"]).encode(), "complete")
                for r in rows
            ]
        )

    def test_the_answer_is_chosen_and_the_passages_and_reasoning_are_proposed(self) -> None:
        found = self._found()
        assert _live(found) == {"response_mapping.text": "answer"}
        assert _off(found)["response_mapping.retrieved"] == {
            "path": "metadata.retriever_resources",
            "items": {"doc_id": "document_id", "text": "content"},
        }
        assert {"open": "<think>", "close": "</think>"} in _off(found)["reply_spans"]

    def test_no_field_name_of_an_agent_was_added_to_init(self) -> None:
        # Words init already used before F71 that a recorded reply also uses. The set may shrink.
        # A new word would be a vocabulary of agent fields (invariant 6).
        before = {"citations", "content", "document_id", "error_msg", "event", "id", "input",
                  "message", "metadata", "name", "query", "role", "sources", "status", "text",
                  "tool_calls", "tool_name", "type"}  # fmt: skip

        def keys(node: Any) -> set[str]:
            below = node.values() if isinstance(node, dict) else node if isinstance(node, list) else ()
            own = set(node) if isinstance(node, dict) else set()
            return own.union(*(keys(v) for v in below))

        root = Path(__file__).parents[1]
        wires = sorted((root / "examples/validation").glob("*/probe/*.jsonl"))
        seen: set[str] = set()
        for wire in wires:
            for line in wire.read_text("utf-8").splitlines():
                row = json.loads(line)
                seen |= keys(row.get("response", row))
        assert "retriever_resources" in seen and "answer" in seen

        used: set[str] = set()
        for source in sorted((root / "src/askback/init").glob("*.py")):
            for node in ast.walk(ast.parse(source.read_text("utf-8"))):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and " " not in node.value:
                    used |= set(re.findall(r"\w+", node.value))
        # Keys to try in a request, not names read as evidence: the one written is the one a word
        # came back under (tests/test_init_conversation.py). Nothing else may be added this way.
        tried = {"sessionId", "session_id", "conversation_id", "conversationId", "chatId", "thread_id"}
        assert set(ID_KEYS) == tried, "a seventh key needs a decision, not only an edit to init"
        assert (seen & used) - tried <= before


class TestOptionalFieldsAreOff:
    def test_a_status_is_proposed_only_when_the_value_is_askbacks_own_word(self) -> None:
        found = _infer({"reply": "a b", "status": "answered"}, {"reply": "a b", "status": "no_answer"})
        assert _off(found)["response_mapping.status"] == "status"
        for word in ("ok", "success", "unknown", ""):
            found = _infer({"reply": "a b", "status": word}, {"reply": "a b", "status": word})
            assert "response_mapping.status" not in _off(found)

    def test_two_status_fields_are_not_chosen_between(self) -> None:
        payload = {"reply": "a b", "status": "answered", "state": "answered"}
        assert "response_mapping.status" not in _off(_infer(payload, payload))

    @pytest.mark.parametrize(
        ("field", "value", "setting", "guess"),
        [
            ("route", "sales", "response_mapping.route", "route"),
            ("intent", "refund", "response_mapping.intent", "intent"),
            ("error", None, "response_mapping.error", "error"),
            ("tool_calls", [{"name": "search"}], "response_mapping.tools", "tool_calls"),
            ("citations", [{"doc_id": "d"}], "response_mapping.citations", "citations"),
            ("retrieved", [{"doc_id": "d", "text": "t"}], "response_mapping.retrieved", "retrieved"),
        ],
    )
    def test_a_field_whose_name_and_shape_fit_is_proposed_off(
        self, field: str, value: Any, setting: str, guess: Any
    ) -> None:
        payload = {"reply": "a b", field: value}
        found = _infer(payload, payload)
        assert _off(found)[setting] == guess and setting not in _live(found)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("route", {"x": 1}),
            ("tool_calls", []),  # an empty list does not show what its items look like
            ("tool_calls", [{"debug": 1}]),  # F47: the name alone is not evidence
            ("citations", "a string"),
            ("error", "boom"),  # an error in a reply that worked is not an error field
        ],
    )
    def test_the_name_alone_is_not_enough(self, field: str, value: Any) -> None:
        payload = {"reply": "a b", field: value}
        assert _off(_infer(payload, payload)) == {}

    def test_reply_spans_need_an_opening_and_a_closing_tag(self) -> None:
        payload = {"reply": "<think>hm hm</think> the answer"}
        assert _off(_infer(payload, payload))["reply_spans"] == [{"open": "<think>", "close": "</think>"}]
        payload = {"reply": "<think> never closed"}
        assert _off(_infer(payload, payload)) == {}


class TestSessions:
    A, B = {"reply": "a b", "conversation_id": "x1"}, {"reply": "a b", "conversation_id": "x2"}

    def test_an_id_that_differs_between_fresh_requests_was_issued(self) -> None:
        assert issued_id([_reply(self.A), _reply(self.B)]) == ("conversation_id", "x1")

    def test_an_id_we_sent_is_not_issued(self) -> None:
        sent = {"query": Q, "conversation_id": "x1"}
        assert issued_id([_reply(self.A, sent=sent), _reply(self.B, sent=sent)]) is None

    @pytest.mark.parametrize("second", [A, {"reply": "a b"}, {"reply": "a b", "conversation_id": 3}])
    def test_the_same_id_or_none_is_not_evidence(self, second: dict[str, Any]) -> None:
        assert issued_id([_reply(self.A), _reply(second)]) is None

    def test_one_reply_or_a_message_id_is_not_evidence(self) -> None:
        assert issued_id([_reply(self.A)]) is None
        pair = [_reply({"reply": "a b", "message_id": n}) for n in ("m1", "m2")]
        assert issued_id(pair) is None

    def test_the_proposal_needs_the_id_to_come_back_and_stays_off(self) -> None:
        pair = [_reply(self.A), _reply(self.B)]
        follow = _reply(self.A, sent={"query": Q, "conversation_id": "x1"})
        found = infer(pair, follow_up=follow)
        assert _off(found)["conversation"] == {"state": "server_issued"}
        assert _off(found)["response_mapping.session"] == "conversation_id"
        assert _off(found)["request_template.conversation_id"] == "{server_session_id}"
        evidence = next(g.evidence for g in found.guesses if g.setting == "conversation")
        assert "does not show" in evidence, "an id that comes back is not memory"

    @pytest.mark.parametrize("follow", [None, _reply(B, sent={"conversation_id": "x1"}), _reply(b"", ended="deadline")])
    def test_without_the_id_coming_back_nothing_is_proposed(self, follow: Reply | None) -> None:
        found = infer([_reply(self.A), _reply(self.B)], follow_up=follow)
        assert "conversation" not in _off(found) and _gap(found, "conversation")


class TestStreams:
    def test_ndjson_with_an_end_flag(self) -> None:
        raw = _ndjson(
            {"message": {"content": "two "}, "done": False},
            {"message": {"content": "words"}, "done": False},
            {"message": {"content": ""}, "done": True},
        )
        found = _infer(raw, raw)
        assert found.transport == "ndjson"
        assert _live(found) == {
            "response_mapping.text": "message.content",
            "stream.framing": "ndjson",
            "stream.content": [{"match": {}, "text": "append"}],
            "stream.end": {"match": {"done": True}},
        }

    def test_sse_with_a_sentinel(self) -> None:
        raw = _sse(*({"choices": [{"delta": {"content": w}}]} for w in ("two ", "words")), "[DONE]")
        found = _infer(raw, raw)
        assert _live(found)["stream.framing"] == "sse"
        assert _live(found)["stream.end"] == {"sentinel": "[DONE]"}
        assert _live(found)["response_mapping.text"] == "choices.0.delta.content"

    def test_the_content_type_is_not_consulted(self) -> None:
        # Onyx labels newline-delimited JSON `text/event-stream`.
        assert framing(_ndjson({"a": 1}, {"a": 2})) == "ndjson"
        assert framing(_sse({"a": 1})) == "sse"
        assert framing(b'{"a": 1}\n') == "json", "one object is a plain reply, not a stream of one"

    def test_a_stream_that_resends_the_whole_text_replaces(self) -> None:
        raw = _ndjson({"t": "one"}, {"t": "one two"}, {"t": "one two three"}, {"end": True})
        assert _live(_infer(raw, raw))["stream.content"] == [{"match": {}, "text": "replace"}]

    def test_a_draft_swapped_for_a_final_answer_is_not_guessed(self) -> None:
        raw = _sse(
            {"kind": "piece", "text": "Let me "}, {"kind": "piece", "text": "check."},
            {"kind": "final", "text": "The answer is here."}, {"kind": "end"},
        )  # fmt: skip
        found = _infer(raw, raw)
        assert _live(found)["stream.framing"] == "sse"
        assert "stream.content" not in _live(found) and "kind" in _gap(found, "stream.content")

    def test_two_content_frames_of_two_kinds_are_not_guessed(self) -> None:
        raw = _sse({"kind": "draft", "text": "one two "}, {"kind": "final", "text": "three four"}, {"kind": "end"})
        assert "stream.content" not in _live(_infer(raw, raw))

    def test_a_timestamp_per_frame_does_not_hide_the_text(self) -> None:
        raw = _ndjson(
            {"at": "2026-01-01T00:00:01Z", "t": "two "}, {"at": "2026-01-01T00:00:02Z", "t": "words"},
            {"at": "2026-01-01T00:00:03Z", "done": True},
        )  # fmt: skip
        assert _live(_infer(raw, raw))["stream.content"] == [{"match": {}, "text": "append"}]

    def test_text_at_two_paths_is_not_chosen_between(self) -> None:
        raw = _ndjson({"think": "hm "}, {"think": "hm"}, {"t": "two "}, {"t": "words"}, {"done": True})
        found = _infer(raw, raw)
        assert "response_mapping.text" not in _live(found)
        gap = next(g for g in found.gaps if g.setting == "response_mapping.text")
        assert gap.candidates == ("t", "think")

    def test_a_single_content_frame_cannot_say_append_or_replace(self) -> None:
        raw = _ndjson({"t": "two words"}, {"done": True})
        assert "stream.content" not in _live(_infer(raw, raw))

    def test_a_stream_that_ends_only_by_closing_has_no_end(self) -> None:
        raw = _ndjson({"t": "two "}, {"t": "more "}, {"t": "words"})
        found = _infer(raw, raw)
        assert "stream.end" not in _live(found)
        assert "clos" in _gap(found, "stream.end"), "a closed connection is not an end"

    def test_the_last_word_of_the_answer_is_not_an_end_marker(self) -> None:
        raw = _sse({"t": "two "}, {"t": "words"})
        assert "stream.end" not in _live(_infer(raw, raw))

    def test_an_end_seen_in_only_one_stream_is_not_guessed(self) -> None:
        one = _ndjson({"t": "two "}, {"t": "words"}, {"done": True})
        two = _ndjson({"t": "two "}, {"t": "words"})
        assert "stream.end" not in _live(_infer(one, two))
        assert "stream.end" not in _live(infer([_reply(one)])), "one stream is not two"

    def test_a_marker_that_also_appears_earlier_is_not_an_end(self) -> None:
        raw = _ndjson({"t": "two ", "done": True}, {"t": "words", "done": True}, {"done": True})
        assert "stream.end" not in _live(_infer(raw, raw))

    def test_a_number_that_happens_to_match_is_not_an_end(self) -> None:
        raw = _ndjson({"n": 1, "t": "two "}, {"n": 2, "t": "words"}, {"n": 3})
        assert "stream.end" not in _live(_infer(raw, raw))

    def test_an_sse_event_name_can_be_the_end(self) -> None:
        raw = b'event: token\ndata: {"t": "two "}\n\nevent: token\ndata: {"t": "words"}\n\nevent: done\ndata: {"x": 1}\n\n'
        assert _live(_infer(raw, raw))["stream.end"] == {"event": "done"}

    def test_quiet_is_never_guessed(self) -> None:
        raw = _ndjson({"t": "two "}, {"t": "words"})
        assert "quiet_s" not in json.dumps([g.value for g in _infer(raw, raw).guesses])
