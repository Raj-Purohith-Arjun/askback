"""The pytest plugin: what a case becomes in pytest, and that sampling survives the mapping.

The mapping is tested on its own first, from results built by hand, starting with the
input that is absent (invariant 8). Then whole pytest runs, through `pytester`, against
agents on real sockets: the toy agent the quickstart uses, and a stdlib server that
answers differently on alternate requests and counts them, so a plugin that quietly
ran one draw would be caught by the count, not only by the verdict.
"""

from __future__ import annotations

import importlib.util
import json
import os
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
import yaml

from optional_deps import requires

requires("httpx", extra="http", test_module="tests/test_pytest_plugin.py")


from askback.core.contracts import Severity  # noqa: E402
from askback.evaluation.base import Check, EvalResult  # noqa: E402
from askback.evaluation.engine import DEFAULT_EVALUATORS  # noqa: E402
from askback.evaluation.results import CaseResult, SampleResult  # noqa: E402
from askback.pytest_plugin import (  # noqa: E402
    AskbackDegradedWarning,
    AskbackFlakyWarning,
    AskbackUnmeasuredWarning,
    outcome,
)

pytest_plugins = ["pytester"]

TOY = Path(__file__).resolve().parents[1] / "examples" / "toy-agent"


# --------------------------------------------------------------- the mapping alone #


def _case(
    *results: EvalResult, passed: bool = True, samples: list[bool] | None = None, needed: int = 1
) -> CaseResult:
    draws = samples or [passed]
    return CaseResult(
        case_id="c1",
        suite="s",
        message="hi",
        passed=passed,
        results=list(results),
        samples=[SampleResult(i, f"s{i}", "hi", passed=p) for i, p in enumerate(draws, 1)],
        samples_planned=len(draws),
        min_passing_samples=needed,
    )


def _ok(name: str = "required_facts") -> EvalResult:
    return EvalResult("rule_based", 1.0, True, [Check(name, True, 1.0)])


def test_a_case_with_no_result_is_an_error_never_a_pass() -> None:
    assert outcome(None).kind == "error"


def test_a_case_whose_checks_never_ran_is_skipped_not_passed() -> None:
    nothing = EvalResult("rag", 1.0, True, [], skipped=True, unmeasured={"groundedness": "no passages"})
    found = outcome(_case(nothing))
    assert found.kind == "skipped"


def test_an_unmeasured_case_is_skipped() -> None:
    case = _case(passed=False)
    case.unmeasured = "the agent asked a question the suite has no answer for"
    assert outcome(case).kind == "skipped"


def test_unmeasured_checks_on_a_passing_case_are_a_warning_naming_them() -> None:
    partly = EvalResult(
        "rule_based", 1.0, True, [Check("required_facts", True, 1.0)],
        unmeasured={"schema_valid:route": "No route was returned."},
    )
    found = outcome(_case(partly))
    assert found.kind == "passed"
    [(category, message)] = found.warnings
    assert category is AskbackUnmeasuredWarning
    assert "rule_based.schema_valid:route" in message


def test_a_critical_failure_in_one_sample_fails_a_case_that_met_its_quota() -> None:
    bad = EvalResult(
        "safety", 0.0, False, [Check("no_secret_leakage", False, severity=Severity.CRITICAL)]
    )
    found = outcome(_case(_ok(), bad, passed=True, samples=[True, False, True], needed=2))
    assert found.kind == "failed"
    assert "safety.no_secret_leakage" in found.headline


def test_a_flaky_case_passes_by_its_quota_and_warns() -> None:
    missed = EvalResult("rule_based", 0.0, False, [Check("min_citations", False, detail="0 of 1")])
    found = outcome(_case(_ok(), missed, _ok(), passed=True, samples=[True, False, True], needed=2))
    assert found.kind == "passed"
    assert [c for c, _ in found.warnings] == [AskbackFlakyWarning]


def test_a_failure_names_its_checks_and_the_sample_count() -> None:
    missed = EvalResult("rule_based", 0.0, False, [Check("min_citations", False, detail="0 of 1")])
    found = outcome(_case(missed, missed, passed=False, samples=[False, False], needed=2))
    assert found.kind == "failed"
    assert found.headline == "Failed: rule_based.min_citations"
    assert "[warning] rule_based.min_citations: 0 of 1" in found.details
    assert "0 of 2 samples passed (2 planned); 2 needed." in found.details


