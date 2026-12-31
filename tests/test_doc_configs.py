"""A config the docs tell someone to write must load.

Since F47 `response_mapping.text` has no default, and an `http` or `socketio` config without it
is refused at load. A documented config that is refused breaks the first thing a reader tries
(invariant 10's spirit, for the configs that are not the demo). This loads every fenced YAML
block in the README and `docs/` that names one of those adapters, through the factory a run
uses. A fragment that names no adapter is not a config and is not loaded.

The config templates are loaded the same way, and must list the principal a case with no `user_id`
runs as. Without it every such case is an error (F39). `tests/test_documented_principals.py` runs one.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from askback.adapters.factory import build_adapter
from askback.core.config import AppConfig
from askback.datasets.schema import TestCase, Turn

ROOT = Path(__file__).resolve().parents[1]
DOCS = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
_BLOCK = re.compile(r"^( *)```ya?ml\n(.*?)^\1```", re.S | re.M)
_CONFIG_ADAPTER = re.compile(r"^\s*adapter:\s*(http|socketio|websocket)\b", re.M)


def _documented_configs() -> list[Any]:
    found = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        for match in _BLOCK.finditer(text):
            indent = len(match.group(1))
            body = "\n".join(line[indent:] for line in match.group(2).splitlines())
            if _CONFIG_ADAPTER.search(body):
                line = text[: match.start()].count("\n") + 1
                found.append(pytest.param(body, id=f"{doc.relative_to(ROOT)}:{line}"))
    return found


CONFIGS = _documented_configs()


def test_the_docs_show_configs_to_check() -> None:
    # The README's and writing-an-adapter's: if this finds none, the pattern broke, not the docs.
    assert len(CONFIGS) >= 2


@pytest.mark.parametrize("body", CONFIGS)
def test_a_documented_config_loads(
    body: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("httpx")
    if "adapter: websocket" in body:
        pytest.importorskip("websockets")
    if "adapter: socketio" in body:
        pytest.importorskip("socketio")
    # Building an adapter registers the config's tool declarations process-wide.
    monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [])
    for name in set(re.findall(r"\$\{(\w+)", body)):
        monkeypatch.setenv(name, "set-for-the-test")
    path = tmp_path / "askback.yaml"
    path.write_text(body, encoding="utf-8")

    config = AppConfig.load(path)
    assert "text" in yaml.safe_load(body)["agent"]["response_mapping"]
    build_adapter(config)  # constructing validates the mapping; nothing is sent


@pytest.mark.parametrize(
    "template", ["config/askback.example.yaml", "examples/validation/TEMPLATE/config.yaml"]
)
def test_a_config_template_loads_and_lists_the_principal_a_case_runs_as_by_default(
    template: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("httpx")
    monkeypatch.setattr("askback.evaluation.safety_eval._SIDE_EFFECT_SOURCES", [])
    monkeypatch.setenv("AGENT_URL", "http://127.0.0.1:9/chat")

    config = AppConfig.load(ROOT / template)
    build_adapter(config)
    unnamed = TestCase(id="t", turns=[Turn(user="hi")]).user_id
    assert unnamed in config.raw["agent"]["principal_headers"]
