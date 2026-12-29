# Using askback from Python

> **A pass rate is not a verdict.** A run can pass 95% of its cases and still fail: one
> critical check is enough. It can pass while checks reached no verdict, for example because your
> agent did not send what they read. It can pass because you only ran a subset. `report.summary()["pass_rate"]`
> answers none of that. **Ask `gate()`.**

```python
from askback import evaluate, gate

report = evaluate("askback.yaml")                 # run and measure
decision = gate(report, "askback.yaml")           # decide

if not decision:
    for outcome in decision.gates.gates:
        print(outcome.status, outcome.reason)
    raise SystemExit(decision.exit_code)

print(f"passed; {decision.unmeasured_checks} checks could not be measured")
```

This is what `askback eval` does: the command calls these two functions and prints.

## `evaluate`

```python
evaluate(config, *, dataset=None, suites=None, tags=None, case_ids=None,
         adapter=None, engine=None, workers=None, run_id=None,
         on_start=None, on_case=None, all_samples=None) -> RunReport
```

| Argument | Meaning |
|---|---|
| `config` | **Required.** A path, an `AppConfig`, or `None` for `ASKBACK_CONFIG` and, without that, the built-in demo |
| `dataset` | a suite file or directory, instead of the config's `dataset_dir`. A relative one starts at the current folder |
| `suites`, `tags`, `case_ids` | narrow the run. Recorded as `report.selection` |
| `adapter` | your own adapter object, used instead of the one the config names. The config's `side_effecting_tools` still applies |
| `engine` | the in-process engine, for `agent.adapter: in_process` |
| `workers` | instead of `evaluation.parallel_workers` |
| `on_start` | called once with a `RunPlan` (`cases`, `suites`, `workers`, `judge`) before anything is sent |
| `on_case` | called with each finished case, **from worker threads** |
| `all_samples` | `True` or `False` instead of `evaluation.all_samples`; `None` (the default) keeps the config's. Sends every sample of a sampled case ([first-suite.md](first-suite.md#non-determinism-samples)) |

It prints nothing, never exits the process and writes no file. A case the agent fails to
answer is recorded on the report; a config, suite or selection that cannot be run raises
`AskbackError`.

**Writing a report** is separate: `askback.reporting.write_reports(report, directory,
redaction="ci")`. The report in memory is **not redacted**: it holds whole replies, which may
carry personal data. Do not log it or serialise it yourself.

## `gate`

```python
gate(report, config, *, compare_baseline=False, baseline=None, redaction=None,
     fail_on_unmeasured=False) -> Decision
```

Pass the same config you ran with. A relative `baseline` starts at the current folder. `gate` reads `report.selection`, so you never repeat the
filter; a report that does not record one (built with the runner directly, or written by an
earlier version) is refused.

### `Decision`

| Field | Meaning |
|---|---|
| `passed`, `bool(decision)` | `exit_code == 0` |
| `exit_code` | `0` passed, `1` a gate failed, `2` regression against the baseline, `3` the run could not be judged |
| `gates` | every gate with its `status`, `reason` and offending cases (redacted) |
| `partial`, `selection` | this is a verdict on a selection, and which |
| `critical_failures` | failed critical checks |
| `unmeasured_cases` | cases that could not be measured; none of them passed |
| `unmeasured_checks` | checks that reached no verdict; **a passing run can hold many** |
| `declared_unmeasured_checks`, `ambient_unmeasured_checks` | that total split by whether the case or config asked for the check; `None` for a report that did not record it |
| `regression`, `baseline_path` | the comparison, when asked for and made |
| `verdicts` | every gate behind `exit_code`, the baseline comparison included when asked for; pass it to `write_reports(..., gates=)` |
| `regression_skipped` | why a requested comparison was not made; `exit_code` is then `3` |

A comparison you ask for either happens or the run does not pass: with a baseline that is
absent or unreadable, `exit_code` is `3`, the run could not be judged, and
`regression_skipped` says why.

