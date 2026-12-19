"""``ghostbug bench``: run a list of cases whose right answer is written down in advance.

A case says which requests are really needed (``needed``) and what should happen (``expect``). The search never
sees either; they are compared with its result afterwards. The cases live in a Python module with a list
``CASES``, such as ``benchmarks/cases.py``.

Every row says what ``kind`` of case it is: "synthetic" (bugs made for this purpose), "independent" (a separate
app, with a bug made on purpose) or "historical" (a real bug of a published project). The kinds are never averaged
together, because a good result on one says little about another.
"""

from __future__ import annotations

import csv
import math
import platform
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import ghostbug
from ghostbug.events import Event
from ghostbug.failure import expected_failure
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.replay import Replayer, requests_from_events

KINDS = ("synthetic", "independent", "historical")
EXPECT = {
    "bug": "the failure should be found and cut down to the needed requests",
    "nothing": "nothing should be found, because there is no bug or the app is fixed",
    "out of reach": "nothing should be found, although there is a bug: a known limit of whole-request replay",
}


class Skip(Exception):
    """The case cannot run on this computer, for example because its app is not installed."""


@dataclass(frozen=True)
class Case:
    name: str
    kind: str
    cause: str                                # in words, for people
    events: Callable[[int], Sequence[Event]]  # the recording for a seed
    replayer: Callable[[], Replayer]
    needed: tuple[str, ...] = ()              # the requests that the bug needs, e.g. "POST /cart/ravi/add"
    expect: str = "bug"
    seeds: int | None = None                  # at most this many, for cases that are slow or always the same
    strategies: tuple[str, ...] | None = None  # only these, for cases in which the order does not matter
    options: dict[str, Any] = field(default_factory=dict)  # for find_minimal

    def __post_init__(self) -> None:
        if self.kind not in KINDS or self.expect not in EXPECT:
            raise ValueError(f"case {self.name}: kind must be one of {KINDS} and expect one of {tuple(EXPECT)}")
        if self.expect == "bug" and not self.needed:
            raise ValueError(f"case {self.name}: say in advance which requests are needed")


class _Counting:
    """Counts the replays that go through a replayer."""

    def __init__(self, replayer: Replayer):
        self._replayer, self.count = replayer, 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._replayer, name)

    def replay(self, *args: Any, **kwargs: Any) -> Any:
        self.count += 1
        return self._replayer.replay(*args, **kwargs)

    def reproduce(self, *args: Any, **kwargs: Any) -> Any:
        self.count += kwargs.get("runs", 0)
        return self._replayer.reproduce(*args, **kwargs)


def run_case(case: Case, seed: int, strategy: str, replayer: Replayer, events: Sequence[Event]) -> dict[str, Any]:
    requests = requests_from_events(events)
    row: dict[str, Any] = {
        "kind": case.kind, "case": case.name, "expect": case.expect, "seed": seed, "strategy": strategy,
        "max_orders": case.options.get("max_orders", 100), "replays_per_try": case.options.get("runs_per_test", 1),
        "requests": len(requests), "needed": len(case.needed) or "", "failure_recorded": int(expected_failure(requests) is not None),
        "recorded_order_fails": "", "found": 0, "order_number": "", "minimal": "", "right_requests": "", "reliability": "",
    }
    counting = _Counting(replayer)
    started = time.perf_counter()
    if row["failure_recorded"]:
        try:
            result = find_minimal(counting, events, strategy=strategy, seed=seed, **case.options)  # type: ignore[arg-type]
        except NotReproducible:
            row["recorded_order_fails"] = 0
        else:
            names = [r.name for r in result.minimal]
            row |= {
                "recorded_order_fails": int(result.recorded_order_fails), "found": 1, "minimal": len(names),
                "order_number": result.ordering.found_at if result.ordering else 1,
                # The failing request is last; the others may have more than one order that fails.
                "right_requests": int(sorted(names) == sorted(case.needed) and names[-1] == case.needed[-1]),
                "reliability": round(result.verification.rate, 3) if result.verification else "",
            }
    row["replays"] = counting.count
    row["seconds"] = round(time.perf_counter() - started, 3)
    row["as_expected"] = int(row["right_requests"] == 1 if case.expect == "bug" else not row["found"])
    row |= {"ghostbug": ghostbug.__version__, "python": platform.python_version(),
            "system": f"{platform.system()} {platform.release()} {platform.machine()}"}
    return row


def run_cases(
    cases: Iterable[Case], strategies: Sequence[str], seeds: int, first_seed: int = 0, say: Callable[[str], None] = print
) -> list[dict[str, Any]]:
    rows = []
    for case in cases:
        done: list[dict[str, Any]] = []
        try:
            with case.replayer() as replayer:
                for seed in range(first_seed, first_seed + min(seeds, case.seeds or seeds)):
                    events = list(case.events(seed))  # the same recording for every strategy
                    done += [run_case(case, seed, s, replayer, events) for s in case.strategies or strategies]
        except Skip as why:
            say(f"skipped: {case.name}: {why}")
            continue
        rows += done
        say(f"done: {case.name}: {sum(r['as_expected'] for r in done)} of {len(done)} as expected")
    return rows


def interval(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """The 95% Wilson interval: where the true rate probably lies when ``hits`` of ``n`` were counted."""
    if not n:
        return 0.0, 1.0
    p = hits / n
    middle, spread = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (middle - spread) / (1 + z * z / n)), min(1.0, (middle + spread) / (1 + z * z / n))


def summary(rows: Sequence[dict[str, Any]]) -> str:
    """One table per kind of case, as Markdown."""
    def middle(part: list[dict[str, Any]], key: str) -> str:
        values = [r[key] for r in part if r[key] != ""]
        return f"{statistics.median(values):g}" if values else "-"

    lines = []
    for kind in KINDS:
        of_kind = [r for r in rows if r["kind"] == kind]
        if not of_kind:
            continue
        lines += ["", f"**{kind}**", "",
                  "| case | expected | search | as expected | 95% interval | order number | replays | requests | reliability | seconds |",
                  "|---|---|---|---|---|---|---|---|---|---|"]
        for case, strategy in dict.fromkeys((r["case"], r["strategy"]) for r in of_kind):
            part = [r for r in of_kind if (r["case"], r["strategy"]) == (case, strategy)]
            good = sum(r["as_expected"] for r in part)
            low, high = interval(good, len(part))
            size = middle(part, "requests") + (f" → {middle(part, 'minimal')}" if any(r["found"] for r in part) else "")
            lines.append(f"| {case} | {part[0]['expect']} | {strategy} | {good} of {len(part)} | {low:.0%}–{high:.0%} | "
                         f"{middle(part, 'order_number')} | {middle(part, 'replays')} | {size} | {middle(part, 'reliability')} | "
                         f"{middle(part, 'seconds')} |")
    return "\n".join(lines[1:])


def write_csv(rows: Sequence[dict[str, Any]], path: str | Path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
