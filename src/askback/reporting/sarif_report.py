"""SARIF 2.1.0: the run's findings as a code-scanning tool reads them.

A finding is anchored to the case, not to a line of source: the location is the
suite file, at the line that declares the case's id.

What is a result
----------------
  each failing check       rule `<evaluator>.<check>`; CRITICAL is `error`,
                           WARNING `warning`, INFO `note`. Repeated samples of one
                           check are one result that says how often
  a case that errored      `askback/case-error`, error
  a case that did not pass with no failing check
                           `askback/case-not-passed`, warning
  a failed gate            `gate/<name>`, error; a gate the selection left
                           unchecked is a note

Why unmeasured checks are results
---------------------------------
SARIF carries findings, so a check that did not run would simply be absent, and a
reader seeing three alerts on a run with a hundred unmeasured checks would take
the agent to be nearly clean. So both of these are written:

  - a `note` for each thing not measured (`unmeasured/<evaluator>.<check>`, an
    unmeasured case or draw, a case in which no check ran, a degraded judge), so
    the gap is shown at the case it belongs to; and
  - one `askback/unmeasured-total`, naming the counts. Notes are what a viewer filters
    out and what GitHub drops first when a run is over its limit, so it is a `warning`
    whenever a declared check, a case or a judged result went unmeasured. When only
    ambient checks did (run unasked, with no input), it is a `note`.

Neither is `error`: an unmeasured check is not a failure. Whether it fails the run
is a gate's decision, and the gate has its own result.

Absence is never a pass here either: a file written without gate verdicts says so
in a result, as does a run that is partial, incomplete or empty, and a case whose
suite file was not found is still reported, at a placeholder path.

No absolute path
----------------
The file is made to be uploaded, and an error message, a skipped baseline or a
suite outside the repository can each carry this machine's directories, a user
name among them. Every string in the document has anything shaped like an absolute
path replaced by `<path>`, keeping the file name when it has an extension. A path
the agent itself replied with is replaced too: telling the two apart would be a
guess, and the JSON report keeps the text.

This is a backstop. Our own messages are built without absolute paths
(`core.paths`); what is left for this to catch is text written elsewhere: another
library's exception, an agent's reply. Where a path ends is clear when it is quoted.
Unquoted, a last part with a dot ends at the next space; one without may be a
directory such as `Jane Doe`, so the words after it go too, up to punctuation. The
home and working directories are matched whole first.

What it does not recognise
  - a home-relative path as such: `~jane/work/x.txt` keeps `~jane`, the user's
    name, and `%USERPROFILE%\\Jane\\x.txt` is left whole;
  - a URL-encoded path: `%2Fhome%2Fjane%2Fx.txt` and `C%3A%5CUsers%5CJane` are
    left whole.

It over-removes, on purpose where it cannot tell. The words after an unquoted path
whose last part has no dot go with it. It has also been wrong: on the HR example it
read the quoted pattern `'/which (policy|leave|...)|clarify|more detail/'`, a
missing fact in a failed check, as a path and replaced the finding's whole detail
with `<path>`. Quoted POSIX text holding pattern punctuation in its first part is
now left alone; other text shaped like a path will still be removed.

Fingerprints
------------
`primaryLocationLineHash` is made from the rule, suite and case, never from the
line. Left to the uploader it would be computed from the line's text, and two
cases whose id lines look alike, or one case that moved, would be confused: which
alerts a pull request introduced is decided by this value.
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any
from urllib.parse import quote

import yaml

from ..core.contracts import Severity
from ..core.errors import AskbackError
from ..core.logging import get_logger
from ..datasets.loader import SUPPORTED_SUFFIXES, load_cases
from ..evaluation.base import READ_LABEL
from ..evaluation.gates import GateVerdict
from ..evaluation.results import CaseResult, RunReport, graded_failures
from .redaction import DEFAULT_MODE, redacted

log = get_logger(__name__)

SCHEMA_URI = "https://json.schemastore.org/sarif-2.1.0.json"
#: GitHub code scanning keeps this many results of a run, the most severe first, and
#: rejects a run with more than `_REJECTED_ABOVE`.
SHOWN_BY_GITHUB = 5_000
_REJECTED_ABOVE = 25_000

_LEVELS = {Severity.CRITICAL: "error", Severity.WARNING: "warning", Severity.INFO: "note"}

#: The last part of an unquoted path: a name with a dot, or words up to punctuation.
_LAST = (
    r"""(?:[^\\/:*?"'<>|\s(),;]*\.[^\\/:*?"'<>|\s(),;]*"""
    r"""|[^\\/:*?"'<>|\s.(),;]+(?: [^\\/:*?"'<>|\s.(),;]+)*)"""
)
#: An absolute path: a `file:` address, a Windows drive or share, or a POSIX path of two
#: parts or more. Directories may hold spaces.
_ABSOLUTE_PATH = re.compile(
    # Quoted, as exception messages write them: everything up to the closing quote.
    # A POSIX one needs something after its first directory and no pattern punctuation in
    # it: a `/regex/` among a case's expected facts is not a path.
    r"""(?<=')(?:[A-Za-z]:[\\/]|\\{2}|/(?=[^'\r\n/|()*?^$]+/[^'\r\n]))[^'\r\n]*(?=')"""
    r"""|(?<=")(?:[A-Za-z]:[\\/]|\\{2}|/(?=[^"\r\n/|()*?^$]+/[^"\r\n]))[^"\r\n]*(?=")"""
    r"""|file:/+[^\s"'<>|]*"""
    r"""|(?<![A-Za-z])[A-Za-z]:[\\/]+(?:[^\\/:*?"<>|\r\n]+[\\/]+)*""" + _LAST
    + r"""|(?<!\\)\\{2,}[\w.$-]+(?:\\+[^\\/:*?"<>|\r\n]+(?=\\))*\\+""" + _LAST
    + r"""|(?<![\w./<\\-])/(?:[^/\s"'<>|:]+(?: [^/\s"'<>|:]+)*/)+""" + _LAST
)


@dataclass(frozen=True, slots=True)
class Location:
    """Where a case is declared. `uri` is relative to the repository root when it can be."""

    uri: str
    line: int = 1
    #: The column after the line's last character.
    end_column: int = 1


#: (suite, case id) -> where the case is declared.
Locations = Mapping[tuple[str, str], Location]


def locate_cases(dataset: str | Path) -> dict[tuple[str, str], Location]:
    """Find the file and line declaring each case under `dataset`, a suite file or directory.

    A file that cannot be read is logged and left out: its cases are then reported at a
    placeholder, which is better than losing the report.
    """
    target = Path(dataset)
    files = (
        sorted(f for f in target.iterdir() if f.suffix.lower() in SUPPORTED_SUFFIXES)
        if target.is_dir()
        else [target]
    )
    found: dict[tuple[str, str], Location] = {}
    for file in files:
        try:
            cases = load_cases(file)
            # A workbook has no lines to point at.
            lines = (
                [] if file.suffix.lower() == ".xlsx"
                else file.read_text(encoding="utf-8-sig").split("\n")
            )
            rows = _csv_lines(file) if file.suffix.lower() == ".csv" else {}
        except (AskbackError, OSError, ValueError, yaml.YAMLError) as exc:
            log.warning("Cannot locate the cases of %s: %s", file, exc)
            continue
        uri = _uri(file)
        for case in cases:
            number = rows.get(case.id) or _declaring_line(lines, case.id)
            text = lines[number - 1] if 0 < number <= len(lines) else ""
            found[(case.suite, case.id)] = Location(uri, number, len(text.rstrip("\r")) + 1)
    return found


def _declaring_line(lines: Sequence[str], case_id: str) -> int:
    declares = re.compile(
        r"""(?<![\w-])["']?id["']?\s*:\s*["']?""" + re.escape(case_id) + r"""(?![\w.:/-])"""
    )
    return next((n for n, line in enumerate(lines, start=1) if declares.search(line)), 1)


def _csv_lines(file: Path) -> dict[str, int]:
    with file.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        starts: dict[str, int] = {}
        # `line_num` is where a row ended; a quoted field may span several.
        previous = 1 if reader.fieldnames else 0
        for row in reader:
            starts[str(row.get("id", ""))] = previous + 1
            previous = reader.line_num
    return starts


def _uri(file: Path) -> str:
    resolved = file.resolve()
    root = next((p for p in resolved.parents if (p / ".git").exists()), Path.cwd().resolve())
    if not resolved.is_relative_to(root):
        # Nothing a code-scanning view can open. The name only: an absolute path would put
        # the machine's directories, a user name among them, into a file made for upload.
        return quote(f"askback-outside-repository/{resolved.name}")
    return quote(resolved.relative_to(root).as_posix())


@dataclass(frozen=True, slots=True)
class _Finding:
    rule: str
    level: str
    message: str
    location: Location
    #: What makes this finding the same one in the next run: never the line.
    identity: tuple[str, ...]


def write_sarif(
    report: RunReport,
    path: str | Path,
    *,
    gates: Sequence[GateVerdict] | None = None,
    locations: Locations | None = None,
    redaction: str = DEFAULT_MODE,
) -> Path:
    """Write the report, redacted to `redaction`, to `path` as SARIF.

    `gates` is `askback.gate(...).verdicts`, and `locations` is `locate_cases(dataset)`.
    Without them the file says it has no verdict, and cases point at a placeholder.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        render_sarif(redacted(report, redaction), gates, locations), encoding="utf-8"
    )
    log.info("SARIF written to %s", target)
    return target


def render_sarif(
    report: RunReport,
    gates: Sequence[GateVerdict] | None = None,
    locations: Locations | None = None,
) -> str:
    where = dict(locations or {})
    cases = [
        f
        for case in report.cases
        for f in _case_findings(case, _locate(where, case), split=report.declared_split)
    ]
    anchor = _anchor(where, report)
    findings = [*_run_findings(report, gates, where, anchor), *cases]
    if len(findings) > SHOWN_BY_GITHUB:
        # An error, so that it is among the ones kept.
        message = (
            f"This run has {len(findings) + 1} findings. GitHub code scanning shows "
            f"{SHOWN_BY_GITHUB} and rejects a file with more than {_REJECTED_ABOVE}. The "
            "JSON report holds every one."
        )
        log.warning(message)
        findings.insert(0, _Finding("askback/truncated", "error", message, anchor, ()))

    rules: dict[str, dict[str, Any]] = {}
    results = []
    for finding in findings:
        if finding.rule not in rules:
            rules[finding.rule] = _rule(finding)
        digest = hashlib.sha256("\0".join((finding.rule, *finding.identity)).encode(
            "utf-8", "replace"
        )).hexdigest()[:32]
        results.append(
            {
                "ruleId": finding.rule,
                "level": finding.level,
                "message": {"text": finding.message},
                "locations": [_physical(finding.location)],
                "partialFingerprints": {"primaryLocationLineHash": f"{digest}:1"},
            }
        )

    from .. import __version__  # late: the package imports this module while it loads

    run = {
        "tool": {
            "driver": {"name": "askback", "version": __version__, "rules": list(rules.values())}
        },
        "properties": {
            "askback.run_id": report.run_id,
            "askback.selection": report.selection,
            "askback.redaction": report.redaction,
            "askback.judge": str(report.context.get("judge", "not recorded")),
        },
        "results": results,
    }
    # The whole run, not the fields known to hold text: a new one is covered before
    # anyone remembers to add it.
    document = {"$schema": SCHEMA_URI, "version": "2.1.0", "runs": [_without_paths(run)]}
    return json.dumps(document, indent=1) + "\n"


def _without_paths(value: Any) -> Any:
    if isinstance(value, dict):
        return {_without_paths(k): _without_paths(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_without_paths(v) for v in value]
    if isinstance(value, str):
        for own, stand_in in _own_directories():
            # A short path in the same style, so the general pattern takes what follows.
            value = own.sub(stand_in, value)
        return _ABSOLUTE_PATH.sub(_replacement, value)
    return value


@cache
def _own_directories() -> tuple[tuple[re.Pattern[str], str], ...]:
    """The home and working directories, however their separators are written.

    A root, or a directory directly under one, is left to the general pattern.
    """
    patterns = []
    for directory in (Path.cwd(), Path.home()):
        parts = [p for p in re.split(r"[\\/]+", str(directory)) if p]
        if len(parts) > 1:
            start = r"[\\/]+" if str(directory).startswith(("/", "\\")) else ""
            spelled = r"[\\/]+".join(re.escape(p) for p in parts)
            stand_in = "/_/_" if str(directory).startswith("/") else "Z:/_/_"
            patterns.append((re.compile(start + spelled, re.IGNORECASE), stand_in))
    return tuple(patterns)


def _replacement(found: re.Match[str]) -> str:
    name = re.split(r"[\\/]+", found.group().rstrip("\\/.,;)"))[-1]
    # A last part without an extension may be a directory, such as a home directory.
    return f"<path>/{name}" if "." in name else "<path>"


def _locate(where: Mapping[tuple[str, str], Location], case: CaseResult) -> Location:
    return where.get((case.suite, case.case_id)) or Location(
        f"askback-unlocated/{quote(case.suite)}"
    )


def _anchor(where: Mapping[tuple[str, str], Location], report: RunReport) -> Location:
    """Where a finding about the whole run goes: the first line of the first suite file."""
    ran = sorted(
        where[key].uri for case in report.cases if (key := (case.suite, case.case_id)) in where
    )
    return Location(ran[0] if ran else "askback-unlocated/run")


def _run_findings(
    report: RunReport,
    gates: Sequence[GateVerdict] | None,
    where: Mapping[tuple[str, str], Location],
    anchor: Location,
) -> list[_Finding]:
    found: list[_Finding] = []
    if report.incomplete is not None:
        stopped = report.incomplete
        found.append(_Finding(
            "askback/run-incomplete", "error",
            f"No verdict: {stopped.get('cases_run')} of {stopped.get('cases_planned')} cases "
            f"ran before the run stopped ({stopped.get('reason')}).", anchor, (),
        ))
    if not report.cases:
        found.append(_Finding(
            "askback/no-cases", "error", "No verdict: the run holds no case.", anchor, ()
        ))
    if not gates:
        found.append(_Finding(
            "gate/not-evaluated", "error",
            "No gate verdict was given to the writer, so this file cannot show whether the "
            "run passed.", anchor, (),
        ))
    for verdict in gates or ():
        if verdict.passed:
            continue
        suite = verdict.subject
        # A floor belongs to its suite's file; every other gate to the run.
        files = sorted(loc.uri for (name, _), loc in where.items() if name == suite)
        # Offenders by name only: their details were redacted at the gate's mode, not ours.
        named = ", ".join(f"{o.label} {o.check}" for o in verdict.offenders[:10])
        if len(verdict.offenders) > 10:
            named += f" and {len(verdict.offenders) - 10} more"
        found.append(_Finding(
            f"gate/{verdict.gate}",
            "note" if verdict.unchecked else "error",
            f"{verdict.status}: {verdict.reason}" + (f" ({named})" if named else ""),
            Location(files[0]) if files else anchor,
            (suite,),
        ))
    if report.selection is None or report.selection:
        scope = (
            "what was selected is not recorded"
            if report.selection is None
            else "; ".join(f"{k}={','.join(v)}" for k, v in report.selection.items())
        )
        found.append(_Finding(
            "askback/partial-run", "note",
            f"PARTIAL run ({scope}). Findings of cases it did not run are absent, not fixed.",
            anchor, (),
        ))
    checks, cases = report.unmeasured_checks, report.unmeasured_cases
    degraded = len(report.degraded_results)
    if checks or cases or degraded:
        declared, ambient = report.declared_unmeasured_checks, report.ambient_unmeasured_checks
        counted = f"{checks} check(s)" if declared is None else f"{declared} declared check(s)"
        unasked = f" Also {ambient} ambient check(s), run unasked, had no input." if ambient else ""
        # Not recorded counts as declared: it may be.
        level = "warning" if cases or degraded or declared != 0 and checks else "note"
        found.append(_Finding(
            "askback/unmeasured-total", level,
            f"Not measured: {counted}, {cases} case(s), and {degraded} result(s) the "
            f"requested judge did not grade.{unasked} None of these is a pass; each has a note "
            "of its own.",
            anchor, (),
        ))
    return found


def _case_findings(case: CaseResult, location: Location, *, split: bool) -> list[_Finding]:
    label = f"{case.suite}/{case.case_id}"
    identity = (case.suite, case.case_id)
    found: list[_Finding] = []

    def add(rule: str, level: str, message: str, *more: str) -> None:
        found.append(_Finding(rule, level, f"{label}: {message}", location, (*identity, *more)))

    failed: dict[tuple[str, str], list[Any]] = {}
    for result, check in graded_failures(case.results):
        failed.setdefault((result.evaluator, check.name), []).append(check)
    for (evaluator, name), checks in failed.items():
        # `_LEVELS` lists the severities worst first.
        worst = min(checks, key=lambda c: list(_LEVELS).index(c.severity))
        times = f" ({len(checks)} times)" if len(checks) > 1 else ""
        # The rule id stays the check's, so a finding on wording groups with the same check's
        # others; the message says what the verdict rests on.
        prefix = f"{READ_LABEL} " if any(c.read_from_text for c in checks) else ""
        add(
            f"{evaluator}.{name}",
            _LEVELS[worst.severity],
            f"{prefix}{evaluator}.{name} failed{times}. {worst.detail}".rstrip(),
        )

    if case.error is not None:
        add("askback/case-error", "error", f"the case could not be run. {case.error}")
    elif case.unmeasured is not None:
        add(
            "askback/case-unmeasured", "note",
            f"unmeasured, neither passed nor failed. {case.unmeasured}",
        )
    elif not case.passed and not failed:
        add("askback/case-not-passed", "warning", "the case did not pass.")
    elif case.passed and not any(r.checks for r in case.results if not r.skipped):
        add("askback/no-check-ran", "note", "no check ran, so nothing was measured.")

    unmeasured: dict[tuple[str, str], list[str]] = {}
    declared: set[tuple[str, str]] = set()
    for result in case.results:
        declared.update((result.evaluator, name) for name in result.declared_not_run)
        for name, reason in result.unmeasured.items():
            unmeasured.setdefault((result.evaluator, name), []).append(reason)
    for (evaluator, name), reasons in unmeasured.items():
        kind = ""
        if split:
            kind = " (declared)" if (evaluator, name) in declared else " (ambient)"
        times = f" ({len(reasons)} times)" if len(reasons) > 1 else ""
        add(
            f"unmeasured/{evaluator}.{name}", "note",
            f"{evaluator}.{name}{kind} was not measured{times}. {'; '.join(dict.fromkeys(reasons))}",
        )
    if case.passed:
        for sample in case.samples:
            if sample.unmeasured is not None:
                add(
                    "askback/sample-unmeasured", "note",
                    f"sample {sample.index} was not measured. {sample.unmeasured}",
                    str(sample.index),
                )
    # One per evaluator, whichever of its samples fell back first.
    for evaluator, why in {r.evaluator: r.degraded for r in case.degraded_results}.items():
        add(
            "askback/judge-degraded", "note",
            f"{evaluator} was graded by a fallback, not the judge asked for. {why}",
            evaluator,
        )
    return found


def _rule(finding: _Finding) -> dict[str, Any]:
    rule = finding.rule
    if rule.startswith("unmeasured/"):
        about = f"The check {rule.removeprefix('unmeasured/')} was not measured. Not a pass."
    elif rule.startswith("gate/"):
        about = f"The run gate {rule.removeprefix('gate/')} did not pass."
    elif rule.startswith("askback/"):
        about = f"{rule.removeprefix('askback/').replace('-', ' ').capitalize()}."
    else:
        about = f"The check {rule} failed."
    return {
        "id": rule,
        "shortDescription": {"text": about},
        "fullDescription": {"text": about},
        "help": {"text": f"{about} Open the case at this location, and the run's JSON report."},
        "defaultConfiguration": {"level": finding.level},
    }


def _physical(location: Location) -> dict[str, Any]:
    return {
        "physicalLocation": {
            "artifactLocation": {"uri": location.uri},
            "region": {
                "startLine": location.line,
                "startColumn": 1,
                "endLine": location.line,
                "endColumn": location.end_column,
            },
        }
    }


__all__ = ["Location", "locate_cases", "render_sarif", "write_sarif"]
