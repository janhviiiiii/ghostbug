"""The dashboard's backend: a small JSON API over the recordings folder, plus the built web page.

    ghostbug dashboard --dir recordings --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear

Routes:

    GET  /api/recordings                         the .jsonl files and their sessions
    GET  /api/recordings/{file}/sessions/{n}     requests, timings, failure, concurrency
    POST /api/recordings/{file}/sessions/{n}/analyze
                                                 run the full pipeline (needs --app)
    PUT  /api/recordings/{file}                  upload a recording (the request body is the .jsonl text)
    DELETE /api/recordings/{file}                delete a recording

Plugins (``routers``) can add more routes, such as the demo shop's Bug Lab.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any, Callable

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ghostbug.events import Event, EventKind
from ghostbug.minimize import NotReproducible, Reproduction, find_minimal, regression_test_source
from ghostbug.ordering import concurrent_pairs, happens_before
from ghostbug.recorder import load_events, split_sessions
from ghostbug.replay import RecordedRequest, Replayer, expected_failure, requests_from_events

STATIC = Path(__file__).parent / "static"
NAME = re.compile(r"^[\w.-]{1,80}\.jsonl$")
MAX_UPLOAD = 20 * 1024 * 1024

# Replays share the target app's global state, so only one may run at a time.
# Plugins that drive the same app (the Bug Lab) take this lock too.
replay_lock = threading.Lock()


def parse_recording(text: str) -> list[Event]:
    """Check uploaded text line by line; raise ValueError naming the first bad line."""
    events = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(Event.from_dict(json.loads(line)))
        except Exception as exc:
            raise ValueError(f"line {number} is not a GhostBug event: {exc}") from exc
    if not events:
        raise ValueError("the file has no events")
    return events


def _body_text(r: RecordedRequest) -> str:
    try:
        return r.body.decode("utf-8")
    except UnicodeDecodeError:
        return f"<{len(r.body)} bytes of binary data>"


def _failure_details(events: list[Event], trace_id: str) -> dict[str, Any]:
    for e in events:
        if e.kind is EventKind.EXCEPTION and e.trace_id == trace_id:
            return {"message": e.payload.get("message"), "traceback": e.payload.get("traceback")}
    return {"message": None, "traceback": None}


def session_summary(events: list[Event]) -> dict[str, Any]:
    requests = requests_from_events(events)
    failure = expected_failure(requests)
    return {
        "events": len(events),
        "requests": len(requests),
        "started_at": events[0].wall_time if events else None,
        "failure": None if failure is None else {
            "request_name": failure.request_name,
            "exception_type": failure.exception_type,
            "status": failure.status,
        },
    }


def session_detail(events: list[Event]) -> dict[str, Any]:
    requests = requests_from_events(events)
    origin = events[0].mono_ns if events else 0

    def ms(ns: int | None) -> float | None:
        return None if ns is None else round((ns - origin) / 1e6, 3)

    custom: dict[str, list[dict[str, Any]]] = {}
    for e in events:
        if e.kind is EventKind.CUSTOM:
            custom.setdefault(e.trace_id, []).append(
                {"name": e.name, "payload": e.payload, "t_ms": ms(e.mono_ns)}
            )

    failure = expected_failure(requests)
    failure_info = None
    if failure is not None:
        index = next(
            i for i, r in enumerate(requests)
            if r.name == failure.request_name
            and (r.recorded_exception is not None or (r.recorded_status or 0) >= 500)
        )
        failure_info = {
            "index": index,
            "request_name": failure.request_name,
            "exception_type": failure.exception_type,
            "status": failure.status,
            **_failure_details(events, requests[index].trace_id),
        }

    return {
        **session_summary(events),
        "failure": failure_info,
        "duration_ms": ms(max((e.mono_ns for e in events), default=origin)),
        "concurrent": concurrent_pairs(happens_before(requests)),
        "request_list": [
            {
                "index": i,
                "seq": r.seq,
                "trace_id": r.trace_id,
                "method": r.method,
                "path": r.path,
                "query": r.query,
                "headers": r.headers,
                "body": _body_text(r),
                "status": r.recorded_status,
                "exception": r.recorded_exception,
                "start_ms": ms(r.start_ns),
                "end_ms": ms(r.end_ns),
                "events": custom.get(r.trace_id, []),
            }
            for i, r in enumerate(requests)
        ],
    }


def analysis_json(repro: Reproduction, requests: list[RecordedRequest], test_source: str) -> dict[str, Any]:
    index_of = {r.seq: i for i, r in enumerate(requests)}
    ordering = None
    if repro.ordering is not None:
        o = repro.ordering
        best = o.first_failing
        ordering = {
            "tries": len(o.trials),
            "exhausted": o.exhausted,
            "failing": len(o.failing),
            "passing": len(o.passing),
            "distance": best.distance,
            "failing_order": [index_of[o.requests[i].seq] for i in best.order],
            "triggers": [
                {"first": index_of[o.requests[a].seq], "second": index_of[o.requests[b].seq]}
                for a, b in o.triggers()
            ],
        }
    v = repro.verification
    return {
        "event_count": repro.event_count,
        "request_count": len(repro.original),
        "recorded_order_fails": repro.recorded_order_fails,
        "ordering": ordering,
        "ddmin": {
            "from": len(repro.failing_sequence),
            "to": len(repro.minimal),
            "replays": repro.stats.tests,
            "cache_hits": repro.stats.cache_hits,
            "seconds": round(repro.seconds, 3),
        },
        "verification": None if v is None else {"runs": v.runs, "reproduced": v.reproduced, "rate": v.rate},
        "minimal": [index_of[r.seq] for r in repro.minimal],
        "reduction": repro.reduction,
        "regression_test": test_source,
    }


def create_dashboard_app(
    recordings_dir: str | Path = "recordings",
    app_factory: Callable[..., Any] | None = None,
    reset: Callable[[], None] | None = None,
    app_target: str | None = None,
    reset_target: str | None = None,
    verify_runs: int = 20,
    routers: list[APIRouter] | None = None,
    cache_salt: Callable[[], str] | None = None,
) -> FastAPI:
    """Build the dashboard. Without ``app_factory`` it only browses recordings."""
    root = Path(recordings_dir)
    api = FastAPI(title="GhostBug dashboard", docs_url="/api/docs", openapi_url="/api/openapi.json")
    root.mkdir(parents=True, exist_ok=True)
    api.state.recordings_dir = root  # plugins write their recordings here
    cache: dict[tuple[str, int, float, str], dict[str, Any]] = {}
    # Parsed sessions and their summaries, per file version (mtime + size): a file is parsed
    # once, not on every page load. Appending to it (a new session) changes the version.
    parsed: dict[str, tuple[tuple[int, int], list[list[Event]], list[dict[str, Any]]]] = {}

    def load(path: Path) -> tuple[list[list[Event]], list[dict[str, Any]]]:
        st = path.stat()
        version = (st.st_mtime_ns, st.st_size)
        hit = parsed.get(path.name)
        if hit is None or hit[0] != version:
            sessions = split_sessions(load_events(path))
            hit = (version, sessions, [{"index": i, **session_summary(x)} for i, x in enumerate(sessions)])
            parsed[path.name] = hit
        return hit[1], hit[2]

    def recording(name: str) -> Path:
        # Only files that are directly in the folder: no "../" tricks.
        path = root / name
        if path.suffix != ".jsonl" or path.parent.resolve() != root.resolve() or not path.is_file():
            raise HTTPException(404, f"no recording named {name!r}")
        return path

    def session(name: str, n: int) -> list[Event]:
        sessions, _ = load(recording(name))
        if not 0 <= n < len(sessions):
            raise HTTPException(404, f"{name} has {len(sessions)} session(s), not {n + 1}")
        return sessions[n]

    @api.get("/api/info")
    def info() -> dict[str, Any]:
        return {
            "recordings_dir": str(root.resolve()),
            "can_analyze": app_factory is not None,
            "app": app_target,
            "reset": reset_target,
            "verify_runs": verify_runs,
            "plugins": [r.prefix for r in routers or []],
        }

    @api.get("/api/recordings")
    def list_recordings() -> list[dict[str, Any]]:
        out = []
        for path in sorted(root.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
            _, summaries = load(path)
            out.append({"file": path.name, "modified": path.stat().st_mtime, "sessions": summaries})
        return out

    @api.put("/api/recordings/{name}")
    async def upload(name: str, request: Request) -> dict[str, Any]:
        if not NAME.match(name):
            raise HTTPException(422, "name it like my-recording.jsonl (letters, digits, . _ -)")
        path = root / name
        if path.exists():
            raise HTTPException(409, f"{name} already exists")
        body = await request.body()
        if len(body) > MAX_UPLOAD:
            raise HTTPException(413, "recordings over 20 MB are not accepted")
        try:
            events = parse_recording(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        path.write_bytes(body)
        return {"file": name, "events": len(events), "sessions": len(split_sessions(events))}

    @api.delete("/api/recordings/{name}")
    def delete(name: str) -> dict[str, Any]:
        path = recording(name)
        with replay_lock:
            path.unlink()
        for key in [k for k in cache if k[0] == name]:
            del cache[key]
        parsed.pop(name, None)
        return {"deleted": name}

    @api.get("/api/recordings/{name}/sessions/{n}")
    def get_session(name: str, n: int) -> dict[str, Any]:
        return {"file": name, "index": n, **session_detail(session(name, n))}

    @api.post("/api/recordings/{name}/sessions/{n}/analyze")
    def analyze(name: str, n: int) -> dict[str, Any]:
        if app_factory is None:
            raise HTTPException(
                409, "start the dashboard with --app (and --reset) to analyze recordings"
            )
        events = session(name, n)
        key = (name, n, recording(name).stat().st_mtime, cache_salt() if cache_salt else "")
        if key in cache:
            return cache[key]
        with replay_lock:
            try:
                repro = find_minimal(Replayer(app_factory, reset=reset), events, verify_runs=verify_runs)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except NotReproducible as exc:
                raise HTTPException(422, f"could not reproduce: {exc}") from exc
        source = regression_test_source(repro, app_target or "your.module:create_app", reset_target, name)
        cache[key] = result = analysis_json(repro, requests_from_events(events), source)
        return result

    for router in routers or []:
        api.include_router(router)

    if (STATIC / "index.html").is_file():
        api.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

        @api.get("/{path:path}", include_in_schema=False)
        def page(path: str) -> FileResponse:
            # Unknown API paths are errors, not the web page.
            if path == "api" or path.startswith("api/"):
                raise HTTPException(404, "no such API route")
            return FileResponse(STATIC / "index.html")

    return api