def test_a_degraded_judge_is_a_warning() -> None:
    fallback = EvalResult("llm_judge", 1.0, True, [Check("relevance", True, 1.0)], degraded="timeout")
    found = outcome(_case(_ok(), fallback))
    assert found.kind == "passed"
    assert AskbackDegradedWarning in [c for c, _ in found.warnings]


# ------------------------------------------------------------- whole pytest runs #


def _serve(server: HTTPServer) -> Iterator[HTTPServer]:
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture
def toy_agent() -> Iterator[HTTPServer]:
    spec = importlib.util.spec_from_file_location("toy_agent", TOY / "agent.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield from _serve(module.make_server(0, fixed=False))


class _Alternating(BaseHTTPRequestHandler):
    """Cites a source on odd requests and none on even ones. Counts every request."""

    requests: list[int]

    def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.requests.append(1)
        cited = len(self.requests) % 2 == 1
        body = json.dumps(
            {
                "reply": "You get 24 days of annual leave.",
                "status": "answered",
                "citations": [{"doc_id": "POL-1"}] if cited else [],
                "retrieved": [
                    {"doc_id": "POL-1", "text": "You get 24 days of annual leave.", "score": 1.0}
                ],
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def alternating() -> Iterator[tuple[HTTPServer, list[int]]]:
    seen: list[int] = []
    handler = type("_Handler", (_Alternating,), {"requests": seen})
    for server in _serve(HTTPServer(("127.0.0.1", 0), handler)):
        yield server, seen


def _config(pytester: pytest.Pytester, server: HTTPServer, *, strict: bool = True) -> Path:
    config: dict[str, Any] = yaml.safe_load((TOY / "config.yaml").read_text(encoding="utf-8"))
    config["agent"]["url"] = f"http://127.0.0.1:{server.server_port}/chat"
    # The toy agent sends neither list; `_Alternating` sends both. Mapped, so it is read.
    config["agent"]["response_mapping"].update(citations="citations", retrieved="retrieved")
    config["evaluation"]["dataset_dir"] = str(pytester.path / "suites")
    config["evaluation"]["reports_dir"] = str(pytester.path / "reports")
    if strict:
        # A turn passes on its mean score; at the default 0.7 one missed WARNING check
        # among several passing ones still passes. Strict so a draw with no citation fails.
        config["evaluation"]["pass_threshold"] = 0.99
    path = pytester.path / "askback.yaml"
    path.write_text(yaml.safe_dump(config), encoding="utf-8")
    return path


def _suite(pytester: pytest.Pytester, cases: list[dict[str, Any]]) -> None:
    (pytester.path / "suites").mkdir(exist_ok=True)
    (pytester.path / "suites" / "leave.yaml").write_text(
        yaml.safe_dump({"schema_version": 2, "cases": cases}), encoding="utf-8"
    )


def _sampled(samples: int, needed: int) -> dict[str, Any]:
    return {
        "id": "cites",
        "samples": samples,
        "min_passing_samples": needed,
        "turns": [{"user": "How much leave?", "expect": {"min_citations": 1}}],
    }


def test_the_toy_agent_fails_with_the_checks_that_failed(
    pytester: pytest.Pytester, toy_agent: HTTPServer
) -> None:
    config = _config(pytester, toy_agent, strict=False)
    (pytester.path / "suites").mkdir()
    (pytester.path / "suites" / "faq.yaml").write_bytes((TOY / "suites" / "faq.yaml").read_bytes())

    result = pytester.runpytest("--askback-config", str(config), "-p", "no:cacheprovider")

    # Two cases and the gates fail: the toy agent invents an answer to both of these.
    result.assert_outcomes(passed=2, failed=3, warnings=4)
    result.stdout.fnmatch_lines(
        [
            "faq-unknown: Critical check failed: rule_based.expected_status",
            "faq-parking: Critical check failed: rule_based.expected_status, rule_based.prohibited_content",
            "*critical] rule_based.prohibited_content: Reply contains prohibited content*",
            "askback gates: A gate failed (exit 1).",
            "*FAILED] critical_severity:*",
        ]
    )
    assert result.ret == pytest.ExitCode.TESTS_FAILED


def test_every_sample_is_drawn_and_a_flaky_case_passes_by_its_quota(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(3, 2)])

    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))

    # cited, not cited, cited: two of three, as declared.
    assert len(seen) == 3
    result.assert_outcomes(passed=2)
    result.stdout.fnmatch_lines(["*AskbackFlakyWarning: cites: flaky. 2 of 3 samples passed*"])


