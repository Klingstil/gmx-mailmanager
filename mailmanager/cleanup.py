"""Löschkandidaten bestimmen. Grundregel: Geschützte Nachrichten sind nie vorausgewählt und
werden serverseitig abgelehnt, außer es handelt sich um eine exakte Kopie (Original bleibt)."""
import re
import time
from collections import defaultdict

KINDS = {"spam": "Spam und Betrugsversuche", "duplicate": "Doppelte E-Mails", "werbung": "Ältere Werbung",
         "newsletter": "Ungelesene Newsletter", "repeat": "Wiederholte Benachrichtigungen", "notify": "Veraltete automatische Nachrichten"}


def candidates(db) -> list[dict]:
    s, now = db.settings(), time.time()
    roles = db.get("roles", {})
    skip = {roles.get(r) for r in ("trash", "sent", "drafts", "outbox")}
    rows = [r for r in db.q("SELECT id,folder,key,text_hash,from_addr,from_name,subject,date,seen,flagged,category,confidence,"
                            "important,protected,decided_by,reason FROM messages") if r["folder"] not in skip]
    relevance = {r["addr"]: r["relevance"] for r in db.q("SELECT * FROM senders")}
    read = defaultdict(lambda: [0, 0])
    for r in rows:
        read[r["from_addr"]][0] += r["seen"]
        read[r["from_addr"]][1] += 1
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
        if r["protected"] or r["important"] or relevance.get(r["from_addr"]) == 1:
            continue
        gone = relevance.get(r["from_addr"]) == -1
        got, total = read[r["from_addr"]]
        if r["category"] == "werbung" and (gone or age > s["ad_days"]):
            add(r, "werbung", "Absender irrelevant" if gone else f"Werbung, {int(age)} Tage alt", preselect=gone or r["confidence"] >= 0.6)
        elif r["category"] == "newsletter" and age > s["newsletter_days"] and (not r["seen"] or got / total < 0.1):
            add(r, "newsletter", f"nicht gelesen, {int(age)} Tage alt ({got} von {total} dieses Absenders gelesen)", preselect=r["confidence"] >= 0.6)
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
