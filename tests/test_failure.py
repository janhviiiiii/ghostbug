"""Failure identity: is a crash seen in a replay really the recorded one?"""

from __future__ import annotations

import logging

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ghostbug import EventKind, Recorder
from ghostbug.cli import main
from ghostbug.dashboard.server import create_dashboard_app
from ghostbug.failure import Failure, app_frames, clean_message
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import NotReproducible, find_minimal, regression_test_source
from ghostbug.replay import Replayer, expected_failure, requests_from_events


def record(factory, calls, path=None):
    rec = Recorder(path)
    c = TestClient(factory(recorder=rec), raise_server_exceptions=False)
    for method, url in calls:
        c.request(method, url)
    events = rec.events()
    rec.close()
    return events


def app_with(recorder=None, **kwargs):
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), **kwargs)
    return app


def till(recorder=None):
    """POST /pay has two bugs, both ValueError. The recorded one needs a AND b; the other only c."""
    app, marks = app_with(recorder), []

    @app.post("/mark/{x}")
    def mark(x: str):
        marks.append(x)

    @app.post("/pay")
    def pay():
        if "a" in marks and "b" in marks:
            raise ValueError("discount applied twice")
        if "c" in marks:
            raise ValueError("card number is empty")

    return app


RECORDED = [("POST", "/mark/c"), ("POST", "/mark/a"), ("POST", "/mark/b"), ("POST", "/pay")]


# ---------------------------------------------------------------- two bugs, one endpoint, one type


@pytest.mark.parametrize("mode", ["strict", "flexible"])
def test_two_errors_of_one_type_on_one_endpoint_are_told_apart(mode):
    r = find_minimal(Replayer(till, match=mode), record(till, RECORDED), verify_runs=3)
    assert [x.path for x in r.minimal] == ["/mark/a", "/mark/b", "/pay"]
    assert r.crash.message == r.expected.message == "discount applied twice"


def test_legacy_matching_still_confuses_them():
    r = find_minimal(Replayer(till, match="legacy"), record(till, RECORDED), verify_runs=3)
    assert [x.path for x in r.minimal] == ["/mark/c", "/pay"]
    assert r.crash.message == "card number is empty"


def raises_at(which):
    """Two lines raise messages that are equal once numbers are cleaned."""
    def factory(recorder=None):
        app = app_with(recorder)

        @app.get("/stock")
        def stock():
            if which == 1:
                raise ValueError("item 1 missing")
            raise ValueError("item 2 missing")
        return app
    return factory


@pytest.mark.parametrize("mode, same", [("strict", False), ("flexible", False), ("legacy", True)])
def test_equal_messages_from_different_lines_are_not_merged(mode, same):
    events = record(raises_at(1), [("GET", "/stock")])
    assert Replayer(raises_at(2), match=mode).replay_events(events).reproduced is same


def says(text):
    def factory(recorder=None):
        app = app_with(recorder)

        def helper():
            raise ValueError(text)

        @app.get("/x")
        def x():
            helper()
        return app
    return factory


def test_strict_compares_the_message_and_flexible_does_not():
    events = record(says("no such user"), [("GET", "/x")])
    assert not Replayer(says("no such item")).replay_events(events).reproduced
    assert Replayer(says("no such item"), match="flexible").replay_events(events).reproduced


def test_strict_compares_the_whole_path_and_flexible_only_its_end():
    f = Failure("GET /x", "ValueError", 500, "bad", (("a.py", "one", "go()"), ("a.py", "end", "raise")))
    g = Failure("GET /x", "ValueError", 500, "bad", (("a.py", "two", "go()"), ("a.py", "end", "raise")))
    assert not f.matches(g) and f.matches(g, "flexible")


def test_numbers_may_differ_after_shrinking():
    def total(recorder=None):
        app, n = app_with(recorder), []

        @app.post("/add")
        def add():
            n.append(1)

        @app.post("/end")
        def end():
            assert not n, f"total is -{len(n)}"
        return app

    r = find_minimal(Replayer(total), record(total, [("POST", "/add")] * 5 + [("POST", "/end")]), verify_runs=1)
    assert len(r.minimal) == 2
    assert r.expected.message.startswith("total is -5") and r.crash.message.startswith("total is -1")
    assert "recorded: AssertionError: total is -5" in r.summary() and "total is -1" in r.summary()


# ---------------------------------------------------------------- parts


@pytest.mark.parametrize("a, b", [
    ("order 3f2b8c1e-1111-4222-8333-944455556666 lost", "order 00000000-aaaa-4bbb-8ccc-dddddddddddd lost"),
    ("<Cart object at 0x7f3a2c>", "<Cart object at 0x000001D2E4>"),
    ("expired 2026-12-19T10:11:12.5Z", "expired 2025-01-02 03:04"),
    ("total -240 < 0", "total -250.50 < 0"),
    ("session 9f86d081884c7d65 gone", "session a3c65c2974270fd0 gone"),
])
def test_changing_values_are_cleaned(a, b):
    assert clean_message(a) == clean_message(b) != a


