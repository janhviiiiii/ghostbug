"""Apps from other projects: ghostbug.toml, the child process, startup code, credentials, server-made ids."""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from ghostbug import EventKind, Recorder, load_events, split_sessions
from ghostbug.cli import main
from ghostbug.config import ConfigError, app_version, load_config
from ghostbug.dashboard.server import TargetApp, create_dashboard_app
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.process import ProcessReplayer
from ghostbug.replay import Failure, RecordedRequest, Replayer, ReplayError, ReplayTimeout, requests_from_events
from ghostbug.rewrite import IdMap, ids_in

APP = '''
import os, time
from contextlib import asynccontextmanager
from fastapi import FastAPI, Header, HTTPException, Request
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug import Recorder

seen = []

@asynccontextmanager
async def lifespan(app):
    app.state.stock = {"pen": 1}
    yield

def create_app(recorder=None):
    print("this goes to standard output")
    app = FastAPI(lifespan=lifespan)
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder("rec.jsonl", app="shop", version="1.0"))

    @app.post("/buy")
    async def buy(request: Request, authorization: str = Header("")):
        if authorization != "Bearer " + os.environ.get("TOKEN", "real"):
            raise HTTPException(401)
        request.app.state.stock["pen"] -= 1

    @app.get("/stock")
    async def stock(request: Request):
        assert request.app.state.stock["pen"] >= 0, "sold too many"

    @app.get("/variable/{name}")
    async def variable(name: str):
        return os.environ.get(name)

    @app.get("/seen")
    async def count():
        seen.append(1)
        return len(seen)

    @app.get("/block")
    async def block():
        time.sleep(30)

    @app.get("/die")
    async def die():
        print("last words")
        os._exit(7)
    return app

def broken():
    raise RuntimeError("no database here")

def clear():
    seen.clear()
'''

