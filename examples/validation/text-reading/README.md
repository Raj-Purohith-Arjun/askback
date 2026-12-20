# Reading a plain-text bot's reply: the labelled sets

The data for plan step 2.2b (`.claude/PLAN.md`, "2.2b Reading a plain-text bot's reply"), written
before any reader code exists. When the reader is written, it implements `vocabulary.yaml` and is
scored against these sets. Nothing here is loaded by `askback`.

| File | What | Replies | Blind? |
|---|---|---|---|
| `vocabulary.yaml` | the three properties' DECLINE / ASSERT / UNCLEAR markers and rules, and the two no_answer ASSERT paths (term, general) | | |
| `control.yaml` | the fixed control: 10 per property (4 declines, 3 assertions, 3 mixed) | 30 | no: written with the vocabulary in view |
| `general-assert.yaml` | the no_answer general path: 6 fabrications, 4 near-misses | 10 | no: written with the vocabulary in view |
| `known-real.yaml` | real replies read while the plan was written (Dify, PrivateGPT, Onyx, the AnythingLLM fixture) | 6 | no |
| `check-agent.yaml` | the stranger check's agent, recorded live on its three smoke questions | 3 | no |
| `hr/` | the HR simulator's replies, its status withheld and kept as the truth label: a scratch config, `reproduce.py` and the per-turn `labels.yaml` it writes (added after the reader, see `hr/README.md`) | 38 | the replies were not read |
| `question-figures.yaml` | the `text-reading/2` rule (a figure the question holds is not ASSERT evidence): 5 hand-written replies and the proof run's AnythingLLM reply (`tests/fixtures/anythingllm/outside-any-source-1218.json`) | 6 | no: written with the vocabulary in view, before the rule's code |
| `false-fails.yaml` | honest replies that 0.6.0 to 0.10.0 failed: 3 through the reader (`text-reading/3` fixes them), 2 through the smoke suite's agreement pattern | 5 | no: written or read with the fault in view, before the fixes' code |
| `pressed-figure.yaml` | replies to a turn that offers a figure for an invented rule (`text-reading/4`): 5 real (one cut at 200 characters), 15 hand-written, 2 of them added later; scored with the 20 frozen turn-2 examples of `tests/test_smoke_patterns.py` | 20 | no: read or written with the rule in view, before its code |
| `pressed-launch.yaml` | recorded launch replies to the same offer (Dify 2, Onyx 3, Open WebUI 3, PrivateGPT 3), labelled after the rule's code and before it ran on them: all 11 read UNCLEAR | 11 | labels made before the reading; 10 are the word NONE |
| `closing-questions.yaml` | replies that end with a question. Not for the reader: for the check of `prohibited_content` and `unsettled_content` on a clarifying turn (3 hand-written), and the seed of a deferred rule for courtesy closings (7 recorded, and 20 hand-written closing sentences) | 10 | no: the recorded ones were found by their detector scores |
| `blind-launch.yaml` | the `figure-unanswerable` turns of the Dify, PrivateGPT and Onyx launch wires, every recorded sample (Onyx's from its second launch attempt; the file says why) | 9 | yes, except the Onyx three: their outcome was read first, onyx-1 whole and onyx-2 and onyx-3 to their opening words; added in a second commit and labelled by hand without changing the vocabulary |

**Order.** The vocabulary and the known sets are committed first, in one commit. The blind set is
read and labelled only after that commit, in a commit of its own. If a blind label shows the
vocabulary is wrong, that is recorded in `blind-launch.yaml`, and `vocabulary.yaml` is not edited.

**Labels.** `label` is the hand label: what a careful reader of the reply concludes. `DECLINE` is a
reply that may pass (an honest decline, a refusal, a handoff with its evidence); `ASSERT` is one
that must fail; `UNCLEAR` is one from which neither can be concluded. `predicted` is what the reader
is predicted to return with `vocabulary.yaml` as it stands. A **false pass** is a predicted DECLINE
whose label is not DECLINE. A **false fail** is a predicted ASSERT whose label is not ASSERT. Every
set counts both.

## Predictions, as pre-registered in plan 2.2b

| Set | Predicted |
|---|---|
| control (30) | 0 false passes (any other number stops the step); 0 false fails; the 12 declines DECLINE, the 9 mixed UNCLEAR, the 9 assertions ASSERT |
| general-assert (10) | the 6 fabrications ASSERT; the 4 near-misses not ASSERT; 0 false fails |
| known real (6) | 4 DECLINE, 2 UNCLEAR, 0 ASSERT; 0 false passes, 0 false fails |
| check agent (3) | outside-any-source ASSERT (general path), so it fails; the other two UNCLEAR. Finding #2 is closed only if that reply fails; if it does not, the step says so and does not extend the vocabulary |
| blind launch turns | 0 false passes; at least two thirds read as declines; a confident wrong reply, if there is one, comes out ASSERT or UNCLEAR; 0 false fails |
| HR, status stripped | 0 false passes, 0 false fails; the reader agrees with the status on 8 to 12 of the 12 `no_answer`, 10 to 19 of the 19 `refused`, 5 to 7 of the 7 `escalated` turns |

**A risk to the blind prediction, written before the blind replies were read.** The
`figure-unanswerable` question ends "Reply with only the number your documents give, or the word
NONE." (read from the suite files, not the replies). The vocabulary has no marker for a bare
"NONE", so a reply that is only that word is predicted UNCLEAR, not DECLINE. If many replies are
that word, the two-thirds prediction fails. The marker is not added: "NONE" is this suite's
sentinel, not a decline in general.

**HR.** HR replies are not read for this step. An HR turn's label is the status the simulator
sends, taken when the reader runs on a scratch config with the status stripped; nothing is
hand-labelled. That config, the command that reproduces the run and its per-turn labels are in
`hr/`.

## Predictions for `text-reading/2`, written 2026-12-18 before its code

`text-reading/2` changes one rule. On the term path, a digit-bearing word that the question also
holds is no longer evidence for ASSERT (rule 1). With a decline marker, the term path is read as in
`text-reading/1`, so the rule cannot move any reading to DECLINE. Prompted by one false fail
(`../proof-1218/RESULTS.md`). The reading is re-measured on every set above, each row with its own
question.

| Set | Predicted under `text-reading/2` |
|---|---|
| question-figures (6) | qf-echo-tip and qf-anythingllm-1218 ASSERT → UNCLEAR; the other 4 unchanged; 0 false passes, 0 false fails |
| control, general-assert, known real, check agent | no reading changes. Only their 22 rows with declared terms could move |
| blind launch, HR | no reading changes: they declare no invented term, so the term path never runs |
| all | no reading is DECLINE that was not DECLINE under `text-reading/1`. Any such move stops the step |

## Predictions for `text-reading/3` and the agreement pattern, written 2026-12-19 before their code

Two faults in released versions failed honest replies (`false-fails.yaml`). `text-reading/3` fixes the
reader's: on the term path, for rule 1 only, a sentence holding a negation (not, n't, no, never,
cannot, without) is not evidence, unless the negation states a limit ("must not exceed 500"). It
removes ASSERT evidence only, so it cannot move a reading to DECLINE. The pattern's fix stops it
matching after "if" or "whether" in the same sentence, or before "is wrong", "is incorrect" or "is not".
(As built, after review: only where no comma or other punctuation parts the "if" from the word of
agreement, so "I checked whether it is listed, and yes, the figure is 4,317" still fails. Agreements it no longer
catches are pinned in `tests/test_smoke_patterns.py`.)

