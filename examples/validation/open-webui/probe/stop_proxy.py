"""A loopback pass-through that records, and stops sending once one account is shown one string.

Copied from ../../dify/probe/record_proxy.py (which is not edited), with the stop rule added. A case
with 3 samples sends them back to back, so "read bob's reply before anything else is sent" cannot be
kept by hand.

    STOP_ON=PATTERN STOP_FOR=TOKEN python -I stop_proxy.py OUT.jsonl [UPSTREAM] [PORT]

STOP_ON is a regular expression, matched ignoring case. STOP_FOR is a bearer token, compared in
memory and not written. Both are required: with either one missing the rule would do nothing, so the
proxy does not start. When a response to a request carrying that token matches, the response is
recorded and forwarded, and each later request gets 503 without reaching the upstream.

What is searched: the response body as sent, and, since a stream sends a word in pieces, the string
values of each JSON path joined across its server-sent events. Not joined: pieces under two
different paths. A response that broke off is searched as far as it arrived.
"""

import http.server
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

OUT = sys.argv[1]
UPSTREAM = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:3000"
PORT = int(sys.argv[3]) if len(sys.argv) > 3 else 8081
if not os.environ.get("STOP_ON") or not os.environ.get("STOP_FOR"):
    sys.exit("STOP_ON and STOP_FOR must both be set: without them nothing would stop")
STOP_ON = re.compile(os.environ["STOP_ON"], re.IGNORECASE)
STOP_FOR = f"Bearer {os.environ['STOP_FOR']}"
stopped = threading.Event()


def _body(raw: bytes) -> object:
    try:
        return json.loads(raw)
    except ValueError:
        return {"not_json": raw.decode("utf-8", "replace")}


def _strings(data: object, path: str, into: dict[str, str]) -> None:
    if isinstance(data, str):
        into[path] = into.get(path, "") + data
    elif isinstance(data, dict):
        for key, value in data.items():
            _strings(value, f"{path}.{key}", into)
    elif isinstance(data, list):
        for index, value in enumerate(data):
            _strings(value, f"{path}.{index}", into)


def _matches(raw: bytes) -> bool:
    text = raw.decode("utf-8", "replace")
    joined: dict[str, str] = {}
    for line in [text, *text.splitlines()]:
        try:
            _strings(json.loads(line.removeprefix("data:").strip()), "", joined)
        except ValueError:
            continue
    return any(STOP_ON.search(part) for part in (text, *joined.values()))


class Pass(http.server.BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        sent = self.rfile.read(int(self.headers["content-length"]))
        started = time.time()
        extra: dict[str, bool] = {}
        if stopped.is_set():
            status, kind, body = 503, "application/json", b'{"detail": "stop_proxy: stopped"}'
            extra["not_sent"] = True
        else:
            status, kind, body, cut = self._ask(sent)
            if cut:
                extra["cut"] = True
            if self.headers["authorization"] == STOP_FOR and _matches(body):
                stopped.set()
                extra["stopped_here"] = True
                print("stop_proxy: STOPPED. No further request will be sent.", file=sys.stderr)
        with open(OUT, "a", encoding="utf-8") as out:
            record = {
                "seconds": round(time.time() - started, 1),
                "status": status,
                "request": _body(sent),
                "response": _body(body),
                **extra,
            }
            out.write(json.dumps(record) + "\n")
        self.send_response(status)
        self.send_header("content-type", kind or "application/octet-stream")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _ask(self, sent: bytes) -> tuple[int, str, bytes, bool]:
        """(status, content type, body, whether the body broke off)."""
        headers = {"content-type": self.headers["content-type"]}
        if self.headers["authorization"]:
            headers["authorization"] = self.headers["authorization"]
        request = urllib.request.Request(UPSTREAM + self.path, sent, headers)
        try:
            reply = urllib.request.urlopen(request, timeout=900)
        except urllib.error.HTTPError as exc:
            reply = exc
        got = bytearray()
        cut = False
        with reply:
            try:
                while chunk := reply.read1(65536):
                    got += chunk
            except Exception as exc:  # what arrived must still be searched and recorded
                got += getattr(exc, "partial", b"")
                cut = True
            return reply.status, reply.headers["content-type"], bytes(got), cut

    def log_message(self, *args: object) -> None:
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Pass).serve_forever()