TOML = '''
[app.shop]
factory = "shopapp:create_app"
version = "1.0"
{app}
[app.shop.replay]
test_environment = "a dictionary"
environment = {{ TOKEN = "test" }}
credentials = {{ Authorization = "Bearer test" }}
timeout_seconds = 1
{replay}
'''


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A folder with an app and its ghostbug.toml; the tests run from there."""
    (tmp_path / "shopapp.py").write_text(APP)
    monkeypatch.chdir(tmp_path)

    def write(app="", replay=""):
        (tmp_path / "ghostbug.toml").write_text(TOML.format(app=app, replay=replay))
        return load_config(tmp_path / "ghostbug.toml")["shop"]
    write()
    return write


def get(path, **kw):
    return RecordedRequest(seq=1, trace_id="t", method="GET", path=path, query="", headers={}, body=b"", **kw)


def answer(replayer, path):
    return json.loads(replayer.replay([get(path)]).steps[-1].body)


def record_shop(tmp_path):
    """Two pens are sold although there is one. The login is removed from the recording."""
    space: dict = {}
    exec(compile(APP, str(tmp_path / "shopapp.py"), "exec"), space)
    with TestClient(space["create_app"](), raise_server_exceptions=False) as c:
        c.get("/seen")
        for _ in range(3):
            assert c.post("/buy", headers={"Authorization": "Bearer real"}).status_code == 200
        c.get("/seen")
        assert c.get("/stock").status_code == 500
    return tmp_path / "rec.jsonl"


# ---------------------------------------------------------------- the child process


def test_command_line_finds_the_app_by_itself(project, tmp_path, capsys):
    rec = record_shop(tmp_path)
    assert main(["minimize", str(rec)]) == 0
    out = capsys.readouterr().out
    assert "app: shop 1.0, test environment: a dictionary" in out
    assert "5 -> 3 requests" in out or "6 -> 3 requests" in out
    assert main(["replay", str(rec), "--app", "shop", "--runs", "2"]) == 0
    assert main(["orders", str(rec), "--app", "library"]) == 2
    assert "does not describe the app 'library'; it has: shop" in capsys.readouterr().out


def test_in_process_and_child_process_agree(project, tmp_path):
    events = load_events(record_shop(tmp_path))
    with ProcessReplayer(project()) as child:
        a = find_minimal(child, events, verify_runs=3)
    space: dict = {}
    exec(compile(APP.replace('"real"', '"test"'), str(tmp_path / "shopapp.py"), "exec"), space)
    b = find_minimal(Replayer(space["create_app"], credentials={"authorization": "Bearer test"}), events, verify_runs=3)
    assert [r.seq for r in a.minimal] == [r.seq for r in b.minimal] and len(a.minimal) == 3
    assert a.verification.rate == b.verification.rate == 1 and a.crash.message == b.crash.message


def test_shell_variables_do_not_reach_the_app(project, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://production")
    monkeypatch.setenv("WANTED", "yes")
    with ProcessReplayer(project(replay='pass_environment = ["WANTED"]')) as r:
        assert answer(r, "/variable/DATABASE_URL") is None
        assert answer(r, "/variable/WANTED") == "yes" and answer(r, "/variable/TOKEN") == "test"


def test_memory_is_kept_reset_or_fresh(project):
    for settings, want in (({}, [1, 2]), ({"app": 'reset = "shopapp:clear"'}, [1, 1]),
                           ({"replay": "fresh_process = true"}, [1, 1])):
        with ProcessReplayer(project(**settings)) as r:
            assert [answer(r, "/seen"), answer(r, "/seen")] == want


def test_app_that_blocks_is_stopped_and_the_next_replay_works(project):
    with ProcessReplayer(project()) as r:
        start = time.monotonic()
        with pytest.raises(ReplayTimeout, match="GET /block did not finish within 1 s"):
            r.replay([get("/block")])
        assert time.monotonic() - start < 15
        assert answer(r, "/seen") == 1


def test_app_that_dies_is_explained(project):
    with ProcessReplayer(project()) as r:
        with pytest.raises(ReplayError, match=r"(?s)ended by itself \(exit code 7\).*") as e:
            r.replay([get("/die")])
        assert "standard output" in str(e.value)
        assert answer(r, "/seen") == 1


def test_edited_code_is_loaded_anew(project, tmp_path):
    app = project()
    with ProcessReplayer(app) as r:
        assert answer(r, "/seen") == 1
    (tmp_path / "shopapp.py").write_text(APP.replace("return len(seen)", "return 'edited'"))
    with ProcessReplayer(app) as r:
        assert answer(r, "/seen") == "edited"


# ---------------------------------------------------------------- explaining what is wrong


def test_check(project, tmp_path, capsys):
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert out.count("ok  ") == 5 and "FAIL" not in out
    for settings, want in [
        ({"app": 'reset = "shopapp:nothing"'}, "cannot load reset shopapp:nothing: AttributeError"),
        ({"app": 'python = "no/python"'}, "cannot start"),
    ]:
        project(**settings)
        assert main(["check", "shop"]) == 1 and want in capsys.readouterr().out
    text = (tmp_path / "ghostbug.toml").read_text().replace('python = "no/python"', "")
    (tmp_path / "ghostbug.toml").write_text(text.replace(":create_app", ":broken"))
    assert main(["check"]) == 1
    out = capsys.readouterr().out
    assert "the app could not be built: RuntimeError: no database here" in out and "in broken: raise RuntimeError" in out


def test_check_without_ghostbug_in_the_environment(project, tmp_path, capsys):
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", "bare"], cwd=tmp_path, check=True)
    folder = "Scripts/python.exe" if (tmp_path / "bare" / "Scripts").exists() else "bin/python"
    project(app=f'python = "bare/{folder}"')
    assert main(["check"]) == 1
    assert "ghostbug is not installed in the app's environment" in capsys.readouterr().out


def test_replay_needs_a_named_test_environment(project, tmp_path, capsys):
    rec = record_shop(tmp_path)
    (tmp_path / "ghostbug.toml").write_text('[app.shop]\nfactory = "shopapp:create_app"\n')
    assert main(["minimize", str(rec)]) == 2
    assert "runs its recorded writes again" in capsys.readouterr().out


@pytest.mark.parametrize("text, want", [
    ("[app.a]\nfactory = 'x'", "needs factory"),
    ("[app.a]\nfactory = 'x:y'\nresett = 'z'", "no setting 'resett'. It knows: factory, reset"),
    ("[app.a]\nfactory = 'x:y'\n[app.a.replay]\nenvironment = { PORT = 5 }", "must be text in quotes"),
    ("[app.a]\nfactory = 'x:y'\n[app.a.replay]\ntimeout_seconds = true", "wrong type"),
    ("[app.a", "not valid TOML"),
    ("factory = 'x:y'", "tables called"),
])
def test_mistakes_in_the_file(tmp_path, text, want):
    (tmp_path / "ghostbug.toml").write_text(text)
    with pytest.raises(ConfigError, match=want):
        load_config(tmp_path / "ghostbug.toml")


def test_missing_secret_variable(project, monkeypatch):
    monkeypatch.delenv("NO_SUCH", raising=False)
    app = project()
    object.__setattr__(app, "credentials", {"Authorization": "env:NO_SUCH"})
    with pytest.raises(ConfigError, match="needs the environment variable NO_SUCH"):
        ProcessReplayer(app)


# ---------------------------------------------------------------- what a recording says about its app


def test_recording_names_app_version_and_session(tmp_path):
    path = tmp_path / "r.jsonl"
    with Recorder(path, app="shop", version="2", max_bytes=600) as rec:
        for i in range(6):
            rec.record("custom", "n", {"i": i})
    files = sorted(tmp_path.glob("*.jsonl"))
    assert len(files) > 1
    for f in files:
        events = load_events(f)
        assert [e.app for e in events[:2]] == [{"name": "shop", "version": "2"}, None][:len(events)]
        assert events[0].session == rec.session


def test_two_processes_in_one_file_are_two_sessions(tmp_path):
    path = tmp_path / "r.jsonl"
    a, b = Recorder(path), Recorder(path)
    for i in range(3):
        a.record("custom", "a")
        b.record("custom", "b")
    a.close(), b.close()
    assert [[e.name for e in s] for s in split_sessions(load_events(path))] == [["a"] * 3, ["b"] * 3]


def test_git_version(tmp_path):
    def git(*a):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=tmp_path, check=True,
                       capture_output=True)
    assert app_version("git", tmp_path) is None and app_version("1.2") == "1.2" and app_version(None) is None
    git("init")
    (tmp_path / "a.py").write_text("1")
    git("add", ".")
    git("commit", "-m", "x")
    clean = app_version("git", tmp_path)
    (tmp_path / "a.py").write_text("2")
    changed = app_version("git", tmp_path)
    (tmp_path / "a.py").write_text("3")
    assert changed.startswith(clean + "+") and app_version("git", tmp_path) not in (clean, changed)


def test_dashboard_uses_the_recorded_name_and_notices_a_new_version(project, tmp_path):
    (tmp_path / "any-name.jsonl").write_bytes(record_shop(tmp_path).read_bytes())

    def client(version):
        app = project()
        object.__setattr__(app, "version", version)
        return TestClient(create_dashboard_app(tmp_path, lambda: 1 / 0, extra_apps=[TargetApp.from_config(app)]))
    c = client("1.0")
    row = next(x for x in c.get("/api/recordings").json() if x["file"] == "any-name.jsonl")
    assert row["app"] == "shopapp:create_app" and row["sessions"][0]["app"] == {"name": "shop", "version": "1.0"}
    url = "/api/recordings/any-name.jsonl/sessions/0"
    assert len(c.post(f"{url}/analyze").json()["minimal"]) == 3
    assert c.get(f"{url}/analysis").json()["app_changed_to"] is None
    assert client("1.1").get(f"{url}/analysis").json()["app_changed_to"] == "1.1"


# ---------------------------------------------------------------- startup code


def started(fail=False, recorder=None):
    log = []

    @asynccontextmanager
    async def lifespan(app):
        if fail:
            raise OSError("cannot reach the database")
        log.append("start")
        yield {"shared": "state"}
        log.append("stop")

    def factory(recorder=None):
        app = FastAPI(lifespan=lifespan)

        @app.get("/")
        def index(request: Request):
            return request.state.shared
        return app
    return factory, log


def test_startup_and_shutdown_code_runs():
    factory, log = started()
    result = Replayer(factory).replay([get("/"), get("/")])
    assert [s.body for s in result.steps] == [b'"state"'] * 2 and log == ["start", "stop"]


def test_failing_startup_code_is_reported():
    with pytest.raises(ReplayError, match="startup code failed: OSError: cannot reach the database"):
        Replayer(started(fail=True)[0]).replay([get("/")])


def test_plain_asgi_app_without_lifespan():
    async def app(scope, receive, send):
        assert scope["type"] == "http"
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    assert Replayer(lambda: app).replay([get("/")]).steps[0].status == 204


# ---------------------------------------------------------------- credentials


def test_credentials_go_only_where_a_secret_was_removed():
    seen = []

    def bank(recorder=None):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.post("/pay")
        async def pay(request: Request):
            body = await request.body()
            seen.append((request.headers.get("x-api-key"), request.url.query, body.decode()))
            if b"4321" in body:
                raise KeyError("account")
        return app
    rec = Recorder()
    c = TestClient(bank(rec), raise_server_exceptions=False)
    c.post("/pay?x=1", content=b"hello")
    c.post("/pay?token=abc", json={"who": {"pin": "4321"}}, headers={"X-Api-Key": "real-key"})
    seen.clear()
    r = Replayer(bank, credentials={"X-API-Key": "test-key", "pin": "4321", "token": "t k"})
    assert r.replay_events(rec.events()).reproduced
    assert seen == [(None, "x=1", "hello"), ("test-key", "token=t+k", '{"who": {"pin": "4321"}}')]
    assert r.missing_secrets(requests_from_events(rec.events())) == []
    with pytest.raises(NotReproducible, match=r"removed from the recording \(query:token\)"):
        find_minimal(Replayer(bank, credentials={"X-API-Key": "test-key", "pin": "0000"}), rec.events())


# ---------------------------------------------------------------- ids made by the server


def orders(new_id):
    def factory(recorder=None):
        app, all_orders = FastAPI(), {}
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.post("/orders")
        def create():
            i = new_id(all_orders)
            all_orders[str(i)] = None
            return {"order": {"id": i}, "access_token": "hide me"}

        @app.post("/pay")
        async def pay(request: Request):
            order = str((await request.json())["order_id"])
            if order not in all_orders:
                raise HTTPException(404)
            all_orders[order] = "paid"

        @app.get("/orders/{i}")
        def read(i: str):
            if i not in all_orders:
                raise HTTPException(404)
            assert all_orders[i] != "paid", "paid orders cannot be shown"
        return app
    return factory


@pytest.mark.parametrize("new_id", [lambda known: len(known) + 1, lambda known: uuid.uuid4().hex])
def test_new_ids_are_translated(new_id):
    rec = Recorder()
    factory = orders(new_id)
    c = TestClient(factory(rec), raise_server_exceptions=False)
    for _ in range(5):
        i = c.post("/orders").json()["order"]["id"]
    c.post("/pay", json={"order_id": i, "amount": 5})
    c.get(f"/orders/{i}")
    ids = [e.payload.get("ids") for e in rec.events() if e.kind is EventKind.RESPONSE]
    assert ids[4] == {"order.id": i} and "hide me" not in str(rec.events())
    r = find_minimal(Replayer(factory), rec.events(), verify_runs=2)
    assert [x.name for x in r.minimal] == ["POST /orders", "POST /pay", f"GET /orders/{i}"] and r.verification.rate == 1


def req(path, body=b"", query="", kind="application/json", ids=None):
    return RecordedRequest(seq=1, trace_id="t", method="POST", path=path, query=query, headers={"content-type": kind},
                           body=body, recorded_ids=ids or {})


def test_small_ids_stay_within_their_kind():
    m = IdMap()
    m.learn(req("/boxes", ids={"id": 8}), b'{"id": 1}')
    sent = m.apply(req("/boxes/8/users/8", b'{"box_id": 8, "userId": 8, "count": 8, "boxIds": [8, 9]}', "box_id=8&n=8"))
    assert sent.path == "/boxes/1/users/8" and sent.query == "box_id=1&n=8"
    assert json.loads(sent.body) == {"box_id": 1, "userId": 8, "count": 8, "boxIds": [1, 9]}
    assert m.apply(req("/pay", b"box_id=8&x=a+b", kind="application/x-www-form-urlencoded")).body == b"box_id=1&x=a+b"


def test_untouched_requests_stay_byte_for_byte():
    m = IdMap()
    m.learn(req("/boxes", ids={"id": 8}), b'{"id": 1}')
    raw = b'{ "a" : 1.0 }'
    assert m.apply(req("/a%20b//c/", raw, "q=%41&&x")) == req("/a%20b//c/", raw, "q=%41&&x")
    assert m.apply(req("/x", b"\xff\x00")).body == b"\xff\x00"


def test_ids_in_odd_answers():
    assert ids_in(b"not json") == ids_in(b"5") == ids_in(b'{"id": null, "idea": 4, "paid": 3, "id2": 1}') == {}
    assert ids_in(b'[{"id": 1}, {"bookId": "x"}]') == {"[0].id": 1, "[1].bookId": "x"}
    assert len(ids_in(json.dumps([{"id": i} for i in range(500)]).encode())) == 50


def test_failure_travels_to_the_child(project):
    with ProcessReplayer(project(), match="flexible") as r:
        result = r.replay([get("/stock")], Failure("GET /stock", "AssertionError", 500, "x", (("a", "b", "c"),)))
        assert not result.reproduced and result.steps[0].status == 200
