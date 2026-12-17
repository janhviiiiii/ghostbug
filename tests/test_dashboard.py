import pytest
from fastapi.testclient import TestClient

from examples import busy_client, shop_app
from ghostbug import Recorder
from ghostbug.dashboard.server import STATIC, create_dashboard_app


@pytest.fixture(scope="module")
def recordings(tmp_path_factory):
    """A folder with one recording: a healthy session, then the race in busy traffic.

    Recorded once for the whole module: the busy traffic takes a few seconds.
    """
    folder = tmp_path_factory.mktemp("recordings")
    path = folder / "shop.jsonl"
    rec = Recorder(path)
    TestClient(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    rec.close()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(shop_app, "INVENTORY_LATENCY", 0.3)
        rec = Recorder(path)
        status = busy_client.drive(TestClient(shop_app.create_app(rec), raise_server_exceptions=False))
        rec.close()
    shop_app.carts.clear()
    assert status == 500
    (folder / "notes.txt").write_text("not a recording")
    return folder


@pytest.fixture(scope="module")
def client(recordings):
    app = create_dashboard_app(
        recordings, app_factory=shop_app.replay_app, reset=shop_app.carts.clear,
        app_target="examples.shop_app:replay_app", reset_target="examples.shop_app:carts.clear",
        verify_runs=5,
    )
    return TestClient(app)


def test_info(client):
    info = client.get("/api/info").json()
    assert info["can_analyze"] is True
    assert info["app"] == "examples.shop_app:replay_app"


def test_lists_recordings_and_sessions(client):
    recs = client.get("/api/recordings").json()
    assert [r["file"] for r in recs] == ["shop.jsonl"]
    healthy, busy = recs[0]["sessions"]
    assert healthy["failure"] is None and healthy["requests"] == 1
    assert busy["failure"]["exception_type"] == "AssertionError"
    assert busy["events"] > 250


def test_session_detail(client):
    s = client.get("/api/recordings/shop.jsonl/sessions/1").json()
    assert s["requests"] == len(s["request_list"]) > 80
    f = s["failure"]
    assert f["request_name"] == "POST /cart/ravi/checkout"
    assert "negative total" in f["message"] and "Traceback" in f["traceback"]
    failing = s["request_list"][f["index"]]
    assert failing["path"] == "/cart/ravi/checkout" and failing["status"] == 500
    # the slow remove and the coupon overlapped
    pairs = {(s["request_list"][a]["path"], s["request_list"][b]["path"]) for a, b in s["concurrent"]}
    assert ("/cart/ravi/remove", "/cart/ravi/coupon") in pairs
    first = s["request_list"][0]
    assert first["start_ms"] >= 0 and first["end_ms"] >= first["start_ms"]
    adds = [r for r in s["request_list"] if r["path"] == "/cart/ravi/add"]
    assert adds[0]["events"][0]["name"] == "cart.add"


def test_analyze(client):
    a = client.post("/api/recordings/shop.jsonl/sessions/1/analyze").json()
    assert a["recorded_order_fails"] is False
    assert a["ordering"]["triggers"]
    assert len(a["minimal"]) == 4
    assert a["verification"] == {"runs": 5, "reproduced": 5, "rate": 1.0}
    assert "def test_no_assertionerror_on_post_cart_ravi_checkout" in a["regression_test"]
    detail = client.get("/api/recordings/shop.jsonl/sessions/1").json()
    paths = [detail["request_list"][i]["path"] for i in a["minimal"]]
    assert paths == ["/cart/ravi/add", "/cart/ravi/coupon", "/cart/ravi/remove", "/cart/ravi/checkout"]
    # cached: same answer without replaying again
    assert client.post("/api/recordings/shop.jsonl/sessions/1/analyze").json() == a


def test_analyze_healthy_session_is_rejected(client):
    r = client.post("/api/recordings/shop.jsonl/sessions/0/analyze")
    assert r.status_code == 422


def test_analyze_needs_an_app(recordings):
    client = TestClient(create_dashboard_app(recordings))
    assert client.get("/api/info").json()["can_analyze"] is False
    assert client.post("/api/recordings/shop.jsonl/sessions/1/analyze").status_code == 409


@pytest.mark.parametrize("name", ["missing.jsonl", "notes.txt", "..%2Fsecret.jsonl", "..%5Csecret.jsonl"])
def test_only_recordings_in_the_folder_are_served(client, name):
    assert client.get(f"/api/recordings/{name}/sessions/0").status_code == 404


def test_bad_session_number(client):
    assert client.get("/api/recordings/shop.jsonl/sessions/9").status_code == 404


@pytest.mark.skipif(not (STATIC / "index.html").is_file(), reason="web page not built")
def test_serves_the_web_page(client):
    r = client.get("/")
    assert r.status_code == 200 and "GhostBug" in r.text
    assert client.get("/sessions/anything").status_code == 200  # client-side routes
    assert client.get("/api/nope").status_code == 404
