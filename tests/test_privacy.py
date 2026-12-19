"""Privacy and security: what is stored, how long, and who may look at it. All secrets here are made up."""

from __future__ import annotations

import json
import os
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from examples import shop_app
from ghostbug import Recorder, record_event
from ghostbug.cli import main
from ghostbug.dashboard import server
from ghostbug.dashboard.server import create_dashboard_app
from ghostbug.integrations.fastapi import GhostBugMiddleware
from ghostbug.minimize import NotReproducible, find_minimal
from ghostbug.privacy import Redactor, RequestRedaction
from ghostbug.replay import IncompleteRecording, Replayer, requests_from_events


def echo(recorder=None, **options):
    app = FastAPI()
    app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder(), **options)

    @app.post("/ok")
    async def ok(request: Request):
        return len(await request.body())

    @app.post("/login")
    async def login(request: Request):
        body = await request.json()
        record_event("login", user=body.get("user"), password=body["password"], note=f"tried {body['password']}")
        raise ValueError(f"cannot log in with {body['password']}")

    return app


def stored(path="/ok", options=None, **request):
    rec = Recorder()
    TestClient(echo(rec, **(options or {})), raise_server_exceptions=False).post(path, **request)
    return rec.events()


def text_of(events):
    return json.dumps([e.to_dict() for e in events])


# ---------------------------------------------------------------- names


@pytest.mark.parametrize("name", ["password", "userPassword", "new_password", "X-Auth-Token", "api_key", "apiKey",
                                  "client-secret", "Cookie", "PIN", "cvv", "refresh_token", "Proxy-Authorization"])
def test_secret_names(name):
    assert Redactor().is_secret(name)


@pytest.mark.parametrize("name", ["shipping", "author", "item", "spinner", "user", "code", "seat", "inside"])
def test_ordinary_names(name):
    assert not Redactor().is_secret(name)


def test_names_can_be_added_and_taken_out():
    r = Redactor(fields=["phone*"], keep=["max_tokens", "authorization"])
    assert r.is_secret("phoneNumber") and r.is_secret("access_token")
    assert not r.is_secret("max_tokens") and not r.is_secret("Authorization")
    assert Redactor(fields=["token"], keep=["token"]).is_secret("token")  # adding wins


# ---------------------------------------------------------------- requests


def test_headers_query_and_nested_json():
    events = stored("/ok?api_key=QUERYSECRET&page=2", headers={"X-Auth-Token": "HEADERSECRET", "X-Tenant": "acme"},
                    json={"user": {"name": "asha", "password": "BODYSECRET"}, "cards": [{"cvv": 123, "n": 1}],
                          "remember_token": True, "tokens": {"a": "NESTEDSECRET"}})
    text = text_of(events)
    for secret in ("QUERYSECRET", "HEADERSECRET", "BODYSECRET", "NESTEDSECRET"):
        assert secret not in text
    p = events[0].payload
    assert p["query"] == "api_key=[redacted]&page=2" and p["headers"]["x-tenant"] == "acme"
    assert json.loads(p["body"]) == {"user": {"name": "asha", "password": "[redacted]"},
                                     "cards": [{"cvv": "[redacted]", "n": 1}], "remember_token": True,
                                     "tokens": "[redacted]"}
    assert p["redacted"] == ["header:x-auth-token", "query:api_key", "body:user.password", "body:cards[].cvv", "body:tokens"]


def test_body_without_secrets_is_stored_byte_for_byte():
    raw = b'{ "item" : "pen",  "price": 1.50, "city": "P\xc3\xbane" }'
    p = stored(content=raw, headers={"content-type": "application/json"})[0].payload
    assert p["body"].encode() == raw and "redacted" not in p


def test_form_and_multipart():
    p = stored(data={"user": "asha", "password": "FORM SECRET"})[0].payload
    assert p["body"] == "user=asha&password=[redacted]"
    p = stored(data={"user": "asha", "password": "FORM\r\nSECRET"}, files={"photo": ("a.txt", b"pixels")})[0].payload
    assert "SECRET" not in p["body"] and "asha" in p["body"] and "pixels" in p["body"]
    assert p["redacted"] == ["body:password"]


def test_cut_and_broken_bodies_are_cleaned_too():
    p = stored(content=b'{"password": "CUT SECRET", "x": "' + b"y" * 100, options={"max_body_bytes": 24})[0].payload
    assert p["body_truncated"] and "SECRET" not in p["body"] and "CUT" not in p["body"]
    assert p["redacted"] == ["body:(text)"]


