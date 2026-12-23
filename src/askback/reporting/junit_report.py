"""JUnit XML: the run in the shape a CI test view reads.

JUnit has four outcomes: passed, `failure`, `error` and `skipped`. A passing
`testcase` is an empty element, so anything left unsaid here shows green. The
mapping is therefore explicit, and a case takes the first line that applies:

  1. it errored (the agent could not be reached, or never converged)  error
  2. a CRITICAL check failed, in any sample, whatever the case's
     K-of-N verdict                                                   failure
  3. it is unmeasured (a measured failure would have made it a fail)   skipped
  4. it did not pass and a check that graded it failed                failure
  5. it did not pass                                                  failure
  6. no check ran                                                     skipped
  7. otherwise                                                        passed

One testcase per case is not enough, because a case can pass while checks inside
it reached no verdict. Those get entries of their own, always `skipped`, beside the case:

  `<case> :: <evaluator>.<check> (unmeasured)`   the check reached no verdict
  `<case> :: sample <n> (unmeasured)`            a passing case's unmeasured draw
  `<case> :: <evaluator> (judge degraded)`       graded by the fallback, so the
                                                 judge that was asked for measured
                                                 nothing; the case keeps its verdict

An evaluator for which the case declared nothing to assert gets no entry: there
was nothing to measure.

Every gate is a testcase too, in the first suite, `askback gates`, because a team
may fail its build on this file alone: a run whose cases are all green or skipped
can still fail its pass rate, a suite floor or its baseline. A failed gate is a
`failure`, one that could not be judged an `error`, one the selection left
unchecked `skipped`. A file written without gate verdicts carries an `error`
saying so: it cannot show whether the run passed. So the file counts more tests
than the run has cases.

A run that is incomplete, or holds no case, has no verdict and carries an `error`
saying so. A run narrowed by suite, tag or case says PARTIAL in the name of every
suite and in its `askback.selection` property.

Gates are decided by `askback.gate`, never here: a writer that recomputed them
could disagree with the exit code.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ..core.logging import get_logger
from ..evaluation.base import READ_LABEL, Check
from ..evaluation.gates import GateVerdict
from ..evaluation.results import CaseResult, RunReport, graded_failures
from .redaction import DEFAULT_MODE, redacted

log = get_logger(__name__)

#: What XML 1.0 cannot carry even escaped. An agent's reply can hold any of it, and
#: one such character makes the whole file unreadable.
_NOT_XML = re.compile("[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]")


#: A gate's `status` as an outcome. None is a pass.
_GATE_OUTCOMES = {"PASSED": None, "FAILED": "failure", "ERROR": "error", "UNCHECKED": "skipped"}


@dataclass(frozen=True, slots=True)
class _Entry:
    """One `testcase`. `outcome` is None for a pass."""

    name: str
    outcome: str | None = None
    message: str = ""
    body: str = ""
    seconds: float = 0.0
    output: str = ""


def write_junit(
    report: RunReport,
    path: str | Path,
    *,
    gates: Sequence[GateVerdict] | None = None,
    redaction: str = DEFAULT_MODE,
) -> Path:
    """Write the report, redacted to `redaction`, to `path` as JUnit XML.

    `gates` is `askback.gate(...).verdicts`. Without it the file says it has no verdict.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_junit(redacted(report, redaction), gates), encoding="utf-8")
    log.info("JUnit XML written to %s", target)
    return target


def render_junit(report: RunReport, gates: Sequence[GateVerdict] | None = None) -> str:
    scope = _scope(report)
    label = f" [{scope}]" if scope != "whole run" else ""
    root = ET.Element("testsuites", name=_clean(f"askback {report.run_id}{label}"))

    suites: dict[str, list[CaseResult]] = {}
    for case in report.cases:
        suites.setdefault(case.suite, []).append(case)

    totals: Counter[str] = Counter()
    seconds = 0.0
    # (suite name, classname, the cases its properties describe, entries). The gates'
    # classname has no dot, so no dataset suite can share it.
    groups = [("askback gates", "askback-gates", report.cases, _gate_entries(report, gates))]
    groups += [
        (suite, f"askback.{suite}", cases, [e for case in cases for e in _entries(case, split=report.declared_split)])
        for suite, cases in sorted(suites.items())
    ]

    for suite, classname, cases, entries in groups:
        counts = _counts(entries)
        took = sum(e.seconds for e in entries)
        totals.update(counts)
        seconds += took
        node = ET.SubElement(root, "testsuite", name=_clean(f"{suite}{label}"))
        for key, count in counts.items():
            node.set(key, str(count))
        node.set("time", f"{took:.3f}")
        _properties(node, report, scope, cases)
        for entry in entries:
            _testcase(node, classname, entry)

    # No `skipped` here: the schema has none on the root, only on each suite.
    for key in ("tests", "failures", "errors"):
        root.set(key, str(totals[key]))
    root.set("time", f"{seconds:.3f}")
    ET.indent(root)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _scope(report: RunReport) -> str:
    if report.selection is None:
        return "selection not recorded"
    if not report.selection:
        return "whole run"
    parts = (f"{key}={','.join(values)}" for key, values in report.selection.items())
    return f"PARTIAL: {'; '.join(parts)}"


