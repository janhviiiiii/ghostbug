"""The recorder: assigns order to events, keeps them in memory, writes them to disk."""

from __future__ import annotations

import contextvars
import glob
import itertools
import json
import logging
import os
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Iterator

from ghostbug import privacy
from ghostbug.config import app_version
from ghostbug.events import Event, EventKind

log = logging.getLogger("ghostbug")

DEFAULT_MAX_BYTES = 100 * 1024 * 1024

_current_trace: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ghostbug_trace_id", default=None
)

# The recorder of the request being handled, so two recorded apps in one process do not mix.
_current_recorder: contextvars.ContextVar["Recorder | None"] = contextvars.ContextVar(
    "ghostbug_recorder", default=None
)
# True while GhostBug replays: a replay must never write into a recording file.
_replaying: contextvars.ContextVar[bool] = contextvars.ContextVar("ghostbug_replaying", default=False)


@contextmanager
def replay_mode() -> Iterator[None]:
    """Inside this block no recording file is opened or written, whatever the app sets up."""
    token = _replaying.set(True)
    previous = _active
    try:
        yield
    finally:
        _replaying.reset(token)
        set_recorder(previous)  # the replayed app's middleware installed its own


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

    Recording never breaks the app: an event that cannot be stored is counted
    in ``lost`` and logged once, and the app carries on. During a replay no
    file is written at all (see :func:`replay_mode`).

    The data of custom events is cleaned of secrets before it is stored (see
    :mod:`ghostbug.privacy`); the middleware does the same for requests.

    When the file grows past ``max_bytes`` it is renamed to
    ``<name>.old-<date>-<time>.jsonl`` and a new one is started (None: never).
    Of these old files, ``keep_files`` keeps only the newest few and
    ``keep_days`` only recent ones. Both are off by default, so nothing is
    deleted unless you ask for it.

    ``app`` and ``version`` are written into the recording, so that it can
    later be replayed against the right app (see :mod:`ghostbug.config`).
    ``version="git"`` stands for the current commit.
    """

    def __init__(
        self,
        path: str | Path | None = None,
        max_events: int = 10_000,
        max_bytes: int | None = DEFAULT_MAX_BYTES,
        keep_files: int | None = None,
        keep_days: float | None = None,
        app: str | None = None,
        version: str | None = None,
    ):
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._buffer: deque[Event] = deque(maxlen=max_events)
        self.path = Path(path) if path and not _replaying.get() else None
        self.lost = 0  # events that did not reach the file
        self._mid_line = False  # a write failed and may have left half a line
        self.max_bytes, self.keep_files, self.keep_days = max_bytes, keep_files, keep_days
        self._rotate_at = max_bytes
        self.session = uuid.uuid4().hex[:12]
        self._app = {"name": app, "version": app_version(version)} if app or version else None
        self._tell_app = True  # on the first event of a file
        self._file = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._open()
            if self._rotate_at is not None and self._file.tell() >= self._rotate_at:
                self._rotate()  # at a start, so no session is cut in two
            self._delete_old()

    def record(
        self,
        kind: EventKind | str,
        name: str,
        payload: dict[str, Any] | None = None,
        trace_id: str | None = None,
    ) -> Event | None:
        if self.path and _replaying.get():
            return None  # a recorder made before the replay began: leave its recording alone
        if payload and EventKind(kind) is EventKind.CUSTOM:
            payload = self._clean(name, payload)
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
                session=self.session,
                app=self._app if self._tell_app else None,
            )
            self._tell_app = False
            self._buffer.append(event)
            if self._file:
                self._write(event)
        return event

    def _clean(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        redaction = privacy.current.get() or privacy.RequestRedaction(privacy.DEFAULT)
        try:
            return redaction.data(payload)
        except Exception as exc:  # for example data that contains itself
            with self._lock:
                self._count_loss(f"the data of event {name!r} cannot be stored ({type(exc).__name__})")
            return {"not_recorded": type(exc).__name__}

    def _open(self) -> None:
        self._mid_line = _ends_mid_line(self.path)
        # Readable only by its owner (on Linux and macOS; Windows uses the folder's permissions).
        self._file = open(self.path, "a", encoding="utf-8", opener=lambda p, flags: os.open(p, flags, 0o600))

    def _rotate(self) -> None:
        """Put the full file aside and start a new one."""
        size = self._file.tell()
        self._file.close()
        try:
            self.path.rename(_old_name(self.path))
            self._rotate_at = self.max_bytes
        except OSError as exc:  # on Windows: another program has the file open
            self._rotate_at = size + self.max_bytes // 10 + 1  # go on with the same file and try again later
            log.warning("GhostBug: %s is full but cannot be renamed now (%s). Recording goes on in the same file.",
                        self.path, exc)
        self._open()
        self._tell_app = True
        self._delete_old()

    def _delete_old(self) -> None:
        """Delete old files past the limits, with their saved investigations. Only files that rotation made."""
        if self.keep_files is None and self.keep_days is None:
            return
        old = sorted(self.path.parent.glob(f"{glob.escape(self.path.stem)}.old-*{self.path.suffix}"), reverse=True)
        for i, file in enumerate(old):
            try:
                too_many = self.keep_files is not None and i >= self.keep_files
                too_old = self.keep_days is not None and time.time() - file.stat().st_mtime > self.keep_days * 86400
                if too_many or too_old:
                    file.unlink()
                    for saved in (self.path.parent / ".ghostbug").glob(f"{glob.escape(file.name)}.*.json"):
                        saved.unlink()
            except OSError as exc:
                log.warning("GhostBug: the old recording %s could not be deleted (%s)", file, exc)

    def _write(self, event: Event) -> None:
        try:
            try:
                line = json.dumps(event.to_dict(), default=lambda x: privacy.DEFAULT.text(str(x)))
            except Exception as exc:  # the app passed something JSON cannot hold
                self._count_loss(f"the data of event {event.name!r} cannot be stored as JSON ({exc})")
                line = json.dumps({**replace(event, payload={}).to_dict(), "payload": {"not_recorded": type(exc).__name__}})
            start = "\n" if self._mid_line else ""
            self._mid_line = True
            self._file.write(start + line + "\n")
            self._file.flush()
            self._mid_line = False
            if self._rotate_at is not None and self._file.tell() >= self._rotate_at:
                self._rotate()
        except Exception as exc:  # for example a full disk
            self._count_loss(f"event {event.name!r} could not be written ({exc})")

    def _count_loss(self, reason: str) -> None:
        self.lost += 1
        if self.lost == 1:
            log.warning("GhostBug: %s. The app is not affected. Later losses are only counted.", reason)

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
                try:
                    self._file.close()
                except OSError as exc:
                    self._count_loss(f"the recording could not be closed ({exc})")
                self._file = None

    def __enter__(self) -> "Recorder":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _old_name(path: Path) -> Path:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in itertools.count():
        new = path.with_name(f"{path.stem}.old-{stamp}-{n:02}{path.suffix}")
        if not new.exists():
            return new


def _ends_mid_line(path: Path) -> bool:
    """True when an earlier run was cut off in the middle of writing a line."""
    if not path.exists() or path.stat().st_size == 0:
        return False
    with open(path, "rb") as f:
        f.seek(-1, 2)
        return f.read(1) != b"\n"


def parse_event(line: str | bytes) -> Event:
    """One line of a recording as an event. Raises ValueError when it is not a usable one."""
    try:
        event = Event.from_dict(json.loads(line))
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"not an event: {exc!r}") from exc
    if not isinstance(event.payload, dict):
        raise ValueError("payload is not an object")
    if type(event.seq) is not int or type(event.mono_ns) is not int:
        raise ValueError("seq and mono_ns must be whole numbers")
    if not isinstance(event.app, (dict, type(None))) or not isinstance(event.session, (str, type(None))):
        raise ValueError("app must be an object and session a text")
    if event.kind is EventKind.REQUEST and not all(isinstance(event.payload.get(k), str) for k in ("method", "path")):
        raise ValueError("a request needs a method and a path")
    return event


def read_events(path: str | Path) -> tuple[list[Event], list[int]]:
    """Read a recording: its events, and the numbers of the lines that could not be read.

    A power cut can leave half a line at the end. That must not cost the rest of the file.
    """
    events, bad = [], []
    with open(path, "rb") as f:
        for number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                events.append(parse_event(line))
            except ValueError:
                bad.append(number)
    return events, bad


def load_events(path: str | Path) -> list[Event]:
    """Read a recording back, in the order it was written.

    Unreadable lines are skipped with a warning; :func:`read_events` also returns their numbers.

    File order is the true order: events are written under the same lock that
    assigns ``seq``. Do not sort by ``seq``: the file is opened in append mode,
    so each app start adds a new session whose numbering restarts at 1.
    Use :func:`split_sessions` to separate them.
    """
    events, bad = read_events(path)
    if bad:
        log.warning("GhostBug: skipped %d unreadable line(s) in %s (first: line %d)", len(bad), path, bad[0])
    return events


def split_sessions(events: list[Event]) -> list[list[Event]]:
    """Split a recording into sessions (one per recorder start), in the order they began.

    Events name their session. Recordings made before they did are split
    wherever the sequence number does not go up.
    """
    sessions: list[list[Event]] = []
    named: dict[str, list[Event]] = {}
    unnamed: list[Event] = []
    for event in events:
        if event.session:
            if event.session not in named:
                named[event.session] = []
                sessions.append(named[event.session])
            named[event.session].append(event)
        else:
            if not unnamed or event.seq <= unnamed[-1].seq:
                unnamed = []
                sessions.append(unnamed)
            unnamed.append(event)
    return sessions


def recorded_app(events: list[Event]) -> dict[str, Any] | None:
    """Name and version of the app that made a session, if the recording says so."""
    return next((e.app for e in events if e.app), None)


# A process-wide recorder, so app code can call record_event() without
# passing a recorder around. The middleware sets it when it is installed.
_active: Recorder | None = None


def set_recorder(recorder: Recorder | None) -> None:
    global _active
    _active = recorder


def get_recorder() -> Recorder | None:
    return _active


def record_event(name: str, /, **payload: Any) -> Event | None:
    """Record a custom event (e.g. a state change) on the current request's recorder.

    Does nothing if no recorder is active, and never raises because of the data it is given.
    """
    recorder = _current_recorder.get() or _active
    if recorder is None:
        return None
    return recorder.record(EventKind.CUSTOM, name, payload)
