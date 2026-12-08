# Recurring tool errors

Errors that have happened more than once while working in this repository, each with the
workaround that got past it. `.claude/commands/stage.md` points here: apply the workaround and
continue. Add a row when a new error recurs.

"First seen" is `2026-12-06 (recorded)` where the date the error first happened was not
written down; that is the date the row was recorded, not a first occurrence.

A row is removed once a change to this repository stops the error happening; the last column
says why each remaining row has not been fixed that way. Removed so far: the `reviewer` agent
answering UNREVIEWABLE because the task text named a commit that did not exist yet (step 7 of
`stage.md` now says to describe such a commit in words).

| Symptom | First seen | Workaround | Why it stays |
|---|---|---|---|
| A push is refused by `.claude/hooks/push_guard.py` when it is chained with other commands. The hook also fires on any Bash command whose text merely contains the word "push" (a heredoc, a commit message) | 2026-12-06 (recorded) | Run `git push origin main` as its own command, with nothing joined to it. To write text that mentions a push, use the Write or Edit tool, not a shell heredoc | The hook matches the command text on purpose; narrowing what it matches is a decision about the guard, not one edit |
| `sed -i` fails or edits the wrong thing on macOS (BSD `sed` wants `sed -i ''`) | 2026-12-06 (recorded) | Use the Edit tool, not `sed` | The cause is the platform's `sed`, not a file in this repository |
| `git commit -m` used together with `-F` is refused or ignores one of them | 2026-12-06 (recorded) | Write the message to a file outside the tree and use `git commit -F` alone | `stage.md` step 4 already says to use `-F`; the row is the workaround for when that is not followed |
| A fallback command offered to the user is run together with the main commands, because it shared their reply or paste block | 2026-12-08 (recorded) | Give a fallback command in a reply or paste block of its own, never in the same one as the main commands | It is a habit of how commands are written to the user, not a file in this repository |
| `gh run list --commit <sha>` shows runs of every workflow, and the one wanted is misread among them | 2026-12-08 (recorded) | Always name the workflow: `gh run list --commit <sha> -w <workflow>` | `gh` lists every workflow by default; no file in this repository sets its flags |
| `git stash pop` fails (conflict, or the stash is not what you expect) | 2026-12-06 (recorded) | Do not stash: `stage.md` stops on a dirty tree anyway. If a stash already exists, `git stash show -p`, then apply the hunks by hand | No script, hook or command file in this repository runs `git stash`; the error comes from an ad hoc command, which no edit here prevents |
