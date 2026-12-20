"""`scripts/measure_exit_moves.py`: the size of its tables and what it counts. The runs are not made here."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "measure_exit_moves.py"
sys.path.insert(0, str(SCRIPT.parent))
_spec = importlib.util.spec_from_file_location("measure_exit_moves", SCRIPT)
assert _spec is not None and _spec.loader is not None
moves = importlib.util.module_from_spec(_spec)
sys.modules["measure_exit_moves"] = moves
_spec.loader.exec_module(moves)
sys.path.remove(str(SCRIPT.parent))


def test_the_tables_have_the_sizes_the_changelog_gives() -> None:
    sizes = {table: len(list(jobs())) for table, jobs in moves.JOBS.items()}
    assert (sizes["own"], sizes["smoke"], sizes["scan"]) == (882, 93, 62)


def test_a_run_with_no_report_is_not_counted_as_unmoved(tmp_path: Path) -> None:
    done = subprocess.CompletedProcess(["askback"], 3, "", "config error")
    with pytest.raises(moves.CannotMeasure, match="0 reports written"):
        moves.read_report(tmp_path, done)
    (tmp_path / "r.json").write_text('{"cases": []}')
    with pytest.raises(moves.CannotMeasure, match="no case"):
        moves.read_report(tmp_path, done)


def test_render_counts_moved_exits_and_names_the_moved_case() -> None:
    jobs = [job for job in moves.JOBS["own"]() if job.spec == "require" and job.expect == "lists"]
    still = moves.Result(0, {"asked": "pass"})
    held = moves.Result(3, {"asked": "unmeasured"})
    rows = [
        moves.Row(job, still, held if moves.asks_about_a_listed_word(job) and not job.more else still)
        for job in jobs
    ]
    text = moves.render("aaa", "bbb", rows)
    assert Counter(row.moved for row in rows) == {True: 6, False: 12}
    assert "| own | 18 | 6 | 0->3: 6 |" in text
    assert "a word the case lists, 1 case(s): 6 of 6 moved" in text
    assert "no word the case lists, 1 case(s): 0 of 3 moved" in text
    assert "asked pass->unmeasured" in text


def test_the_floors_table_sets_a_floor_and_no_other_table_does() -> None:
    jobs = {table: list(made()) for table, made in moves.JOBS.items()}
    assert len(jobs["floors"]) == 49 and all(job.floor for job in jobs["floors"])
    assert not any(job.floor for table in jobs if table != "floors" for job in jobs[table])
