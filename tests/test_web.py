"""Web-Schutz und Sprachmodell-Protokolle (Ollama/Claude gegen lokale Attrappen)."""
import http.server
import json
import threading

import pytest
from fastapi.testclient import TestClient

from mailmanager import llm
from mailmanager.auth import Auth
from mailmanager.categories import Categories
from mailmanager.config import DEFAULTS
from mailmanager.db import DB
from mailmanager.parsing import parse
from mailmanager.service import Service
from mailmanager.web import create_app
from .conftest import MemCreds, PW, run
from .corpus import build, mk

X = {"X-Mailmanager": "1"}
CODE, APP_PW = "ABCD-1234", "ein langes Passwort"


def client(svc):
    return TestClient(create_app(svc, Auth(svc.db, CODE), "mail.test"), base_url="https://mail.test")


@pytest.fixture
def web(tmp_path):
    return client(Service(DB(tmp_path / "w.db"), MemCreds()))


def login(c):
    assert c.post("/api/setup", json={"code": CODE.lower(), "password": APP_PW}, headers=X).status_code == 200


def test_access_control(web):
    assert web.get("/api/session").json() == {"configured": False, "ok": False}
    for p in ("status", "messages", "actions", "trash", "messages/1/body"):
        assert web.get("/api/" + p).status_code == 401
    for p in ("scan", "sort", "cleanup", "trash/purge", "wipe", "disconnect", "connect"):
        assert web.post("/api/" + p, json={}, headers=X).status_code == 401
    assert web.post("/api/setup", json={"code": "falsch", "password": APP_PW}, headers=X).status_code == 403
    assert web.post("/api/setup", json={"code": CODE, "password": "kurz"}, headers=X).status_code == 400
    r = web.post("/api/setup", json={"code": CODE, "password": APP_PW}, headers=X)
    assert all(x in r.headers["set-cookie"] for x in ("__Host-mm", "HttpOnly", "Secure", "SameSite=strict"))
    assert web.get("/api/status").status_code == 200
    assert web.post("/api/setup", json={"code": CODE, "password": "ganz neues Passwort"}, headers=X).status_code == 403     # nur einmal
    assert web.get("/api/status", headers={"host": "evil.com"}).status_code == 403
    assert web.post("/api/scan").status_code == 403                      # ohne CSRF-Kopfzeile
    assert "script-src 'self'" in web.get("/").headers["content-security-policy"]
    web.post("/api/logout", json={"everywhere": True}, headers=X)
    assert web.get("/api/status").status_code == 401


def test_login_lockout(web):
    login(web)
    web.cookies.clear()
    def attempt(pw, ip="1.1.1.1"):
        return web.post("/api/login", json={"password": pw}, headers={**X, "X-Forwarded-For": ip}).status_code
    assert [attempt("falsch") for _ in range(5)] == [403] * 5
    assert attempt(APP_PW) == 403 and attempt(APP_PW, "2.2.2.2") == 200


def test_guards(web):
    login(web)
    def post(p, b):
        return web.post("/api/" + p, json=b, headers=X)
    assert "verbinden" in post("scan", {}).json()["error"]
    assert "Bestätigung" in post("cleanup", {"ids": [1]}).json()["error"]
    assert "Bestätigung" in post("sort", {"items": {"1": "x"}}).json()["error"]
    for bad in ({"ai_provider": "claude"}, {"auto_spam": True}, {"auto_threshold": 0.1}, {"monitor": "ja"}, {"x": 1}, {"auto_sort": True}):
        assert post("settings", bad).status_code == 400, bad
    assert post("settings", {"ai_provider": "claude", "external_consent": True}).status_code == 200


