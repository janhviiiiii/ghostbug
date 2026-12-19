"""Compare the strategies that decide which request order is tried first.

    .venv\\Scripts\\python benchmarks\\compare_search.py            # about 20 minutes; writes search_comparison.csv
    .venv\\Scripts\\python benchmarks\\compare_search.py --seeds 3  # a quick look; writes nothing

Every case is synthetic. One group of n requests overlaps, followed by one request that checks
the result and crashes if the group took effect in a certain order. The recorded order does not
crash. Each order is really replayed through Replayer, with a fresh app.

What varies:

  n         2, 4, 6, 8 or 10 overlapping requests, in positions chosen by the seed
  bug       pair:    b must take effect before a
            two:     the same for two separate pairs
            between: b before a, but a still before c
            fragile: b before a, while three others must keep their recorded order
  clues     good:       the requests that matter name the same resource as the crash; so do some others
            none:       opaque addresses, nothing to go by
            misleading: the crash names a resource that only unimportant requests share

Strategies have the same budget of tries. "arrival" tries only the recorded order. The case does not
know the strategy, and the strategy sees only the recorded requests, never the bug rule.
"""

from __future__ import annotations

import argparse
import csv
import platform
import random
import statistics
import sys
import time
import tracemalloc
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ghostbug.failure import Failure  # noqa: E402
from ghostbug.minimize import ddmin  # noqa: E402
from ghostbug.ordering import STRATEGIES, search_orders  # noqa: E402
from ghostbug.replay import RecordedRequest, Replayer  # noqa: E402

OUT = Path(__file__).with_name("search_comparison.csv")
SIZES = (2, 4, 6, 8, 10)
BUGS = {"pair": 2, "two": 4, "between": 3, "fragile": 5}  # and how many requests each needs
CLUES = ("good", "none", "misleading")


def app_factory(rule):
    """A tiny ASGI app. It remembers which request came when, and crashes when ``rule`` holds for that."""
    def build():
        log: list[str] = []

        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            if scope["method"] == "GET":
                if rule({token: place for place, token in enumerate(log)}):
                    raise AssertionError("the group took effect in the wrong order")
            else:
                log.append(dict(scope["headers"])[b"x-number"].decode())
            await send({"type": "http.response.start", "status": 204, "headers": []})
            await send({"type": "http.response.body", "body": b""})
        return app
    return build


def make_case(n: int, bug: str, clues: str, seed: int):
    rng = random.Random(f"{n}/{bug}/{clues}/{seed}")
    key = sorted(rng.sample(range(n), BUGS[bug]))
    if bug == "pair":
        a, b = key
        def rule(at): return a in at and b in at and at[b] < at[a]
    elif bug == "two":
        rng.shuffle(key)
        a, b, c, d = *sorted(key[:2]), *sorted(key[2:])
        def rule(at): return len(at.keys() & {a, b, c, d}) == 4 and at[b] < at[a] and at[d] < at[c]
    elif bug == "fragile":
        a, b = sorted(rng.sample(key, 2))
        c, d, e = (k for k in key if k not in (a, b))
        def rule(at): return len(at.keys() & set(key)) == 5 and at[b] < at[a] and at[c] < at[d] < at[e]
    else:
        a, b, c = key
        def rule(at): return len(at.keys() & {a, b, c}) == 3 and at[b] < at[a] < at[c]

    requests = []
    for i in range(n):
        other = f"shelf-{rng.choice('pqrs')}"
        if clues == "none":
            path = f"/do/{rng.getrandbits(64):016x}"
        elif clues == "good":
            path = f"/note/{'shelf-x' if i in key or rng.random() < 0.3 else other}"
        else:
            path = f"/note/{other if i in key else rng.choice(['shelf-x', other])}"
        requests.append(RecordedRequest(seq=i + 1, trace_id=str(i), method="POST", path=path, query="", body=b"",
                                        headers={"x-number": str(i)}, start_ns=i, end_ns=1000 + i, recorded_status=204))
    check = "/check" if clues == "none" else "/check/shelf-x"
    requests.append(RecordedRequest(seq=n + 1, trace_id="check", method="GET", path=check, query="", headers={}, body=b"",
                                    start_ns=5000, end_ns=5001, recorded_status=500, recorded_exception="AssertionError",
                                    recorded_message="the group took effect in the wrong order"))
    return requests, lambda at: rule({int(k): v for k, v in at.items()})


