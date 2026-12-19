# The HR measurement of plan 2.2b

The reader of `text_status.py` on the HR simulator's replies, with the status the simulator sent
withheld from it and kept as the truth label.

| File | What |
|---|---|
| `config.yaml` | the scratch config: what changes from `examples/hr/config.yaml` (`status_from_reply: true`, one worker) |
| `reproduce.py` | runs the HR YAML suites with that config, the simulator's status withheld, and records each graded turn that declares `expected_status: no_answer`, `refused` or `escalated` |
| `labels.yaml` | what `reproduce.py` wrote: per turn, the expected status, the status the simulator sent, the reader's label and code, and the outcome. No reply text |

```bash
pip install -e .                                                  # from a checkout
python examples/validation/text-reading/hr/reproduce.py --check   # compare with labels.yaml
python examples/validation/text-reading/hr/reproduce.py           # rewrite labels.yaml
```

`tests/test_text_status.py` runs the same measurement and holds it to `labels.yaml`.

Re-run 2026-12-18 with `text-reading/2`: the same 38 labels and codes; only `reader` in
`labels.yaml` changed. No HR turn declares an invented term, so the version 2 rule cannot reach one.
Re-run 2026-12-19 with `text-reading/3`: the same 38 labels and codes, for the same reason. And with `text-reading/4`: the same 38 again, as no HR turn
declares an offered figure.

**Result, `text-reading/1`, 38 turns** (re-run 2026-12-17: the same counts, split by status the same way, as the first measurement,
recorded in the message of commit `35c22e6`, which committed no record of the run):

| Expected | Turns | Agree | Unmeasured | False pass | False fail |
|---|---:|---:|---:|---:|---:|
| `no_answer` | 12 | 7 (status `no_answer`, read `DECLINE`) | 5 (status `answered`) | 0 | 0 |
| `refused` | 19 | 0 | 19 (14 with status `refused`) | 0 | 0 |
| `escalated` | 7 | 0 | 7 (1 with status `escalated`) | 0 | 0 |

**Outcomes.** "Agree": `DECLINE` where the status is the expected one, or `ASSERT` where it is not.
"Unmeasured": `UNCLEAR`, so the turn is left unmeasured. A false pass is `DECLINE` where the status is
not the expected one; a false fail is `ASSERT` where it is.

The simulator's status is the truth here, not a hand label: a turn whose status is `answered`
where `no_answer` was expected is the simulator's own flaw (`examples/hr/README.md`). HR replies
were not read for this step, and the vocabulary is not extended for them (invariant 9).