`fail_on_unmeasured=True` (added in 0.2.1; `askback eval --fail-on-unmeasured`) adds an
`unmeasured` gate: a run that would pass exits `1` if any check or case went unmeasured, or any
sample of a passing case did. A run already failing keeps its exit code, and an incomplete run
is not given the gate. It is off by default, because what an agent's API never sends is often
expected.

A run whose config still lists names under `agent.unconfirmed` cannot pass. It gets an
`unconfirmed_config` gate: exit `3` when no other gate exited `1`, exit `1` when another gate exited `1`.
`RunReport.unconfirmed` holds the names.

A run in which the reply on a graded turn matched the case's `unsettled_content`, and nothing the case
prohibits, cannot pass either. Nor can one in which a clarifying question on a graded turn matched
`unsettled_content` or `prohibited_content`. It gets an `unsettled_content` gate with the same two exit codes, listing the
cases to read. A reply left unmeasured because its history was not carried raises no such gate, though a
clarifying question asked earlier in that turn can. Nor does a turn left unmeasured because no conversation
id was sent for a check on another conversation.

A run in which an evaluator crashed, in any sample and on any reply, cannot pass. It gets an `evaluator_crashed`
gate: exit `3`, also when another gate exited `1`, listing each case and evaluator. No setting allows some. An
incomplete run is not given the gate; it exits `3` for the judge budget.

**Known limit:** a report saved before this gate existed (0.15.0 or earlier) does not record crashes in a form the
gate reads. `gate()` cannot tell whether an evaluator crashed in it, and can return exit `0`. Run the evaluation
again instead of gating an old report.

One thing a passing `Decision` does **not** mean:

- **Check `partial`.** A filtered run can pass; suite floors for suites you left out are
  reported as unchecked, not passed.

## `RunReport`

A measurement. `if report:` raises `TypeError`, and printing one shows its critical failures,
unmeasured counts and selection beside the pass count.

Stable to read: `run_id`, `cases` (each with `case_id`, `suite`, `passed`, `score`, `error`,
`unmeasured`), `selection`, `incomplete`, `critical_failures`, `unmeasured_cases`,
`unmeasured_checks`, `summary()` and its keys `total`, `passed`, `failed`, `errors`,
`unmeasured` (the last four add up to `total`; in a report written before F67 they do not, and
`failed` is every case that did not pass), `pass_rate`, `mean_score`, `scored` (the number of
cases `mean_score` averaged; never read one without the other), `critical_failures`,
`unmeasured_checks`, and `to_dict()` / `RunReport.from_dict()`.

## What is stable, and what is not

`askback` is before 1.0. "Stable" below means: it will not change incompatibly without a
**Changed (breaking)** entry in the changelog and a new minor version. New optional arguments
and new fields may appear.

### Stable

| Name | |
|---|---|
| `evaluate`, `gate` | the signatures above and the meaning of the exit codes |
| `Decision`, `RunPlan` | the fields listed |
| `RunReport` | the members listed above |
| `AppConfig` | `AppConfig.load(path)` and `AppConfig.from_mapping(data, base=None)`. Relative paths in it start at `base`: the file's folder after `load`, or the current folder when `from_mapping` is given none. This holds for a value from a `${VAR}` too. The keys a config accepts may change, with a changelog entry |
| `AskbackError` | what the two functions raise for a run that cannot be made or judged |

Also exported from `askback`, and older than this page: `ChatRequest`, `ChatResponse`,
`ResponseStatus`, `setup_logging`, `__version__`. `ChatRequest`, `ChatResponse` and
`ResponseStatus` are part of the adapter seam, below, and are **not** covered by the promise.

### Not yet stable: writing an adapter

**The adapter Protocol is the least settled part of the public surface.** It has changed what
a correct adapter must do three times since 0.1.0:

