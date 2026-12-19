"""Ordering search: find the order of requests that makes the bug happen.

The recorder saw requests *arrive* in some order, but when two requests run
at the same time, the server may apply their effects in the other order.
Replaying in arrival order then misses the bug.

This module works out which orders were possible and replays them:

1. **Happens-before.** Request A must come before B if A was answered before
   B arrived (``A.end_ns < B.start_ns``). Requests whose time spans overlap
   are *concurrent*: either order is possible. Only orders that keep every
   happens-before pair are tried, so every order tried could really have
   happened.
2. **Search.** Four strategies decide what is tried first:

   * ``guided`` (default) flips whole pairs: "let this request take effect
     after that one". Pairs that touched the same data come first (see
     :mod:`ghostbug.evidence`). It takes turns with ``random`` and ``nearest``:
     random orders are good at bugs that many orders show, and the fixed share
     of ``nearest`` means that wrong clues can delay a failing order but never
     hide it.
   * ``flips`` flips pairs without clues and without the other two. It does not reach
     every order; it is there to see what the clues add.
   * ``nearest`` starts from the recorded order and explores outward one swap
     of adjacent concurrent requests at a time (breadth-first).
   * ``random`` samples possible orders with a fixed seed.

3. **Triggers.** After the search, a concurrent pair (A, B) is a trigger when
   A ran before B in every failing order and B ran before A in at least one
   passing order. That pair is the ordering the bug depends on.

The search is bounded by ``max_orders`` replays, because the number of
possible orders grows factorially with the number of concurrent requests.
"""

from __future__ import annotations

import heapq
import itertools
import math
import random
from collections import deque
from dataclasses import dataclass, field
from typing import Iterator, Sequence

from ghostbug.evidence import pair_scores
from ghostbug.failure import Failure, failing_index
from ghostbug.replay import RecordedRequest, Replayer

Order = tuple[int, ...]


# ---------------------------------------------------------------- happens-before


def happens_before(requests: Sequence[RecordedRequest]) -> list[set[int]]:
    """For each request, the indexes of requests that must run before it.

    Request ``i`` precedes ``j`` when ``i`` was answered strictly before ``j``
    arrived. Equal timestamps count as concurrent, so the relation can never
    contain a cycle. A request with no recorded answer is treated as
    concurrent with everything after it. Both cases only widen the search.
    """
    preds: list[set[int]] = [set() for _ in requests]
    for j, b in enumerate(requests):
        for i, a in enumerate(requests):
            if i != j and a.end_ns is not None and b.start_ns is not None and a.end_ns < b.start_ns:
                preds[j].add(i)
    return preds


def concurrent_pairs(preds: list[set[int]]) -> list[tuple[int, int]]:
    """Pairs (i, j), i < j, with no happens-before between them."""
    n = len(preds)
    return [(i, j) for i in range(n) for j in range(i + 1, n) if i not in preds[j] and j not in preds[i]]


def is_valid(order: Order, preds: list[set[int]]) -> bool:
    seen: set[int] = set()
    for i in order:
        if not preds[i] <= seen:
            return False
        seen.add(i)
    return True


def _inversions(order: Order) -> int:
    """How many pairs are swapped compared with the recorded order (Kendall tau distance)."""
    return sum(1 for a in range(len(order)) for b in range(a + 1, len(order)) if order[a] > order[b])


# ---------------------------------------------------------------- strategies


def nearest_orders(preds: list[set[int]]) -> Iterator[Order]:
    """Valid orders, starting from the recorded one, nearest first.

    Breadth-first over swaps of adjacent concurrent requests. Every valid
    order is reachable this way, and orders come out in order of how many
    swaps they are from the recording.
    """
    start: Order = tuple(range(len(preds)))
    seen = {start}
    queue = deque([start])
    while queue:
        order = queue.popleft()
        yield order
        for k in range(len(order) - 1):
            a, b = order[k], order[k + 1]
            if a in preds[b]:
                continue  # a must stay before b
            nxt = order[:k] + (b, a) + order[k + 2:]
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)


def random_orders(preds: list[set[int]], seed: int = 0, attempts: int = 10_000) -> Iterator[Order]:
    """Distinct valid orders, sampled at random (recorded order first).

    Builds each order by repeatedly picking, at random, one of the requests
    whose predecessors have all been placed. Stops after ``attempts`` samples
    in a row turn up nothing new.
    """
    rng = random.Random(seed)
    n = len(preds)
    start: Order = tuple(range(n))
    seen = {start}
    yield start
    misses = 0
    while misses < attempts:
        placed: list[int] = []
        placed_set: set[int] = set()
        while len(placed) < n:
            ready = [i for i in range(n) if i not in placed_set and preds[i] <= placed_set]
            pick = rng.choice(ready)
            placed.append(pick)
            placed_set.add(pick)
        order = tuple(placed)
        if order in seen:
            misses += 1
            continue
        misses = 0
        seen.add(order)
        yield order


