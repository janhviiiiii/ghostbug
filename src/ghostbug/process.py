"""Replay an app in a process of its own.

In-process replay (:class:`ghostbug.replay.Replayer`) is simple and fast, but the app must
share GhostBug's Python environment, its module-level state and old code stay in memory,
and an app that hangs takes GhostBug with it. A child process removes these limits: it uses
the app's own Python, it can be killed, and it is started anew for every investigation.

Starting it takes about half a second, so one process handles many replays. It is
isolation, **not a security sandbox**: the app can still read files and use the network.
Only replay apps that you trust.
"""

from __future__ import annotations

import base64
import json
import queue
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict
from typing import Any

from ghostbug.config import AppConfig
from ghostbug.failure import Failure, app_frames, check_mode
from ghostbug.privacy import plain_name
from ghostbug.replay import DEFAULT_TIMEOUT, RecordedRequest, Replayer, ReplayError, ReplayResult, ReplayTimeout, StepResult
from ghostbug.worker import PROTOCOL

_START_LIMIT = 60.0  # seconds for Python to start and import the app
_SENT = ("seq", "trace_id", "method", "path", "query", "headers", "body_truncated", "recorded_ids")


class ProcessReplayer(Replayer):
    """A :class:`Replayer` whose app is described by ghostbug.toml and runs in a child process."""

    def __init__(self, app: AppConfig, timeout: float | None = DEFAULT_TIMEOUT, match: str = "strict"):
        app.require_test_environment()
        self.app = app
        self.timeout = app.timeout if app.timeout is not None else timeout
        self.match = check_mode(match)
        self._secrets = app.secrets()
        self.credentials = {plain_name(k): v for k, v in self._secrets.items()}
        self.python_version: str | None = None
        self._process: subprocess.Popen[str] | None = None
        self._sent: dict[int, tuple[str, RecordedRequest]] = {}
        self._log: deque[str] = deque(maxlen=20)  # the last lines the app printed

    # ---- the conversation

    def start(self) -> None:
        if self._process is not None:
            return
        self._sent, self._answers = {}, queue.Queue()
        try:
            self._process = subprocess.Popen(
                [str(self.app.python), "-X", "utf8", "-m", "ghostbug.worker"], cwd=self.app.path,
                env=self.app.child_environment(), text=True, encoding="utf-8", errors="replace",
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise ReplayError(f"cannot start {self.app.python} in {self.app.path}: {exc}") from exc
        threading.Thread(target=_read, args=(self._process.stdout, self._answers.put, True), daemon=True).start()
        threading.Thread(target=_read, args=(self._process.stderr, self._log.append), daemon=True).start()
        hello = self._ask(_START_LIMIT, do="start", factory=self.app.factory, reset=self.app.reset,
                          timeout=self.timeout, match=self.match, credentials=self._secrets)
        if hello.get("protocol") != PROTOCOL:
            self.close()
            raise ReplayError("the app's environment has another version of ghostbug; install the same one there")
        self.python_version = hello["python"]

    def _ask(self, limit: float | None, **command: Any) -> dict[str, Any]:
        try:
            self._process.stdin.write(json.dumps(command) + "\n")
            self._process.stdin.flush()
            line = self._answers.get(timeout=limit)
        except (OSError, queue.Empty) as exc:
            line = None if isinstance(exc, OSError) else "{\"error\": \"the app did not answer in time\", \"timeout\": true}"
        if line is None:  # the process is gone
            code = self._process.wait()
            time.sleep(0.05)  # let the last lines arrive
            said = "".join(self._log).strip()
            self.close()
            if "No module named" in said and "ghostbug" in said.splitlines()[-1]:
                raise ReplayError(f"ghostbug is not installed in the app's environment. Run:\n"
                                  f"  {self.app.python} -m pip install <path or name of ghostbug>")
            raise ReplayError(f"the process of {self.app.name} ended by itself (exit code {code})"
                              + (f". It said:\n{said}" if said else ""))
        answer = json.loads(line)
        if "error" in answer:
            self.close()  # whatever state it is in, the next replay starts clean
            text = answer["error"]
            if where := _last_app_line(answer.get("detail", "")):
                text += f"\n  at {where}"
            raise (ReplayTimeout if answer.get("timeout") else ReplayError)(text)
        return answer

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdin.close()  # the worker ends when there is nothing more to read
            process.wait(timeout=2 if process.poll() is None else 0)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            process.wait()

    # ---- replaying

    def replay(self, requests: list[RecordedRequest], expected: Failure | None = None,
               stop_on_failure: bool = True) -> ReplayResult:
        self.start()
        add, order = {}, []
        for r in requests:
            if id(r) not in self._sent:  # each request travels once, then only its number
                key = str(len(self._sent))
                self._sent[id(r)] = key, r
                add[key] = {**{k: getattr(r, k) for k in _SENT}, "redacted": list(r.redacted),
                            "body": base64.b64encode(r.body).decode()}
            order.append(self._sent[id(r)][0])
        # The worker stops stuck requests itself; this limit is for a worker that cannot even do that.
        limit = None if self.timeout is None else (self.timeout + 2) * (len(requests) + 2) + 10
        answer = self._ask(limit, do="replay", add=add, order=order, stop=stop_on_failure,
                           expected=None if expected is None else asdict(expected))
        steps = [StepResult(r, status, b"", kind, message, trace, check and tuple(check))
                 for r, (status, kind, message, trace, check) in zip(requests, answer["steps"])]
        if steps:
            steps[-1].body = base64.b64decode(answer["last_body"])
        if self.app.fresh_process:
            self.close()
        return ReplayResult(steps, expected, match=self.match)


def _read(pipe: Any, put: Any, tell_end: bool = False) -> None:
    for line in pipe:
        put(line)
    if tell_end:
        put(None)


def _last_app_line(trace: str) -> str | None:
    """The place in the app's code where its factory crashed."""
    frames = [f for f in app_frames(trace) if not f[0].startswith("ghostbug/")]
    return f"{frames[-1][0]}, in {frames[-1][1]}: {frames[-1][2]}" if frames else None
