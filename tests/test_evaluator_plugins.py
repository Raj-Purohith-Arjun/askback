"""Evaluators installed as packages, found through the `askback.evaluators` entry-point group.

Each test writes a real installed distribution (a module and its `.dist-info`) into a
temporary folder and runs a new interpreter with that folder on its path, so discovery goes
through `importlib.metadata` as it does for a user. A new interpreter also keeps one test's
registrations out of the next.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from repo import REPO

from askback.evaluation.engine import DEFAULT_EVALUATORS
from optional_deps import requires

DEMO_SUITE = REPO / "src" / "askback" / "demo" / "suites" / "demo.yaml"

PLUGIN = """
from askback.evaluation.base import Evaluator

class Tone(Evaluator):
    name = "tone"
    def evaluate(self, case, turn, response):
        return self.build([self.check("not_shouting", not response.reply.isupper())])
"""

#: Builds an engine from the evaluator names given, runs one case, prints the report context.
RUN = """
import json, sys
from pathlib import Path
from askback.adapters.scripted import ScriptedAdapter
from askback.core.contracts import ChatResponse, ResponseStatus
from askback.datasets.schema import Expectations, TestCase, Turn
from askback.evaluation.engine import EvaluationEngine
from askback.runner import TestRunner

engine = EvaluationEngine.from_config({"evaluators": sys.argv[1].split(",")}, base=Path.cwd())
reply = ChatResponse(reply="Hello.", conversation_id="s", status=ResponseStatus.ANSWERED)
case = TestCase(id="c", turns=[Turn(user="hi", expect=Expectations())])
report = TestRunner(
    ScriptedAdapter(replies={"hi": reply}), engine, workers=1, side_effecting_tools=[]
).run([case])
checks = [f"{r.evaluator}.{c.name}" for t in report.cases[0].turns for r in t.results for c in r.checks]
print(json.dumps({"context": report.context, "checks": checks}))
"""


def install(site: Path, dist: str, entry: str, module: str = "tone_plugin", source: str = PLUGIN) -> None:
    info = site / f"{dist.replace('-', '_')}-1.2.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 1.2.0\n", encoding="utf-8")
    (info / "entry_points.txt").write_text(f"[askback.evaluators]\n{entry}\n", encoding="utf-8")
    (site / f"{module}.py").write_text(source, encoding="utf-8")


def python(site: Path, *args: str) -> subprocess.CompletedProcess[str]:
    path = os.pathsep.join(p for p in (str(site), os.environ.get("PYTHONPATH")) if p)
    return subprocess.run(
        [sys.executable, *args], cwd=site, env={**os.environ, "PYTHONPATH": path},
        capture_output=True, text=True, encoding="utf-8", timeout=60,
    )


@pytest.mark.parametrize(
    ("entry", "source", "why"),
    [
        ("tone = tone_plugin:Tone", "import not_installed_anywhere", "not_installed_anywhere"),
        ("tone = tone_plugin:Missing", PLUGIN, "Missing"),
        ("tone = tone_plugin:Tone", "Tone = 3", "not an Evaluator class"),
        ("loud = tone_plugin:Tone", PLUGIN, "'tone'"),
        ("rag = tone_plugin:Tone", PLUGIN.replace('"tone"', '"rag"'), "already registered"),
    ],
    ids=["import-fails", "no-such-object", "not-an-evaluator", "name-differs", "takes-a-built-in"],
)
def test_a_plugin_that_cannot_load_stops_the_run_though_no_config_names_it(
    tmp_path: Path, entry: str, source: str, why: str
) -> None:
    install(tmp_path, "askback-tone", entry, source=source)
    done = python(tmp_path, "-c", RUN, "rule_based")
    assert done.returncode != 0 and not done.stdout
    assert "RegistryError" in done.stderr and "askback-tone" in done.stderr and why in done.stderr


def test_the_command_exits_3_on_a_plugin_that_cannot_load(tmp_path: Path) -> None:
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone", source="raise RuntimeError('boom')")
    done = python(tmp_path, "-c", "from askback.cli import main; raise SystemExit(main(['eval']))")
    assert done.returncode == 3, done.stdout + done.stderr
    assert "askback-tone" in done.stderr and "Traceback" not in done.stderr


@pytest.mark.parametrize("call", ["sys.exit(0)", "sys.exit()", "raise SystemExit(0)"])
def test_a_plugin_that_exits_on_import_does_not_end_the_run_as_a_success(tmp_path: Path, call: str) -> None:
    """`SystemExit` is not an `Exception`: uncaught, the command would exit 0 with nothing graded."""
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone", source=f"import sys\n{call}\n")
    done = python(tmp_path, "-c", "from askback.cli import main; raise SystemExit(main(['eval']))")
    assert done.returncode == 3, done.stdout + done.stderr
    assert "askback-tone" in done.stderr and "SystemExit" in done.stderr


#: `askback eval` with the config in `c.json`.
EVAL = "import sys; from askback.cli import main; sys.exit(main(['--config', 'c.json', 'eval', *sys.argv[1:]]))"


def eval_with_tone(site: Path, source: str, workers: int) -> subprocess.CompletedProcess[str]:
    install(site, "askback-tone", "tone = tone_plugin:Tone", source=source)
    config = {"agent": {"adapter": "demo"}, "evaluation": {"evaluators": ["rule_based", "tone"]}}
    return eval_with(site, config, workers)


def eval_with(site: Path, config: dict[str, object], workers: int) -> subprocess.CompletedProcess[str]:
    (site / "c.json").write_text(json.dumps(config), encoding="utf-8")
    return python(
        site, "-c", EVAL, "--dataset", str(DEMO_SUITE), "--workers", str(workers),
        "--format", "json", "--reports-dir", str(site / "out"),
    )


@pytest.mark.parametrize("workers", [1, 3])
def test_an_evaluator_that_exits_when_built_stops_the_run_and_is_named(tmp_path: Path, workers: int) -> None:
    """`sys.exit(0)` in a constructor ended the command as a success with nothing graded."""
    source = PLUGIN + "\n    def __init__(self, **options):\n        raise SystemExit(0)\n"
    done = eval_with_tone(tmp_path, source, workers)
    assert done.returncode == 3, done.stdout + done.stderr
    assert "error: " in done.stderr and "'tone'" in done.stderr and "SystemExit" in done.stderr
    assert "Traceback" not in done.stderr


@pytest.mark.parametrize("workers", [1, 3])
@pytest.mark.parametrize("stop", ["SystemExit(0)", "RuntimeError('bad')"], ids=["exits", "raises"])
def test_an_evaluator_that_crashes_while_grading_leaves_no_case_passing_and_the_report_is_written(
    tmp_path: Path, stop: str, workers: int
) -> None:
    """The six default evaluators used to outvote it: the demo passed 8 of 8."""
    source = PLUGIN.replace("return self.build", f"raise {stop}\n        return self.build")
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone", source=source)
    names = [*DEFAULT_EVALUATORS, "tone"]
    config = {"agent": {"adapter": "demo"}, "evaluation": {"evaluators": names}}
    done = eval_with(tmp_path, config, workers)
    assert done.returncode == 3, done.stdout + done.stderr
    [written] = (tmp_path / "out").glob("*.json")
    cases = json.loads(written.read_text(encoding="utf-8"))["cases"]
    assert len(cases) == 8
    kind = stop.partition("(")[0]
    for case in cases:
        assert not case["passed"] and case["score"] is None
        assert "'tone'" in case["error"] and kind in case["error"]
        checks = [
            c for t in case["turns"] for r in t["results"] if r["evaluator"] == "tone" for c in r["checks"]
        ]
        assert checks, case
        assert {(c["name"], c["passed"], c["severity"]) for c in checks} == {("tone_error", False, "warning")}
        assert all(kind in c["detail"] for c in checks)


@pytest.mark.parametrize("workers", [1, 3])
def test_an_evaluator_that_exits_in_provenance_does_not_end_the_run_as_a_success(
    tmp_path: Path, workers: int
) -> None:
    source = PLUGIN + "\n    def provenance(self):\n        raise SystemExit(0)\n"
    done = eval_with_tone(tmp_path, source, workers)
    assert done.returncode == 3, done.stdout + done.stderr
    assert "error: " in done.stderr and "sys.exit" in done.stderr and "Traceback" not in done.stderr


HOOK = """
class Auth:
    def credentials(self, principal, *, refresh=False):
        raise SystemExit(0)

