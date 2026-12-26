"""Individuelle Ordnerstruktur aus dem tatsächlichen Postfach ableiten."""
import re
from collections import Counter, defaultdict

from .analyzer import FREEMAIL, base_domain
from .categories import Categories
from .config import REVIEW, SPAMCHECK
from .mailbox import ROLE_NAMES

# Oberordner -> Kategorien mit Unterordnernamen; wird nur verwendet, wenn genug Mails da sind
GROUPS = [
    ("Finanzen", {"finanzen": "Bank", "rechnung": "Rechnungen", "steuer": "Steuern und Behörden"}),
    ("Verträge und Versicherungen", {"versicherung": "Versicherungen", "vertrag": "Verträge"}),
    ("Arbeit", {"arbeit": "", "bewerbung": "Bewerbungen"}),
    ("Newsletter und Werbung", {"newsletter": "Newsletter", "werbung": "Werbung"}),
    ("Konten und Social Media", {"konto": "Konten", "social": "Social Media"}),
]
SINGLE = {"finanzen": "Finanzen", "rechnung": "Rechnungen", "steuer": "Steuern und Behörden", "versicherung": "Versicherungen",
          "vertrag": "Verträge", "arbeit": "Arbeit", "bewerbung": "Bewerbungen", "newsletter": "Newsletter", "werbung": "Werbung",
          "konto": "Konten und Sicherheit", "social": "Social Media", "bestellung": "Bestellungen", "reise": "Reisen",
          "privat": "Privat", "gesundheit": "Gesundheit"}
SYN = {"finanzen": ("finanzen", "bank", "banken", "konto"), "rechnung": ("rechnungen", "rechnung", "invoices"),
       "steuer": ("steuer", "steuern", "behörden", "ämter"), "versicherung": ("versicherungen", "versicherung"),
       "vertrag": ("verträge", "vertrag"), "arbeit": ("arbeit", "beruf", "job", "büro"), "bewerbung": ("bewerbungen", "bewerbung"),
       "newsletter": ("newsletter",), "werbung": ("werbung",), "social": ("social media", "soziale netzwerke"),
       "bestellung": ("bestellungen", "einkäufe", "shopping", "online-shopping"), "reise": ("reisen", "reise", "urlaub"),
       "privat": ("privat", "familie und freunde", "private kommunikation"), "gesundheit": ("gesundheit", "arzt")}
MISC = "Weitere wichtige E-Mails"
RESERVED = {n for v in ROLE_NAMES.values() for n in v} | {"inbox", "posteingang", REVIEW.lower(), SPAMCHECK.lower()}


def clean_path(path: str) -> str:
    parts = [re.sub(r"\s+", " ", re.sub(r'[\\*%"\x00-\x1f\x7f.]', "", p)).strip()[:60] for p in path.split("/")]
    parts = [p for p in parts if p]
    if not parts or len(parts) > 4:
        raise ValueError("Ungültiger Ordnername")
    if parts[0].lower() in RESERVED:
        raise ValueError(f"„{parts[0]}“ ist ein Systemordner")
    return "/".join(parts)


def brand(domain: str) -> str:
    s = domain.split(".")[0].replace("-", " ")
    return s.upper() if len(s) <= 3 else s.title()


def subs(row) -> list:
    """Feinere Merkmale einer Mail, für die es eigene Unterordner geben kann."""
    d = base_domain(row["domain"] or "")
    out = ["addr:" + row["from_addr"]] if d in FREEMAIL else (["dom:" + d] if d else [])
    if row["list_id"]:
        out.insert(0, "list:" + row["list_id"])
    return out


