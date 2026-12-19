"""Command line.

    ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app
    ghostbug orders recordings/shop.jsonl --app examples.shop_app:replay_app
    ghostbug minimize recordings/shop.jsonl --app examples.shop_app:replay_app --emit-test tests/test_bug.py
    ghostbug dashboard --dir recordings --app examples.shop_app:replay_app
"""

from __future__ import annotations

import argparse
import importlib
import os
import secrets
import sys
from pathlib import Path
from typing import Any

from ghostbug.failure import MODES, expected_failure, near_misses
from ghostbug.minimize import NotReproducible, find_minimal, regression_test_source
from ghostbug.ordering import STRATEGIES, search_orders
from ghostbug.recorder import read_events, split_sessions
from ghostbug.replay import DEFAULT_TIMEOUT, ReplayError, Replayer, requests_from_events


def import_target(target: str) -> Any:
    """Resolve ``package.module:attr.sub`` to an object."""
    module_name, _, attr_path = target.partition(":")
    if not attr_path:
        raise SystemExit(f"expected module:attribute, got {target!r}")
    # Like uvicorn: let the user's own modules be found from where they run us.
    _add_cwd()
    try:
        obj: Any = importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        raise SystemExit(f"cannot import {module_name!r}: {exc}") from exc
    for part in attr_path.split("."):
        obj = getattr(obj, part)
    return obj


def _add_cwd() -> None:
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())


def _load_session(args: argparse.Namespace) -> list | None:
    recorded, bad = read_events(args.recording)
    if bad:
        print(f"note: skipped {len(bad)} unreadable line(s), first at line {bad[0]}")
    sessions = split_sessions(recorded)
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
    reset = import_target(args.reset) if args.reset else None
    return Replayer(import_target(args.app), reset=reset, timeout=args.timeout or None, match=args.match)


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
        print(f"looking for: {expected.label} on {expected.request_name}")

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
    if not report.reproduced:
        _hint([f for r in report.results for f in r.other_failures], expected, args.match)
    return 0 if report.reproduced else 1


def _hint(others: list, expected: Any, match: str) -> None:
    hint = near_misses(others, expected, match)
    if hint:
        print(hint)


def _orders(args: argparse.Namespace) -> int:
    events = _load_session(args)
    if events is None:
        return 2
    requests = requests_from_events(events)
    expected = expected_failure(requests)
    if expected is None:
        print("no failure in this session: nothing to search for")
        return 2
    print(f"looking for: {expected.label} on {expected.request_name}")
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
    if not report.failing:
        _hint(report.other_failures, expected, args.match)
    return 0 if report.failing else 1


def _minimize(args: argparse.Namespace) -> int:
    events = _load_session(args)
    if events is None:
        return 2
    try:
        repro = find_minimal(
            _replayer(args),
            events,
            runs_per_test=args.runs_per_test,
            min_hits=args.min_hits,
            max_orders=args.max_orders,
            verify_runs=args.verify_runs,
        )
    except ValueError as exc:
        print(exc)
        return 2
    except NotReproducible as exc:
        print(f"could not reproduce: {exc}")
        return 1
    print(repro.summary())
    if args.emit_test:
        path = Path(args.emit_test)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            regression_test_source(repro, args.app, args.reset, source=Path(args.recording).name),
            encoding="utf-8",
        )
        print(f"regression test written to {path}")
    return 0


