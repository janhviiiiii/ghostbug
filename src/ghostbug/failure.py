"""Failure identity: the one place that answers "is this the same failure?".

Everything GhostBug reports rests on this question. Replay, ordering search and
minimization all keep going until they see *the recorded failure* again, so if
another bug is accepted in its place, the minimal sequence explains the wrong bug.

Three rules, from careful to careless:

``strict`` (default)
    Same request, same exception type, same message once changing values are
    taken out, and the same path through the app's own code.
``flexible``
    The message may differ, but the crash must come from the same line of the
    app's code.
``legacy``
    Same request and exception type only. This is what GhostBug did at first;
    it is kept for comparison.

Without an exception (the app answered 5xx itself), strict and flexible ask for
the same status. A failed check on an answer is the same when it is the same
check; strict also compares its message.

What a recording does not contain cannot be compared, so it is left out of the
comparison.
"""

from __future__ import annotations

import json
import re
import sysconfig
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Callable, Iterable, Sequence

from ghostbug.privacy import DEFAULT as REDACT

if TYPE_CHECKING:
    from ghostbug.replay import RecordedRequest

MODES = ("strict", "flexible", "legacy")

# One step of the call stack: (file, function, line of code). No line numbers:
# they move whenever something above is edited.
Frame = tuple[str, str, str]


# ---------------------------------------------------------------- messages

# Values that change from run to run, most specific first.
_CHANGING = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<address>"),
    (re.compile(r"\b\d{4}-\d\d-\d\d(?:[T ]\d\d:\d\d(?::\d\d(?:\.\d+)?)?(?:Z|[+-]\d\d:?\d\d)?)?"), "<time>"),
    (re.compile(r"\b\d\d:\d\d:\d\d(?:\.\d+)?\b"), "<time>"),
    # random tokens: 8 or more hex characters with both digits and letters
    (re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", re.I), "<id>"),
    (re.compile(r"-?\d+(?:[.,]\d+)*"), "<number>"),
]


# Under pytest, a failing assert also prints the values it compared. They depend on the app's state.
_PYTEST = re.compile(r"(?:^|\n)assert .*", re.S)


def clean_message(text: str) -> str:
    """The message without its changing values.

    Numbers must go: a shorter sequence leaves the app with other totals and
    counts, so the same bug says "negative total -250" instead of "-240". This
    can make two messages equal, which is why strict matching also compares
    where in the code they came from.
    """
    for pattern, name in _CHANGING:
        text = pattern.sub(name, text)
    return text


# ---------------------------------------------------------------- where in the code

_START = "Traceback (most recent call last):"
# "|" and "+" draw the tree of an exception group.
_FRAME = re.compile(r'^([ |+]*)File "(.+?)", line \d+, in (.+)$')
_LIBRARY = re.compile(
    r"[/\\](?:site-packages|dist-packages)[/\\]"
    r"|[/\\]lib[/\\]python3(?:\.\d+)?[/\\]"        # the standard library on Linux and macOS
    r"|[/\\]Python3\d+(?:-\d+)?[/\\]Lib[/\\]"      # and on Windows
    r"|[/\\]ghostbug[/\\](?:integrations[/\\]fastapi|replay|recorder)\.py$"
    r"|^<frozen ",
    re.I,
)
_STDLIB = sysconfig.get_paths()["stdlib"].replace("\\", "/").lower() + "/"


def _is_library(file: str) -> bool:
    return bool(_LIBRARY.search(file)) or file.replace("\\", "/").lower().startswith(_STDLIB)


def app_frames(traceback_text: str | None) -> tuple[Frame, ...]:
    """The app's own part of a traceback, outermost call first.

    Read from the text, so recordings made before this module existed work too.
    Frames of installed packages are left out; if there is nothing else, the
    last frame is used. Only the last two parts of a file name are kept, because
    the same app can live in another folder.
    """
    if not traceback_text:
        return ()
    lines = traceback_text.rpartition(_START)[2].splitlines()  # the last part is the error that escaped
    own: list[Frame] = []
    last: Frame | None = None
    for i, line in enumerate(lines):
        m = _FRAME.match(line)
        if not m:
            continue
        indent, file, function = m.groups()
        # The code is indented more than its File line; without it another line follows directly.
        after = lines[i + 1][len(indent):] if i + 1 < len(lines) else ""
        code = after.strip() if after.startswith("  ") else ""
        last = ("/".join(re.split(r"[/\\]", file)[-2:]), function, code)
        if not _is_library(file) and (not own or own[-1] != last):  # recursion counts once
            own.append(last)
    return tuple(own) or ((last,) if last else ())


