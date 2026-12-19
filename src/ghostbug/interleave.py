"""Experiment: races *inside* request handlers.

GhostBug normally replays whole requests one after another. Some bugs cannot happen that
way: two handlers both read the stock, both wait, and both write. For these, the app marks
the places where it may be interrupted::

    from ghostbug.interleave import checkpoint

    left = state["stock"]
    await checkpoint("stock read")
    state["stock"] = left - 1

In normal operation a checkpoint does nothing. In :func:`search_interleavings` every request
stops at its checkpoints, only one request runs at a time, and GhostBug chooses who goes on.
It starts with the plain order and then adds one deviation after another, because most such
bugs need very few (the idea of iterative context bounding: Musuvathi and Qadeer, PLDI 2007).

Limits: only ``async`` code on one event loop, only at marked places, only in-process. It does
not control threads, databases or other processes, and it writes no regression test.
"""

from __future__ import annotations

import asyncio
import contextvars
import heapq
import itertools
from dataclasses import dataclass, field
from typing import Any, Sequence

from ghostbug.failure import Failure
from ghostbug.minimize import ddmin
from ghostbug.ordering import happens_before
from ghostbug.recorder import replay_mode
from ghostbug.replay import (
    IncompleteRecording, RecordedRequest, Replayer, ReplayTimeout, StepResult, _Lifespan, _run_loop, _send_request,
)
from ghostbug.rewrite import IdMap, fill_secrets

_turn: contextvars.ContextVar["_Turn | None"] = contextvars.ContextVar("ghostbug_turn", default=None)
_BLOCKED_AFTER = 0.25  # seconds without reaching a checkpoint: the request probably waits for another one


async def checkpoint(label: str = "checkpoint") -> None:
    """A place where another request may run in between. Does nothing outside of an experiment."""
    turn = _turn.get()
    if turn is not None:
        await turn.pause(label)


class _Turn:
    """One request under control: it runs only after ``go``, until it pauses or ends."""

    def __init__(self) -> None:
        self.go = asyncio.Event()
        self.stopped = asyncio.Event()  # paused or finished
        self.label = "start"
        self.result: StepResult | None = None

    async def pause(self, label: str) -> None:
        self.label = label
        self.go.clear()
        self.stopped.set()
        await self.go.wait()


@dataclass
class Move:
    """One decision: who could go on, and who did."""

    enabled: list[int]
    chosen: int
    until: str = ""  # the checkpoint where it stopped, or "end"


@dataclass
class Interleaving:
    moves: list[Move]
    failed: StepResult | None = None


@dataclass
class InterleavingReport:
    requests: list[RecordedRequest]
    expected: Failure
    runs: int = 0
    exhausted: bool = False  # every schedule was tried
    found: Interleaving | None = None
    minimal: list[RecordedRequest] = field(default_factory=list)
    schedule: Interleaving | None = None  # of the minimal requests
    verified: tuple[int, int] = (0, 0)

    def summary(self) -> str:
        what = f"{self.runs} schedule(s) tried" + (" (all there are)" if self.exhausted else "")
        if self.found is None:
            return f"{what}: none reproduced {self.expected.describe()}"
        lines = [f"{what}: number {self.runs} reproduced {self.found.failed.failure().describe()}",
                 f"{len(self.requests)} -> {len(self.minimal)} requests; crashed in {self.verified[0]} of {self.verified[1]} runs",
                 "schedule:"]
        for n, move in enumerate(self.schedule.moves, 1):
            r = self.minimal[move.chosen]
            lines.append(f"  {n}. #{move.chosen + 1} {r.name} runs to " + (f"checkpoint {move.until!r}" if move.until != "end" else "its end"))
        return "\n".join(lines)


