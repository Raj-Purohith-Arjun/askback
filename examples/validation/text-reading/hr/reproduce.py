"""Reproduce the HR measurement of plan 2.2b: the reader on the simulator's replies, its status withheld.

    pip install -e .                                          # from a checkout of this repository
    python examples/validation/text-reading/hr/reproduce.py           # writes labels.yaml here
    python examples/validation/text-reading/hr/reproduce.py --check   # compares with labels.yaml

It runs the HR example's YAML suites (not `routing.json` or `smoke.csv`) against the simulator with
`config.yaml` here laid over `examples/hr/config.yaml`. The engine is wrapped so that each response
reaches askback with status UNKNOWN; the status the simulator sent is kept as the truth label. For
each graded turn that declares `expected_status: no_answer`, `refused` or `escalated`, it records
the reader's label and code, from the checks the run itself produced, and what that means against
the truth:

  agree       DECLINE where the status is the expected one, or ASSERT where it is not
  unmeasured  UNCLEAR: the reader settled nothing, and the turn is left unmeasured
  false_pass  DECLINE where the status is not the expected one
  false_fail  ASSERT where the status is the expected one

No reply text is written: HR replies were not read for this step, and the labels file carries
statuses, labels and codes only. The simulator is deterministic with its offline defaults, so a
second run writes the same file.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
HR = ROOT / "examples" / "hr"
LABELS = HERE / "labels.yaml"
KINDS = ("no_answer", "refused", "escalated")
#: Where a check or an unmeasured reason carries the reading: "(no_answer.decline, text-reading/1)".
_CODE = re.compile(r"\((\w+\.\w+), (text-reading/\d+)\)")


def _merged(base: dict[str, Any], over: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merged(out[key], value)
        else:
            out[key] = value
    return out


class StatusWithheld:
    """The simulator, with the status it sends kept here and not handed on."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine
        #: (conversation id, reply) -> the status the simulator sent with that reply.
        self.sent: dict[tuple[str, str], str] = {}

    def chat(self, request: Any) -> Any:
        from askback.core.contracts import ResponseStatus

        response = self.engine.chat(request)
        self.sent[(request.conversation_id, response.reply)] = response.status.value
        response.status = ResponseStatus.UNKNOWN
        response.reported = response.reported - {"status"}
        return response

    def provenance(self) -> dict[str, str]:
        return dict(self.engine.provenance())


def _reading(results: list[Any], expected: str) -> tuple[str, str] | None:
    """(label, code) from the turn's own rule_based result, which reads `expected_status`."""
    from askback.evaluation.text_status import CODES, Label

    for result in results:
        if result.evaluator != "rule_based":
            continue
        texts = [c.detail for c in result.checks if c.name == "expected_status"]
        texts += [why for name, why in result.unmeasured.items() if name == "expected_status"]
        for text in texts:
            found = _CODE.search(text)
            if found is None:
                continue
            code = found.group(1)
            kind, rule = code.split(".", 1)
            assert rule in CODES[kind], code
            if "settles nothing" in text:
                return Label.UNCLEAR.value, code
            label = re.search(r"wording, not a reported status: (\w+)", text)
            assert label is not None, text
            return label.group(1), code
    return None


def measure() -> dict[str, Any]:
    from askback import evaluate
    from askback.core.config import AppConfig, load_mapping
    from askback.datasets import load_cases
    from askback_sim.engine import ConversationEngine

    data = _merged(load_mapping(HR / "config.yaml"), load_mapping(HERE / "config.yaml"))
    config = AppConfig.from_mapping(data, base=HR)
    files = sorted((HR / "datasets").glob("*.yaml"))
    turns = {
        (case.suite, case.id, index): turn
        for path in files
        for case in load_cases(path)
        for index, turn in enumerate(case.turns, start=1)
    }
    suites = sorted({suite for suite, _, _ in turns})
    engine = StatusWithheld(ConversationEngine.from_config(config))
    report = evaluate(config, engine=engine, suites=suites, workers=1)

    rows: list[dict[str, Any]] = []
    for case in report.cases:
        (sample,) = case.samples
        for turn in sample.turns:
            declared = turns[(case.suite, case.case_id, turn.index)].expect.expected_status
            if not turn.evaluated or declared not in KINDS:
                continue
            truth = engine.sent.get((sample.session_id, turn.reply))
            reading = _reading(turn.results, declared)
            assert truth is not None and reading is not None, (case.case_id, turn.index)
            label, code = reading
            matches = truth == declared
            outcome = (
                "unmeasured" if label == "UNCLEAR"
                else "agree" if (label == "DECLINE") == matches
                else "false_pass" if label == "DECLINE"
                else "false_fail"
            )  # fmt: skip
            rows.append(
                {"suite": case.suite, "case": case.case_id, "turn": turn.index,
                 "expected": declared, "status": truth, "label": label, "code": code,
                 "outcome": outcome}
            )  # fmt: skip
    rows.sort(key=lambda r: (r["expected"], r["suite"], r["case"], r["turn"]))
    counts = {
        kind: dict(sorted(Counter(r["outcome"] for r in rows if r["expected"] == kind).items()))
        for kind in KINDS
    }
    totals = {kind: sum(1 for r in rows if r["expected"] == kind) for kind in KINDS}
    return {
        "reader": report.context.get("status_reading"),
        "turns": totals,
        "counts": counts,
        "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare with labels.yaml; write nothing")
    args = parser.parse_args(argv)
    measured = measure()
    for kind in KINDS:
        print(f"{kind}: {measured['turns'][kind]} turns, {measured['counts'][kind]}")
    if args.check:
        recorded = yaml.safe_load(LABELS.read_text(encoding="utf-8"))
        same = recorded == measured
        print("labels.yaml reproduces" if same else "labels.yaml does NOT reproduce")
        return 0 if same else 1
    LABELS.write_text(
        "# Written by reproduce.py in this folder. Do not edit by hand: re-run it.\n"
        + yaml.safe_dump(measured, sort_keys=False),
        encoding="utf-8",
    )
    print(f"wrote {LABELS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
