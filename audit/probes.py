"""Evidence for PROJECT_AUDIT.md: one small experiment per finding.

The audit quotes the output for commit 44d23bb. Findings fixed since then now print the new
behaviour; IMPLEMENTATION_ROADMAP.md says which. Their tests are in tests/test_repairs.py.

    .venv\\Scripts\\python audit\\probes.py            # all probes
    .venv\\Scripts\\python audit\\probes.py P03 P10    # some of them

Nothing here changes GhostBug. Each probe builds a tiny app, runs the real engine on it and prints
what happened. Files are written only to a temporary folder. As the roadmap phases fix a finding,
its probe should turn into a normal test.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import time
import tracemalloc
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.testclient import TestClient

from ghostbug import Recorder, checkpoint, load_events, record_event, split_sessions
from ghostbug.events import EventKind
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.ordering import concurrent_pairs, happens_before, nearest_orders, search_orders
from ghostbug.testing import regression_test_source
from ghostbug.replay import Failure, RecordedRequest, Replayer, expected_failure, requests_from_events

PROBES = {}


def probe(code, title):
    def add(fn):
        PROBES[code] = (title, fn)
        return fn
    return add


def record(app_factory, calls, lifespan=False):
    """Send calls [(method, path, kwargs)] to a recorded app; return the events."""
    rec = Recorder()
    client = TestClient(app_factory(rec), raise_server_exceptions=False)
    if lifespan:
        with client:
            for method, path, kw in calls:
                client.request(method, path, **kw)
    else:
        for method, path, kw in calls:
            client.request(method, path, **kw)
    return rec.events()


def outcome(source):
    """Run a generated test with pytest."""
    import contextlib
    import io
    import pytest
    with tempfile.TemporaryDirectory() as d, contextlib.redirect_stdout(io.StringIO()) as out:
        Path(d, "test_generated.py").write_text(source, encoding="utf-8")
        code = pytest.main([d, "-q", "--import-mode=importlib", "-p", "no:cacheprovider", "-p", "no:warnings"])
    reason = next((x[2:].strip() for x in out.getvalue().splitlines() if x.startswith("E ")), "")
    return "PASSES" if code == 0 else f"FAILS ({reason.removeprefix('AssertionError: ')[:110]})"


def minimal_or_error(app, events, **kw):
    try:
        r = find_minimal(Replayer(app), events, verify_runs=0, **kw)
        return [x.name for x in r.minimal]
    except Exception as exc:
        return f"{type(exc).__name__}: {exc}"


# ------------------------------------------------------------------ failure identity

def two_bugs_app(recorder=None):
    """One endpoint, one exception type, two unrelated bugs."""
    app, seen = FastAPI(), set()
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/mark/{what}")
    def mark(what: str):
        seen.add(what)

    @app.post("/pay")
    def pay():
        if {"a", "b"} <= seen:
            raise ValueError("currency mismatch: EUR vs INR")
        if "c" in seen:
            raise ValueError("card number is empty")
    return app


@probe("P01", "Two different bugs with the same endpoint and exception type")
def p01():
    events = record(two_bugs_app, [("POST", f"/mark/{x}", {}) for x in "cab"] + [("POST", "/pay", {})])
    recorded = next(e for e in events if e.kind is EventKind.EXCEPTION).payload["message"]
    r = find_minimal(Replayer(two_bugs_app), events, verify_runs=5)
    got = Replayer(two_bugs_app).replay(r.minimal, r.expected).steps[-1].exception_message
    print("  recorded crash :", recorded)
    print("  minimal        :", [x.name for x in r.minimal])
    print("  minimal crashes:", got)
    print("  verification   :", r.verification, "| same bug:", got == recorded)


BROKEN = {"mode": "bug"}


def breakable_app(recorder=None):
    app, items = FastAPI(), []
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/add")
    def add():
        if BROKEN["mode"] == "add is broken":
            raise RuntimeError("database is down")
        items.append(1)

    if BROKEN["mode"] != "endpoint deleted":
        @app.post("/total")
        def total():
            if BROKEN["mode"] == "different crash":
                raise RuntimeError("unrelated")
            assert not items or BROKEN["mode"] == "fixed", "bug"
    return app


@probe("P02", "Generated test when the app is broken for another reason")
def p02():
    events = record(breakable_app, [("POST", "/add", {}), ("POST", "/total", {})])
    repro = find_minimal(Replayer(breakable_app), events, verify_runs=0)
    sys.modules["audit_probe_app"] = sys.modules[__name__]
    test = regression_test_source(repro, "audit_probe_app:breakable_app")
    for mode in ("bug", "fixed", "add is broken", "different crash", "endpoint deleted"):
        BROKEN["mode"] = mode
        print(f"  {mode:17}: test {outcome(test)}")
    BROKEN["mode"] = "bug"


# ------------------------------------------------------------------ what replay can rebuild

def auth_app(recorder=None):
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.get("/report")
    def report(authorization: str = Header(""), x_tenant: str = Header("")):
        if authorization != "Bearer synthetic-token":
            raise HTTPException(401)
        raise KeyError("month")

    @app.get("/tenant")
    def tenant(x_tenant: str = Header("")):
        if not x_tenant:
            raise HTTPException(400)
        raise KeyError("tenant")
    return app


@probe("P03", "Apps that need a login or a custom header")
def p03():
    sys.modules["audit_probe_app"] = sys.modules[__name__]
    ev = record(auth_app, [("GET", "/report", {"headers": {"Authorization": "Bearer synthetic-token"}})])
    print("  login required, recorded 500 ->", minimal_or_error(auth_app, ev))
    ev = record(auth_app, [("GET", "/tenant", {"headers": {"X-Tenant": "acme"}})])
    r = find_minimal(Replayer(auth_app), ev, verify_runs=0)
    test = regression_test_source(r, "audit_probe_app:auth_app")
    print("  custom header: replay reproduces:", [x.name for x in r.minimal],
          "| generated test on the still-buggy app", outcome(test))


def lifespan_app(recorder=None):
    @asynccontextmanager
    async def lifespan(app):
        app.state.db = {"ready": True}
        yield
    app = FastAPI(lifespan=lifespan)
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.get("/crash")
    def crash(request: Request):
        assert request.app.state.db["ready"]
        raise KeyError("real bug")
    return app


@probe("P04", "Apps that open their database at startup (lifespan)")
def p04():
    ev = record(lifespan_app, [("GET", "/crash", {})], lifespan=True)
    step = Replayer(lifespan_app).replay_events(ev, stop_on_failure=False).steps[-1]
    print("  recorded:", [e.payload["type"] for e in ev if e.kind is EventKind.EXCEPTION])
    print("  replayed:", step.exception_type, "-", step.exception_message)
    print("  result  :", minimal_or_error(lifespan_app, ev))


def uuid_app(recorder=None):
    app, orders = FastAPI(), {}
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/orders")
    def create():
        oid = uuid.uuid4().hex
        orders[oid] = None
        return {"id": oid}

    @app.get("/orders/{oid}")
    def get(oid: str):
        if oid not in orders:
            raise HTTPException(404)
        return orders[oid]["total"]
    return app


def serial_app(recorder=None):
    app, orders = FastAPI(), {}
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/orders")
    def create():
        orders[len(orders) + 1] = None
        return {"id": len(orders)}

    @app.get("/orders/{oid}")
    def get(oid: int):
        if oid not in orders:
            raise HTTPException(404)
        return orders[oid]["total"]
    return app


@probe("P05", "Ids made by the server and used in later requests")
def p05():
    rec = Recorder()
    c = TestClient(uuid_app(rec), raise_server_exceptions=False)
    c.get("/orders/" + c.post("/orders").json()["id"])
    print("  random ids (uuid):", minimal_or_error(uuid_app, rec.events()))
    ev = record(serial_app, [("POST", "/orders", {})] * 8 + [("GET", "/orders/8", {})])
    print("  counting ids     :", len(minimal_or_error(serial_app, ev)), "requests kept; 2 (create one, read it) would do")


def body_app(recorder=None):
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/import")
    async def imp(request: Request):
        data = await request.json()
        return 1 / (len(data["x"]) - 70_000)
    return app


@probe("P06", "Request bodies over the 64 KB limit")
def p06():
    ev = record(body_app, [("POST", "/import", {"json": {"x": "a" * 70_000}})])
    print("  flag in the recording:", requests_from_events(ev)[0].body_truncated)
    print("  result:", minimal_or_error(body_app, ev))


@probe("P07", "Repeated headers")
def p07():
    app = GhostBugMiddleware(lambda *a: asyncio.sleep(0), rec := Recorder())
    scope = {"type": "http", "method": "GET", "path": "/", "headers": [(b"x-role", b"admin"), (b"x-role", b"guest")]}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    asyncio.run(app(scope, receive, None))
    print("  sent x-role: admin, x-role: guest -> recorded", rec.events()[0].payload["headers"])


# ------------------------------------------------------------------ concurrency

def counter_app(recorder=None):
    """Lost update: both requests read, both wait, both write. No serial order can do this."""
    app, state = FastAPI(), {"stock": 2, "sold": 0}
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/buy")
    async def buy():
        left = state["stock"]
        await checkpoint("stock read")  # does nothing except in ghostbug.interleave
        await asyncio.sleep(0.05)
        state["stock"], state["sold"] = left - 1, state["sold"] + 1

    @app.get("/audit")
    async def audit():
        assert state["stock"] + state["sold"] == 2, f"stock is {state['stock']}, {state['sold']} were sold"
    return app


async def _race(app, paths, then):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://t") as c:
        await asyncio.gather(*(c.post(p) for p in paths))
        await c.get(then)


@probe("P08", "A race inside the handlers (lost update)")
def p08():
    rec = Recorder()
    asyncio.run(_race(counter_app(rec), ["/buy", "/buy"], "/audit"))
    print("  recorded:", next(e.payload["message"] for e in rec.events() if e.kind is EventKind.EXCEPTION))
    print("  result  :", minimal_or_error(counter_app, rec.events()))
    from ghostbug.interleave import search_interleavings
    reqs = requests_from_events(rec.events())
    print("  with a checkpoint between read and write:")
    print("   ", search_interleavings(Replayer(counter_app), reqs, expected_failure(reqs)).summary().replace("\n", "\n    "))


@probe("P09", "How many orders nearest-first visits as concurrency grows")
def p09():
    print("  n overlapping requests; the crash needs the last one to run before the first")
    print("    n   swaps   order found at   peak memory   within the default budget of 100?")
    for n in range(2, 10):
        tracemalloc.start()
        for k, order in enumerate(nearest_orders([set() for _ in range(n)]), 1):
            if order.index(n - 1) < order.index(0):
                break
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        print(f"  {n:3} {n - 1:7} {k:16,} {peak / 1024:10,.0f} KB   {'yes' if k <= 100 else 'NO'}")
    print("  independent overlapping pairs, only the last pair matters (1 swap away):")
    for pairs in (5, 50, 99, 100, 150):
        n = 2 * pairs
        preds = [set(range(2 * (i // 2))) for i in range(n)]
        for k, order in enumerate(nearest_orders(preds), 1):
            if order.index(n - 1) < order.index(n - 2):
                break
        print(f"    {pairs:3} pairs: found at order {k} {'' if k <= 100 else '-> over the default budget'}")


@probe("P10", "'Orders tried' is not 'orders needed'")
def p10():
    trig = {"n": 0}

    def app_factory():
        app, log = FastAPI(), []

        @app.post("/r/{i}")
        def r(i: int):
            trig["n"] += 1
            log.append(i)

        @app.get("/end")
        def end():
            assert not (1 in log and 0 in log and log.index(1) < log.index(0)), "bug"
        return app
    reqs = [RecordedRequest(i, str(i), "POST", f"/r/{i}", "", {}, b"", start_ns=i, end_ns=1000) for i in range(6)]
    reqs.append(RecordedRequest(9, "9", "GET", "/end", "", {}, b"", recorded_status=500,
                                recorded_exception="AssertionError", start_ns=2000, end_ns=2001))
    rep = search_orders(Replayer(app_factory), reqs, expected_failure(reqs))
    print(f"  orders tried: {len(rep.trials)}; reported as found at order: {getattr(rep, 'found_at', 'not reported')}")


# ------------------------------------------------------------------ recorder

@probe("P11", "The documented set-up: the factory makes its own file Recorder")
def p11():
    with tempfile.TemporaryDirectory() as d:
        path, open_recs = Path(d) / "run.jsonl", []

        def create_app():  # exactly the README example
            app = FastAPI()
            rec = Recorder(path)
            open_recs.append(rec)
            app.add_middleware(GhostBugMiddleware, recorder=rec)

            @app.get("/crash")
            def crash():
                raise KeyError("x")
            return app
        TestClient(create_app(), raise_server_exceptions=False).get("/crash")
        before = len(split_sessions(load_events(path)))
        find_minimal(Replayer(create_app), split_sessions(load_events(path))[0], verify_runs=20)
        after = len(split_sessions(load_events(path)))
        print(f"  sessions in the recording before one investigation: {before}, after: {after}")
        for r in open_recs:
            r.close()


@probe("P12", "Two server processes writing one recording (uvicorn --workers 2)")
def p12():
    with tempfile.TemporaryDirectory() as d:
        a, b = Recorder(Path(d) / "w.jsonl"), Recorder(Path(d) / "w.jsonl")
        for i in range(10):
            (a if i % 2 else b).record("custom", str(i))
        a.close(), b.close()
        print("  two recorders, 10 events -> read back as", len(split_sessions(load_events(Path(d) / "w.jsonl"))), "sessions (2 expected)")


@probe("P13", "An unfinished last line (power cut) or one bad file")
def p13():
    from ghostbug.dashboard.server import create_dashboard_app
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "run.jsonl"
        with Recorder(p) as r:
            r.record("custom", "fine")
        p.write_text(p.read_text() + '{"seq": 2, "kind": "cus')
        try:
            load_events(p)
            print("  load_events: ok, good events kept")
        except Exception as exc:
            print("  load_events:", type(exc).__name__, "(the good events are lost too)")
        c = TestClient(create_dashboard_app(d), raise_server_exceptions=False)
        print("  GET /api/recordings (the whole Sessions page):", c.get("/api/recordings").status_code)


@probe("P14", "record_event with data that is not JSON-friendly")
def p14():
    app = FastAPI()
    with tempfile.TemporaryDirectory() as d:
        rec = Recorder(Path(d) / "x.jsonl")
        app.add_middleware(GhostBugMiddleware, recorder=rec)

        @app.get("/ok")
        def ok():
            record_event("stock", by_shelf={("A", 1): 5})
            return "ok"
        r = TestClient(app, raise_server_exceptions=False).get("/ok")
        rec.close()
    print("  a healthy endpoint answers", r.status_code, "(it should be 200)")


@probe("P15", "A cancelled request (client gone, or a timeout)")
def p15():
    async def slow(scope, receive, send):
        await asyncio.sleep(5)

    async def go():
        rec = Recorder()
        app = GhostBugMiddleware(slow, rec)

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        t = asyncio.create_task(app({"type": "http", "method": "GET", "path": "/slow", "headers": []}, receive, None))
        await asyncio.sleep(0.02)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        return rec.events()
    print("  treated as:", expected_failure(requests_from_events(asyncio.run(go()))))


@probe("P16", "Cost of recording")
def p16():
    def build(rec=None):
        app = FastAPI()

        @app.get("/")
        async def home():
            return {"ok": True}
        if rec:
            app.add_middleware(GhostBugMiddleware, recorder=rec)
        return app

    async def drive(app, n=1500):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            t = time.perf_counter()
            for _ in range(n):
                await c.get("/")
            return (time.perf_counter() - t) / n * 1e6
    with tempfile.TemporaryDirectory() as d:
        rec = Recorder(Path(d) / "c.jsonl")
        off, on = [], []
        asyncio.run(drive(build(), 300))
        for _ in range(5):
            off.append(asyncio.run(drive(build())))
            on.append(asyncio.run(drive(build(rec))))
        size = (Path(d) / "c.jsonl").stat().st_size / (5 * 1500)
        rec.close()
    off, on = sorted(off)[2], sorted(on)[2]
    print(f"  in-process, median of 5: {off:.0f} us/request without, {on:.0f} us with (+{on - off:.0f} us); {size:.0f} bytes per request on disk")


# ------------------------------------------------------------------ privacy

@probe("P17", "Secrets outside the five redacted headers")
def p17():
    def app_factory(rec):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=rec)

        @app.post("/login")
        async def login(request: Request):
            body = await request.json()
            raise ValueError(f"cannot log in with {body['password']}")
        return app
    ev = record(app_factory, [("POST", "/login?api_key=QUERY-SECRET", {"json": {"password": "BODY-SECRET"},
                "headers": {"X-Auth-Token": "HEADER-SECRET", "Authorization": "Bearer REDACT-ME"}})])
    text = json.dumps([e.to_dict() for e in ev])
    for s in ("REDACT-ME", "HEADER-SECRET", "QUERY-SECRET", "BODY-SECRET"):
        print(f"  {s:14} in the recording: {text.count(s)} time(s)")


# ------------------------------------------------------------------ dashboard

@probe("P18", "Is a saved answer ever out of date?")
def p18():
    from examples import lab, shop_app
    from ghostbug.dashboard.server import create_dashboard_app
    with tempfile.TemporaryDirectory() as d:
        c = TestClient(create_dashboard_app(d, shop_app.replay_app, shop_app.carts.clear, verify_runs=3,
                                            routers=[lab.router], cache_salt=lab.cache_salt), base_url="http://127.0.0.1")
        p = next(x for x in lab.PRESETS if x["id"] == "coupon-simple")
        run = c.post("/api/lab/run", json={"steps": p["steps"], "noise": 5, "slow_inventory": False}).json()
        base = f"/api/recordings/lab.jsonl/sessions/{run['session']}"
        c.post(f"{base}/analyze")
        c.put("/api/lab/bugs", json={"coupon": False})
        print("  bug fixed, analysis run again     :", c.post(f"{base}/analyze").status_code, "(422 = no longer reproducible)")
        g = c.get(f"{base}/analysis")
        print("  bug fixed, saved answer still shown:", g.status_code, g.json().get("verification"))
        c.put("/api/lab/bugs", json={"coupon": True})
        f = Path(d) / "lab.jsonl"
        f.write_text(f.read_text(encoding="utf-8").replace("SAVE50", "BOGUS"), encoding="utf-8")
        print("  recording edited in the middle, saved answer still shown:", c.get(f"{base}/analysis").status_code)


@probe("P19", "Time and memory for long recordings")
def p19():
    for n in (500, 1000, 2000, 4000):
        reqs = [RecordedRequest(i, str(i), "GET", "/", "", {}, b"", start_ns=2 * i, end_ns=2 * i + 1) for i in range(n)]
        t = time.perf_counter()
        concurrent_pairs(happens_before(reqs))
        dt = time.perf_counter() - t
        tracemalloc.start()
        happens_before(reqs)
        mb = tracemalloc.get_traced_memory()[1] / 1e6
        tracemalloc.stop()
        print(f"  {n:5} requests, no overlap at all: {dt:6.2f} s, {mb:7.0f} MB (done every time a session page is opened)")


@probe("P20", "Flaky-bug settings: search and shrink disagree")
def p20():
    calls = {"n": 0}

    def flaky(recorder=None):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.get("/a")
        def a():
            calls["n"] += 1
            if calls["n"] == 1 or calls["n"] % 4 == 0:  # crashes in 1 of 4 replays
                raise KeyError("x")
        return app
    ev = record(flaky, [("GET", "/a", {})])
    print("  4 replays per candidate, 2 crashes needed, bug crashes 1 in 4:")
    print("  ", minimal_or_error(flaky, ev, runs_per_test=4, min_hits=2))


@probe("P21", "HTML report with a hostile request body")
def p21():
    from ghostbug.dashboard.report import report_html
    from ghostbug.dashboard.server import analysis_json, session_detail

    def app_factory(recorder=None):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.post("/c")
        def crash():
            raise KeyError("<img src=x onerror=alert(1)>")
        return app
    ev = record(app_factory, [("POST", "/c", {"content": "`<script>alert(1)</script>"})])
    r = find_minimal(Replayer(app_factory), ev, verify_runs=1)
    saved = {"result": analysis_json(r, requests_from_events(ev), "x"), "analyzed_at": 0, "seconds": 0, "settings": {}}
    page = report_html("x.jsonl", 0, session_detail(ev), saved)
    print("  raw <script> in the page:", "<script>alert" in page, "| raw <img onerror>:", "<img src=x" in page)


@probe("P22", "Does GhostBug notice a wrong answer that is not a crash?")
def p22():
    def not_negative(answer):
        return "negative total" if answer.json()["total"] < 0 else None

    for checks in ([], [not_negative]):
        def app_factory(recorder=None):
            app = FastAPI()
            app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), checks=checks)

            @app.get("/total")
            def total():
                return {"total": -250}
            return app
        ev = record(app_factory, [("GET", "/total", {})])
        print(f"  200 with total -250, {len(checks)} check(s):", minimal_or_error(app_factory, ev),
              "| response body recorded:", any("body" in e.payload for e in ev if e.kind is EventKind.RESPONSE))


@probe("P23", "How hard is the benchmark's ordering problem?")
def p23():
    from examples import lab
    with tempfile.TemporaryDirectory() as d:
        for case in lab.BENCHMARK:
            p = next(x for x in lab.PRESETS if x["id"] == case["preset"])
            run = lab.run_scenario(lab.Scenario(**{k: p[k] for k in ("app", "name", "steps", "seed", "slow_inventory")}, noise=case["noise"]), Path(d))
            reqs = requests_from_events(split_sessions(load_events(Path(d) / run["file"]))[run["session"]])
            print(f"  {case['preset']:18} noise {case['noise']:3}: {len(reqs):3} requests, {len(concurrent_pairs(happens_before(reqs)))} overlapping pair(s)")


@probe("P24", "Does the dashboard check who is asking?")
def p24():
    from examples import lab, shop_app
    from ghostbug.dashboard.server import create_dashboard_app
    with tempfile.TemporaryDirectory() as d:
        c = TestClient(create_dashboard_app(d, shop_app.replay_app, shop_app.carts.clear, verify_runs=2, routers=[lab.router]),
                       base_url="http://evil.example")
        c.post("/api/lab/run", json={"steps": lab.PRESETS[0]["steps"], "noise": 0, "slow_inventory": False})
        base = "/api/recordings/lab.jsonl"
        print("  Host: evil.example, read a recording :", c.get(f"{base}/sessions/0").status_code)
        print("  Origin: evil.example, start analysis :", c.post(f"{base}/sessions/0/analyze", headers={"Origin": "http://evil.example"}).status_code)
        print("  Host: evil.example, delete recording :", c.delete(base).status_code)


if __name__ == "__main__":
    os.chdir(ROOT)
    for code in sys.argv[1:] or PROBES:
        title, fn = PROBES[code]
        print(f"\n{code}  {title}")
        try:
            fn()
        except Exception as exc:
            print("  PROBE ERROR", type(exc).__name__, exc)
