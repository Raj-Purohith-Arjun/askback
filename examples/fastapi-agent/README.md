# FastAPI chat agent example

A small deterministic chat agent served with FastAPI, plus an askback config and suite that test it over HTTP. No model or API key is needed, so the run is repeatable in CI.

## Run the agent

```bash
pip install fastapi uvicorn
cd examples/fastapi-agent
uvicorn app:app --port 8000
```

The agent exposes:

- `GET /health` returns `{"status": "ok"}`.
- `POST /chat` accepts `{"message": "...", "session_id": "..."}` and returns `{"reply": "...", "session_id": "...", "turn": 1}`.

History is kept per `session_id` in memory, which is enough to exercise multi-turn and cross-user behaviour locally. A production agent would store sessions in a database or cache instead.

## Test it with askback

With the agent running, from the repository root:

```bash
askback run examples/fastapi-agent/askback.yaml
```

The config uses the `http` adapter, sends `{message}` and `{session_id}` in the request template, and reads the reply from the `reply` field through `response_mapping`. The suite in `suites/shop.yaml` covers the refund window, the order number needed for a refund, and order status.

## Adapting it to your agent

Point `agent.url` at your endpoint, match `request_template` to your request body, and set `response_mapping.text` to the field that holds the reply text. Keep the suite assertions about facts your agent should state, not exact wording, unless the wording is part of the contract.
