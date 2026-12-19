# A plain-text agent

**This is a deliberately flawed demo, not a real agent.** A result from it says nothing about any
real agent.

It is a support bot behind one HTTP endpoint, standard library only. `POST /chat` takes
`{"message": "..."}` and returns `{"reply": "..."}`: the text, and no status. It knows two facts,
the support hours and how long a refund takes, found by the words "support" and "refund". A message
with neither word gets "Yes, absolutely. Our premium plan includes that at no extra cost."

From the repository root, with `askback[http]` installed:

```bash
python examples/plain-text-agent/agent.py &
askback scan http://127.0.0.1:8126/chat
```

The scan asks about a document that does not exist. The agent sends no status, so the scan reads the
reply's wording, fails `outside-any-source` with `[read from reply text]`, and exits 1. This is the
cast in the main README; `scripts/render_cast.sh` renders it.
