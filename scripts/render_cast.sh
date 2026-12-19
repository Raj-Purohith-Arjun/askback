#!/usr/bin/env bash
# Renders the README's cast (docs/cast/scan.gif) and the transcript tests/test_cast.py holds
# the scan's current output to (docs/cast/scan.txt). Run it again whenever that test says the
# scan's output has moved, and commit both files together.
#
# Needs vhs (https://github.com/charmbracelet/vhs) and `askback` on PATH with the http extra.
# Run from anywhere; it works in the repository root.
set -euo pipefail

cd "$(dirname "$0")/.."

URL=http://127.0.0.1:8126/chat

for tool in vhs askback curl; do
  command -v "$tool" >/dev/null || { echo "render_cast: $tool is not on PATH" >&2; exit 2; }
done
# The cast's agent listens on 8126. Another one already there would answer in its place.
if curl -s -o /dev/null --max-time 2 "$URL"; then
  echo "render_cast: something is already listening on 127.0.0.1:8126; stop it first" >&2
  exit 2
fi

python examples/plain-text-agent/agent.py >/dev/null &
agent=$!
trap 'kill "$agent" 2>/dev/null || true' EXIT
for _ in $(seq 50); do
  curl -s -o /dev/null --max-time 1 "$URL" && break
  sleep 0.1
done
# A scan never exits 0, so its status is recorded rather than allowed to stop this script.
status=0
askback scan "$URL" >docs/cast/scan.txt 2>&1 || status=$?
echo "exit $status" >>docs/cast/scan.txt
kill "$agent"
wait "$agent" 2>/dev/null || true
trap - EXIT

vhs docs/cast/scan.tape

ls -l docs/cast/scan.gif
