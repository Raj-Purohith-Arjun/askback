---
description: Do one task from start to push. Tests first, gate, one review. Wording findings are fixed; a substantive one stops it.
argument-hint: "<task>"
disable-model-invocation: true
---

The task: $ARGUMENTS

Do the steps in order. Where a step says **stop**, do nothing further: report what happened and
leave the work where it is.

## Errors that have happened before

If a command fails with an error listed in `.claude/RECURRING.md`, apply the workaround in that
row and continue. If a **new** error happens a second time, add a row to that file and continue,
unless it matches a stop condition in this file or in `CLAUDE.md` section 3: then **stop**.

## 1. Check where you are

Run `pwd`, `git status -sb` and `git rev-parse HEAD`, and print the result. Remember this HEAD as
the **start sha**. **Stop** if:

- this is not the askback repository;
- the tree has uncommitted or untracked files;
- HEAD is detached and the task does not name a branch to create. If it names one, create it with
  `git switch -c <branch>`.

## 2. Read

Read only what the task names, and the matching test files. If you must read another file, do, and
list it in the report. If you must **edit** a file the task does not cover, **stop** and say which
and why.

## 3. Test first, then change

- Write the test. Run it. See it fail for the right reason.
- If the task adds or changes a check, the first test is the one where its input is absent, and it
  asserts that the check does not pass (invariant 8).
- Make the smallest change that does the task. Docs that describe the behaviour change with it.
- Run those tests. If a verdict moves in any suite, count how many, and put the number in the
  commit message. Never change a threshold, weight, vocabulary or fixture to move it back.

## 4. Check your prose, then commit

Check what you wrote in comments, docstrings, docs, the CHANGELOG and the commit message. Find each
sentence with every, all, each, only, never, always, no or cannot, or with a count. Verify it, or
narrow it to what you verified.

One conventional commit. Its `Co-Authored-By` line names the model that is running now. Write the
message to a file outside the tree and use `git commit -F`: the hook refuses some commands that only
mention a push.

## 5. Rebase

- On `main`: `git pull --rebase origin main`.
- On a branch that is on origin: `git pull --rebase origin <branch>`.
- On a branch that is not on origin yet: skip this step.

Never rebase a branch onto main here. That would need a force push later; `/merge-b` does it safely.
On a conflict: `git rebase --abort`, then **stop**.

## 6. Gate

Run `scripts/gate.sh` as its own command, with nothing joined to it. It takes more than five
minutes, so run it in the background and wait for it to finish.

- It failed: undo your commit but keep the changes, with `git reset --soft HEAD~1` (one per commit
  you made in this run). Then **stop**.
- It printed `PASSED, NOT MARKED`: **stop** and report the reason it gave.

Keep the HR counts line for the report.

## 7. Review

Find the base: `origin/main` on main, `origin/<branch>` on a branch that is on origin, otherwise
`git merge-base HEAD origin/main`. Write the review file:

```bash
mkdir -p .claude/scratch   # ignored by git, and inside this worktree so the reviewer can read it
review="$PWD/.claude/scratch/review.txt"
{ git log --reverse --format='commit %H%n%B' <base>..HEAD; git diff <base> HEAD; } > "$review"
echo "$review"
```

Call the `reviewer` agent. Give it that path and the task text, and nothing else: not your reasons,
and not your summary. If the task text names a sha of a commit made in this run, describe that
commit in words instead: the reviewer answers UNREVIEWABLE when a named commit is not in the file.

The review runs once. Do not argue with its findings. Act on the last line of its answer:

- `VERDICT: CLEAR`: go on to step 8.
- `VERDICT: FINDINGS`, all of them wording: fix each one to what the evidence supports, and check the
  new sentences as in step 4. Amend the fixes into your commit, then do steps 5, 6 and 8. No second
  review. List the fixes in the report.
- `VERDICT: FINDINGS`, any of them substantive: **stop**, and report the findings word for word. Fix
  none of them. The commit stays, unpushed.
- Anything else, including an error or no verdict: **stop**, and report it. The commit stays,
  unpushed.

A finding is substantive if it is in categories 1 to 5, or if its wording hides a behaviour gap or a
user-facing break that is not listed. If you cannot tell, it is substantive.

## 8. Push

The push is its own command:

- On `main`: `git push origin main`
- On a branch: `git push -u origin <branch>`. Never to main.

If it is rejected because origin moved, do steps 5, 6 and 8 once more. If it is rejected again,
or the hook refuses it, **stop**. Never look for another way to push.

## 9. Report

- the sha, and where it was pushed, or that it was not
- tests added
- gate result, with the HR counts
- the reviewer's verdict, and the wording fixes made after it
- files read or verdicts moved that the task did not mention
- blockers only (`CLAUDE.md` section 10)
