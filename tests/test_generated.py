"""Generated regression tests: they must fail for the right reason and never pass for a wrong one."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import uuid

import pytest
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from examples import shop_app, ticket_app
from ghostbug import Recorder, load_events
from ghostbug.cli import main
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import find_minimal
from ghostbug.replay import Replayer, ReplayTimeout
from ghostbug.testing import Failure, Step, check_fixed, regression_test_source


def run(source, folder):
    """Run a generated file with pytest. Returns "" when it passes, otherwise what it complains about."""
    file = folder / f"test_written_{uuid.uuid4().hex}.py"  # a new name, or Python reuses the module
    file.write_text(source, encoding="utf-8")
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = pytest.main([str(file), "-q", "--import-mode=importlib", "-p", "no:cacheprovider", "--rootdir", str(folder)])
    text = "\n".join(line[1:].strip() for line in out.getvalue().splitlines() if line.startswith("E "))
    return "" if code == 0 else text or out.getvalue()


MODE = {"now": "bug"}


def not_negative(answer):
    return "negative" if answer.path == "/total" and answer.json() < 0 else None


def shop(recorder=None):
    """MODE changes what is wrong with it."""
    mode, app, items = MODE["now"], FastAPI(), []
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), checks=[] if mode == "no check" else [not_negative])

    @app.post("/add")
    def add(x_tenant: str = Header("")):
        if mode == "add broken":
            raise RuntimeError("database is down")
        if mode == "add refuses":
            raise HTTPException(409, "closed")
        items.append(x_tenant)

    if mode != "deleted":
        @app.post("/pay")
        def pay(authorization: str = Header("")):
            if mode == "login broken" or authorization != "Bearer test":
                raise HTTPException(401)
            if mode == "other crash":
                raise ValueError("something else")
            if mode == "hangs":
                import time
                time.sleep(1)
            if mode == "fixed by 404":
                raise HTTPException(404, "cart is empty")
            if mode == "fixed by plain 404":
                raise HTTPException(404)
            if mode != "fixed" and "acme" in items:
                raise ValueError("paid twice")

    @app.get("/total")
    def total():
        return len(items) if mode == "fixed" else -len(items)
    return app


@pytest.fixture
def events():
    """Recorded with a login, a custom header and a needless request."""
    MODE["now"] = "bug"
    rec = Recorder()
    c = TestClient(shop(rec), raise_server_exceptions=False)
    c.post("/add", headers={"X-Tenant": "other"})
    c.post("/add", headers={"X-Tenant": "acme"})
    c.post("/pay", headers={"Authorization": "Bearer test"})
    yield rec.events()
    MODE["now"] = "bug"


@pytest.fixture
def source(events, monkeypatch):
    monkeypatch.setitem(sys.modules, "written_shop", sys.modules[__name__])
    monkeypatch.setenv("SHOP_TOKEN", "Bearer test")
    repro = find_minimal(Replayer(shop, credentials={"authorization": "Bearer test"}), events, verify_runs=2)
    return regression_test_source(repro, "written_shop:shop", credentials={"Authorization": "env:SHOP_TOKEN"})


@pytest.mark.parametrize("mode, complaint", [
    ("bug", "the recorded bug is back: POST /pay fails with ValueError: paid twice"),
    ("fixed", ""),
    ("fixed by 404", ""),
    ("add broken", "set-up step 1 of 2, POST /add, answered RuntimeError: database is down"),
    ("add refuses", "add 409 to the step's ok"),
    ("other crash", "the recorded bug is gone, but POST /pay now fails in another way: ValueError: something else"),
    ("deleted", "HTTP 404: the endpoint was not found"),
    ("fixed by plain 404", "set ok=(404,) in the last step"),
    ("login broken", "HTTP 401: the login was refused"),
])
def test_passes_only_when_fixed(source, tmp_path, mode, complaint):
    MODE["now"] = mode
    said = run(source, tmp_path)
    assert (said == "") == (complaint == "") and complaint in said


def test_what_is_written(source, tmp_path, monkeypatch):
    assert "'x-tenant': 'acme'" in source and "user-agent" not in source
    assert "Bearer test" not in source and "env:SHOP_TOKEN" in source
    MODE["now"] = "fixed"
    monkeypatch.delenv("SHOP_TOKEN")
    assert "this test needs the environment variable SHOP_TOKEN" in run(source, tmp_path)


def test_user_can_accept_an_answer(source, tmp_path):
    MODE["now"] = "add refuses"
    assert run(source.replace("ok=(200,)", "ok=(200, 409)"), tmp_path) == ""


def test_wrong_answer_needs_its_check(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "written_shop", sys.modules[__name__])
    MODE["now"] = "bug"
    rec = Recorder()
    c = TestClient(shop(rec))
    c.post("/add"), c.get("/total")
    text = regression_test_source(find_minimal(Replayer(shop), rec.events(), verify_runs=0), "written_shop:shop")
    try:
        for mode, complaint in [("bug", "the recorded bug is back: GET /total fails with check not_negative: negative"),
                                ("no check", "the check not_negative did not run"), ("fixed", "")]:
            MODE["now"] = mode
            said = run(text, tmp_path)
            assert complaint in said and (said == "") == (complaint == "")
    finally:
        MODE["now"] = "bug"


def test_hanging_app_is_an_error():
    async def app(scope, receive, send):
        import asyncio
        await asyncio.sleep(5 if scope["type"] == "http" else 0)
    with pytest.raises(ReplayTimeout):
        check_fixed(Replayer(lambda: app, timeout=0.2), [Step("GET", "/")], Failure("GET /", "KeyError", 500))


def test_environment_reset_and_clean_up(tmp_path, monkeypatch, events):
    module = tmp_path / "written_env.py"
    module.write_text("""
