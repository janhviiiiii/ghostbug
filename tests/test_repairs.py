"""GhostBug must not break the app it watches, damage recordings, or give up on a damaged one.

Each test pins down one finding of PROJECT_AUDIT.md (the code in brackets).
"""

import asyncio
import json
import logging
import socket
import sys
import threading
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from examples import shop_app
from ghostbug import Recorder, load_events, read_events, record_event, replay, split_sessions
from ghostbug.cli import main
from ghostbug.dashboard.server import create_dashboard_app, fingerprint
from ghostbug.events import EventKind
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.ordering import search_orders
from ghostbug.recorder import get_recorder, set_recorder
from ghostbug.replay import (
    IncompleteRecording,
    RecordedRequest,
    Replayer,
    ReplayTimeout,
    expected_failure,
    requests_from_events,
)


def watched(recorder, **kwargs):
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=recorder, **kwargs)
    return app


def client(app):
    return TestClient(app, raise_server_exceptions=False)


# ---------------------------------------------------------------- recording never breaks the app (B7)


class Unprintable:
    def __str__(self):
        raise RuntimeError("no text for you")


@pytest.mark.parametrize("data", [{("A", 1): 5}, Unprintable(), [Unprintable()]])
def test_odd_event_data_does_not_break_the_request(tmp_path, caplog, data):
    rec = Recorder(tmp_path / "x.jsonl")
    app = watched(rec)

    @app.get("/ok")
    def ok():
        record_event("stock", shelf=data)
        record_event("stock", shelf=data)
        return "ok"

    with caplog.at_level(logging.WARNING, "ghostbug"):
        assert client(app).get("/ok").status_code == 200
    rec.close()
    assert rec.lost == 2
    assert len(caplog.records) == 1  # says it once, then only counts
    events = load_events(tmp_path / "x.jsonl")
    assert [e.kind.value for e in events] == ["request", "custom", "custom", "response"]
    assert "not_recorded" in events[1].payload


def test_event_data_may_use_the_word_name():
    rec = Recorder()
    set_recorder(rec)
    try:
        assert record_event("user.created", name="asha").payload == {"name": "asha"}
    finally:
        set_recorder(None)


