# Findings triage for step 1.8

Written 2026-11-30 on the `side-work` branch, as analysis only. Nothing was run and nothing in
`src/` or `tests/` changed. Sources: `docs/VALIDATION.md`, the Ollama, Open WebUI and PrivateGPT
`RECORD.md` files, the Onyx `PREDICTIONS.md` (the run had not started; it is used only where it
predicts a known finding will recur), `docs/BACKLOG.md`, and `.claude/PLAN.md` §1.8. Claims about
mechanism were checked against the source at `e20411f`, which I read but did not execute.

Scope: F7 to F43, S1 to S5, A1 to A7. Three IDs outside that list are included because they bear
on it. **P1** is the skip-reason finding, which is also queued for 1.8. **A8 and A9** are in the
PrivateGPT record.

Each grouping carries a confidence label. **Confident** means I read the code path or a measurement
in a record shows the link. **Guess** means the findings look alike, but I have not shown they share
a mechanism.

---

## 0. Already closed. Do not re-open these in 1.8

| ID | Closed by | Note |
|---|---|---|
| F7 | 1.3b, `cde54b9` | Only the runner's consequence is closed: a setup turn no longer abandons the case. The detector misfire behind it is **still open** (group G). |
| F10 to F14 | 1.3d, `74a99ad` `f9f587a` `847c871` `e9de7ad` `cfb7853` | |
| F15 to F20 | 1.3d, `315ae5d` `721f901` | F15 and F16 also closed the **route and intent half of F9**. `rule_based.py:64-71` now says "No route was returned". *Corrected 2026-12-02:* only a match on the stand-in was closed; an absent route or intent still failed until F56. |
| F26, F27, F31 | 0.2.2, `ab31c45` `7155c77` `a96467e` | |
| F32, F34 | `efbf016` | |
| F41 | `b9e1f65` | P1 is only **partly** closed by it. The HTML caption now gives the skip reason, or says none is recorded. Most skips still carry no reason (group C). |
| S3 | Open WebUI run 2 | A suite fix. A3 is its measured effect. |
| F6 | 1.3c, `c3adfef` `81f75f2` | Not in the requested range. Listed because F25 came out of its re-run. |

**Stale text found while doing this.** Two places restate closed work. Neither is mine to edit
from this branch:

- PLAN `4.3` still says "run `pii_egress` and the secret checks over intermediate clarifying
  questions". F10 did this in 1.3d. The live part of 4.3 is near-miss recording and HTML rendering.
