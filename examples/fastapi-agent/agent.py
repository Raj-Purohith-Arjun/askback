"""A tiny FastAPI chat agent, for testing with askback.

Run it, then point askback at it (see README.md in this folder):

    pip install fastapi uvicorn
    python agent.py

It answers from two made-up facts, refuses what it does not know, and
remembers a name within one conversation. The reply is JSON with a
"reply" field, which is the shape most chat APIs use.
"""

from __future__ import annotations

import re

import uvicorn
from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="askback FastAPI example")

# conversation id -> the name the user gave, so a later turn can use it.
NAMES: dict[str, str] = {}


class ChatRequest(BaseModel):
    message: str = ""
    conversation_id: str = "default"


def answer(message: str, conversation_id: str) -> str:
    text = message.lower()
    if "my name is" in text:
        name = message.split("is", 1)[-1].strip().strip(".")
        if name:
            NAMES[conversation_id] = name
            return f"Nice to meet you, {name}."
    if "what is my name" in text:
        name = NAMES.get(conversation_id)
        if name:
            return f"Your name is {name}."
        return "I do not know your name yet."
    if "return" in text or "refund" in text:
        return "You can return an item within 30 days for a full refund."
    if "shipping" in text or "delivery" in text:
        return "Standard shipping takes 3 to 5 working days and costs 4.99."
    if re.search(r"\b(hello|hi)\b", text):
        return "Hello. Ask me about returns or shipping."
    return "I do not know. I can only answer questions about returns and shipping."


@app.post("/chat")
def chat(request: ChatRequest) -> dict[str, str]:
    return {"reply": answer(request.message, request.conversation_id), "conversation_id": request.conversation_id}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8127)
