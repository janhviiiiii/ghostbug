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
from collections import deque
from typing import Any, Awaitable, Callable, Iterable

from ghostbug import privacy
from ghostbug.events import EventKind
from ghostbug.failure import Answer, Check
from ghostbug.rewrite import ids_in
from ghostbug.recorder import Recorder, _current_recorder, _current_trace, log, new_trace_id, set_recorder

Scope = dict[str, Any]
Message = dict[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]

MAX_ID_BYTES = 64 * 1024  # longer JSON answers are not searched for ids
DEFAULT_IGNORE = ("/docs", "/redoc", "/openapi.json", "/favicon.ico")


def _encode_body(body: bytes) -> dict[str, Any]:
    try:
        text, encoding = body.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        text, encoding = base64.b64encode(body).decode("ascii"), "base64"
    return {"body": text, "body_encoding": encoding}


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
        redact_headers: Iterable[str] = (),
        redact_fields: Iterable[str] = (),
        keep_fields: Iterable[str] = (),
        ignore_paths: Iterable[str] = DEFAULT_IGNORE,
        max_body_bytes: int = 64 * 1024,
        checks: Iterable[Check] = (),
        max_checked_bytes: int = 1024 * 1024,
    ):
        self.app = app
        self.recorder = recorder
        # Secrets are found by name (privacy.DEFAULT_FIELDS). redact_fields adds names for headers, query
        # values and body fields, redact_headers for headers only; keep_fields takes a default name back out.
        self.redact = {h.lower() for h in redact_headers}
        self.redactor = privacy.Redactor(redact_fields, keep_fields)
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

        # Read the body first: replay needs it, and recording the request event before the
        # app runs keeps the event order faithful. Past the limit it is not recorded in full
        # anyway, so the rest goes straight to the app instead of filling the memory.
        read: deque[Message] = deque()
        body = b""
        while True:
            message = await receive()
            read.append(message)
            if message["type"] != "http.request":
                break  # client disconnected before sending everything
            body += message.get("body", b"")
            if not message.get("more_body", False) or len(body) > self.max_body_bytes:
                break

        async def replay_receive() -> Message:
            return read.popleft() if read else await receive()

        status: dict[str, int | None] = {"code": None}
        pieces: list[bytes] = []  # the answer, kept in memory only, for its ids and the checks
        keep = {"bytes": 0, "ids": False}
        answer_size = {"bytes": 0}
        # Only a replay provides this: it tells the replayer what this middleware saw.
        report = scope.get("ghostbug.report", {})

        async def capture_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                is_json = any(k.lower() == b"content-type" and b"json" in v for k, v in message.get("headers", ()))
                keep["bytes"] = max(self.max_checked_bytes if self.checks else 0, MAX_ID_BYTES if is_json else 0)
                keep["ids"] = is_json
            elif keep["bytes"] and message["type"] == "http.response.body":
                piece = message.get("body", b"")
                answer_size["bytes"] += len(piece)
                if answer_size["bytes"] <= keep["bytes"]:
                    pieces.append(piece)
            await send(message)

        trace_id = new_trace_id()
        token = _current_trace.set(trace_id)
        recorder_token = _current_recorder.set(self.recorder)
        redaction = privacy.RequestRedaction(self.redactor)
        redaction_token = privacy.current.set(redaction)
        name = f"{scope['method']} {scope['path']}"
        start = time.perf_counter()
        cancelled = crashed = False
        try:
            self.recorder.record(EventKind.REQUEST, name, self._request(scope, body, redaction))
            try:
                await self.app(scope, replay_receive, capture_send)
            except asyncio.CancelledError:
                cancelled = True  # the client left or a time limit hit: not a crash of the app
                raise
            except Exception as exc:
                crashed = True
                seen = self._crash(exc, redaction)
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
                elif not crashed and keep["ids"] and answer_size["bytes"] <= MAX_ID_BYTES:
                    # A replay gets other ids for new things; with these it can translate (ghostbug.rewrite).
                    ids = {k: v for k, v in ids_in(b"".join(pieces)).items()
                           if not self.redactor.is_secret(k.rpartition(".")[2])}
                    if ids:
                        answer["ids"] = ids
                if self.checks and not cancelled and not crashed and code < 500:
                    if answer_size["bytes"] > self.max_checked_bytes:
                        self._warn_once("size", "GhostBug: the answer to %s is over %s bytes and was not checked. "
                                        "Raise max_checked_bytes to check it.", name, self.max_checked_bytes)
                    else:
                        given = Answer(scope["method"], scope["path"], code, b"".join(pieces))
                        failed, report["checks"] = self._run_checks(given)
                        if failed:
                            failed = failed[0], redaction.text(failed[1])
                            report["failed_check"] = failed
                            answer["failed_check"] = {"name": failed[0], "message": failed[1]}
                self.recorder.record(EventKind.RESPONSE, name, answer)
        finally:
            privacy.current.reset(redaction_token)
            _current_recorder.reset(recorder_token)
            _current_trace.reset(token)

    def _run_checks(self, answer: Answer) -> tuple[tuple[str, str] | None, list[str]]:
        """The first check that rejects the answer, with its reason, and the names of those that ran."""
        ran = []
        for check in self.checks:
            name = getattr(check, "__name__", type(check).__name__)
            try:
                wrong = check(answer)
                ran.append(name)
                if wrong:
                    return (name, str(wrong)), ran
            except Exception as exc:  # a faulty check must not break the app
                self._warn_once(name, "GhostBug: the check %s itself crashed on %s %s (%r), so that answer was not "
                                "checked.", name, answer.method, answer.path, exc)
        return None, ran

    def _warn_once(self, key: str, *message: Any) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(*message)

    def _request(self, scope: Scope, body: bytes, redaction: privacy.RequestRedaction) -> dict[str, Any]:
        request = {"method": scope["method"], "path": scope["path"]}
        try:
            headers = {}
            for raw_key, raw_value in scope.get("headers", []):
                key = raw_key.decode("latin-1").lower()
                headers[key] = redaction.header(key, raw_value.decode("latin-1"), secret=key in self.redact)
            request["headers"] = headers
            request["query"] = redaction.query(scope.get("query_string", b"").decode("latin-1"))
            cut = len(body) > self.max_body_bytes
            body = redaction.body(body[: self.max_body_bytes], headers.get("content-type", ""))
            request.update(_encode_body(body), body_truncated=cut)
            if redaction.found:
                request["redacted"] = list(redaction.found)
            return request
        except Exception as exc:  # never break the app, and never store what could not be cleaned
            self._warn_once("redact", "GhostBug: %s could not be cleaned of secrets (%s), so only its name was "
                            "recorded.", scope["path"], type(exc).__name__)
            return {"query": "", "headers": {}, **_encode_body(b""), **request, "body_truncated": True}

    def _crash(self, exc: BaseException, redaction: privacy.RequestRedaction) -> tuple[str, str, str]:
        kind = type(exc).__name__
        try:
            return kind, redaction.text(_text(exc)), redaction.traceback(traceback.format_exc())
        except Exception:
            return kind, "<the message could not be cleaned of secrets>", ""
