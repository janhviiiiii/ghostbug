"""The child process that holds a replayed app: ``python -m ghostbug.worker``.

Started by :class:`ghostbug.process.ProcessReplayer` with the *app's* Python. It reads one
JSON command per line from standard input and answers with one JSON line. What the app
prints goes to standard error, so it cannot disturb the conversation.
"""

from __future__ import annotations

import base64
import importlib
import json
import os
import platform
import sys
import threading
import time
import traceback
from typing import Any

from ghostbug.failure import Failure
from ghostbug.replay import RecordedRequest, Replayer, ReplayError, ReplayTimeout

PROTOCOL = 1
_OVERTIME = 1.0  # seconds that Replayer gets to notice a stuck request by itself


def resolve(target: str) -> Any:
    module, _, names = target.partition(":")
    found: Any = importlib.import_module(module)
    for name in names.split("."):
        found = getattr(found, name)
    return found


def failure_from(data: dict[str, Any] | None) -> Failure | None:
    return None if data is None else Failure(**{**data, "frames": tuple(map(tuple, data["frames"]))})


class Worker:
    def __init__(self, out: Any):
        self.out = out
        self.lock = threading.Lock()
        self.requests: dict[str, RecordedRequest] = {}
        self.replayer: Replayer | None = None

    def answer(self, **data: Any) -> None:
        with self.lock:
            self.out.write(json.dumps(data) + "\n")
            self.out.flush()

    def start(self, factory: str, reset: str | None, timeout: float | None, match: str,
              credentials: dict[str, str]) -> None:
        stage = f"factory {factory}"
        try:
            build = resolve(factory)
            stage = f"reset {reset}"
            clean = resolve(reset) if reset else None
        except Exception as exc:
            self.answer(error=f"cannot load {stage}: {type(exc).__name__}: {exc}", detail=traceback.format_exc())
            return
        self.replayer = Replayer(build, clean, timeout=timeout, match=match, credentials=credentials)
        if timeout:
            threading.Thread(target=self._watch, args=(timeout,), daemon=True).start()
        self.answer(protocol=PROTOCOL, python=platform.python_version())

    def _watch(self, timeout: float) -> None:
        """End the process when a request blocks the event loop, where Replayer itself cannot stop it."""
        while True:
            time.sleep(0.2)
            what, since = self.replayer.doing
            if what and time.monotonic() - since > timeout + _OVERTIME:
                self.answer(error=f"{what} did not finish within {timeout:g} s, so the replay was stopped", timeout=True)
                os._exit(3)

    def replay(self, add: dict[str, Any], order: list[str], expected: Any, stop: bool) -> None:
        for key, data in add.items():
            self.requests[key] = RecordedRequest(**{**data, "body": base64.b64decode(data["body"]),
                                                    "redacted": tuple(data["redacted"])})
        result = self.replayer.replay([self.requests[k] for k in order], failure_from(expected), stop)
        steps = [[s.status, s.exception_type, s.exception_message, s.traceback, s.failed_check] for s in result.steps]
        last = base64.b64encode(result.steps[-1].body).decode() if result.steps else ""
        self.answer(steps=steps, last_body=last)

    def run(self, lines: Any) -> None:
        for line in lines:
            command = json.loads(line)
            try:
                getattr(self, command.pop("do"))(**command)
            except ReplayError as exc:
                self.answer(error=str(exc), timeout=isinstance(exc, ReplayTimeout))
            except Exception as exc:  # the factory or the reset function crashed
                self.answer(error=f"the app could not be built: {type(exc).__name__}: {exc}", detail=traceback.format_exc())


def main() -> None:
    # Keep the two pipes for the conversation; the app gets an empty input, and its output goes to stderr.
    lines = os.fdopen(os.dup(0), encoding="utf-8")
    out = os.fdopen(os.dup(1), "w", encoding="utf-8", newline="\n")
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(2, 1)
    sys.stdout.reconfigure(line_buffering=True)  # so that the app's last words are not lost if it dies
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    Worker(out).run(lines)


if __name__ == "__main__":
    main()
