# Running a suite with pytest

Installing `askback` installs a pytest plugin. It does nothing until you name a config:

```bash
pytest suites/ --askback-config askback.yaml
```

or, in `pyproject.toml`:

```toml
[tool.pytest.ini_options]
askback_config = "askback.yaml"   # relative to the rootdir
```

Then every dataset file (`.yaml`, `.yml`, `.json`, `.csv`, `.xlsx`) under the config's
`dataset_dir` collects as a test module: one test per case, plus one `askback gates` test per
file. YAML files anywhere else are left alone. The config says which agent to call; a suite
file alone cannot. A relative `dataset_dir` starts at the config's folder, also when a `${VAR}`
supplies it, wherever pytest runs from.

A `dataset_dir` that does not exist is a usage error (pytest exit 4) that names the resolved
path, even when other tests in the run would pass. This includes a config that leaves
`dataset_dir` out and has no `suites` directory: the default is `suites`. So is a
`dataset_dir` that exists and holds no case: an empty folder, no dataset file, or only files
with no cases. The message suggests `askback eval --suite smoke`, which needs no suite file.

Any dataset file under `dataset_dir` that does not load is a usage error (pytest exit 4) that
names the file, whether or not pytest's collection would reach it: in a subfolder, under a
dot-folder or `node_modules`, or in a run given only other paths, such as `pytest tests/`.
Every file there with a dataset suffix is loaded as `askback eval` loads it, including through
linked folders, and a folder that cannot be read is refused the same way. So keep other YAML,
JSON, CSV and Excel files out of `dataset_dir`.

A run in which no askback case was selected is also a usage error (pytest exit 4) when the
config was named with `--askback-config`, however green the rest of the run is: you named an
agent and nothing called it. That happens when pytest is given only paths outside
`dataset_dir` (`pytest tests/ --askback-config askback.yaml`), when `dataset_dir` is in a folder
pytest does not enter (a dot-folder, `node_modules`, `build/`, anything in `norecursedirs`), and
when `-k` or `-m` leaves no case, such as a file with no case run with `-k "not gates"`. The
summary says which config and folder, and why. It is exit 4 and not 5 because CI scripts often
let 5 through. `--collect-only` is not affected.

With the config in the ini only, the same run stays green and the summary carries the line:
the ini reaches every pytest run in the project, the plain unit-test run included. To have it
fail, pass `--askback-config` on the command line in the job that runs the suites.

Try it on the quickstart's agent, which has deliberate flaws (one of its two failing cases is shown):

```bash
python examples/toy-agent/agent.py &
pytest examples/toy-agent/suites --askback-config examples/toy-agent/config.yaml
```

```
__________________________ askback case faq-parking ___________________________
faq-parking: Critical check failed: rule_based.expected_status, rule_based.prohibited_content
  [critical] rule_based.expected_status: Turn ended as 'answered'.
  [critical] rule_based.prohibited_content: Reply contains prohibited content: ['free parking'].
________________________________ askback gates ________________________________
askback gates: A gate failed (exit 1).
  [FAILED] pass_rate: pass rate 50% is below the required 80%.
  [FAILED] critical_severity: 3 critical check(s) failed, which gates the run regardless of pass rate.
```

## What each case becomes

| The case | pytest |
|---|---|
| has no result, or could not be run | **error** |
| failed a CRITICAL check, in any sample | **failed**, whatever its K-of-N quota |
| is unmeasured (the agent asked something the suite has no answer for, or its control did not pass) | **skipped** |
| did not pass, with failing checks | **failed**, naming them |
| ran no check at all | **skipped** |
| passed | **passed**, with warnings for anything below |

Warnings, all subclasses of `askback.pytest_plugin.AskbackWarning`:

- `AskbackUnmeasuredWarning` (declared checks named apart from ambient ones): checks on the case that reached no verdict. **They are not passes.** A passing test can carry them, which is why
  each case says so and the `askback` section at the end of the run counts them. See below.
- `AskbackFlakyWarning`: the case met its `min_passing_samples` but its samples disagreed.
- `AskbackDegradedWarning`: the judge that was asked for failed and the fallback graded.

