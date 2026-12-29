"""Why a gate decided as it did, in askback's own words: the Markdown summary's vocabulary.

The summary is posted where a report is not, as a pull-request comment on a public repository.
`GateVerdict.reason` cannot go there: it is free text, and some of it is not askback's (a path, an
OS or parser message, the names of config values). So each verdict carries a code, and this module
holds one sentence per code with numeric slots only. `GateVerdict` refuses a figure that is not a
number, so the sentence can carry numbers and nothing else.

An empty or unknown code, a figure the sentence needs and the verdict does not carry, or a float
where the sentence wants a whole number, renders `NOT_GIVEN`. The free-text reason is never the fallback (invariant 8): a missing reason must not
be filled with whatever text was at hand.

The vocabulary was fixed with plan step 3.6b. `tests/test_gates.py` holds it to what the gates
emit: no code without a sentence, and no sentence without a code, except `read_from_text`, which
no gate emits: the summary and the console say it beside the pass rate (plan 2.2b).
"""

from __future__ import annotations

import string
from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..evaluation.gates import GateVerdict

NOT_GIVEN = "Reason not given."

#: Not a gate's code: the count of checks that rest on the reply's wording (plan 2.2b), said
#: beside the pass rate by the summary and the console.
READ_FROM_TEXT = "read_from_text"

#: The format specs a slot may use: each formats a number, and nothing else.
NUMERIC_SPECS = frozenset({"d", ".0%", ".3f", ".4f"})

SENTENCES: Mapping[str, str] = MappingProxyType(
    {
        "pass_rate_met": "Pass rate {actual:.0%} meets the required {required:.0%}.",
        "pass_rate_below": "Pass rate {actual:.0%} is below the required {required:.0%}.",
        "pass_rate_not_judged_none_reached": (
            "Not judged: no case reached a verdict ({unmeasured:d} unmeasured), so there is no "
            "pass rate to hold to {required:.0%}."
        ),
        "pass_rate_not_judged_none_failed": (
            "Not judged: pass rate {actual:.0%} is below the required {required:.0%}, but no case "
            "failed ({errors:d} errored, {unmeasured:d} unmeasured)."
        ),
        "critical_failed": (
            "{count:d} critical check(s) failed. A failing critical check fails the run at any "
            "pass rate."
        ),
        "critical_none": "No critical check failed.",
        "floor_met": (
            "Suite pass rate {rate:.0%} meets its required {required:.0%} "
            "({passed:d} of {total:d} passed)."
        ),
        "floor_breached": (
            "Suite pass rate {rate:.0%} is below its required {required:.0%} "
            "({passed:d} of {total:d} passed)."
        ),
        "floor_not_judged": (
            "Not judged: suite pass rate {rate:.0%} is below its required {required:.0%}, but no case "
            "in it failed ({errors:d} errored, {unmeasured:d} unmeasured)."
        ),
        "floor_not_run": (
            "The suite requires {required:.0%} and did not run. A floor that cannot be measured "
            "is not a pass."
        ),
        "floor_excluded": "The suite requires {required:.0%} and was left out by the case selection.",
        "floor_misconfigured": (
            "The suite floors in evaluation.suite_must_pass are not set as a mapping of numbers."
        ),
        "judge_degraded": (
            "{degraded:d} judged response(s) were graded by the heuristic fallback; "
            "max_degraded is {allowed:d}."
        ),
        "evaluator_crashed": (
            "Not judged: an evaluator crashed in {cases:d} case(s), so what it checks was not "
            "checked there."
        ),
        "judge_budget": (
            "The judge budget of ${budget_usd:.4f} was exceeded (${spent_usd:.4f} spent), and the "
            "run stopped after {cases_run:d} of {cases_planned:d} cases. It reaches no verdict."
        ),
        "baseline_met": (
            "Against the baseline: {newly_failing:d} case(s) newly failing, {newly_errored:d} "
            "newly in error, {newly_unmeasured:d} newly unmeasured, and the mean score held."
        ),
        "baseline_met_no_mean": (
            "Against the baseline: {newly_failing:d} case(s) newly failing, {newly_errored:d} "
            "newly in error, {newly_unmeasured:d} newly unmeasured; the mean score was not "
            "compared: no scored case to compare."
        ),
        "baseline_regressed": (
            "Against the baseline: {newly_failing:d} case(s) newly failing, {newly_errored:d} "
            "newly in error, {newly_unmeasured:d} newly unmeasured."
        ),
        "baseline_mean_dropped": (
            "Against the baseline, no case moved, and the mean score dropped by {drop:.3f}, "
            "beyond the {tolerance:.3f} tolerance."
        ),
        "baseline_missing": "No comparison: there is no baseline at the configured path.",
        "baseline_unreadable": "No comparison: the baseline file could not be read as a baseline.",
        "baseline_not_a_mapping": "No comparison: the baseline file is not a mapping.",
        "baseline_unconfirmed": (
            "No comparison: the baseline rests on unconfirmed config values, so it cannot be one."
        ),
        "comparison_incomplete": "No comparison: the run is incomplete, so there is nothing to compare.",
        "unmeasured": (
            "{count:d} unmeasured: neither passed nor failed. Failing on unmeasured was asked for."
        ),
        "nothing_measured": (
            "No check reached a verdict in {cases:d} case(s) ({errored:d} errored, "
            "{measured_nothing:d} measured nothing). A run that measured nothing reaches no verdict."
        ),
        "unsettled_failing": (
            "{count:d} check(s) met words that may be a failure: the suite's unsettled_content, or a "
            "listed word in a reply that asks a question back. "
            "The run failed a gate whatever they are."
        ),
        "unsettled_not_judged": (
            "Not judged: {count:d} check(s) met words that may be a failure: the suite's "
            "unsettled_content, or a listed word in a reply that asks a question back. "
            "No gate failed, but a person has to read them."
        ),
        "unconfirmed_failing": (
            "The run rests on {count:d} unconfirmed config value(s). A wrong one may be why it "
            "failed."
        ),
        "unconfirmed_not_judged": (
            "Not judged: the run rests on {count:d} unconfirmed config value(s). No gate failed, "
            "but a wrong guess can make a check pass."
        ),
        "read_from_text": (
            "{count:d} check(s) rest on the reply's wording, not a reported status."
        ),
    }
)


def sentence(code: str, figures: Mapping[str, int | float]) -> str:
    """The code's sentence with its figures in, or `NOT_GIVEN` if either is missing."""
    template = SENTENCES.get(code)
    if template is None:
        return NOT_GIVEN
    needed = {field for _, field, _, _ in string.Formatter().parse(template) if field}
    if not needed <= figures.keys():
        return NOT_GIVEN
    try:
        return template.format(**{name: figures[name] for name in needed})
    except ValueError:  # a float in a `d` slot: a figure of the wrong kind is not a reason either
        return NOT_GIVEN


def gate_sentence(verdict: GateVerdict) -> str:
    """What the summary says under `verdict`: never `verdict.reason`."""
    return sentence(verdict.reason_code, verdict.figures)
