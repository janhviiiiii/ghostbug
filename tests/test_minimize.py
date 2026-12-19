import json

import pytest
from fastapi.testclient import TestClient

from examples import busy_client, shop_app
from ghostbug import Recorder, load_events
from ghostbug.cli import main
from ghostbug.minimize import (
    DDStats,
    NotReproducible,
    ddmin,
    find_minimal,
)
from ghostbug.replay import Replayer

# ---------------------------------------------------------------- ddmin
from ghostbug.testing import regression_test_source
from tests.test_generated import run


def test_ddmin_finds_the_two_culprits():
    stats = DDStats()
    assert ddmin(list(range(20)), lambda xs: {3, 7} <= set(xs), stats) == [3, 7]
    assert stats.tests < 40


def test_ddmin_single_culprit():
    assert ddmin(list(range(100)), lambda xs: 42 in xs) == [42]


def test_ddmin_keeps_order():
    assert ddmin(list("abcdefgh"), lambda xs: "f" in xs and "b" in xs) == ["b", "f"]


def test_ddmin_result_is_one_minimal():
    def fails(xs):  # needs an even number before a 9
        return 9 in xs and any(x % 2 == 0 and x < 9 for x in xs)

    result = ddmin(list(range(12)), fails)
    assert fails(result)
    for i in range(len(result)):
        assert not fails(result[:i] + result[i + 1:])


def test_ddmin_needs_a_failing_start():
    with pytest.raises(ValueError):
        ddmin([1, 2, 3], lambda xs: False)


def test_ddmin_everything_removable():
    assert ddmin([1, 2, 3], lambda xs: True) == []


# ---------------------------------------------------------------- pipeline


@pytest.fixture
def replayer():
    return Replayer(shop_app.replay_app, reset=shop_app.carts.clear)


def record_busy(monkeypatch, path=None, race=True):
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.3 if race else 0.0)
    rec = Recorder(path)
    client = TestClient(shop_app.create_app(rec), raise_server_exceptions=False)
    status = busy_client.drive(client, race=race)
    rec.close()
    shop_app.carts.clear()
    monkeypatch.setattr(shop_app, "INVENTORY_LATENCY", 0.0)
    assert status == 500, "the bug did not happen while recording"
    return rec.events()


MINIMAL = [
    ("POST /cart/ravi/add", {"item": "bag"}),
    ("POST /cart/ravi/coupon", {"code": "SAVE50"}),
    ("POST /cart/ravi/remove", {"item": "bag"}),
    ("POST /cart/ravi/checkout", None),
]


def as_pairs(requests):
    return [(r.name, json.loads(r.body) if r.body else None) for r in requests]


def test_race_in_busy_traffic_is_cut_to_four_requests(monkeypatch, replayer):
    events = record_busy(monkeypatch)
    repro = find_minimal(replayer, events)

    assert len(repro.original) > 80
    assert repro.event_count > 250
    assert not repro.recorded_order_fails
    assert repro.ordering is not None and repro.ordering.triggers()
    assert as_pairs(repro.minimal) == MINIMAL
    assert repro.verification.reproduced == 20
    assert repro.reduction > 0.95

    text = repro.summary()
    assert "step 1 replay in recorded order: does not reproduce" in text
    assert "trigger:" in text
    assert "step 4 verify: reproduced in 20 of 20 runs (100%)" in text


def test_sequential_bug_skips_ordering_search(monkeypatch, replayer):
    events = record_busy(monkeypatch, race=False)
    repro = find_minimal(replayer, events, verify_runs=5)
    assert repro.recorded_order_fails
    assert repro.ordering is None
    assert as_pairs(repro.minimal) == MINIMAL


def test_minimal_sequence_is_one_minimal(monkeypatch, replayer):
    repro = find_minimal(replayer, record_busy(monkeypatch, race=False), verify_runs=0)
    for i in range(len(repro.minimal)):
        shorter = repro.minimal[:i] + repro.minimal[i + 1:]
        assert not replayer.replay(shorter, repro.expected).reproduced


def test_no_failure_to_minimize(replayer):
    rec = Recorder()
    TestClient(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    with pytest.raises(ValueError):
        find_minimal(replayer, rec.events())


def test_not_reproducible_when_the_app_is_fixed(monkeypatch, replayer):
    events = record_busy(monkeypatch, race=False)
    monkeypatch.setitem(shop_app.COUPONS, "SAVE50", 0.0)  # "fix": no discount, no negative total
    with pytest.raises(NotReproducible):
        find_minimal(replayer, events)


# ---------------------------------------------------------------- regression test


def test_emitted_regression_test_fails_until_fixed(monkeypatch, replayer, tmp_path):
    repro = find_minimal(replayer, record_busy(monkeypatch, race=False), verify_runs=0)
    source = regression_test_source(
        repro, "examples.shop_app:replay_app", "examples.shop_app:carts.clear", "shop.jsonl"
    )
    assert "def test_no_assertionerror_on_post_cart_ravi_checkout(" in source
    assert "the recorded bug is back: POST /cart/ravi/checkout fails with AssertionError: negative total" in run(source, tmp_path)
    monkeypatch.setitem(shop_app.COUPONS, "SAVE50", 0.0)
    assert run(source, tmp_path) == ""  # passes once the bug is gone


def test_cli_minimize(monkeypatch, tmp_path, capsys):
    path = tmp_path / "shop.jsonl"
    record_busy(monkeypatch, path)
    out_test = tmp_path / "test_bug.py"
    code = main(["minimize", str(path), "--app", "examples.shop_app:replay_app",
                 "--reset", "examples.shop_app:carts.clear", "--verify-runs", "5",
                 "--emit-test", str(out_test)])
    out = capsys.readouterr().out
    assert code == 0
    assert "-> 4 requests" in out
    assert "reproduced in 5 of 5 runs (100%)" in out
    assert out_test.exists()
    assert len(load_events(path)) > 250
