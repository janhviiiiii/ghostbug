"""Minimization: cut a failing recording down to the few requests that matter.

Uses delta debugging (Zeller and Hildebrandt, "Simplifying and Isolating
Failure-Inducing Input", IEEE TSE 2002). ``ddmin`` splits the requests into
chunks and replays smaller and smaller subsets, keeping any subset that
still fails. It ends with a *1-minimal* sequence: removing any single
request from it makes the failure go away.

Two things make it cheaper here than the textbook version:

* The failing request is pinned. The failure is defined as a crash on that
  request, so it is in every candidate and only the requests before it are
  searched.
* Every subset tried is cached, so no subset is replayed twice.

``find_minimal`` runs the whole pipeline on a recording:

1. replay in recorded order;
2. if that does not fail, run ordering search to find an order that does;
3. delta-debug that order down to a minimal sequence;
4. replay the minimal sequence many times to report how reliably it fails.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable, Sequence, TypeVar

from ghostbug.events import Event
from ghostbug.failure import Failure, expected_failure, near_misses
from ghostbug.ordering import OrderingReport, search_orders
from ghostbug.replay import (
    RecordedRequest,
    Replayer,
    ReproductionReport,
    requests_from_events,
)

T = TypeVar("T")


# ---------------------------------------------------------------- delta debugging


@dataclass
class DDStats:
    tests: int = 0       # subsets actually replayed
    cache_hits: int = 0  # subsets asked for again and answered from the cache


class DoesNotFail(ValueError):
    """ddmin was given an input that does not fail."""


def _split(items: list[int], n: int) -> list[list[int]]:
    """Split ``items`` into ``n`` nearly equal, non-empty, contiguous chunks."""
    size, extra = divmod(len(items), n)
    chunks, start = [], 0
    for i in range(n):
        end = start + size + (1 if i < extra else 0)
        chunks.append(items[start:end])
        start = end
    return [c for c in chunks if c]


def ddmin(
    items: Sequence[T],
    fails: Callable[[list[T]], bool],
    stats: DDStats | None = None,
) -> list[T]:
    """Return a 1-minimal sub-sequence of ``items`` for which ``fails`` is true.

    ``fails(items)`` must be true. Relative order is always kept.
    """
    stats = stats if stats is not None else DDStats()
    cache: dict[tuple[int, ...], bool] = {}

    def test(idx: list[int]) -> bool:
        key = tuple(idx)
        if key in cache:
            stats.cache_hits += 1
            return cache[key]
        stats.tests += 1
        cache[key] = result = fails([items[i] for i in idx])
        return result

    current = list(range(len(items)))
    if not test(current):
        raise DoesNotFail("ddmin needs a failing input to start from")
    if not current or test([]):
        return []

    n = 2
    while len(current) >= 2:
        chunks = _split(current, n)
        reduced = False
        # 1. Does one chunk alone still fail?
        for chunk in chunks:
            if test(chunk):
                current, n, reduced = chunk, 2, True
                break
        # 2. Does everything except one chunk still fail?
        if not reduced:
            for i in range(len(chunks)):
                complement = [x for j, c in enumerate(chunks) if j != i for x in c]
                if test(complement):
                    current, n, reduced = complement, max(n - 1, 2), True
                    break
        # 3. Neither: split finer, or stop when chunks are single requests.
        if not reduced:
            if n >= len(current):
                break
            n = min(len(current), 2 * n)
    return [items[i] for i in current]


# ---------------------------------------------------------------- the pipeline


@dataclass
class Reproduction:
    """Everything ``find_minimal`` learned about one failure."""

    expected: Failure
    event_count: int
    original: list[RecordedRequest]
    recorded_order_fails: bool
    ordering: OrderingReport | None
    failing_sequence: list[RecordedRequest]
    minimal: list[RecordedRequest]
    stats: DDStats = field(default_factory=DDStats)
    seconds: float = 0.0
    verification: ReproductionReport | None = None
    match: str = "strict"

    @property
    def reduction(self) -> float:
        """Share of requests removed, 0..1."""
        return 1 - len(self.minimal) / len(self.original) if self.original else 0.0

    @property
    def crash(self) -> Failure | None:
        """The failure the minimal sequence ends in. Its numbers may differ from the recorded ones."""
        for r in self.verification.results if self.verification else []:
            if r.reproduced:
                return r.steps[r.reproduced_at].failure()
        return None

    def summary(self) -> str:
        e = self.expected
        lines = [
            f"session: {self.event_count} events, {len(self.original)} requests",
            f"failure: {e.label} on {e.request_name}",
            f"recorded: {e.describe()}  [{self.match} matching]",
            "step 1 replay in recorded order: "
            + ("reproduces" if self.recorded_order_fails else "does not reproduce"),
        ]
        if self.ordering is not None:
            best = self.ordering.first_failing
            lines.append(
                f"step 2 ordering search: failing order found at try {self.ordering.found_at} of "
                f"{len(self.ordering.trials)} ({best.distance} swap(s) from the recording)"
            )
            for first, second in self.ordering.triggers():
                lines.append(f"       trigger: {self.ordering.label(first)} runs before "
                             f"{self.ordering.label(second)}")
        else:
            lines.append("step 2 ordering search: not needed")
        lines.append(
            f"step 3 delta debugging: {len(self.failing_sequence)} -> {len(self.minimal)} requests "
            f"in {self.stats.tests} replays ({self.seconds:.2f} s)"
        )
        if self.verification is not None:
            lines.append(f"step 4 verify: {self.verification}")
            if self.crash:
                lines.append(f"       ends in: {self.crash.describe()}")
        lines.append("minimal reproduction:")
        for pos, r in enumerate(self.minimal, 1):
            lines.append(f"  {pos}. {r.name}{_body_preview(r)}")
        lines.append(
            f"cut {self.event_count} events ({len(self.original)} requests) to "
            f"{len(self.minimal)} requests ({self.reduction:.1%} fewer requests)"
        )
        return "\n".join(lines)


def _body_preview(r: RecordedRequest, limit: int = 60) -> str:
    if not r.body:
        return ""
    try:
        text = r.body.decode("utf-8")
    except UnicodeDecodeError:
        return f"  <{len(r.body)} bytes>"
    text = " ".join(text.split())
    return "  " + (text if len(text) <= limit else text[: limit - 3] + "...")


class NotReproducible(Exception):
    """Neither the recorded order nor any order tried reproduced the failure."""


def find_minimal(
    replayer: Replayer,
    events: Sequence[Event],
    runs_per_test: int = 1,
    min_hits: int = 1,
    max_orders: int = 100,
    verify_runs: int = 20,
) -> Reproduction:
    """Find a minimal request sequence that reproduces the recording's failure.

    For timing-dependent bugs, replay each candidate ``runs_per_test`` times
    and count it as failing when it fails at least ``min_hits`` times.
    """
    events = list(events)
    original = requests_from_events(events)
    expected = expected_failure(original)
    if expected is None:
        raise ValueError("the recording contains no failure to minimize")

    others: list[Failure] = []  # failures of the same request that are not the recorded one

    def crash_at(sequence: list[RecordedRequest]) -> int | None:
        """Position of the request that fails like the recorded one; None if too few replays fail."""
        positions = []
        for _ in range(runs_per_test):
            result = replayer.replay(sequence, expected)
            others.extend(result.other_failures)
            if result.reproduced_at is not None:
                positions.append(result.reproduced_at)
            if len(positions) >= min_hits:
                return positions[0]
        return None

    sequence, at = original, crash_at(original)
    recorded_fails = at is not None
    ordering = None
    if not recorded_fails:
        ordering = search_orders(
            replayer, original, expected, max_orders=max_orders,
            runs_per_order=runs_per_test, min_hits=min_hits, stop_at_first=False,
        )
        best = ordering.first_failing
        if best is None:
            hint = near_misses(others + ordering.other_failures, expected, replayer.match)
            removed = replayer.missing_secrets(original)
            if removed:
                hint += (f" Secrets were removed from the recording ({', '.join(removed[:5])}), so requests that "
                         "need them, such as a login, cannot work in a replay. Give test values with --credential "
                         "or in ghostbug.toml.")
            raise NotReproducible(
                f"no order reproduced {expected.describe()} on {expected.request_name} "
                f"({len(ordering.trials)} tried). {hint.strip()}".strip()
            )
        sequence, at = [ordering.requests[i] for i in best.order], best.failed_at
    sequence = sequence[: at + 1]  # requests after the crash never run

    stats = DDStats()
    started = time.perf_counter()
    minimal = sequence
    while True:
        prefix, pinned = minimal[:-1], minimal[-1]
        crashed_at: dict[tuple[int, ...], int] = {}

        def fails(sub: list[RecordedRequest]) -> bool:
            position = crash_at(sub + [pinned])
            if position is None:
                return False
            crashed_at[tuple(map(id, sub))] = position
            return True

        try:
            kept = ddmin(prefix, fails, stats)
        except DoesNotFail as exc:
            raise NotReproducible(
                f"{expected.request_name} crashed once in replay, then not again with the same requests, so the bug is "
                f"flaky. Use more replays per candidate (now {runs_per_test}, with {min_hits} crash(es) needed)"
            ) from exc
        # Usually the pinned request crashed. But an earlier call of the same endpoint may have
        # crashed instead: then that one is the end of the sequence, and it can be cut further.
        position = crashed_at[tuple(map(id, kept))]
        minimal = (kept + [pinned])[: position + 1]
        if position == len(kept):
            break
    seconds = time.perf_counter() - started

    verification = replayer.reproduce(minimal, expected, runs=verify_runs) if verify_runs else None
    return Reproduction(
        expected=expected,
        event_count=len(events),
        original=original,
        recorded_order_fails=recorded_fails,
        ordering=ordering,
        failing_sequence=sequence,
        minimal=minimal,
        stats=stats,
        seconds=seconds,
        verification=verification,
        match=replayer.match,
    )


# ---------------------------------------------------------------- regression test


def regression_test_source(
    repro: Reproduction,
    app_target: str,
    reset_target: str | None = None,
    source: str = "a recording",
) -> str:
    """Python source of a pytest test that replays the minimal sequence.

    The test fails while the bug is present and passes once it is fixed,
    so it can be committed with the fix to stop the bug coming back.
    """
    e = repro.expected
    reqs = []
    for r in repro.minimal:
        headers = {k: v for k, v in r.headers.items() if k == "content-type"}
        reqs.append(
            "    RecordedRequest(\n"
            f"        seq={r.seq}, trace_id={r.trace_id!r}, method={r.method!r}, path={r.path!r},\n"
            f"        query={r.query!r}, headers={headers!r}, body={r.body!r},\n"
            "    ),"
        )
    reset = f"import_target({reset_target!r})" if reset_target else "None"
    check = f", check={e.check!r}" if e.check else ""
    return f'''"""Regression test written by GhostBug from {source}.

Minimal reproduction: {len(repro.minimal)} of {len(repro.original)} recorded requests.
Fails while the bug is present; passes once it is fixed.
"""

from ghostbug.cli import import_target
from ghostbug.replay import Failure, RecordedRequest, Replayer

REQUESTS = [
{chr(10).join(reqs)}
]

EXPECTED = Failure({e.request_name!r}, {e.exception_type!r}, {e.status!r}{check})


def test_{_slug(e)}():
    replayer = Replayer(import_target({app_target!r}), reset={reset}, match="legacy")
    result = replayer.replay(REQUESTS, EXPECTED)
    step = result.steps[-1]
    assert not result.reproduced, (
        f"{{EXPECTED.request_name}} still fails: {{step.failure().describe()}}"
    )
'''


def _slug(e: Failure) -> str:
    words = [w for w in e.request_name.lower().replace("/", " ").split() if w.isidentifier()]
    return "_".join(["no", re.sub(r"\W", "", e.exception_type or e.check or "server_error").lower(), "on", *words])[:80]
