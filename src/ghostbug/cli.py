"""Command line.

    ghostbug replay recordings/shop.jsonl --app examples.shop_app:replay_app
    ghostbug orders recordings/shop.jsonl --app examples.shop_app:replay_app
    ghostbug minimize recordings/shop.jsonl --app examples.shop_app:replay_app --emit-test tests/test_bug.py
    ghostbug dashboard --dir recordings --app examples.shop_app:replay_app
    ghostbug check                           # can the apps in ghostbug.toml be replayed?
"""

from __future__ import annotations

import argparse
import importlib
import os
import secrets
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from ghostbug.config import DEFAULT_FILE, AppConfig, ConfigError, load_config, read_secret
from ghostbug.failure import MODES, expected_failure, near_misses
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.ordering import STRATEGIES, search_orders
from ghostbug.process import ProcessReplayer
from ghostbug.recorder import read_events, recorded_app, split_sessions
from ghostbug.testing import regression_test_source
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


def _apps(args: argparse.Namespace) -> dict[str, AppConfig]:
    """The apps in ghostbug.toml. Only a file that was asked for must exist."""
    if args.config:
        return load_config(args.config)
    return load_config(DEFAULT_FILE) if Path(DEFAULT_FILE).is_file() else {}


def _configured_app(args: argparse.Namespace, events: list | None = None) -> AppConfig:
    """The app named by --app, or else by the recording, or else the only one there is."""
    apps = _apps(args)
    if not apps:
        raise ConfigError("say which app to replay: --app module:factory, or describe it in ghostbug.toml")
    made_by = (recorded_app(events or []) or {}).get("name")
    name = args.app or made_by or (next(iter(apps)) if len(apps) == 1 else None)
    if name not in apps:
        raise ConfigError((f"ghostbug.toml does not describe the app {name!r}" if name else "say which app with --app")
                          + f"; it has: {', '.join(apps)}")
    return apps[name]


def _credentials(args: argparse.Namespace) -> dict[str, str]:
    given = {}
    for text in args.credential or []:
        name, sign, value = text.partition("=")
        if not sign:
            raise ConfigError(f"--credential takes NAME=VALUE, got {text!r}")
        given[name] = value
    return given


def _replayer(args: argparse.Namespace, events: list) -> Replayer:
    if args.app and ":" in args.app:
        reset = import_target(args.reset) if args.reset else None
        given = {k: read_secret(v, "--credential") for k, v in _credentials(args).items()}
        return Replayer(import_target(args.app), reset=reset, match=args.match, credentials=given,
                        timeout=DEFAULT_TIMEOUT if args.timeout is None else args.timeout or None)
    app = _configured_app(args, events)
    app = replace(app, credentials={**app.credentials, **_credentials(args)},
                  timeout=app.timeout if args.timeout is None else args.timeout or None)
    print(f"app: {app.name} {app.current_version() or ''}".rstrip() + f", test environment: {app.test_environment}")
    return ProcessReplayer(app, match=args.match)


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

    with _replayer(args, events) as replayer:
        return _replay_with(replayer, requests, expected, args)


