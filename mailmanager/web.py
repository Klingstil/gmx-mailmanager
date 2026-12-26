"""Schnittstelle für die iPhone-App. Läuft hinter einem HTTPS-Proxy (Caddy)."""
import json
import re
import time
from pathlib import Path

from fastapi import Body, FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, config, llm, purge
from .auth import MAX_AGE, Auth, sha
from .categories import Categories
from .cleanup import KINDS, candidates
from .decide import add_feedback, redecide
from .mailbox import MailError
from .service import NET, Service

STATIC = Path(__file__).parent / "static"
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"

VALID = {
    "monitor": bool, "auto_sort": bool, "auto_flag": bool, "keep_important_in_inbox": bool, "external_consent": bool,
    "auto_threshold": (0.5, 0.95), "poll_seconds": (60, 3600), "ad_days": (0, 3650), "newsletter_days": (0, 3650), "notify_days": (0, 3650), "old_days": (90, 3650),
    "sort_scope": ("inbox", "all"), "ai_provider": ("local", "claude"), "ai_scope": ("uncertain", "all"),
    "claude_model": tuple(llm.CLAUDE_MODELS),
}


def clean_settings(ch: dict) -> dict:
    out = {}
    for k, v in ch.items():
        rule = VALID.get(k)
        if rule is bool and isinstance(v, bool) or rule is str and isinstance(v, str) and len(v) < 200:
            out[k] = v
        elif isinstance(rule, tuple) and isinstance(rule[0], str) and v in rule:
            out[k] = v
        elif isinstance(rule, tuple) and not isinstance(rule[0], str) and isinstance(v, (int, float)) and not isinstance(v, bool) and rule[0] <= v <= rule[1]:
            out[k] = v
        else:
            raise ValueError(f"Ungültiger Wert für „{k}“")
    return out


COOKIE = "__Host-mm"
PUBLIC = {"/", "/sw.js", "/health", "/api/session", "/api/setup", "/api/login"}


def device(req: Request) -> str:
    ua = req.headers.get("user-agent", "")
    return next((n for n in ("iPhone", "iPad", "Android", "Macintosh", "Windows", "Linux") if n in ua), "unbekanntes Gerät")


def client_ip(req: Request) -> str:
    # Caddy ersetzt fremde Angaben; maßgeblich ist der letzte Eintrag
    return (req.headers.get("x-forwarded-for") or (req.client.host if req.client else "?")).split(",")[-1].strip()