def test_secret_is_also_removed_from_message_traceback_and_events():
    events = stored("/login", json={"user": "asha", "password": "hunter2"})
    assert "hunter2" not in text_of(events)
    custom, crash = events[1].payload, events[2].payload
    assert custom == {"user": "asha", "password": "[redacted]", "note": "tried [redacted]"}
    assert crash["message"] == "cannot log in with [redacted]"
    assert "raise ValueError(f\"cannot log in with {body['password']}\")" in crash["traceback"]  # code stays


def test_own_rules_reach_every_place():
    rec = Recorder()
    app = echo(rec, redact_fields=["phone"], keep_fields=["password"], redact_headers=["x-tenant"])
    TestClient(app, raise_server_exceptions=False).post(
        "/login", json={"password": "open", "phone": "9800011122"}, headers={"X-Tenant": "acme-ltd"})
    text = text_of(rec.events())
    assert "9800011122" not in text and "acme-ltd" not in text and "cannot log in with open" in text


@pytest.mark.parametrize("text, want", [
    ("Authorization: Bearer abc123.def-456", "Authorization: [redacted]"),
    ("used Bearer abc123def456 today", "used Bearer [redacted] today"),
    ("ValueError: password=abc; user=ravi", "ValueError: password=[redacted]; user=ravi"),
    ("postgres://app:s3cret@db/shop", "postgres://app:[redacted]@db/shop"),
    ("jwt eyJhbGciOi.eyJzdWIi.c2ln bad", "jwt [redacted] bad"),
    ("card 4111 1111 1111 1111 refused", "card [redacted] refused"),
    ("order 4111111111111112 refused", "order 4111111111111112 refused"),
    ("basic authentication needed; total: -5", "basic authentication needed; total: -5"),
    ("{'api_key': 'k-1 2', 'item': 'pen'}", "{'api_key': [redacted], 'item': 'pen'}"),
])
def test_free_text(text, want):
    r = Redactor()
    assert r.text(text) == want and r.text(want) == want


def test_short_values_do_not_ruin_messages():
    r = RequestRedaction(Redactor())
    r.value({"pin": "12"})
    assert r.text("12 items in cart 12") == "12 items in cart 12"


def test_long_text_is_fast():
    start = time.perf_counter()
    Redactor().text("a" * 200_000 + " " + "1" * 200_000 + "=" * 50_000)
    assert time.perf_counter() - start < 2


def test_cleaning_never_breaks_the_app(monkeypatch, caplog):
    monkeypatch.setattr(RequestRedaction, "header", lambda *a, **k: 1 / 0)
    rec = Recorder()
    r = TestClient(echo(rec)).post("/ok", content=b"SECRET")
    p = rec.events()[0].payload
    assert r.status_code == 200 and "SECRET" not in text_of(rec.events()) and "could not be cleaned" in caplog.text
    assert p["path"] == "/ok"
    with pytest.raises(IncompleteRecording):
        Replayer(echo).replay(requests_from_events(rec.events()))


def test_large_upload_reaches_the_app_whole():
    rec = Recorder()
    body = b"x" * 300_000
    r = TestClient(echo(rec, max_body_bytes=1000)).post("/ok", content=iter([body[:100_000], body[100_000:]]))
    assert r.json() == 300_000
    p = rec.events()[0].payload
    assert len(p["body"]) == 1000 and p["body_truncated"]


# ---------------------------------------------------------------- replay


def test_crash_with_a_removed_secret_still_matches():
    events = stored("/login", json={"user": "asha", "password": "hunter2"})
    assert find_minimal(Replayer(echo), events, verify_runs=2).verification.rate == 1


def test_replay_explains_removed_secrets():
    def bank(recorder=None):
        app = FastAPI()
        app.add_middleware(GhostBugMiddleware, recorder=recorder or Recorder())

        @app.post("/pay")
        async def pay(request: Request):
            if (await request.json())["pin"] == "0000":
                raise KeyError("account")
        return app
    rec = Recorder()
    TestClient(bank(rec), raise_server_exceptions=False).post("/pay", json={"pin": "0000"})
    with pytest.raises(NotReproducible, match=r"Secrets were removed from the recording \(body:pin\)"):
        find_minimal(Replayer(bank), rec.events())


# ---------------------------------------------------------------- file size and age


def test_full_file_is_put_aside_and_nothing_is_lost(tmp_path):
    path = tmp_path / "shop.jsonl"
    with Recorder(path, max_bytes=2000) as rec:
        for i in range(40):
            rec.record("custom", "n", {"i": i})
    files = sorted(tmp_path.glob("shop.old-*.jsonl")) + [path]
    assert len(files) > 2 and all(f.stat().st_size < 2300 for f in files)
    seen = [json.loads(line)["payload"]["i"] for f in files for line in f.read_text().splitlines()]
    assert seen == list(range(40)) and rec.lost == 0