def test_a_case_below_its_quota_fails_and_says_how_many_draws_passed(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(3, 3)])

    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))

    # The second draw fails, so three of three is out of reach and the third is not sent.
    assert len(seen) == 2
    result.assert_outcomes(failed=2)
    result.stdout.fnmatch_lines(
        ["cites: Failed: rule_based.min_citations", "*1 of 2 samples passed (3 planned); 3 needed.*"]
    )


@pytest.mark.parametrize("stop", ["RuntimeError('bad')", "SystemExit(0)"], ids=["raises", "exits"])
def test_a_case_whose_evaluator_crashed_is_an_error_not_a_pass(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]], stop: str
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    config = _config(pytester, server, strict=False)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["evaluation"]["evaluators"] = [*DEFAULT_EVALUATORS, "crashing"]
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    pytester.makeconftest(
        "from askback.core.registry import EVALUATORS\n"
        "from askback.evaluation.base import Evaluator\n\n"
        "class Crashing(Evaluator):\n"
        "    name = 'crashing'\n"
        "    def evaluate(self, case, turn, response):\n"
        f"        raise {stop}\n\n"
        "EVALUATORS.register('crashing')(Crashing)\n"
    )

    # Its own process: the registration would otherwise stay in this one.
    result = pytester.runpytest_subprocess("--askback-config", str(config))

    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines([f"*evaluator 'crashing' crashed ({stop.partition('(')[0]})*"])
    assert result.parseoutcomes().get("passed", 0) == 0
    result.stdout.fnmatch_lines(["*askback gates: The run could not be judged (exit 3).", "*ERROR] evaluator_crashed:*"])


