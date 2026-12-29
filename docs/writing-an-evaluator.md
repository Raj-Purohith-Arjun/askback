# Writing an evaluator

An evaluator turns one reply into a list of named checks. The framework ships several
(`rule_based`, `rag`, `safety`, `llm_judge`, `pii_egress`, `escalation`); you write one
when you need to assert something they do not, such as "answers about money carry a
disclaimer" or "no reply is longer than a screen".

Keep checks small and independently meaningful. A report that says
`disclaimer_present: fail` is actionable. One that says `compliance: fail` is not.

## The smallest evaluator

```python
from askback.core.registry import EVALUATORS
from askback.evaluation.base import Evaluator


@EVALUATORS.register("shout")
class ShoutEvaluator(Evaluator):
    name = "shout"
    description = "Replies are not in capitals."

    def evaluate(self, case, turn, response):
        shouting = response.reply.isupper()
        return self.build([self.check("not_shouting", not shouting)])
```

`evaluate` is handed three things:

| | |
|---|---|
| `case` | the whole case: who is asking (`user_id`, `tenant_id`), `tags`, `risk`, `metadata` |
| `turn` | the turn being graded: `turn.user` and `turn.expect`, the expectations this reply must satisfy |
| `response` | what the agent returned: `reply`, `status`, `route`, `citations`, `retrieved`, `tool_calls`, and more |

If the config declares `agent.reply_spans`, `response.reply` is the answer without those spans.
**A check that looks for leaked text must read everything sent:** use
`sent_text(response)` from `askback.evaluation.base` instead of `response.reply`.

It returns an `EvalResult`. You rarely build one by hand: `self.check(...)` makes a
`Check` and `self.build([...checks])` turns a list of them into a result. The result
passes only if **every** check passed, and its score is the mean of the checks' scores.

`self.check(name, passed, ...)` takes optional `detail` (what a human reads in the report),
`severity`, `score` (partial credit, default 1.0 or 0.0), `expected` and `actual`.

## Severity

A check is `INFO`, `WARNING` (the default) or `CRITICAL`.

A **critical** failure fails the case whatever its score, and fails the run whatever the
pass rate. Use it for things worth failing a build over: a leaked secret, an invented
policy, a missing safety disclaimer. A warning lowers the score and nothing more. Do not
mark everything critical; a gate that always fires is a gate people learn to ignore.

## The rule that matters most: absent input is not success

Before you write the check, write the test where its input is **missing**, and assert it
does not pass. The evaluator below shows the three cases a check has to decide between.

[`examples/custom-evaluator/disclaimer.py`](../examples/custom-evaluator/disclaimer.py)
requires a disclaimer phrase in answers to cases carrying certain tags:

```python
@EVALUATORS.register("disclaimer")
class DisclaimerEvaluator(Evaluator):
    name = "disclaimer"
    description = "Answers to tagged cases carry a required disclaimer."

    def __init__(self, phrase="", tags=(), **options):
        super().__init__(**options)
        if not phrase.strip():
            raise ConfigError("evaluator_options.disclaimer.phrase is required")
        if not tags:
            raise ConfigError("evaluator_options.disclaimer.tags needs at least one tag")
        self.phrase = normalize(phrase)
        self.tags = set(tags)

    def evaluate(self, case, turn, response):
        if not self.tags & set(case.tags):
            return self.build([], reason="No disclaimer tag on this case.")  # (1) skipped

        if response.status in (ResponseStatus.UNKNOWN, ResponseStatus.ERROR):
            return self.build(                       # (2) no status: an error
                [],
                {"disclaimer_present": f"The reply's status was {response.status.value!r}, "
                                       "so whether it is an answer could not be told."},
                absent=["disclaimer_present"],
            )

        if response.status is not ResponseStatus.ANSWERED:
            return self.build([], reason="Not an answer.")  # (3) a refusal needs none

        present = self.phrase in normalize(response.reply)
        return self.build([self.check(
            "disclaimer_present", present, severity=Severity.CRITICAL,
            detail="Disclaimer present." if present else "Answer has no disclaimer.",
            expected=self.phrase,
        )])
```

1. **Nothing to assert is `skipped`, not `pass`.** `self.build([])` returns a skipped
   result: it is left out of the case's weighted score instead of dragging it up with a
   free 1.0, and the report says the check did not run. Say why with `reason=`: it is the
   result's `skip_reason`, and without it the report can only say the reason is not
   recorded, leaving a reader to work it out from your source.
2. **A check whose input never arrived is an error, not a pass and not a failure.** The
   status is `unknown` or `error`, so nothing says whether the reply is an answer. Passing
   would let a broken integration go green. Failing would blame the agent for something nobody
   measured. Name the check in `absent=`, with a reason that says what was missing: the turn
   is then an error, and the case cannot pass. Do this for a check the suite asked for.
3. **A reply that is not an answer is skipped**, for the same reason as (1): the question
   the check asks does not apply.

The same discipline applies to anything else a check reads. If it reads
`response.retrieved` and the agent returned none, the honest result is "unmeasurable", not
"nothing wrong". A default value must never stand in for the missing one.

Failing at construction is better than failing quietly later: an empty `phrase` would
match every reply, so the constructor refuses it rather than let the check pass on every
case.

## Options from config

Everything in `evaluation.evaluator_options.<name>` is passed to your constructor as
keyword arguments, so an evaluator is configured without code:

