"""Endgültige Einordnung: kombiniert Inhaltsanalyse, Sprachmodell und Korrekturen.

Vorrang: eigene Korrektur > gelernte Regel > ähnliche korrigierte E-Mail > Sprachmodell > Inhaltsanalyse.
Der Schutz wichtiger Nachrichten wird unabhängig davon berechnet. Weder ein Sprachmodell
noch eine Absenderregel kann ihn aufheben, nur eine eigene Korrektur an genau dieser E-Mail.
"""
import json
import time

from .analyzer import feature_set, token_hash
from .categories import BUILTIN, JUNK, PRIORITY, Categories

PROTECTED_KEYS = {k for k, v in BUILTIN.items() if v[1]}
SIMILAR = 0.34


class Context:
    """Lädt Regeln, Korrekturen usw. einmal für viele Entscheidungen."""

    def __init__(self, db):
        self.db = db
        self.cats = Categories(db)
        self.feedback = {r["key"]: r for r in db.q("SELECT * FROM feedback")}
        self.examples = [(feature_set(r["features"]), r) for r in self.feedback.values()
                         if r["category"] and r["features"]][-500:]
        self.senders = {r["addr"]: r["relevance"] for r in db.q("SELECT * FROM senders")}
        self.rules = {(r["from_addr"], r["base_category"]): r["category"]
                      for r in db.q("SELECT * FROM rules WHERE enabled=1")}
        salt = db.get("salt")
        self.threshold = db.settings()["auto_threshold"]
        self.pinned = {r["key"] for r in db.q("SELECT key FROM pinned")}
        self.kw = {}
        for k, c in self.cats.custom.items():
            words = [w.strip().lower() for w in (c["keywords"] or "").split(",") if w.strip()]
            self.kw[k] = [(w, int.from_bytes(token_hash(w, salt), "big")) for w in words]


def rank(scores: dict) -> list:
    """Nach Punkten; liegt ein Kandidat höchstens 15 % zurück, zählt der feste Vorrang."""
    items = sorted(scores.items(), key=lambda kv: -kv[1])
    if not items:
        return []
    top = items[0][1]
    near = [i for i in items if i[1] >= top * 0.85 and i[0] != "spam"]
    if items[0][0] != "spam" and len(near) > 1:
        near.sort(key=lambda kv: PRIORITY.get(kv[0], 50))
        items = near + [i for i in items if i not in near]
    return items


def base_result(base: dict):
    r = rank(base["scores"])
    if not r or r[0][1] < 2:
        return "sonstiges", 0.3, []
    cat, pts = r[0]
    second = max([v for k, v in r[1:]] or [0])
    conf = min(0.97, pts / (pts + 0.45 * second + 1.4))
    also = [k for k, v in r[1:] if v >= max(3, pts * 0.45) and k != "spam"][:3]
    return cat, conf, also


