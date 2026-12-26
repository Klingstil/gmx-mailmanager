"""Ablaufsteuerung: Analyse, Sortierung, Bereinigung, Wiederherstellung und Hintergrundüberwachung."""
import json
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from imapclient.exceptions import IMAPClientError

from . import llm
from .analyzer import analyze, features
from .categories import Categories
from .cleanup import candidates
from .config import REVIEW, SPAMCHECK
from .decide import Context, decide, redecide, store
from .folders import Resolver, clean_path, propose
from .mailbox import AuthError, Mailbox, MailError
from .parsing import parse

NET = (IMAPClientError, OSError)
SKIP_ROLES = ("trash", "drafts", "outbox", "sent")


class Cancelled(Exception):
    pass


class Service:
    def __init__(self, db, creds, mailbox_factory=Mailbox):
        self.db, self.creds, self.factory = db, creds, mailbox_factory
        self.op = threading.RLock()          # nie zwei verändernde IMAP-Abläufe gleichzeitig
        self.job_lock = threading.Lock()
        self.job = None
        self.cancel = threading.Event()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.mon = {"state": "aus", "since": None, "last_check": None, "last_new": 0, "error": None}
        self.mon_box = None
        self.auth_failed = False
        self.thread = None
        self.beat = time.time()
        # Durch Absturz unterbrochene Verschiebungen: Ergebnis ist unbekannt, also so ausweisen
        with db.tx():
            n = db.x("UPDATE action_items SET state='unbestätigt' WHERE state='offen'").rowcount
            db.x("UPDATE actions SET undoable=1, count=(SELECT COUNT(*) FROM action_items i WHERE i.action_id=actions.id AND i.state='bestätigt') "
                 "WHERE id IN (SELECT action_id FROM action_items WHERE state='unbestätigt')")
        if n:
            db.error("Neustart", f"{n} Verschiebungen wurden unterbrochen und sind unbestätigt. Bitte „Postfach analysieren“ ausführen.")

    # --- Verbindung ---
    @property
    def email(self):
        return (self.db.get("account") or {}).get("email")

    @property
    def connected(self):
        return bool(self.db.get("connected") and self.email and self.creds.get("gmx_password"))

    def open(self) -> Mailbox:
        pw = self.creds.get("gmx_password")
        if not self.db.get("connected") or not self.email or not pw:
            raise MailError("Nicht mit GMX verbunden.")
        box = self.factory(self.email, pw)
        self.db.put("roles", box.roles)
        self.db.put("delim", [box.delim, box.prefix])
        return box

    def connect(self, email, password):
        old = self.db.get("account")
        if old and old["email"].lower() != email.lower() and self.db.one("SELECT 1 FROM messages LIMIT 1"):
            raise MailError("Es sind noch Daten eines anderen Kontos gespeichert. Bitte zuerst unter Sicherheit „Alle Daten löschen“.")
        box = self.factory(email, password)
        try:
            roles, n = box.roles, len(box.folders)
        finally:
            box.close()
        self.creds.set("gmx_password", password)
        self.db.put("account", {"email": email})
        self.db.put("connected", True)
        self.db.put("roles", roles)
        self.auth_failed = False
        self.db.action("Verbindung", f"Mit GMX verbunden, {n} Ordner gefunden")
        self.wake.set()
        return {"folders": n}

    def disconnect(self, forget=True):
        self.cancel.set()
        self.db.put("connected", False)
        box = self.mon_box
        if box:
            try:
                box.c.shutdown()
            except Exception:
                pass
        if forget:
            self.creds.delete("gmx_password")
        self.wake.set()
        self.db.action("Verbindung", "Verbindung zu GMX getrennt" + (", Passwort entfernt" if forget else ""))

    # --- Aufträge ---
    def start_job(self, name, fn, *args):
        with self.job_lock:
            if self.job and self.job["state"] == "läuft":
                raise MailError(f"Es läuft bereits: {self.job['name']}")
            self.cancel.clear()
            job = self.job = {"name": name, "state": "läuft", "done": 0, "total": 0, "message": "Verbinde …", "started": int(time.time())}

        def run():
            try:
                job["message"] = fn(job, *args) or "Fertig"
                job["state"] = "fertig"
            except Cancelled:
                job.update(state="abgebrochen", message="Abgebrochen. Bereits Erledigtes bleibt erhalten.")
            except Exception as e:
                if isinstance(e, AuthError):
                    self.auth_failed = True
                msg = str(e) if isinstance(e, (MailError, llm.LLMError, ValueError)) else f"Unerwarteter Fehler ({type(e).__name__}): {self._safe(e)}"
                job.update(state="fehler", message=msg)
                self.db.error(name, msg)
        t = threading.Thread(target=run, daemon=True, name="job")
        job_view = job
        t.start()
        self.job_thread = t
        return job_view

    def _safe(self, e) -> str:
        s, pw = str(e), self.creds.get("gmx_password")
        return s.replace(pw, "***") if pw else s

    def _check(self):
        if self.cancel.is_set():
            raise Cancelled

    # --- Analyse ---
    def contacts(self):
        return {r["addr"] for r in self.db.q("SELECT addr FROM contacts")}

    def _ingest(self, folder, uidvalidity, fetched, ctx, contacts, is_new=0):
        """Nachrichten analysieren und nur Metadaten speichern. Gibt (id, Mail) zurück."""
        salt, out = self.db.get("salt"), []
        with self.db.tx():
            for uid, (raw, size, seen, flagged) in fetched.items():
                try:
                    m = parse(raw)
                    base = json.dumps(analyze(m, contacts), ensure_ascii=False)
                except Exception as e:
                    self.db.error("Analyse", f"Nachricht {uid} in {folder} nicht lesbar ({type(e).__name__})")
                    continue
                cur = self.db.x(
                    "INSERT OR IGNORE INTO messages(folder,uidvalidity,uid,key,message_id,from_name,from_addr,domain,subject,date,size,"
                    "seen,flagged,text_hash,list_id,features,base,is_new,seen_at,pending) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    folder, uidvalidity, uid, m.key, m.message_id, m.from_name, m.from_addr, m.domain, m.subject, m.date, size,
                    int(seen), int(flagged), m.text_hash, m.list_id, features(m, salt), base, is_new, int(time.time()), is_new)
                if cur.rowcount == 1:
                    row = self.db.one("SELECT * FROM messages WHERE id=?", cur.lastrowid)
                    store(self.db, row["id"], decide(row, ctx))
                    out.append((row["id"], m))
        return out

    def scan(self, job):
        with self.open() as box:
            sent = box.roles.get("sent")
            if sent:
                job["message"] = "Lerne bekannte Kontakte aus „Gesendet“ …"
                box.select(sent)
                uids = box.uids()[-5000:]
                for i in range(0, len(uids), 200):
                    self._check()
                    with self.db.tx():
                        for a in box.recipients(uids[i:i + 200]):
                            self.db.x("INSERT OR IGNORE INTO contacts VALUES(?)", a)
            todo = {}
            skip = {box.roles.get(r) for r in SKIP_ROLES}
            for f in box.folders:
                self._check()
                if f in skip:
                    continue
                with self.op:
                    uv = box.select(f)
                    present = set(box.uids())
                    known = {r["uid"] for r in self.db.q("SELECT uid FROM messages WHERE folder=? AND uidvalidity=?", f, uv)}
                    with self.db.tx():
                        self.db.x("DELETE FROM messages WHERE folder=? AND uidvalidity<>?", f, uv)
                        for u in known - present:
                            self.db.x("DELETE FROM messages WHERE folder=? AND uid=?", f, u)
                    stay = sorted(known & present)
                    for i in range(0, len(stay), 1000):   # Gelesen/Stern auffrischen
                        fl = box.flags(stay[i:i + 1000])
                        with self.db.tx():
                            for u, v in fl.items():
                                self.db.x("UPDATE messages SET seen=?,flagged=? WHERE folder=? AND uid=? AND (seen<>? OR flagged<>?)",
                                          int(b"\\seen" in v), int(b"\\flagged" in v), f, u, int(b"\\seen" in v), int(b"\\flagged" in v))
                todo[f] = sorted(present - known, reverse=True)
            # Zeilen aus Ordnern, die es nicht mehr gibt
            gone = {r["folder"] for r in self.db.q("SELECT DISTINCT folder FROM messages")} - set(box.folders)
            for f in gone:
                self.db.x("DELETE FROM messages WHERE folder=?", f)
            job["total"] = sum(map(len, todo.values()))
            ctx, contacts, new = Context(self.db), self.contacts(), 0
            for f, uids in todo.items():
                for i in range(0, len(uids), 25):
                    self._check()
                    job["message"] = f"Analysiere „{box.path(f)}“"
                    with self.op:
                        uv = box.select(f)
                        new += len(self._ingest(f, uv, box.fetch(uids[i:i + 25]), ctx, contacts))
                    job["done"] += len(uids[i:i + 25])
        redecide(self.db)
        self.db.put("last_scan", int(time.time()))
        total = self.db.one("SELECT COUNT(*) n FROM messages")["n"]
        self.db.action("Analyse", f"Postfach analysiert: {new} neue, {total} insgesamt", count=new)
        return f"{new} E-Mails neu analysiert, {total} insgesamt."

    def _classify(self, prov, pairs, cats):
        """pairs: (id, Mail). Speichert Modellergebnisse; Rückgabe: Anzahl, letzter Fehler."""
        def one(p):
            try:
                return p[0], prov.classify(p[1], cats), None
            except llm.LLMError as e:
                return p[0], None, e
        workers = 4 if isinstance(prov, llm.Claude) else 1
        n, err = 0, None
        with ThreadPoolExecutor(workers) as ex:
            for mid, res, e in ex.map(one, pairs):
                if e:
                    err = e if not (err and err.fatal) else err
                else:
                    self.db.x("UPDATE messages SET llm=? WHERE id=?", json.dumps(res, ensure_ascii=False), mid)
                    n += 1
        return n, err

    def ai_pending(self):
        s = self.db.settings()
        cond = "" if s["ai_scope"] == "all" else " AND confidence<0.75 AND decided_by='Inhaltsanalyse'"
        skip = [v for k, v in self.db.get("roles", {}).items() if k in SKIP_ROLES]
        return self.db.q("SELECT id,folder,uidvalidity,uid,key FROM messages WHERE llm IS NULL"
                         f"{cond} AND folder NOT IN ({','.join('?' * len(skip))}) ORDER BY date DESC", *skip)

    def ai_run(self, job):
        prov = llm.provider(self.db.settings(), self.creds)
        if not prov:
            raise MailError("Es ist kein Sprachmodell eingerichtet. Die eingebaute lokale Analyse ist bereits vollständig.")
        rows, n, fails = self.ai_pending(), 0, 0
        job["total"], cats = len(rows), Categories(self.db)
        by = defaultdict(list)
        for r in rows:
            by[(r["folder"], r["uidvalidity"])].append(r)
        size = 8 if isinstance(prov, llm.Claude) else 2
        with self.open() as box:
            try:
                for (f, uv), rs in by.items():
                    for i in range(0, len(rs), size):
                        self._check()
                        job["message"] = f"Sprachmodell liest „{box.path(f)}“"
                        part = {r["uid"]: r for r in rs[i:i + size]}
                        with self.op:
                            if box.select(f) != uv:
                                break
                            raw = box.fetch(list(part))
                        pairs = [(part[u]["id"], m) for u, v in raw.items() if (m := parse(v[0])).key == part[u]["key"]]
                        ok, err = self._classify(prov, pairs, cats)
                        n += ok
                        fails = 0 if ok else fails + bool(err)
                        if err:
                            self.db.error("Sprachmodell", str(err))
                            if err.fatal or fails >= 3:
                                raise err
                        job["done"] += len(part)
            finally:
                redecide(self.db, "llm IS NOT NULL")
        self.db.action("KI-Analyse", f"{n} E-Mails mit Sprachmodell eingeordnet", count=n)
        return f"{n} E-Mails mit dem Sprachmodell eingeordnet."

    # --- Ordner ---
    def _names(self):
        d, p = self.db.get("delim", ["/", ""])
        return lambda path: p + path.replace("/", d), lambda name: (name[len(p):] if p and name.startswith(p) else name).replace(d, "/")

    def propose_folders(self):
        with self.open() as box:
            paths = [box.path(f) for f in box.folders]
            roles = {box.path(v) for v in box.roles.values()}
        props = propose(self.db, paths, roles)
        with self.db.tx():
            act = {r["path"] for r in self.db.q("SELECT path FROM folders WHERE active=1")}
            mapped = {(r["category"], r["sub"]) for r in self.db.q(
                "SELECT m.* FROM mappings m JOIN folders f ON f.id=m.folder_id WHERE f.active=1")}
            self.db.x("DELETE FROM mappings WHERE folder_id IN (SELECT id FROM folders WHERE active=0)")
            self.db.x("DELETE FROM folders WHERE active=0")
            for p in props:
                maps = [m for m in p["maps"] if m not in mapped]   # Bestätigtes nie überschreiben
                if not maps:
                    continue
                if p["path"] not in act:
                    self.db.x("INSERT INTO folders(path,active,note) VALUES(?,0,?)", p["path"], p["note"])
                fid = self.db.one("SELECT id FROM folders WHERE path=?", p["path"])["id"]
                for c, s in maps:
                    self.db.x("INSERT OR REPLACE INTO mappings VALUES(?,?,?)", c, s, fid)
        return self.folder_list()

    def folder_list(self):
        cats, res = Categories(self.db), Resolver(self.db, active_only=False)
        cnt, ex = defaultdict(int), defaultdict(list)
        for r in self.db.q("SELECT category,domain,from_addr,list_id,subject FROM messages ORDER BY date DESC"):
            t = res.target(r)
            if t:
                cnt[t] += 1
                if len(ex[t]) < 3:
                    ex[t].append(r["subject"] or "(ohne Betreff)")
        maps = defaultdict(list)
        for (c, s), fid in res.m.items():
            maps[fid].append(cats.label(c) + (f" · {s.split(':', 1)[1]}" if s else ""))
        return [{"id": f["id"], "path": f["path"], "active": bool(f["active"]), "note": f["note"], "count": cnt[f["id"]],
                 "examples": ex[f["id"]], "maps": sorted(maps[f["id"]])} for f in sorted(res.f.values(), key=lambda f: f["path"].lower())]

    def apply_folders(self, ids):
        rows = [r for r in self.db.q("SELECT * FROM folders WHERE active=0") if r["id"] in set(ids)]
        if not rows:
            raise MailError("Keine neuen Ordner ausgewählt.")
        made = []
        with self.op, self.open() as box:
            for p in (REVIEW, SPAMCHECK):
                if box.ensure_folder(p):
                    made.append(p)
            for r in rows:
                if box.ensure_folder(r["path"]):
                    made.append(r["path"])
                self.db.x("UPDATE folders SET active=1 WHERE id=?", r["id"])
        self.db.action("Ordner", f"{len(rows)} Ordner bestätigt, {len(made)} neu angelegt" + (": " + ", ".join(made) if made else ""), count=len(made))
        return len(made)

    def add_folder(self, path, category=None):
        path = clean_path(path)
        with self.db.tx():
            self.db.x("INSERT OR IGNORE INTO folders(path,active,note) VALUES(?,0,'selbst hinzugefügt')", path)
            fid = self.db.one("SELECT id FROM folders WHERE path=?", path)["id"]
            if category:
                if not Categories(self.db).exists(category):
                    raise ValueError("Unbekannte Kategorie")
                self.db.x("INSERT OR REPLACE INTO mappings VALUES(?,'',?)", category, fid)
        return fid

    def _folder(self, fid):
        r = self.db.one("SELECT * FROM folders WHERE id=?", fid)
        if not r:
            raise MailError("Ordner nicht gefunden.")
        return r

    def rename_folder(self, fid, new):
        r, new = self._folder(fid), clean_path(new)
        if new == r["path"]:
            return
        if self.db.one("SELECT 1 FROM folders WHERE path=? AND id<>?", new, fid):
            raise MailError("Diesen Ordner gibt es schon. Nutze „Zusammenführen“.")
        if new.startswith(r["path"] + "/"):
            raise MailError("Ein Ordner kann nicht in sich selbst verschoben werden.")
        old = r["path"]
        if r["active"]:
            with self.op, self.open() as box:
                if box.name(new) in box.folders:
                    raise MailError("Diesen Ordner gibt es in GMX schon.")
                box.rename_folder(old, new)
                a, b, d = box.name(old), box.name(new), box.delim
                with self.db.tx():
                    for m in self.db.q("SELECT DISTINCT folder FROM messages"):
                        f = m["folder"]
                        if f == a or f.startswith(a + d):
                            nf = b + f[len(a):]
                            uv = box.select(nf)
                            self.db.x("UPDATE messages SET folder=?, uidvalidity=? WHERE folder=?", nf, uv, f)
                            self.db.x("UPDATE action_items SET to_folder=? WHERE to_folder=?", nf, f)
                            self.db.x("UPDATE action_items SET from_folder=? WHERE from_folder=?", nf, f)
        with self.db.tx():
            for f in self.db.q("SELECT id,path,active FROM folders"):
                if f["path"] == old or (f["path"].startswith(old + "/") and f["active"] == r["active"]):
                    self.db.x("UPDATE folders SET path=? WHERE id=?", new + f["path"][len(old):], f["id"])
        self.db.action("Ordner", f"„{old}“ umbenannt in „{new}“")

    def merge_folder(self, job, src, dst):
        a, b = self._folder(src), self._folder(dst)
        if src == dst:
            raise MailError("Bitte zwei verschiedene Ordner wählen.")
        moved = 0
        if a["active"]:
            if not b["active"]:
                raise MailError("Der Zielordner muss zuerst angelegt werden.")
            with self.open() as box:
                rows = self.db.q("SELECT * FROM messages WHERE folder=?", box.name(a["path"]))
                moved = self._move(box, rows, box.name(b["path"]), "Ordner zusammenführen", f"„{a['path']}“ → „{b['path']}“", job=job)
        with self.db.tx():
            self.db.x("UPDATE mappings SET folder_id=? WHERE folder_id=?", dst, src)
            self.db.x("DELETE FROM folders WHERE id=?", src)
        self.db.action("Ordner", f"„{a['path']}“ mit „{b['path']}“ zusammengeführt")
        return f"{moved} E-Mails verschoben. Der leere alte Ordner bleibt in GMX bestehen." if a["active"] else "Zusammengeführt."

    def drop_folder(self, fid):
        """Nur die Zuordnung entfernen, der GMX-Ordner und seine Mails bleiben."""
        r = self._folder(fid)
        with self.db.tx():
            self.db.x("DELETE FROM mappings WHERE folder_id=?", fid)
            self.db.x("DELETE FROM folders WHERE id=?", fid)
        self.db.action("Ordner", f"„{r['path']}“ aus der Struktur entfernt (GMX-Ordner unverändert)")

    # --- Sortieren ---
    def sort_plan(self):
        """Vorschau: Zielordner -> E-Mails. „Unklar“ geht nach KI-Prüfung, Spam nach KI-Spamprüfung."""
        s, res = self.db.settings(), Resolver(self.db)
        name, path = self._names()
        roles = self.db.get("roles", {})
        skip = {v for k, v in roles.items() if k in SKIP_ROLES}
        pinned = {r["key"] for r in self.db.q("SELECT key FROM pinned")}
        sources = {"INBOX", name(REVIEW), name(SPAMCHECK)}
        groups, ok, nofolder = {}, 0, 0
        for r in self.db.q("SELECT * FROM messages ORDER BY date DESC"):
            if r["folder"] in skip or r["key"] in pinned:
                continue
            if r["folder"] == roles.get("spam"):
                dst = REVIEW if self._rescue(r) else None
                if not dst:
                    continue
            else:
                if s["sort_scope"] == "inbox" and r["folder"] not in sources:
                    continue
                dst = res.destination(r)
                if dst in (REVIEW, SPAMCHECK) and r["folder"] not in sources:
                    continue               # bereits von Hand Abgelegtes nicht in die Prüfung ziehen
            if not dst:
                nofolder += 1
                continue
            if name(dst) == r["folder"]:
                ok += 1
                continue
            g = groups.setdefault(dst, {"path": dst, "special": dst in (REVIEW, SPAMCHECK), "items": []})
            g["items"].append({"id": r["id"], "subject": r["subject"], "from": r["from_name"] or r["from_addr"], "date": r["date"],
                               "current": path(r["folder"]), "confidence": r["confidence"], "reason": r["reason"], "important": r["important"]})
        return {"groups": sorted(groups.values(), key=lambda g: (g["special"], -len(g["items"]))), "in_place": ok, "no_folder": nofolder}

    @staticmethod
    def _rescue(r) -> bool:
        """Wichtige Nachricht, die GMX fälschlich als Spam abgelegt hat?"""
        return bool(r["protected"] and not r["review"] and r["category"] not in ("spam", "werbung", "newsletter", "sonstiges"))

    def sort_execute(self, job, wanted: dict):
        plan = {i["id"]: g["path"] for g in self.sort_plan()["groups"] for i in g["items"]}
        by = defaultdict(list)
        for mid, path in wanted.items():      # nur, was der Vorschau noch entspricht
            if plan.get(int(mid)) == path:
                by[path].append(int(mid))
        job["total"], moved = sum(map(len, by.values())), 0
        with self.open() as box:
            for path, ids in by.items():
                box.ensure_folder(path)
                rows = [r for i in ids if (r := self.db.one("SELECT * FROM messages WHERE id=?", i))]
                moved += self._move(box, rows, box.name(path), "Sortieren", f"→ „{path}“", job=job)
        left = len(wanted) - moved
        return f"{moved} E-Mails nachweislich einsortiert." + (f" {left} nicht verschoben (geändert oder unbestätigt, siehe Protokoll)." if left else "")

    def move_one(self, mid: int, to: str):
        """Ein-Klick-Aktionen: „inbox“ (zurück, danach nie wieder automatisch bewegt), „target“ (passender Ordner), „trash“."""
        with self.op, self.open() as box:
            r = self.db.one("SELECT * FROM messages WHERE id=?", mid)
            if not r:
                raise MailError("Diese E-Mail ist nicht mehr bekannt. Bitte Postfach neu analysieren.")
            if to == "inbox":
                dst = "INBOX"
            elif to == "trash":
                dst = box.roles.get("trash")
                if not dst:
                    raise MailError("Kein Papierkorb gefunden. Es wurde nichts verschoben.")
            else:
                path = Resolver(self.db).destination(r)
                if not path:
                    raise MailError("Für diese Kategorie gibt es noch keinen bestätigten Ordner.")
                box.ensure_folder(path)
                dst = box.name(path)
            if r["folder"] != dst and self._move(box, [r], dst, "Zurück in den Posteingang" if to == "inbox" else "Verschieben", f"→ „{box.path(dst)}“") != 1:
                raise MailError("GMX hat die Verschiebung nicht bestätigt. Einzelheiten stehen im Protokoll.")
            if to == "inbox":
                self.db.x("INSERT OR IGNORE INTO pinned VALUES(?)", r["key"])
            else:
                self.db.x("DELETE FROM pinned WHERE key=?", r["key"])
            redecide(self.db, "key=?", r["key"])
            return {"folder": box.path(dst)}

    def body(self, mid: int):
        r = self.db.one("SELECT * FROM messages WHERE id=?", mid)
        if not r:
            raise MailError("E-Mail nicht gefunden.")
        with self.open() as box:
            if box.select(r["folder"]) != r["uidvalidity"]:
                raise MailError("Der Ordner hat sich geändert. Bitte Postfach neu analysieren.")
            d = box.fetch([r["uid"]]).get(r["uid"])
        m = parse(d[0]) if d else None
        if not m or m.key != r["key"]:
            raise MailError("Die E-Mail liegt nicht mehr an dieser Stelle. Bitte Postfach neu analysieren.")
        return {"text": (m.text + "\n" + m.footer).strip(), "attachments": m.attachments, "to": m.to[:10]}

    def _move(self, box, rows, dst, kind, summary, origin="Nutzer", job=None) -> int:
        """Verschieben mit Protokoll. Absicht wird vor, Ergebnis nach dem Verschieben festgehalten."""
        by = defaultdict(list)
        for r in rows:
            if r["folder"] != dst:
                by[(r["folder"], r["uidvalidity"])].append(r)
        if not by:
            return 0
        aid, total = self.db.action(kind, summary, origin, 0, 1), 0
        try:
            for (src, uv), rs in by.items():
                for i in range(0, len(rs), 50):
                    if job is not None:
                        self._check()
                        job["message"] = f"{kind}: {summary}"
                    part = {r["uid"]: r for r in rs[i:i + 50]}
                    with self.op:
                        with self.db.tx():
                            for r in part.values():
                                self.db.x("INSERT INTO action_items(action_id,key,subject,from_folder,to_folder,reason) VALUES(?,?,?,?,?,?)",
                                          aid, r["key"], r["subject"], src, dst, r["reason"])
                        last = self.db.one("SELECT MAX(rowid) m FROM action_items")["m"]
                        rid = {u: last - len(part) + 1 + n for n, u in enumerate(part)}
                        res = box.move(src, uv, {u: r["key"] for u, r in part.items()}, dst)
                        with self.db.tx():
                            for u, r in part.items():
                                if u not in res:
                                    self.db.x("DELETE FROM action_items WHERE rowid=?", rid[u])
                                    continue
                                nuv, nuid = res[u]
                                self.db.x("UPDATE action_items SET to_uidvalidity=?,to_uid=?,state=? WHERE rowid=?", nuv, nuid,
                                          "bestätigt" if nuid else "unbestätigt", rid[u])
                                if nuid is None:
                                    self.db.x("DELETE FROM messages WHERE id=?", r["id"])
                                    self.db.error(kind, f"„{(r['subject'] or '')[:80]}“: am Ziel nicht bestätigt. Bitte Postfach analysieren.")
                                else:
                                    self.db.x("DELETE FROM messages WHERE folder=? AND uidvalidity=? AND uid=?", dst, nuv, nuid)
                                    self.db.x("UPDATE messages SET folder=?,uidvalidity=?,uid=? WHERE id=?", dst, nuv, nuid, r["id"])
                    total += sum(1 for _, nuid in res.values() if nuid)
                    if job is not None:
                        job["done"] += len(part)
        finally:
            self.db.x("UPDATE action_items SET state='unbestätigt' WHERE action_id=? AND state='offen'", aid)
            self.db.x("UPDATE actions SET count=?, undoable=? WHERE id=?", total, int(bool(self.db.one(
                "SELECT 1 FROM action_items WHERE action_id=? LIMIT 1", aid))), aid)
        return total

    # --- Bereinigen & Wiederherstellen ---
    def cleanup_execute(self, job, ids):
        cand = {c["id"]: c for c in candidates(self.db) if c["selectable"]}
        chosen = [cand[i] for i in dict.fromkeys(ids) if i in cand]
        job["total"], refused = len(chosen), len(set(ids)) - len(chosen)
        with self.open() as box:
            trash = box.roles.get("trash")
            if not trash:
                raise MailError("Kein Papierkorb gefunden. Zur Sicherheit wurde nichts entfernt.")
            rows = []
            for c in chosen:
                r = self.db.one("SELECT * FROM messages WHERE id=?", c["id"])
                if c["keeper"]:      # Kopie nur entfernen, wenn das Original wirklich noch da ist
                    k = self.db.one("SELECT * FROM messages WHERE id=?", c["keeper"])
                    if not k or box.select(k["folder"]) != k["uidvalidity"] or box.keys([k["uid"]]).get(k["uid"]) != k["key"]:
                        refused += 1
                        continue
                elif r["protected"] and c["kind"] != "old":
                    refused += 1
                    continue
                rows.append(r)
            n = self._move(box, rows, trash, "Bereinigen", "In den Papierkorb verschoben", job=job)
        return f"{n} E-Mails nachweislich in den Papierkorb verschoben." + (f" {refused} geschützte oder geänderte blieben unberührt." if refused else "")

    def undo(self, job, aid):
        a = self.db.one("SELECT * FROM actions WHERE id=?", aid)
        if not a or not a["undoable"]:
            raise MailError("Diese Aktion lässt sich nicht rückgängig machen.")
        items = self.db.q("SELECT rowid AS rid,* FROM action_items WHERE action_id=? AND undone=0", aid)
        job["total"], ok = len(items), 0
        with self.open() as box:
            by = defaultdict(list)
            for it in items:
                by[(it["to_folder"], it["from_folder"])].append(it)
            for (cur, back), its in by.items():
                if back not in box.folders:
                    box.ensure_folder(box.path(back))
                for i in range(0, len(its), 50):
                    self._check()
                    with self.op:
                        part, uv = {}, None
                        for it in its[i:i + 50]:
                            loc = (it["to_uidvalidity"], it["to_uid"])
                            if not it["to_uid"]:
                                mid = self.db.one("SELECT message_id FROM messages WHERE key=?", it["key"])
                                loc = box.find(cur, it["key"], mid["message_id"] if mid else None)
                            if loc:
                                uv = loc[0]
                                part[loc[1]] = it
                        res = box.move(cur, uv, {u: it["key"] for u, it in part.items()}, back) if part else {}
                        with self.db.tx():
                            for u, (nuv, nuid) in res.items():
                                self.db.x("UPDATE action_items SET undone=1 WHERE rowid=?", part[u]["rid"]) if nuid else None
                                if a["kind"] == "Bereinigen":     # Wiederhergestelltes nie erneut zum Löschen anbieten
                                    self.db.x("INSERT OR IGNORE INTO pinned VALUES(?)", part[u]["key"])
                                if nuid:
                                    self.db.x("UPDATE OR REPLACE messages SET folder=?,uidvalidity=?,uid=? WHERE folder=? AND uidvalidity=? AND uid=?",
                                              back, nuv, nuid, cur, uv, u)
                        ok += sum(1 for _, nuid in res.values() if nuid)
                    job["done"] += len(its[i:i + 50])
        left = self.db.one("SELECT COUNT(*) n FROM action_items WHERE action_id=? AND undone=0", aid)["n"]
        self.db.x("UPDATE actions SET undone=? WHERE id=?", int(left == 0), aid)
        redecide(self.db)
        self.db.action("Wiederherstellen", f"{ok} E-Mails zurückgelegt (Aktion {aid})", count=ok)
        return f"{ok} E-Mails wiederhergestellt." + (f" {left} wurden nicht mehr gefunden (z. B. Papierkorb geleert oder von Hand verschoben)." if left else "")

    # --- Hintergrundüberwachung ---
    def start(self):
        self.thread = threading.Thread(target=self._monitor, daemon=True, name="monitor")
        self.thread.start()

    def shutdown(self):
        self.stop.set()
        self.cancel.set()
        self.wake.set()
        if self.thread:
            self.thread.join(8)

    def _wanted(self):
        return not self.stop.is_set() and not self.auth_failed and self.db.settings()["monitor"] and self.connected

    def _monitor(self):
        delay = 15
        while not self.stop.is_set():
            self.beat = time.time()
            if not self._wanted():
                self.mon.update(state="Anmeldung abgelehnt" if self.auth_failed else "aus", since=None)
                self.wake.wait(2)
                self.wake.clear()
                continue
            try:
                with self.open() as box:
                    self.mon_box = box
                    self.mon.update(state="aktiv", since=int(time.time()), error=None)
                    delay = 15
                    while self._wanted():
                        self.check_new(box)
                        self.mon["last_check"] = int(time.time())
                        self._wait(box)
            except AuthError as e:
                self.auth_failed = True           # keine weiteren Versuche: Kontosperre vermeiden
                self.mon.update(error=str(e))
                self.db.error("Überwachung", e)
            except Exception as e:
                if self._wanted():
                    msg = str(e) if isinstance(e, MailError) else f"Verbindung unterbrochen ({type(e).__name__}: {self._safe(e)})"
                    self.mon.update(state="wartet auf neuen Versuch", error=msg)
                    self.db.error("Überwachung", msg)
                    self.stop.wait(delay)
                    delay = min(delay * 2, 900)
            finally:
                self.mon_box = None

    def _wait(self, box):
        """Auf neue Post warten: IMAP-IDLE, sonst Abrufintervall. Spätestens nach 9 Minuten erneut prüfen."""
        if box.c.has_capability("IDLE"):
            box.select("INBOX")
            end = time.time() + 540
            box.c.idle()
            try:
                while time.time() < end and self._wanted():
                    self.beat = time.time()
                    if any(len(r) > 1 and r[1] == b"EXISTS" for r in box.c.idle_check(timeout=2)):
                        break
            finally:
                box.c.idle_done()
        else:
            end = time.time() + max(60, self.db.settings()["poll_seconds"])
            while time.time() < end and self._wanted():
                self.beat = time.time()
                self.stop.wait(1)

    def check_new(self, box):
        self._check_folder(box, "INBOX")
        if box.roles.get("spam"):          # fälschlich als Spam abgelegte wichtige Post finden
            self._check_folder(box, box.roles["spam"])

    def _check_folder(self, box, folder):
        with self.op:
            uv = box.select(folder)
            marks = self.db.get("marks", {})
            mark = marks.get(folder)
            if not mark or mark[0] != uv:
                # Erster Start: ab jetzt überwachen, Bestand erledigt die Postfachanalyse
                self.db.put("marks", {**marks, folder: [uv, max(box.uids() or [0])]})
                return
            uids = sorted(u for u in box.uids(["UID", f"{mark[1] + 1}:*"]) if u > mark[1])
        for i in range(0, len(uids), 20):
            if not self._wanted() and self.thread:
                return
            part = uids[i:i + 20]
            with self.op:
                box.select(folder)
                pairs = self._ingest(folder, uv, box.fetch(part), Context(self.db), self.contacts(), is_new=1)
            self.db.put("marks", {**self.db.get("marks", {}), folder: [uv, part[-1]]})
            self._new_ai(pairs)
            self.mon["last_new"] += len(pairs)
            if pairs:
                self.db.action("Neue E-Mails", f"{len(pairs)} neue E-Mails in „{box.path(folder)}“ analysiert", "Automatik", len(pairs))
            self._auto(box)
        self._auto(box)

    def _new_ai(self, pairs):
        s = self.db.settings()
        try:
            prov = llm.provider(s, self.creds)
        except llm.LLMError as e:
            self.db.error("Sprachmodell", e)
            return
        if not prov or not pairs:
            return
        open_ids = {r["id"] for r in self.ai_pending()}
        _, err = self._classify(prov, [p for p in pairs if p[0] in open_ids], Categories(self.db))
        if err:      # Mail bleibt mit der lokalen Einschätzung erhalten
            self.db.error("Sprachmodell", err)
        ctx = Context(self.db)
        for mid, _ in pairs:
            row = self.db.one("SELECT * FROM messages WHERE id=?", mid)
            store(self.db, mid, decide(row, ctx))

    def _auto(self, box):
        """Wartende neue Mails verarbeiten. Übersteht Abbrüche: „pending“ fällt erst nach der Verarbeitung weg.
        Hier wird ausschließlich verschoben und markiert, nie gelöscht."""
        s = self.db.settings()
        rows = self.db.q("SELECT * FROM messages WHERE pending=1")
        if not rows:
            return
        if not s["auto_sort"]:
            self.db.x("UPDATE messages SET pending=0")
            return
        res, by = Resolver(self.db), defaultdict(list)
        pinned = {r["key"] for r in self.db.q("SELECT key FROM pinned")}
        inbox = [r for r in rows if r["folder"] == "INBOX" and r["key"] not in pinned]
        if s["auto_flag"]:
            star = {r["uid"]: r for r in inbox if r["important"] and not r["flagged"] and r["category"] != "spam"}
            if star:
                with self.op:
                    box.select("INBOX", readonly=False)
                    done = box.star(list(star))
                for u in done:
                    self.db.x("UPDATE messages SET flagged=1 WHERE id=?", star[u]["id"])
                if done:
                    self.db.action("Markieren", f"{len(done)} E-Mails als wichtig markiert", "Automatik", len(done))
        for r in inbox:
            if r["important"] and s["keep_important_in_inbox"] and r["category"] != "spam":
                continue
            dst = res.destination(r)
            if dst:
                by[dst].append(r)
        for r in rows:
            if r["folder"] == box.roles.get("spam") and self._rescue(r):
                by[REVIEW].append(r)
        for path, rs in by.items():
            try:
                if path in (REVIEW, SPAMCHECK):
                    with self.op:
                        box.ensure_folder(path)
                elif box.name(path) not in box.folders:
                    box.refresh()
                self._move(box, rs, box.name(path), "Automatisch sortiert", f"→ „{path}“", "Automatik")
            except MailError as e:      # z. B. Ordner in GMX entfernt: Mail bleibt, wo sie ist
                self.db.error("Automatik", e)
            for r in rs:
                self.db.x("UPDATE messages SET pending=0 WHERE id=?", r["id"])
        self.db.x("UPDATE messages SET pending=0 WHERE id IN (%s)" % ",".join(str(r["id"]) for r in rows))