def flip_orders(preds: list[set[int]], scores: dict[tuple[int, int], float]) -> Iterator[Order]:
    """Orders made by flipping concurrent pairs, the most promising first.

    Flipping (i, j) lets the earlier request i take effect after j and leaves everything else as
    recorded. It takes one step however many requests lie between them, where swapping neighbours
    needs one step for each. Single flips are tried alone and in combination, by the product of
    their scores. Most ordering bugs need very few flips (compare "bug depth" in Burckhardt et al.,
    ASPLOS 2010), but not all do, so this alone is not a complete search.
    """
    pairs = sorted(scores, key=lambda p: (-scores[p], p[1] - p[0], p))
    if not pairs:
        return
    cost = [-math.log(scores[p]) for p in pairs]
    # Each set of flips comes out exactly once, in order of its score: from a set whose last member is
    # number k, go on to the set with k+1 added and to the one with k replaced by k+1.
    heap = [(cost[0], (0,))]
    while heap:
        total, chosen = heapq.heappop(heap)
        order = _flipped(preds, [pairs[k] for k in chosen])
        if order is not None:
            yield order
        k = chosen[-1] + 1
        if k < len(pairs):
            heapq.heappush(heap, (total + cost[k], chosen + (k,)))
            heapq.heappush(heap, (total + cost[k] - cost[k - 1], chosen[:-1] + (k,)))


def _flipped(preds: list[set[int]], flips: list[tuple[int, int]]) -> Order | None:
    """The order closest to the recorded one in which j runs before i for every flip (i, j).

    None when the flips contradict each other or happens-before.
    """
    n = len(preds)
    before = dict(enumerate(preds))
    for i, j in flips:
        before[i] = before[i] | {j}
    after: dict[int, list[int]] = {}
    missing = [len(before[i]) for i in range(n)]
    for i in range(n):
        for j in before[i]:
            after.setdefault(j, []).append(i)
    ready = [i for i in range(n) if not missing[i]]
    heapq.heapify(ready)
    order = []
    while ready:
        i = heapq.heappop(ready)
        order.append(i)
        for j in after.get(i, ()):
            missing[j] -= 1
            if not missing[j]:
                heapq.heappush(ready, j)
    return tuple(order) if len(order) == n else None


SAFE_SHARE = 3  # guided search takes every third order from the plain search


def guided_orders(preds: list[set[int]], scores: dict[tuple[int, int], float], seed: int = 0) -> Iterator[Order]:
    """In turn: the next order of :func:`nearest_orders`, of :func:`flip_orders` and a random one.

    This is the safety rule. An order that the plain search reaches as number k is tried here as
    number 3k at the latest, whatever the scores say, and nothing is ever left out.
    """
    plain = nearest_orders(preds)
    # Random sampling gives up early when it finds little that is new; the plain search goes on.
    sources = [plain, flip_orders(preds, scores), random_orders(preds, seed, attempts=50)]
    seen: set[Order] = set()
    for turn in itertools.count():
        order = next((o for o in sources[turn % SAFE_SHARE] if o not in seen), None)
        if order is None:
            order = next((o for o in plain if o not in seen), None)
            if order is None:
                return  # the plain search has seen every order
        seen.add(order)
        yield order


STRATEGIES = ("guided", "nearest", "flips", "random")


# ---------------------------------------------------------------- the search


@dataclass
class OrderTrial:
    order: Order
    reproduced: int
    runs: int
    distance: int  # swaps away from the recorded order
    min_hits: int = 1  # failing replays needed to count the order as failing
    failed_at: int | None = None  # position in ``order`` of the request that failed

    @property
    def failed(self) -> bool:
        return self.reproduced >= self.min_hits


