"""Kategorien. Reihenfolge = Vorrang, wenn mehrere Kategorien etwa gleich gut passen."""

# key: (Bezeichnung, geschützt, Beschreibung für das Sprachmodell)
BUILTIN = {
    "versicherung": ("Versicherungen", True, "Policen, Beiträge, Schadenmeldungen, Krankenkasse"),
    "vertrag": ("Verträge", True, "Vertragsunterlagen, Kündigungen, Tarife, Mobilfunk, Strom, Miete"),
    "steuer": ("Steuern und Behörden", True, "Finanzamt, ELSTER, Ämter, Bescheide"),
    "finanzen": ("Bank und Finanzen", True, "Kontoauszüge, Überweisungen, Depot, Kredit, Karten"),
    "gesundheit": ("Gesundheit", True, "Arzttermine, Befunde, Rezepte"),
    "bewerbung": ("Bewerbungen", True, "eigene Bewerbungen, Vorstellungsgespräche, Zu- und Absagen"),
    "reise": ("Reisen", True, "Flug-, Bahn-, Hotelbuchungen, Tickets, Reservierungen"),
    "rechnung": ("Rechnungen", True, "Rechnungen, Mahnungen, Zahlungsbestätigungen"),
    "bestellung": ("Bestellungen", True, "Bestellbestätigung, Versand, Lieferung, Retoure"),
    "arbeit": ("Arbeit", True, "berufliche Kommunikation, Projekte, Besprechungen"),
    "privat": ("Private Kommunikation", True, "persönliche Nachrichten von Menschen"),
    "konto": ("Konten und Sicherheit", False, "Login-Hinweise, Bestätigungscodes, Passwort, AGB-Änderungen"),
    "social": ("Social Media", False, "Benachrichtigungen sozialer Netzwerke"),
    "newsletter": ("Newsletter", False, "redaktionelle, abonnierte Rundmails"),
    "werbung": ("Werbung", False, "Angebote, Rabatte, Marketing"),
    "spam": ("Spam und Betrug", False, "unerwünschte, betrügerische oder Phishing-Nachrichten"),
    "sonstiges": ("Sonstiges", False, "alles Übrige"),
}
PRIORITY = {k: i for i, k in enumerate(BUILTIN)}
JUNK = {"spam", "werbung", "newsletter"}


class Categories:
    """Eingebaute plus selbst angelegte Kategorien."""

    def __init__(self, db):
        self.custom = {r["key"]: dict(r) for r in db.q("SELECT * FROM categories")}

    def label(self, k):
        if k in BUILTIN:
            return BUILTIN[k][0]
        return self.custom[k]["label"] if k in self.custom else (k or "–")

    def protected(self, k):
        if k in BUILTIN:
            return BUILTIN[k][1]
        return bool(self.custom.get(k, {}).get("protected"))

    def exists(self, k):
        return k in BUILTIN or k in self.custom

    def all(self):
        return [{"key": k, "label": v[0], "protected": v[1], "custom": False} for k, v in BUILTIN.items()] + \
               [{"key": k, "label": v["label"], "protected": bool(v["protected"]), "custom": True,
                 "keywords": v["keywords"]} for k, v in self.custom.items()]