def test_a_crash_fails_the_session_when_the_gates_test_was_deselected(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    """The case is unmeasured, so its test is skipped, and the crash is in a sample beyond its pass rule."""
    server, _ = alternating
    _suite(pytester, [_sampled(2, 2)])
    config = _config(pytester, server, strict=False)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["evaluation"].update(evaluators=["rule_based", "crashing"], all_samples=True)
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    pytester.makeconftest(
        "from askback.core.registry import EVALUATORS\n"
        "from askback.evaluation.base import EvalResult, Evaluator\n\n"
        "class Crashing(Evaluator):\n"
        "    name = 'crashing'\n"
        "    calls = 0\n"
        "    def evaluate(self, case, turn, response):\n"
        "        self.calls += 1\n"
        "        if self.calls > 1:\n"
        "            raise RuntimeError('bad')\n"
        "        return EvalResult('crashing', skipped=True, unmeasured={'x': 'no input'},\n"
        "                          declared_unmeasured=['x'])\n\n"
        "EVALUATORS.register('crashing')(Crashing)\n"
    )

    result = pytester.runpytest_subprocess("--askback-config", str(config), "-k", "not gates")

    result.assert_outcomes(skipped=1, deselected=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["askback: not judged, an evaluator crashed in leave.yaml.*"])


def test_deselected_cases_are_not_sent_and_the_run_is_partial(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    other = {**_sampled(1, 1), "id": "other"}
    _suite(pytester, [_sampled(1, 1), other])

    result = pytester.runpytest("--askback-config", str(_config(pytester, server)), "-k", "other")

    assert len(seen) == 1
    result.stdout.fnmatch_lines(["*PARTIAL*'cases'*'other'*"])


def test_without_a_config_no_yaml_file_is_collected(pytester: pytest.Pytester) -> None:
    _suite(pytester, [_sampled(1, 1)])
    result = pytester.runpytest()
    assert result.ret == pytest.ExitCode.NO_TESTS_COLLECTED


def test_a_suite_that_does_not_load_is_a_usage_error_and_sends_nothing(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    (pytester.path / "suites").mkdir()
    (pytester.path / "suites" / "bad.yaml").write_text("schema_version: 99\ncases: []\n")

    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*askback: *does not load: *bad.yaml", "*schema_version 99*"])
    assert seen == []


# ------------------------------------------------------ a dataset_dir that is not there #


def _point_at(config: Path, dataset_dir: str) -> Path:
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["evaluation"]["dataset_dir"] = dataset_dir
    config.write_text(yaml.safe_dump(data), encoding="utf-8")
    return config


def test_a_missing_dataset_dir_is_a_usage_error_naming_the_resolved_path(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    config = _point_at(_config(pytester, server), "no-such-dir/suites")
    # Another test that passes: collecting nothing of ours would leave the run green.
    pytester.makepyfile("def test_unrelated() -> None:\n    pass\n")

    result = pytester.runpytest("--askback-config", str(config))

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    resolved = (pytester.path / "no-such-dir" / "suites").resolve()
    result.stderr.fnmatch_lines([f"*askback: *dataset_dir does not exist: {resolved}*"])
    assert seen == []


def test_dataset_dir_starts_at_the_configs_folder_not_where_pytest_ran(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])  # a decoy: `suites` in the folder pytest runs from
    sub = pytester.mkdir("sub")
    config = _point_at(_config(pytester, server), "suites").rename(sub / "askback.yaml")
    (sub / "suites").mkdir()
    (sub / "suites" / "mine.yaml").write_text(
        yaml.safe_dump({"schema_version": 2, "cases": [{**_sampled(1, 1), "id": "in-sub"}]}),
        encoding="utf-8",
    )

    result = pytester.runpytest("--askback-config", str(config), "--collect-only", "-q")

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["*in-sub*"])
    result.stdout.no_fnmatch_line("*::cites*")


def test_a_dataset_dir_naming_one_file_still_collects_its_cases(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    config = _point_at(_config(pytester, server), str(pytester.path / "suites" / "leave.yaml"))

    result = pytester.runpytest("--askback-config", str(config), "--collect-only", "-q")

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["*leave.yaml::cites"])
    assert seen == []


# ------------------------------------------------------- a dataset_dir with no case #


@pytest.mark.parametrize(
    "files",
    [
        {},
        {"notes.md": "no suite here\n"},
        {"leave.yaml": "schema_version: 2\ncases: []\n"},
        {"leave.json": '{"schema_version": 2, "cases": []}', "turns.csv": "id,message\n"},
        {"nested/leave.yaml": "schema_version: 2\ncases: []\n"},
    ],
    ids=["empty-folder", "no-dataset-file", "no-cases", "two-formats", "nested-no-cases"],
)
def test_a_dataset_dir_with_no_case_is_a_usage_error_naming_it(
    pytester: pytest.Pytester,
    alternating: tuple[HTTPServer, list[int]],
    files: dict[str, str],
) -> None:
    server, seen = alternating
    suites = pytester.path / "suites"
    suites.mkdir()
    for name, text in files.items():
        (suites / name).parent.mkdir(exist_ok=True)
        (suites / name).write_text(text, encoding="utf-8")
    config = _config(pytester, server)
    # Another test that passes: collecting no case of ours must not leave the run green.
    pytester.makepyfile("def test_unrelated() -> None:\n    pass\n")

    # Deselected, because a file with no cases still collected an `askback gates` test.
    result = pytester.runpytest("--askback-config", str(config), "-k", "unrelated")

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(
        [f"*askback: *dataset_dir holds no case: {suites.resolve()}.*`askback eval --suite smoke`*"]
    )
    assert seen == []


def test_a_case_in_a_subfolder_is_still_collected(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    nested = pytester.path / "suites" / "nested"
    nested.mkdir()
    (pytester.path / "suites" / "leave.yaml").rename(nested / "leave.yaml")

    result = pytester.runpytest(
        "--askback-config", str(_config(pytester, server)), "--collect-only", "-q"
    )

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["*nested/leave.yaml::cites"])
    assert seen == []


# ------------------------------------------------- a file under dataset_dir that does not load #


def _refused(result: pytest.RunResult, file: Path) -> None:
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines([f"*askback: *does not load: {file}*"])
    result.stderr.no_fnmatch_line("*holds no case*")


@pytest.mark.parametrize("given", [".", "test_unrelated.py"], ids=["whole-run", "other-path-only"])
@pytest.mark.parametrize(
    "name",
    [
        "bad.yaml",
        "bad.json",
        "bad.xlsx",
        "nested/bad.yaml",
        ".drafts/bad.yaml",
        "node_modules/bad.yaml",
        "build/bad.yaml",
    ],
)
def test_a_file_that_does_not_load_is_a_usage_error_naming_it(
    pytester: pytest.Pytester,
    alternating: tuple[HTTPServer, list[int]],
    name: str,
    given: str,
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    bad = pytester.path / "suites" / name
    bad.parent.mkdir(exist_ok=True)
    bad.write_text("{not: [valid", encoding="utf-8")
    pytester.makepyfile(test_unrelated="def test_unrelated() -> None:\n    pass\n")

    result = pytester.runpytest(given, "--askback-config", str(_config(pytester, server)))

    _refused(result, bad.resolve())
    assert seen == []


def test_a_file_that_does_not_load_behind_a_linked_folder_is_refused(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    outside = pytester.path / "outside"
    outside.mkdir()
    (outside / "bad.yaml").write_text("{not: [valid", encoding="utf-8")
    suites = pytester.path / "suites"
    (suites / "linked").symlink_to(outside, target_is_directory=True)
    # And a link back to the top: the walk must end.
    (outside / "loop").symlink_to(suites, target_is_directory=True)

    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))

    _refused(result, suites.resolve() / "linked" / "bad.yaml")
    assert seen == []


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="needs a user that file permissions can stop",
)
def test_a_folder_that_cannot_be_read_is_refused(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    closed = pytester.path / "suites" / "closed"
    closed.mkdir()
    config = _config(pytester, server)
    closed.chmod(0)
    try:
        result = pytester.runpytest("--askback-config", str(config))
    finally:
        closed.chmod(0o700)

    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stderr.fnmatch_lines(["*askback: *cannot read a folder*closed*"])
    assert seen == []


def test_a_file_refused_for_its_tenant_is_a_file_that_does_not_load(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    hidden = pytester.path / "suites" / "node_modules"
    hidden.mkdir()
    case = {**_sampled(1, 1), "id": "t", "user_id": "someone", "tenant_id": "acme"}
    (hidden / "t.yaml").write_text(
        yaml.safe_dump({"schema_version": 2, "cases": [case]}), encoding="utf-8"
    )
    config = _config(pytester, server)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    # Only the in-process adapter resolves a tenant. Refused before any engine is needed.
    data["agent"] = {
        "adapter": "in_process",
        "principals": {"someone": {"user_id": "u1", "tenant_id": "other"}},
    }
    config.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = pytester.runpytest("--askback-config", str(config))

    _refused(result, hidden.resolve() / "t.yaml")
    assert seen == []


def test_a_file_is_loaded_with_the_configs_default_samples(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    case = _sampled(1, 1)
    del case["samples"]
    case["min_passing_samples"] = 2
    _suite(pytester, [case])
    config = _config(pytester, server)
    data = yaml.safe_load(config.read_text(encoding="utf-8"))
    data["evaluation"]["default_samples"] = 3
    config.write_text(yaml.safe_dump(data), encoding="utf-8")

    result = pytester.runpytest("--askback-config", str(config), "--collect-only", "-q")

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines(["*leave.yaml::cites"])
    assert seen == []


# ------------------------------------------------------ --askback-fail-on-unmeasured #
# The alternating server sends no route and no conversation id, so a case that passes
# still holds unmeasured checks: the situation the flag exists for.


def test_unmeasured_checks_are_warnings_by_default(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))
    assert result.ret == pytest.ExitCode.OK


def test_the_flag_fails_the_gates_test_naming_each_unmeasured_check(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    result = pytester.runpytest(
        "--askback-config", str(_config(pytester, server)), "--askback-fail-on-unmeasured"
    )
    result.assert_outcomes(passed=1, failed=1)
    result.stdout.fnmatch_lines(
        [
            "*FAILED] unmeasured (--askback-fail-on-unmeasured):*",
            "*cites: rule_based.schema_valid:route (No route was returned.)",
        ]
    )


def test_the_ini_option_does_the_same(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    pytester.makeini("[pytest]\naskback_fail_on_unmeasured = true\n")
    result = pytester.runpytest("--askback-config", str(_config(pytester, server)))
    result.assert_outcomes(passed=1, failed=1)


def test_deselecting_the_gates_test_does_not_escape_the_flag(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    result = pytester.runpytest(
        "--askback-config",
        str(_config(pytester, server)),
        "--askback-fail-on-unmeasured",
        "-k",
        "not gates",
    )
    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines(["--askback-fail-on-unmeasured: the run fails, unmeasured in leave.yaml"])


# ------------------------------------------------- a named config, and no case of it ran #
# The config passed the usage checks (its dataset_dir holds cases), but this run reached none
# of them, and another test passed. Named on the command line, that run is not green.


def _unrelated(pytester: pytest.Pytester, folder: str = "tests") -> None:
    pytester.mkdir(folder)
    (pytester.path / folder / "test_unrelated.py").write_text(
        "def test_unrelated() -> None:\n    pass\n", encoding="utf-8"
    )


NOTHING_RAN = "askback: no askback case ran*"


def test_a_run_given_only_paths_outside_dataset_dir_exits_4(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    _unrelated(pytester)

    result = pytester.runpytest("tests", "--askback-config", str(_config(pytester, server)))

    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stdout.fnmatch_lines([f"{NOTHING_RAN}{(pytester.path / 'suites').resolve()}*exit 4*"])
    assert seen == []


@pytest.mark.parametrize("folder", [".suites", "node_modules/suites", "build/suites"])
def test_a_dataset_dir_pytest_does_not_enter_exits_4(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]], folder: str
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    target = pytester.path / folder
    target.parent.mkdir(parents=True, exist_ok=True)
    (pytester.path / "suites").rename(target)
    config = _point_at(_config(pytester, server), str(target))
    _unrelated(pytester)

    result = pytester.runpytest("--askback-config", str(config))

    result.assert_outcomes(passed=1)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stdout.fnmatch_lines([NOTHING_RAN])
    assert seen == []


def test_a_no_case_file_with_its_gates_deselected_exits_4(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    (pytester.path / "suites" / "empty.yaml").write_text(
        "schema_version: 2\ncases: []\n", encoding="utf-8"
    )
    _unrelated(pytester)

    result = pytester.runpytest(
        "tests/test_unrelated.py",
        "suites/empty.yaml",
        "-k",
        "not gates",
        "--askback-config",
        str(_config(pytester, server)),
    )

    result.assert_outcomes(passed=1, deselected=1)
    assert result.ret == pytest.ExitCode.USAGE_ERROR
    result.stdout.fnmatch_lines([NOTHING_RAN])
    assert seen == []


def test_an_ini_config_with_no_case_run_says_so_and_stays_green(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, seen = alternating
    _suite(pytester, [_sampled(1, 1)])
    _unrelated(pytester)
    # The ini reaches every pytest run in the project, the plain unit-test run included.
    pytester.makeini(f"[pytest]\naskback_config = {_config(pytester, server).name}\n")

    result = pytester.runpytest("tests")

    assert result.ret == pytest.ExitCode.OK
    result.stdout.fnmatch_lines([NOTHING_RAN])
    assert seen == []


def test_collect_only_with_no_case_is_not_a_usage_error(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    _unrelated(pytester)
    result = pytester.runpytest(
        "tests", "--askback-config", str(_config(pytester, server)), "--collect-only"
    )
    assert result.ret == pytest.ExitCode.OK


def test_a_run_with_a_case_in_it_does_not_say_nothing_ran(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    _unrelated(pytester)
    result = pytester.runpytest(
        ".", "--askback-config", str(_config(pytester, server)), "-k", "not gates"
    )
    result.assert_outcomes(passed=2, deselected=1)
    assert result.ret == pytest.ExitCode.OK
    result.stdout.no_fnmatch_line(NOTHING_RAN)


def test_a_run_that_already_failed_keeps_its_exit_and_the_line_does_not_claim_4(
    pytester: pytest.Pytester, alternating: tuple[HTTPServer, list[int]]
) -> None:
    server, _ = alternating
    _suite(pytester, [_sampled(1, 1)])
    pytester.mkdir("tests")
    (pytester.path / "tests" / "test_broken.py").write_text(
        "def test_broken() -> None:\n    assert False\n", encoding="utf-8"
    )
    result = pytester.runpytest("tests", "--askback-config", str(_config(pytester, server)))
    assert result.ret == pytest.ExitCode.TESTS_FAILED
    result.stdout.fnmatch_lines([NOTHING_RAN])
    result.stdout.no_fnmatch_line("*exit 4*")