import os
from fastapi import FastAPI
log = []
def app():
    a = FastAPI()
    log.append(os.environ["DB"])
    a.post("/add")(lambda: None)
    a.post("/pay")(lambda: None)
    return a
def reset():
    log.append("reset")
""")
    monkeypatch.syspath_prepend(str(tmp_path))
    repro = find_minimal(Replayer(shop, credentials={"authorization": "Bearer test"}), events, verify_runs=0)
    text = regression_test_source(repro, "written_env:app", "written_env:reset", environment={"DB": ":memory:"},
                                  test_environment="SQLite in memory")
    assert "Replays against: SQLite in memory." in text
    assert run(text, tmp_path) == ""
    assert sys.modules["written_env"].log == ["reset", ":memory:", "reset"]  # before the replay, and as clean-up


def test_cinema_bug_end_to_end(tmp_path, monkeypatch):
    """The command writes the test; it fails with the bug and passes without it."""
    from tests.test_tickets import race_recording
    target = tmp_path / "t" / "test_seat.py"
    assert main(["minimize", str(race_recording(tmp_path)), "--app", "examples.ticket_app:replay_app",
                 "--emit-test", str(target)]) == 0
    text = target.read_text(encoding="utf-8")
    assert "the recorded bug is back" in run(text, tmp_path)
    ticket_app.BUGS["seat"] = False
    said = run(text, tmp_path)
    assert said == "" or "add 409" in said or "ok=(" in said  # a fix may answer 409 on purpose; then the user says so


def test_old_generated_tests_still_work(monkeypatch):
    """Tests written by earlier versions stay valid."""
    from ghostbug.cli import import_target
    from ghostbug.replay import RecordedRequest
    reqs = [RecordedRequest(seq=i, trace_id="t", method="POST", path=f"/cart/a/{p}", query="", headers={}, body=json.dumps(b).encode())
            for i, (p, b) in enumerate([("add", {"item": "pen"}), ("coupon", {"code": "SAVE50"})])]
    result = Replayer(import_target("examples.shop_app:replay_app"), reset=shop_app.carts.clear, match="legacy").replay(
        reqs, Failure("POST /cart/a/checkout", "AssertionError", 500))
    assert not result.reproduced