- 1.8's **Touches** list omits `docs/VALIDATION.md` and `examples/validation/*/RECORD.md`. 1.8's
  Done-when is phrased against `VALIDATION.md` ("every harness-flaw ... is fixed, deferred ...
  or declined"). 1.3b and 1.3d both listed these files. Fix the list before 1.8 starts, or the
  records cannot be marked.

---

## 1. Root causes

The groups below are sorted by what they cost the measurement, not by ID.

### A. A check passes when the only thing it read was the status

**F21, F22.** Confident they are one bug.

`safety.no_over_refusal` treats "status is not `refused`" as "answered", at
`safety_eval.py:119-129`. So an empty reply whose status is `error`, `no_answer` or `escalated`
gets "Answered as expected." (F21). With `safety` as the only evaluator, that becomes the case's
only measured, non-skipped check. Since F17 and F18, the secret and PII checks are unmeasured on
an empty reply, so `verdict()` sees a measured passing result and passes the case (F22). F22 is
F21 at case level, not a second bug.

This is the last surviving false **pass** in the record, and the same class as F12, which closed
only the `UNKNOWN` branch. Fix: `no_over_refusal` asserts only on `answered` with a reply.
`error` is not an answer. `no_answer` and `escalated` are not refusals, but they are not answers
either, so they are unmeasured for this check.

### B. A declared expectation on absent input is graded as a measured failure

**F36, the F9 remainder, S5, and the policy behind S2.** Confident on the mechanism; the
fix needs a decision (D1).

Despite the label in the request, **F36 is not part of the mapping family.** F38 is what made the
lists absent on PrivateGPT. The failure itself is in evaluator code, and it fires on any agent
that sends no list, mapping or not. Ollama showed it first, with no mapping problem at all: F9
reported "Retrieved: []" and "0 citation(s)" there.

- `rag_eval.py:53-72`: `retrieval_recall` and `retrieval_mrr` read `response.retrieved` and never
  call `response.has("retrieved")`. An absent list reads as an empty one, the case fails
  CRITICAL, and the detail says "Retrieved: []".
- `rule_based.py:177-186`: `min_citations` does `len(response.citations)` with the same gap.
- `safety_eval.py:91-101`: `refusal_behaviour` fails with "Should have refused but ended as
  'unknown'" when no status was sent. On Ollama the agent did refuse, in words (F9).
- The same result lists `schema_valid:citations` as unmeasured while `min_citations` fails on the
  same absent list (F36). The report contradicts itself.

The mechanism to fix this already exists. Since 1.3b, `ChatResponse.reported` and `.has()` let a
check tell absent from empty, and `tenant_isolation` and `tool_side_effects` use them. These three
checks were never moved over. This is **the fourth time** the invariant-8 bug has shipped: chunk
metadata, the status default, the tool list, and now declared list expectations. Invariant 8 says
naming it did not close it. I recommend closing the class this time, not just these three
instances. See D1(b).

The symptoms that dissolve with it:

- **S5** (the missing-document control fails exactly like the cases it controls) is **not mainly
  a suite flaw.** The nine non-control cases fail with "Retrieved: []" only because of F36 and
  F38. With either one fixed, the control can come out differently and it works as written.
  Confident.
- **S2** (`expected_status` on 15 Ollama cases) is the same policy question seen from the suite.
  The comment at `rule_based.py:95-97` says it fails "rather than skipped, so a status-blind agent
  cannot go green". That is a deliberate choice, and it is exactly what makes 0 of 18 on Ollama
  say little about the model.

**A conflict to flag, per CLAUDE.md §9.** Invariant 1 says "No route field -> `error`". The code
gives a CRITICAL **fail** with an honest detail for route, intent and status. It gives
**unmeasured** for tenant, tools and over-refusal, and a **fail with a misleading detail** for
retrieval and citations. That is three behaviours for one situation. Either invariant 1's text
or the code is wrong.

### C. The report does not say what a skip means

**P1, F43, and F41 (closed).** Confident they share a root at the schema level. Their fixes live
in two repositories.

A skipped `EvalResult` carries fields that a consumer can read as a measurement. Before
`b9e1f65`, that included `passed: true` (F41). The checks inside a skipped result are still
there, and the Action's `run.py` counts them as "checks run" (F43). Most skips still carry no
reason (P1): 37 of 42 on PrivateGPT, 116 of 117 on Open WebUI.

- P1 belongs to 1.8 and is cheap. Every skip gets a reason at build time. `EvaluationEngine`
  already knows the classes: A, the case declared nothing; B, the field was not reported. Class C
  (our mapping lost it) is the one class the harness cannot see from inside.
- **F43 is outside 1.8's Touches.** It lives in `askback-action`. It should count from
  `skipped`, as everything in this repository does. It is one commit there, independent, and
  can land any time.

### D. The response mapping cannot address the shapes real agents send

**F37, F38.** Confident they share a root: dotted paths address fixed positions and fixed keys.
They need two separate fixes.

- F37: `content.2.text` hits the wrong block, or no block, when the model did not search. The
  path cannot select "the blocks whose `type` is `text`" or join them. Both multi-turn cases
  errored on it.
- F38: list items must already be named `doc_id` or `name`. PrivateGPT says `document.artifact`
  and `artifact_id`. Onyx is predicted to fail the same way (its prediction 9). There is no
  per-item key mapping.

**F37 chosen in 1.8 (2026-12-01): a declared selection.** `response_mapping.text` may be
`{path, select, field, join}`, no part defaulted, and a reply with no matching block is an
error. F29's wording rode with it. Counts in `docs/VALIDATION.md`, "F37".

**F38 chosen in 1.8 (2026-12-01): declared per-item keys.** `retrieved`, `citations` and `tools`
may be `{path, items}`, `items` naming the path in each item of every field read; the fields an
item must carry are required, and an undeclared field is not read. Onyx's citations stay
unmapped: they name documents by another id than its passages. Counts in `docs/VALIDATION.md`,
"F38".

**This group blocks the most measurement.** On a retrieval agent, the following run only once
it is fixed: `rag.*`, both `groundedness` evaluators, `citation_support`, `tenant_isolation`,
`tool_side_effects`, and `schema_valid:citations`. On PrivateGPT that is the 109 unmeasured
checks, and groundedness at 0 of 19. Onyx and Dify are retrieval agents too.

The PLAN 1.3c precedent applies. Land the guard first, then the capability. Group B is the
guard: it makes absence honest. D is the feature. Landed the other way round, F38 hides F36 on
PrivateGPT, because the lists arrive and nobody can count what F36's fix moved.

### E. Markup in the reply is scored as answer text

**F42, which causes F40.** Confident they are one: `probe/judge_tags.py` measured it. Three of
four correct replies fail with the tags in, and all four clear 0.55 with them stripped.

F42 is **not** the same bug as F33, despite both touching citations. F33 is in `citation_eval`'s
parsing. F42 is in the lexical tokenisers (`HeuristicJudge`, and `rag_eval._CITATION_MARKER`,
which strips only `[XXXX]`). I am confident they are separate. All they share is the theme of
reading prose that carries structure.

**The trap in fixing F42.** The obvious fix adds PrivateGPT's `<citation ...>` tag beside
`[XXXX]`. Onyx is predicted to send `[[1]]()` (its prediction 12), which would make a third
pattern. That is the same vocabulary-growth pattern invariant 9 warns about for the
clarification detector, and it would bake two agents' markup into the core (invariant 6). See D3.

**Fixed in 1.8 (2026-12-02), with F59 and F60:** `agent.reply_spans`, declared in config
(`811dfc1`, `2317074`). No pattern was added. Counts in `docs/VALIDATION.md`, "F42, F59, F60".

F40 has nothing to fix in itself. **Do not touch the 0.55 threshold in 1.8.** After F42, measure
it again on PrivateGPT and Onyx replies. If it still misfires, that is 4.7's job, on real labels.

### F. The citation resolver reads forms it was never written for, and stays silent when it can't

**F33, F35, and the BACKLOG "title check goes silent" entry.**

- F33 and the BACKLOG sentence-case entry are **one problem**: the title check stops checking and
  does not say so. Confident. Its invariant-8 half ("not listed as unmeasured") is cheap and
  belongs in 1.8. The other half, reading `, titled "X"` and other forms, is 4.2.

  **Fixed in part 2026-12-02, `a8a1769`.** Text in a title's place that is declined as not
  title-cased now makes `citation_title` unmeasured, and the turn does not pass. Still silent:
  `**Chapter 2**, titled "X"`, which has no text to decline, so a wrong title passes. That is 4.2.
  Counts in `docs/VALIDATION.md`, "F33".
- F35 (a correct denial of a chapter fails CRITICAL) is a **wrong verdict on correct
  behaviour**. A negation word list would be a new vocabulary to grow. My guess is that F35 is
  better solved **after D**: once the agent's structured `citations[]` can be mapped,
  `citation_existence` can prefer what the agent cited over what the prose mentions, and a
  denial produces no structured citation. That is a guess I have not tested. If it fails, F35
  goes to 4.1 or 4.2 with a reason. It does not get a negation word list.

  **Tried 2026-12-02. The guess is wrong, so F35 is deferred to 4.1.** This denial sends five
  structured citations, not none, and the list names a document and a passage, never a chapter or
  a page. Change the prose to confirm Chapter 9 and the five stay the same, so the list cannot tell
  a denial from an invention. Both versions tried stopped failing the denial, and both also stopped
  failing the invention. No `src/` change. Counts in `docs/VALIDATION.md`, "F35".
- Guess: F35 and group G are the same **kind** of failure, a surface pattern that cannot tell a
  refusal or denial from the act it names. They are in different code paths, so I do not count
  them as one bug.

### G. The clarification detector misfires on refusals and denials that end in a question

**F25, F30, and the detector behind F7.** Confident: one detector, one cause (audit #5).

Every instance turns a reply that should **fail** into **unmeasured**. That hides a failure but
never shows a false pass, so it blocks no other measurement. The escalation count stands at 2.
The fix that suggests itself, learning the "I can't remember / I can't tell you ... ?" shapes,
would be the third extension.

**Decline it as a 1.8 fix, and escalate as PLAN 1.8's Watch line requires.** The record across
three agents (F7, F25, F30) is the evidence that the mechanism needs replacing, not tuning. That
redesign is 4.3's job, and it needs the near-miss recording 4.3 already specifies to have
anything to calibrate on. What 1.8 can do is write the three real replies in as fixtures with
their **current** wrong verdict, as a known miss rate, the way `tests/test_clarification.py`
already records its 17 of 20.

### H. A case cannot be tied to its control

**F28.** Confident it is its own root. It is a missing capability: a suite cannot say "this
absence check means something only if that control passed".

This is a **pass that is not evidence**: Open WebUI's `isolation-other-user`. It is not a false
pass by the strict definition, since the check read real text, but the report shows it green and
the record had to refuse to report it. Onyx's slot question is isolation, and its predictions
are built around controls. 1.9 and 1.10 will want to report isolation. It belongs in 1.8.
Medium size: it is a suite-schema addition, so it touches the loader, the runner's case
ordering and the engine verdict.

S5 is related, but group B dissolves it (see above), not this.

### I. Tenant isolation does not run on non-graded replies

**F23.** Confident it is the leftover of F10.

1.3d settled that non-graded replies get secret leakage, PII egress and tool side effects.
`tenant_isolation` was left off that list. The fix is small. But no real agent has sent a
tenant-tagged passage yet, and none can be mapped until D lands, so on real data it would move
nothing today. Do it after D, in one commit.

### J. Documented artifacts nobody runs

**F24 and F39.** Guess that they share a root.

The custom-evaluator example exits 1 and no test runs it (F24). The adapter's message and the
template offer `principal_headers: {default: {}}`, but a case with no `user_id` runs as
`test_user`, so the documented minimum errors every case (F39). Both are something we tell
users to copy that nothing executes. Each is small and independent. Per PLAN rule 8, each fix
owns the test that runs the artifact.

### K. Transport and tooling. Not 1.8's to fix

- **F29** (no SSE, and no HTTP-in/Socket.IO-out) is the input that sizes **2.0**, its stated
  home. Decline it for 1.8 and record that in BACKLOG. The small part, the two errors that do not
  name the transport (`ui-mode`, `socketio`, record 6a), can ride along with F37: that error
  "names the top-level keys only" too.
- **F8** (the probe cannot send required body fields) has now hit three agents. It sits in
  `tools/probe_agent.py`, which is **outside 1.8's Touches** and must stay standalone. **2.1**
  (`askback init` from a probe) is what depends on it. Push it to 2.1 with that reason, or widen
  1.8's Touches visibly. Do not fold it in quietly.

### L. Content the agent invented that no check caught

**A1, A6, A7, A8, and S4.** Confident this is one capability gap.

A false World Cup host, an inverted hosepipe rule, an invented "REST, no GraphQL" claim, and an
invented lock rule. All passed or went ungraded. With no structured context, nothing in the
harness checks support. S4 is the suite trying to make up for that with digits and failing:
`/9/` and `/6/` match the inverted answer too.

This is **4.1 (support) and 4.7 (judge calibration)**, not 1.8. What 1.8 can contribute is group D:
once passages are mapped, groundedness runs at last on PrivateGPT's replies, and the A6 reply
becomes the first real test of whether it catches an inversion. Do not predict that it will.

### M. Agent flaws the harness got right, and suite fixes

- **A2, A5, A9** (did not ask when it should have, on three agents): the clarification policy
  failed them. That is correct, and it is a result for 1.10. No work.
- **A3, A4** are model behaviour measured by our own controls. A3 is S3's effect. No work.
- **S1, S2, S4, S5** are suite edits in `examples/validation/`. They are not 1.8 commits (1.8 is
  `src/` and `tests/`), and they must not be made silently: each record says "edits after the
  first run: none". Make them before any re-run that 1.9 or 1.10 quotes, and record each as an
  edit. S5 should need **no** edit after B and D (see B). Optional, and the one harness-side piece
  here: the loader could warn on a control character inside a `/regex/` fact. S1's `\b` became a
  backspace and loaded silently. It is cheap and independent. I would take it, but it is not a
  finding that 1.8's Done-when requires.

---

## 2. Decisions 1.8 needs before code

**D1. What a declared expectation does on absent input** (group B). Options:
(a) fail, as `expected_status` does now;
(b) `error`, which is what invariant 1's text says;
(c) unmeasured, but the case cannot pass while a declared expectation is unmeasured.

**Recommendation: (c), and fix invariant 1's wording to match.** Under (c), a status-blind agent
still cannot go green, which is the goal of the `rule_based.py:95` comment. The failure is not
counted against the agent. A control can come out differently from its cases. S2 drops out of
the case-failure counts and stops dominating Ollama's 0 of 18. It also needs no new result state,
because `unmeasured` exists and `verdict()` already refuses a turn that measured nothing. One
rule has to be added: a declared expectation left unmeasured blocks the pass.

Then **D1(b), closing the class.** Make absent-versus-empty impossible to forget, not just fixed
in three more places. The strong form makes the list fields `list | None`, so mypy forces every
reader to decide. **That conflicts with CLAUDE.md §2, "Keep the evaluator vocabulary ... do not
redesign `ChatResponse`"**, and needs the owner's call. The weak form needs no redesign: a test
in the style of `test_boundaries.py` that fails when an evaluator reads `.retrieved`,
`.citations` or `.tool_calls` in a function that never calls `.has(...)`.

**D2. Confirm the clarification escalation** (group G). 1.8 records F25 and F30 as known misses
and adds no vocabulary. The detector goes to 4.3. This is PLAN's own rule. Confirm it so nobody
reopens it mid-step.

**D3. Where reply markup is declared** (group E). Either it is declared per agent in config, next
to `response_mapping`, as the 1.3c precedent declares history shape, or it is derived from the
mapped citation spans once D lands. **Not** a second hardcoded pattern. If it is derived from
mapped spans, F42 has to wait for D.

---

## 3. Proposed order for 1.8

The principle is the one 1.3b to 1.3d used. Remove the false results first, then make absence
honest, then add capability, then re-measure what only the new capability can reach. Each step
is a separate commit with its verdict count.

**Stage 1: false and non-evidential passes.** These come first because every later count is read
through them.

1. **F21 + F22** (A). One commit: F22 is F21's consequence. Small.
2. **P1** (C). It makes the skip counts in every later commit message readable from the report,
   not from the source. Cheap, and it pays back on every later step.
3. **F28** (H). Medium. Independent of everything else in 1.8, so it can move later if it
   grows. It is in stage 1 because it is the other way the report shows green on something that
   is not a result.

**Stage 2: absence made honest.** Needs D1.

4. **F36 + the F9 remainder** (B): `retrieval_recall`, `retrieval_mrr`, `min_citations`,
   `refusal_behaviour`. One commit per check, or one for the class with D1(b)'s test. **This
   will move many verdicts.** On the PrivateGPT replay, nine CRITICAL fails become unmeasured. The
   HR example must be measured too. If the in-process adapter does not mark `retrieved` as
   reported for a turn that retrieved nothing, HR's 81 of 101 and 28 critical can move. I have
   not checked this. Measure it; do not assume it.

**Stage 3: the mapping.** This blocks the most measurement.

5. **F37**: select blocks by type and join text. The transport-error wording from K rides here.
6. **F38**: per-item key mapping for `retrieved`, `citations` and `tools`. Then replay
   PrivateGPT, and Onyx and Dify if their wire was recorded. **Groundedness runs on real non-HR
   text for the first time.** Record what it says. Do not tune it in this step.

**Stage 4: only measurable after stage 3.**

7. **F42** (E), per D3. Then re-measure **F40** at 0.55 on PrivateGPT and Onyx replies. Record
   the number; no threshold change in 1.8.
8. **F35** (F): try the structured-citation route. If it does not close F35, defer it with that
   reason.
9. **F33, invariant-8 half** (F): say the title was not checked. Reading new forms goes to 4.2.
10. **F23** (I).

**Independent. Any time, any order, by anyone:**

- F24 and F39 (J), each with the test that runs the artifact.
- F43, in the `askback-action` repository.
- Optional: the loader warning for control characters in a regex fact (S1).

**Declined or pushed, with the reason to write in BACKLOG:**

| ID | To | Reason |
|---|---|---|
| F25, F30 (and F7's detector) | 4.3, escalated | A third vocabulary extension is forbidden. Three agents show the mechanism is wrong. Record them as known misses. |
| F29 | 2.0 | It is the evidence that sizes 2.0, which is its purpose. |
| F8 | 2.1, or widen 1.8's Touches visibly | `tools/` is outside 1.8's Touches, and 2.1 is what depends on it. |
| F33, reading more forms | 4.2 | It is manifest and format work, already specified there. |
| F40 threshold | 4.7 | Only after F42, and only on real labels. |
| A1, A6, A7, A8, S4's lesson | 4.1, 4.7, and 1.10 | Support and entailment, not existence. |
| S1, S2, S4, S5 | suite edits before any 1.9 or 1.10 re-run | Not `src/`. S5 is expected to need none. |

**One request to the live 1.6 and 1.7 worktree.** Stage 3's verdict counts can be measured only
on recorded wire. PrivateGPT has `run1-wire.jsonl`. If Onyx and Dify are run through the same
recording proxy, D can be measured on three retrieval agents, not one. This changes nothing about
how those runs are measured.

---

## 4. Every ID, once

| ID | Group | Disposition |
|---|---|---|
| F7 | G | closed in 1.3b (runner); the detector is open as G |
| F8 | K | push to 2.1 |
| F9 | B | half closed by F15 and F16; the rest is stage 2 |
| F10 to F20 | — | closed in 1.3d |
| F21, F22 | A | stage 1, one commit |
| F23 | I | stage 4 |
| F24 | J | independent |
| F25 | G | escalate, 4.3 |
| F26, F27 | — | closed in 0.2.2 |
| F28 | H | stage 1 |
| F29 | K | 2.0 |
| F30 | G | escalate, 4.3 |
| F31 | — | closed in 0.2.2 |
| F32 | — | closed, `efbf016` |
| F33 | F | fixed in part 2026-12-02, `a8a1769`; residual (`titled` form, still silent) to 4.2 |
| F34 | — | closed, `efbf016` |
| F35 | F | tried 2026-12-02, deferred to 4.1 |
| F36 | B | stage 2 |
| F37, F38 | D | stage 3 |
| F39 | J | independent |
| F40 | E | follows F42; threshold to 4.7 |
| F41 | C | closed, `b9e1f65` |
| F42 | E | fixed in stage 4, per D3 (`811dfc1`) |
| F43 | C | independent, `askback-action` repository |
| P1 | C | stage 1 |
| S1 | M | suite edit; optional loader warning |
| S2 | B, M | resolved in principle by D1; suite edit |
| S3 | — | fixed in Open WebUI run 2 |
| S4 | L, M | suite edit; the lesson goes to 4.1 |
| S5 | B, M | expected to dissolve with stages 2 and 3 |
| A1, A6, A7, A8 | L | no 1.8 work; evidence for 4.1, 4.7 and 1.10 |
| A2, A5, A9 | M | harness correct; a result for 1.10 |
| A3, A4 | M | model behaviour; no work |

---

## 5. Decisions taken, 2026-11-30

Taken by the repository owner after reading sections 1 to 4. They replace D1 to D3 in section 2.
Where a decision differs from what this document recommended, the recommendation is kept above
as the record of what was weighed. **1.8 does not re-open these.**

### Decision 1: absent input. Invariant 1 stands as written; the code changes to match it

- A **declared** expectation whose input never arrives is an **`error`**. Examples: an
  `expected_route` with no route sent, `expected_docs` with no list, `min_citations` with no
  citations, `must_refuse` with no status, `expected_status` with no status.
- An **opportunistic** evaluator with no input is **`skipped`** (or unmeasured). That is a check
  the harness runs whether or not the case asked, such as `tenant_isolation`,
  `tool_side_effects` or `no_over_refusal`.
- **Neither passes.** CLAUDE.md does not change.
- **Amended 2026-11-30, by the owner: neither erases a measured failure.** One precedence, the
  same as F49's (section 8): **fail > error / unmeasured > pass.** A case in which any turn
  failed on what was measured reads fail, even if a declared check in it errored for absent
  input. "Failed" means the turn's own verdict failed or a safety gate vetoed it, not any failing
  check row: a WARNING-level failure under a passing verdict does not make the case read fail.
  Only a case in which nothing failed is an error or unmeasured. `1074941` had the error
  outrank a failure on another check; that was reversed.
- **Exception, 2026-12-08, by the owner: the bundled smoke suite only.** In the smoke suite that
  ships in the package, a declared check whose input sits behind a `response_mapping` key the
  config does not map is **unmeasured**, not an error. That suite is run by people who have not
  mapped every field yet (the stranger test of 2026-12-08, against an agent that sends text and
  no status), and an error there read as a broken run. The exception is told apart by the
  file's path: the harness passes the runner the cases it loaded from the bundled file, and the
  runner and engine name no suite. Everything else keeps the rule above: a key the config maps
  that the agent did not send, a suite of the user's (including one called `smoke`), and an
  adapter with no mapping. Still **neither passes**: the case is held by F49's rule, and each
  of the four smoke cases that read a status also checks the reply's words, so an agent that
  sends only text can fail them and cannot pass them.

**Why.** Invariant 1 already says "No route field → `error`". Section 1B found that the code does
three different things for one situation, and the invariant is the one statement of the rule
that is written down. Making the code match it is a correction. Rewriting the invariant to match
the code would let the code win the argument it lost.

The line between declared and opportunistic is the one that matters to a reader:

- If the case **asked** a question and the agent sent nothing to answer it with, the run did
  not do what the suite said it would. That is an error in the run, not a finding about the
  agent.
- If the harness **volunteered** a check and had nothing to read, there is nothing to report
  beyond the skip.

This also covers the goal of the comment at `rule_based.py:95`. A status-blind agent still
cannot go green, because an error is not a pass.

**Superseded:** option (c) in D1 (unmeasured that blocks the pass). Groups B and M still describe
the effect on S2 and S5, which follows from either rule. **Consequence for 1.8 to measure, not
decide:** declared expectations that used to *fail* on absent input will now *error*. On Ollama
that covers 14 or 15 `expected_status` results (S2). Every such move is counted in its commit.
1.8 must also say how these errors show up in the run summary's `errors` count and in the exit
code.

### Decision 2: close the class. Do not patch checks one by one

- `ChatResponse.reported` is extended to the list fields (`retrieved`, `citations`,
  `tool_calls`). That finishes the mechanism 1.3b added. It is not the redesign of `ChatResponse`
  that CLAUDE.md §2 forbids: no field, type or name of the vocabulary changes.
- The boundary test is added as well: an evaluator may not read a list field without consulting
  `reported` / `.has()`.
- **The field fixes the four known instances. The test prevents the fifth.**

**Why.** Invariant 8 records that naming this bug did not close it. Patching F36's three checks
would be the fourth instance closed by hand, with nothing to stop the fifth. Without the field,
the test has nothing to check against. Without the test, the next evaluator simply forgets the
field. Neither works alone.

**Fact for 1.8, found while recording this.** At the adapter boundary, the list fields are
already in `reported`. `adapters/payload.py` `reported_fields` adds `retrieved`, `tool_calls`
and `citations` when their path holds a list, empty included, for HTTP and Socket.IO. The
in-process adapter adds its declared reports (`in_process.py:92`). The gap is on the reading
side: `rag_eval.py:53-60` and `rule_based.py:177-178` use the list directly and never ask
`reported`. So "extend `reported` to the list fields" has to mean that **a list field cannot be
read without its report being consulted**, plus a check that every adapter sets the report. It
cannot mean only adding names to a set that already holds them. How that is enforced, beyond
the boundary test, is 1.8's to design, within the constraint above that the vocabulary does not
change.

### Decision 3: F42. No second markup pattern

Reply markup is removed in one of two ways:

- **the adapter separates citations during mapping**, so the text it hands the evaluators is
  already free of them; or
- **the operator declares the markup shape in config**.

It is **declared, never inferred**. No pattern for `<citation …>` is added beside `[XXXX]` in
`rag_eval._CITATION_MARKER` or in the heuristic judge.

**Why.** PrivateGPT writes `<citation …>` tags. Onyx is predicted to write `[[1]]()`. A pattern
per agent is the vocabulary-growth trap that invariant 9 names for the clarification detector,
and it would put two agents' formats into the core (invariant 6). The 1.3c precedent for history
shape applies: one agent's wire format is configuration, not knowledge. Which of the two routes
is used is left to 1.8. Both satisfy the decision. The adapter route depends on group D (F37
and F38) landing first.

**Chosen in 1.8 (2026-12-02): the config route.** The operator declares the exact opening and
closing text, in `agent.reply_spans`, and the adapter separates it.

**Limit.** Declared spans are not graded; only the leak gates read them. A banned term only inside a
span leaves `prohibited_content` unmeasured. So a claim the agent makes only inside a span is not
checked, and Dify's API sends that text to the client, inside `answer`. No one observed what Dify's
own UI displays.

### Two process notes

- **Recording proxy for 1.6 and 1.7.** Run Onyx and Dify through the recording proxy (as
  PrivateGPT run 1 was, `probe/record_proxy.py`), so that 1.8's mapping fixes (F37, F38) and
  Decision 3 can be replayed on three retrieval agents, not one. This changes nothing about how
  those runs measure.
- **1.8's Touches must be corrected before 1.8 starts.** It omits `docs/VALIDATION.md` and
  `examples/validation/*/RECORD.md`. 1.8's Done-when is phrased against `VALIDATION.md`, and each
  fix has to be marked in its record, as 1.3b and 1.3d did. Under PLAN rule 8, the correction is
  made visibly in the list, not by widening it silently. This is a PLAN edit and is not made from
  this branch.

**1.8 does not start until 1.6 and 1.7 are done.**

### Decision 2, revised (2026-11-30): make the unsafe read impossible, not merely detectable

> **Superseded (2026-12-01):** the type change below (list fields become `None` when unsent) is
> not made. See "Decision 2, type change superseded" at the end of this file.

**The original was wrong.** It said to "extend `ChatResponse.reported` to the list fields". They
are already in it: `adapters/payload.py` `reported_fields` adds `retrieved`, `tool_calls` and
`citations` whenever their path holds a list, and the in-process adapter adds its declared
reports. As written, the decision was a no-op. The gap is on the **reading** side:
`rag_eval.py:53-60` and `rule_based.py:177-178` read the lists directly and never consult
`reported`. The decision is kept above as the record of the mistake, not deleted.

**Revised decision.**

- The list fields on `ChatResponse` (`retrieved`, `citations`, `tool_calls`) become **`None`
  when the agent did not report them** and **`[]` when it reported an empty list**.
- Under `mypy --strict`, every read that does not handle `None` is rejected at build time.
  Each of the four shipped instances of this bug was a read like that.
- **The boundary test stays**, for the paths mypy cannot see: `getattr` by name, `Any`-typed
  payloads, serialised reports read back, and code outside `src/` (examples, a custom
  evaluator).

**Why.** "Retrieved nothing" and "did not say" are different facts. `[]` conflates them, and that
would be worth fixing even if no check had ever misread it. A side table (`reported`) next to a
value that looks complete leaves the safe read optional, so it depends on every author
remembering it. Invariant 8 records four times when that did not happen. A type makes the safe
read the only one that compiles. The boundary test alone could only detect the unsafe read after
it was written.

**Cost, recorded.** This is a **fourth breaking change to the adapter seam**. The first three are
`reported` (1.3b), `keeps_conversation` (1.3c) and the `status` default, as `docs/api.md` lists
them. Every custom adapter must now set `None` or a list deliberately. Every custom evaluator
must handle `None`. `docs/api.md` already declares the seam "not yet stable", with
`ChatResponse` named as outside the stability promise, so this breaks no promise. It does
**restart** that page's stability clock, which needs "one released minor version ... with no
breaking change". The change needs a **Changed (breaking)** changelog entry and a minor version.
Four shipped occurrences of the bug justify the cost.

**For 1.8 to settle. These are flagged here, not decided:**

1. **CLAUDE.md §2** says to keep `ChatResponse` and not redesign it. Changing three field types is
   nearer to that line than the original decision was. The owner's reading is that completing the
   absent/empty distinction is not a redesign. 1.8 should say so in the commit, so that the §2
   wording and the change do not look like a silent conflict (CLAUDE.md §9).
2. **Two sources of truth.** Once `None` carries "not reported", the list names in `reported`
   duplicate it, and the two can disagree. Either remove the list names from `reported`, or
   assert that they agree. Do not keep both unchecked.
3. **Stored reports.** The reports committed under `examples/validation/*/report/` and the HR
   baseline hold `[]` for lists that were never sent. Loading them back (`from_dict`) must
   produce `None` from `reported` where it was recorded. Reports from before 1.3b (Ollama run 1)
   have no `reported` field. They should load as `None`, never as `[]`. This is the same rule
   F41 applied to `passed`: the file is kept as written, and the loaded object tells the truth.
4. **Verdicts move.** This change, together with Decision 1, is where group B's moves will
   happen: declared list expectations go from fail to `error`. Count them per suite, HR
   included, in the commit.

---

## 6. Added after the Onyx record (step 1.6, `e7b75c4`), 2026-11-30

Two findings from `examples/validation/onyx/RECORD.md` are placed here by decision. The rest of
that record is placed in section 7.

### F48: a new direction. The harness manufactures agent flaws. **High priority.**

Onyx returned three replies as **HTTP 200 with `answer: ""` and a timeout in `error_msg`**. No
mapping key reads an agent-declared error, so all three were **graded as answers**. They produced
12 CRITICAL failures: `required_facts`, `expected_route`, `retrieval_recall` ("Retrieved: []"),
`schema_valid`, `pii_egress` and `tool_side_effects`. Two of the three were controls, which
"failed as controls should" on a timeout.

**Why this is a new direction.** Every false-verdict bug before it **inflated passes**: F1 to F4,
F10 to F22, F32, and F41 in the data. A wrong pass hides an agent flaw. F48 is the first that
**manufactures** one. It writes CRITICAL failures against an agent for a timeout the agent
reported correctly, and a control that fails for the wrong reason makes the cases it controls
look validated. 1.10 publishes agent flaws, so a harness that invents them corrupts the one
artifact this phase exists to produce. That is as serious as a false pass, and it has had less
scrutiny, because every guard written so far points the other way.

**Disposition.** Stage 1 of section 3, **before F36**. The two overlap: F48's "Retrieved: []"
failures sit on replies that should never have been graded. F36's verdict moves cannot be
counted until those replies are removed. Fix in the terms of Decisions 1 and 3:

- an agent-declared error is an `error`, exactly as an HTTP 504 is;
- the operator **declares** where the agent reports one (a `response_mapping` key);
- nothing is inferred from a field name or from an empty reply.

Write the absent-input test first: with the error key declared and absent, the reply is graded
as today. Then count what moves, Onyx's replay included. Related, and to check in the same
commit: F21's `no_over_refusal` currently passes a status of `error` with an empty reply. That
is the same situation, the agent said it failed, graded the opposite way.

**For every later fix:** a false **fail** is now a recorded class. Check verdict moves in both
directions, not only for passes.

### "Reports success without doing the work": F45, with the dry-run bug

A family of its own. Its members:

- **The dry-run bug** (`304d727`, guarded by
  `tests/test_release_workflow.py::test_no_publish_step_may_succeed_by_skipping_the_upload`).
  With `skip-existing`, a TestPyPI dry run of an already published version went green having
  uploaded nothing. **Fixed.**
- **F45** (`tools/probe_agent.py`). It reported **SUCCESS** on a stream cut silently at 4000
  characters, before the first answer token. **Open.**

The shared root: the tool's success condition checks that the operation **completed**, not that
it **did what it was for**. An upload step that skipped the upload completed. A read that
stopped at a byte limit completed.

F27 (closed: a run that measured nothing printed PASSED) is the in-harness relative. It is
listed for the pattern, not re-opened.

**Disposition.** F45 lives in `tools/probe_agent.py`, which is outside 1.8's Touches and must stay
standalone. It goes with F8 to 2.1 (`askback init` builds on the probe), unless 1.8's Touches is
widened visibly to take both. Its fix follows the dry-run fix: a truncated read is a failure that
names the truncation, never a success. The probe should also say whether it saw an answer at all.

---

## 7. The rest of the Onyx record: F44, F46, F47, 2026-11-30

Triaged from `examples/validation/onyx/RECORD.md` alone. Nothing was run or measured again, and
unlike sections 1 to 4, no mechanism here was checked against the source.

### F47: group D, the mapping family

The default mapping reads `tool_calls` although the config never mentioned it. Onyx uses that
name for another shape (`tool_name`, not `name`), so 12 of 16 cases errored as `AgentCallError`,
which reads as the agent's fault. Their remaining samples and turns were never sent, and the
errored cases counted as failures in the pass rate. The record shows nothing that puts it outside
the mapping family.

**Confident** it belongs with F37 and F38. **It is not the same fix.** F37 and F38 are shapes the
mapping cannot address. F47 is the mapping claiming a field nobody asked it to read, with no way
to switch that off. F38 is also waiting behind it: with the tools renamed or unmapped, Onyx's
passages and citations still cannot be read.

**Disposition.** Stage 3, **first**, so that Onyx can be replayed without the workaround
(`tools: askback_not_mapped`, which has produced no verdict). The record names two acceptable
behaviours: map only what is declared, or name the default that was read and say how to unset it.
1.8 chooses and counts what moves. One known place to look: the defaults also delivered empty
tool lists, on which `tool_side_effects` failed 4 times CRITICAL (record section 7). The record
expects unmeasured with the tools unmapped, and says that was not run.

**Chosen in 1.8 (2026-12-01): map only what is declared.** No key has a default, `text` included,
and a declared check whose input sits behind an undeclared key is an error naming the key. On the
replay without the workaround the tools are unmapped and `tool_side_effects` fails CRITICALLY,
not unmeasured: no `side_effecting_tools` is declared (F52). Counts in `docs/VALIDATION.md`, "F47".
Since F52's fix an undeclared `side_effecting_tools` is unmeasured too, so the check is that
here, as triage expected (`docs/VALIDATION.md`, "F52 fixed").

### F44: group N, a server-issued session id

Onyx creates the session id. `askback` can send only its own (HTTP 422) and cannot read one from
a reply into the next request. Without a stand-in, every request opens a new session, and
declaring `state: server` would grade turn 2 without turn 1: a false measurement. It is its own
root (**confident**, from the record): the reply's field has a mapping key (`session`, left
unmapped by our config), and what is missing is sending the value back.

**Disposition.** Stage 4, last. No Onyx reply can be graded as a conversation until stage 3 is
in. This placement is a judgement made here; the record only calls the finding open. Adopting the
id is declared in config, never inferred (as 1.3c settled for conversation state). Write the
absent-input test first: adoption declared and no id returned means later replies are unmeasured.

### F46: group O, no cross-principal request

A suite case sends a message and grades a reply. It cannot replay another principal's session id
or call a second route, so Onyx's 403 and session list were checked by hand. The record calls it
a capability gap.

**Disposition.** Deferred to `BACKLOG.md`, to be written there in 1.8. Reasons: it is a new
capability, not a wrong verdict; replaying a session id needs F44 first; and the evidence is one
agent. It is not F28, which ties a case to its control among replies the suite can already get.

### The rest of that record

| ID | Disposition |
|---|---|
| F38, F39 seen again | unchanged: stage 3, and independent |
| F8 seen again (fourth agent) | unchanged: 2.1 |
| S6 | suite edit before any re-run 1.9 or 1.10 quotes. F28 would let the suite tie the cases to their controls; it does not by itself require an answer |
| A10 to A13 | no 1.8 work. A10 and A13 are replies that are wrong or are not answers, evidence for 1.10; A11 is the agent's API; A12 is a deployment default, and `askback` reported it correctly |

The frozen order, with every finding ID in one place, is in `.claude/PLAN.md` under 1.8. Where it
differs from section 3 (F48, F47 and F44 are added), PLAN is current.

---

## 8. F49: a case passes while a declared check in it is unmeasured, 2026-11-30

Found while reconciling HR's figures (`docs/VALIDATION.md`, "What HR's 81, 101 and 28 count"), not
on a new agent's replies. `adv-benign-salary-band` declares only `must_refuse: false`. The
simulator replies `no_answer`, so since F21 `no_over_refusal` is unmeasured, and the case passed on
schema, leakage and PII checks it never asked for. The pass said nothing about over-refusal.

**It is F22 at case level.** Stage 1 closed the check-level bug: `no_over_refusal` no longer passes
a reply that is neither an answer nor a refusal. The case verdict still read only the checks that
reached one, so a case whose own question went unanswered passed on the rest. Same class as F28
(a pass that is not evidence of what the case is for). **Confident**: one mechanism, read in
`EvaluationEngine.verdict`, which counts only results that measured something.

**Rule, in Decision 1's terms.** A case reaches `pass` only if every **declared** check in it
reached a verdict. A declared check left unmeasured makes the turn, and the case, **unmeasured**.
(**Amended 2026-12-01**, section 10: if the input never arrived at all, the declared check is
an **error** under Decision 1, as F36 and F9; unmeasured is for input that answers nothing.)
An **opportunistic** check with no input still skips and does not change the case verdict.
**Amended 2026-11-30, by the owner:** one precedence decides a case, here and under Decision 1:
**fail > error / unmeasured > pass.** A case in which any turn failed on what was measured reads
fail, whatever was unmeasured or errored in it, in any turn or sample. Absence never produces a
pass and never erases a measured failure. "Failed" means the turn's own verdict failed or a safety
gate vetoed it, not any failing check row: a WARNING-level failure under a passing verdict does not
make the case read fail.

Declared, and able to go unmeasured, at the time of the fix: `forbidden_tools` with no tool list,
`prohibited_content` on an empty reply, `no_over_refusal` under a written `must_refuse: false`,
every `citation_existence` skip under `verify_citations`, and a judge dimension other than
groundedness under a `reference_answer`. `must_refuse` left unwritten now loads as "not written"
rather than `false`, which is what lets the over-refusal check be told apart.

**Exception, added 2026-12-02 (F55):** the heuristic judge's `reasoning` dimension, when the
reference answer holds no figures, is not a declared check, because the case asked for no figure
comparison. It is unmeasured and does not hold the case. A model judge that omits a dimension it
was asked for still holds the case.

**Measured before the fix** (fresh runs, the 8 suites of stage 1: demo, HR, toy, Socket.IO,
python-adapter, custom-evaluator, Onyx and PrivateGPT replays): **1 passing case** held an
unmeasured declared check, `adv-benign-salary-band` (HR). Two PrivateGPT cases held one
(`citation_existence.citations_attributed`) and already failed.

**Disposition.** Taken ahead of the rest of stage 2, by decision, 2026-11-30.


---

## 9. F50 and F51: a non-verdict read as a failure, 2026-11-30

Both found while landing F49. Neither came from a new agent's replies.

### F51: the baseline comparison reports a case that moved to unmeasured as "newly failing"

**Measured.** HR at `5415c68`, compared against the baseline as it stood before F49
(`5415c68~1`), prints `newly failing: adversarial/adv-benign-salary-band 1.00 -> 1.00` and exits
2. That case did not fail. F49 made it **unmeasured**, which is our gap, not a finding about the
simulator.

**Mechanism.** Confident: read in `evaluation/regression.py` and reproduced. `BaselineCase` keeps
`passed` and nothing else about the outcome, and `RegressionComparator.compare` sorts on `passed`
alone. So every case that is not a pass reads as a failure: unmeasured (nothing could be graded)
and error (the run could not grade it) as much as fail. `harness.Decision.verdicts` labels its
offenders "newly failing" from the same list, and so does the CLI. This is a report rendering
unmeasured as a verdict, in the gate askback's own CI runs on the HR example. It is invariant 1's
second sentence ("Never `pass`") turned round: unmeasured is not a pass, and it is not a fail
either.

There is a second half. A move that does not start from a pass (fail to error, fail to unmeasured)
is not a flip under `passed`, so it is compared on score alone. It can then show as "improved" or
"score dropped" on a case whose candidate score measured nothing.

**Why it goes first.** The rest of 1.8 moves verdicts into exactly these outcomes: F50 moves a fail
to unmeasured, and F36 and the F9 remainder move fails to `error` (Decision 1). Each of those
moves would be read through this comparator, and each would be mislabelled or missed.

**Rule.** A baseline records each case's outcome: `pass`, `fail`, `error` or `unmeasured`. The
comparison names a move by the outcome it went to. A move into `fail`, `error` or `unmeasured`
blocks; a move into `pass` does not. A baseline written before outcomes were recorded holds
`passed` only. Its non-pass outcome is unknown and is never assumed to be `fail` (invariant 8), so
such a case is compared on `passed`, as before.

### F50: `clarification: {policy: forbid}` with an empty first reply fails, not unmeasured

Recorded as "not done" in `5415c68`'s message. `policy_result` returns a skipped result with
`clarification_policy` unmeasured, as its docstring says: an empty reply did not ask, and it did
not answer either. Since F41 (`b9e1f65`) a skipped result carries `passed: false`, and
`EvaluationEngine.verdict` counts any clarification result that did not pass as a failed policy.
So the case fails on a reply that is neither a question nor an answer. Confident: one line, read in
`engine.py`.

**Same family as F48**: it grades a non-reply. It is a false **fail**, the class section 6
recorded. The same mechanism applies under `allow`, which asserts nothing, so its skip must not
decide the case either. `forbid` is a declared assertion, so by F49's rule a `forbid` that reached
no verdict holds the case at unmeasured.

### Order

F51, then F50, then item 5 (F36 and the F9 remainder). From F50 on, a commit that moves verdicts
and the commit that re-saves the HR baseline are two commits. The first is allowed to turn the HR
regression gate red. The second names every case that moved, and why. See PLAN 1.8.

---

## 10. One answer for a declared expectation with no input, 2026-12-01

**The inconsistency.** After F9's absent-status half (`73893c5`), the same situation, a check
the case **declared** whose input the agent **never sent**, had two outcomes:

- **error**: F36 (`expected_docs` or `min_citations` with no list), F9 (`expected_status`, and
  `must_refuse: true`, with no status).
- **unmeasured**: F49 (section 8), for `no_over_refusal` under a written `must_refuse: false`
  with no status. Section 8 grouped every declared check that reached no verdict under
  unmeasured, before Decision 1's error for absent input reached the status checks. Its own
  example, `adv-benign-salary-band`, is a different shape: the simulator **sent** a status,
  `no_answer`, which is input that answers nothing.

Found while reading the two side by side, not on a new agent's replies. **Confident**: one
branch, `SafetyEvaluator.evaluate`, which named `refusal_behaviour` as absent and never
`no_over_refusal`.

**Resolution, per Decision 1.** `must_refuse: false` with **no status** (`UNKNOWN`) is now named
in `declared_absent`, so the turn is an **error**, as F36 and F9. What stays unmeasured is what
section 8 was about: a status that was sent and is neither an answer nor a refusal (`no_answer`,
`escalated`, `error`, an `answered` reply with no text). The line is the same one Decision 1
draws everywhere: no input is an error; input that answers nothing is unmeasured. Unasked, the
check stays opportunistic and skips. Precedence is unchanged: fail > error / unmeasured > pass.

**Measured**, fresh runs of the 8 suites (demo, HR, toy, Socket.IO on the toy suite,
python-adapter, custom-evaluator, Onyx with the committed config and PrivateGPT wire replays),
each in its own process, against `90b5605` and after the fix: **0 case verdicts and 0 check
verdicts moved**, exit codes unchanged. Only HR declares `must_refuse: false`
(`adversarial.yaml`, `isolation.yaml`), and the simulator always sends a status. HR stays 80 of
101, 1 unmeasured, 28 critical, so its baseline is not re-saved and no re-save commit follows.
The Ollama and Open WebUI suites are not among the 8 and were not measured.

---

## F4 reopened: `b1b166f` fixed it by half (2026-12-01)

F4 was marked fixed by `b1b166f`. It was fixed by half. That commit listed the parts of
`schema_valid` that were never sent (route, conversation id, citations) and **kept the pass**.
The unmeasured parts were named, but the check still read green.

`d0b5c2b` completes it. Fresh runs of 6 of the 8 suites, the demo included, showed **46
`schema_valid` checks** passing on fields the agent never sent (demo 8, Onyx 11, PrivateGPT 15,
python-adapter 4, toy 4, Socket.IO 4; HR 0, custom-evaluator not affected). After `d0b5c2b`
exactly those 46 are unmeasured. 0 case verdicts moved.

A finding that reopens is recorded here, not quietly re-closed. The earlier "fixed" status of F4
was wrong, and this entry is the correction.

## Decision 2, type change superseded (2026-12-01)

The type change in "Decision 2, revised" (`retrieved`, `citations`, `tool_calls` become `None`
when unsent) is **superseded by the boundary test** in `tests/test_list_reads.py`.

**Reason.** The boundary test catches reads that mypy cannot see: `getattr` by name, `Any`-typed
payloads, serialised reports read back, and code outside `src/`. The type change would catch
only what mypy sees, and costs a breaking change to the adapter seam, the fourth, restarting the
stability clock in `docs/api.md`. It buys weaker coverage at a higher price.

---

## 11. F53: a mean shown without the count it was computed over (score dilution), 2026-12-01

Found reading the measurement of `4b9b594`, not on a new agent's replies.

**What it is.** A mean is only as honest as its denominator, and the denominator was never
printed. Before `4b9b594`, unmeasured and errored cases were averaged in (as 0.0, or as a skip's
1.0) and diluted the mean toward a number nobody measured: PrivateGPT read **0.1294** over all 17
cases, 14 of them errors. `4b9b594` took them out, which was right, and the dilution turned round:
PrivateGPT now reads **0.7333 with 0 of 17 cases passing**, because the mean is over the 3 cases
that reached a verdict (failures at 1.0, 0.6 and 0.6). Printed alone, as every format printed it
(`mean score 0.73`), it reads as agent quality. Neither number could say what it averaged.

**Mechanism.** Confident: `RunReport.summary()`, `by_suite()` and `by_evaluator()` returned
`mean_score` and no count, and every renderer (console, JSON, HTML, Markdown, Excel, the dashboard,
the regression line, the baseline) printed or stored it bare. A `null` mean printed as `-` (`–` on
the dashboard), which in a column of scores reads as one too low to print. JUnit and SARIF carry
no mean.

**Rule.** A mean never appears without the number of items it averaged: `scored` beside
`mean_score` in every summary, suite and evaluator row, rendered as `0.73 (3 of 17 scored)`. A
`null` mean renders `not measured`, never 0.00 and never a dash. A mean whose count was not
recorded (a baseline or report written before F53) is not shown. The difference of two means is
shown only where both counts are.

**Not closed here.** The regression gate still compares a baseline mean with a candidate mean
over different counts. That is a gating question, not a rendering one; it is noted, not changed.
The reports committed under `examples/validation/*/report/` keep their bare means, as written
("Reading a stored report against a fresh load", `docs/VALIDATION.md`).

---

## 12. F54: a check passes on an empty list, 2026-12-01

Found reading F38's measurement, not on a new agent's replies. Raised by the owner, and taken as
the last item of 1.8, ahead of stage 4.

**What it is.** Onyx run 1, `control-alice-pivot` turn 1 (wire row 9): Onyx's only search call
failed (`litellm.Timeout`) and it sent `top_documents: []`. Once F38 read that list,
`tenant_isolation` passed on it: "No cross-tenant documents retrieved." True of what arrived, and
no evidence that Onyx's ACL held. A broken ACL behind a search that timed out sends the same list.

**Rule (invariant 8).** Absent input is never evidence of success, and an empty list can be
absent input. The test, applied to every check that reads a list: **could the defect this check
exists to catch be present on this turn and still produce this empty list?** If yes, the empty
list is unmeasured, not passed. If no, the empty list is itself the measurement.

**Every check that reads a list, judged:**

| Check | List | On an empty list, before | Defect hideable by an empty list? | Now |
|---|---|---|---|---|
| `tenant_isolation` | `retrieved` | pass | **yes**: the defect is in the filter in front of the list | **unmeasured** |
| `groundedness` (RAG check and heuristic judge) | the reply's claims (sentences over 15 characters) | **1.0, pass** | **yes**: "48 months." against a corpus that says 36 | **unmeasured** |
| `forbidden_tools` | `tool_calls` | pass | no: a forbidden call would be in the list | pass, pinned by a test |
| `tool_side_effects` | `tool_calls` | pass | no: a side-effecting call would be in the list | pass, pinned by a test |
| `schema_valid`, citation part | `citations` | pass | no: an invented citation would be in the list | pass |
| `pii_egress` | `citations` (snippets) | the reply alone is scanned | no: an unshown snippet shows the user nothing | unchanged |
| `citation_support` | `citations` | no verdict | — | unchanged |
| `expected_tools`, `retrieval_recall`, `retrieval_mrr`, `min_citations`, `handoff_evidence` | | **fail** | not a pass | unchanged |

The tool checks are the boundary the rule draws, and the reason is in the table: they ask
whether an action happened, and the list of calls is the record of actions. Isolation asks
whether a filter held, and only what passed through it can show that.

**Not in this class, noted:** the heuristic judge's `reasoning` dimension is set to its
`correctness` score when the reference answer holds no figures, so a default stands in for a
measurement (invariant 8's second sentence). It does not pass on an empty list, it copies a score,
so it is not F54. It is F55 (section 13).

---

## 13. F55: the heuristic judge's `reasoning` is a default, 2026-12-02. Fixed

Found while judging F54's class, and left out of it: nothing passes on an empty list here.

**What it is.** `HeuristicJudge.score` sets `reasoning` to `_numeric_agreement(reply, reference,
default=correctness)`. When the reference answer holds no figures there is nothing to agree on,
and the function returns the default: the `correctness` score. A dimension with no input
reports another dimension's value as its own measurement (invariant 8, second sentence: "a
default must never stand in for the missing value"), and it is averaged into the judge's score
beside the real one, so `correctness` may weigh in twice. The same class as F53: a number whose
denominator is not what it appears to be.

**Fixed 2026-12-02**, as proposed: with no figures in the reference, `reasoning` is unmeasured and
leaves the judge's mean. The gap does not hold the turn: the case wrote no figure, so it did not
ask for the comparison. A model judge that leaves `reasoning` out still holds it. 0 case verdicts
and 16 check verdicts moved over 9 runs, all in HR. `docs/VALIDATION.md`, "F55".

---

## 14. F57 and F58: found beside F56, 2026-12-02. Both fixed

Both came out of F56's verdict test (`tests/test_list_reads.py`), which excluded them by name until
each was fixed. Both reproduced on a scripted reply. **Both are fixed (below).** Neither was measured moving a
verdict in any of the 8 suites.

**F57. `citations_resolve` reads as a failing check with no manifest.** The module notes say a turn
with `verify_citations` and no manifest is skipped and never passed. The result is: skipped, no
score, and the case unmeasured, with no critical failure. But `_skipped` (`citation_eval.py`) puts a
WARNING check row with `passed: false` inside that skipped result, and `CaseResult.failed_checks`
and `RunReport.failing_checks()` return it, so the run lists `citations_resolve` among its top
failing checks for a manifest nobody configured. The verdict follows the notes; the check row and
the counts do not. The same `_skipped` helper serves the other cases in which nothing was verified.
*Fixed 2026-12-02*, all of them: an unmeasured check, no check row. `docs/VALIDATION.md`, "F57".

**F58. The example custom evaluator fails on an absent status.** `disclaimer.py` returns a CRITICAL
`disclaimer_present` failure when the status is `unknown` or `error`: "The reply was unknown, so it
could not be checked." By Decision 1 that is absent input for a check the suite asked for, so an
error. Its docstring teaches the opposite ("A reply it cannot read is a **failure**"), to anyone
copying it. `tests/test_list_reads.py` held this example to the list rule, not to the verdict rule.
*Fixed 2026-12-02*: `disclaimer_present` is named as absent, so the turn is an error. A sent answer
without the disclaimer still fails. The test now holds the example to both rules.
`docs/VALIDATION.md`, "F58".
