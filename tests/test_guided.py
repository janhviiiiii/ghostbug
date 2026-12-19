"""Guided order search: clues may change what is tried first, never what is possible."""

from __future__ import annotations

import asyncio
import itertools
import json
import random

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ghostbug import Recorder, checkpoint, record_event, touches
from ghostbug.cli import main
from ghostbug.evidence import LOWEST, explain, pair_scores, touched
from ghostbug.failure import Failure, expected_failure
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.interleave import search_interleavings
from ghostbug.minimize import find_minimal
from ghostbug.ordering import SAFE_SHARE, concurrent_pairs, flip_orders, guided_orders, is_valid, nearest_orders, search_orders
from ghostbug.replay import RecordedRequest, Replayer, requests_from_events


def req(i, path, method="POST", body=None, start=0, end=100, **kw):
    return RecordedRequest(seq=i + 1, trace_id=str(i), method=method, path=path, query="", headers={},
                           body=json.dumps(body).encode() if body else b"", start_ns=start + i, end_ns=end + i, **kw)


CRASH = Failure("GET /members/meera", "KeyError", 500)


def crash(i):
    return req(i, "/members/meera", "GET", start=500, end=600, recorded_status=500, recorded_exception="KeyError")


def random_preds(rng, n):
    """A random happens-before relation, closed under "before"."""
    preds = [set() for _ in range(n)]
    for j in range(n):
        for i in range(j):
            if rng.random() < 0.3:
                preds[j] |= {i} | preds[i]
    return preds


# ---------------------------------------------------------------- nothing is lost


@pytest.mark.parametrize("seed", range(20))
def test_every_possible_order_is_tried_once(seed):
    """Whatever the scores say: guided search yields exactly the valid orders."""
    rng = random.Random(seed)
    n = rng.randint(1, 6)
    preds = random_preds(rng, n)
    scores = {p: rng.choice([LOWEST, 0.3, 1.0]) for p in concurrent_pairs(preds)}
    got = list(guided_orders(preds, scores))
    assert len(got) == len(set(got))
    assert set(got) == {o for o in itertools.permutations(range(n)) if is_valid(o, preds)}
    assert got[0] == tuple(range(n))


@pytest.mark.parametrize("seed", range(10))
def test_wrong_clues_cost_at_most_a_fixed_factor(seed):
    rng = random.Random(seed)
    preds = [set() for _ in range(6)]
    scores = {p: rng.random() or 1.0 for p in concurrent_pairs(preds)}
    place = {o: k for k, o in enumerate(guided_orders(preds, scores), 1)}
    for k, order in enumerate(nearest_orders(preds), 1):
        assert place[order] <= SAFE_SHARE * k


def test_flips_come_out_by_score():
    preds = [set() for _ in range(4)]
    scores = dict.fromkeys(concurrent_pairs(preds), 0.1) | {(0, 3): 0.9, (1, 2): 0.8}
    assert list(itertools.islice(flip_orders(preds, scores), 3)) == [(1, 2, 3, 0), (0, 2, 1, 3), (2, 1, 3, 0)]


def test_flips_respect_happens_before():
    preds = [set(), {0}, set()]  # 0 was answered before 1 arrived
    orders = list(flip_orders(preds, dict.fromkeys(concurrent_pairs(preds), 0.5)))
    assert orders and all(is_valid(o, preds) for o in orders)
    assert list(flip_orders([set(), {0}], {})) == []


# ---------------------------------------------------------------- clues


def test_what_a_request_touched():
    t = touched(req(0, "/loans/5/renew", body={"member_id": 7, "book": "Godan", "days": 14, "fast": True, "price": 1.5},
                    recorded_ids={"id": 5}, notes=(("loan.renewed", {"shelf": "B2"}), ("touches", {"resource": "Calendar", "write": False}))))
    assert {k: v.trust for k, v in t.items()} == {"loan 5": 0.7, "loans": 0.5, "renew": 0.5, "member 7": 0.4, "godan": 0.4, "b2": 0.7,
                                                 "calendar": 1.0}
    assert not t["calendar"].write and t["loan 5"].write
    assert not touched(req(0, "/a", "GET"))["a"].write
    assert touched(req(0, "/a", notes=(("x", {"password": "[redacted]"}),))).keys() == {"a"}


def test_pairs_that_share_data_with_the_crash_come_first():
    reqs = [
        req(0, "/loans", body={"member": "meera"}, recorded_ids={"id": 5}),
        req(1, "/loans/5/renew"), req(2, "/loans/9/renew"), req(3, "/loans/5/return"), req(4, "/loans/9/return"), crash(5),
    ]
    scores = pair_scores(reqs, [(1, 3), (2, 4), (1, 2), (0, 1)], CRASH)
    # Loan 5 leads to Meera, who crashed. Loan 9 belongs to nobody we know.
    assert scores[1, 3] > scores[2, 4] > scores[1, 2] >= LOWEST
    assert explain(reqs, 1, 3)[0] == "loan 5"


def test_two_reads_score_low():
    reqs = [req(0, "/a/meera", "GET"), req(1, "/b/meera", "GET"), req(2, "/c/meera"), *[req(i, f"/d/user{i}x") for i in range(3, 9)], crash(9)]
    scores = pair_scores(reqs, [(0, 1), (0, 2)], CRASH)
    assert scores[0, 1] < scores[0, 2]


def test_app_can_say_what_it_touches():
    rec = Recorder()
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=rec)

    @app.post("/x")
    def x():
        touches("stock:pen", write=False)
        record_event("note", colour="red")
    TestClient(app).post("/x")
    t = touched(requests_from_events(rec.events())[0])
    assert t["stock:pen"].trust == 1.0 and not t["stock:pen"].write and "red" in t