def propose(db, existing: list[str], roles_paths: set[str]) -> list[dict]:
    """Rückgabe: [{path, maps: [(kategorie, sub)], count, note}]"""
    cats = Categories(db)
    rows = [r for r in db.q("SELECT category, domain, from_addr, from_name, list_id, folder FROM messages WHERE category<>'spam'")]
    n = Counter(r["category"] for r in rows)
    total = sum(n.values())
    if not total:
        return []
    minimum = max(3, round(total * 0.005))
    have = {p.lower().split("/")[-1]: p for p in existing if p not in roles_paths and p.upper() != "INBOX"}
    out: dict[str, dict] = {}

    def add(path, cat, sub="", count=0, note=""):
        e = out.setdefault(path, {"path": path, "maps": [], "count": 0, "note": note})
        e["maps"].append((cat, sub))
        e["count"] += count

    def place(cat, default):
        old = next((have[s] for s in SYN.get(cat, ()) if s in have), None)
        add(old or default, cat, "", n[cat], "vorhandener Ordner wird weiterverwendet" if old else "")

    done = set()
    for parent, members in GROUPS:
        big = [c for c in members if n[c] >= minimum]
        if len(big) >= 2:
            for c in big:
                place(c, f"{parent}/{members[c]}" if members[c] else parent)
            for c in members:             # Kleines im Oberordner zusammenfassen
                if c not in big and n[c]:
                    add(parent, c, "", n[c], "fasst kleinere Themen zusammen")
            done |= set(members)
        elif big:
            place(big[0], SINGLE[big[0]])
            done.add(big[0])
    for c, label in SINGLE.items():
        if c not in done and n[c] >= minimum:
            place(c, label)
            done.add(c)
    for c in cats.custom:
        if n[c]:
            add(clean_path(cats.label(c)), c, "", n[c], "eigene Kategorie")
            done.add(c)
    for c, cnt in n.items():
        if c not in done and cats.protected(c) and cnt:
            add(MISC, c, "", cnt, "Wichtiges mit nur wenigen E-Mails")

    # Wiederkehrende Themen, die in keine Kategorie passen
    groups = defaultdict(list)
    for r in rows:
        if r["category"] == "sonstiges" and subs(r):
            groups[subs(r)[0]].append(r)
    themes = sorted(((k, v) for k, v in groups.items() if len(v) >= max(5, minimum)), key=lambda kv: -len(kv[1]))
    for k, v in themes[:4]:
        name = Counter(r["from_name"] for r in v if r["from_name"]).most_common(1)
        label = name[0][0] if name else brand(k.split(":", 1)[1])
        try:
            add(clean_path("Themen/" + label.replace("/", " ")), "sonstiges", k, len(v), "wiederkehrendes Thema in deinem Postfach")
        except ValueError:
            continue

    # Häufige Absender als Unterordner – sparsam und nur, wenn die Struktur klein bleibt
    for c in ("bestellung", "finanzen", "reise", "arbeit", "versicherung"):
        if n[c] < 40 or len(out) >= 16:
            continue
        doms = Counter(base_domain(r["domain"] or "") for r in rows if r["category"] == c)
        path = next((p for p, e in out.items() if (c, "") in e["maps"]), None)
        for d, k in doms.most_common(2):
            if path and d and d not in FREEMAIL and k >= max(20, n[c] * 0.25) and k < n[c] * 0.9:
                add(f"{path}/{brand(d)}", c, "dom:" + d, k, "häufiger Absender")
                out[path]["count"] -= k
    return sorted(out.values(), key=lambda e: e["path"].lower())


class Resolver:
    """Kategorie + Merkmale -> Zielordner (path). Nur bestätigte Ordner zählen."""

    def __init__(self, db, active_only=True):
        self.f = {r["id"]: r for r in db.q("SELECT * FROM folders" + (" WHERE active=1" if active_only else ""))}
        self.m = {(r["category"], r["sub"]): r["folder_id"] for r in db.q("SELECT * FROM mappings") if r["folder_id"] in self.f}

    def target(self, row) -> int | None:
        for s in subs(row):
            if (row["category"], s) in self.m:
                return self.m[(row["category"], s)]
        return self.m.get((row["category"], ""))

    def destination(self, row) -> str | None:
        """Zielpfad für Vorschau und Automatik; None = liegen lassen."""
        t = self.target(row)
        if row["category"] == "spam":
            return SPAMCHECK if not row["protected"] else REVIEW
        if row["category"] == "sonstiges" and t:      # von dir bestätigter Themenordner
            return self.f[t]["path"]
        if row["review"]:
            return REVIEW
        return self.f[t]["path"] if t else None
