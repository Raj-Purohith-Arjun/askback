"""A small deterministic FastAPI chat agent for testing with askback.

Run it with:

    uvicorn app:app --port 8000

Then point askback at the config in this folder:

    askback run examples/fastapi-agent/askback.yaml
"""

from __future__ import annotations

from fastapi import FastAPI
from pydantic import BaseModel, Field

app = FastAPI(title="askback FastAPI example")

# Conversation history keyed by session id. A real agent would keep this
# in a database or cache; an in-memory dict is enough for a local example
# and makes cross-user leakage easy to spot in a test run.
_sessions: dict[str, list[str]] = {}


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    session_id: str = "default"


class ChatResponse(BaseModel):
    reply: str
    session_id: str
    turn: int


def respond(message: str, history: list[str]) -> str:
    """Return a deterministic reply, using history for follow-up turns."""
    text = message.strip().lower()
    if any(word in text for word in ("hello", "hi", "hey")):
        return "Hello. Ask me about a refund or an order and I will help."
    if "refund" in text or "return" in text:
        return (
            "Refunds are available within 30 days of delivery. "
            "Share your order number and I will start the refund."
        )
    if "order" in text:
        return "Share your order number and I will check its status."
    if history:
        return "I can help with refunds and order status. Which one do you need?"
    return "I can help with refunds and order status. What would you like to do?"


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    history = _sessions.setdefault(request.session_id, [])
    reply = respond(request.message, history)
    history.append(request.message)
    return ChatResponse(reply=reply, session_id=request.session_id, turn=len(history))
