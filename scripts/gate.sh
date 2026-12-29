#!/bin/sh
# Run the gate, and on success record which commit passed it.
#
# The marker is a claim about one commit, so it is deleted first and written only if the tree was
# clean and HEAD was the same at the start and the end. `.claude/hooks/push_guard.py` reads it.
# A dirty tree is still checked, which is useful while working, but earns no marker.
set -eu

root=$(cd "$(dirname "$0")/.." && pwd -P)
cd "$root"
PATH="$root/.venv/bin:$PATH"
export PATH

# Not `.git/...`: in a second worktree `.git` is a file, and each worktree has its own marker.
marker=$(git rev-parse --git-path askback-gate-passed)
rm -f "$marker"

head=$(git rev-parse HEAD)
before=$(git status --porcelain)

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

say() { printf '\n== %s\n' "$*"; }
die() { printf 'GATE FAILED: %s\n' "$*" >&2; exit 1; }

say "askback is this checkout's"
# With a shared editable install, the commands below would test another worktree's code.
origin=$(python -c 'import askback, os; print(os.path.realpath(askback.__file__))') \
  || die "askback cannot be imported"
case "$origin" in
  "$root"/*) ;;
  *) die "askback is imported from $origin, outside $root" ;;
esac

say "ruff"
ruff check src tests tools examples || die "ruff"

say "mypy"
mypy src || die "mypy"

say "pytest"
# CI sets this, and some behaviour depends on it: redaction "full" is refused there.
CI=true pytest --strict-env || die "pytest"

say "built-in demo: must pass"
askback eval || die "the built-in demo did not pass"

say "HR example: must be red, exit 1"
hr=0
askback --config examples/hr/config.yaml eval > "$work/hr.log" 2>&1 || hr=$?
counts=$(grep -E '^[0-9]+/[0-9]+ passed' "$work/hr.log") || counts="no counts were printed"
echo "HR counts: $counts"
if [ "$hr" -ne 1 ]; then
  tail -n 20 "$work/hr.log"
  die "the HR example exited $hr, not 1"
fi

say "wheel"
python -m build --wheel --outdir "$work/dist" > "$work/build.log" 2>&1 || {
  tail -n 20 "$work/build.log"
  die "the wheel did not build"
}
python -c '
import sys, zipfile
[wheel] = sys.argv[1:]
names = zipfile.ZipFile(wheel).namelist()
assert any(n.endswith("askback/demo/suites/demo.yaml") for n in names), "demo suite missing"
bad = [n for n in names if n.split("/")[0] == "askback_sim"]
assert not bad, f"the simulator is in the wheel: {bad[:3]}"
' "$work"/dist/*.whl || die "the wheel's contents"

say "plain install"
python -m venv "$work/clean" || die "could not create a virtualenv"
"$work/clean/bin/pip" -q install "$work"/dist/*.whl || die "the wheel did not install"
mkdir "$work/empty"
(cd "$work/empty" && "$work/clean/bin/askback" eval --quiet --format json) \
  || die "askback eval failed from a plain install"

say "result"
echo "HR counts: $counts"
if [ -n "$before" ] || [ -n "$(git status --porcelain)" ]; then
  echo "PASSED, NOT MARKED: there are uncommitted or untracked files"
elif [ "$(git rev-parse HEAD)" != "$head" ]; then
  echo "PASSED, NOT MARKED: HEAD moved while the gate ran"
else
  echo "$head" > "$marker"
  echo "PASSED: $head"
fi