def test_old_files_are_deleted_only_when_asked(tmp_path):
    path = tmp_path / "shop.jsonl"
    old = [tmp_path / f"shop.old-2026010{i}-000000-00.jsonl" for i in (1, 2, 3)]
    other = [tmp_path / "shop-backup.jsonl", tmp_path / "shop2.old-20260101-000000-00.jsonl"]
    for f in old + other:
        f.write_text("{}")
    (tmp_path / ".ghostbug").mkdir()
    saved = tmp_path / ".ghostbug" / f"{old[0].name}.0.json"
    saved.write_text("{}")
    Recorder(path).close()
    assert all(f.exists() for f in old)
    Recorder(path, keep_files=2).close()
    assert [f.exists() for f in old] == [False, True, True] and not saved.exists()
    os.utime(old[1], (0, 0))
    Recorder(path, keep_days=30).close()
    assert [f.exists() for f in old] == [False, False, True] and all(f.exists() for f in other)


def test_file_that_cannot_be_renamed(tmp_path, monkeypatch, caplog):
    def busy(*a):
        raise PermissionError("in use")
    monkeypatch.setattr("pathlib.Path.rename", busy)
    with Recorder(tmp_path / "r.jsonl", max_bytes=500) as rec:
        for i in range(10):
            rec.record("custom", "n", {"i": i})
    assert len((tmp_path / "r.jsonl").read_text().splitlines()) == 10 and rec.lost == 0 and "in use" in caplog.text


# ---------------------------------------------------------------- dashboard


@pytest.fixture
def folder(tmp_path):
    with Recorder(tmp_path / "r.jsonl") as rec:
        TestClient(shop_app.create_app(rec)).post("/cart/asha/add", json={"item": "pen"})
    return tmp_path


def test_foreign_host_and_origin_are_refused(folder):
    app = create_dashboard_app(folder)
    for host in ("evil.example", "127.0.0.1.evil.example", "[", ""):
        assert TestClient(app).get("/api/recordings", headers={"host": host}).status_code == 403
    for host in ("127.0.0.1:8001", "localhost:8001", "[::1]:8001"):
        c = TestClient(app)
        assert c.get("/api/recordings", headers={"host": host}).status_code == 200
        assert c.get("/api/recordings", headers={"host": host, "origin": f"http://{host}"}).status_code == 200
        for origin in ("http://evil.example", "http://127.0.0.1:9999", "null"):
            assert c.delete("/api/recordings/r.jsonl", headers={"host": host, "origin": origin}).status_code == 403
    assert (folder / "r.jsonl").exists()


def test_token(folder):
    token = "synthetic-token-1234"
    app = create_dashboard_app(folder, token=token)
    c = TestClient(app, base_url="http://laptop.lan:8001", follow_redirects=False)
    assert c.get("/api/recordings").status_code == 401 and c.get("/").status_code == 401
    assert c.get("/?token=wrong").status_code == 401
    assert c.get(f"/api/recordings?token={token}").status_code == 401  # never in API links
    r = c.get(f"/sessions?token={token}&x=1")
    assert (r.status_code, r.headers["location"]) == (303, "/sessions?x=1")
    assert "httponly" in r.headers["set-cookie"].lower() and "samesite=lax" in r.headers["set-cookie"].lower()
    assert c.get("/api/recordings").status_code == 200  # the cookie
    assert c.delete("/api/recordings/r.jsonl", headers={"origin": "http://evil.example"}).status_code == 403
    fresh = TestClient(app)
    assert fresh.get("/api/recordings", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert fresh.get(f"http://testserver//evil.example/?token={token}", follow_redirects=False).headers["location"].startswith("/evil")


def test_public_address_needs_a_token(capsys, monkeypatch):
    monkeypatch.delenv("GHOSTBUG_TOKEN", raising=False)
    started = []
    monkeypatch.setattr("uvicorn.run", lambda app, **k: started.append(k))
    assert main(["dashboard", "--host", "0.0.0.0"]) == 2 and "--token auto" in capsys.readouterr().out
    assert main(["dashboard", "--host", "0.0.0.0", "--token", "short"]) == 2 and not started
    assert main(["dashboard", "--host", "0.0.0.0", "--token", "auto"]) == 0
    assert len(capsys.readouterr().out.partition("/?token=")[2].split()[0]) >= 32 and started


def test_too_large_upload_is_stopped_early(folder, monkeypatch):
    monkeypatch.setattr(server, "MAX_UPLOAD", 1024 * 1024)
    sent = []

    def pieces():
        for i in range(100):
            sent.append(i)
            yield b"x" * 100_000
    r = TestClient(create_dashboard_app(folder)).put("/api/recordings/big.jsonl", content=pieces())
    assert r.status_code == 413 and not (folder / "big.jsonl").exists()