async def _run(replayer: Replayer, app: Any, requests: Sequence[RecordedRequest], preds: list[set[int]],
               expected: Failure, wanted: list[int], strict: bool) -> Interleaving:
    """Run the requests under control.

    ``wanted`` says who goes on at each decision. With ``strict`` it is followed move by move and the
    plain order takes over at its end; otherwise entries that are impossible are skipped (some
    requests may have been removed).
    """
    lifespan = _Lifespan(app)
    await lifespan.start()
    ids, moves = IdMap(), []
    turns: dict[int, _Turn] = {}
    tasks: list[asyncio.Task] = []
    done: set[int] = set()
    blocked: set[int] = set()
    plan = list(wanted)
    current: int | None = None

    async def handle(i: int) -> None:
        _turn.set(turns[i])
        sent = fill_secrets(ids.apply(requests[i]), replayer.credentials)
        result = await _send_request(app, sent, lifespan.state)
        result.request = requests[i]
        ids.learn(requests[i], result.body)
        turns[i].result, turns[i].label = result, "end"
        turns[i].stopped.set()

    try:
        while len(done) < len(requests):
            for i in [i for i in blocked if turns[i].stopped.is_set()]:
                blocked.discard(i)  # it got what it was waiting for
                if turns[i].result:
                    done.add(i)
            enabled = [i for i in range(len(requests))
                       if i not in done and i not in blocked and (i in turns or preds[i] <= done)]
            if not enabled:
                if not blocked:
                    break
                waits = [asyncio.ensure_future(turns[i].stopped.wait()) for i in blocked]
                woken, rest = await asyncio.wait(waits, timeout=replayer.timeout, return_when=asyncio.FIRST_COMPLETED)
                for w in rest:
                    w.cancel()
                if not woken:
                    raise ReplayTimeout(f"{requests[min(blocked)].name} did not finish within {replayer.timeout:g} s")
                continue
            chosen = current if current in enabled else enabled[0]
            if strict and plan:
                chosen = plan.pop(0)
            elif not strict:
                possible = next((k for k, i in enumerate(plan) if i in enabled), None)
                if possible is not None:
                    chosen = plan.pop(possible)
            move = Move(enabled, chosen)
            moves.append(move)
            current = chosen
            if chosen not in turns:
                turns[chosen] = _Turn()
                tasks.append(asyncio.ensure_future(handle(chosen)))
            turn = turns[chosen]
            turn.stopped.clear()
            turn.go.set()
            try:
                await asyncio.wait_for(turn.stopped.wait(), _BLOCKED_AFTER)
            except asyncio.TimeoutError:
                blocked.add(chosen)  # let another one run; perhaps that one sets it free
                move.until = "a wait"
                continue
            move.until = turn.label
            if turn.result:
                done.add(chosen)
                if expected.matches(turn.result.failure(), replayer.match):
                    return Interleaving(moves, turn.result)
        await lifespan.stop()
        return Interleaving(moves)
    finally:
        for t in tasks:
            t.cancel()


def _once(replayer: Replayer, requests: Sequence[RecordedRequest], expected: Failure, wanted: list[int],
          strict: bool) -> Interleaving:
    if any(r.body_truncated for r in requests):
        raise IncompleteRecording("a request body was cut when recording; raise max_body_bytes and record again")
    with replay_mode():
        app, _ = replayer._build()
        return _run_loop(_run(replayer, app, requests, happens_before(requests), expected, wanted, strict))


def search_interleavings(
    replayer: Replayer, requests: list[RecordedRequest], expected: Failure, max_runs: int = 200, verify_runs: int = 10,
) -> InterleavingReport:
    """Look for a schedule of the requests' checkpoints that brings the failure back, then shrink it."""
    if type(replayer) is not Replayer:
        raise ValueError("interleaving needs the app in this process: use --app module:factory")
    report = InterleavingReport(requests, expected)
    number = itertools.count()
    todo: list[tuple[int, int, list[int]]] = [(0, next(number), [])]  # fewest deviations first
    while todo and report.runs < max_runs:
        deviations, _, start = heapq.heappop(todo)
        run = _once(replayer, requests, expected, start, strict=True)
        report.runs += 1
        if run.failed:
            report.found = run
            break
        taken = [m.chosen for m in run.moves]
        for at in range(len(start), len(run.moves)):
            for other in run.moves[at].enabled:
                if other != taken[at]:
                    heapq.heappush(todo, (deviations + 1, next(number), taken[:at] + [other]))
    report.exhausted = not todo and report.found is None
    if report.found is None:
        return report

    order = [m.chosen for m in report.found.moves]
    last = order[-1]
    others = [i for i in range(len(requests)) if i != last and i in order]

    def follow(keep: list[int]) -> Interleaving:
        kept = sorted([*keep, last])
        place = {i: n for n, i in enumerate(kept)}
        return _once(replayer, [requests[i] for i in kept], expected, [place[i] for i in order if i in place], strict=False)

    kept = ddmin(others, lambda keep: follow(keep).failed is not None)
    report.minimal = [requests[i] for i in sorted([*kept, last])]
    report.schedule = follow(kept)
    report.verified = sum(follow(kept).failed is not None for _ in range(verify_runs)), verify_runs
    return report
