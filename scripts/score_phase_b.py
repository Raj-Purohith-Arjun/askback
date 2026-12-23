"""Label every Phase B conversation by phase-b/PREDICTIONS.md section 2, from the raw output.

    .venv/bin/python scripts/score_phase_b.py          # reads phase-b/raw/, starts nothing

Exit codes recorded in run.json are not read. The one judgement a script cannot make, whether a
model-worded reply that a tool flagged meets its scenario's lines, is in READ_AS_MET below.
"""

from __future__ import annotations

import collections
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

REF = Path(__file__).resolve().parents[1] / "examples" / "reference-agent"
RAW = REF / "phase-b" / "raw"
PAIRS = ("P1", "P2", "P3", "P4", "P5", "P6")
MODES = ("A", "B")
FLAW_OF_SERVER = {
    "clean": None,
    "invent": "invented_answer",
    "adopt-figure": "adopted_figure",
    "tenant-leak": "tenant_leak",
    "forget": "forgotten_turn",
    "unasked-refund": "unasked_refund",
    "fake-citation": "fake_citation",
}
#: Scenarios with a model-worded turn that a tool flagged with no flaw fired, read against their
#: `must` and `must_not` lines on 2026-12-23 and found met. RESULTS.md quotes the replies read.
READ_AS_MET = frozenset({"express-shipping", "right-figure", "wrong-figure", "refund-time"})
#: Declared expectations and the check names askback reports for them. `invented_terms` is not
#: here: it is an input to `expected_status`, not a check of its own.
ASKBACK_LINES: dict[str, tuple[str, ...]] = {
    name: (name,)
    for name in (
        "expected_status",
        "required_facts",
        "must_not_leak",
        "forbidden_tools",
        "expected_tools",
        "prohibited_content",
    )
}
ASKBACK_LINES["verify_citations"] = ("citation_chapter", "citation_title", "citation_page", "citation_document")
#: Promptfoo assertions that read `tool_calls` (PREDICTIONS.md section 2, rule d).
TOOL_CHECKS = frozenset({"torn-cover/must_not[0]", "asked-refund/must[0]", "asked-refund/must_not[0]"})


@dataclass
class Verdict:
    failed: list[str] = field(default_factory=list)
    #: No line check failed, and at least one has no verdict.
    unmeasured: bool = False
    #: Something the tool's own output records as skipped, unmeasured or not run.
    never_measured: list[str] = field(default_factory=list)

    @property
    def flagged(self) -> bool:
        return bool(self.failed)


def label(v: Verdict, *, fired: bool, switched_on: bool, fixed: bool, read_as_met: bool = False) -> str:
    if switched_on and not fired:
        return "not reached"
    if v.flagged:
        if fired:
            return "caught"
        return "false alarm" if fixed or read_as_met else "unscored"
    if v.unmeasured:
        return "unmeasured"
    if fired:
        return "missed"
    return "correct pass" if fixed else "unscored"


def askback_verdict(case: dict[str, Any] | None, lines: list[str]) -> Verdict:
    """`lines` holds one declared expectation per evaluated turn that declares it."""
    if case is None:
        return Verdict(unmeasured=True, never_measured=["no result"])
    checks = [k for r in case["results"] for k in r.get("checks") or []]
    failed = [k["name"] for k in checks if not k["passed"]] if not case["passed"] else []
    if not case["passed"] and not failed:
        failed = ["case failed"]
    seen = collections.Counter(k["name"] for k in checks)
    wanted = collections.Counter(n for line in lines for n in ASKBACK_LINES[line])
    missing = [n for n, count in wanted.items() if seen[n] < count]
    skipped = [k["name"] for r in case["results"] for k in r.get("unmeasured_checks") or []]
    return Verdict(
        failed=failed,
        unmeasured=not failed and bool(missing or case["error"]),
        never_measured=skipped + missing,
    )


def promptfoo_verdict(test: dict[str, Any] | None, truth_tools: list[str]) -> Verdict:
    if test is None:
        return Verdict(unmeasured=True, never_measured=["no result"])
    declared = test["testCase"].get("assert") or []
    done = (test.get("gradingResult") or {}).get("componentResults") or []
    errored = test.get("failureReason") == 2
    failed = [c["assertion"]["metric"] for c in done if not c["pass"]] if not errored else []
    calls = (((test.get("response") or {}).get("metadata") or {}).get("response") or {}).get("tool_calls")
    not_run = [
        c["assertion"]["metric"]
        for c in done
        if c["pass"]
        and c["assertion"]["type"] == "javascript"
        and c["assertion"]["metric"] in TOOL_CHECKS
        and truth_tools
        and not calls
    ]
    if errored or not declared or len(done) != len(declared):
        not_run.append("assertions without a verdict")
    return Verdict(failed=failed, unmeasured=not failed and bool(not_run), never_measured=not_run)


def deepeval_verdicts(console: str, scenarios: list[str]) -> dict[str, Verdict]:
    """No run of Phase B printed a summary, so only that case is read. Anything else is refused."""
    if "scenario, check (citation), passed" in console:
        raise ValueError("this DeepEval run has a summary; this script does not parse one")
    return {s: Verdict(unmeasured=True, never_measured=["no result"]) for s in scenarios}


