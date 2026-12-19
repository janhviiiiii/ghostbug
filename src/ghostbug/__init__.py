"""GhostBug: capture, replay and minimize hard-to-reproduce bugs."""

from ghostbug.events import Event, EventKind
from ghostbug.failure import Answer
from ghostbug.recorder import (
    Recorder,
    current_trace_id,
    get_recorder,
    load_events,
    read_events,
    record_event,
    set_recorder,
    split_sessions,
)

__all__ = [
    "Answer",
    "Event",
    "EventKind",
    "Recorder",
    "current_trace_id",
    "get_recorder",
    "load_events",
    "read_events",
    "record_event",
    "set_recorder",
    "split_sessions",
]
__version__ = "0.1.0"
