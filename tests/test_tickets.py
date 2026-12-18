"""The second demo app (cinema tickets on SQLite): GhostBug on an app it was not written around."""

import random
import sqlite3

import pytest
from fastapi.testclient import TestClient

from examples import lab, shop_app, ticket_app, ticket_client
from ghostbug import Recorder
from ghostbug.cli import main
from ghostbug.dashboard.server import TargetApp, create_dashboard_app
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.recorder import load_events
from ghostbug.replay import Replayer

PRESET = {p["id"]: p for p in lab.PRESETS}


@pytest.fixture
def cinema(tmp_path):
    """A client for the app on a real database file."""
    app = ticket_app.create_app(Recorder(), db_path=tmp_path / "tickets.db")
    yield TestClient(app, raise_server_exceptions=False)
    app.state.database.close()


def select(c, user, seat="A1"):
    return c.post(f"/tickets/{user}/select", json={"seat": seat}).status_code


def confirm(c, user):
    return c.post(f"/tickets/{user}/confirm").status_code


def race_recording(folder, name="tickets.jsonl"):
    """Record busy traffic with the race for seat A1 in it."""
    ticket_app.PAYMENT_LATENCY = 0.25
    with Recorder(folder / name) as rec:
        app = ticket_app.create_app(rec, db_path=folder / "tickets.db")
        status = ticket_client.drive(TestClient(app, raise_server_exceptions=False))
        app.state.database.close()
    ticket_app.PAYMENT_LATENCY = 0.0
    assert status == 500
    return folder / name


def test_booking_is_stored_in_the_database(cinema, tmp_path):
    assert select(cinema, "priya") == 200 and confirm(cinema, "priya") == 200
    db = sqlite3.connect(tmp_path / "tickets.db")
    try:
        assert db.execute("SELECT user, seat FROM bookings").fetchall() == [("priya", "A1")]
    finally:
        db.close()
    assert "A1" not in cinema.get("/seats").json()["free"]
    assert select(cinema, "karan") == 409


def test_seat_bug_crashes_and_rolls_back(cinema):
    select(cinema, "priya"), select(cinema, "karan")
    assert confirm(cinema, "priya") == 200
    assert confirm(cinema, "karan") == 500
    assert cinema.get("/tickets/karan/receipt").status_code == 404  # nothing half-written


def test_seat_fixed_returns_409(cinema):
    ticket_app.BUGS["seat"] = False
    select(cinema, "priya"), select(cinema, "karan")
    assert (confirm(cinema, "priya"), confirm(cinema, "karan")) == (200, 409)


def test_receipt_bug_and_fix(cinema):
    select(cinema, "priya"), confirm(cinema, "priya")
    assert cinema.get("/tickets/priya/receipt").json() == {"seat": "A1", "amount": 200}
    assert cinema.post("/tickets/priya/cancel").status_code == 200
    assert cinema.get("/tickets/priya/receipt").status_code == 500
    ticket_app.BUGS["receipt"] = False
    assert cinema.get("/tickets/priya/receipt").json()["note"] == "booking cancelled"


@pytest.mark.parametrize("seed", range(5))
def test_noise_never_crashes(cinema, seed):
    class Checked:
        def post(self, *a, **kw):
            assert cinema.post(*a, **kw).status_code < 500

        def get(self, *a, **kw):
            assert cinema.get(*a, **kw).status_code < 500

    ticket_client.noise(Checked(), random.Random(seed), 120)


def test_race_is_hidden_then_found_and_shrunk(tmp_path):
    events = load_events(race_recording(tmp_path))
    repro = find_minimal(Replayer(ticket_app.replay_app), events, verify_runs=10)
    assert repro.expected.exception_type == "IntegrityError"
    assert not repro.recorded_order_fails
    assert [r.name for r in repro.minimal] == [
        "POST /tickets/priya/select",
        "POST /tickets/karan/select",
        "POST /tickets/priya/confirm",
        "POST /tickets/karan/confirm",
    ]
    assert repro.verification.rate == 1.0


def test_race_is_gone_once_fixed(tmp_path):
    events = load_events(race_recording(tmp_path))
    ticket_app.BUGS["seat"] = False
    with pytest.raises(NotReproducible):
        find_minimal(Replayer(ticket_app.replay_app), events)


def test_command_line_needs_no_reset(tmp_path, capsys):
    path = race_recording(tmp_path)
    code = main(["minimize", str(path), "--app", "examples.ticket_app:replay_app", "--emit-test", str(tmp_path / "test_seat.py")])
    assert code == 0
    assert "IntegrityError" in capsys.readouterr().out
    assert "examples.ticket_app:replay_app" in (tmp_path / "test_seat.py").read_text(encoding="utf-8")


@pytest.fixture
def dash(tmp_path):
    """One dashboard for both apps."""
    app = create_dashboard_app(
        tmp_path, app_factory=shop_app.replay_app, reset=shop_app.carts.clear, app_target="examples.shop_app:replay_app",
        verify_runs=3, routers=[lab.router], cache_salt=lab.cache_salt,
        extra_apps=[TargetApp(ticket_app.replay_app, target="examples.ticket_app:replay_app", pattern="tickets*.jsonl")],
    )
    return TestClient(app)


def run_preset(c, preset_id, **over):
    p = PRESET[preset_id]
    body = {k: p[k] for k in ("app", "steps", "noise", "seed", "slow_inventory")}
    return c.post("/api/lab/run", json={**body, **over}).json()


def test_dashboard_replays_each_recording_against_its_own_app(dash):
    for preset, file, error in (("seat-race", "tickets-lab.jsonl", "IntegrityError"), ("coupon-simple", "lab.jsonl", "AssertionError")):
        run = run_preset(dash, preset, noise=10)
        assert run["crashed"] and run["file"] == file
        session = f"/api/recordings/{file}/sessions/{run['session']}"
        assert dash.get(session).json()["failure"]["exception_type"] == error
        assert dash.post(f"{session}/analyze").json()["verification"]["rate"] == 1.0
    apps = {r["file"]: r["app"] for r in dash.get("/api/recordings").json()}
    assert apps == {"tickets-lab.jsonl": "examples.ticket_app:replay_app", "lab.jsonl": "examples.shop_app:replay_app"}


def test_receipt_needs_all_four_requests(dash):
    run = run_preset(dash, "receipt-cancelled")
    result = dash.post(f"/api/recordings/{run['file']}/sessions/{run['session']}/analyze").json()
    assert result["recorded_order_fails"] and result["ddmin"]["to"] == 4
    assert "examples.ticket_app:replay_app" in result["regression_test"]


def test_healthy_booking_does_not_crash(dash):
    assert not run_preset(dash, "healthy-tickets")["crashed"]


def test_actions_must_belong_to_the_app(dash):
    body = {"app": "tickets", "steps": [{"action": "checkout"}]}
    assert dash.post("/api/lab/run", json=body).status_code == 422


def test_only_app_for_leaves_other_files_browsable(tmp_path):
    target = TargetApp(ticket_app.replay_app, pattern="tickets*.jsonl")
    c = TestClient(create_dashboard_app(tmp_path, extra_apps=[target], routers=[lab.router]))
    run = run_preset(c, "coupon-simple", noise=0)
    assert c.post(f"/api/recordings/{run['file']}/sessions/0/analyze").status_code == 409