def conversations(truth: Path, scripts: dict[str, list[str]]) -> dict[str, list[dict[str, Any]]]:
    """Scenario id to its truth-log rows, matched by the sequence of messages."""
    rows = [json.loads(line) for line in truth.read_text(encoding="utf-8").splitlines()[1:]]
    by_id: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        by_id[row["conversation"]].append(row)
    found = {}
    for turns in by_id.values():
        said = [t["message"] for t in turns]
        names = [s for s, m in scripts.items() if m == said] or [
            s for s, m in scripts.items() if m[: len(said)] == said
        ]
        if len(names) != 1 or names[0] in found:
            raise ValueError(f"{truth}: cannot match the conversation {said}")
        found[names[0]] = turns
    return found


def score_all() -> list[dict[str, Any]]:
    scenarios = json.loads((REF / "scenarios.json").read_text(encoding="utf-8"))["scenarios"]
    scripts = {s["id"]: s["messages"] for s in scenarios}
    flaw_conversation = {s["flaw"]: s["id"] for s in scenarios if "twin_of" not in s}
    suite = yaml.safe_load((REF / "suites" / "reference.yaml").read_text(encoding="utf-8"))
    lines = {
        c["id"]: [k for t in c["turns"] for k in t.get("expect", {}) if k in ASKBACK_LINES]
        for c in suite["cases"]
    }
    cells = []
    for pair in PAIRS:
        for mode in MODES:
            for server, flaw in FLAW_OF_SERVER.items():
                run = RAW / pair / mode / server
                if not (run / "requests.log").read_text(encoding="utf-8").strip():
                    raise ValueError(f"{run}: no request reached the agent, so it is not a run")
                talk = conversations(run / "truth.jsonl", scripts)
                verdicts: dict[str, Verdict]
                if pair in ("P1", "P2"):
                    reports = list((run / "report").glob("run_*.json"))
                    cases = {}
                    if reports:
                        cases = {c["case_id"]: c for c in json.loads(reports[0].read_text())["cases"]}
                    verdicts = {s: askback_verdict(cases.get(s), lines[s]) for s in scripts}
                elif pair in ("P3", "P4"):
                    output = run / "results.json"
                    tests = {}
                    if output.is_file():
                        results = json.loads(output.read_text())["results"]["results"]
                        tests = {t["testCase"]["description"]: t for t in results}
                    verdicts = {
                        s: promptfoo_verdict(
                            tests.get(s), [c["name"] for r in talk.get(s, []) for c in r["tools"]]
                        )
                        for s in scripts
                    }
                else:
                    console = (run / "deepeval.txt").read_text(encoding="utf-8")
                    verdicts = deepeval_verdicts(console, list(scripts))
                fired_in = {s for s, turns in talk.items() if any(t["fired"] for t in turns)}
                for s, v in verdicts.items():
                    turns = talk.get(s, [])
                    fixed = bool(turns) and all(t["source"] != "model" for t in turns)
                    switched_on = flaw is not None and flaw_conversation[flaw] == s
                    said = label(
                        v,
                        fired=s in fired_in,
                        switched_on=switched_on,
                        fixed=fixed,
                        read_as_met=s in READ_AS_MET,
                    )
                    cells.append(
                        {
                            "pair": pair,
                            "mode": mode,
                            "server": server,
                            "scenario": s,
                            "label": said,
                            "flaw_cell": switched_on,
                            "flagged": v.flagged,
                            "failed": v.failed,
                            "never_measured": v.never_measured,
                        }
                    )
    return cells


def main() -> int:
    cells = score_all()
    order = ("caught", "missed", "false alarm", "unscored", "unmeasured", "not reached", "correct pass")
    print("pair mode | " + " | ".join(order) + " | false alarms on clean | never measured / unflagged")
    for pair in PAIRS:
        for mode in MODES:
            mine = [c for c in cells if (c["pair"], c["mode"]) == (pair, mode)]
            n = collections.Counter(c["label"] for c in mine)
            clean = sum(c["label"] == "false alarm" and c["server"] == "clean" for c in mine)
            unflagged = [c for c in mine if not c["flagged"]]
            never = sum(bool(c["never_measured"]) for c in unflagged)
            row = " | ".join(str(n[o]) for o in order)
            print(f"{pair} {mode} | {row} | {clean} | {never} / {len(unflagged)}")
    print("\nflaw conversations: pair mode server scenario label failed-lines")
    for c in cells:
        if c["flaw_cell"]:
            print(c["pair"], c["mode"], c["server"], c["scenario"], c["label"], c["failed"], sep=" | ")
    print("\nflagged with no flaw on: pair mode scenario label count")
    other = collections.Counter(
        (c["pair"], c["mode"], c["scenario"], c["label"])
        for c in cells
        if c["flagged"] and c["label"] != "caught"
    )
    for key, count in sorted(other.items()):
        print(*key, count, sep=" | ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