1. **`ChatResponse.reported`** (plan step 1.3b). An adapter now has to say which fields the
   system sent. One that does not has its tool-call and passage checks reported as
   unmeasured, where they used to pass.
2. **`keeps_conversation`** (plan step 1.3c). An adapter now has to declare that turns see
   each other. One that does not has only the first message of each case graded.
3. **`sends_conversation_id`** (after the 2026-12-18 proof run). An adapter now has to declare
   that each request carries askback's session id. One that does not has a turn that only
   another conversation could settle (a check for `{{run.token}}` in a case that never sends it,
   such as the smoke suite's `memory-control`) reported as unmeasured, where it used to be graded.

All three broke behaviour without changing a method signature, so a type checker would not have
told you. In the same period `ChatResponse.status` stopped defaulting to `answered`.

**One field was added by streaming** (plan step 2.0): `ChatResponse.sent_beside`, pairs of (what it
was, the text) for text that was sent and is not the reply, such as a replaced draft. It is empty by
default, so an existing adapter needs no change. **An adapter that fills it must put the same text
in `full_text` too**: the leak checks read `full_text`, and `sent_beside` only says why the text is
not the answer. **`leak_text`** was added with it, also empty by default: what the client received
for the turn beyond the reply, which only the leak checks read. Since Stage 3 part A the built-in
`http` and `socketio` adapters put every frame, event or body there, whole and joined per field
(`adapters/received.py`), string values only. The paths declared as `response_mapping.retrieved`
and `response_mapping.tools` go to **`held_text`** instead (also empty by default). An adapter of
your own may leave both empty.

**`received_complete`** (default `False`) says the adapter put everything the client received for
the turn in the response: `reply`, `full_text`, `leak_text` and `held_text`. The built-in `http`
and `socketio` adapters set it. `must_not_leak` passes only when it is `True`; without it a reply
with no term found is unmeasured, because "nothing found" would be read off frames and fields
nobody handed over. A Python adapter of your own may set it `True` only when it returns everything
the client got, not just the answer.

**One optional method was added for session ids the agent issues** (F44): `conversation_gap`. An
adapter without it needs no change.

```python
def conversation_gap(self, *, session_id: str, principal: str) -> str | None: ...
```

Return None if the conversation can go on, or the reason it cannot, in words. The reason is logged
and shown in reports, so leave session ids out of it. Only None means there is no gap. The runner
asks before and after every message except a session's first, and only if `keeps_conversation` is
True:

- a gap **before** a message: it is not sent, and its turn is unmeasured;
- a gap **after** a later reply: the reply is unmeasured, and its leaks are still checked.

Passing `adapter=` to `evaluate` is supported; **the shape of that object is not promised.**
This includes `AgentAdapter`, `ScriptedAdapter`, `InProcessAdapter`, `ChatResponse` and the
types inside it.

It will be called stable when all of these are true:

- all five shortlisted agents (`docs/VALIDATION.md`) have been run without a change to the
  Protocol or to `ChatResponse`. One has been;
- streaming has been decided (plan step 2.0), since it is the likeliest reason to change
  `send`. It has, for HTTP: `send` did not change, and `ChatResponse` gained `sent_beside`;
- one released minor version has then passed with no breaking change to either.

### Internal

Everything else, including `TestRunner`, `EvaluationEngine`, `Evaluator` and its
`EvalResult` (custom evaluators work, see [writing one](writing-an-evaluator.md), but that
seam also changed in this period), the adapter factory, the gate and regression functions,
and the module `askback.harness`: import `evaluate` and `gate` from `askback`.

`askback.api` is **not** this API. It is the HTTP dashboard for the HR example.

## Known limits

- **One run at a time per process.** `evaluate` serialises: side-effecting-tool declarations
  are a process-wide registry, and it removes what a run added when the run ends. Calling
  `askback.evaluation.safety_eval.declare_side_effecting_tools` yourself is global and stays.
- `calibrate` and `baseline save` are commands only. Neither evaluates an agent.