@pytest.mark.parametrize("a, b", [("no column 'name'", "no column 'price'"), ("KeyError a", "KeyError b"),
                                  ("facade is closed", "decade is closed")])
def test_words_are_not_cleaned(a, b):
    assert clean_message(a) == a and clean_message(b) == b


TRACE = r'''Traceback (most recent call last):
  File "C:\old\shop\app.py", line 3, in first
    first()
ValueError: cause

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "D:\x\.venv\Lib\site-packages\starlette\routing.py", line 10, in app
    await f()
  File "C:\Users\me\AppData\Local\Programs\Python\Python312\Lib\asyncio\x.py", line 10, in run
    go()
  File "D:\ghostbug\src\ghostbug\integrations\fastapi.py", line 1, in __call__
    x()
  File "D:\ghostbug\examples\shop.py", line 7, in pay
    return pay(n - 1)
           ^^^^^^^^^^
  File "D:\ghostbug\examples\shop.py", line 7, in pay
    return pay(n - 1)
  File "D:\ghostbug\examples\shop.py", line 9, in charge
    raise KeyError(n)
KeyError: 1
'''


def test_app_frames_of_a_traceback():
    want = (("examples/shop.py", "pay", "return pay(n - 1)"), ("examples/shop.py", "charge", "raise KeyError(n)"))
    assert app_frames(TRACE) == want
    moved = TRACE.replace("D:\\ghostbug", "/srv/app").replace("\\", "/").replace("line 9", "line 42")
    assert app_frames(moved) == want
    only_library = 'Traceback (most recent call last):\n  File "/v/site-packages/a/b.py", line 1, in f\n    g()\nE: x\n'
    assert app_frames(only_library) == (("a/b.py", "f", "g()"),)
    assert app_frames(None) == app_frames("") == ()


def test_missing_details_are_not_compared():
    """Recordings and generated tests may hold only the endpoint, type and status."""
    seen = Failure("GET /x", "KeyError", 500, "k", (("a.py", "f", "g()"),))
    assert Failure("GET /x", "KeyError", 500).matches(seen)
    assert Failure("GET /x", "KeyError", 500) == seen


def test_server_errors_without_exception():
    f = Failure("GET /x", None, 503)
    assert f.matches(Failure("GET /x", None, 503)) and not f.matches(Failure("GET /x", None, 500))
    assert not f.matches(Failure("GET /x", "KeyError", 500))
    assert f.matches(Failure("GET /x", "KeyError", 500), "legacy")


def test_unknown_mode_is_refused():
    with pytest.raises(ValueError, match="strict, flexible, legacy"):
        Replayer(till, match="exact")


# ---------------------------------------------------------------- which request, and what else was seen


def test_an_earlier_call_of_the_endpoint_that_crashes_ends_the_sequence():
    """Without /b, the first /pay crashes instead of the recorded one: then the second is not needed."""
    def app_factory(recorder=None):
        app, seen = app_with(recorder), []

        @app.post("/mark/{x}")
        def mark(x: str):
            seen.append(x)

        @app.post("/pay")
        def pay(amount: int):
            if "a" in seen and ("b" in seen) == (amount > 0):
                raise KeyError("a")
        return app

    calls = [("POST", "/mark/b"), ("POST", "/mark/n"), ("POST", "/mark/a"), ("POST", "/pay?amount=0"), ("POST", "/pay?amount=5")]
    r = find_minimal(Replayer(app_factory), record(app_factory, calls), verify_runs=1)
    assert [(x.path, x.query) for x in r.minimal] == [("/mark/a", ""), ("/pay", "amount=0")]
    assert r.verification.rate == 1


def test_other_failures_of_the_request_are_listed():
    def app_factory(recorder=None):
        app, seen = app_with(recorder), []

        @app.post("/a")
        def a():
            seen.append("a")

        @app.post("/pay")
        def pay():
            first, seen[:] = not seen, [*seen, "pay"]
            if first:
                raise ValueError("cold start")
            if "a" in seen:
                raise KeyError("a")
        return app

    calls = [("POST", "/pay"), ("POST", "/a"), ("POST", "/pay")]
    reqs = requests_from_events(record(app_factory, calls))
    wanted = Failure("POST /pay", "KeyError", 500)
    result = Replayer(app_factory).replay(reqs, wanted)
    assert result.reproduced_at == 2 and [f.exception_type for f in result.other_failures] == ["ValueError"]


def test_a_different_failure_is_named_when_nothing_matches(tmp_path, capsys):
    events = record(says("no such user"), [("GET", "/x")])
    with pytest.raises(NotReproducible) as e:
        find_minimal(Replayer(says("no such item")), events)
    assert "fail in another way: ValueError: no such item (in helper, " in str(e.value)
    assert "flexible matching" in str(e.value)

    path = tmp_path / "r.jsonl"
    record(says("no such user"), [("GET", "/x")], path)
    globals()["other_app"] = says("no such item")
    target = [str(path), "--app", f"{__name__}:other_app"]
    assert main(["replay", *target, "--runs", "2"]) == 1
    assert main(["orders", *target]) == 1
    assert capsys.readouterr().out.count("no such item") == 2
    assert main(["replay", *target, "--runs", "2", "--match", "flexible"]) == 0