@dataclass
class OrderingReport:
    requests: list[RecordedRequest]
    expected: Failure
    preds: list[set[int]]
    trials: list[OrderTrial] = field(default_factory=list)
    exhausted: bool = False  # True when every possible order was tried
    strategy: str = "guided"
    # Other failures of the same request that came up: not the bug being looked for.
    other_failures: list[Failure] = field(default_factory=list)

    def label(self, i: int) -> str:
        return f"#{i + 1} {self.requests[i].name}"

    @property
    def concurrent(self) -> list[tuple[int, int]]:
        return concurrent_pairs(self.preds)

    @property
    def failing(self) -> list[OrderTrial]:
        return [t for t in self.trials if t.failed]

    @property
    def passing(self) -> list[OrderTrial]:
        return [t for t in self.trials if not t.failed]

    @property
    def recorded_order_fails(self) -> bool | None:
        for t in self.trials:
            if t.distance == 0:
                return t.failed
        return None

    @property
    def first_failing(self) -> OrderTrial | None:
        """The failing order closest to the recording."""
        failing = self.failing
        return min(failing, key=lambda t: t.distance) if failing else None

    @property
    def found_at(self) -> int | None:
        """How many orders had been tried when the first failing one came up (1 = the very first).

        The search goes on after that to learn which pair matters, so this is not ``len(trials)``.
        """
        return next((n for n, t in enumerate(self.trials, 1) if t.failed), None)

    def triggers(self) -> list[tuple[int, int]]:
        """Concurrent pairs (first, second) that decide whether the bug happens.

        ``first`` ran before ``second`` in every failing order, and the other
        way round in at least one passing order.
        """
        failing, passing = self.failing, self.passing
        if not failing or not passing:
            return []
        found = []
        for i, j in self.concurrent:
            for first, second in ((i, j), (j, i)):
                def before(t: OrderTrial) -> bool:
                    return t.order.index(first) < t.order.index(second)

                if all(before(t) for t in failing) and any(not before(t) for t in passing):
                    found.append((first, second))
        return found

    def summary(self) -> str:
        lines = [f"{len(self.requests)} requests, {len(self.concurrent)} concurrent pair(s)"]
        for i, j in self.concurrent:
            lines.append(f"  {self.label(i)}  ||  {self.label(j)}")
        recorded = self.recorded_order_fails
        if recorded is not None:
            lines.append(f"recorded order: {'fails' if recorded else 'passes'}")
        scope = "all possible orders" if self.exhausted else "budget reached"
        lines.append(
            f"tried {len(self.trials)} order(s) ({scope}): "
            f"{len(self.failing)} fail, {len(self.passing)} pass"
        )
        best = self.first_failing
        if best is None:
            lines.append("no tried order reproduced the failure")
            return "\n".join(lines)
        lines.append(f"first failing order: number {self.found_at}")
        lines.append(f"failing order ({best.distance} swap(s) from the recording):")
        for pos, i in enumerate(best.order, 1):
            lines.append(f"  {pos}. {self.label(i)}")
        for first, second in self.triggers():
            lines.append(f"trigger: {self.label(first)} runs before {self.label(second)}")
        return "\n".join(lines)


def _relevant(requests: list[RecordedRequest], expected: Failure, preds: list[set[int]]) -> int:
    """How many leading requests can matter: drop those that began after the failing one ended."""
    k = failing_index(requests, expected)
    later = [j for j in range(len(requests)) if k in preds[j]]
    return min(later) if later else len(requests)


def search_orders(
    replayer: Replayer,
    requests: list[RecordedRequest],
    expected: Failure,
    strategy: str = "guided",
    max_orders: int = 100,
    runs_per_order: int = 1,
    respect_timing: bool = True,
    stop_at_first: bool = False,
    seed: int = 0,
    min_hits: int = 1,
) -> OrderingReport:
    """Replay possible orders of ``requests`` and record which ones fail.

    ``respect_timing=False`` ignores the recorded timings and treats every
    request as concurrent with every other (all n! orders are possible).
    ``stop_at_first`` ends the search at the first failing order; leave it
    off to collect enough passing and failing orders to name the trigger.
    An order fails when at least ``min_hits`` of its ``runs_per_order`` replays do.
    """
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}, got {strategy!r}")
    preds = happens_before(requests) if respect_timing else [set() for _ in requests]
    keep = _relevant(requests, expected, preds)
    requests = requests[:keep]
    preds = [p & set(range(keep)) for p in preds[:keep]]

    report = OrderingReport(requests=requests, expected=expected, preds=preds)
    report.strategy = strategy
    if strategy == "random":
        orders = random_orders(preds, seed)
    elif strategy == "nearest":
        orders = nearest_orders(preds)
    else:
        pairs = concurrent_pairs(preds)
        if strategy == "guided":
            orders = guided_orders(preds, pair_scores(requests, pairs, expected), seed)
        else:
            recorded = tuple(range(len(requests)))
            orders = itertools.chain([recorded], flip_orders(preds, dict.fromkeys(pairs, 0.5)))
    for order in orders:
        if len(report.trials) >= max_orders:
            break
        sequence = [requests[i] for i in order]
        results = [replayer.replay(sequence, expected) for _ in range(runs_per_order)]
        crashes = [r.reproduced_at for r in results if r.reproduced]
        report.trials.append(OrderTrial(order, len(crashes), runs_per_order, _inversions(order), min_hits,
                                        crashes[0] if crashes else None))
        for r in results:
            report.other_failures += r.other_failures
        if stop_at_first and report.trials[-1].failed:
            break
    else:
        # Random sampling and flips do not know whether they have seen every order.
        report.exhausted = strategy in ("guided", "nearest")
    return report