def _same_path(a: tuple[Frame, ...], b: tuple[Frame, ...]) -> bool:
    """Equal, or one has extra outer calls: a layer around GhostBug's middleware is seen only in a replay."""
    n = min(len(a), len(b))
    return n > 0 and a[-n:] == b[-n:]


# ---------------------------------------------------------------- the failure itself


@dataclass(frozen=True)
class Failure:
    """What a failure looks like, so a replay can be checked against it."""

    request_name: str
    exception_type: str | None
    status: int
    # Not part of ==: matches() decides how much these count.
    message: str | None = field(default=None, compare=False)
    frames: tuple[Frame, ...] = field(default=(), compare=False, repr=False)
    check: str | None = None  # the name of the check that rejected the answer

    @property
    def label(self) -> str:
        if self.check:
            return f"check {self.check}"
        return self.exception_type or f"HTTP {self.status}"

    @property
    def where(self) -> str | None:
        return f"{self.frames[-1][1]}, {self.frames[-1][0]}" if self.frames else None

    def describe(self) -> str:
        """For example ``ValueError: card number is empty (in pay, shop/app.py)``."""
        message = f": {self.message}" if self.message else ""
        return self.label + message + (f" (in {self.where})" if self.where else "")

    def matches(self, other: "Failure | None", mode: str = "strict") -> bool:
        """Is ``other``, seen in a replay, this recorded failure?"""
        if other is None or other.request_name != self.request_name:
            return False
        if self.check or other.check:
            return self.check == other.check and (mode != "strict" or self._same_message(other))
        if mode == "legacy":
            if self.exception_type is not None:
                return other.exception_type == self.exception_type
            return other.status >= 500
        if other.exception_type != self.exception_type:
            return False
        if self.exception_type is None:
            return other.status == self.status
        if mode == "flexible":
            return not self.frames or _same_path(self.frames[-1:], other.frames[-1:])
        return self._same_message(other) and (not self.frames or _same_path(self.frames, other.frames))

    def _same_message(self, other: "Failure") -> bool:
        if self.message is None:
            return True
        if other.message is None:
            return False
        # The recorded message has no secrets in it, so take them out of the other one too.
        a, b = clean_message(REDACT.text(self.message)), clean_message(REDACT.text(other.message))
        if self.exception_type == "AssertionError":
            a, b = _PYTEST.sub("", a), _PYTEST.sub("", b)
        return a == b


def check_mode(mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f"match must be one of {', '.join(MODES)}; got {mode!r}")
    return mode


# ---------------------------------------------------------------- failures in a recording


def failure_of(r: "RecordedRequest") -> Failure | None:
    """How this request failed while it was recorded, or None if it did not."""
    if r.recorded_exception is not None or (r.recorded_status or 0) >= 500:
        return Failure(r.name, r.recorded_exception, r.recorded_status or 500,
                       r.recorded_message, app_frames(r.recorded_traceback))
    if r.recorded_check:
        name, message = r.recorded_check
        return Failure(r.name, None, r.recorded_status or 200, message, check=name)
    return None


def expected_failure(requests: "Iterable[RecordedRequest]") -> Failure | None:
    """The first failure in the recording: the one replay tries to reproduce."""
    return next((f for f in map(failure_of, requests) if f), None)


def failing_index(requests: "Sequence[RecordedRequest]", expected: Failure) -> int | None:
    """Position of the request that failed in this way while it was recorded."""
    return next((i for i, r in enumerate(requests) if expected.matches(failure_of(r))), None)


def near_misses(others: Iterable[Failure], expected: Failure, mode: str) -> str:
    """What to tell the user when the recorded failure did not come back."""
    seen = list(dict.fromkeys(f.describe() for f in others))
    out = []
    if seen:
        more = f" and {len(seen) - 3} more" if len(seen) > 3 else ""
        out.append(f"The same request did fail in another way: {'; '.join(seen[:3])}{more}.")
        if mode == "strict":
            out.append("If that is the same bug, use flexible matching.")
    if expected.check:
        out.append("Checks only run if the replayed app also has GhostBugMiddleware with the same checks.")
    return " ".join(out)


# ---------------------------------------------------------------- checks on answers


@dataclass(frozen=True)
class Answer:
    """One answer of the app, as given to a check.

    A check is a function that returns None when the answer is fine, or a short
    text saying what is wrong with it. It lets GhostBug find bugs that do not
    crash::

        def total_is_not_negative(answer):
            if answer.path.endswith("/checkout") and answer.status == 200:
                if answer.json()["total"] < 0:
                    return f"negative total {answer.json()['total']}"

        app.add_middleware(GhostBugMiddleware, recorder=..., checks=[total_is_not_negative])
    """

    method: str
    path: str
    status: int
    body: bytes

    def json(self) -> Any:
        return json.loads(self.body)


Check = Callable[[Answer], "str | None"]