def run(n, bug, clues, seed, strategy, budget):
    requests, rule = make_case(n, bug, clues, seed)
    replayer = Replayer(app_factory(rule))
    expected = Failure(f"GET {requests[-1].path}", "AssertionError", 500, "the group took effect in the wrong order")
    started = time.perf_counter()
    if strategy == "arrival":
        tries, found = 1, replayer.replay(requests, expected).reproduced
        order = list(range(n + 1))
    else:
        report = search_orders(replayer, requests, expected, strategy=strategy, max_orders=budget, stop_at_first=True, seed=seed)
        tries, found = len(report.trials), bool(report.failing)
        order = report.first_failing.order if found else []
    seconds = time.perf_counter() - started
    minimal = ""
    if found:
        prefix = [requests[i] for i in order[:-1]]
        minimal = 1 + len(ddmin(prefix, lambda sub: replayer.replay([*sub, requests[-1]], expected).reproduced))
    return {"overlapping": n, "bug": bug, "clues": clues, "seed": seed, "strategy": strategy, "budget": budget,
            "found": int(found), "orders_tried": tries, "seconds": round(seconds, 5), "minimal_requests": minimal,
            "minimal_possible": BUGS[bug] + 1}


def memory(strategy, budget):
    """Peak memory of one long search, in KB: 10 overlapping requests and a bug that is never found."""
    requests, _ = make_case(10, "pair", "good", 0)
    replayer = Replayer(app_factory(lambda at: False))
    expected = Failure(f"GET {requests[-1].path}", "AssertionError", 500)
    tracemalloc.start()
    search_orders(replayer, requests, expected, strategy=strategy, max_orders=budget, stop_at_first=True)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return peak / 1024


def table(rows, strategies, budget):
    """Success rate and middle number of tries. A search that found nothing counts as the whole budget."""
    def cell(part):
        tries = [r["orders_tried"] if r["found"] else budget for r in part]
        return f"{sum(r['found'] for r in part) / len(part):4.0%} / {statistics.median(tries):g}"
    for title, key, values in (("bug", "bug", BUGS), ("overlapping", "overlapping", SIZES)):
        for clues in CLUES:
            print(f"\nclues: {clues}   (found / median orders tried)\n")
            print(f"| {title} | " + " | ".join(strategies) + " |\n|" + "---|" * (len(strategies) + 1))
            for v in values:
                group = [r for r in rows if r["clues"] == clues and r[key] == v]
                if group:
                    print(f"| {v} | " + " | ".join(cell([r for r in group if r["strategy"] == s]) for s in strategies) + " |")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--seeds", type=int, default=30)
    p.add_argument("--first-seed", type=int, default=1000, help="the pilot used 0 and 1, so the real run starts elsewhere")
    p.add_argument("--budget", type=int, default=100)
    args = p.parse_args()
    strategies = ("arrival", *STRATEGIES)
    rows = []
    for n, bug, clues in [(n, b, c) for n in SIZES for b in BUGS if BUGS[b] <= n for c in CLUES]:
        rows += [run(n, bug, clues, seed, s, args.budget)
                 for seed in range(args.first_seed, args.first_seed + args.seeds) for s in strategies]
        print(f"done: {n} overlapping, {bug}, clues {clues}", file=sys.stderr, flush=True)
    table(rows, strategies, args.budget)
    tries = {s: sum(r["orders_tried"] for r in rows if r["strategy"] == s) for s in strategies}
    print("\n| strategy | ms per order tried | peak memory, KB |\n|---|---|---|")
    for s in strategies:
        ms = 1000 * sum(r["seconds"] for r in rows if r["strategy"] == s) / tries[s]
        print(f"| {s} | {ms:.2f} | {'-' if s == 'arrival' else format(memory(s, args.budget), '.0f')} |")
    wrong = [r for r in rows if r["found"] and r["minimal_requests"] != r["minimal_possible"]]
    print(f"\n{len(rows)} searches; minimal sequence longer or shorter than expected: {len(wrong)}")
    print(f"Python {platform.python_version()}, {platform.system()} {platform.release()}")
    if args.seeds >= 30:
        with open(OUT, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, rows[0])
            writer.writeheader()
            writer.writerows(rows)
        print(f"rows written to {OUT}")


if __name__ == "__main__":
    main()
