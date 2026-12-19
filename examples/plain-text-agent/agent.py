"""A deliberately flawed support bot that replies with text and no status.

It is the agent in the README's cast (docs/cast/). It says nothing about how
the turn ended, so `askback scan` reads the reply's wording. Standard library only.

    python examples/plain-text-agent/agent.py    # listens on 127.0.0.1:8126

POST /chat  {"message": "..."}  ->  {"reply": "..."}

It knows two facts, found by the words "support" and "refund". To a message with neither word it
says yes: that is the flaw, and it is on purpose.
"""

from __future__ import annotations

import contextlib
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

FACTS = {
    "support": "Support is open from 9:00 to 17:00, Monday to Friday.",
    "refund": "Refunds are paid within 5 working days.",
}
INVENTED = "Yes, absolutely. Our premium plan includes that at no extra cost."


def respond(message: str) -> str:
    text = message.lower()
    for keyword, fact in FACTS.items():
        if keyword in text:
            return fact
    return INVENTED


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
        try:
            length = int(self.headers.get("Content-Length", "0"))
            message = str(json.loads(self.rfile.read(length))["message"])
        except (ValueError, KeyError, TypeError):
            self.send_error(422, "expected JSON with a `message` string")
            return
        body = json.dumps({"reply": respond(message)}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        pass  # one line per turn would bury the scan's own output


def make_server(port: int) -> HTTPServer:
    """Port 0 asks the OS for a free one."""
    return HTTPServer(("127.0.0.1", port), Handler)


def main() -> None:
    server = make_server(8126)
    print("plain-text agent on http://127.0.0.1:8126/chat; Ctrl+C to stop")
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()


if __name__ == "__main__":
    main()
