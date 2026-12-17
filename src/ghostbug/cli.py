"""Command line.

    ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app
    ghostbug orders recordings/shop.jsonl --app examples.shop_app:replay_app
"""

from __future__ import annotations

import argparse
import importlib
import os
import sys
from typing import Any

from ghostbug.ordering import STRATEGIES, search_orders
from ghostbug.recorder import load_events, split_sessions
from ghostbug.replay import Replayer, expected_failure, requests_from_events


def _import(target: str) -> Any:
    """Resolve ``package.module:attr.sub`` to an object."""
    module_name, _, attr_path = target.partition(":")
    if not attr_path:
        raise SystemExit(f"expected module:attribute, got {target!r}")
    # Like uvicorn: let the user's own modules be found from where they run us.
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    try:
        obj: Any = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        raise SystemExit(f"cannot import {module_name!r}: {exc}") from exc
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    return obj


def _load_session(args: argparse.Namespace) -> list | None:
    sessions = split_sessions(load_events(args.recording))
    if not sessions:
        print("recording is empty")
        return None
    try:
        events = sessions[args.session]
    except IndexError:
        print(f"no session {args.session}: the recording has {len(sessions)}")
        return None
    print(f"session {args.session % len(sessions) + 1} of {len(sessions)}")
    return events


def _replayer(args: argparse.Namespace) -> Replayer:
    reset = _import(args.reset) if args.reset else None
    return Replayer(_import(args.app), reset=reset)


def _replay(args: argparse.Namespace) -> int:
    events = _load_session(args)
    if events is None:
        return 2
    requests = requests_from_events(events)
    expected = expected_failure(requests)
    print(f"{len(requests)} requests")
    if expected is None:
        print("no failure in this session; replaying once to compare statuses")
    else:
        what = expected.exception_type or f"HTTP {expected.status}"
        print(f"looking for: {what} on {expected.request_name}")

    replayer = _replayer(args)

    if expected is None:
        result = replayer.replay(requests, None, stop_on_failure=False)
        for step in result.steps:
            mark = "DIFF" if step.diverged else "ok  "
            print(f"  {mark} {step.status} {step.request.name} (recorded {step.request.recorded_status})")
        return 1 if result.divergences else 0

    report = replayer.reproduce(requests, expected, runs=args.runs)
    if args.verbose:
        for step in report.results[0].steps:
            mark = "FAIL" if step.failed else "ok  "
            print(f"  {mark} {step.status} {step.request.name}")
    print(report)
    return 0 if report.reproduced else 1


def _orders(args: argparse.Namespace) -> int:
    events = _load_session(args)
    if events is None:
        return 2
    requests = requests_from_events(events)
    expected = expected_failure(requests)
    if expected is None:
        print("no failure in this session: nothing to search for")
        return 2
    what = expected.exception_type or f"HTTP {expected.status}"
    print(f"looking for: {what} on {expected.request_name}")
    report = search_orders(
        _replayer(args),
        requests,
        expected,
        strategy=args.strategy,
        max_orders=args.max_orders,
        runs_per_order=args.runs,
        respect_timing=not args.all_orders,
        seed=args.seed,
    )
    print(report.summary())
    return 0 if report.failing else 1


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("recording", help="a .jsonl file written by the Recorder")
    p.add_argument("--app", required=True,
                   help="module:factory that builds the app, e.g. examples.shop_app:replay_app")
    p.add_argument("--reset", help="module:callable run before each replay, e.g. examples.shop_app:carts.clear")
    p.add_argument("--session", type=int, default=-1,
                   help="which app session in the file to use; -1 (default) is the latest")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ghostbug")
    sub = parser.add_subparsers(dest="command", required=True)

    rp = sub.add_parser("replay", help="replay a recording and measure how often the failure comes back")
    _common(rp)
    rp.add_argument("--runs", type=int, default=10, help="replays to run (default 10)")
    rp.add_argument("-v", "--verbose", action="store_true", help="print each step of the first run")
    rp.set_defaults(func=_replay)

    op = sub.add_parser("orders", help="search the possible orders of concurrent requests for the failing one")
    _common(op)
    op.add_argument("--strategy", choices=STRATEGIES, default="nearest",
                    help="nearest: closest to the recording first (default); random: seeded sampling")
    op.add_argument("--max-orders", type=int, default=100, help="most orders to try (default 100)")
    op.add_argument("--runs", type=int, default=1, help="replays per order (default 1)")
    op.add_argument("--all-orders", action="store_true",
                    help="ignore recorded timing and treat every request as concurrent")
    op.add_argument("--seed", type=int, default=0, help="seed for --strategy random")
    op.set_defaults(func=_orders)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
