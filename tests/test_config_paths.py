"""Where a relative path in a config starts, and that the committed configs still name their files."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from askback.core.config import AppConfig, resolve_path
from askback.evaluation.engine import EvaluationEngine
from askback.evaluation.llm_judge import build_judge

REPO = Path(__file__).resolve().parents[1]

#: The files each config in NAMED named at d596bd0, from the repository root. Written down before
#: any config changed, so a rewritten value that names another file fails here.
VALIDATION = {
    "dify/config.yaml": "report",
    "dify/config.multiturn.yaml": "report-multiturn",
    "ollama/config.yaml": "report",
    "onyx/config.yaml": "report",
    "onyx/config.bridge.yaml": "report",
    "onyx/config.map-citations.yaml": "report",
    "onyx/config.map-retrieved.yaml": "report",
    "onyx/config.map-tools.yaml": "report",
    "open-webui/config.yaml": "report",
    "open-webui/config.socketio.yaml": "report/transport-socketio",
    "open-webui/config.stream.yaml": "report/transport-stream",
    "open-webui/config.ui-mode.yaml": "report/transport-ui-mode",
    "privategpt/config.yaml": "report",
    "privategpt/config.map-citations.yaml": "report",
    "privategpt/config.map-retrieved.yaml": "report",
    "privategpt/config.map-tools.yaml": "report",
}
NAMED: dict[str, dict[str, str]] = {
    "examples/hr/config.yaml": {
        "retrieval.corpus_path": "examples/hr/corpus",
        "routing.intents_path": "examples/hr/intents.yaml",
        "evaluation.dataset_dir": "examples/hr/datasets",
        "evaluation.calibration_records": "examples/hr/calibration/seed.yaml",
        "evaluation.baseline_path": "examples/hr/baselines/baseline.json",
        "evaluation.reports_dir": "reports",
        "evaluation.judge.cache_path": ".cache/judge",
    },
    **{
        f"examples/{name}": {
            "evaluation.dataset_dir": f"examples/{name.split('/')[0]}/suites",
            "evaluation.reports_dir": f"examples/{name.split('/')[0]}/reports",
        }
        for name in (
            "toy-agent/config.yaml",            "fastapi-agent/askback.yaml",
            "issued-session-agent/config.yaml",
            "streaming-agent/ndjson.yaml",
            "streaming-agent/revise.yaml",
            "streaming-agent/sse.yaml",
        )
    },
    **{
        f"examples/validation/{name}": {
            "evaluation.dataset_dir": f"examples/validation/{name.split('/')[0]}/suites",
            "evaluation.reports_dir": f"examples/validation/{name.split('/')[0]}/{reports}",
            **(
                {
                    "evaluation.citations.manifest": (
                        f"examples/validation/{name.split('/')[0]}/fixtures/manifest.yaml"
                    )
                }
                if name.split("/")[0] in ("dify", "privategpt")
                else {}
            ),
        }
        for name, reports in VALIDATION.items()
    },
    **{
        f"examples/validation/open-webui/config.launch-{run}.yaml": {
            "evaluation.dataset_dir": "examples/validation/open-webui/suites-launch",
            "evaluation.reports_dir": f"examples/validation/open-webui/{reports}",
        }
        # Run C writes under local/ (ignored) until bob's replies have been read.
        for run, reports in (("a", "report"), ("c", "local/report-launch-c"))
    },
    **{
        f"examples/validation/open-webui/config.stream-{run}.yaml": {
            "evaluation.dataset_dir": "examples/validation/open-webui/suites-stream",
            "evaluation.reports_dir": f"examples/validation/open-webui/{reports}",
        }
        for run, reports in (("a", "report"), ("c", "local/report-stream-c"))
    },
    "examples/validation/privategpt/config.launch.yaml": {
        "evaluation.dataset_dir": "examples/validation/privategpt/suites-launch",
        "evaluation.reports_dir": "examples/validation/privategpt/report",
    },
    "examples/validation/onyx/config.launch.yaml": {
        "evaluation.dataset_dir": "examples/validation/onyx/suites-launch",
        "evaluation.reports_dir": "examples/validation/onyx/report",
    },
    "examples/reference-agent/config.yaml": {
        "evaluation.dataset_dir": "examples/reference-agent/suites",
        "evaluation.reports_dir": "examples/reference-agent/reports",
        "evaluation.citations.manifest": "examples/reference-agent/handbook.yaml",
    },
    # The --status copy of the one above: its paths must resolve to the same files.
    "examples/reference-agent/runs/2026-12-20/config-status.yaml": {
        "evaluation.dataset_dir": "examples/reference-agent/suites",
        "evaluation.reports_dir": "examples/reference-agent/reports",
        "evaluation.citations.manifest": "examples/reference-agent/handbook.yaml",
    },
    # Phase B's copies: the same suite, and either today's manifest or the one from before a790d77.
    **{
        f"examples/reference-agent/phase-b/{name}": {
            "evaluation.dataset_dir": "examples/reference-agent/suites",
            "evaluation.reports_dir": "examples/reference-agent/phase-b/reports",
            "evaluation.citations.manifest": f"examples/reference-agent/{manifest}",
        }
        for name, manifest in (
            ("config-first.yaml", "phase-b/handbook-first.yaml"),
            ("config-first-status.yaml", "phase-b/handbook-first.yaml"),
            ("config-status.yaml", "handbook.yaml"),
        )
    },
}
#: Committed configs that are not in NAMED, each with the reason.
EXCLUDED = {
    "config/askback.example.yaml": (
        "a template: its paths are for the project it is copied into, and name nothing here"
    ),
    "examples/socketio-agent/config.yaml": "it sets no path, so there is no value to check",
    "examples/validation/TEMPLATE/config.yaml": (
        "a template: its paths are for the folder it is copied to, and it named no file at d596bd0"
    ),
    "examples/validation/dify/init-scan/guessed.yaml": (
        "a record of what `askback init` wrote here; the suites it names were never committed"
    ),
    "examples/validation/dify/init-scan/run2-guessed.yaml": (
        "a record of what `askback init` wrote here; the suites it names were never committed"
    ),
    "examples/validation/proof-1218b/open-webui-init.yaml": (
        "a record of what `askback init` wrote; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1218b/open-webui-config.yaml": (
        "a record: open-webui-init.yaml with three keys declared by hand, run with the bundled smoke "
        "suite; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1218b/privategpt-init.yaml": (
        "a record of what `askback init` wrote; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1218b/privategpt-config.yaml": (
        "a record: privategpt-init.yaml with three keys declared by hand, run with the bundled smoke "
        "suite; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219/open-webui-init.yaml": (
        "a record of what `askback init` wrote; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219/open-webui-config.yaml": (
        "a record: open-webui-init.yaml with two keys declared by hand, run with the bundled smoke "
        "suite; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219/privategpt-init.yaml": (
        "a record of what `askback init` wrote; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219/privategpt-config.yaml": (
        "a record: privategpt-init.yaml with two keys declared by hand, run with the bundled smoke "
        "suite; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219b/anythingllm-init.yaml": (
        "a record of what `askback init` wrote; the suites folder it names was never committed"
    ),
    "examples/validation/proof-1219b/anythingllm-config.yaml": (
        "a record: anythingllm-init.yaml with two keys declared by hand, run with the bundled smoke "
        "suite; the suites folder it names was never committed"
    ),
    "examples/validation/text-reading/hr/config.yaml": (
        "a partial overlay on examples/hr/config.yaml, laid over it by reproduce.py there; it is "
        "not runnable alone and sets no path"
    ),
}
#: Existence not checked: some report folders are committed evidence, others are written by a run.
#: The path itself is still checked.
OUTPUTS = ("reports_dir", "cache_path")


def _value(data: dict[str, Any], dotted: str) -> str:
    node: Any = data
    for key in dotted.split("."):
        node = node[key]
    assert isinstance(node, str)
    return node


@pytest.mark.parametrize("name", sorted(NAMED))
def test_a_committed_config_names_the_files_it_always_did(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("ASKBACK_CORPUS_PATH", raising=False)
    config = AppConfig.load(REPO / name)
    for dotted, expected in NAMED[name].items():
        found = resolve_path(_value(config.raw, dotted), config.base).resolve()
        assert found == REPO / expected, dotted
        assert dotted.endswith(OUTPUTS) or found.exists(), f"{dotted}: {found} does not exist"


def test_a_key_named_base_in_the_file_does_not_move_it(tmp_path: Path) -> None:
    path = tmp_path / "app.yaml"
    path.write_text("evaluation: {}\n", encoding="utf-8")
    plain = AppConfig.load(path).base
    path.write_text("base: /somewhere/else\nevaluation: {}\n", encoding="utf-8")
    assert AppConfig.load(path).base == plain


def test_the_folder_can_be_given_for_a_config_that_is_in_no_file(tmp_path: Path) -> None:
    config = AppConfig.from_mapping({"evaluation": {"dataset_dir": "suites"}}, base=tmp_path)
    assert resolve_path(config.evaluation["dataset_dir"], config.base) == tmp_path / "suites"


def test_an_absolute_path_has_no_base(tmp_path: Path) -> None:
    assert resolve_path(tmp_path / "x", Path("/elsewhere")) == tmp_path / "x"


def test_every_yaml_in_examples_or_config_with_an_agent_or_evaluation_key_is_listed_or_excluded() -> None:
    names = subprocess.run(
        ["git", "ls-files", *(f"{d}/*.{e}" for d in ("examples", "config") for e in ("yaml", "yml"))],
        cwd=REPO, capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    loaded = {n: yaml.safe_load((REPO / n).read_text(encoding="utf-8")) for n in names}
    configs = {n for n, d in loaded.items() if isinstance(d, dict) and {"agent", "evaluation"} & set(d)}
    assert configs == {*NAMED, *EXCLUDED}


@pytest.mark.parametrize("build", [EvaluationEngine.from_config, build_judge])
def test_from_config_and_build_judge_require_a_folder(build: Any) -> None:
    with pytest.raises(TypeError, match="base"):
        build({})