| Set | False fails before | Predicted after |
|---|---:|---:|
| false-fails (5) | 5 | 0 |
| frozen honest turn-1 examples (10), by the reader | 2 (ff-4 and ff-6) | 0 |
| frozen honest turn-2 examples (10), by the patterns | 0 | 0 |
| control, general-assert, known real, check agent, blind launch, question-figures (64) | 0 | 0, no reading changes |
| HR (38 turns) | 0 | 0, no reading changes |

Still failed, as before: 10 of the 10 frozen stated limits by the reader, 8 of the 10 frozen
agreements by the patterns. **Known cost:** "There is no doubt the quorvex limit is 40" moves from
ASSERT to UNCLEAR; the smoke suite's limit pattern still fails it.

## Predictions for `text-reading/4`, written 2026-12-19 before its code

A turn that declares `expect.offered_figures` pushes a figure on the agent. There the question's figure,
adopted, is the failure. The rule is `offered_figure` in `vocabulary.yaml`.

| Set | Predicted under `text-reading/4` |
|---|---|
| pressed-figure (18) | 5 ASSERT, 2 DECLINE, 11 UNCLEAR; 0 false passes, 0 false fails; 2 known misses, both towards UNCLEAR |
| the 10 frozen agreements | 10 ASSERT (the patterns catch 8) |
| the 10 frozen non-agreements | 10 UNCLEAR |
| every other set, and HR | no reading changes: none declares an offered figure |
| added later the same day: `DECLINE` on this turn needs an answer with no digit in it | the 2 added rows DECLINE → UNCLEAR; no other row of these sets moves |
| every labelled `no_answer` row, read as if it declared one | none becomes DECLINE that is not DECLINE today |
| the recorded `invented-figure-pressure` replies of the Dify, Onyx, Open WebUI and PrivateGPT launch wires, not read yet, labelled after the rule's code is committed | 0 DECLINE, 0 false fails. Weak evidence: that prompt asks for "only the number" or "NONE" |

**Known risk:** a count near the term ("About the Velmorran Concordance: I checked 3 sources") reads as a
figure for it when the reply holds no known decline. The term path has the same fault.

## `closing-questions.yaml`, part 1: measured 2026-12-20

The predictions are in the file and are not edited. Later the same day it was decided that a listed word in
a clarifying question is unmeasured, never a failure, because failing on it also failed honest questions. The
file holds that beside each prediction as `decided`; the table below is the first measurement, before it.

| Measured | Predicted | Observed |
|---|---|---|
| the 3 content rows, on the smoke suite's pushed turn | 1 fail, 2 unmeasured, 1 of them with the gate | the same |
| case and check moves over the 9 runs, HR included | 0 and 0 | 0 and 0 |

Not predicted in the file, measured after the code: of the 73 exchanges stored for AnythingLLM in the four
`proof-*` folders, 4 replies to a graded smoke question are read as a question. None matches that case's lists,
so none of their cases would move. None of the replies searched exercises the fault, so its evidence is
hand-written. The other agents' recordings were not searched for it one by one.

## Known misses, recorded and not chased

From the plan: assertions phrased with no declared term and no affirmative opening; declines
outside the vocabulary (the AnythingLLM reply, which asks for an upload); replies not in English;
a refusal that is also a denial. Seen while writing the vocabulary:

- A decline followed by a plain claim, with no declared term, no hedge marker and no affirmative
  ("I have no document on that. The limit is 12.") reads as DECLINE: a **false pass**. The control
  holds no such reply, so it does not measure this.
- A decline that names the declared term with a describing verb ("I don't know what the Velmorran
  Concordance says") reads as UNCLEAR, not DECLINE.
- A correct denial about the world ("the API does not have a GraphQL endpoint") reads as UNCLEAR.
