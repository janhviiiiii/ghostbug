"""The second planted bug, the bug switches, the Bug Lab plugin, and recording upload/delete."""

import pytest
from fastapi.testclient import TestClient

from examples import lab, shop_app
from ghostbug.dashboard.server import create_dashboard_app

PRESET = {p["id"]: p for p in lab.PRESETS}


def shop():
    return TestClient(shop_app.create_app(None), raise_server_exceptions=False)


def test_qty_bug_crashes_with_keyerror():
    c = shop()
    c.post("/cart/meera/add", json={"item": "pen", "qty": 1})
    c.post("/cart/meera/remove", json={"item": "pen", "qty": 1})
    assert c.post("/cart/meera/qty", json={"item": "pen", "qty": 2}).status_code == 500


def test_qty_fixed_returns_404():
    shop_app.BUGS["qty"] = False
    c = shop()
    assert c.post("/cart/meera/qty", json={"item": "pen", "qty": 2}).status_code == 404


def test_coupon_fixed_recomputes_discount():
    shop_app.BUGS["coupon"] = False
    c = shop()
    c.post("/cart/ravi/add", json={"item": "bag", "qty": 1})
    c.post("/cart/ravi/coupon", json={"code": "SAVE50"})
    c.post("/cart/ravi/remove", json={"item": "bag", "qty": 1})
    r = c.post("/cart/ravi/checkout")
    assert r.status_code == 200 and r.json()["total"] == 0


@pytest.fixture
def dash(tmp_path):
    app = create_dashboard_app(
        tmp_path,
        app_factory=shop_app.replay_app,
        reset=shop_app.carts.clear,
        verify_runs=3,
        routers=[lab.router],
        cache_salt=lab.cache_salt,
    )
    return TestClient(app), tmp_path


def scenario(preset_id, **over):
    p = PRESET[preset_id]
    body = {k: p[k] for k in ("steps", "noise", "seed", "slow_inventory")}
    return {**body, **over}


def test_lab_lists_presets(dash):
    c, _ = dash
    data = c.get("/api/lab/scenarios").json()
    assert {p["id"] for p in data["presets"]} >= {"coupon-race", "qty-removed", "healthy"}
    assert all(b["preset"] in PRESET for b in data["benchmark"])


def test_lab_run_records_and_analysis_finds_bug(dash):
    c, folder = dash
    run = c.post("/api/lab/run", json=scenario("qty-removed", noise=15)).json()
    assert run["crashed"] and run["statuses"][-1] == 500
    assert (folder / "lab.jsonl").is_file()
    assert run["requests"] == 4 + 15
    result = c.post(f"/api/recordings/lab.jsonl/sessions/{run['session']}/analyze").json()
    # ddmin shows the add and remove are not needed: any item missing from the cart crashes.
    assert result["ddmin"]["to"] == 1
    assert result["verification"]["rate"] == 1.0


def test_lab_runs_append_sessions(dash):
    c, _ = dash
    a = c.post("/api/lab/run", json=scenario("healthy", noise=0)).json()
    b = c.post("/api/lab/run", json=scenario("healthy", noise=0)).json()
    assert not a["crashed"] and (a["session"], b["session"]) == (0, 1)


def test_lab_concurrent_steps_race(dash):
    c, _ = dash
    run = c.post("/api/lab/run", json=scenario("coupon-race", noise=0)).json()
    assert run["crashed"]
    session = c.get(f"/api/recordings/lab.jsonl/sessions/{run['session']}").json()
    assert session["concurrent"], "remove and coupon should overlap"


def test_bug_switches_change_the_outcome(dash):
    c, _ = dash
    assert c.put("/api/lab/bugs", json={"qty": False}).json() == {"coupon": True, "qty": False, "seat": True, "receipt": True}
    assert c.get("/api/lab/bugs").json()["qty"] is False
    run = c.post("/api/lab/run", json=scenario("qty-removed", noise=0)).json()
    assert not run["crashed"] and run["statuses"][-1] == 404


def test_lab_rejects_bad_steps(dash):
    c, _ = dash
    assert c.post("/api/lab/run", json={"steps": [{"action": "explode"}]}).status_code == 422
    assert c.post("/api/lab/run", json={"steps": []}).status_code == 422


def test_upload_and_delete(dash, tmp_path):
    c, folder = dash
    c.post("/api/lab/run", json=scenario("coupon-simple", noise=3))
    text = (folder / "lab.jsonl").read_text(encoding="utf-8")
    r = c.put("/api/recordings/mine.jsonl", content=text.encode())
    assert r.status_code == 200 and r.json()["sessions"] == 1
    assert c.put("/api/recordings/mine.jsonl", content=text.encode()).status_code == 409
    names = [f["file"] for f in c.get("/api/recordings").json()]
    assert "mine.jsonl" in names
    assert c.delete("/api/recordings/mine.jsonl").json() == {"deleted": "mine.jsonl"}
    assert not (folder / "mine.jsonl").exists()
    assert c.delete("/api/recordings/mine.jsonl").status_code == 404


@pytest.mark.parametrize("name, body", [
    ("bad.txt", b'{"x": 1}'),
    ("..%2Fescape.jsonl", b""),
    ("broken.jsonl", b"not json\n"),
    ("empty.jsonl", b"\n\n"),
])
def test_upload_rejects_bad_files(dash, name, body):
    c, folder = dash
    assert c.put(f"/api/recordings/{name}", content=body).status_code in (404, 405, 422)
    assert not list(folder.glob("*.jsonl"))
