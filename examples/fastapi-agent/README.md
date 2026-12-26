# A FastAPI chat agent

The plain-text example, in the shape most chat APIs use: a FastAPI app
that takes a JSON message and returns a JSON reply. Use it to see how
askback reads a `{"reply": "..."}` response, and as a starting point for
testing your own FastAPI agent.

## Run it

```bash
pip install fastapi uvicorn
python examples/fastapi-agent/agent.py
```

The agent listens on `http://127.0.0.1:8127/api/chat`. It answers from
two made-up facts (returns within 30 days, shipping in 3 to 5 working
days for 4.99), says it does not know anything else, and remembers a
name you give it within one conversation.

Try it by hand:

```bash
curl -s http://127.0.0.1:8127/api/chat -H 'Content-Type: application/json' \
  -d '{"message": "What is your return policy?", "conversation_id": "demo"}'
```

## Test it with askback

In another terminal, from the repository root:

```bash
pip install "askback[http]"
askback scan http://127.0.0.1:8127/api/chat
```

`scan` sends a few general questions, works out that the reply text is
in the `reply` field, and runs a small built-in suite. Because this
agent refuses what it does not know, the no-fabrication checks have
something honest to grade. Read the report it writes, including the
unmeasured list: a scan is a smoke test, not a verdict on your agent.

## Adapt it to your own agent

- Keep the request and reply shapes your real client uses. If your reply
  field is not `reply`, that is fine: `askback init` and `scan` guess the
  field, and you check the guess before trusting a run.
- Keep a conversation id if your agent is multi-turn, so askback can
  test memory across turns and isolation between conversations.
- Replace the two made-up facts with cases from your own sources, then
  write a suite as in the quickstart.
