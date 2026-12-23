"""SARIF: a reader of the alerts must not think the agent cleaner than the run showed.

Invariants 1 and 4.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from askback import AppConfig, gate
from askback.cli import main
from askback.core.contracts import Severity
from askback.evaluation.base import Check, EvalResult
from askback.evaluation.gates import GateVerdict
from askback.evaluation.results import CaseResult, RunReport
from askback.reporting import Location, locate_cases, render_sarif, write_reports
from optional_deps import requires

ROOT = Path(__file__).resolve().parents[1]
#: The OASIS schema, unmodified. Source and terms: tests/data/README.md
SCHEMA = ROOT / "tests" / "data" / "sarif-schema-2.1.0.json"
PASSED = (GateVerdict(gate="pass_rate", passed=True, exit_code=0, reason="met."),)
OK = Check(name="required_facts", passed=True, score=1.0)
LEAK = Check(
    name="no_secret_leakage", passed=False, severity=Severity.CRITICAL, detail="a key was sent"
)


def case(case_id: str = "c1", **fields: object) -> CaseResult:
    values: dict[str, object] = {"suite": "golden", "message": "q", "passed": True, "score": 1.0}
    values.update(fields)
    return CaseResult(case_id=case_id, **values)  # type: ignore[arg-type]  # test shorthand


def result(*checks: Check, **fields: object) -> EvalResult:
    return EvalResult(evaluator="rag", checks=list(checks), **fields)  # type: ignore[arg-type]


def run(*cases: CaseResult, **fields: object) -> RunReport:
    return RunReport(run_id="r1", cases=list(cases), selection={}, **fields)  # type: ignore[arg-type]


def findings(
    report: RunReport,
    gates: tuple[GateVerdict, ...] | None = PASSED,
    locations: dict[tuple[str, str], Location] | None = None,
) -> list[dict[str, Any]]:
    document = json.loads(render_sarif(report, gates, locations))
    results: list[dict[str, Any]] = document["runs"][0]["results"]
    return results


def levels(results: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return sorted((r["ruleId"], r["level"]) for r in results)


class TestUnmeasuredIsVisible:
    def test_unmeasured_checks_are_notes_and_their_total_is_a_warning(self) -> None:
        unmeasured = result(
            OK,
            unmeasured={"groundedness": "no passages", "recall": "none"},
            declared_unmeasured=["recall"],
        )
        results = findings(run(case(results=[unmeasured, unmeasured]), declared_split=True))

        assert levels(results) == [
            ("askback/unmeasured-total", "warning"),
            ("unmeasured/rag.groundedness", "note"),
            ("unmeasured/rag.recall", "note"),
        ]
        total = next(r for r in results if r["ruleId"] == "askback/unmeasured-total")
        said = total["message"]["text"]
        assert "2 declared check(s)" in said
        assert "2 ambient check(s), run unasked, not measured" in said

    @pytest.mark.parametrize(
        ("fields", "rule"),
        [
            ({"passed": False, "unmeasured": "why"}, "askback/case-unmeasured"),
            ({"passed": True}, "askback/no-check-ran"),
            ({"passed": False}, "askback/case-not-passed"),
            ({"passed": False, "error": "refused"}, "askback/case-error"),
        ],
    )
    def test_a_case_with_no_failing_check_is_still_a_result(
        self, fields: dict[str, object], rule: str
    ) -> None:
        assert rule in [r["ruleId"] for r in findings(run(case(**fields)))]

    def test_a_degraded_judge_is_a_result(self) -> None:
        fell_back = EvalResult(evaluator="llm_judge", checks=[OK], degraded="timed out")

        results = findings(run(case(results=[fell_back, fell_back])))

        assert levels(results) == [
            ("askback/judge-degraded", "note"),
            ("askback/unmeasured-total", "warning"),
        ]

    def test_a_clean_measured_run_has_no_result(self) -> None:
        assert findings(run(case(results=[result(OK)]))) == []


class TestFindings:
    def test_severity_becomes_level_and_a_repeated_check_is_one_result(self) -> None:
        checks = [
            LEAK,
            Check(name="tone", passed=False, severity=Severity.WARNING),
            Check(name="length", passed=False, severity=Severity.INFO),
        ]
        failed = case(passed=False, results=[result(*checks), result(*checks)])

        results = findings(run(failed))

        assert levels(results) == [
            ("rag.length", "note"),
            ("rag.no_secret_leakage", "error"),
            ("rag.tone", "warning"),
        ]
        assert "(2 times)" in results[0]["message"]["text"]

    def test_every_result_and_rule_has_what_code_scanning_requires(self) -> None:
        report = run(
            case("a", results=[result(LEAK, unmeasured={"x": "y"})], passed=False),
            case("b", passed=False, error="boom"),
            incomplete={"reason": "budget", "cases_run": 2, "cases_planned": 9},
        )
        document = json.loads(render_sarif(report))
        (only,) = document["runs"]
        rules = {r["id"]: r for r in only["tool"]["driver"]["rules"]}

        assert document["version"] == "2.1.0" and only["results"]
        for rule in rules.values():
            for key in ("shortDescription", "fullDescription", "help"):
                assert rule[key]["text"]
        for each in only["results"]:
            assert each["ruleId"] in rules and each["message"]["text"]
            physical = each["locations"][0]["physicalLocation"]
            assert physical["artifactLocation"]["uri"]
            assert set(physical["region"]) == {"startLine", "startColumn", "endLine", "endColumn"}

    def test_the_fingerprint_follows_the_case_and_not_the_line(self) -> None:
        report = run(
            case("a", passed=False, results=[result(LEAK)]),
            case("b", passed=False, results=[result(LEAK)]),
        )

        def prints(line: int) -> list[str]:
            where = {("golden", c): Location("s.yaml", line, 9) for c in ("a", "b")}
            return [
                r["partialFingerprints"]["primaryLocationLineHash"]
                for r in findings(report, PASSED, where)
            ]

        assert len(set(prints(3))) == 2, "two cases on one line are two alerts"
        assert prints(3) == prints(40), "a case that moved is the same alert"

    def test_a_case_whose_file_is_unknown_is_still_reported(self) -> None:
        (only,) = findings(run(case(passed=False, results=[result(LEAK)])))

        uri = only["locations"][0]["physicalLocation"]["artifactLocation"]["uri"]
        assert uri == "askback-unlocated/golden"


class TestRunAndGates:
    def test_a_failed_gate_is_a_result_and_a_met_one_is_not(self) -> None:
        report = run(case("a", results=[result(OK)]), case("b", passed=False, unmeasured="why"))
        decision = gate(report, AppConfig.from_mapping({"evaluation": {"suite_pass_rate": 0.8}}))

        rules = [r["ruleId"] for r in findings(report, decision.verdicts)]

        assert "gate/pass_rate" in rules and "gate/critical_severity" not in rules

    @pytest.mark.parametrize(
        "name",
        ["pass_rate", "suite_floor", "baseline", "critical_severity", "judge_degraded"],
    )
    def test_each_gate_that_fails_is_an_error(self, name: str) -> None:
        failed = GateVerdict(gate=name, passed=False, exit_code=1, reason="no.")

        assert levels(findings(run(case(results=[result(OK)])), (failed,))) == [
            (f"gate/{name}", "error")
        ]

    def test_an_unchecked_floor_is_a_note(self) -> None:
        unchecked = GateVerdict(
            gate="suite_floor", passed=False, exit_code=0, reason="left out.", unchecked=True
        )

        assert levels(findings(run(case(results=[result(OK)])), (unchecked,))) == [
            ("gate/suite_floor", "note")
        ]

    @pytest.mark.parametrize("gates", [None, ()])
    def test_a_file_without_gate_verdicts_says_so(
        self, gates: tuple[GateVerdict, ...] | None
    ) -> None:
        assert levels(findings(run(case(results=[result(OK)])), gates)) == [
            ("gate/not-evaluated", "error")
        ]

    @pytest.mark.parametrize("selection", [{"tags": ["x"]}, None])
    def test_a_subset_says_so(self, selection: dict[str, list[str]] | None) -> None:
        report = run(case(results=[result(OK)]))
        report.selection = selection

        assert [r["ruleId"] for r in findings(report)] == ["askback/partial-run"]

    def test_a_run_past_the_github_limit_says_what_is_not_shown(self) -> None:
        many = result(OK, unmeasured={f"check{n}": "none" for n in range(5_001)})

        first = findings(run(case(results=[many])))[0]

        assert first["ruleId"] == "askback/truncated" and first["level"] == "error"

    @pytest.mark.parametrize("mode", ["ci", "metrics_only"])
    def test_the_file_is_redacted(self, tmp_path: Path, mode: str) -> None:
        private = "jane.doe@example.com"
        check = Check(name="required_facts", passed=False, detail=f"wrote to {private}")
        report = run(case(
            passed=False,
            error=f"boom {private}",
            results=[result(check, unmeasured={"groundedness": f"asked {private}"})],
        ))

        path = write_reports(
            report, tmp_path, formats=("sarif",), redaction=mode, gates=PASSED
        )["sarif"]

        text = path.read_text(encoding="utf-8")
        assert path.name == "r1.sarif" and private not in text


class TestLocations:
    @pytest.mark.parametrize(
        "dataset", ["src/askback/demo/suites", "examples/hr/datasets"]
    )
    def test_every_shipped_case_is_found_at_the_line_that_declares_it(self, dataset: str) -> None:
        found = locate_cases(ROOT / dataset)

        assert found
        for (_, case_id), where in found.items():
            assert where.uri.startswith(f"{dataset}/"), "relative to the repository root"
            line = (ROOT / where.uri).read_text(encoding="utf-8-sig").split("\n")[where.line - 1]
            assert case_id in line, (where, line)
            assert where.end_column == len(line.rstrip("\r")) + 1

    def test_an_id_that_prefixes_another_is_not_confused(self, tmp_path: Path) -> None:
        suite = tmp_path / "s.yaml"
        suite.write_text(
            "schema_version: 2\ncases:\n"
            "  - id: a-long\n    turns: [{user: hi}]\n"
            "  - {id: a, turns: [{user: hi}]}\n",
            encoding="utf-8",
        )

        found = locate_cases(suite)

        assert (found[("s", "a-long")].line, found[("s", "a")].line) == (3, 5)

    def test_a_suite_outside_the_repository_does_not_write_its_directories(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        suite = tmp_path / "private-name" / "s.yaml"
        suite.parent.mkdir()
        suite.write_text(
            "schema_version: 2\ncases:\n  - {id: a, turns: [{user: hi}]}\n", encoding="utf-8"
        )
        monkeypatch.chdir(ROOT)

        (where,) = locate_cases(suite).values()

        assert where.uri == "askback-outside-repository/s.yaml"

    def test_a_suite_that_cannot_be_read_is_left_out_not_raised(self, tmp_path: Path) -> None:
        (tmp_path / "bad.yaml").write_text("cases: [", encoding="utf-8")

        assert locate_cases(tmp_path / "bad.yaml") == {}


def everything() -> RunReport:
    """One report that takes every branch the writer has."""
    unmeasured = result(OK, unmeasured={"groundedness": "no passages"})
    degraded = EvalResult(evaluator="llm_judge", checks=[OK], degraded="late")
    many = result(OK, unmeasured={f"check{n}": "none" for n in range(5_001)})
    return run(
        case("a", results=[unmeasured]),
        case("b", passed=False, results=[result(LEAK)]),
        case("c", suite="with space", passed=False, error='bad \x00 <tag> & "quote"'),
        case("d", passed=False, unmeasured="why"),
        case("e", results=[degraded]),
        case("f", passed=False),
        case("g"),
        case("h", results=[many]),
        incomplete={"reason": "budget", "cases_run": 8, "cases_planned": 9},
    )


class TestSchema:
    @staticmethod
    def _errors(document: dict[str, Any]) -> list[str]:
        jsonschema = requires("jsonschema", extra="dev", test_module="tests/test_sarif.py")
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        jsonschema.Draft4Validator.check_schema(schema)
        validator = jsonschema.Draft4Validator(schema)
        return [f"{list(e.path)}: {e.message}" for e in validator.iter_errors(document)]

    @pytest.mark.parametrize("decided", [False, True])
    def test_the_output_is_valid_against_the_official_schema(self, decided: bool) -> None:
        report = everything()
        verdicts, where = None, None
        if decided:
            report.incomplete = None
            report.selection = {"tags": ["x"]}
            floors = {"golden": 1.0, "absent": 1.0}
            config = AppConfig.from_mapping({"evaluation": {"suite_must_pass": floors}})
            verdicts = gate(report, config).verdicts
            where = {("golden", "a"): Location("suites/a%20b.yaml", 4, 12)}

        assert self._errors(json.loads(render_sarif(report, verdicts, where))) == []

    def test_what_the_command_writes_is_valid(self, tmp_path: Path) -> None:
        main([
            "eval", "--quiet", "--format", "sarif", "--reports-dir", str(tmp_path), "--name", "r",
        ])

        assert self._errors(json.loads((tmp_path / "r.sarif").read_text(encoding="utf-8"))) == []

    def test_the_schema_refuses_what_it_should(self) -> None:
        # Otherwise a validator that accepted anything would pass the tests above.
        good = json.loads(render_sarif(everything()))
        assert self._errors(good) == []

        for spoil in (
            lambda d: d.update(version="2.0.0"),
            lambda d: d["runs"][0]["results"][0].update(level="critical"),
            lambda d: d["runs"][0]["results"][0].pop("message"),
            lambda d: d["runs"][0].update(unknown=1),
        ):
            bad = json.loads(json.dumps(good))
            spoil(bad)
            assert self._errors(bad), "accepted a broken document"


#: Written apart from the writer's own pattern, so one mistake cannot satisfy both.
LOOKS_ABSOLUTE = re.compile(r"(?<![A-Za-z])[A-Za-z]:[\\/]|file:/|\\\\\w|(?<![\w./<-])/\w[\w.-]*/")


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, each in value.items():
            yield key
            yield from strings(each)
    elif isinstance(value, list):
        for each in value:
            yield from strings(each)
    elif isinstance(value, str):
        yield value


def absolute_paths(text: str) -> list[str]:
    document = json.loads(text)
    document.pop("$schema")
    return [s for s in strings(document) if LOOKS_ABSOLUTE.search(s)]


class TestNoAbsolutePath:
    PLANTED = (
        r"C:\Users\Jane Private\work\secret-dir\baseline.json",
        "C:/Users/Jane Private/work/notes.txt",
        r"C:\\Users\\Jane Private\\escaped\\in\\a\\repr.py",
        r"D:\Jane Private",
        r"\\fileserver\Jane Private\share\x.yaml",
        "/home/jane-private/project/baseline.json",
        "/Users/Jane Private/Library/cache.db",
        "file:///home/jane-private/x.py",
    )

    @pytest.mark.parametrize("path", PLANTED)
    def test_a_path_in_any_text_does_not_reach_the_file(self, path: str) -> None:
        said = f"could not open '{path}' (denied)"
        failed = Check(name="required_facts", passed=False, detail=said)
        report = run(
            case("a", passed=False, error=said),
            case("b", passed=False, unmeasured=said),
            case("c", passed=False, results=[result(failed, unmeasured={"x": said})]),
            case("d", results=[EvalResult(evaluator="llm_judge", checks=[OK], degraded=said)]),
            incomplete={"reason": said, "cases_run": 4, "cases_planned": 9},
            context={"judge": said},
        )
        report.selection = {"cases": [path]}
        gates = (GateVerdict(gate="baseline", passed=False, exit_code=3, reason=said),)

        text = render_sarif(report, gates)

        assert absolute_paths(text) == []
        assert "private" not in text.lower()
        assert "denied" in text, "the message around the path survives"

    @pytest.mark.parametrize("directory", [Path.home(), Path.cwd()])
    def test_this_machines_directories_go_even_unquoted(self, directory: Path) -> None:
        text = render_sarif(run(case(passed=False, error=f"nothing in {directory} to read")), PASSED)

        assert absolute_paths(text) == []
        assert str(directory) not in json.loads(text)["runs"][0]["results"][-1]["message"]["text"]

    def test_the_check_would_notice(self) -> None:
        for path in self.PLANTED:
            assert LOOKS_ABSOLUTE.search(path), path

    @pytest.mark.parametrize(
        "text",
        [
            "see https://example.com/a/b",
            "and/or 10/12/2026",
            "suites/a.yaml",
            "a </b> tag",
            "Missing: ['/which (policy|leave)|clarify|more detail/'].",
            "Missing: ['/days?/'].",
        ],
    )
    def test_what_is_not_a_path_is_left_alone(self, text: str) -> None:
        report = run(case(passed=False, error=text))

        (only,) = findings(report)

        assert only["message"]["text"].endswith(text)

    def test_the_command_writes_none_when_its_files_are_outside(
        self, tmp_path: Path
    ) -> None:
        # A baseline that is missing and a suite outside the repository: both name real
        # paths on this machine.
        suite = tmp_path / "Jane Private" / "mine.yaml"
        suite.parent.mkdir()
        suite.write_text(
            "schema_version: 2\ncases:\n  - id: a\n    turns: [{user: hi}]\n", encoding="utf-8"
        )

        code = main([
            "eval", "--quiet", "--format", "sarif", "--dataset", str(suite),
            "--reports-dir", str(tmp_path), "--name", "r",
            "--compare-baseline", "--baseline", str(suite.parent / "none.json"),
        ])
        text = (tmp_path / "r.sarif").read_text(encoding="utf-8")

        assert code == 3 and "gate/baseline" in text
        assert absolute_paths(text) == []
        assert "Jane Private" not in text and tmp_path.name not in text


def test_the_command_writes_located_findings(tmp_path: Path) -> None:
    code = main([
        "eval", "--quiet", "--format", "sarif", "--reports-dir", str(tmp_path), "--name", "run",
    ])
    only = json.loads((tmp_path / "run.sarif").read_text(encoding="utf-8"))["runs"][0]
    uris = {
        r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in only["results"]
    }

    assert code == 0
    # The demo leaves checks unmeasured, so a green run still has results.
    assert uris == {"src/askback/demo/suites/demo.yaml"}
