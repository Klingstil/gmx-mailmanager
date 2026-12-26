"""Endgültiges Löschen – einzige Stelle im ganzen Programm.

Nur für Nachrichten, die bereits im GMX-Papierkorb liegen, nur nach zweistufiger Bestätigung:
1. prepare() erstellt für genau diese Auswahl eine Einmal-Freigabe (5 Minuten gültig).
2. execute() verlangt diese Freigabe plus das eingetippte Wort. KI und Automatik rufen beides nie auf.
"""
import secrets
import time

from .analyzer import analyze
from .categories import BUILTIN
from .decide import base_result
from .mailbox import MailError
from .parsing import parse

WORD = "LÖSCHEN"
_open: dict[str, dict] = {}


def trash_list(svc, box, limit=100) -> list[dict]:
    trash = box.roles.get("trash")
    if not trash:
        return []
    uv = box.select(trash)
    uids, out = sorted(box.uids(), reverse=True)[:limit], []
    contacts = svc.contacts()
    for i in range(0, len(uids), 25):
        for uid, (raw, *_rest) in box.fetch(uids[i:i + 25]).items():
            m = parse(raw)
            a = analyze(m, contacts)
            cat, conf, _ = base_result(a)
            fb = svc.db.one("SELECT category FROM feedback WHERE key=?", m.key)
            careful = bool(a["strong"]) or a["human"] or BUILTIN[cat][1] or conf < 0.65 or cat == "sonstiges"
            if fb and fb["category"] in ("spam", "werbung", "newsletter"):
                careful = False
            out.append({"uid": uid, "uidvalidity": uv, "key": m.key, "from": m.from_name or m.from_addr, "subject": m.subject, "date": m.date, "careful": careful})
    return sorted(out, key=lambda x: -x["uid"])


def prepare(svc, uids: list[int]) -> dict:
    with svc.op, svc.open() as box:
        items = [i for i in trash_list(svc, box, 500) if i["uid"] in set(uids)]
    if not items:
        raise MailError("Diese E-Mails liegen nicht mehr im Papierkorb.")
    _open.clear()
    t = secrets.token_urlsafe(24)
    _open[t] = {"items": items, "until": time.time() + 300}
    return {"token": t, "count": len(items), "careful": sum(i["careful"] for i in items), "word": WORD}


def execute(svc, token: str, word: str) -> dict:
    ok = _open.get(token)
    if not ok or ok["until"] < time.time():
        raise MailError("Die Freigabe ist abgelaufen. Es wurde nichts gelöscht.")
    if word.strip().upper() != WORD:
        raise MailError("Bestätigungswort stimmt nicht. Es wurde nichts gelöscht.")
    _open.clear()
    want = {i["uid"]: i for i in ok["items"]}
    with svc.op, svc.open() as box:
        trash = box.roles.get("trash")
        if box.select(trash, readonly=False) != ok["items"][0]["uidvalidity"]:
            raise MailError("Der Papierkorb hat sich geändert. Es wurde nichts gelöscht.")
        now = box.keys(list(want))
        uids = [u for u, i in want.items() if now.get(u) == i["key"]]
        plus = box.c.has_capability("UIDPLUS")
        if not plus and set(box.uids("DELETED")):
            raise MailError("Im Papierkorb sind andere Nachrichten zum Löschen vorgemerkt. Es wurde nichts gelöscht.")
        if uids:
            box.c.add_flags(uids, [b"\\Deleted"])
            box.c.uid_expunge(uids) if plus else box.c.expunge()
        left = set(box.uids())
        gone = [u for u in uids if u not in left]
        still = [u for u in uids if u in left]
        if still:
            box.c.remove_flags(still, [b"\\Deleted"])
    aid = svc.db.action("Endgültig gelöscht", "von dir ausdrücklich bestätigt", "Nutzer", len(gone))
    with svc.db.tx():
        for u in gone:
            svc.db.x("INSERT INTO action_items(action_id,key,subject,from_folder,to_folder,state) VALUES(?,?,?,?,'','bestätigt')", aid, want[u]["key"], want[u]["subject"], trash)
    return {"deleted": len(gone), "failed": len(want) - len(gone)}
