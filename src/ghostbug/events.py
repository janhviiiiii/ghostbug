"""The event model: one immutable record per thing that happened in the app."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class EventKind(str, Enum):
    REQUEST = "request"      # an HTTP request arrived
    RESPONSE = "response"    # the app answered it
    EXCEPTION = "exception"  # an unhandled error escaped the app
    CUSTOM = "custom"        # anything the app records itself (state changes, DB calls)


@dataclass(frozen=True)
class Event:
    """A single captured event.

    ``seq`` is a global, gap-free sequence number assigned under a lock, so it
    gives a total order of everything the recorder saw. Replay and minimization
    rely on that order, not on timestamps.
    """

    seq: int
    kind: EventKind
    name: str
    trace_id: str
    wall_time: float
    mono_ns: int
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["kind"] = self.kind.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Event":
        return cls(**{**data, "kind": EventKind(data["kind"])})