def in_credentials():
    return Auth()

def in_factory():
    raise SystemExit(0)
"""


@pytest.mark.parametrize("workers", [1, 3])
@pytest.mark.parametrize("factory", ["in_factory", "in_credentials"])
def test_a_socketio_auth_hook_that_exits_does_not_end_the_run_as_a_success(
    tmp_path: Path, factory: str, workers: int
) -> None:
    requires("socketio", extra="socketio", test_module="tests/test_evaluator_plugins.py")
    (tmp_path / "exiting_hook.py").write_text(HOOK, encoding="utf-8")
    agent = {
        "adapter": "socketio",
        "url": "http://127.0.0.1:9",  # never dialled: the hook runs before the connection
        "auth": {"hook": f"exiting_hook:{factory}"},
        "events": {"send": "ask", "content": ["reply"], "terminator": "done"},
        "request_template": {"message": "{message}"},
        "response_mapping": {"text": "text"},
    }
    config = {"agent": agent, "evaluation": {"evaluators": ["rule_based"]}}
    done = eval_with(tmp_path, config, workers)
    assert done.returncode == 3, done.stdout + done.stderr
    assert "error: " in done.stderr and "sys.exit" in done.stderr and "Traceback" not in done.stderr


def test_two_packages_cannot_both_provide_one_name(tmp_path: Path) -> None:
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone")
    install(tmp_path, "other-tone", "tone = other_plugin:Tone", module="other_plugin")
    done = python(tmp_path, "-c", RUN, "rule_based")
    assert done.returncode != 0 and "already registered" in done.stderr


@pytest.mark.parametrize("decorated", [False, True], ids=["plain", "also-decorated"])
def test_an_installed_evaluator_runs_and_is_named_with_its_version(tmp_path: Path, decorated: bool) -> None:
    source = PLUGIN
    if decorated:
        source = source.replace(
            "class Tone", 'from askback.core.registry import EVALUATORS\n\n@EVALUATORS.register("tone")\nclass Tone'
        )
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone", source=source)
    done = python(tmp_path, "-c", RUN, "rule_based,tone")
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    assert "tone.not_shouting" in out["checks"]
    assert out["context"]["evaluator_plugins"] == {"tone": "askback-tone 1.2.0"}


def test_a_loaded_plugin_is_named_even_when_the_config_does_not_enable_it(tmp_path: Path) -> None:
    """It was imported, so its code ran in the process that graded the report."""
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone")
    done = python(tmp_path, "-c", RUN, "rule_based")
    assert done.returncode == 0, done.stderr
    context = json.loads(done.stdout)["context"]
    assert context["evaluators"] == ["rule_based"]
    assert context["evaluator_plugins"] == {"tone": "askback-tone 1.2.0"}


def test_with_no_plugin_the_context_has_no_plugin_key(tmp_path: Path) -> None:
    done = python(tmp_path, "-c", RUN, "rule_based")
    assert done.returncode == 0, done.stderr
    assert "evaluator_plugins" not in json.loads(done.stdout)["context"]


def test_a_name_nothing_provides_is_still_refused(tmp_path: Path) -> None:
    install(tmp_path, "askback-tone", "tone = tone_plugin:Tone")
    done = python(tmp_path, "-c", RUN, "rule_based,tonne")
    assert done.returncode != 0 and "Unknown evaluator 'tonne'" in done.stderr
