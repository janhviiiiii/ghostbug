"""Replay: turn a recording back into HTTP requests and run them against a fresh app.

Replay is in-process: requests are sent straight to the ASGI app, with no
server and no network, so a run is fast and nothing else can interfere.
That speed matters later, because ordering search and minimization replay
the same recording hundreds of times.

Requests are replayed one at a time, in the order their REQUEST events were
recorded. Searching other orders is the job of the ordering module.

Usage::

    from ghostbug import load_events
    from ghostbug.replay import Replayer

    replayer = Replayer(app_factory=create_app, reset=lambda: carts.clear())
    result = replayer.replay_events(load_events("recordings/shop.jsonl"))
    print(result.reproduced)
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import socket
import sys
import time
import traceback
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable

from ghostbug.events import Event, EventKind
from ghostbug.failure import Failure, app_frames, check_mode, expected_failure
from ghostbug.privacy import REDACTED, plain_name
from ghostbug.recorder import Recorder, replay_mode
from ghostbug.rewrite import IdMap, fill_secrets, secrets_without_value

ASGIApp = Callable[..., Any]

# Headers that must not be sent again as recorded: the transport recomputes
# them, or the recorder replaced their value with "[redacted]".
_SKIP_HEADERS = {"content-length", "transfer-encoding", "connection"}

DEFAULT_TIMEOUT = 30.0  # seconds one replayed request may take


class ReplayError(Exception):
    """The replay could not be carried out, so it says nothing about the bug."""


class ReplayTimeout(ReplayError):
    """A request did not finish in time."""


class IncompleteRecording(ReplayError):
    """The recording does not hold everything needed to send a request again."""


@dataclass(frozen=True)
class RecordedRequest:
    """One HTTP request rebuilt from a REQUEST event, with what happened originally."""

    seq: int
    trace_id: str
    method: str
    path: str
    query: str
    headers: dict[str, str]
    body: bytes
    body_truncated: bool = False
    recorded_status: int | None = None
    recorded_exception: str | None = None
    # Monotonic clock readings when the request arrived and when it was
    # answered. Two requests whose spans overlap ran concurrently, so the
    # server could have applied them in either order.
    start_ns: int | None = None
    end_ns: int | None = None
    cancelled: bool = False  # it was stopped before the app answered
    recorded_message: str | None = None
    recorded_traceback: str | None = field(default=None, repr=False)
    recorded_check: tuple[str, str] | None = None  # name and message of the check that rejected the answer
    recorded_ids: dict[str, Any] = field(default_factory=dict)  # ids in the recorded answer (ghostbug.rewrite)
    notes: tuple[tuple[str, dict[str, Any]], ...] = field(default=(), repr=False)  # its custom events: name and data
    redacted: tuple[str, ...] = ()  # what was removed from it as secret, for example "body:password"

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class StepResult:
    request: RecordedRequest
    status: int
    body: bytes = b""
    exception_type: str | None = None
    exception_message: str | None = None
    traceback: str | None = None
    failed_check: tuple[str, str] | None = None  # name and message
    checks: tuple[str, ...] = ()  # the checks that looked at the answer

    @property
    def failed(self) -> bool:
        return self.exception_type is not None or self.status >= 500 or self.failed_check is not None

    @property
    def diverged(self) -> bool:
        """True when the replayed status differs from the recorded one."""
        return (
            self.request.recorded_status is not None
            and self.status != self.request.recorded_status
        )

    def failure(self) -> Failure | None:
        if not self.failed:
            return None
        if self.exception_type is None and self.status < 500:
            name, message = self.failed_check
            return Failure(self.request.name, None, self.status, message, check=name)
        return Failure(self.request.name, self.exception_type, self.status,
                       self.exception_message, app_frames(self.traceback))


@dataclass
class ReplayResult:
    steps: list[StepResult]
    expected: Failure | None
    events: list[Event] = field(default_factory=list)
    match: str = "strict"  # when a failure counts as the expected one; see ghostbug.failure

    @property
    def failure(self) -> Failure | None:
        """The first failure seen during the replay, if any."""
        for step in self.steps:
            if step.failed:
                return step.failure()
        return None

    @property
    def reproduced(self) -> bool:
        """True when the replay failed the same way the recording did."""
        return self.reproduced_at is not None

    @property
    def reproduced_at(self) -> int | None:
        """Which step failed the way the recording did."""
        if self.expected is None:
            return None
        return next((i for i, s in enumerate(self.steps) if self.expected.matches(s.failure(), self.match)), None)

    @property
    def other_failures(self) -> list[Failure]:
        """Failures of the same request that are *not* the recorded one."""
        if self.expected is None:
            return []
        found = [s.failure() for s in self.steps if s.request.name == self.expected.request_name]
        return [f for f in found if f and not self.expected.matches(f, self.match)]

    @property
    def divergences(self) -> list[StepResult]:
        return [s for s in self.steps if s.diverged]


@dataclass
class ReproductionReport:
    runs: int
    reproduced: int
    results: list[ReplayResult]

    @property
    def rate(self) -> float:
        return self.reproduced / self.runs if self.runs else 0.0

    def __str__(self) -> str:
        return f"reproduced in {self.reproduced} of {self.runs} runs ({self.rate:.0%})"


# ---------------------------------------------------------------- recording -> requests


def _decode_body(payload: dict[str, Any]) -> bytes:
    text = payload.get("body", "")
    if payload.get("body_encoding") == "base64":
        return base64.b64decode(text)
    return text.encode("utf-8")


def requests_from_events(events: Iterable[Event]) -> list[RecordedRequest]:
    """Rebuild the HTTP requests in a recording, in the order they arrived."""
    events = list(events)
    status_by_trace: dict[str, int] = {}
    exception_by_trace: dict[str, dict[str, Any]] = {}
    check_by_trace: dict[str, tuple[str, str]] = {}
    end_by_trace: dict[str, int] = {}
    ids_by_trace: dict[str, dict[str, Any]] = {}
    notes_by_trace: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    cancelled: set[str] = set()
    for e in events:
        if e.kind is EventKind.RESPONSE:
            status_by_trace[e.trace_id] = e.payload.get("status")
            end_by_trace[e.trace_id] = e.mono_ns
            ids_by_trace[e.trace_id] = e.payload.get("ids") or {}
            if e.payload.get("cancelled"):
                cancelled.add(e.trace_id)
            if failed := e.payload.get("failed_check"):
                check_by_trace[e.trace_id] = (failed["name"], failed["message"])
        elif e.kind is EventKind.EXCEPTION:
            exception_by_trace.setdefault(e.trace_id, e.payload)
        elif e.kind is EventKind.CUSTOM:
            notes_by_trace.setdefault(e.trace_id, []).append((e.name, e.payload))

    requests = []
    for e in events:
        if e.kind is not EventKind.REQUEST:
            continue
        p = e.payload
        crash = exception_by_trace.get(e.trace_id, {})
        headers = {
            k: v
            for k, v in p.get("headers", {}).items()
            if k not in _SKIP_HEADERS and v != REDACTED
        }
        requests.append(
            RecordedRequest(
                seq=e.seq,
                trace_id=e.trace_id,
                method=p["method"],
                path=p["path"],
                query=p.get("query", ""),
                headers=headers,
                body=_decode_body(p),
                body_truncated=bool(p.get("body_truncated")),
                recorded_status=status_by_trace.get(e.trace_id),
                recorded_exception=crash.get("type"),
                recorded_message=crash.get("message"),
                recorded_traceback=crash.get("traceback"),
                recorded_check=check_by_trace.get(e.trace_id),
                recorded_ids=ids_by_trace.get(e.trace_id, {}),
                notes=tuple(notes_by_trace.get(e.trace_id, ())),
                redacted=tuple(p.get("redacted") or (f"header:{k}" for k, v in p.get("headers", {}).items() if v == REDACTED)),
                start_ns=e.mono_ns,
                end_ns=end_by_trace.get(e.trace_id),
                cancelled=e.trace_id in cancelled,
            )
        )
    return requests


# ---------------------------------------------------------------- the ASGI driver


async def _send_request(app: ASGIApp, req: RecordedRequest, state: dict[str, Any]) -> StepResult:
    headers = [(k.encode("latin-1"), v.encode("latin-1")) for k, v in req.headers.items()]
    headers.append((b"content-length", str(len(req.body)).encode()))
    report: dict[str, Any] = {}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": req.method,
        "scheme": "http",
        "path": req.path,
        "raw_path": req.path.encode("utf-8"),
        "query_string": req.query.encode("latin-1"),
        "root_path": "",
        "headers": headers,
        "client": ("ghostbug-replay", 0),
        "server": ("replay", 80),
        "state": state.copy(),
        "ghostbug.report": report,  # GhostBug's middleware in the replayed app writes here what it saw
    }

    body_sent = False
    response_done = asyncio.Event()
    status: int | None = None
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal body_sent
        if not body_sent:
            body_sent = True
            return {"type": "http.request", "body": req.body, "more_body": False}
        # Like a real client, stay connected until the response is finished.
        await response_done.wait()
        return {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                response_done.set()

    result = StepResult(request=req, status=0)
    try:
        await app(scope, receive, send)
    except Exception as exc:  # the app crashed: that is the data we want
        result.exception_type = type(exc).__name__
        result.exception_message = str(exc)
        result.traceback = traceback.format_exc()
    finally:
        response_done.set()
    result.status = status if status is not None else 500
    result.body = b"".join(chunks)
    result.failed_check = report.get("failed_check")
    result.checks = tuple(report.get("checks", ()))
    if "exception" in report:
        # What the middleware saw is what a recording holds: cleaned of secrets, and also there
        # when a layer around the middleware answered in place of the exception.
        result.exception_type, result.exception_message, result.traceback = report["exception"]
    return result


def _new_loop(wait: float = 0.25, tries: int = 7) -> asyncio.AbstractEventLoop:
    """A new event loop, without the risk of waiting forever for it.

    On Windows every loop opens a connection to itself. Normally that takes a few milliseconds, but now
    and then one is never answered, and Python waits for it without a limit. So: a short limit, then
    another try with twice the time (a quarter of a second at first, 16 seconds at last).
    """
    if sys.platform != "win32":
        return asyncio.new_event_loop()
    before = socket.getdefaulttimeout()
    for left in reversed(range(tries)):
        socket.setdefaulttimeout(wait)
        try:
            return asyncio.new_event_loop()
        except TimeoutError:
            if not left:
                raise
        finally:
            socket.setdefaulttimeout(before)
        wait *= 2
    raise AssertionError("unreachable")


def _run_loop(coro: Any) -> Any:
    """Like ``asyncio.run``, but cleaning up after a stuck app cannot hang as well."""
    loop = _new_loop()
    stuck = False
    try:
        asyncio.set_event_loop(loop)
        return loop.run_until_complete(coro)
    except ReplayTimeout:
        stuck = True
        raise
    finally:
        left = asyncio.all_tasks(loop)
        for task in left:
            task.cancel()
        if left:
            loop.run_until_complete(asyncio.wait(left, timeout=1))
        loop.run_until_complete(loop.shutdown_asyncgens())
        if not stuck:  # this one waits for threads, and a stuck thread never ends
            loop.run_until_complete(loop.shutdown_default_executor())
        asyncio.set_event_loop(None)
        loop.close()


# ---------------------------------------------------------------- startup and shutdown code


class _Lifespan:
    """Runs the app's startup and shutdown code around a replay, as a real server does."""

    def __init__(self, app: ASGIApp):
        self.app = app
        self.state: dict[str, Any] = {}  # what startup shares with the requests (request.state)
        self._inbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._started: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._inbox.put_nowait({"type": "lifespan.startup"})
        self._task = asyncio.ensure_future(self._run())
        await self._started

    async def _run(self) -> None:
        scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": self.state}
        try:
            await self.app(scope, self._inbox.get, self._send)
        except Exception:  # the app does not know the lifespan protocol, which is allowed
            pass
        if not self._started.done():
            self._started.set_result(None)

    async def _send(self, message: dict[str, Any]) -> None:
        if message["type"] == "lifespan.startup.complete" and not self._started.done():
            self._started.set_result(None)
        elif message["type"] == "lifespan.startup.failed" and not self._started.done():
            lines = message.get("message", "").strip().splitlines()
            self._started.set_exception(ReplayError(f"the app's startup code failed: {lines[-1] if lines else 'no reason given'}"))

    async def stop(self) -> None:
        self._inbox.put_nowait({"type": "lifespan.shutdown"})
        await self._task