def test_whole_flow_over_http(env):
    c = client(env)
    login(c)
    with env.raw() as b:
        for _, m in build():
            b.c.append("INBOX", m)

    def post(p, b=None):
        r = c.post("/api/" + p, json=b or {}, headers=X)
        assert r.status_code == 200, r.text
        if p in ("scan", "sort", "cleanup") or "undo" in p:
            env.job_thread.join(60)
            assert env.job["state"] == "fertig", env.job
        return r.json()
    post("scan")
    f = post("folders/propose")
    post("folders/apply", {"ids": [x["id"] for x in f]})
    g = c.get("/api/sort").json()["groups"]
    post("sort", {"items": {i["id"]: x["path"] for x in g for i in x["items"]}, "confirm": True})
    d = c.get("/api/cleanup").json()["items"]
    post("cleanup", {"ids": [i["id"] for i in d if i["preselect"]], "confirm": True})
    a = next(x for x in c.get("/api/actions").json() if x["kind"] == "Bereinigen")
    assert a["count"] == sum(i["preselect"] for i in d)
    post(f"actions/{a['id']}/undo")
    m = c.get("/api/messages", params={"q": "Rechnung"}).json()["items"][0]
    post(f"messages/{m['id']}/feedback", {"category": "vertrag"})
    assert c.get(f"/api/messages/{m['id']}/body").json()["text"]
    h = c.get(f"/api/messages/{m['id']}/history").json()
    assert h[0]["state"] == "bestätigt" and h[0]["to"]
    assert c.get(f"/api/actions/{a['id']}").json()[0]["undone"] == 1
    for p in ("status", "overview", "senders", "rules", "errors", "folders"):
        r = c.get("/api/" + p)
        assert r.status_code == 200 and PW not in r.text
    post("wipe", {"confirm": True})
    assert c.get("/api/status").json()["counts"]["total"] == 0 and env.creds.get("gmx_password") is None


class Fake(http.server.BaseHTTPRequestHandler):
    seen, answer, status = [], None, 200

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append((self.path, body, dict(self.headers)))
        out = json.dumps(Fake.answer).encode()
        self.send_response(Fake.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *_):
        pass


@pytest.fixture
def fake():
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    Fake.seen, Fake.status = [], 200
    yield f"http://127.0.0.1:{s.server_port}"
    s.shutdown()


GOOD = {"category": "vertrag", "confidence": 0.9, "important": True, "topic": "Miete", "reason": "Mietvertrag"}


def test_claude_in_service(env, fake, monkeypatch):
    with env.raw() as b:
        b.c.append("INBOX", mk("Haus <h@haus.de>", "Unterlagen", "Wie besprochen."))
    run(env, "scan", env.scan)
    assert env.db.one("SELECT review r FROM messages")["r"] == 1
    env.db.update_settings({"ai_provider": "claude", "external_consent": True})
    env.creds.set("anthropic_api_key", "sk-test")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake)
    Fake.answer = {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "stop_reason": "end_turn", "stop_sequence": None,
                   "content": [{"type": "text", "text": json.dumps(GOOD)}], "usage": {"input_tokens": 1, "output_tokens": 1}}
    run(env, "ai", env.ai_run)
    r = env.db.one("SELECT * FROM messages")
    assert (r["category"], r["decided_by"], r["important"], r["protected"], r["review"]) == ("vertrag", "Sprachmodell", 1, 1, 0)
    assert "fallbacks" not in Fake.seen[0][1]


def test_claude_request_shape_and_errors(tmp_path, fake):
    db = DB(tmp_path / "c.db")
    s = {**DEFAULTS, "ai_provider": "claude", "external_consent": True, "claude_model": "claude-opus-5-6"}
    m = parse(mk("Haus <h@haus.de>", "Unterlagen", "IBAN DE89 3704 0044 0532 0130 00"))
    c = llm.Claude(s, "sk-test", base_url=fake, max_retries=0)
    Fake.answer = {"id": "m", "type": "message", "role": "assistant", "model": "claude-opus-5-6", "stop_reason": "end_turn", "stop_sequence": None,
                   "content": [{"type": "text", "text": json.dumps(GOOD)}], "usage": {"input_tokens": 1, "output_tokens": 1}}
    assert c.classify(m, Categories(db))["category"] == "vertrag"
    body = Fake.seen[0][1]
    assert body["fallbacks"] == "default" and body["output_config"]["format"]["type"] == "json_schema"
    assert "3704" not in json.dumps(body)
    Fake.answer = {**Fake.answer, "stop_reason": "refusal", "content": []}
    with pytest.raises(llm.LLMError):
        c.classify(m, Categories(db))
    Fake.status, Fake.answer = 401, {"type": "error", "error": {"type": "authentication_error", "message": "x"}}
    with pytest.raises(llm.LLMFatal):
        c.classify(m, Categories(db))