def create_app(svc: Service, auth: Auth, host: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    db = svc.db

    @app.middleware("http")
    async def guard(req: Request, call_next):
        p = req.url.path
        if p != "/health":
            if req.headers.get("host") != host:
                return JSONResponse({"error": "Ungültige Adresse"}, 403)
            if req.method not in ("GET", "HEAD") and req.headers.get("x-mailmanager") != "1":
                return JSONResponse({"error": "Anfrage abgelehnt"}, 403)
            if p not in PUBLIC and not p.startswith("/static/") and not auth.valid(req.cookies.get(COOKIE)):
                return JSONResponse({"error": "Bitte anmelden"}, 401)
        r = await call_next(req)
        r.headers.update({"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
                          "Cache-Control": "no-store" if p.startswith("/api/") else "no-cache"})
        return r

    def cookie(token):
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, token, httponly=True, secure=True, samesite="strict", max_age=MAX_AGE)
        return r

    @app.exception_handler(PermissionError)
    async def denied(_, e):
        return JSONResponse({"error": str(e)}, 403)

    @app.get("/health")
    def health():
        ok = time.time() - svc.beat < 1800
        return JSONResponse({"ok": ok}, 200 if ok else 503)

    @app.get("/api/session")
    def session(req: Request):
        return {"configured": auth.configured, "ok": auth.valid(req.cookies.get(COOKIE))}

    @app.post("/api/setup")
    def setup(req: Request, code: str = Body(), password: str = Body()):
        return cookie(auth.setup(client_ip(req), code, password, device(req)))

    @app.post("/api/login")
    def login(req: Request, password: str = Body(embed=True)):
        return cookie(auth.login(client_ip(req), password, device(req)))

    @app.post("/api/password")
    def password(req: Request, old: str = Body(), new: str = Body()):
        return cookie(auth.change(client_ip(req), old, new, device(req)))

    @app.post("/api/logout")
    def logout(req: Request, everywhere: bool = Body(False, embed=True)):
        if everywhere:
            db.x("DELETE FROM sessions")
        else:
            db.x("DELETE FROM sessions WHERE hash=?", sha(req.cookies.get(COOKIE, "")))
        r = JSONResponse({})
        r.delete_cookie(COOKIE, secure=True, httponly=True, samesite="strict")
        return r

    @app.get("/sw.js")
    def sw():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript")

    async def failed(_, e):
        msg = str(e)
        if isinstance(e, NET) and not isinstance(e, MailError):
            msg = f"Verbindung zu GMX gestört ({type(e).__name__}): {svc._safe(e)}. Der Ausgang der letzten Aktion ist ungewiss, bitte Postfach analysieren."
            db.error("Verbindung", msg)
        elif not isinstance(e, ValueError):
            db.error("Bedienung", msg)
        return JSONResponse({"error": msg}, 400)
    for ex in (MailError, ValueError, llm.LLMError, *NET):
        app.add_exception_handler(ex, failed)

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")
    app.mount("/static", StaticFiles(directory=STATIC))

    # --- Überblick ---
    @app.get("/api/status")
    def status():
        s, cats = db.settings(), Categories(db)
        c = {r["category"]: r["n"] for r in db.q("SELECT category, COUNT(*) n FROM messages GROUP BY category")}
        t = db.one("SELECT COUNT(*) n, COALESCE(SUM(important),0) i, COALESCE(SUM(protected),0) p, COALESCE(SUM(is_new),0) w, COALESCE(SUM(review),0) r, "
                   "SUM(CASE WHEN llm IS NOT NULL THEN 1 ELSE 0 END) l FROM messages")
        return {"version": __version__, "email": svc.email, "connected": svc.connected, "auth_failed": svc.auth_failed,
                "api_key": bool(svc.creds.get("anthropic_api_key")), "server": f"{config.IMAP_HOST}:{config.IMAP_PORT}",
                "review_folder": config.REVIEW, "spam_folder": config.SPAMCHECK,
                "job": svc.job, "monitor": svc.mon, "settings": s, "categories": cats.all(), "claude_models": llm.CLAUDE_MODELS,
                "last_scan": db.get("last_scan"),
                "counts": {"total": t["n"], "important": t["i"], "protected": t["p"], "new": t["w"], "review": t["r"], "llm": t["l"] or 0,
                           "newsletter": c.get("newsletter", 0), "ads": c.get("werbung", 0), "spam": c.get("spam", 0),
                           "folders": db.one("SELECT COUNT(*) n FROM folders WHERE active=1")["n"],
                           "errors": db.one("SELECT COUNT(*) n FROM errors WHERE ts>?", int(time.time()) - 86400)["n"]},
                "by_category": sorted(({"key": k, "label": cats.label(k), "n": n} for k, n in c.items()), key=lambda x: -x["n"])}

    @app.get("/api/overview")
    def overview():
        plan = svc.sort_plan()
        cand = candidates(db)
        return {"sortable": sum(len(g["items"]) for g in plan["groups"]), "in_place": plan["in_place"], "candidates": sum(c["selectable"] for c in cand),
                "ai_pending": len(svc.ai_pending())}

    # --- Verbindung & Aufträge ---
    @app.post("/api/connect")
    def connect(email: str = Body(), password: str = Body()):
        email = email.strip()
        if not re.fullmatch(r"[^@\s\"\\]+@[^@\s\"\\]+\.[a-zA-Z]{2,}", email) or not password or len(password) > 200:
            raise ValueError("Bitte vollständige E-Mail-Adresse und Passwort eingeben.")
        return svc.connect(email, password)

    @app.post("/api/disconnect")
    def disconnect(forget: bool = Body(True, embed=True)):
        svc.disconnect(forget)
        return {}

    def need():
        if not svc.connected:
            raise MailError("Bitte zuerst in den Einstellungen mit GMX verbinden.")

    @app.post("/api/scan")
    def scan():
        need()
        return svc.start_job("Postfachanalyse", svc.scan)

    @app.post("/api/ai/run")
    def ai_run():
        need()
        return svc.start_job("KI-Analyse", svc.ai_run)

    @app.post("/api/job/cancel")
    def cancel():
        svc.cancel.set()
        return {}

    @app.post("/api/ai/key")
    def ai_key(key: str = Body(embed=True)):
        if key.strip():
            svc.creds.set("anthropic_api_key", key.strip())
        else:
            svc.creds.delete("anthropic_api_key")
        return {}

    # --- Nachrichten & Feedback ---
    @app.get("/api/messages")
    def messages(q: str = "", category: str = "", folder: str = "", flt: str = "", page: int = Query(0, ge=0)):
        w, a = ["1=1"], []
        if q:
            esc = re.sub(r"([\\%_])", r"\\\1", q[:100])
            w.append("(subject LIKE ? ESCAPE '\\' OR from_addr LIKE ? ESCAPE '\\' OR from_name LIKE ? ESCAPE '\\')")
            a += [f"%{esc}%"] * 3
        for col, v in (("category", category), ("folder", folder)):
            if v:
                w.append(col + "=?")
                a.append(v)
        w += {"important": ["important=1"], "new": ["is_new=1"], "review": ["review=1"], "protected": ["protected=1"], "ai": ["llm IS NOT NULL"]}.get(flt, [])
        sql = " FROM messages WHERE " + " AND ".join(w)
        rows = db.q("SELECT id,folder,from_name,from_addr,subject,date,seen,flagged,category,confidence,reason,also,important,protected,review,decided_by"
                    + sql + (" ORDER BY seen_at DESC, date DESC" if flt == "new" else " ORDER BY date DESC") + " LIMIT 50 OFFSET ?", *a, page * 50)
        path = svc._names()[1]
        return {"total": db.one("SELECT COUNT(*) n" + sql, *a)["n"], "items": [{**dict(r), "also": json.loads(r["also"] or "[]"), "path": path(r["folder"])} for r in rows],
                "folders": [{"name": r["folder"], "path": path(r["folder"]), "n": r["n"]} for r in
                            db.q("SELECT folder, COUNT(*) n FROM messages GROUP BY folder ORDER BY folder")]}

    @app.post("/api/messages/{mid}/feedback")
    def feedback(mid: int, category: str | None = Body(None), important: bool | None = Body(None)):
        r = db.one("SELECT * FROM messages WHERE id=?", mid)
        if not r:
            raise ValueError("E-Mail nicht gefunden")
        if category is not None and not Categories(db).exists(category):
            raise ValueError("Unbekannte Kategorie")
        before = db.one("SELECT COUNT(*) n FROM rules")["n"]
        add_feedback(db, r, category, important)
        changed = redecide(db)
        return {"changed": changed, "new_rule": db.one("SELECT COUNT(*) n FROM rules")["n"] > before}

    @app.get("/api/messages/{mid}")
    def message(mid: int):
        r = db.one("SELECT id,folder,from_name,from_addr,subject,date,seen,flagged,category,confidence,reason,also,important,protected,review,decided_by "
                   "FROM messages WHERE id=?", mid)
        if not r:
            raise ValueError("Diese E-Mail ist nicht mehr bekannt. Bitte Postfach neu analysieren.")
        return {**dict(r), "also": json.loads(r["also"] or "[]"), "path": svc._names()[1](r["folder"])}

    @app.get("/api/messages/{mid}/body")
    def body(mid: int):
        need()
        return svc.body(mid)

    @app.get("/api/messages/{mid}/history")
    def history(mid: int):
        r = db.one("SELECT key FROM messages WHERE id=?", mid)
        path = svc._names()[1]
        return [{"ts": i["ts"], "kind": i["kind"], "origin": i["origin"], "from": path(i["from_folder"]), "to": path(i["to_folder"]), "state": i["state"],
                 "undone": i["undone"], "reason": i["reason"]} for i in db.q("SELECT a.ts,a.kind,a.origin,i.* FROM action_items i JOIN actions a ON a.id=i.action_id "
                                                                             "WHERE i.key=? ORDER BY a.id DESC LIMIT 50", r["key"])] if r else []

    @app.post("/api/messages/{mid}/move")
    def move(mid: int, to: str = Body(embed=True)):
        need()
        if to not in ("inbox", "target", "trash"):
            raise ValueError("Unbekanntes Ziel")
        return svc.move_one(mid, to)

    @app.post("/api/new/seen")
    def new_seen():
        db.x("UPDATE messages SET is_new=0")
        return {}

    @app.get("/api/senders")
    def senders(q: str = ""):
        cats = Categories(db)
        rows = db.q("SELECT from_addr addr, MAX(from_name) name, COUNT(*) n, SUM(seen) seen, MAX(date) last, "
                    "(SELECT category FROM messages m WHERE m.from_addr=x.from_addr GROUP BY category ORDER BY COUNT(*) DESC LIMIT 1) cat, "
                    "(SELECT relevance FROM senders s WHERE s.addr=x.from_addr) rel FROM messages x WHERE instr(lower(from_addr||from_name),?)>0 "
                    "OR ?='' GROUP BY from_addr ORDER BY n DESC LIMIT 200", q.lower(), q)
        return [{**dict(r), "label": cats.label(r["cat"])} for r in rows]

    @app.post("/api/senders")
    def sender(addr: str = Body(), relevance: int = Body()):
        if relevance in (1, -1):
            db.x("INSERT INTO senders VALUES(?,?) ON CONFLICT(addr) DO UPDATE SET relevance=excluded.relevance", addr.lower(), relevance)
        else:
            db.x("DELETE FROM senders WHERE addr=?", addr.lower())
        return {"changed": redecide(db, "from_addr=?", addr.lower())}

    @app.get("/api/rules")
    def rules():
        cats = Categories(db)
        return [{**dict(r), "from_label": cats.label(r["base_category"]), "to_label": cats.label(r["category"])} for r in db.q("SELECT * FROM rules ORDER BY id")]

    @app.post("/api/rules/{rid}")
    def rule(rid: int, enabled: bool = Body(embed=True)):
        db.x("UPDATE rules SET enabled=? WHERE id=?", int(enabled), rid)
        return {"changed": redecide(db)}

    @app.post("/api/categories")
    def add_category(label: str = Body(), keywords: str = Body(""), protected: bool = Body(True)):
        label = label.strip()[:40]
        key = "eigen-" + re.sub(r"[^a-z0-9äöüß]+", "-", label.lower()).strip("-")
        if len(key) < 7 or label.lower() in {c["label"].lower() for c in Categories(db).all()}:
            raise ValueError("Name fehlt oder ist schon vergeben")
        db.x("INSERT INTO categories VALUES(?,?,?,?)", key, label, keywords[:500], int(protected))
        return {"key": key, "changed": redecide(db)}

    @app.delete("/api/categories/{key}")
    def del_category(key: str):
        with db.tx():
            db.x("DELETE FROM categories WHERE key=?", key)
            db.x("UPDATE feedback SET category=NULL WHERE category=?", key)
            db.x("DELETE FROM rules WHERE category=?", key)
            db.x("DELETE FROM mappings WHERE category=?", key)
        return {"changed": redecide(db)}

    # --- Ordner ---
    @app.get("/api/folders")
    def folders():
        return svc.folder_list()

    @app.post("/api/folders/propose")
    def prop():
        need()
        return svc.propose_folders()

    @app.post("/api/folders/apply")
    def apply(ids: list[int] = Body(embed=True)):
        need()
        return {"created": svc.apply_folders(ids)}

    @app.post("/api/folders/add")
    def fadd(path: str = Body(), category: str | None = Body(None)):
        return {"id": svc.add_folder(path, category or None)}

    @app.post("/api/folders/{fid}/rename")
    def fren(fid: int, path: str = Body(embed=True)):
        svc.rename_folder(fid, path)
        return {}

    @app.post("/api/folders/{fid}/merge")
    def fmerge(fid: int, into: int = Body(embed=True)):
        return svc.start_job("Ordner zusammenführen", svc.merge_folder, fid, into)

    @app.delete("/api/folders/{fid}")
    def fdel(fid: int):
        svc.drop_folder(fid)
        return {}

    # --- Vorschau & Ausführung ---
    @app.get("/api/sort")
    def sort():
        return svc.sort_plan()

    def confirmed(ok):
        if ok is not True:
            raise ValueError("Bestätigung fehlt")
        need()

    @app.post("/api/sort")
    def sort_do(items: dict[int, str] = Body(), confirm: bool = Body(False)):
        confirmed(confirm)
        return svc.start_job("Sortieren", svc.sort_execute, items)

    @app.get("/api/cleanup")
    def cleanup():
        path, out = svc._names()[1], candidates(db)
        for c in out:
            c["path"] = path(c["folder"])
        return {"kinds": KINDS, "items": out}

    @app.post("/api/cleanup")
    def cleanup_do(ids: list[int] = Body(), confirm: bool = Body(False)):
        confirmed(confirm)
        return svc.start_job("Bereinigen", svc.cleanup_execute, ids)

    # --- Papierkorb & endgültiges Löschen (nur mit Einmal-Freigabe, siehe purge.py) ---
    @app.get("/api/trash")
    def trash():
        need()
        with svc.open() as box:
            return purge.trash_list(svc, box)

    @app.post("/api/trash/prepare")
    def trash_prepare(uids: list[int] = Body(embed=True)):
        need()
        return purge.prepare(svc, uids)

    @app.post("/api/trash/purge")
    def trash_purge(token: str = Body(), word: str = Body()):
        need()
        return purge.execute(svc, token, word)

    @app.get("/api/actions")
    def actions(origin: str = "", before: int = 0):
        return [dict(r) for r in db.q("SELECT a.*, (SELECT COUNT(*) FROM action_items i WHERE i.action_id=a.id AND i.state='unbestätigt') open FROM actions a "
                                      "WHERE (?='' OR origin=?) AND (?=0 OR id<?) ORDER BY id DESC LIMIT 100", origin, origin, before, before)]

    @app.get("/api/actions/{aid}")
    def action_items(aid: int):
        path = svc._names()[1]
        return [{"id": r["mid"], "subject": r["subject"], "from": path(r["from_folder"]), "to": path(r["to_folder"]), "undone": r["undone"], "state": r["state"], "reason": r["reason"]}
                for r in db.q("SELECT i.*, (SELECT id FROM messages m WHERE m.key=i.key AND m.folder=(CASE i.undone WHEN 1 THEN i.from_folder ELSE i.to_folder END) LIMIT 1) mid "
                              "FROM action_items i WHERE action_id=? LIMIT 500", aid)]

    @app.post("/api/actions/{aid}/undo")
    def undo(aid: int):
        need()
        return svc.start_job("Wiederherstellen", svc.undo, aid)

    @app.get("/api/errors")
    def errors():
        return [dict(r) for r in db.q("SELECT * FROM errors ORDER BY id DESC LIMIT 300")]

    @app.delete("/api/errors")
    def errors_clear():
        db.x("DELETE FROM errors")
        return {}

    # --- Einstellungen ---
    @app.post("/api/settings")
    def settings(changes: dict = Body()):
        ch = clean_settings(changes)
        if ch.get("auto_sort") and not db.one("SELECT 1 FROM folders WHERE active=1"):
            raise ValueError("Bitte zuerst die Ordnerstruktur prüfen und anlegen.")
        new = {**db.settings(), **ch}
        if new["ai_provider"] == "claude" and not new["external_consent"]:
            raise ValueError("Für die externe Analyse ist deine ausdrückliche Zustimmung nötig.")
        for k in ("monitor", "auto_sort", "ai_provider", "external_consent"):
            if k in ch and ch[k] != db.settings()[k]:
                db.action("Einstellung", f"{k} = {ch[k]}")
        db.update_settings(ch)
        if "auto_threshold" in ch:
            redecide(db)
        if "monitor" in ch:
            svc.auth_failed = False
            svc.wake.set()
        return db.settings()

    @app.post("/api/wipe")
    def wipe(confirm: bool = Body(embed=True)):
        if not confirm:
            raise ValueError("Bestätigung fehlt")
        if svc.job and svc.job["state"] == "läuft":
            raise MailError("Bitte warte, bis der laufende Vorgang beendet ist.")
        svc.disconnect(True)
        with svc.op:
            db.wipe()
        svc.job = None
        return {}
    return app

