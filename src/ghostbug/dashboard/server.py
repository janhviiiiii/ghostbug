"""The dashboard's backend: a small JSON API over the recordings folder, plus the built web page.

    ghostbug dashboard --dir recordings --app examples.shop_app:replay_app --reset examples.shop_app:carts.clear

Routes:

    GET  /api/recordings                         the .jsonl files and their sessions
    GET  /api/recordings/{file}/sessions/{n}     requests, timings, failure, concurrency
    POST /api/recordings/{file}/sessions/{n}/analyze
                                                 run the full pipeline (needs --app)
    GET  /api/recordings/{file}/sessions/{n}/analysis
                                                 the saved investigation, if there is one
    GET  /api/recordings/{file}/sessions/{n}/report?fmt=md|html
                                                 the saved investigation as a downloadable report
    PUT  /api/recordings/{file}                  upload a recording (the request body is the .jsonl text)
    DELETE /api/recordings/{file}                delete a recording
    GET  /api/live/{file}                        server-sent events: new events as they are appended

Investigations are saved under <recordings>/.ghostbug/, so they survive a restart.

One dashboard can serve recordings of several apps. Apps from ghostbug.toml are recognised by the
app name inside the recording; ``--app-for "tickets*.jsonl" module:factory`` goes by the file name,
and --app handles the rest.

Plugins (``routers``) can add more routes, such as the demo apps' Bug Lab.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import json
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal

from fastapi import APIRouter, Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, model_validator
from fastapi.staticfiles import StaticFiles

from ghostbug.config import AppConfig, ConfigError
from ghostbug.events import Event, EventKind
from ghostbug.failure import Failure, expected_failure, failing_index
from ghostbug.minimize import NotReproducible, Reproduction, find_minimal
from ghostbug.ordering import concurrent_pairs, happens_before
from ghostbug.process import ProcessReplayer
from ghostbug.recorder import parse_event, read_events, recorded_app, split_sessions
from ghostbug.replay import DEFAULT_TIMEOUT, RecordedRequest, ReplayError, Replayer, requests_from_events
from ghostbug.testing import regression_test_source
from ghostbug.dashboard.guard import Guard
from ghostbug.dashboard.report import report_html, report_markdown

STATIC = Path(__file__).parent / "static"
NAME = re.compile(r"^[\w.-]{1,80}\.jsonl$")
SAVED = ("analyzed_at", "seconds", "settings", "app_version")  # shown with a saved investigation
MAX_UPLOAD = 20 * 1024 * 1024

# Replays share the target app's global state, so only one may run at a time.
# Plugins that drive the same app (the Bug Lab) take this lock too.
replay_lock = threading.Lock()


@dataclass(frozen=True)
class TargetApp:
    """An app to replay recordings against, and the import paths it was given as.

    With ``config`` the app is replayed in a process of its own.
    """

    factory: Callable[..., Any] | None = None
    reset: Callable[[], None] | None = None
    target: str | None = None
    reset_target: str | None = None
    pattern: str = "*"  # recordings it handles, e.g. "tickets*.jsonl"
    config: AppConfig | None = None

    @classmethod
    def from_config(cls, app: AppConfig) -> "TargetApp":
        return cls(target=app.factory, reset_target=app.reset, config=app)

    def handles(self, file: str, recorded: dict[str, Any] | None) -> bool:
        if self.config is None:
            return fnmatch.fnmatch(file.lower(), self.pattern.lower())
        if recorded and recorded.get("name"):
            return recorded["name"] == self.config.name
        return any(fnmatch.fnmatch(file.lower(), p.lower()) for p in self.config.recordings)

    def replayer(self, timeout: float | None, match: str) -> Replayer:
        if self.config:
            return ProcessReplayer(self.config, timeout=timeout, match=match)
        return Replayer(self.factory, reset=self.reset, timeout=timeout, match=match)

    def version(self) -> str | None:
        return self.config.current_version() if self.config else None


class AnalyzeSettings(BaseModel):
    """How hard the investigation tries. Defaults match the command line."""

    verify_runs: int | None = Field(None, ge=0, le=200, description="replays of the minimal sequence (default: the server's --verify-runs)")
    max_orders: int = Field(100, ge=1, le=2000, description="most request orders to try when the recorded order does not crash")
    runs_per_test: int = Field(1, ge=1, le=20, description="replays per candidate, for flaky bugs")
    min_hits: int = Field(1, ge=1, le=20, description="failing replays needed to count a candidate as failing")
    strategy: Literal["guided", "nearest", "flips", "random"] = Field("guided", description="which request orders are tried first")
    match: Literal["strict", "flexible", "legacy"] = Field("strict", description="when a crash counts as the recorded one")

    @model_validator(mode="after")
    def _hits(self) -> "AnalyzeSettings":
        if self.min_hits > self.runs_per_test:
            raise ValueError("min_hits cannot be larger than runs_per_test")
        return self


def fingerprint(events: list[Event]) -> str:
    """Identifies a session by everything in it: adding sessions to the file keeps it, any edit changes it."""
    digest = hashlib.sha256()
    for e in events:
        row = [e.seq, e.kind.value, e.name, e.trace_id, e.wall_time, e.mono_ns, e.payload]
        digest.update(json.dumps(row, sort_keys=True).encode())
    return digest.hexdigest()[:16]


def live_event(e: Event, session: int) -> dict[str, Any]:
    """The few fields the live monitor needs."""
    p = e.payload
    out: dict[str, Any] = {"kind": e.kind.value, "session": session, "seq": e.seq, "name": e.name,
                           "trace_id": e.trace_id, "t": e.wall_time}
    if e.kind is EventKind.RESPONSE:
        out.update(status=p.get("status"), duration_ms=p.get("duration_ms"), cancelled=bool(p.get("cancelled")),
                   failed_check=p.get("failed_check"))
    elif e.kind is EventKind.EXCEPTION:
        out.update(type=p.get("type"), message=p.get("message"))
    elif e.kind is EventKind.CUSTOM:
        out.update(payload=p)
    return out


def parse_recording(text: str) -> list[Event]:
    """Check uploaded text line by line; raise ValueError naming the first bad line."""
    events = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            events.append(parse_event(line))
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


def _failure_json(f: Failure) -> dict[str, Any]:
    return {"request_name": f.request_name, "exception_type": f.exception_type, "status": f.status,
            "check": f.check, "label": f.label, "message": f.message, "where": f.where}


def session_summary(events: list[Event]) -> dict[str, Any]:
    requests = requests_from_events(events)
    failure = expected_failure(requests)
    return {
        "events": len(events),
        "requests": len(requests),
        "cancelled": sum(r.cancelled for r in requests),
        "app": recorded_app(events),
        "started_at": events[0].wall_time if events else None,
        "failure": None if failure is None else _failure_json(failure),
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
        index = failing_index(requests, failure)
        failure_info = {"index": index, **_failure_json(failure), "traceback": requests[index].recorded_traceback}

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
                "cancelled": r.cancelled,
                "redacted": r.redacted,
                "problem": r.recorded_exception or (f"check {r.recorded_check[0]}" if r.recorded_check else None),
                "failed_check": r.recorded_check and dict(zip(("name", "message"), r.recorded_check)),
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
            "strategy": o.strategy,
            "found_at": o.found_at,
            "exhausted": o.exhausted,
            "failing": len(o.failing),
            "passing": len(o.passing),
            "distance": best.distance,
            "failing_order": [index_of[o.requests[i].seq] for i in best.order],
            "triggers": [
                {"first": index_of[o.requests[a].seq], "second": index_of[o.requests[b].seq]}
                for a, b in repro.triggers()
            ],
        }
    v = repro.verification
    return {
        "event_count": repro.event_count,
        "request_count": len(repro.original),
        "recorded_order_fails": repro.recorded_order_fails,
        "match": repro.match,
        "crash": repro.crash and _failure_json(repro.crash),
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
    extra_apps: list[TargetApp] | None = None,
    timeout: float | None = DEFAULT_TIMEOUT,
    token: str | None = None,
) -> FastAPI:
    """Build the dashboard. Without any app it only browses recordings.

    Without a ``token`` it answers only to the names of this computer (see :mod:`ghostbug.dashboard.guard`).
    """
    targets = list(extra_apps or [])
    if app_factory is not None:
        targets.append(TargetApp(app_factory, reset, app_target, reset_target))

    # Apps from ghostbug.toml are asked first: they know recordings by the name written inside.
    targets.sort(key=lambda t: t.config is None)

    def target_for(name: str, recorded: dict[str, Any] | None) -> TargetApp | None:
        return next((t for t in targets if t.handles(name, recorded)), None)

    root = Path(recordings_dir)
    api = FastAPI(title="GhostBug dashboard", docs_url="/api/docs", openapi_url="/api/openapi.json")
    api.add_middleware(Guard, token=token)
    root.mkdir(parents=True, exist_ok=True)
    api.state.recordings_dir = root  # plugins write their recordings here
    cache: dict[tuple, dict[str, Any]] = {}
    saved_dir = root / ".ghostbug"
    # Parsed sessions and their summaries, per file version (mtime + size): a file is parsed
    # once, not on every page load. Appending to it (a new session) changes the version.
    parsed: dict[str, tuple[tuple[int, int], list[list[Event]], list[dict[str, Any]], list[int]]] = {}

    def load(path: Path) -> tuple[list[list[Event]], list[dict[str, Any]], list[int]]:
        """The sessions of a file, their summaries, and the line numbers that could not be read."""
        st = path.stat()
        version = (st.st_mtime_ns, st.st_size)
        hit = parsed.get(path.name)
        if hit is None or hit[0] != version:
            events, bad = read_events(path)
            sessions = split_sessions(events)
            summaries = [{"index": i, "fingerprint": fingerprint(x), **session_summary(x)} for i, x in enumerate(sessions)]
            hit = (version, sessions, summaries, bad)
            parsed[path.name] = hit
        return hit[1:]

    def recording(name: str) -> Path:
        # Only files that are directly in the folder: no "../" tricks.
        path = root / name
        if path.suffix != ".jsonl" or path.parent.resolve() != root.resolve() or not path.is_file():
            raise HTTPException(404, f"no recording named {name!r}")
        return path

    def session(name: str, n: int) -> list[Event]:
        sessions = load(recording(name))[0]
        if not 0 <= n < len(sessions):
            raise HTTPException(404, f"{name} has {len(sessions)} session(s), not {n + 1}")
        return sessions[n]

    # ---- saved investigations: <recordings>/.ghostbug/<file>.<n>.json
    def saved_path(name: str, n: int) -> Path:
        return saved_dir / f"{name}.{n}.json"

    def saved(name: str, n: int, mark: str) -> dict[str, Any] | None:
        """The saved investigation, if it was made from exactly this session (``mark`` is its fingerprint)."""
        path = saved_path(name, n)
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if data.get("fingerprint") == mark else None

    def save(name: str, n: int, events: list[Event], record: dict[str, Any]) -> None:
        saved_dir.mkdir(exist_ok=True)
        record = {"fingerprint": fingerprint(events), **record}
        saved_path(name, n).write_text(json.dumps(record), encoding="utf-8")

    @api.get("/api/info")
    def info() -> dict[str, Any]:
        return {
            "recordings_dir": str(root.resolve()),
            "can_analyze": bool(targets),
            "app": app_target,
            "reset": reset_target,
            "apps": [{"pattern": t.pattern, "app": t.target, "name": t.config and t.config.name,
                      "test_environment": t.config and t.config.test_environment} for t in targets],
            "verify_runs": verify_runs,
            "plugins": [r.prefix for r in routers or []],
        }

    @api.get("/api/recordings")
    def list_recordings() -> list[dict[str, Any]]:
        out = []
        for path in sorted(root.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                _, summaries, bad = load(path)
            except Exception as exc:  # one damaged file must not hide all the others
                summaries, bad, problem = [], [], f"this file cannot be read: {exc!r}"
            else:
                problem = None
            rows = []
            for s in summaries:
                done = saved(path.name, s["index"], s["fingerprint"]) if s["failure"] else None
                rows.append({**s, "investigated": None if done is None else {
                    "at": done.get("analyzed_at"),
                    "from": done["result"]["request_count"],
                    "to": len(done["result"]["minimal"]),
                }})
            target = target_for(path.name, summaries[-1]["app"] if summaries else None)
            out.append({"file": path.name, "modified": path.stat().st_mtime, "app": target and target.target,
                        "sessions": rows, "unreadable_lines": len(bad), "error": problem})
        return out

    @api.put("/api/recordings/{name}")
    async def upload(name: str, request: Request) -> dict[str, Any]:
        if not NAME.match(name):
            raise HTTPException(422, "name it like my-recording.jsonl (letters, digits, . _ -)")
        path = root / name
        if path.exists():
            raise HTTPException(409, f"{name} already exists")
        body = bytearray()
        async for piece in request.stream():
            body += piece
            if len(body) > MAX_UPLOAD:  # checked while it arrives, so it cannot fill the memory
                raise HTTPException(413, f"recordings over {MAX_UPLOAD // 1024 ** 2} MB are not accepted")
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
        for old in saved_dir.glob(f"{name}.*.json") if saved_dir.is_dir() else []:
            old.unlink()
        return {"deleted": name}

    @api.get("/api/recordings/{name}/sessions/{n}")
    def get_session(name: str, n: int) -> dict[str, Any]:
        return {"file": name, "index": n, **session_detail(session(name, n))}

    @api.post("/api/recordings/{name}/sessions/{n}/analyze")
    def analyze(name: str, n: int, settings: AnalyzeSettings | None = Body(None)) -> dict[str, Any]:
        events = session(name, n)
        made_by = recorded_app(events)
        target = target_for(name, made_by)
        if target is None:
            known = f" It was made by the app {made_by['name']!r}." if made_by and made_by.get("name") else ""
            raise HTTPException(409, f"no app to replay {name} against.{known} Describe the app in ghostbug.toml, or start "
                                     "the dashboard with --app or --app-for")
        cfg = (settings or AnalyzeSettings()).model_dump()
        if cfg["verify_runs"] is None:
            cfg["verify_runs"] = verify_runs
        salt = cache_salt() if cache_salt else ""
        version = target.version()
        key = (name, n, fingerprint(events), salt, version, tuple(sorted(cfg.items())))
        # An app in its own process is loaded anew each time, so without a version it may have changed.
        if key in cache and (target.config is None or version):
            return cache[key]
        started = time.perf_counter()
        with replay_lock:
            try:
                with target.replayer(timeout, cfg["match"]) as replayer:
                    repro = find_minimal(replayer, events, **{k: v for k, v in cfg.items() if k != "match"})
            except ConfigError as exc:
                raise HTTPException(422, str(exc)) from exc
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            except NotReproducible as exc:
                raise HTTPException(422, f"could not reproduce: {exc}") from exc
            except ReplayError as exc:
                raise HTTPException(422, f"replay stopped: {exc}") from exc
        source = regression_test_source(repro, source=name, **(target.config.for_test() if target.config else {
            "app_target": target.target or "your.module:create_app", "reset_target": target.reset_target}))
        result = analysis_json(repro, requests_from_events(events), source)
        record = {"analyzed_at": time.time(), "seconds": round(time.perf_counter() - started, 3),
                  "settings": cfg, "salt": salt, "app_version": version, "result": result}
        save(name, n, events, record)
        cache[key] = result = {**result, "saved": {k: record[k] for k in SAVED}}
        return result

    @api.get("/api/recordings/{name}/sessions/{n}/analysis")
    def get_analysis(name: str, n: int) -> dict[str, Any]:
        events = session(name, n)
        done = saved(name, n, fingerprint(events))
        if done is None:
            raise HTTPException(404, "this session has not been investigated yet")
        target = target_for(name, recorded_app(events))
        now = target.version() if target else None
        return {**done["result"], "saved": {k: done.get(k) for k in SAVED},
                "app_changed_to": now if done.get("app_version") and now and now != done["app_version"] else None}

    @api.get("/api/recordings/{name}/sessions/{n}/report")
    def get_report(name: str, n: int, fmt: str = "html") -> Response:
        events = session(name, n)
        done = saved(name, n, fingerprint(events))
        if done is None:
            raise HTTPException(404, "investigate this session first, then download its report")
        detail = session_detail(events)
        stem = f"ghostbug-{Path(name).stem}-session{n + 1}"
        if fmt == "md":
            return Response(report_markdown(name, n, detail, done), media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{stem}.md"'})
        if fmt == "html":
            return Response(report_html(name, n, detail, done), media_type="text/html; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{stem}.html"'})
        raise HTTPException(422, "fmt must be md or html")

    @api.get("/api/live/{name}")
    async def live(name: str, request: Request, max_seconds: float = Query(600, gt=0, le=3600)) -> StreamingResponse:
        """Stream new events of a recording as they are written (server-sent events).

        The file may not exist yet: the stream waits for it. A new session (sequence numbers
        restarting) is reported with its index, so the page can link straight to it.
        """
        if not NAME.match(name):
            raise HTTPException(404, f"no recording named {name!r}")
        path = root / name

        async def stream():
            pos = path.stat().st_size if path.exists() else 0
            before = load(path)[0] if path.exists() and pos else []
            current = len(before) - 1
            named = {s[0].session: i for i, s in enumerate(before) if s[0].session}  # several may be running
            last_seq: int | None = None
            buf = b""
            deadline = time.monotonic() + max_seconds
            yield f"event: hello\ndata: {json.dumps({'file': name, 'sessions': current + 1})}\n\n"
            quiet = 0
            while time.monotonic() < deadline and not await request.is_disconnected():
                size = path.stat().st_size if path.exists() else 0
                if size < pos:  # replaced or deleted: start over
                    pos, buf, last_seq, current, named = 0, b"", None, -1, {}
                if size > pos:
                    with open(path, "rb") as f:
                        f.seek(pos)
                        chunk = f.read(size - pos)
                    pos += len(chunk)
                    *lines, buf = (buf + chunk).split(b"\n")
                    out = []
                    for line in lines:
                        if not line.strip():
                            continue
                        try:
                            e = parse_event(line)
                        except ValueError:
                            continue
                        index = current
                        if e.session:
                            new = e.session not in named
                            index = named.setdefault(e.session, current + 1)
                        else:  # recorded before events named their session
                            new = e.seq == 1 if last_seq is None else e.seq <= last_seq
                            index += new
                            last_seq = e.seq
                        if new:
                            current += 1
                            out.append(f"event: session\ndata: {json.dumps({'session': current})}\n\n")
                        out.append(f"data: {json.dumps(live_event(e, index))}\n\n")
                    if out:
                        yield "".join(out)
                    quiet = 0
                else:
                    quiet += 1
                    if quiet % 50 == 0:
                        yield ": still here\n\n"
                await asyncio.sleep(0.2)

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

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