# ---------------------------------------------------------------- the search


def shelf(rule):
    def factory(recorder=None):
        log = []

        async def app(scope, receive, send):
            if scope["type"] != "http":
                return
            log.append(scope["path"])
            if scope["method"] == "GET" and rule(log):
                raise KeyError("x")
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b""})
        return app
    return factory


def crowd(n=9):
    """n overlapping requests; the crash needs the last one to take effect before the first."""
    reqs = [req(0, "/members/meera/a"), *[req(i, f"/members/user{i}/x") for i in range(1, n - 1)], req(n - 1, "/members/meera/b"), crash(n)]
    return reqs, shelf(lambda log: log.index("/members/meera/b") < log.index("/members/meera/a"))


def test_guided_finds_what_nearest_misses():
    reqs, factory = crowd()
    for strategy, found_at in (("guided", 2), ("nearest", None)):
        report = search_orders(Replayer(factory), reqs, CRASH, strategy=strategy, max_orders=100, stop_at_first=True)
        assert report.found_at == found_at and report.strategy == strategy
    assert search_orders(Replayer(factory), reqs, CRASH, strategy="flips", stop_at_first=True).failing


def test_misleading_clues_are_survived():
    """The requests that matter look unimportant, and two others look guilty. The crash is still found."""
    reqs = [req(0, "/p"), req(1, "/q"), req(2, "/members/meera/1"), req(3, "/members/meera/2"), crash(4)]
    report = search_orders(Replayer(shelf(lambda log: log.index("/q") < log.index("/p"))), reqs, CRASH, stop_at_first=True)
    assert report.found_at is not None and report.found_at <= SAFE_SHARE * 4


def test_only_triggers_in_the_minimal_sequence_are_named():
    reqs, factory = crowd(5)

    class Fixed(Replayer):
        pass
    import ghostbug.minimize as m
    original, m.requests_from_events = m.requests_from_events, lambda events: reqs
    try:
        r = find_minimal(Fixed(factory), [], verify_runs=1)
    finally:
        m.requests_from_events = original
    assert [x.path for x in r.minimal] == ["/members/meera/b", "/members/meera/a", "/members/meera"] or len(r.minimal) == 3
    assert r.triggers() == [(4, 0)]


def test_unknown_strategy():
    with pytest.raises(ValueError, match="strategy must be one of"):
        search_orders(Replayer(crowd()[1]), crowd()[0], CRASH, strategy="magic")


# ---------------------------------------------------------------- inside requests


def counter(recorder=None, marked=True):
    """Lost update: both read the stock, both wait, both write. No order of whole requests can do this."""
    app, state = FastAPI(), {"stock": 2, "sold": 0}
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

    @app.post("/buy")
    async def buy():
        left = state["stock"]
        if marked:
            await checkpoint("stock read")
        await asyncio.sleep(0.02)
        state["stock"] = left - 1
        state["sold"] += 1

    @app.get("/other")
    async def other():
        return 1

    @app.get("/audit")
    async def audit():
        assert state["stock"] + state["sold"] == 2, f"stock is {state['stock']}, sold {state['sold']}"
    return app


def race(factory):
    rec = Recorder()

    async def go():
        transport = httpx.ASGITransport(app=factory(rec), raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            await c.get("/other")
            await asyncio.gather(c.post("/buy"), c.post("/buy"), c.get("/other"))
            await c.get("/audit")
    asyncio.run(go())
    return requests_from_events(rec.events())


def test_checkpoint_does_nothing_in_normal_operation():
    asyncio.run(checkpoint("anything"))


def test_race_inside_handlers_is_found_with_checkpoints():
    reqs = race(counter)
    expected = expected_failure(reqs)
    assert not search_orders(Replayer(counter), reqs, expected).failing  # whole requests cannot show it
    report = search_interleavings(Replayer(counter), reqs, expected)
    assert [r.name for r in report.minimal] == ["POST /buy", "POST /buy", "GET /audit"] and report.verified == (10, 10)
    text = report.summary()
    assert "runs to checkpoint 'stock read'" in text and "stock is 1, sold 2" in text


def test_without_checkpoints_all_schedules_pass():
    def plain(recorder=None):
        return counter(recorder, marked=False)
    reqs = race(plain)
    report = search_interleavings(Replayer(plain), reqs, expected_failure(reqs))
    assert report.found is None and report.exhausted and "(all there are)" in report.summary()


def test_waiting_for_another_request_is_no_deadlock():
    """One request holds a lock at a checkpoint while another wants it."""
    def locked(recorder=None):
        app, lock, log = FastAPI(), asyncio.Lock(), []
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.post("/{who}")
        async def enter(who: str):
            async with lock:
                await checkpoint("inside")
                log.append(who)

        @app.get("/end")
        async def end():
            assert log != ["b", "a"], "wrong order"
        return app
    reqs = [req(0, "/a"), req(1, "/b"), req(2, "/end", "GET", start=500, end=600, recorded_status=500, recorded_exception="AssertionError")]
    report = search_interleavings(Replayer(locked), reqs, Failure("GET /end", "AssertionError", 500))
    assert report.found and len(report.minimal) == 3


def test_interleave_command(tmp_path, capsys, monkeypatch):
    rec = Recorder(tmp_path / "r.jsonl")

    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=counter(rec), raise_app_exceptions=False), base_url="http://t") as c:
            await asyncio.gather(c.post("/buy"), c.post("/buy"))
            await c.get("/audit")
    asyncio.run(go())
    rec.close()
    assert main(["interleave", str(tmp_path / "r.jsonl"), "--app", "tests.test_guided:counter"]) == 0
    assert "-> 3 requests; crashed in 10 of 10 runs" in capsys.readouterr().out
