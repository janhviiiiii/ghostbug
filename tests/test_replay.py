import json

import pytest
from fastapi.testclient import TestClient

from examples import shop_app
from ghostbug import EventKind, Recorder, load_events, split_sessions
from ghostbug.cli import main
from ghostbug.replay import (
    Failure,
    Replayer,
    expected_failure,
    requests_from_events,
)

BUGGY = [
    ("/cart/ravi/add", {"item": "bag"}),
    ("/cart/ravi/coupon", {"code": "SAVE50"}),
    ("/cart/ravi/remove", {"item": "bag"}),
    ("/cart/ravi/checkout", None),
]


def record(steps, path=None):
    """Drive the shop through `steps` and return what was recorded."""
    shop_app.carts.clear()
    rec = Recorder(path)
    client = TestClient(shop_app.create_app(rec), raise_server_exceptions=False)
    for url, body in steps:
        client.post(url, json=body, headers={"Authorization": "Bearer secret"})
    rec.close()
    shop_app.carts.clear()
    return rec.events()


@pytest.fixture
def replayer():
    return Replayer(shop_app.create_app, reset=shop_app.carts.clear)


def test_requests_are_rebuilt_in_order():
    reqs = requests_from_events(record(BUGGY))
    assert [r.path for r in reqs] == [url for url, _ in BUGGY]
    assert json.loads(reqs[0].body) == {"item": "bag"}
    assert [r.recorded_status for r in reqs] == [200, 200, 200, 500]
    assert reqs[-1].recorded_exception == "AssertionError"
    # the redacted token must not be sent as a literal "[redacted]"
    assert "authorization" not in reqs[0].headers


def test_expected_failure_is_the_crash():
    failure = expected_failure(requests_from_events(record(BUGGY)))
    assert failure == Failure("POST /cart/ravi/checkout", "AssertionError", 500)


def test_replay_reproduces_the_bug(replayer):
    result = replayer.replay_events(record(BUGGY))
    assert result.reproduced
    assert result.failure.exception_type == "AssertionError"
    assert result.divergences == []


def test_replay_starts_from_clean_state(replayer):
    events = record(BUGGY)
    shop_app.carts["ravi"] = {"items": {"pen": 99}, "discount": 0}  # leftover junk
    assert replayer.replay_events(events).reproduced


def test_replay_captures_events_of_the_run(replayer):
    result = replayer.replay_events(record(BUGGY))
    names = [e.name for e in result.events if e.kind is EventKind.CUSTOM]
    assert names == ["cart.add", "cart.coupon", "cart.remove"]


def test_reproduction_rate(replayer):
    reqs = requests_from_events(record(BUGGY))
    report = replayer.reproduce(reqs, expected_failure(reqs), runs=20)
    assert report.reproduced == 20
    assert report.rate == 1.0
    assert str(report) == "reproduced in 20 of 20 runs (100%)"


def test_different_order_does_not_reproduce(replayer):
    reqs = requests_from_events(record(BUGGY))
    expected = expected_failure(reqs)
    add, coupon, remove, checkout = reqs
    # remove before the coupon: discount is computed on an empty cart
    assert not replayer.replay([add, remove, coupon, checkout], expected).reproduced
    # leaving out the remove: no bug
    assert not replayer.replay([add, coupon, checkout], expected).reproduced


def test_healthy_recording_replays_without_divergence(replayer):
    events = record(BUGGY[:2] + [BUGGY[3]])
    reqs = requests_from_events(events)
    assert expected_failure(reqs) is None
    result = replayer.replay(reqs, None, stop_on_failure=False)
    assert [s.status for s in result.steps] == [200, 200, 200]
    assert result.divergences == []
    assert not result.reproduced


def test_replay_from_file(tmp_path, replayer):
    path = tmp_path / "shop.jsonl"
    record(BUGGY, path)
    assert replayer.replay_events(load_events(path)).reproduced


def test_sessions_in_one_file_stay_separate(tmp_path):
    path = tmp_path / "shop.jsonl"
    record(BUGGY, path)                     # session 1: buggy
    record(BUGGY[:2] + [BUGGY[3]], path)    # session 2: healthy, seq restarts at 1
    sessions = split_sessions(load_events(path))
    assert len(sessions) == 2
    assert expected_failure(requests_from_events(sessions[0])) is not None
    assert expected_failure(requests_from_events(sessions[1])) is None


def test_cli_replay(tmp_path, capsys):
    path = tmp_path / "shop.jsonl"
    record(BUGGY, path)
    code = main(["replay", str(path), "--app", "examples.shop_app:create_app",
                 "--reset", "examples.shop_app:carts.clear", "--runs", "5"])
    out = capsys.readouterr().out
    assert code == 0
    assert "looking for: AssertionError on POST /cart/ravi/checkout" in out
    assert "reproduced in 5 of 5 runs (100%)" in out
