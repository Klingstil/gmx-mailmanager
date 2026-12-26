"""Löschkandidaten bestimmen. Grundregel: Geschützte Nachrichten sind nie vorausgewählt und
werden serverseitig abgelehnt, außer es handelt sich um eine exakte Kopie (Original bleibt)."""
import json
import re
import time
from collections import defaultdict

from .config import REVIEW, SPAMCHECK
from .decide import PROTECTED_KEYS, Context

KINDS = {"spam": "Spam und Betrugsversuche", "duplicate": "Doppelte E-Mails", "werbung": "Ältere Werbung",
         "newsletter": "Ältere Newsletter", "repeat": "Wiederholte Benachrichtigungen", "notify": "Veraltete automatische Nachrichten",
         "old": "Lange her, bitte kurz ansehen"}
# Auch nach Jahren nur vorschlagen, nie vorauswählen. Alle übrigen geschützten Kategorien erscheinen gar nicht.
AGING = {"bestellung", "reise"}


def lasting(r, ctx) -> bool:
    """Aufheben, egal wie alt: Rechnungen, Verträge, Entgelt, Persönliches, Markiertes, Wichtiges."""
    base, llm = json.loads(r["base"]), json.loads(r["llm"]) if r["llm"] else {}
    keep = PROTECTED_KEYS - AGING
    return bool(r["flagged"] or r["important"] or r["key"] in ctx.pinned or ctx.senders.get(r["from_addr"]) == 1
                or r["category"] in keep or (r["category"] not in AGING and ctx.cats.protected(r["category"]))
                or keep & set(base["strong"]) or llm.get("category") in keep or llm.get("important")
                or (base["human"] and (base["known"] or r["category"] in ("privat", "arbeit"))))


def candidates(db) -> list[dict]:
    s, now = db.settings(), time.time()
    roles = db.get("roles", {})
    skip = {roles.get(r) for r in ("trash", "sent", "drafts", "outbox")}
    rows = [r for r in db.q("SELECT id,folder,key,text_hash,from_addr,from_name,subject,date,seen,flagged,category,confidence,"
                            "important,protected,decided_by,reason,base,llm FROM messages") if r["folder"] not in skip]
    relevance = {r["addr"]: r["relevance"] for r in db.q("SELECT * FROM senders")}
    read = defaultdict(lambda: [0, 0])
    for r in rows:
        read[r["from_addr"]][0] += r["seen"]
        read[r["from_addr"]][1] += 1
    ctx, (d, p) = Context(db), db.get("delim", ["/", ""])
    # Selbst abgelegte E-Mails sind bewusst aufgehoben: nur Posteingang und Ordner der App betrachten
    own = {"INBOX"} | {p + f.replace("/", d) for f in [REVIEW, SPAMCHECK] + [r["path"] for r in db.q("SELECT path FROM folders WHERE active=1")]}
    out = {}

    def add(r, kind, why, selectable=True, preselect=True, keeper=None):
        if r["id"] not in out:
            out[r["id"]] = {"id": r["id"], "kind": kind, "why": why, "selectable": selectable, "keeper": keeper,
                            "preselect": selectable and preselect, "from": r["from_name"] or r["from_addr"], "addr": r["from_addr"],
                            "subject": r["subject"], "date": r["date"], "folder": r["folder"], "protected": bool(r["protected"])}

    groups = defaultdict(list)
    for r in rows:
        groups[(r["key"], r["text_hash"])].append(r)
    keepers = set()
    for g in groups.values():
        if len(g) > 1:
            # Behalten: markierte vor einsortierte vor ältere Kopie
            g.sort(key=lambda r: (-r["flagged"], r["folder"] == "INBOX", r["id"]))
            keepers.add(g[0]["id"])
            for r in g[1:]:
                add(r, "duplicate", f"identische Kopie, das Original bleibt in „{g[0]['folder']}“", preselect=not r["protected"], keeper=g[0]["id"])

    series = defaultdict(list)
    for r in rows:
        age = (now - r["date"]) / 86400 if r["date"] else 0
        if r["id"] in keepers and r["protected"]:
            continue
        if r["category"] == "spam":
            if r["protected"]:
                add(r, "spam", r["reason"] + " – enthält aber Merkmale wichtiger Post. Bitte prüfen und ggf. als Spam bestätigen.", False)
            else:
                add(r, "spam", r["reason"], preselect=r["confidence"] >= 0.7)
            continue
        if age > s["old_days"] and r["folder"] in own and r["protected"] and not lasting(r, ctx):
            add(r, "old", f"{int(age / 30.4)} Monate alt, " + ("gelesen" if r["seen"] else "nie gelesen"), preselect=False)
            continue
        if r["protected"] or r["important"] or relevance.get(r["from_addr"]) == 1:
            continue
        gone = relevance.get(r["from_addr"]) == -1
        got, total = read[r["from_addr"]]
        if r["category"] == "werbung" and (gone or age > s["ad_days"]):
            add(r, "werbung", "Absender irrelevant" if gone else f"Werbung, {int(age)} Tage alt", preselect=gone or r["confidence"] >= 0.6)
        elif r["category"] == "newsletter" and age > s["newsletter_days"]:
            add(r, "newsletter", f"Newsletter, {int(age)} Tage alt ({got} von {total} dieses Absenders gelesen)",
                preselect=r["confidence"] >= 0.6 and r["folder"] in own)
        elif r["category"] in ("konto", "social"):
            if age > s["notify_days"]:
                add(r, "notify", f"automatische Nachricht, {int(age)} Tage alt", preselect=r["confidence"] >= 0.6)
            else:
                series[(r["from_addr"], re.sub(r"\W*\d[\d.:,/-]*\W*", "#", (r["subject"] or "").lower()))].append(r)
    for g in series.values():
        if len(g) >= 4:
            g.sort(key=lambda r: -(r["date"] or 0))
            for r in g[1:]:
                add(r, "repeat", f"gleichartige Nachricht, {len(g)}-mal erhalten, die neueste bleibt")
    return list(out.values())