def test_exception_answered_by_an_outer_layer():
    """Another middleware may hide the exception; the recording has it, so the replay must see it too."""
    def app_factory(recorder=None):
        app = app_with(recorder)

        @app.middleware("http")
        async def polite(request, call_next):
            try:
                return await call_next(request)
            except KeyError:
                from fastapi.responses import JSONResponse
                return JSONResponse({"sorry": True}, 500)

        @app.get("/x")
        def x():
            raise KeyError("k")
        return app

    r = find_minimal(Replayer(app_factory), record(app_factory, [("GET", "/x")]), verify_runs=2)
    assert r.expected.exception_type == "KeyError" and r.verification.rate == 1


# ---------------------------------------------------------------- checks: wrong answers without a crash


def not_negative(answer):
    if answer.path == "/total" and answer.json()["total"] < 0:
        return f"negative total {answer.json()['total']}"


def refunds(recorder=None, checks=(not_negative,)):
    app, total = app_with(recorder, checks=checks), [100]

    @app.post("/look")
    def look():
        return "secret-in-answer"

    @app.post("/refund")
    def refund():
        total[0] -= 60

    @app.get("/total")
    def get_total():
        return {"total": total[0]}
    return app


REFUNDS = [("POST", "/look"), ("POST", "/refund"), ("POST", "/look"), ("POST", "/refund"), ("POST", "/refund"),
           ("GET", "/total")]


def test_wrong_answer_is_minimized():
    events = record(refunds, REFUNDS)
    assert not any("secret-in-answer" in str(e.payload) for e in events)  # answers are not stored
    r = find_minimal(Replayer(refunds), events, verify_runs=2)
    assert [x.path for x in r.minimal] == ["/refund", "/refund", "/total"]
    assert (r.expected.label, r.expected.status) == ("check not_negative", 200)
    assert r.crash.message == "negative total -20"


def test_generated_test_for_a_wrong_answer():
    r = find_minimal(Replayer(refunds), record(refunds, REFUNDS), verify_runs=0)
    space = {}
    exec(regression_test_source(r, f"{__name__}:refunds"), space)
    test = next(v for k, v in space.items() if k.startswith("test_"))
    with pytest.raises(AssertionError, match="GET /total still fails: check not_negative"):
        test()


def test_replay_app_without_the_check_is_explained():
    events = record(refunds, REFUNDS)
    with pytest.raises(NotReproducible, match="Checks only run if"):
        find_minimal(Replayer(lambda recorder=None: refunds(recorder, checks=())), events)


def test_faulty_check_does_not_break_the_app(caplog):
    def broken(answer):
        raise RuntimeError("oops")

    rec = Recorder()
    c = TestClient(refunds(rec, checks=(broken, not_negative)))
    for _ in range(3):
        c.post("/refund")
    with caplog.at_level(logging.WARNING):
        assert c.get("/total").json() == {"total": -80}
    assert [e.payload["failed_check"]["name"] for e in rec.events()
            if e.kind is EventKind.RESPONSE and "failed_check" in e.payload] == ["not_negative"]


def test_large_answers_are_not_checked(caplog):
    def always(answer):
        return "bad"

    rec = Recorder()
    app = app_with(rec, checks=[always], max_checked_bytes=10)

    @app.get("/big")
    def big():
        return "x" * 50

    TestClient(app).get("/big")
    assert expected_failure(requests_from_events(rec.events())) is None
    assert "over 10 bytes" in caplog.text


# ---------------------------------------------------------------- dashboard


def test_dashboard_shows_and_investigates_a_wrong_answer(tmp_path):
    record(refunds, REFUNDS, tmp_path / "r.jsonl")
    c = TestClient(create_dashboard_app(tmp_path, refunds, verify_runs=2))
    f = c.get("/api/recordings").json()[0]["sessions"][0]["failure"]
    assert (f["label"], f["check"], f["status"]) == ("check not_negative", "not_negative", 200)
    s = c.get("/api/recordings/r.jsonl/sessions/0").json()
    assert s["failure"]["index"] == 5 and s["request_list"][5]["problem"] == "check not_negative"
    a = c.post("/api/recordings/r.jsonl/sessions/0/analyze").json()
    assert len(a["minimal"]) == 3 and a["minimal"][-1] == 5
    assert a["match"] == "strict" and a["crash"]["message"] == "negative total -20"
    report = c.get("/api/recordings/r.jsonl/sessions/0/report?fmt=md").text
    assert "check not_negative" in report and "the same bug says: negative total -20" in report


def test_dashboard_match_setting(tmp_path):
    record(till, RECORDED, tmp_path / "r.jsonl")
    c = TestClient(create_dashboard_app(tmp_path, till, verify_runs=1))
    url = "/api/recordings/r.jsonl/sessions/0/analyze"
    assert len(c.post(url).json()["minimal"]) == 3
    assert len(c.post(url, json={"match": "legacy"}).json()["minimal"]) == 2
    assert c.post(url, json={"match": "same"}).status_code == 422
