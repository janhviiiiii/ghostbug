import asyncio
from dataclasses import replace
from itertools import permutations

import httpx
import pytest
from fastapi.testclient import TestClient

from examples import shop_app
from ghostbug import Recorder
from ghostbug.cli import main
from ghostbug.ordering import (
    concurrent_pairs,
    happens_before,
    is_valid,
    nearest_orders,
    random_orders,
    search_orders,
)
from ghostbug.replay import RecordedRequest, Replayer, expected_failure, requests_from_events


def req(i, start, end):
    return RecordedRequest(seq=i, trace_id=str(i), method="POST", path=f"/r{i}",
                           query="", headers={}, body=b"", start_ns=start, end_ns=end)


def record_race(monkeypatch, path=None):
    """The production race: remove arrives first but is slow, so coupon lands first."""
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.3)
    rec = Recorder(path)
    app = shop_app.create_app(rec)

    async def scenario():
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://shop") as c:
            await c.post("/cart/ravi/add", json={"item": "bag"})
            await c.post("/cart/ravi/add", json={"item": "pen"})
            remove = asyncio.create_task(c.post("/cart/ravi/remove", json={"item": "bag"}))
            await asyncio.sleep(0.05)
            await c.post("/cart/ravi/coupon", json={"code": "SAVE50"})
            await remove
            return await c.post("/cart/ravi/checkout")

    response = asyncio.run(scenario())
    rec.close()
    shop_app.carts.clear()
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.0)
    assert response.status_code == 500, "the race did not happen while recording"
    return rec.events()


@pytest.fixture
def replayer():
    return Replayer(shop_app.create_app, reset=shop_app.carts.clear)


# ---------------------------------------------------------------- happens-before


def test_sequential_requests_are_fully_ordered():
    reqs = [req(0, 0, 10), req(1, 20, 30), req(2, 40, 50)]
    preds = happens_before(reqs)
    assert preds == [set(), {0}, {0, 1}]
    assert concurrent_pairs(preds) == []
    assert list(nearest_orders(preds)) == [(0, 1, 2)]


def test_overlapping_requests_are_concurrent():
    reqs = [req(0, 0, 10), req(1, 20, 60), req(2, 30, 40), req(3, 70, 80)]
    preds = happens_before(reqs)
    assert concurrent_pairs(preds) == [(1, 2)]
    assert list(nearest_orders(preds)) == [(0, 1, 2, 3), (0, 2, 1, 3)]


def test_nearest_finds_every_valid_order_closest_first():
    # three fully concurrent requests: all 6 orders, recorded one first
    preds = [set(), set(), set()]
    orders = list(nearest_orders(preds))
    assert sorted(orders) == sorted(permutations(range(3)))
    assert orders[0] == (0, 1, 2)
    assert orders[-1] == (2, 1, 0)  # the full reversal is the farthest


def test_random_orders_are_valid_distinct_and_seeded():
    reqs = [req(0, 0, 10), req(1, 20, 60), req(2, 30, 70), req(3, 40, 80), req(4, 90, 95)]
    preds = happens_before(reqs)
    orders = list(random_orders(preds, seed=1, attempts=200))
    assert orders[0] == (0, 1, 2, 3, 4)
    assert len(orders) == len(set(orders)) == 6  # 3! orders of the middle three
    assert all(is_valid(o, preds) for o in orders)
    assert orders == list(random_orders(preds, seed=1, attempts=200))


# ---------------------------------------------------------------- the race


def test_race_is_recorded_as_concurrent(monkeypatch):
    reqs = requests_from_events(record_race(monkeypatch))
    names = [r.path.rsplit("/", 1)[1] for r in reqs]
    assert names == ["add", "add", "remove", "coupon", "checkout"]
    assert concurrent_pairs(happens_before(reqs)) == [(2, 3)]


def test_arrival_order_misses_the_race(monkeypatch, replayer):
    events = record_race(monkeypatch)
    assert not replayer.replay_events(events).reproduced


def test_search_finds_the_order_and_the_trigger(monkeypatch, replayer):
    reqs = requests_from_events(record_race(monkeypatch))
    report = search_orders(replayer, reqs, expected_failure(reqs))
    assert report.recorded_order_fails is False
    assert report.exhausted
    assert len(report.trials) == 2
    assert report.first_failing.order == (0, 1, 3, 2, 4)
    assert report.triggers() == [(3, 2)]  # coupon before remove
    text = report.summary()
    assert "trigger: #4 POST /cart/ravi/coupon runs before #3 POST /cart/ravi/remove" in text


def test_requests_after_the_failure_are_dropped(monkeypatch, replayer):
    events = record_race(monkeypatch)
    # the user kept clicking after the crash
    rec = Recorder()
    TestClient(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    offset = max(e.mono_ns for e in events) + 1
    extra = [replace(e, mono_ns=offset + k) for k, e in enumerate(rec.events())]
    reqs = requests_from_events(events + extra)
    report = search_orders(replayer, reqs, expected_failure(reqs))
    assert len(report.requests) == 5


def test_budget_limits_the_search(replayer, monkeypatch):
    reqs = requests_from_events(record_race(monkeypatch))
    report = search_orders(replayer, reqs, expected_failure(reqs), respect_timing=False, max_orders=7)
    assert len(report.trials) == 7
    assert not report.exhausted


def test_stop_at_first(monkeypatch, replayer):
    reqs = requests_from_events(record_race(monkeypatch))
    report = search_orders(replayer, reqs, expected_failure(reqs), respect_timing=False, stop_at_first=True)
    assert report.trials[-1].failed
    assert len(report.failing) == 1


def test_random_strategy_also_finds_it(monkeypatch, replayer):
    reqs = requests_from_events(record_race(monkeypatch))
    report = search_orders(replayer, reqs, expected_failure(reqs), strategy="random", seed=3)
    assert report.first_failing is not None
    assert report.triggers() == [(3, 2)]


def test_cli_orders(monkeypatch, tmp_path, capsys):
    path = tmp_path / "race.jsonl"
    record_race(monkeypatch, path)
    code = main(["orders", str(path), "--app", "examples.shop_app:replay_app",
                 "--reset", "examples.shop_app:carts.clear"])
    out = capsys.readouterr().out
    assert code == 0
    assert "recorded order: passes" in out
    assert "tried 2 order(s) (all possible orders): 1 fail, 1 pass" in out
    assert "trigger: #4 POST /cart/ravi/coupon runs before #3 POST /cart/ravi/remove" in out


def test_equal_timestamps_are_concurrent_not_a_cycle():
    # a coarse clock can give two quick requests identical readings
    reqs = [req(0, 5, 5), req(1, 5, 5)]
    preds = happens_before(reqs)
    assert preds == [set(), set()]
    assert sorted(random_orders(preds, attempts=50)) == [(0, 1), (1, 0)]
