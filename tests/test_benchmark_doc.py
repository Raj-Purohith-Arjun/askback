"""docs/benchmark.md says what the raw output of the Phase B runs says, and its links open."""

from __future__ import annotations

import collections
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "benchmark.md"
spec = importlib.util.spec_from_file_location("score_phase_b", ROOT / "scripts" / "score_phase_b.py")
assert spec is not None and spec.loader is not None
score = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = score
spec.loader.exec_module(score)


def _rows() -> dict[str, list[str]]:
    """The scoreboard: first cell of each row to its six pair cells."""
    board = PAGE.read_text(encoding="utf-8").split("## Scoreboard")[1].split("\n## ")[0]
    cells = [[c.strip() for c in line.strip("|").split("|")] for line in board.splitlines() if line.startswith("|")]
    return {row[0].strip("*"): row[1:] for row in cells[2:]}


def test_the_scoreboard_is_what_the_raw_output_scores_to() -> None:
    cells = score.score_all()
    rows = _rows()
    for column, pair in enumerate(score.PAIRS):
        want: dict[str, list[str]] = collections.defaultdict(list)
        for mode in score.MODES:
            mine = [c for c in cells if (c["pair"], c["mode"]) == (pair, mode)]
            n = collections.Counter(c["label"] for c in mine)
            unflagged = [c for c in mine if not c["flagged"]]
            measured = n["unmeasured"] + n["not reached"] < len(mine)
            shown = {
                "Flaws caught, of 6": n["caught"],
                "False alarms, of 84": n["false alarm"],
                "False alarms on the clean server, of 12": sum(
                    c["label"] == "false alarm" and c["server"] == "clean" for c in mine
                ),
                "Flaws missed": n["missed"],
            }
            for name, value in shown.items():
                want[name].append(str(value) if measured else "not measured")
            for name, label in (
                ("Unscored", "unscored"),
                ("Unmeasured", "unmeasured"),
                ("Not reached", "not reached"),
                ("Correct passes", "correct pass"),
            ):
                want[name].append(str(n[label]))
            never = sum(bool(c["never_measured"]) for c in unflagged)
            want["Unflagged with a check reported not run, or no result"].append(f"{never} of {len(unflagged)}")
        assert set(want) == set(rows)
        for name, (a, b) in want.items():
            assert rows[name][column] == f"{a} / {b}" if a != b else rows[name][column] in (a, f"{a} / {b}"), (
                pair,
                name,
            )


def test_every_link_opens_and_every_run_is_linked() -> None:
    links = re.findall(r"\]\(([^)#]+)", PAGE.read_text(encoding="utf-8"))
    targets = {(PAGE.parent / link).resolve() for link in links}
    assert all(t.exists() for t in targets), [t for t in targets if not t.exists()]
    runs = {p.parent for p in score.RAW.glob("*/*/*/requests.log")}
    assert len(runs) == 84 and runs <= targets
    configs = [*score.REF.glob("other-tools/*/*"), *score.REF.glob("phase-b/*.yaml"), score.REF / "config.yaml"]
    assert set(configs) <= targets, set(configs) - targets


def test_the_comparison_page_states_the_same_result() -> None:
    """comparison.md repeats two of the scoreboard's rows, so it must not drift from them."""
    page = (ROOT / "docs" / "comparison.md").read_text(encoding="utf-8")
    assert "(benchmark.md)" in page
    rows = _rows()
    for name in ("Flaws caught, of 6", "False alarms, of 84"):
        # The four askback and Promptfoo columns. DeepEval was not measured.
        assert f"| {name} | {' | '.join(rows[name][:4])} |" in page
