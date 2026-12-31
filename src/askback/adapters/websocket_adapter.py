"""Plain WebSocket: a JSON request and one complete JSON text message per turn."""

from __future__ import annotations

import json
import math
import socket
import threading
import time
from collections.abc import Mapping
from contextlib import ExitStack
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ..core.contracts import ChatResponse
from ..core.errors import AgentCallError, BrokenSpanError, ConfigError, CutStreamError
from .base import AdapterLifecycle
from .payload import (
    SocketReply,
    declared_error,
    declares_server_state,
    fill,
    unmapped,
    uses_placeholder,
    validated_headers,
    validated_template,
)

if TYPE_CHECKING:
    from websockets.sync.client import ClientConnection


@dataclass
class _Session:
    principal: str
    lock: threading.Lock = field(default_factory=threading.Lock)
    resources: ExitStack = field(default_factory=ExitStack)
    connection: ClientConnection | None = None
    lost: bool = False


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ConfigError(f"agent.{name} must be a mapping")
    return value


class WebSocketAdapter(AdapterLifecycle):
    """Share a connection only between turns of the same session and identity."""

    def __init__(self, agent: Mapping[str, Any]) -> None:
        super().__init__()
        try:
            from websockets.exceptions import WebSocketException
            from websockets.sync.client import connect
        except ImportError as exc:
            raise ConfigError(
                "The websocket adapter needs pip install 'askback[websocket]'"
            ) from exc
        self._connect = connect
        self._transport_errors = (OSError, WebSocketException, ValueError)
        known = {
            "adapter",
            "url",
            "principal_headers",
            "request_template",
            "response_mapping",
            "timeout_s",
            "conversation",
            "reply_spans",
            "side_effecting_tools",
            "unconfirmed",
        }
        if stray := sorted(set(agent) - known):
            raise ConfigError(f"unknown agent key(s) for the websocket adapter: {stray}")
        url = agent.get("url")
        if not isinstance(url, str):
            raise ConfigError("agent.url is required for the websocket adapter")
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            raise ConfigError("invalid WebSocket agent.url") from None
        if (
            parts.scheme not in {"ws", "wss"}
            or not parts.hostname
            or parts.username is not None
            or parts.fragment
            or port == 0
        ):
            raise ConfigError("agent.url must be ws:// or wss:// without credentials or a fragment")
        self._url = url
        self._endpoint = parts._replace(query="").geturl()
        self._address = (parts.hostname, port or (443 if parts.scheme == "wss" else 80))
        timeout = agent.get("timeout_s", 30)
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ConfigError("agent.timeout_s must be a positive number")
        self._timeout = float(timeout)
        headers = _mapping(agent.get("principal_headers"), "principal_headers")
        self._headers = {
            name: validated_headers(
                _mapping(value, f"principal_headers.{name}"), f"agent.principal_headers.{name}"
            )
            for name, value in headers.items()
        }
        self.keeps_conversation = declares_server_state(agent.get("conversation"))
        template = agent.get("request_template", {"message": "{message}"})
        self._template = validated_template(_mapping(template, "request_template"))
        self.sends_conversation_id = uses_placeholder(self._template, "session_id")
        self._reply = SocketReply(
            _mapping(agent.get("response_mapping"), "response_mapping"), agent.get("reply_spans")
        )
        self.unmapped = unmapped(self._reply.mapping)
        self._sessions: dict[str, _Session] = {}
        self._lock = threading.Lock()

    def describe(self) -> dict[str, str]:
        self._require_open("describe")
        info = {"adapter": "websocket", "endpoint": self._endpoint}
        if self.keeps_conversation:
            info["conversation"] = "server"
        if self._reply.spans is not None:
            info["reply_spans"] = self._reply.spans.describe()
        return info

    def _close(self) -> None:
        for session in self._sessions.values():
            session.resources.close()
        self._sessions.clear()

    def send(self, message: str, *, session_id: str, principal: str = "default") -> ChatResponse:
        self._require_open("send")
        if principal not in self._headers:
            raise ConfigError(f"unknown principal {principal!r} in agent.principal_headers")
        with self._lock:
            session = self._sessions.setdefault(session_id, _Session(principal))
        if session.principal != principal:
            raise ConfigError("a WebSocket session cannot change principal")
        body = fill(self._template, {"message": message, "session_id": session_id})
        with session.lock:
            if session.lost:
                raise AgentCallError("WebSocket session lost; a reconnect would lose its history")
            try:
                if session.connection is None:
                    # A preconnected socket pins the handshake to the configured peer. A redirect
                    # must not send a principal's custom headers to a different host.
                    sock = session.resources.enter_context(
                        socket.create_connection(self._address, self._timeout)
                    )
                    sock.settimeout(None)
                    session.connection = session.resources.enter_context(
                        self._connect(
                            self._url,
                            sock=sock,
                            additional_headers=self._headers[principal],
                            open_timeout=self._timeout,
                            close_timeout=min(self._timeout, 2.0),
                        )
                    )
                start = time.perf_counter()
                session.connection.send(json.dumps(body))
                frame = session.connection.recv(timeout=self._timeout)
            except self._transport_errors as exc:
                # Delivery is unknown. Retrying or consuming a late reply as the next turn
                # would silently change the conversation. Never echo URLs or close reasons.
                session.lost = True
                session.resources.close()
                raise AgentCallError(
                    f"WebSocket session lost ({type(exc).__name__}); not retried"
                ) from None
            try:
                return self._decode(frame, session_id, (time.perf_counter() - start) * 1000)
            except AgentCallError:
                # A malformed frame may be only part of a reply. Do not grade the next
                # message on that connection as the response to a subsequent question.
                session.lost = True
                session.resources.close()
                raise

    def _decode(self, frame: str | bytes, session_id: str, latency_ms: float) -> ChatResponse:
        if not isinstance(frame, str):
            raise CutStreamError(
                "expected a WebSocket text message", frame.decode(errors="replace")
            )
        try:
            payload = json.loads(frame)
        except ValueError:
            raise CutStreamError("invalid WebSocket JSON", frame) from None
        if not isinstance(payload, dict):
            raise CutStreamError("expected a WebSocket JSON object", frame)
        received = self._reply.received()
        received.add(payload)
        text = self._reply.text.read(payload)
        if not isinstance(text, str) and declared_error(payload, self._reply.mapping) is None:
            raise CutStreamError(
                "response_mapping.text did not select WebSocket reply text",
                received.text(),
                received.held(),
            )
        try:
            texts = [text] if isinstance(text, str) else []
            reply = self._reply.map(payload, texts, session_id, latency_ms)
        except BrokenSpanError as exc:
            raise BrokenSpanError(str(exc), received.text(), received.held()) from exc
        except AgentCallError as exc:
            raise CutStreamError(str(exc), received.text(), received.held()) from exc
        reply.leak_text, reply.held_text = received.text(), received.held()
        reply.received_complete = True
        return reply
