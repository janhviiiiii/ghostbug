"""Investigation settings, saved investigations and reports, and the live event stream."""

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from examples import lab, shop_app
from ghostbug.dashboard.server import create_dashboard_app

QTY = next(p for p in lab.PRESETS if p["id"] == "qty-removed")


def make(folder):
    return TestClient(create_dashboard_app(
        folder, app_factory=shop_app.replay_app, reset=shop_app.carts.clear, verify_runs=3,
        app_target="examples.shop_app:replay_app", routers=[lab.router], cache_salt=lab.cache_salt,
    ))


def record(c, noise=10):
    body = {"steps": QTY["steps"], "noise": noise, "seed": 3, "slow_inventory": False}
    return c.post("/api/lab/run", json=body).json()


@pytest.fixture
def dash(tmp_path):
    return make(tmp_path), tmp_path


def test_settings_are_used_and_validated(dash):
    c, _ = dash
    run = record(c)
    url = f"/api/recordings/lab.jsonl/sessions/{run['session']}/analyze"
    a = c.post(url, json={"verify_runs": 7, "max_orders": 5}).json()
    assert a["verification"]["runs"] == 7
    assert a["saved"]["settings"] == {"verify_runs": 7, "max_orders": 5, "runs_per_test": 1, "min_hits": 1,
                                          "match": "strict", "strategy": "guided"}
    assert c.post(url, json={"runs_per_test": 1, "min_hits": 3}).status_code == 422
    assert c.post(url, json={"verify_runs": -1}).status_code == 422
    # no body: server defaults
    assert c.post(url).json()["verification"]["runs"] == 3


def test_investigation_is_saved_and_survives_restart(dash):
    c, folder = dash
    run = record(c)
    base = f"/api/recordings/lab.jsonl/sessions/{run['session']}"
    assert c.get(f"{base}/analysis").status_code == 404
    first = c.post(f"{base}/analyze").json()
    assert (folder / ".ghostbug" / f"lab.jsonl.{run['session']}.json").is_file()

    fresh = make(folder)  # a new server over the same folder
    again = fresh.get(f"{base}/analysis").json()
    assert again["minimal"] == first["minimal"] and again["saved"]["analyzed_at"]
    row = fresh.get("/api/recordings").json()[0]["sessions"][run["session"]]
    assert row["investigated"]["to"] == len(first["minimal"])


def test_saved_investigation_still_matches_after_file_grows(dash):
    c, _ = dash
    run = record(c)
    c.post(f"/api/recordings/lab.jsonl/sessions/{run['session']}/analyze")
    record(c)  # appends a new session to lab.jsonl
    assert c.get(f"/api/recordings/lab.jsonl/sessions/{run['session']}/analysis").status_code == 200


def test_reports_download(dash):
    c, _ = dash
    run = record(c)
    base = f"/api/recordings/lab.jsonl/sessions/{run['session']}"
    assert c.get(f"{base}/report").status_code == 404
    c.post(f"{base}/analyze")
    md = c.get(f"{base}/report?fmt=md")
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert "## Steps to reproduce" in md.text and "KeyError" in md.text and "def test_" in md.text
    page = c.get(f"{base}/report?fmt=html").text
    assert page.startswith("<!DOCTYPE html>") and "<h2>Steps to reproduce</h2>" in page and "<ol>" in page
    assert c.get(f"{base}/report?fmt=pdf").status_code == 422


def test_delete_removes_saved_investigations(dash):
    c, folder = dash
    run = record(c)
    c.post(f"/api/recordings/lab.jsonl/sessions/{run['session']}/analyze")
    c.delete("/api/recordings/lab.jsonl")
    assert not list((folder / ".ghostbug").glob("lab.jsonl.*"))


def test_live_stream_reports_new_events(dash):
    c, _ = dash

    def later():
        time.sleep(0.4)
        record(c, noise=2)

    threading.Thread(target=later).start()
    with c.stream("GET", "/api/live/lab.jsonl?max_seconds=2.5") as res:
        text = "".join(res.iter_text())
    assert text.startswith("event: hello")
    assert "event: session" in text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith("data: {\"kind\"")]
    kinds = {e["kind"] for e in events}
    assert {"request", "response", "exception"} <= kinds
    assert all(e["session"] == 0 for e in events)
    assert any(e.get("type") == "KeyError" for e in events)


def test_live_rejects_bad_names(dash):
    c, _ = dash
    assert c.get("/api/live/notes.txt?max_seconds=0.1").status_code == 404


def test_lab_live_run_in_background(dash):
    c, folder = dash
    body = {"steps": QTY["steps"], "noise": 4, "seed": 3, "slow_inventory": False}
    started = c.post("/api/lab/live?pace=0.02", json=body).json()
    assert started["file"] == "live.jsonl"
    assert c.post("/api/lab/live?pace=0.02", json=body).status_code == 409
    for _ in range(100):
        if not c.get("/api/lab/live").json()["running"]:
            break
        time.sleep(0.05)
    state = c.get("/api/lab/live").json()
    assert not state["running"] and state["last"]["crashed"]
    assert (folder / "live.jsonl").is_file()
