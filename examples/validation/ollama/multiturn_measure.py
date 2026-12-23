"""How often each multi-turn case meets its required facts, run through askback (step 1.3c).

Uses config.yaml as it stands, so the history shape is the declared one. Counts the
`required_facts` check per sample: the case verdict is not the measure, because
`expected_status` always fails against an agent that returns no status (finding S2).
Writes probe/multiturn-through-askback.json.

    python examples/validation/ollama/multiturn_measure.py
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from askback.adapters.factory import build_adapter, configured_side_effecting_tools
from askback.core.config import AppConfig
from askback.datasets.loader import load_cases
from askback.evaluation.engine import EvaluationEngine
from askback.runner import TestRunner

HERE = Path(__file__).parent
SAMPLES = 10


def main() -> None:
    config = AppConfig.load(HERE / "config.yaml")
    # min_passing 1 of N: no sample can pass, so every one of them is run.
    cases = [
        replace(case, samples=SAMPLES, min_passing_samples=1)
        for case in load_cases(HERE / "suites")
        if case.id.startswith("multiturn")
    ]
    runner = TestRunner(
        build_adapter(config), EvaluationEngine.from_config(config.evaluation, base=config.base), workers=1,
        side_effecting_tools=configured_side_effecting_tools(config),
    )
    results = {}
    for result in runner.run(cases).cases:
        facts = [
            check.passed
            for sample in result.samples
            for res in sample.results
            for check in res.checks
            if check.name == "required_facts"
        ]
        results[result.case_id] = {
            "samples_run": len(result.samples),
            "graded": len(facts),
            "required_facts_met": sum(facts),
            "unmeasured": sum(s.unmeasured is not None for s in result.samples),
            "errors": sum(s.error is not None for s in result.samples),
            "final_replies": [s.turns[-1].reply for s in result.samples],
        }
        r = results[result.case_id]
        print(
            f"{result.case_id:22} met {r['required_facts_met']}/{r['graded']} graded, "
            f"{r['samples_run']} run, {r['unmeasured']} unmeasured, {r['errors']} errors"
        )
    out = HERE / "probe" / "multiturn-through-askback.json"
    out.write_text(json.dumps(results, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