def test_full_disk_does_not_break_the_request(tmp_path):
    rec = Recorder(tmp_path / "x.jsonl")
    app = watched(rec)

    @app.get("/ok")
    def ok():
        return "ok"

    real = rec._file

    class Full:
        def write(self, text):
            real.write(text[: len(text) // 2])  # half a line gets out
            raise OSError(28, "No space left on device")

    c = client(app)
    rec._file = Full()
    assert c.get("/ok").status_code == 200
    rec._file = real  # space is back
    assert c.get("/ok").status_code == 200
    rec.close()
    assert rec.lost == 2
    events, bad = read_events(tmp_path / "x.jsonl")
    # both events of the second request survive; the half lines do not swallow them
    assert [e.kind.value for e in events] == ["request", "response"] and bad


def test_exception_without_readable_message_is_still_the_apps_error():
    class Odd(Exception):
        def __str__(self):
            raise RuntimeError("no text")

    rec = Recorder()
    app = watched(rec)

    @app.get("/x")
    def x():
        raise Odd

    with pytest.raises(Odd):
        TestClient(app).get("/x")
    assert next(e for e in rec.events() if e.kind is EventKind.EXCEPTION).payload["type"] == "Odd"


def test_two_recorded_apps_do_not_mix_their_events():
    recs = [Recorder(), Recorder()]
    apps = []
    for rec in recs:
        app = watched(rec)

        @app.get("/")
        def home():
            record_event("seen")
        apps.append(client(app))
    for c in (*apps, apps[0]):
        c.get("/")
    assert [sum(e.name == "seen" for e in r.events()) for r in recs] == [2, 1]


# ---------------------------------------------------------------- replay leaves recordings alone (B1)


@pytest.mark.parametrize("where", ["in the factory", "at import"])
def test_investigating_does_not_write_to_the_recording(tmp_path, where):
    path = tmp_path / "run.jsonl"
    shared = Recorder(path)

    def create_app():  # the set-up shown in the README
        app = watched(Recorder(path) if where == "in the factory" else shared)

        @app.get("/crash")
        def crash():
            record_event("about.to.crash")
            raise KeyError("x")
        return app

    client(create_app()).get("/crash")
    before = path.read_bytes()
    assert before
    find_minimal(Replayer(create_app), load_events(path), verify_runs=5)
    assert path.read_bytes() == before


def test_replay_gives_the_live_recorder_back():
    live = Recorder()
    set_recorder(live)
    try:
        Replayer(shop_app.replay_app).replay([RecordedRequest(1, "a", "POST", "/reset", "", {}, b"")])
        assert get_recorder() is live
    finally:
        set_recorder(None)


# ---------------------------------------------------------------- damaged recordings (B6)


def cut_off(path):
    """A recording whose last line was cut by a power failure."""
    rec = Recorder(path)
    client(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    rec.close()
    with open(path, "ab") as f:
        f.write(b'{"seq": 4, "kind": "requ')


def test_half_a_last_line_costs_only_that_line(tmp_path):
    path = tmp_path / "run.jsonl"
    cut_off(path)
    events, bad = read_events(path)
    assert (len(events), bad) == (3, [4])
    assert len(load_events(path)) == 3


def test_next_run_does_not_continue_the_half_line(tmp_path):
    path = tmp_path / "run.jsonl"
    cut_off(path)
    rec = Recorder(path)
    client(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    rec.close()
    assert [len(s) for s in split_sessions(load_events(path))] == [3, 3]


@pytest.mark.parametrize("line", [
    b"[]", b"5", b"\xff\xfe", b'{"seq": 1}',
    b'{"seq": 1, "kind": "request", "name": "x", "trace_id": "t", "wall_time": 1, "mono_ns": 1, "payload": {}}',
    b'{"seq": "1", "kind": "custom", "name": "x", "trace_id": "t", "wall_time": 1, "mono_ns": 1, "payload": {}}',
])
def test_lines_that_are_not_events_are_skipped(tmp_path, line):
    path = tmp_path / "run.jsonl"
    path.write_bytes(line + b"\n")
    assert read_events(path) == ([], [1])


def test_sessions_page_survives_bad_files(tmp_path):
    cut_off(tmp_path / "cut.jsonl")
    (tmp_path / "junk.jsonl").write_bytes(b"\x00\xff not a recording\n")
    # readable lines, but the request cannot be rebuilt from them
    row = {"seq": 1, "kind": "request", "name": "x", "trace_id": "t", "wall_time": 1, "mono_ns": 1,
           "payload": {"method": "GET", "path": "/", "body": 5}}
    (tmp_path / "odd.jsonl").write_text(json.dumps(row) + "\n")
    res = client(create_dashboard_app(tmp_path)).get("/api/recordings")
    assert res.status_code == 200
    files = {f["file"]: f for f in res.json()}
    assert files["cut.jsonl"]["unreadable_lines"] == 1 and len(files["cut.jsonl"]["sessions"]) == 1
    assert files["junk.jsonl"]["sessions"] == [] and files["junk.jsonl"]["unreadable_lines"] == 1
    assert "cannot be read" in files["odd.jsonl"]["error"]


def test_command_line_mentions_skipped_lines(tmp_path, capsys):
    cut_off(tmp_path / "run.jsonl")
    assert main(["replay", str(tmp_path / "run.jsonl"), "--app", "examples.shop_app:replay_app"]) == 0
    assert "skipped 1 unreadable line(s), first at line 4" in capsys.readouterr().out


# ---------------------------------------------------------------- cancelled requests (A5)


def test_cancelled_request_is_not_a_crash(tmp_path):
    rec = Recorder(tmp_path / "run.jsonl")

    async def slow(scope, receive, send):
        await asyncio.sleep(5)

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def go():
        scope = {"type": "http", "method": "GET", "path": "/slow", "headers": []}
        task = asyncio.create_task(GhostBugMiddleware(slow, rec)(scope, receive, None))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    rec.close()
    (request,) = requests_from_events(rec.events())
    assert request.cancelled and request.recorded_status is None and request.end_ns
    assert expected_failure([request]) is None
    c = client(create_dashboard_app(tmp_path))
    assert c.get("/api/recordings").json()[0]["sessions"][0]["cancelled"] == 1
    assert c.get("/api/recordings/run.jsonl/sessions/0").json()["request_list"][0]["cancelled"] is True


# ---------------------------------------------------------------- saved answers (A4)


def test_any_edit_changes_the_fingerprint(tmp_path):
    path = tmp_path / "run.jsonl"
    rec = Recorder(path)
    for item in ("pen", "bag", "pen"):
        rec.record("custom", "cart.add", {"item": item})
    rec.close()
    before = fingerprint(load_events(path))
    assert fingerprint(load_events(path)) == before
    path.write_text(path.read_text().replace("bag", "box"))  # the middle event
    assert fingerprint(load_events(path)) != before


# ---------------------------------------------------------------- honest search numbers (A6, A7)


def overlapping(n):
    """n overlapping requests /r/0, /r/1, …, then /end, which crashed."""
    reqs = [RecordedRequest(i, str(i), "POST", f"/r/{i}", "", {}, b"", start_ns=i, end_ns=1000) for i in range(n)]
    return [*reqs, RecordedRequest(n, "end", "GET", "/end", "", {}, b"", recorded_status=500,
                                   recorded_exception="AssertionError", start_ns=2000, end_ns=2001)]


def crashes_if(bad):
    """A factory for an app whose /end crashes when ``bad(order of the requests)`` is true."""
    def factory():
        app, log = FastAPI(), []

        @app.post("/r/{i}")
        def r(i: int):
            log.append(i)

        @app.get("/end")
        def end():
            assert not bad(log), "bug"
        return app
    return factory


def test_report_says_when_the_crash_was_found():
    reqs = overlapping(4)
    app = crashes_if(lambda log: log.index(1) < log.index(0))
    report = search_orders(Replayer(app), reqs, expected_failure(reqs))
    assert report.found_at == 2 and len(report.trials) == 24  # the search goes on, to name the trigger
    assert report.triggers() == [(1, 0)]
    assert "first failing order: number 2" in report.summary()


def test_found_at_is_none_when_nothing_failed():
    reqs = overlapping(2)
    report = search_orders(Replayer(crashes_if(lambda log: False)), reqs, expected_failure(reqs))
    assert report.found_at is None


def flaky(pattern):
    """A factory for an app whose /end crashes on the runs where ``pattern`` says so, repeating."""
    runs = {"n": 0}

    def factory():
        app = FastAPI()

        @app.get("/end")
        def end():
            runs["n"] += 1
            assert not pattern[(runs["n"] - 1) % len(pattern)], "bug"
        return app
    return factory


def test_search_needs_as_many_crashes_as_shrinking():
    reqs = overlapping(0)
    once_in_four = [True, False, False, False]
    report = search_orders(Replayer(flaky(once_in_four)), reqs, expected_failure(reqs), runs_per_order=4, min_hits=2)
    assert report.trials[0].reproduced == 1 and not report.failing
    assert search_orders(Replayer(flaky(once_in_four)), reqs, expected_failure(reqs), runs_per_order=4).failing


def test_flaky_crash_is_explained():
    rec = Recorder()
    app = watched(rec)

    @app.get("/end")
    def end():
        raise AssertionError("bug")

    client(app).get("/end")
    with pytest.raises(NotReproducible, match="flaky. Use more replays per candidate"):
        find_minimal(Replayer(flaky([True, False, False]), match="legacy"), rec.events())


# ---------------------------------------------------------------- replays that cannot work (B8, B11)


def test_cut_body_is_refused(tmp_path, capsys):
    path = tmp_path / "run.jsonl"
    rec = Recorder(path)
    app = watched(rec, max_body_bytes=10)

    @app.post("/cart/{user}/checkout")
    async def crash(request: Request):
        raise KeyError("x")

    client(app).post("/cart/ravi/checkout", content=b"x" * 50)
    rec.close()
    with pytest.raises(IncompleteRecording, match="POST /cart/ravi/checkout was longer than .*max_body_bytes"):
        find_minimal(Replayer(shop_app.replay_app), load_events(path))
    assert main(["minimize", str(path), "--app", "examples.shop_app:replay_app"]) == 2
    assert "replay stopped" in capsys.readouterr().out
    res = client(create_dashboard_app(tmp_path, shop_app.replay_app)).post("/api/recordings/run.jsonl/sessions/0/analyze")
    assert res.status_code == 422 and "max_body_bytes" in res.json()["detail"]


@pytest.mark.parametrize("kind", ["async", "thread"])
def test_stuck_request_is_stopped(kind):
    release = threading.Event()

    def factory():
        app = FastAPI()
        if kind == "async":
            @app.get("/wait")
            async def wait():
                await asyncio.sleep(60)
        else:
            @app.get("/wait")
            def wait():
                release.wait(60)
        return app

    started = time.perf_counter()
    try:
        with pytest.raises(ReplayTimeout, match="GET /wait did not finish within 0.2 s"):
            Replayer(factory, timeout=0.2).replay([RecordedRequest(1, "a", "GET", "/wait", "", {}, b"")])
        assert time.perf_counter() - started < 10
    finally:
        release.set()


def test_dashboard_is_usable_after_a_stuck_replay(tmp_path):
    stuck = {"on": True}

    def factory(recorder=None):
        app = watched(recorder or Recorder())

        @app.get("/crash")
        async def crash():
            if stuck["on"]:
                await asyncio.sleep(60)
            raise KeyError("x")
        return app

    stuck["on"] = False
    with Recorder(tmp_path / "run.jsonl") as rec:
        client(factory(rec)).get("/crash")
    c = client(create_dashboard_app(tmp_path, factory, timeout=0.2, verify_runs=2))
    stuck["on"] = True
    res = c.post("/api/recordings/run.jsonl/sessions/0/analyze")
    assert res.status_code == 422 and "did not finish" in res.json()["detail"]
    stuck["on"] = False  # the lock was released
    assert c.post("/api/recordings/run.jsonl/sessions/0/analyze").status_code == 200


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows connects every event loop to itself")
def test_a_new_event_loop_is_not_waited_for_forever(monkeypatch):
    """Found in the order comparison: after thousands of replays, one connection was never answered."""
    real, lost = socket.socket.connect, []

    def connect(self, address):
        if not lost:
            lost.append(address)  # the first connection gets lost
        else:
            return real(self, address)
    monkeypatch.setattr(socket.socket, "connect", connect)
    started = time.monotonic()
    replay._new_loop(wait=0.2).close()
    assert lost and time.monotonic() - started < 3
    assert socket.getdefaulttimeout() is None