def decide(row, ctx: Context) -> dict:
    base = json.loads(row["base"])
    base_cat, conf, also = base_result(base)
    cat, by = base_cat, "Inhaltsanalyse"
    reason = ", ".join(base["why"].get(cat, [])) or "keine eindeutigen Merkmale"
    llm = json.loads(row["llm"]) if row["llm"] else None
    feats = feature_set(row["features"])
    subj = (row["subject"] or "").lower()

    protected_why = [ctx.cats.label(c) for c in base["strong"] if c in PROTECTED_KEYS]
    if base["human"] and (base["known"] or base_cat in ("privat", "arbeit")):
        protected_why.append("persönliche Kommunikation")
    if row["flagged"]:
        protected_why.append("mit Stern markiert")

    for k, words in ctx.kw.items():
        hit = [w for w, hsh in words if w in subj or hsh in feats]
        if hit:
            cat, conf, by, reason = k, 0.8, "eigene Kategorie", "Stichwort: " + ", ".join(hit[:3])
            break
    else:
        if llm and ctx.cats.exists(llm["category"]):
            lc = float(llm["confidence"])
            if lc >= 0.5:
                if llm["category"] != base_cat:
                    if base_cat != "sonstiges":
                        also = [base_cat] + [a for a in also if a != base_cat]
                    # Widerspruch zu eindeutiger Inhaltsanalyse -> nicht automatisch verschieben
                    conf = min(lc, 0.6) if conf >= 0.8 else lc
                else:
                    conf = max(conf, lc)
                cat, by, reason = llm["category"], "Sprachmodell", llm.get("reason") or reason
            if ctx.cats.protected(llm["category"]):
                protected_why.append(ctx.cats.label(llm["category"]) + " (Sprachmodell)")

    fb = ctx.feedback.get(row["key"])
    if not (fb and fb["category"]):
        rule = ctx.rules.get((row["from_addr"], base_cat))
        if rule and ctx.cats.exists(rule):
            cat, conf, by, reason = rule, 0.92, "gelernte Regel", f"Regel für {row['from_addr']}"
        elif ctx.examples and feats:
            best, ex = 0, None
            for f, r in ctx.examples:
                sim = len(f & feats) / (len(f | feats) or 1)
                if sim > best:
                    best, ex = sim, r
            if best >= SIMILAR and ctx.cats.exists(ex["category"]):
                cat, conf, by = ex["category"], min(0.95, 0.6 + best / 2), "Lernen aus Korrektur"
                reason = f"ähnlich zu korrigierter E-Mail „{(ex['subject'] or '')[:60]}“"

    protected = bool(protected_why) or ctx.cats.protected(cat)
    # Automatisch Gelerntes darf Geschütztes nicht zu Werbung/Spam machen
    if protected_why and cat in ("werbung", "newsletter") and by in ("gelernte Regel", "Lernen aus Korrektur"):
        cat, conf, by, reason = base_cat, min(conf, 0.6), "Inhaltsanalyse", "Schutz vor Regel: " + ", ".join(protected_why[:2])
    if protected_why and cat in JUNK:
        conf = min(conf, 0.6)

    rel = ctx.senders.get(row["from_addr"])
    important = base["imp"] >= 3 or bool(llm and llm.get("important")) or \
        (base["human"] and base["known"] and cat in ("privat", "arbeit"))
    if cat in JUNK:
        important = False
    if rel == 1:
        important, protected = True, True
    elif rel == -1 and not protected:
        important = False
        if cat in JUNK:
            conf = max(conf, 0.75)
        elif base["bulk"] or cat != "sonstiges":      # Unklares bleibt auch hier in der Prüfung
            also, cat, by, reason, conf = [cat] + also, "werbung", "Absender unwichtig", "Absender als unwichtig eingestuft", 0.75

    review = cat == "sonstiges" or conf < ctx.threshold or (bool(protected_why) and cat in JUNK)
    if review or row["key"] in ctx.pinned:      # im Zweifel für die E-Mail
        protected = True
    if row["key"] in ctx.pinned:                 # hat der Nutzer selbst zurückgelegt, also gesehen
        review = False

    if fb:
        if fb["category"] and ctx.cats.exists(fb["category"]):
            cat, conf, by, reason, also = fb["category"], 1.0, "eigene Korrektur", "von dir festgelegt", []
            protected = ctx.cats.protected(cat) or bool(row["flagged"]) or row["key"] in ctx.pinned
            review = False
            if cat in JUNK:
                important = False
        if fb["important"] is not None:
            important = bool(fb["important"])
            if important:
                protected = True
            elif fb["category"] is None or cat in JUNK:
                protected = (protected and ctx.cats.protected(cat)) or review or row["key"] in ctx.pinned
    return {"category": cat, "confidence": round(conf, 3), "reason": reason[:300],
            "also": json.dumps([a for a in also if a != cat][:3]), "important": int(important),
            "protected": int(protected), "review": int(review), "decided_by": by}


COLS = ("category", "confidence", "reason", "also", "important", "protected", "review", "decided_by")


def store(db, msg_id, d):
    db.x(f"UPDATE messages SET {','.join(c + '=?' for c in COLS)} WHERE id=?", *[d[c] for c in COLS], msg_id)


def redecide(db, where="1=1", *args) -> int:
    ctx, n = Context(db), 0
    with db.tx():
        for row in db.q(f"SELECT * FROM messages WHERE {where}", *args):
            d = decide(row, ctx)
            if any(d[c] != row[c] for c in COLS):
                store(db, row["id"], d)
                n += 1
    return n


def add_feedback(db, row, category=None, important=None):
    """Korrektur speichern und bei wiederkehrendem Muster eine Regel ableiten."""
    base_cat = base_result(json.loads(row["base"]))[0]
    now = int(time.time())
    with db.tx():
        db.x("INSERT INTO feedback(key,from_addr,base_category,subject,features,ts) VALUES(?,?,?,?,?,?) "
             "ON CONFLICT(key) DO NOTHING", row["key"], row["from_addr"], base_cat, row["subject"], row["features"], now)
        if category is not None:
            db.x("UPDATE feedback SET category=?, ts=? WHERE key=?", category, now, row["key"])
        if important is not None:
            db.x("UPDATE feedback SET important=?, ts=? WHERE key=?", int(important), now, row["key"])
        if category is not None:
            same = db.q("SELECT category, COUNT(*) n FROM feedback WHERE from_addr=? AND base_category=? "
                        "AND category IS NOT NULL GROUP BY category ORDER BY n DESC", row["from_addr"], base_cat)
            top = same[0]
            if len(same) == 1 and top["n"] >= 3 and top["category"] != base_cat:
                db.x("INSERT INTO rules(from_addr,base_category,category,support,ts) VALUES(?,?,?,?,?) "
                     "ON CONFLICT(from_addr,base_category) DO UPDATE SET category=excluded.category, support=excluded.support",
                     row["from_addr"], base_cat, top["category"], top["n"], now)
            elif len(same) > 1:   # widersprüchlich -> keine Regel
                db.x("DELETE FROM rules WHERE from_addr=? AND base_category=?", row["from_addr"], base_cat)
