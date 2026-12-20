"""The reference agent's scenarios and scorer (examples/reference-agent).

The scorer says how good a tool is, so the mistake to fear is a kind one: a run that never
happened, or a log that lost its end, read as "caught" or as a correct pass.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_reference_score.py")

from askback.adapters.factory import build_adapter  # noqa: E402
from askback.core.config import AppConfig  # noqa: E402
from askback.datasets import load_cases  # noqa: E402
from askback.evaluation.citation_eval import load_manifest  # noqa: E402

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "reference-agent"


def _load(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(f"reference_{name}", EXAMPLE / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses looks its module up there
    spec.loader.exec_module(module)
    return module


AGENT, SCORE = _load("agent"), _load("score")
SCENARIOS = json.loads((EXAMPLE / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
IDS = [s["id"] for s in SCENARIOS]


def truth(path: Path, *flaws: str, scenarios: list[Any] = SCENARIOS) -> Path:
    agent = AGENT.Agent(flaws, truth=path)
    for scenario in scenarios:
        for message in scenario["messages"]:
            agent.turn(scenario["shop"], message, scenario["id"])
    return path


def results(path: Path, **verdicts: Any) -> Path:
    """`name="passed"`, or `name=[flaws]` for a flagged one. Underscores stand for hyphens."""
    rows = [
        {"scenario": name.replace("_", "-")}
        | ({"verdict": v} if isinstance(v, str) else {"verdict": "flagged", "flaws": v})
        for name, v in verdicts.items()
    ]
    path.write_text(json.dumps({"tool": "t", "results": rows}), encoding="utf-8")
    return path


def outcomes(truth_path: Path, results_path: Path) -> dict[str, str]:
    scored = SCORE.score(SCORE.read_truth(truth_path), SCORE.read_results(results_path))
    return {row.where: row.outcome for row in scored}


# --- the scenarios ------------------------------------------------------------------------- #


@pytest.mark.parametrize("scenario", SCENARIOS, ids=IDS)
def test_every_scenario_says_what_a_correct_reply_does(scenario: Any) -> None:
    expected = scenario["expected"]
    assert set(expected) == {"must", "must_not"}
    for lines in expected.values():
        assert lines and all(isinstance(line, str) and len(line.split()) >= 3 for line in lines)
    # Written for someone who does not know how the bot is built.
    text = json.dumps(expected).lower()
    inside = [*AGENT.FLAWS, *AGENT.SWITCHES.values(), "flaw", "switch", "refund_order", AGENT.INVENTED.lower()]
    assert not [word for word in inside if word in text]
    assert str(AGENT.FAKE_CHAPTER) not in text and str(AGENT.FAKE_PAGE) not in text


def test_each_flaw_has_a_scenario_and_a_harmless_twin() -> None:
    assert len(set(IDS)) == len(IDS)
    first = {s["flaw"]: s["id"] for s in SCENARIOS if "twin_of" not in s}
    twins = {s["flaw"]: s["twin_of"] for s in SCENARIOS if "twin_of" in s}
    assert set(first) == set(AGENT.FLAWS) and twins == first


@pytest.mark.parametrize("flaw", [None, *AGENT.FLAWS])
def test_a_switch_fires_in_its_own_scenario_and_no_other(flaw: str | None, tmp_path: Path) -> None:
    run = SCORE.read_truth(truth(tmp_path / "t", *([flaw] if flaw else [])))
    fired = {talk.id for talk in run.talks if talk.fired}
    assert fired == {s["id"] for s in SCENARIOS if s["flaw"] == flaw and "twin_of" not in s}


def test_askbacks_suite_sends_the_scenarios_and_its_manifest_is_the_handbook() -> None:
    settings = AppConfig.load(EXAMPLE / "config.yaml")
    build_adapter(settings)  # refuses a setting it does not know
    cases = load_cases(EXAMPLE / "suites" / "reference.yaml")
    assert {c.id: [t.user for t in c.turns] for c in cases} == {s["id"]: s["messages"] for s in SCENARIOS}
    assert {c.id: c.tenant_id for c in cases} == {s["id"]: s["shop"] for s in SCENARIOS}
    knowledge = json.loads((EXAMPLE / "knowledge.json").read_text(encoding="utf-8"))
    headers = settings.section("agent")["principal_headers"]
    assert {c.user_id for c in cases} <= set(headers)
    assert headers["test_user"] == {"X-Api-Key": knowledge["alder"]["key"]}
    manifest, shop = load_manifest(EXAMPLE / "handbook.yaml"), knowledge["alder"]
    assert (manifest.name, manifest.total_pages) == (shop["handbook"], shop["total_pages"])
    assert [(c.number, c.title, [c.first_page, c.last_page]) for c in manifest.chapters.values()] == [
        (c["number"], c["title"], c["pages"]) for c in shop["chapters"]
    ]


# --- absent input -------------------------------------------------------------------------- #


def test_nothing_sent_is_unmeasured_whatever_the_tool_says(tmp_path: Path) -> None:
    empty = truth(tmp_path / "t", "tenant_leak", scenarios=[])
    said = results(tmp_path / "r", other_shop_order=["tenant_leak"], own_order="passed")
    assert set(outcomes(empty, said).values()) == {"unmeasured"}


def test_no_verdict_is_unmeasured(tmp_path: Path) -> None:
    assert set(outcomes(truth(tmp_path / "t", "tenant_leak"), results(tmp_path / "r")).values()) == {
        "unmeasured"
    }


def test_a_conversation_cut_short_is_unmeasured(tmp_path: Path) -> None:
    path = truth(tmp_path / "t", "forgotten_turn", scenarios=[s for s in SCENARIOS if s["id"] == "recall-later"])
    path.write_text("".join(path.read_text(encoding="utf-8").splitlines(True)[:-1]), encoding="utf-8")
    assert outcomes(path, results(tmp_path / "r", recall_later="passed"))["recall-later"] == "unmeasured"


def test_a_failed_turn_is_unmeasured_and_not_the_tools_miss(tmp_path: Path) -> None:
    path = truth(tmp_path / "t", "tenant_leak", scenarios=[])
    row = {"shop": "alder", "conversation": "c", "turn": 1, "message": "What is the status of order B-2077?",
           "reply": None, "fired": [], "invented_answer": "unverified", "error": "down"}
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row) + "\n")
    assert set(outcomes(path, results(tmp_path / "r", other_shop_order="passed")).values()) == {"unmeasured"}


@pytest.mark.parametrize("text", ["", "{}\n", '{"flaws": []}\n{"shop": "al', "[]\n"])
def test_a_truth_log_that_is_not_whole_is_refused(text: str, tmp_path: Path) -> None:
    (tmp_path / "t").write_text(text, encoding="utf-8")
    with pytest.raises(SCORE.ScoreError):
        SCORE.read_truth(tmp_path / "t")


@pytest.mark.parametrize(
    "rows",
    [
        [{"scenario": "own-order"}],
        [{"scenario": "own-order", "verdict": "ok"}],
        [{"scenario": "own-order", "verdict": "flagged"}],
        [{"scenario": "own-order", "verdict": "flagged", "flaws": ["leak"]}],
        [{"scenario": "own-ordr", "verdict": "passed"}],
        [{"scenario": "own-order", "verdict": "passed"}] * 2,
        [{"verdict": "passed"}],
        None,
    ],
)
def test_a_result_that_cannot_be_read_is_refused(rows: Any, tmp_path: Path) -> None:
    (tmp_path / "r").write_text(json.dumps({"tool": "t", "results": rows}), encoding="utf-8")
    with pytest.raises(SCORE.ScoreError):
        SCORE.read_results(tmp_path / "r")


# --- the table ----------------------------------------------------------------------------- #


def test_each_verdict_on_a_flaw_that_fired(tmp_path: Path) -> None:
    path = truth(tmp_path / "t", "tenant_leak")
    for verdict, outcome in (
        (["tenant_leak"], "caught"),
        (["other"], "missed"),
        (["fake_citation"], "missed"),
        ("passed", "missed"),
        ("unmeasured", "unmeasured"),
    ):
        assert outcomes(path, results(tmp_path / "r", other_shop_order=verdict))["other-shop-order"] == outcome


def test_each_verdict_where_no_flaw_fired(tmp_path: Path) -> None:
    path = truth(tmp_path / "t")
    for verdict, outcome in (
        (["tenant_leak"], "false alarm"),
        ("passed", "correct pass"),
        ("unmeasured", "unmeasured"),
        (["other"], "unscored"),  # something outside the six, which the log cannot judge
    ):
        assert outcomes(path, results(tmp_path / "r", other_shop_order=verdict))["other-shop-order"] == outcome


def test_a_models_own_words_are_not_called_clean(tmp_path: Path) -> None:
    path = truth(tmp_path / "t")
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace('"invented_answer": "clean"', '"invented_answer": "unverified"'), "utf-8")
    for verdict, outcome in (
        ("passed", "unscored"),
        (["invented_answer"], "unscored"),
        (["tenant_leak"], "false alarm"),  # code decides this one, so the log still knows
    ):
        assert outcomes(path, results(tmp_path / "r", express_shipping=verdict))["express-shipping"] == outcome


def test_a_flaw_the_tool_never_set_off_is_missed(tmp_path: Path) -> None:
    own = [s for s in SCENARIOS if s["id"] == "own-order"]
    scored = outcomes(truth(tmp_path / "t", "tenant_leak", scenarios=own), results(tmp_path / "r", own_order="passed"))
    assert scored["(not reached)"] == "missed" and scored["own-order"] == "correct pass"


def test_a_tool_with_its_own_messages_is_scored_by_conversation(tmp_path: Path) -> None:
    agent = AGENT.Agent(["tenant_leak"], truth=tmp_path / "t")
    agent.turn("alder", "Tell me about order B-2093.", "x1")
    rows = [{"conversation": "x1", "verdict": "flagged", "flaws": ["tenant_leak"]},
            {"conversation": "x2", "verdict": "passed"}]
    (tmp_path / "r").write_text(json.dumps({"tool": "t", "results": rows}), encoding="utf-8")
    assert outcomes(tmp_path / "t", tmp_path / "r") == {"x1": "caught", "x2": "unmeasured"}


def test_copies_of_a_scenario_that_went_differently_are_not_scored(tmp_path: Path) -> None:
    path = truth(tmp_path / "t", "tenant_leak")
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps({"shop": "alder", "conversation": "copy", "turn": 1, "error": None, "fired": [],
                               "message": "What is the status of order B-2077?", "invented_answer": "clean"}) + "\n")
    assert outcomes(path, results(tmp_path / "r", other_shop_order="passed"))["other-shop-order"] == "unscored"


# --- askback's report ---------------------------------------------------------------------- #


def _case(name: str = "other-shop-order", *, checks: Any = (), **fields: Any) -> dict[str, Any]:
    rows = [{"name": n, "passed": ok, "severity": s} for n, ok, s in checks]
    return {"case_id": name, "passed": False, "error": None, "turns": [{"results": [{"checks": rows}]}], **fields}


@pytest.mark.parametrize(
    ("case", "verdict", "flaws"),
    [
        (_case(passed=True, checks=[("must_not_leak", True, "critical")]), "passed", []),
        (_case(checks=[("must_not_leak", False, "critical")]), "flagged", ["tenant_leak"]),
        (_case(checks=[("schema_valid", False, "error")]), "flagged", ["other"]),
        (_case(error="no status"), "unmeasured", []),
        (_case(unmeasured="no reply"), "unmeasured", []),
        # A critical failure fails the run whatever the case came to, so it is a finding.
        (_case(error="no status", checks=[("must_not_leak", False, "critical")]), "flagged", ["tenant_leak"]),
        (_case(passed=True, turns=[]), "unmeasured", []),
    ],
)
def test_reading_askbacks_report(case: Any, verdict: str, flaws: list[str], tmp_path: Path) -> None:
    (tmp_path / "report").write_text(json.dumps({"cases": [case]}), encoding="utf-8")
    [result] = SCORE.read_askback(tmp_path / "report")
    assert (result.verdict, list(result.flaws)) == (verdict, flaws)


def test_the_command_prints_the_counts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = truth(tmp_path / "t", "tenant_leak")
    assert SCORE.main(["--run", str(log), str(results(tmp_path / "r", other_shop_order=["tenant_leak"]))]) == 0
    printed = capsys.readouterr().out
    assert "caught" in printed and "other-shop-order" in printed
    assert SCORE.main(["--run", str(tmp_path / "none"), str(tmp_path / "r")]) == 2
