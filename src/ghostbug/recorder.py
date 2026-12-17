"""The recorder: assigns order to events, keeps them in memory, writes them to disk."""

from __future__ import annotations

import contextvars
import itertools
import json
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from ghostbug.events import Event, EventKind

_current_trace: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ghostbug_trace_id", default=None
)


def new_trace_id() -> str:
    return uuid.uuid4().hex[:16]


def current_trace_id() -> str | None:
    """The trace (one request) the calling code is running inside, if any."""
    return _current_trace.get()


class Recorder:
    """Thread-safe event recorder.

    Events go to a bounded in-memory buffer and, if ``path`` is given, are
    appended to a JSON Lines file (one event per line) so a crash cannot lose
    what was already recorded.
    """

    def __init__(self, path: str | Path | None = None, max_events: int = 10_000):
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._buffer: deque[Event] = deque(maxlen=max_events)
        self.path = Path(path) if path else None
        self._file = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._file = open(self.path, "a", encoding="utf-8")

    def record(
        self,
        kind: EventKind | str,
        name: str,
        payload: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> Event:
        with self._lock:
            event = Event(
                seq=next(self._seq),
                kind=EventKind(kind),
                name=name,
                trace_id=trace_id or _current_trace.get() or "-",
                wall_time=time.time(),
                # perf_counter, not monotonic: on Windows monotonic ticks only
                # every ~15 ms, which makes quick requests look simultaneous.
                mono_ns=time.perf_counter_ns(),
                payload=payload or {},
            )
            self._buffer.append(event)
            if self._file:
                self._file.write(json.dumps(event.to_dict(), default=str) + "\n")
                self._file.flush()
        return event

    def events(self) -> list[Event]:
        with self._lock:
            return list(self._buffer)

    def clear(self) -> None:
        with self._lock:
            self._buffer.clear()

    @contextmanager
    def trace(self, trace_id: str | None = None) -> Iterator[str]:
        """Run a block of code as one trace (what the middleware does per request)."""
        tid = trace_id or new_trace_id()
        token = _current_trace.set(tid)
        try:
            yield tid
        finally:
            _current_trace.reset(token)

    def close(self) -> None:
        with self._lock:
            if self._file:
                self._file.close()
                self._file = None

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def load_events(path: str | Path) -> list[Event]:
    """Read a recording back, in the order it was written.

    File order is the true order: events are written under the same lock that
    assigns ``seq``. Do not sort by ``seq``: the file is opened in append mode,
    so each app start adds a new session whose numbering restarts at 1.
    Use :func:`split_sessions` to separate them.
    """
    events = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                events.append(Event.from_dict(json.loads(line)))
    return events


def split_sessions(events: list[Event]) -> list[list[Event]]:
    """Split a recording into sessions (one per recorder start).

    A new session begins wherever the sequence number does not go up.
    """
    sessions: list[list[Event]] = []
    last_seq = None
    for event in events:
        if last_seq is None or event.seq <= last_seq:
            sessions.append([])
        sessions[-1].append(event)
        last_seq = event.seq
    return sessions


# A process-wide recorder, so app code can call record_event() without
# passing a recorder around. The middleware sets it when it is installed.
_active: Recorder | None = None


def set_recorder(recorder: Recorder | None) -> None:
    global _active
    _active = recorder


def get_recorder() -> Recorder | None:
    return _active


def record_event(name: str, **payload: Any) -> Event | None:
    """Record a custom event (e.g. a state change) on the active recorder.

    Does nothing if no recorder is active, so it is safe to leave in production code.
    """
    if _active is None:
        return None
    return _active.record(EventKind.CUSTOM, name, payload)
