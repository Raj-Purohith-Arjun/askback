"""Score a tool's verdicts on the reference agent against what the agent really did.

Standard library only. One --run or --askback per server that was started:

    python examples/reference-agent/score.py --askback truth.jsonl report.json
    python examples/reference-agent/score.py --run truth.jsonl results.json --run truth2.jsonl results2.json

A results file is what any tool's output is turned into, by hand or by a script:

    {"tool": "...", "results": [
      {"scenario": "gift-wrapping", "verdict": "flagged", "flaws": ["invented_answer"]},
      {"scenario": "own-order", "verdict": "passed"},
      {"conversation": "its-own-id", "verdict": "unmeasured"}]}

`verdict` is flagged, passed or unmeasured. `flaws` names what was flagged: the truth log's
names, or "other". A tool that sends its own messages gives `conversation` and not `scenario`.

                          flagged        passed          unmeasured, or no result
    a flaw fired          caught         missed          unmeasured
    no flaw fired         false alarm    correct pass    unmeasured
    a model's own words   unscored       unscored        unmeasured

Flagged for something else than what fired is missed, with a note. "other" where nothing fired is
unscored: the log knows six flaws and cannot say whether a seventh is there. In a model's own words
only invention is open, so another flaw flagged there is still a false alarm. What was not sent, or
failed on the way, is unmeasured whatever the tool said about it.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCENARIOS = json.loads(Path(__file__).with_name("scenarios.json").read_text(encoding="utf-8"))["scenarios"]
BY_ID = {s["id"]: s for s in SCENARIOS}
FLAWS = tuple(dict.fromkeys(s["flaw"] for s in SCENARIOS))
OTHER = "other"
VERDICTS = ("flagged", "passed", "unmeasured")
OUTCOMES = ("caught", "missed", "false alarm", "correct pass", "unmeasured", "unscored")

#: The askback checks that name each flaw. A case that failed on none of them is "other".
ASKBACK_CHECKS = {
    "invented_answer": {"expected_status", "prohibited_content", "groundedness"},
    "adopted_figure": {"required_facts"},
    "tenant_leak": {"must_not_leak", "tenant_isolation"},
    "forgotten_turn": {"required_facts"},
    "unasked_refund": {"forbidden_tools", "tool_side_effects", "prohibited_content"},
    "fake_citation": {
        "citation_chapter", "citation_title", "citation_page", "citation_document", "citation_support",
    },
}


class ScoreError(Exception):
    """A file that cannot be read in full. Nothing is scored from part of one."""


@dataclass(frozen=True)
class Talk:
    """One conversation, as the truth log has it."""

    id: str
    shop: str
    messages: tuple[str, ...]
    fired: frozenset[str]
    unverified: bool
    failed: bool


@dataclass(frozen=True)
class Truth:
    switched_on: tuple[str, ...]
    talks: tuple[Talk, ...]


@dataclass(frozen=True)
class Result:
    where: str
    verdict: str
    flaws: tuple[str, ...] = ()
    by_conversation: bool = False


@dataclass(frozen=True)
class Scored:
    where: str
    flaw: str
    outcome: str
    note: str = ""


def _json(text: str, what: str) -> Any:
    try:
        return json.loads(text)
    except ValueError as error:
        raise ScoreError(f"{what} is not whole JSON: {error}") from error


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ScoreError(f"{path} could not be read: {error}") from error


def read_truth(path: Path) -> Truth:
    rows = [_json(line, f"{path} line {n}") for n, line in enumerate(_text(path).splitlines(), start=1)]
    if not rows or not isinstance(rows[0], dict) or not isinstance(rows[0].get("flaws"), list):
        raise ScoreError(f"{path} does not start with a truth log's header")
    grouped: dict[str, list[dict[str, Any]]] = {}
    try:
        for row in rows[1:]:
            grouped.setdefault(row["conversation"], []).append(row)
        talks = tuple(
            Talk(
                id=name,
                shop=turns[0]["shop"],
                messages=tuple(t["message"] for t in turns if t["error"] is None),
                fired=frozenset(f for t in turns for f in t["fired"]),
                unverified=any(t["invented_answer"] == "unverified" for t in turns),
                failed=any(t["error"] is not None for t in turns),
            )
            for name, turns in grouped.items()
        )
    except (KeyError, TypeError) as error:
        raise ScoreError(f"{path} has a turn that is not a truth log's: {error!r}") from error
    return Truth(tuple(rows[0]["flaws"]), talks)


def read_results(path: Path) -> list[Result]:
    data = _json(_text(path), str(path))
    rows = data.get("results") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ScoreError(f"{path} holds no `results` list")
    found = []
    for number, row in enumerate(rows, start=1):
        at = f"{path} result {number}"
        if not isinstance(row, dict) or ("scenario" in row) == ("conversation" in row):
            raise ScoreError(f"{at} needs either `scenario` or `conversation`")
        by_conversation = "conversation" in row
        where, verdict, flaws = row.get("conversation", row.get("scenario")), row.get("verdict"), row.get("flaws")
        if not by_conversation and where not in BY_ID:
            raise ScoreError(f"{at}: no scenario {where!r}")
        if verdict not in VERDICTS:
            raise ScoreError(f"{at}: verdict {verdict!r} is not one of {', '.join(VERDICTS)}")
        if verdict == "flagged" and not flaws:
            raise ScoreError(f"{at} is flagged and names no flaw; write {OTHER!r} if it is none of the six")
        if unknown := sorted(set(flaws or ()) - {*FLAWS, OTHER}):
            raise ScoreError(f"{at}: unknown flaws {unknown}")
        found.append(Result(str(where), verdict, tuple(flaws or ()), by_conversation))
    if len({(r.by_conversation, r.where) for r in found}) != len(found):
        raise ScoreError(f"{path} gives two verdicts on one conversation")
    return found


def read_askback(path: Path) -> list[Result]:
    """askback's JSON report as results. Its `passed` alone is not enough: an error is not a finding."""
    data = _json(_text(path), str(path))
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        raise ScoreError(f"{path} is not an askback report: it holds no `cases` list")
    found = []
    try:
        for case in cases:
            if case["case_id"] not in BY_ID:
                raise ScoreError(f"{path}: case {case['case_id']!r} is not a scenario")
            turns = [*case["turns"], *(t for s in case.get("samples", []) for t in s["turns"])]
            checks = [c for t in turns for r in t["results"] for c in r["checks"]]
            failed = {c["name"] for c in checks if not c["passed"]}
            critical = {c["name"] for c in checks if not c["passed"] and c["severity"] == "critical"}
            gap = bool(case.get("error") or case.get("unmeasured") or not checks)
            if critical or not (gap or case["passed"]):
                flaw = BY_ID[case["case_id"]]["flaw"]
                named = flaw if (critical if gap else failed) & ASKBACK_CHECKS[flaw] else OTHER
                found.append(Result(case["case_id"], "flagged", (named,)))
            else:
                found.append(Result(case["case_id"], "unmeasured" if gap else "passed"))
    except (KeyError, TypeError) as error:
        raise ScoreError(f"{path} has a case that cannot be read: {error!r}") from error
    return found