def _dashboard(args: argparse.Namespace) -> int:
    try:
        import uvicorn

        from ghostbug.dashboard.guard import LOCAL_HOSTS, MIN_TOKEN
        from ghostbug.dashboard.server import STATIC, TargetApp, create_dashboard_app
    except ImportError:
        print('the dashboard needs fastapi and uvicorn: pip install "ghostbug[dashboard]"')
        return 2
    token = args.token or os.environ.get("GHOSTBUG_TOKEN") or None
    if token == "auto":
        token = secrets.token_urlsafe(24)
    if token and len(token) < MIN_TOKEN:
        print(f"the token is too short: use at least {MIN_TOKEN} characters, or --token auto")
        return 2
    if token is None and args.host.strip("[]") not in LOCAL_HOSTS:
        print(f"--host {args.host} lets other computers read and delete your recordings and run your app.\n"
              "Add --token auto to allow only people who have the link.")
        return 2
    _add_cwd()
    routers, salt = [], None
    for name in args.lab or []:
        try:
            plugin = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            print(f"cannot import plugin {name!r}: {exc}")
            return 2
        routers.append(plugin.router)
        salt = getattr(plugin, "cache_salt", salt)
    extra = []
    for values in args.app_for or []:
        if len(values) not in (2, 3):
            print("--app-for takes PATTERN APP [RESET]")
            return 2
        pattern, target, reset_target = [*values, None][:3]
        extra.append(TargetApp(import_target(target), import_target(reset_target) if reset_target else None,
                               target, reset_target, pattern))
    app = create_dashboard_app(
        args.dir,
        app_factory=import_target(args.app) if args.app else None,
        reset=import_target(args.reset) if args.reset else None,
        app_target=args.app,
        reset_target=args.reset,
        verify_runs=args.verify_runs,
        routers=routers,
        cache_salt=salt,
        extra_apps=extra,
        timeout=args.timeout or None,
        token=token,
    )
    if not (STATIC / "index.html").is_file():
        print("note: the web page is not built; only the API is served (cd dashboard; npm run build)")
    url = f"http://{args.host}:{args.port}" + (f"/?token={token}" if token else "")
    print(f"GhostBug dashboard: {url}   (Ctrl+C to stop)")
    if not args.app and not extra:
        print("browsing only: pass --app (and --reset) to enable 'Find minimal reproduction'")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _timeout(p: argparse.ArgumentParser) -> None:
    p.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, metavar="SECONDS",
                   help=f"longest one replayed request may take (default {DEFAULT_TIMEOUT:g}; 0: no limit)")


def _common(p: argparse.ArgumentParser) -> None:
    _timeout(p)
    p.add_argument("--match", choices=MODES, default="strict",
                   help="when a crash counts as the recorded one. strict (default): same error, message and code "
                        "path; flexible: same error and line of code; legacy: same error type on the same request")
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

    mp = sub.add_parser("minimize", help="shrink the recording to the fewest requests that still fail")
    _common(mp)
    mp.add_argument("--max-orders", type=int, default=100,
                    help="most orders to try if the recorded order does not fail (default 100)")
    mp.add_argument("--runs-per-test", type=int, default=1,
                    help="replays per candidate, for flaky bugs (default 1)")
    mp.add_argument("--min-hits", type=int, default=1,
                    help="failing replays needed to count a candidate as failing (default 1)")
    mp.add_argument("--verify-runs", type=int, default=20,
                    help="replays of the minimal sequence to measure reliability (default 20)")
    mp.add_argument("--emit-test", metavar="PATH", help="write a pytest regression test for the minimal sequence")
    mp.set_defaults(func=_minimize)

    dp = sub.add_parser("dashboard", help="open the web dashboard for a folder of recordings")
    dp.add_argument("--dir", default="recordings", help="folder of .jsonl recordings (default: recordings)")
    dp.add_argument("--app", help="module:factory to replay against; enables analysis")
    dp.add_argument("--reset", help="module:callable run before each replay")
    dp.add_argument("--app-for", action="append", nargs="+", metavar=("PATTERN", "APP"),
                    help='replay recordings whose name matches PATTERN against another app, with an optional '
                         'reset: --app-for "tickets*.jsonl" examples.ticket_app:replay_app')
    dp.add_argument("--host", default="127.0.0.1")
    dp.add_argument("--port", type=int, default=8001)
    dp.add_argument("--token", metavar="SECRET",
                    help="ask for this token; needed when --host is not this computer. 'auto' makes one. "
                         "The variable GHOSTBUG_TOKEN works too and does not show in the process list")
    dp.add_argument("--verify-runs", type=int, default=20,
                    help="replays of the minimal sequence to measure reliability (default 20)")
    dp.add_argument("--lab", action="append", metavar="MODULE",
                    help="a module with a FastAPI `router` to add, e.g. examples.lab (the demo's Bug Lab)")
    _timeout(dp)
    dp.set_defaults(func=_dashboard)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ReplayError as exc:
        print(f"replay stopped: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