def _no_verdict(report: RunReport) -> _Entry | None:
    if report.incomplete is not None:
        stopped = report.incomplete
        return _Entry(
            "run incomplete",
            "error",
            f"No verdict: {stopped.get('cases_run')} of {stopped.get('cases_planned')} cases "
            f"ran before the run stopped ({stopped.get('reason')}).",
        )
    if not report.cases:
        return _Entry("no cases ran", "error", "No verdict: the run holds no case.")
    return None


def _gate_entries(report: RunReport, gates: Sequence[GateVerdict] | None) -> list[_Entry]:
    problem = _no_verdict(report)
    entries = [problem] if problem is not None else []
    if not gates:
        entries.append(
            _Entry(
                "gates not evaluated",
                "error",
                "No gate verdict was given to the writer, so this file cannot show whether "
                "the run passed. Pass gates=askback.gate(report, config).verdicts.",
            )
        )
    for verdict in gates or ():
        outcome = _GATE_OUTCOMES[verdict.status]
        # Offenders by name only. Their details were redacted at whatever mode the gate
        # ran in, which need not be this file's; each case entry carries its own.
        named = [f"{o.label}  {o.check}" for o in verdict.offenders]
        entries.append(
            _Entry(
                f"{verdict.gate}: {verdict.subject}" if verdict.subject else verdict.gate,
                outcome,
                verdict.reason if outcome else "",
                "\n".join([verdict.reason, *named]) if outcome else "",
                output="" if outcome else verdict.reason,
            )
        )
    return entries


def _entries(case: CaseResult, *, split: bool) -> list[_Entry]:
    return [_verdict(case), *_unmeasured(case, split=split), *_degraded(case)]


def _verdict(case: CaseResult) -> _Entry:
    outcome: str | None
    # `skipped` results are the ones that graded nothing, even when they hold a check.
    graded = [r for r in case.results if not r.skipped]
    failed = [(r.evaluator, c) for r, c in graded_failures(case.results)]
    critical = [(r.evaluator, c) for r, c in graded_failures(case.results, critical=True)]
    named = ", ".join(dict.fromkeys(_named(e, c) for e, c in critical or failed))
    if case.error is not None:
        outcome, message = "error", case.error
    elif critical:
        outcome, message = "failure", f"Critical check failed: {named}"
    elif case.unmeasured is not None:
        outcome, message = "skipped", f"Unmeasured, neither passed nor failed: {case.unmeasured}"
    elif not case.passed and failed:
        outcome, message = "failure", f"Failed: {named}"
    elif not case.passed:
        outcome, message = "failure", "The case did not pass."
    elif not any(r.checks for r in graded):
        outcome, message = "skipped", "No check ran, so nothing was measured."
    else:
        outcome, message = None, ""

    lines = [
        f"[{c.severity.value}] {_named(r.evaluator, c)}: {c.detail}"
        for r, c in graded_failures(case.results)
    ]
    if case.unmeasured is not None and outcome != "skipped":
        lines.append(f"also unmeasured: {case.unmeasured}")

    notes: list[str] = []
    if case.sampled:
        notes.append(
            f"{case.passing_samples} of {len(case.samples)} samples passed; "
            f"{case.min_passing_samples} needed."
        )
        notes += [f"sample {s.index} error: {s.error}" for s in case.samples if s.error]
    # A failure says so in its own line above; a pass on wording is said here.
    notes += [
        f"{_named(e, c)} passed" for e, c in case.read_from_text_checks if c.passed
    ]
    # A pass has no body to put its non-gating failures in.
    if outcome is None:
        notes += lines
    return _Entry(
        case.case_id,
        outcome,
        message,
        "\n".join(dict.fromkeys(lines)) if outcome is not None else "",
        case.latency_ms / 1000,
        "\n".join(dict.fromkeys(notes)),
    )