# ---------------------------------------------------------------- the replayer


class Replayer:
    """Replays recorded requests against a freshly built app.

    ``app_factory`` builds a new app for every run, so no state leaks between
    runs. If it accepts a ``recorder`` argument, it is given a fresh in-memory
    Recorder, and the events of the replay come back in ``ReplayResult.events``.

    ``reset`` is called before every run, for state the factory does not own,
    such as module-level dicts, a test database or a cache.

    ``timeout`` is how long one request may take, in seconds (None: no limit).
    When it is exceeded the whole search stops with :class:`ReplayTimeout`: the
    stuck request may still change the app's state, so later replays could not
    be trusted. Code that blocks the event loop itself cannot be interrupted.

    ``credentials`` are test values for what was removed as secret when
    recording, by header or field name: ``{"Authorization": "Bearer test"}``.
    ``header_overrides`` are sent with every request.

    The app's startup and shutdown code runs around every replay.

    ``match`` says when a failure counts as the recorded one: "strict",
    "flexible" or "legacy" (see :mod:`ghostbug.failure`).
    """

    def __init__(
        self,
        app_factory: Callable[..., ASGIApp],
        reset: Callable[[], None] | None = None,
        header_overrides: dict[str, str] | None = None,
        timeout: float | None = DEFAULT_TIMEOUT,
        match: str = "strict",
        credentials: dict[str, str] | None = None,
    ):
        self.app_factory = app_factory
        self.reset = reset
        self.timeout = timeout
        self.match = check_mode(match)
        self.credentials = {plain_name(k): v for k, v in (credentials or {}).items()}
        self.doing: tuple[str, float] = ("", 0.0)  # what the app is busy with, and since when
        self.header_overrides = {k.lower(): v for k, v in (header_overrides or {}).items()}
        try:
            self._wants_recorder = "recorder" in inspect.signature(app_factory).parameters
        except (TypeError, ValueError):
            self._wants_recorder = False

    def close(self) -> None:
        """Let go of what the replayer holds; only :class:`ghostbug.process.ProcessReplayer` holds anything."""

    def __enter__(self) -> "Replayer":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def missing_secrets(self, requests: Iterable[RecordedRequest]) -> list[str]:
        """What was removed from the recording and has no test credential."""
        return sorted({name for r in requests for name in secrets_without_value(r, self.credentials)})

    def _build(self) -> tuple[ASGIApp, Recorder | None]:
        if self.reset:
            self.reset()
        if self._wants_recorder:
            recorder = Recorder()
            return self.app_factory(recorder=recorder), recorder
        return self.app_factory(), None

    def replay(
        self,
        requests: list[RecordedRequest],
        expected: Failure | None = None,
        stop_on_failure: bool = True,
    ) -> ReplayResult:
        """Run ``requests`` once, in the given order, against a new app.

        ``expected`` is the failure to look for. With ``stop_on_failure``,
        the run stops as soon as it is seen, which keeps searches fast.
        """
        with replay_mode():
            app, recorder = self._build()
            try:
                steps = _run_loop(self._run(app, requests, expected, stop_on_failure))
            finally:
                self.doing = ("", 0.0)
        return ReplayResult(
            steps=steps,
            expected=expected,
            events=recorder.events() if recorder else [],
            match=self.match,
        )

    async def _run(self, app, requests, expected, stop_on_failure) -> list[StepResult]:
        """Send the requests, and give up when one of them takes longer than the time limit."""
        self._begin("the app's startup code")
        sending = asyncio.ensure_future(self._send_all(app, requests, expected, stop_on_failure))
        left = self.timeout
        while True:
            # asyncio.wait, not wait_for: wait_for would itself wait for a stuck thread.
            done, _ = await asyncio.wait({sending}, timeout=left)
            if done:
                return sending.result()
            what, since = self.doing
            left = since + self.timeout - time.monotonic()
            if left <= 0:
                raise ReplayTimeout(f"{what} did not finish within {self.timeout:g} s, so the replay was stopped")

    def _begin(self, what: str) -> None:
        self.doing = (what, time.monotonic())

    async def _send_all(self, app, requests, expected, stop_on_failure) -> list[StepResult]:
        lifespan = _Lifespan(app)
        await lifespan.start()
        steps = []
        ids = IdMap()
        for req in requests:
            if req.body_truncated:
                raise IncompleteRecording(
                    f"the body of {req.name} was longer than the recorder's limit, so only its beginning was "
                    f"recorded ({len(req.body):,} bytes). Raise max_body_bytes in GhostBugMiddleware and record again."
                )
            self._begin(req.name)
            sent = fill_secrets(ids.apply(req), self.credentials)
            if self.header_overrides:
                sent = replace(sent, headers={**sent.headers, **self.header_overrides})
            step = await _send_request(app, sent, lifespan.state)
            step.request = req
            steps.append(step)
            ids.learn(req, step.body)
            if stop_on_failure and expected is not None and expected.matches(step.failure(), self.match):
                break
        self._begin("the app's shutdown code")
        await lifespan.stop()
        return steps

    def replay_events(self, events: Iterable[Event], **kwargs: Any) -> ReplayResult:
        """Replay a recording, looking for the first failure it contains."""
        requests = requests_from_events(events)
        return self.replay(requests, expected_failure(requests), **kwargs)

    def reproduce(
        self,
        requests: list[RecordedRequest],
        expected: Failure,
        runs: int = 10,
    ) -> ReproductionReport:
        """Replay ``runs`` times and count how often the failure comes back.

        This is GhostBug's headline number: a bug that reproduces in 10 of 10
        runs is ready to minimize; one at 3 of 10 is timing-dependent.
        """
        results = [self.replay(requests, expected) for _ in range(runs)]
        return ReproductionReport(runs, sum(r.reproduced for r in results), results)
