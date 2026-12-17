import pytest
from fastapi.testclient import TestClient

from examples import shop_app
from ghostbug import EventKind, Recorder


@pytest.fixture
def setup():
    shop_app.carts.clear()
    rec = Recorder()
    client = TestClient(shop_app.create_app(rec), raise_server_exceptions=False)
    return rec, client


def test_request_and_response_are_recorded(setup):
    rec, client = setup
    r = client.post("/cart/asha/add", json={"item": "pen", "qty": 2},
                    headers={"Authorization": "Bearer secret"})
    assert r.status_code == 200

    events = rec.events()
    kinds = [e.kind for e in events]
    assert kinds == [EventKind.REQUEST, EventKind.CUSTOM, EventKind.RESPONSE]

    req, custom, resp = events
    assert req.payload["method"] == "POST"
    assert req.payload["path"] == "/cart/asha/add"
    assert '"item":"pen"' in req.payload["body"].replace(" ", "")
    assert req.payload["headers"]["authorization"] == "[redacted]"
    assert custom.name == "cart.add"
    assert resp.payload["status"] == 200
    # all three belong to the same request
    assert req.trace_id == custom.trace_id == resp.trace_id != "-"


def test_each_request_gets_its_own_trace(setup):
    rec, client = setup
    client.post("/cart/a/add", json={"item": "pen"})
    client.post("/cart/b/add", json={"item": "pen"})
    traces = {e.trace_id for e in rec.events() if e.kind is EventKind.REQUEST}
    assert len(traces) == 2


def test_planted_bug_is_captured_as_exception(setup):
    rec, client = setup
    client.post("/cart/ravi/add", json={"item": "bag"})
    client.post("/cart/ravi/coupon", json={"code": "SAVE50"})
    client.post("/cart/ravi/remove", json={"item": "bag"})
    r = client.post("/cart/ravi/checkout")
    assert r.status_code == 500

    exc = [e for e in rec.events() if e.kind is EventKind.EXCEPTION]
    assert len(exc) == 1
    assert exc[0].payload["type"] == "AssertionError"
    assert "negative total" in exc[0].payload["message"]
    assert rec.events()[-1].payload["status"] == 500


def test_correct_order_does_not_crash(setup):
    rec, client = setup
    client.post("/cart/ravi/add", json={"item": "bag"})
    client.post("/cart/ravi/coupon", json={"code": "SAVE50"})
    r = client.post("/cart/ravi/checkout")
    assert r.status_code == 200
    assert r.json() == {"total": 250}
    assert not [e for e in rec.events() if e.kind is EventKind.EXCEPTION]


def test_docs_paths_are_ignored(setup):
    rec, client = setup
    client.get("/openapi.json")
    assert rec.events() == []