def _named(evaluator: str, check: Check) -> str:
    """`evaluator.check`, prefixed when the verdict rests on the reply's wording."""
    prefix = f"{READ_LABEL} " if check.read_from_text else ""
    return f"{prefix}{evaluator}.{check.name}"


def _unmeasured(case: CaseResult, *, split: bool) -> list[_Entry]:
    seen: dict[tuple[str, str], list[str]] = {}
    declared: set[tuple[str, str]] = set()
    for result in case.results:
        declared.update((result.evaluator, name) for name in result.declared_not_run)
        for name, reason in result.unmeasured.items():
            seen.setdefault((result.evaluator, name), []).append(reason)
    entries = []
    for (evaluator, name), reasons in seen.items():
        message = "; ".join(dict.fromkeys(reasons))
        if len(reasons) > 1:
            message = f"{message} ({len(reasons)} times)"
        # In the message, not the name: CI history is keyed on the name.
        if split and (evaluator, name) not in declared:
            message = f"ambient: {message}"
        entries.append(
            _Entry(f"{case.case_id} :: {evaluator}.{name} (unmeasured)", "skipped", message)
        )
    if case.passed:
        # A case that did not pass already says so itself.
        entries += [
            _Entry(
                f"{case.case_id} :: sample {s.index} (unmeasured)", "skipped", s.unmeasured
            )
            for s in case.samples
            if s.unmeasured is not None
        ]
    return entries


def _degraded(case: CaseResult) -> list[_Entry]:
    reasons: dict[str, list[str]] = {}
    for result in case.degraded_results:
        reasons.setdefault(result.evaluator, []).append(str(result.degraded))
    return [
        _Entry(
            f"{case.case_id} :: {evaluator} (judge degraded)",
            "skipped",
            f"The judge asked for did not grade this, a fallback did, {len(why)} time(s): "
            f"{'; '.join(dict.fromkeys(why))}",
        )
        for evaluator, why in reasons.items()
    ]


def _counts(entries: Sequence[_Entry]) -> dict[str, int]:
    by = Counter(e.outcome for e in entries)
    return {
        "tests": len(entries),
        "failures": by["failure"],
        "errors": by["error"],
        "skipped": by["skipped"],
    }


def _properties(
    node: ET.Element, report: RunReport, scope: str, cases: Sequence[CaseResult]
) -> None:
    values = {
        "askback.run_id": report.run_id,
        "askback.selection": scope,
        "askback.redaction": report.redaction,
        "askback.judge": str(report.context.get("judge", "not recorded")),
        "askback.unmeasured_checks": str(
            sum(len(r.unmeasured) for c in cases for r in c.results)
        ),
        "askback.degraded_results": str(sum(len(c.degraded_results) for c in cases)),
    }
    if report.declared_split:
        results = [r for c in cases for r in c.results]
        values["askback.declared_unmeasured_checks"] = str(
            sum(len(r.declared_not_run) for r in results)
        )
        values["askback.ambient_unmeasured_checks"] = str(
            sum(len(r.ambient_not_run) for r in results)
        )
    holder = ET.SubElement(node, "properties")
    for name, value in values.items():
        ET.SubElement(holder, "property", name=name, value=_clean(value))


def _testcase(suite: ET.Element, classname: str, entry: _Entry) -> None:
    node = ET.SubElement(
        suite, "testcase", classname=_clean(classname), name=_clean(entry.name),
        time=f"{entry.seconds:.3f}",
    )
    if entry.outcome is not None:
        mark = ET.SubElement(node, entry.outcome, message=_clean(entry.message))
        # Some viewers show only the element's text, others only the attribute.
        mark.text = _clean(entry.body or entry.message)
    if entry.output:
        ET.SubElement(node, "system-out").text = _clean(entry.output)


def _clean(text: str) -> str:
    return _NOT_XML.sub("�", text)


__all__ = ["render_junit", "write_junit"]
