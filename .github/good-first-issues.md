# Good first issues

Three items from [docs/BACKLOG.md](../docs/BACKLOG.md), each sized for about an afternoon (an
estimate, not a measurement). [CONTRIBUTING.md](../CONTRIBUTING.md) has the setup and the invariants
a change must keep. Write the test first and see it fail.

## 1. A custom adapter's non-string status crashes the run

A custom adapter that sets `ChatResponse.status` to something that is neither a `ResponseStatus` nor
a string (`None`, an int) makes the runner raise `AttributeError` on `.status.value`. Backlog
section: "Reading a status from the reply".

- **File:** `src/askback/runner/test_runner.py`, `_with_status_member`.
- **Shape of the fix:** return `ResponseStatus.UNKNOWN` for those values instead of returning the
  reply unchanged. `None` means nothing was sent, so do not add `status` to `reported`. Another
  value, such as an int, was sent and could not be mapped, so add it, as the unmapped-string branch
  does.
- **Test to add:** in `tests/test_runner.py`, `TestAPlainStringStatus`. Start with `None` for a case
  that declares `expected_status`: the run finishes, the case is an error and not a pass, and the
  gate's exit code is 3. The class's `_decide` helper turns `status_from_reply` on, so give it a way
  to turn that off for this test: with it on, a missing status may be read from the reply's wording.
  Then `7`, which is an error with the setting on or off.

## 2. `askback generate` misses an amount written with a currency word

"A late return costs €14." drafts a fact case. "A late return costs 14 euros." drafts none, because
the money pattern needs a currency symbol. Backlog section: "Suite generation".

- **File:** `src/askback/generate/__init__.py`, `_FIGURES`. Also update the module docstring and the
  "fact case" bullet in `docs/first-suite.md`.
- **Shape of the fix:** one more pattern that asks "how much" for a number followed by `euros`,
  `dollars` or `pounds`. Leave the singular forms out: in "a 14 euro fee" the figure modifies a noun,
  and replacing it with "how much" garbles the question.
- **Test to add:** in `tests/test_generate.py`, a sentence with `14 euros` gives one case whose
  `required_facts` is `["14 euros"]` and whose question holds no `14`. Add one for "a 14 euro fee"
  that drafts nothing.

This item covers the currency word only. The same backlog entry also lists ages and counts with no
unit; leave those.

## 3. The adapter-agreement test does not say which check differed

`test_the_two_adapters_agree_on_every_case` compares each case run in-process and over HTTP. It
failed once, and the cause is still not known, because the assertion prints the compared case fields
and not the check results. Backlog section: "Dev tooling".

- **File:** `tests/test_acceptance.py`, `test_the_two_adapters_agree_on_every_case`.
- **Shape of the fix:** a small helper that, for two `CaseResult`s, lists each turn's checks on both
  sides (name, passed, detail) and its unmeasured checks; append its output to the message for each
  disagreeing case. Do not change what is compared. This makes the next failure readable; it does
  not fix the failure.
- **Test to add:** in the same file, give the helper two results that differ in one check and assert
  that the check's name and both verdicts appear in its output.