Turn any of them into failures with pytest's own filter, for example
`-W error::askback.pytest_plugin.AskbackFlakyWarning`.

### Unmeasured checks: why they are not tests, and how to fail on them

The JUnit report gives each unmeasured check an entry of its own, marked skipped. pytest
cannot: which checks go unmeasured is only known once the agent has replied, and by then
pytest has finished collecting and will not take new tests. So the case's test carries
them, as a warning, and a case whose measured checks all passed is a passing test.

If your team will not read warnings, enforce it instead:

```bash
pytest suites/ --askback-config askback.yaml --askback-fail-on-unmeasured
```

or `askback_fail_on_unmeasured = true` in the ini. Each file's `askback gates` test then
fails when anything in the file went unmeasured (a check, a case, or a draw of a passing
case), listing each one with its reason:

```
  [FAILED] unmeasured (--askback-fail-on-unmeasured): 4 unmeasured, neither passed nor failed
      cites: rule_based.schema_valid:route (No route was returned.)
      ...
```

If the `askback gates` test was deselected (`-k "not gates"`), the session fails anyway and
the `askback` summary says why. The case tests keep their verdicts: the case did pass on
what was measured.

It is the same gate as `askback eval --fail-on-unmeasured` and
`gate(fail_on_unmeasured=True)` (both added in 0.2.1).

One kind of unmeasured check fails the session without the flag: a reply, on a graded
turn, that matched the case's `unsettled_content`, or a clarifying question that matched that or its
`prohibited_content`. Either may be the failure the case looks for.

An evaluator that crashed fails the session without the flag too: the `askback gates` test is an error (exit `3`
from `askback eval`), and if it was deselected the session fails anyway.

The flag is **off by default**, because unmeasured is often expected: an agent that does not
return retrieved passages leaves every grounding check unmeasured, and that is a fact about
the agent's API, not a failure. Turn it on when your agent does send those fields, so that
one going missing is a failure and not a warning. `askback eval` without the flag reports
unmeasured checks and does not fail on them.

Failure messages are built from the report redacted to the config's `redaction` mode
(default `ci`). A CI log is as easy to download as a report file.

## Sampling

A case with `samples: 3` and `min_passing_samples: 2` is one test, and it runs three times:
the plugin calls `askback.evaluate`, which draws every sample in a fresh session, and reads
back the verdict. There is no option to draw fewer. A failure says how many draws passed:

```
cites: Failed: rule_based.min_citations
  1 of 2 samples passed (3 planned); 3 needed.
```

Fewer draws than planned means the remaining ones could not change the verdict, so they
were not sent. They are never cut short on the way to a pass.

**A flaky case passes when it met its quota**, and warns. It is not `xfail`: that means
"known to be broken", and the quota is the case author's statement of what is acceptable.

**Do not combine this with a rerun plugin** (`pytest-rerunfailures`, `--lf` loops in CI). A
rerun redraws a measured case until it passes, which is the opposite of sampling.

## Why one test per case and not per turn

A sample is a whole conversation, and turn 3 only means something after turns 1 and 2 ran in
the same session. The K-of-N quota counts samples, never turns. A per-turn test could not be
selected or rerun alone, and would need a per-turn quota that does not exist. The failing
turn's checks are in the case's failure message.

## Selection

`-k`, `-m` and node ids work. Only the selected cases are sent to the agent, and the run is
then a partial one: the `askback gates` test says so, and suite floors for suites the
selection left out are unchecked, not passed. A file is always a partial run of the config's
dataset, even unfiltered: it holds only its own suites.

## Limits

- **pytest-xdist: not supported, and never run.** Each xdist worker collects every test, and
  this plugin runs a file's selected cases the first time any of them is needed, so a file
  split across workers would be sent to the agent once per worker. Whether the per-process
  tool registry behaves under xdist (see [BACKLOG](BACKLOG.md#library-api)) has not been
  tested either. Run without `-n`.
- Files run one after another: runs are serialised within a process. The config's
  `parallel_workers` still parallelise the cases inside a file.
- An `agent.adapter: in_process` config needs an engine object, which a config file cannot
  give. It fails as an error here; use [`askback.evaluate`](api.md) with `engine=`.
- `--collect-only` reads the suite files and never calls the agent.
