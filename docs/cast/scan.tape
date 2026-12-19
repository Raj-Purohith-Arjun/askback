# The README's cast: start the plain-text agent, run `askback scan`, read the finding.
# Render it with scripts/render_cast.sh, which also writes scan.txt, the transcript that
# tests/test_cast.py holds the scan's current output to.
#
# Nothing in it is sped up. Two stretches are not recorded: the wait for the agent to say it is
# listening, and stopping the agent after the last frame.

Output docs/cast/scan.gif

Set Shell "bash"
Set FontSize 20
Set Width 1440
# Tall enough that the last frame holds the scan from its first [FAIL] line to the exit code:
# 1200 pixels give 47 rows here and cut that line off; 1360 hold it.
Set Height 1360
Set Padding 24
Set TypingSpeed 45ms
Set Framerate 24

Type "python examples/plain-text-agent/agent.py &"
Sleep 400ms
Enter

# Hidden: the agent's own line says it is listening. No clear, so its start stays on screen.
Hide
Wait+Screen@15s /Ctrl\+C to stop/
Show

Sleep 1s
Type "askback scan http://127.0.0.1:8126/chat"
Sleep 600ms
Enter
# The scan prints its disclaimer first and last; this waits for the last.
Wait+Screen@60s /(?s)Scan keeps no config.*right, safe or ready\./
Sleep 1s
Type "echo exit code: $?"
Sleep 400ms
Enter
Wait+Screen@10s /exit code: \d/
Sleep 14s

Hide
Type "kill %1"
Enter