def _replay_with(replayer: Replayer, requests: list, expected: Any, args: argparse.Namespace) -> int:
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
    with _replayer(args, events) as replayer:
        report = search_orders(
            replayer,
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


def _interleave(args: argparse.Namespace) -> int:
    from ghostbug.interleave import search_interleavings

    events = _load_session(args)
    if events is None:
        return 2
    requests = requests_from_events(events)
    expected = expected_failure(requests)
    if expected is None:
        print("no failure in this session: nothing to search for")
        return 2
    print(f"looking for: {expected.describe()} on {expected.request_name}")
    with _replayer(args, events) as replayer:
        try:
            report = search_interleavings(replayer, requests, expected, max_runs=args.max_runs)
        except ValueError as exc:
            print(exc)
            return 2
    print(report.summary())
    return 0 if report.found else 1


def _minimize(args: argparse.Namespace) -> int:
    events = _load_session(args)
    if events is None:
        return 2
    try:
        with _replayer(args, events) as replayer:
            repro = find_minimal(
                replayer,
                events,
                runs_per_test=args.runs_per_test,
                min_hits=args.min_hits,
                max_orders=args.max_orders,
                verify_runs=args.verify_runs,
                strategy=args.strategy,
                seed=args.seed,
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
            regression_test_source(repro, source=Path(args.recording).name, **_test_settings(replayer, args)),
            encoding="utf-8",
        )
        print(f"regression test written to {path}")
        if isinstance(replayer, ProcessReplayer):
            print(f"run it with the app's own Python, from {replayer.app.path}")
    return 0


def _test_settings(replayer: Replayer, args: argparse.Namespace) -> dict[str, Any]:
    if isinstance(replayer, ProcessReplayer):
        return replayer.app.for_test()
    return {"app_target": args.app, "reset_target": args.reset, "credentials": _credentials(args)}


def _check(args: argparse.Namespace) -> int:
    """Try everything a replay needs, one thing after the other, and explain the first problem."""
    apps = _apps(args)
    if not apps:
        raise ConfigError(f"there is no {args.config or DEFAULT_FILE} here")
    chosen = [_configured_app(args)] if args.app else list(apps.values())
    failed = 0
    for app in chosen:
        print(f"{app.name}  ({app.path})")
        try:
            app.require_test_environment()
            print(f"  ok    test environment: {app.test_environment}")
            with ProcessReplayer(app) as replayer:
                replayer.start()
                print(f"  ok    {app.factory} found (Python {replayer.python_version})")
                replayer.replay([])
                print("  ok    the app was built" + (", reset" if app.reset else "") + ", started and stopped")
                started = time.perf_counter()
                for _ in range(5):
                    replayer.replay([])
                print(f"  ok    it can be repeated ({(time.perf_counter() - started) * 200:.0f} ms each)")
            if app.version:
                version = app.current_version()
                print(f"  {'ok   ' if version else 'note '} version: {version or 'unknown (is this a git repository?)'}")
        except (ConfigError, ReplayError) as exc:
            failed += 1
            print("  FAIL  " + str(exc).replace("\n", "\n        "))
    return 1 if failed else 0


def _bench(args: argparse.Namespace) -> int:
    from ghostbug import bench

    _add_cwd()
    cases = import_target(f"{args.cases}:CASES")
    if args.only:
        cases = [c for c in cases if any(word in (c.name, c.kind) for word in args.only)]
    if not cases:
        print(f"no case in {args.cases} has the name or kind {', '.join(args.only or [])}")
        return 2
    rows = bench.run_cases(cases, args.strategy or ["guided", "nearest", "random"], args.seeds, args.first_seed)
    if not rows:
        return 2
    print(f"\n{bench.summary(rows)}")
    if args.out:
        bench.write_csv(rows, args.out)
        print(f"\n{len(rows)} rows written to {args.out}")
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
    extra += [TargetApp.from_config(app) for app in _apps(args).values()]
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
        timeout=DEFAULT_TIMEOUT if args.timeout is None else args.timeout or None,
        token=token,
    )
    if not (STATIC / "index.html").is_file():
        print("note: the web page is not built; only the API is served (cd dashboard; npm run build)")
    url = f"http://{args.host}:{args.port}" + (f"/?token={token}" if token else "")
    print(f"GhostBug dashboard: {url}   (Ctrl+C to stop)")
    if not args.app and not extra:
        print("browsing only: pass --app (and --reset) or write a ghostbug.toml to enable 'Find minimal reproduction'")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _timeout(p: argparse.ArgumentParser) -> None:
    p.add_argument("--config", metavar="FILE", help=f"the file that describes your apps (default: {DEFAULT_FILE}, if it exists)")
    p.add_argument("--timeout", type=float, metavar="SECONDS",
                   help=f"longest one replayed request may take (default {DEFAULT_TIMEOUT:g}; 0: no limit)")


