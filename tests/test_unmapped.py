"""Finding F47: a response mapping reads only what the config declares.

The adapters used to default every `response_mapping` key to a name from askback's own reply
shape. A config that never mentioned tools still read a top-level `tool_calls`, and Onyx sends
one in another shape (`tool_name`, not `name`): 12 of 16 cases errored with
"tools[0] needs a 'name'", which reads as the agent's fault. Now an undeclared key is not read,
and a declared check whose input sits behind one is an error that says the mapping is
unconfigured, not that the agent sent nothing.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_unmapped.py")
requires("respx", extra="dev", test_module="tests/test_unmapped.py")

import httpx  # noqa: E402
import respx  # noqa: E402

from askback.adapters.base import unmapped_keys  # noqa: E402
from askback.adapters.http import HTTPAdapter  # noqa: E402
from askback.adapters.scripted import ScriptedAdapter  # noqa: E402
from askback.core.errors import AgentCallError, ConfigError  # noqa: E402
from askback.datasets.schema import Expectations, TestCase, Turn  # noqa: E402
from askback.evaluation.engine import ABSENT_INPUT_KEY, EvaluationEngine  # noqa: E402
from askback.evaluation.rule_based import RuleBasedEvaluator  # noqa: E402
from askback.runner import TestRunner  # noqa: E402

URL = "http://agent.test/chat"
SRC = Path(__file__).resolve().parents[1] / "src" / "askback"

#: An Onyx reply, cut down from examples/validation/onyx/probe: `tool_calls` in its own shape.
ONYX = {
    "answer": "The hotel cap is 180 EUR a night.",
    "tool_calls": [{"tool_name": "run_search", "tool_arguments": {}, "tool_result": []}],
    "top_documents": [{"document_id": "travel-policy", "blurb": "..."}],
}


def _adapter(mapping: dict[str, str]) -> HTTPAdapter:
    return HTTPAdapter(
        URL,
        principal_headers={"default": {}, "test_user": {}},
        response_mapping=mapping,
        max_attempts=1,
    )


def _run(mapping: dict[str, str], expect: Expectations) -> Any:
    case = TestCase(id="c", turns=[Turn(user="hotel cap?", expect=expect)])
    with respx.mock() as router:
        router.post(URL).mock(return_value=httpx.Response(200, json=ONYX))
        report = TestRunner(_adapter(mapping), EvaluationEngine([RuleBasedEvaluator()])).run(
            [case]
        )
    return report.cases[0]


class TestOnlyWhatIsDeclaredIsRead:
    def test_an_undeclared_field_of_the_same_name_is_not_read(self) -> None:
        with respx.mock() as router:
            router.post(URL).mock(return_value=httpx.Response(200, json=ONYX))
            with _adapter({"text": "answer"}) as adapter:
                response = adapter.send("hotel cap?", session_id="s")

        # Before F47 this raised AgentCallError("tools[0] needs a 'name'").
        assert response.reply == ONYX["answer"]
        assert not response.has("tool_calls") and not response.has("retrieved")
        assert response.reported == frozenset()

    def test_a_declared_key_is_still_read_and_its_shape_still_checked(self) -> None:
        with respx.mock() as router:
            router.post(URL).mock(return_value=httpx.Response(200, json=ONYX))
            with (
                _adapter({"text": "answer", "tools": "tool_calls"}) as adapter,
                pytest.raises(
                    AgentCallError,
                    match=r"agent\.response_mapping\.tools reads 'tool_calls', and item 0 there "
                    r"has no 'name'",
                ),
            ):
                adapter.send("hotel cap?", session_id="s")

    def test_text_has_no_default_either(self) -> None:
        with pytest.raises(ConfigError, match=r"response_mapping\.text is required"):
            HTTPAdapter(URL, principal_headers={"default": {}})

    def test_the_adapter_says_which_keys_it_does_not_read(self) -> None:
        adapter = _adapter({"text": "answer", "tools": "tool_calls", "error": "error_msg"})
        assert unmapped_keys(adapter) == {
            "route", "status", "intent", "citations", "retrieved", "session",
        }  # fmt: skip
        # A Python adapter maps nothing from config: nothing of it is unconfigured.
        assert unmapped_keys(ScriptedAdapter(replies={})) == frozenset()


class TestTheErrorNamesTheMapping:
    def test_a_declared_check_on_an_unmapped_key_is_an_error_about_the_config(self) -> None:
        case = _run({"text": "answer"}, Expectations(expected_tools=["run_search"]))

        assert not case.passed and case.error is not None
        assert "response_mapping.tools" in case.error and "unconfigured" in case.error
        assert "agent never sent" not in case.error

    def test_declared_and_missing_from_the_reply_still_says_the_agent_sent_nothing(self) -> None:
        case = _run({"text": "answer", "citations": "citation_info"}, Expectations(min_citations=1))

        assert case.error is not None and "agent never sent" in case.error
        assert "unconfigured" not in case.error


def _absent_names() -> set[str]:
    """Every check name an evaluator can mark as a declared absence, read from the source."""
    names: set[str] = set()

    def strings(node: ast.AST) -> list[str]:
        if isinstance(node, (ast.Tuple, ast.List)):
            return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        return []

    for path in (SRC / "evaluation").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "absent":
                        names.update(strings(kw.value))
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and func.attr == "append"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "absent"
                ):
                    names.update(strings(ast.List(elts=node.args)))
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "absent" for t in node.targets
            ):
                names.update(strings(node.value))
    return names


def test_every_check_that_can_be_absent_names_the_key_it_reads() -> None:
    found = _absent_names()
    assert len(found) >= 10, f"the source scan found too little to trust: {sorted(found)}"
    missing = found - set(ABSENT_INPUT_KEY)
    assert not missing, (
        f"{sorted(missing)} can be a declared absence but engine.ABSENT_INPUT_KEY does not say "
        "which response_mapping key it reads, so its error cannot say the mapping is unconfigured"
    )