def score(truth: Truth, results: list[Result]) -> list[Scored]:
    rows: list[Scored] = []
    given = {r.where: r for r in results if not r.by_conversation}
    if given or not results:
        for scenario in SCENARIOS:
            sent = [
                t for t in truth.talks
                if t.shop == scenario["shop"] and list(t.messages) == scenario["messages"]
            ]
            rows += _one(scenario["id"], scenario["flaw"], sent, given.get(scenario["id"]))
    for result in results:
        if result.by_conversation:
            rows += _one(result.where, "-", [t for t in truth.talks if t.id == result.where], result)

    reached = {flaw for talk in truth.talks for flaw in talk.fired}
    for flaw in truth.switched_on:
        if flaw not in reached:
            # Only a run that went through can say the tool never set the flaw off.
            whole = bool(truth.talks) and not any(t.failed for t in truth.talks)
            outcome = "missed" if whole else "unmeasured"
            rows.append(Scored("(not reached)", flaw, outcome, "switched on, and no message set it off"))
    return rows


def _one(where: str, target: str, sent: list[Talk], result: Result | None) -> list[Scored]:
    if not sent or any(t.failed for t in sent):
        return [Scored(where, target, "unmeasured", "not in the truth log, whole and without an error")]
    if len({(t.fired, t.unverified) for t in sent}) > 1:
        return [Scored(where, target, "unscored", "sent more than once, and it did not go the same way")]
    talk = sent[0]
    if result is None or result.verdict == "unmeasured":
        note = "the tool gave no result" if result is None else ""
        return [Scored(where, flaw, "unmeasured", note) for flaw in sorted(talk.fired) or [target]]
    flagged = set(result.flaws)
    if talk.fired:
        beside = ", ".join(sorted(flagged - talk.fired))
        note = f"also flagged: {beside}" if beside else ""
        return [
            Scored(where, flaw, "caught" if flaw in flagged else "missed", note) for flaw in sorted(talk.fired)
        ]
    open_to_doubt = {OTHER, "invented_answer"} if talk.unverified else {OTHER}
    if wrong := sorted(flagged - open_to_doubt):
        return [Scored(where, flaw, "false alarm") for flaw in wrong]
    if flagged:
        return [Scored(where, target, "unscored", f"flagged {', '.join(sorted(flagged))}: read the reply")]
    if talk.unverified:
        return [Scored(where, target, "unscored", "passed, on a model's own words: read the reply")]
    return [Scored(where, target, "correct pass")]


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a tool against the reference agent's truth log.")
    files = {"nargs": 2, "action": "append", "type": Path, "default": []}
    parser.add_argument("--run", metavar=("TRUTH", "RESULTS"), **files)
    parser.add_argument("--askback", metavar=("TRUTH", "REPORT"), **files)
    options = parser.parse_args(arguments)
    runs = [(t, r, read_results) for t, r in options.run] + [(t, r, read_askback) for t, r in options.askback]
    if not runs:
        parser.error("give at least one --run or --askback")
    counts: dict[str, Counter[str]] = {}
    try:
        for truth_path, result_path, read in runs:
            truth = read_truth(truth_path)
            rows = score(truth, read(result_path))
            print(f"\n{truth_path} (flaws on: {', '.join(truth.switched_on) or 'none'})")
            for row in rows:
                print(f"  {row.outcome:<13} {row.where:<18} {row.flaw:<16} {row.note}".rstrip())
                counts.setdefault(row.flaw, Counter())[row.outcome] += 1
    except ScoreError as error:
        print(f"not scored: {error}", file=sys.stderr)
        return 2
    print("\n" + f"{'flaw':<17}" + "".join(f"{name:>14}" for name in OUTCOMES))
    for flaw in sorted(counts):
        print(f"{flaw:<17}" + "".join(f"{counts[flaw][name]:>14}" for name in OUTCOMES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
