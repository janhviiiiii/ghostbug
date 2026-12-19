"""ASGI middleware that records every HTTP request, response and crash.

Written as plain ASGI (not Starlette's BaseHTTPMiddleware) so it can read the
request body and still hand it, unchanged, to the app.

Usage::

    from ghostbug import Recorder
    from ghostbug.integrations.fastapi import GhostBugMiddleware

    app.add_middleware(GhostBugMiddleware, recorder=Recorder("recordings/run.jsonl"))
"""

from __future__ import annotations

import asyncio
import base64
import time
import traceback
from typing import Any, Awaitable, Callable, Iterable

from ghostbug.events import EventKind
from ghostbug.failure import Answer, Check
from ghostbug.recorder import Recorder, _current_recorder, _current_trace, log, new_trace_id, set_recorder

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

DEFAULT_REDACT = ("authorization", "cookie", "set-cookie", "x-api-key", "proxy-authorization")
DEFAULT_IGNORE = ("/docs", "/redoc", "/openapi.json", "/favicon.ico")


def _encode_body(body: bytes, limit: int) -> dict[str, Any]:
    truncated = len(body) > limit
    body = body[:limit]
    try:
        text, encoding = body.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text, encoding = base64.b64encode(body).decode("ascii"), "base64"
    return {"body": text, "body_encoding": encoding, "body_truncated": truncated}


def _text(exc: BaseException) -> str:
    try:
        return str(exc)
    except Exception:  # an exception whose own message crashes
        return f"<{type(exc).__name__} without a readable message>"


class GhostBugMiddleware:
    def __init__(
        self,
        app: Callable[[Scope, Receive, Send], Awaitable[None]],
        recorder: Recorder,
        redact_headers: Iterable[str] = DEFAULT_REDACT,
        ignore_paths: Iterable[str] = DEFAULT_IGNORE,
        max_body_bytes: int = 64 * 1024,
        checks: Iterable[Check] = (),
        max_checked_bytes: int = 1024 * 1024,
    ):
        self.app = app
        self.recorder = recorder
        self.redact = {h.lower() for h in redact_headers}
        self.ignore = tuple(ignore_paths)
        self.max_body_bytes = max_body_bytes
        # Checks find bugs that do not crash (see ghostbug.failure.Answer). They see the whole
        # answer, but only the name and message of a failed check are recorded.
        self.checks = list(checks)
        self.max_checked_bytes = max_checked_bytes
        self._warned: set[str] = set()
        set_recorder(recorder)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"].startswith(self.ignore):
            await self.app(scope, receive, send)
            return

        # Read the whole body first: replay needs it, and recording the request
        # event before the app runs keeps the event order faithful.
        chunks: list[bytes] = []
        while True:
            message = await receive()
            if message["type"] != "http.request":
                break  # client disconnected before sending everything
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                break
        body = b"".join(chunks)

        body_sent = False

        async def replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        status: dict[str, int | None] = {"code": None}
        pieces: list[bytes] = []  # the answer, kept only for the checks
        answer_size = {"bytes": 0}
        # Only a replay provides this: it tells the replayer what this middleware saw.
        report = scope.get("ghostbug.report", {})

        async def capture_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            elif self.checks and message["type"] == "http.response.body":
                piece = message.get("body", b"")
                answer_size["bytes"] += len(piece)
                if answer_size["bytes"] <= self.max_checked_bytes:
                    pieces.append(piece)
            await send(message)

        trace_id = new_trace_id()
        token = _current_trace.set(trace_id)
        recorder_token = _current_recorder.set(self.recorder)
        name = f"{scope['method']} {scope['path']}"
        start = time.perf_counter()
        cancelled = crashed = False
        try:
            self.recorder.record(
                EventKind.REQUEST,
                name,
                {
                    "method": scope["method"],
                    "path": scope["path"],
                    "query": scope.get("query_string", b"").decode("latin-1"),
                    "headers": self._headers(scope),
                    **_encode_body(body, self.max_body_bytes),
                },
            )
            try:
                await self.app(scope, replay_receive, capture_send)
            except asyncio.CancelledError:
                cancelled = True  # the client left or a time limit hit: not a crash of the app
                raise
            except Exception as exc:
                crashed = True
                seen = (type(exc).__name__, _text(exc), traceback.format_exc())
                report["exception"] = seen
                self.recorder.record(EventKind.EXCEPTION, name, dict(zip(("type", "message", "traceback"), seen)))
                raise
            finally:
                # No status means the app crashed before answering; the server's error
                # handler will send a 500. A cancelled request got no answer at all.
                code = status["code"] if cancelled else status["code"] or 500
                answer = {"status": code, "duration_ms": round((time.perf_counter() - start) * 1000, 3)}
                if cancelled:
                    answer["cancelled"] = True
                elif self.checks and not crashed and code < 500:
                    if answer_size["bytes"] > self.max_checked_bytes:
                        self._warn_once("size", "GhostBug: the answer to %s is over %s bytes and was not checked. "
                                        "Raise max_checked_bytes to check it.", name, self.max_checked_bytes)
                    elif failed := self._failed_check(Answer(scope["method"], scope["path"], code, b"".join(pieces))):
                        report["failed_check"] = failed
                        answer["failed_check"] = {"name": failed[0], "message": failed[1]}
                self.recorder.record(EventKind.RESPONSE, name, answer)
        finally:
            _current_recorder.reset(recorder_token)
            _current_trace.reset(token)

    def _failed_check(self, answer: Answer) -> tuple[str, str] | None:
        for check in self.checks:
            name = getattr(check, "__name__", type(check).__name__)
            try:
                wrong = check(answer)
                if wrong:
                    return name, str(wrong)
            except Exception as exc:  # a faulty check must not break the app
                self._warn_once(name, "GhostBug: the check %s itself crashed on %s %s (%r), so that answer was not "
                                "checked.", name, answer.method, answer.path, exc)
        return None

    def _warn_once(self, key: str, *message: Any) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(*message)

    def _headers(self, scope: Scope) -> dict[str, str]:
        headers = {}
        for raw_key, raw_value in scope.get("headers", []):
            key = raw_key.decode("latin-1").lower()
            headers[key] = "[redacted]" if key in self.redact else raw_value.decode("latin-1")
        return headers
