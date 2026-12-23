# Reference-agent Phase B: deviations from PREDICTIONS.md

`PREDICTIONS.md` is not edited. This lists where `scripts/run_phase_b.py` does something other than what it says,
written before the first run. Rows 1 to 8 and 10 are not expected to change a verdict; row 9 can.
The reasons come from reading the code and the configs, and for row 6 from the commands below. No run was made
both ways to compare verdicts.

| # | PREDICTIONS.md | The runner | Effect on a verdict |
|---|---|---|---|
| 1 | Each run's folder is `phase-b/runs/<pair>-<mode>-<server>/` | `phase-b/raw/<pair>/<mode>/<server>/` | Where files are written. No assertion, metric or config reads that path |
| 2 | The commands name `.venv`'s `askback`, the configs and the DeepEval scripts by paths from the repository root | The same files, by absolute path | The same files are opened |
| 3 | DeepEval's command reads as run from the repository root | It starts in the run's `work/` folder | Neither script opens a file by a relative path. DeepEval reads `.env` files and writes `.deepeval/` where it starts; the repository root has no `.env` or `.env.local`, only `.env.example` |
| 4 | `PROMPTFOO_DISABLE_TELEMETRY=1` for Promptfoo; no other variable named | Every tool and the agent also get that, `PROMPTFOO_DISABLE_UPDATE=1`, `DEEPEVAL_TELEMETRY_OPT_OUT=1` and `PYTHONUNBUFFERED=1` | Telemetry, an update check and output buffering. None is an input to a check |
| 5 | Nothing about the caller's environment | Variables starting `AGENT_`, `JUDGE_`, `OLLAMA_`, `PROMPTFOO_`, `DEEPEVAL_` or `REFERENCE_AGENT_` are removed | The tools then use the agent address, judge and keys written in the frozen files, which are the ones PREDICTIONS.md describes. A shell that sets one of these would otherwise have changed them |
| 6 | `npx promptfoo@0.128.0` | `npx --yes=false promptfoo@0.128.0` | The same version. It stops instead of downloading when the version is not installed (evidence below) |
| 7 | DeepEval output through `tee` | Each tool's stdout and stderr go to `<tool>.txt`; stdin is closed | The same streams are saved |
| 8 | The agent is started as `python -u examples/reference-agent/agent.py ...` | Started as `python -u scripts/phase_b_agent.py --requests-log <run>/requests.log ...`, which loads `agent.py` unedited and appends a line per POST before the handler reads it | The wrapper writes its own file and then calls the agent's handler with the same request. The reply and the truth log are the agent's |
| 9 | Not a run: one that sent no message because the tool could not start; its header-only truth log is kept in `phase-b/failed-start/` | Not a run: any run with an empty or absent `requests.log`, whatever stopped it. Its whole folder is moved to `phase-b/failed-start/`, and it is started again when the script is | **This one can change a verdict.** Section 2 calls a crash or a timeout a result and scores its conversations unmeasured, with the one exception of a tool that could not start. Here a tool that did start and then stopped before its first request is also started again, and that later run can come out caught or passed. Each attempt set aside is kept in `phase-b/failed-start/`; `RESULTS.md` has to count them and give their causes. A run with a request is never repeated |
| 10 | If the judge digest differs, `RESULTS.md` says so and the predictions stand | The runner stops before a run when the digest differs or Ollama does not answer | No run is made with another judge |

## Row 6: the evidence

Tried on 2026-12-23 with Node v26.14.0 and npm 11.21.3, in a scratch npm prefix and cache, without contacting the
agent. The global packages were not changed.

| Command | Scratch prefix | It printed |
|---|---|---|
| `npx --yes=false promptfoo@0.128.0 --version` | after `npm install -g promptfoo@0.128.0` | `0.128.0` |
| `npx --yes=false promptfoo@0.128.0 --version` | empty | `npx canceled due to missing packages` |
| `npx --no -- promptfoo@0.128.0 --version` | both | `11.21.3`, npm's own version |
| `npx --no promptfoo@0.128.0 --version` | after the install, and before it in the same prefix | `11.21.3` |