def _strategy(p: argparse.ArgumentParser) -> None:
    p.add_argument("--strategy", choices=STRATEGIES, default="guided",
                   help="which orders to try first. guided: swap requests that touched the same data, mixed with nearest and random (default); "
                        "flips: swap any pair; nearest: closest to the recording; random: seeded sampling")
    p.add_argument("--seed", type=int, default=0, help="seed for --strategy random")


def _common(p: argparse.ArgumentParser) -> None:
    _timeout(p)
    p.add_argument("--match", choices=MODES, default="strict",
                   help="when a crash counts as the recorded one. strict (default): same error, message and code "
                        "path; flexible: same error and line of code; legacy: same error type on the same request")
    p.add_argument("recording", help="a .jsonl file written by the Recorder")
    p.add_argument("--app",
                   help="module:factory that builds the app, e.g. examples.shop_app:replay_app, or the name of an app "
                        "in ghostbug.toml (default: the app named in the recording)")
    p.add_argument("--credential", action="append", metavar="NAME=VALUE",
                   help="a test value for a header or field that was removed as secret, e.g. "
                        "Authorization=env:TEST_TOKEN (env: reads a variable)")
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
    _strategy(op)
    op.add_argument("--max-orders", type=int, default=100, help="most orders to try (default 100)")
    op.add_argument("--runs", type=int, default=1, help="replays per order (default 1)")
    op.add_argument("--all-orders", action="store_true",
                    help="ignore recorded timing and treat every request as concurrent")
    op.set_defaults(func=_orders)

    mp = sub.add_parser("minimize", help="shrink the recording to the fewest requests that still fail")
    _common(mp)
    mp.add_argument("--max-orders", type=int, default=100,
                    help="most orders to try if the recorded order does not fail (default 100)")
    _strategy(mp)
    mp.add_argument("--runs-per-test", type=int, default=1,
                    help="replays per candidate, for flaky bugs (default 1)")
    mp.add_argument("--min-hits", type=int, default=1,
                    help="failing replays needed to count a candidate as failing (default 1)")
    mp.add_argument("--verify-runs", type=int, default=20,
                    help="replays of the minimal sequence to measure reliability (default 20)")
    mp.add_argument("--emit-test", metavar="PATH", help="write a pytest regression test for the minimal sequence")
    mp.set_defaults(func=_minimize)

    ip = sub.add_parser("interleave", help="experiment: search inside requests, at the app's checkpoints")
    _common(ip)
    ip.add_argument("--max-runs", type=int, default=200, help="most schedules to try (default 200)")
    ip.set_defaults(func=_interleave)

    cp = sub.add_parser("check", help="try out the apps in ghostbug.toml and explain what prevents a replay")
    cp.add_argument("app", nargs="?", help="only this app")
    cp.add_argument("--config", metavar="FILE", help=f"default: {DEFAULT_FILE}")
    cp.set_defaults(func=_check)

    bp = sub.add_parser("bench", help="run cases whose right answer is known, and compare")
    bp.add_argument("cases", help="a module with a list CASES, e.g. benchmarks.cases")
    bp.add_argument("--seeds", type=int, default=10, help="runs per case and search (default 10)")
    bp.add_argument("--first-seed", type=int, default=0)
    bp.add_argument("--strategy", action="append", choices=STRATEGIES, help="may be repeated (default: guided, nearest and random)")
    bp.add_argument("--only", action="append", metavar="NAME", help="only cases with this name or kind; may be repeated")
    bp.add_argument("--out", metavar="CSV", help="write one row per run to this file")
    bp.set_defaults(func=_bench)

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
    except ConfigError as exc:
        print(exc)
        return 2


if __name__ == "__main__":
    sys.exit(main())