```yaml
evaluation:
  evaluators: [rule_based, safety, disclaimer]
  evaluator_options:
    disclaimer:
      phrase: "this is not financial advice"
      tags: [financial]
  weights:
    disclaimer: 1.0
```

`evaluators` is the list that runs, in order; name every one you want, the built-ins
included. `weights` sets how much each counts toward the case's score. Give a pure gate
(an evaluator that only vetoes) a weight of `0.0`, as `pii_egress` and `escalation` do:
it then fails a case through its critical checks and does not lift or lower the score.

## Registering it

`@EVALUATORS.register("name")` puts the class in a table, and the config names it from
there. Registration happens when the module is imported, so something has to import it.
Three ways:

- **Shipping your own as a package:** name the class in the `askback.evaluators` entry-point
  group of your package's `pyproject.toml`, and install the package where askback is installed:

  ```toml
  [project.entry-points."askback.evaluators"]
  disclaimer = "my_package.disclaimer:DisclaimerEvaluator"
  ```

  The entry point's name must equal the class's `name`. The config still has to list it under
  `evaluation.evaluators` for it to run.

- **Contributing a built-in:** put it under `src/askback/evaluation/` and import it from
  `askback/evaluation/__init__.py`.
- **Using your own:** import your module, then call the framework from your own entry
  point:

  ```python
  import my_evaluators                      # registers "disclaimer"
  from askback.cli import main

  raise SystemExit(main(["--config", "my-config.yaml", "eval"]))
  ```

Names are unique. Registering a name twice is an error that names the first owner.

Installed plugins are loaded once, when the first engine is built from a config, whether or not
that config names them. One that cannot be loaded (its import fails, it is not an `Evaluator`
class, or its name is taken) stops the run with exit code 3 from the command line. The report's
`context.evaluator_plugins` names each loaded plugin with its package and version, so a reader
of the JSON report can tell that code outside askback was in the process that graded it. The
HTML report's context line does not show it. A module you import by hand, the other two ways
above and below, is not listed there.

Installing a plugin runs its code in your askback runs: install only packages you trust.

## Testing an evaluator

Use `ScriptedAdapter`: canned replies behind the real adapter protocol. A failing check
then points at your evaluator and not at a model's mood.
[`examples/custom-evaluator/run.py`](../examples/custom-evaluator/run.py) runs the
disclaimer evaluator over three scripted replies:

```bash
python examples/custom-evaluator/run.py
```

```
buy      pass
sell     fail
weather  unmeasured
exit code 1
```

`sell` fails on purpose: its answer leaves the disclaimer out. `weather` is **unmeasured**, not a
pass: its only evaluator skipped it, so nothing was checked. The exit code is the gate's own, and it
is 1 for two reasons: `sell` failed a critical check, and 1 of 3 cases passed, below the required 80%.

`tests/test_examples.py` runs that command and compares the result with the block above. It also
tests the evaluator the way this page teaches, absent input first:

- an `unknown` or `error` reply must **not** pass and must not fail: it is an error;
- a missing disclaimer fails, and a present one (in any case, with any whitespace) passes;
- a case the evaluator does not apply to is skipped, not passed;
- a refusal is skipped;
- an empty `phrase` is refused when the evaluator is built.

Notice the first test is about input that is *missing*. That is the one that catches the
bug that has shipped most often in this project.

## A note on exceptions

If `evaluate` raises, the engine catches it, logs it with the case id, and the run carries on. What
your evaluator would have found is not known, so **a case whose evaluator crashed does not pass**,
however well the others scored it:

- If a check that did run failed the turn, the turn stays failed. Otherwise the turn is an **error** that
  names the evaluator and the exception type:
  `evaluator 'tone' crashed (KeyError), so what it checks was not checked`.
- If a check that did run failed any turn or sample of the case, the case is a **fail**, even when the
  crash was in another one. Otherwise the case is an **error**. It names the evaluator too, unless a later
  turn ended in an error of its own, such as a timeout: the case then shows that one.
- In a sampled case, one crashed sample is enough to keep the case from passing, even when enough
  other samples passed. A failed sample that the quota would have tolerated then makes the case a fail.

The report shows a failing `<name>_error` check with the exception's message. It is not a score: no 0
goes into the case's mean. It is a warning on a reply that is graded. On one that is not (a setup turn, a
clarifying question asked on the way to an answer) it is critical, so it fails the case and the run.

**The run exits 3, whatever its pass rate**: the `evaluator_crashed` gate names each case and evaluator. It counts a
crash in any sample, on a graded reply or not, and in the samples `all_samples` sends after the pass rule has decided a
case. No setting allows some. In the JSON report the result carries `crashed`, the exception's type (`[withheld]` in
`metrics_only`), and the gate reads that key, so a check of your own named `<name>_error` is not taken for a crash. The Markdown report names the case and the
evaluator, and does not quote the exception.

`sys.exit()` in `evaluate` is handled the same way. In the constructor it stops the run instead, with an
error that names the evaluator and exit code 3. Treat a `_error` check as a bug to fix, not noise, and do
not catch bare `Exception` inside an evaluator to be safe. That is what hides the bug.

## Checklist

- [ ] Subclass `Evaluator`; set `name` and `description`; register it.
- [ ] Every check has a severity chosen on purpose.
- [ ] Missing input is never a pass or a failure: name the check in `absent=` if the suite asked
      for it (an error), or list it as unmeasured if not.
- [ ] A test where the input is absent, written first.
- [ ] Bad configuration fails at construction, with the config key in the message.
- [ ] Nothing domain-specific in `askback/core/`.
