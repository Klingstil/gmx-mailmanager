"""Eingebaute lokale Inhaltsanalyse.

Bewertet Betreff, Haupttext, Anhänge, Technik-Kopfzeilen und Linkziele. Der Absender
ist nur ein Hinweis unter mehreren. Ergebnis: Punktwerte je Kategorie plus Begründung.
"""
import hashlib
import re
import struct
from urllib.parse import urlparse

from .parsing import Mail

# (Gewicht, Muster, Klartext). Gewicht >= 3 = starker Beleg, löst den Löschschutz aus.
P = {
    "rechnung": [
        (3, r"(zahlung|betrag|rate)\b.{0,60}(fällig|abgebucht|überweisen|offen)|\brechnung (vom|zu[rm]?|über|nr)|-rechnung\b(?! kaufen)", "Zahlung fällig/Rechnung"),
        (4, r"rechnungs-?(nummer|nr|datum|betrag)", "Rechnungsnummer/-betrag"),
        (3, r"(ihre|deine|die|anbei|neue)\s+(\w+\s+){0,2}rechnung\b(?!\s*(kaufen|bestellen))", "Hinweis auf eine Rechnung"),
        (4, r"\b(mahnung|zahlungserinnerung|zahlungsverzug)\b", "Mahnung/Zahlungserinnerung"),
        (4, r"zahlungs(bestätigung|eingang)|zahlung (erhalten|eingegangen)|payment (receipt|received)|sie haben (eine )?zahlung", "Zahlungsbestätigung"),
        (3, r"\binvoice\b|\bquittung\b|\bzahlungsbeleg\b|your receipt", "Beleg"),
        (2, r"\b(fällig|zahlbar) (am|bis)\b|zahlungsziel|\bmwst\b|\bust\b", "Zahlungsdaten"),
    ],
    "bestellung": [
        (4, r"(paket|sendung|lieferung|bestellung|artikel)\b.{0,60}(auf dem weg|übergeben|verfolgen|kommt (heute|morgen|am)|zustellung|ausgeliefert)", "Versandstatus"),
        (3, r"(rückgabe|umtausch)\b.{0,60}(bearbeitet|erhalten|bestätigt)", "Rückgabe"),
        (4, r"bestell-?(nummer|nr\b)|order (number|no\b|#)|auftragsnummer", "Bestellnummer"),
        (4, r"(bestellung|paket|sendung|lieferung|artikel)\b.{0,50}(versandt|versendet|verschickt|unterwegs|zugestellt|eingegangen|geliefert|bestätigt|storniert)", "Bestell-/Versandstatus"),
        (4, r"(danke|dank) für (ihre|deine) bestellung|bestellbestätigung|versandbestätigung|order confirmation|has (been )?shipped", "Bestellbestätigung"),
        (3, r"sendungs(verfolgung|nummer)|tracking|abholbereit|packstation", "Sendungsverfolgung"),
        (3, r"\bretoure|rücksendung|erstattung|widerruf bestätigt", "Retoure"),
    ],
    "versicherung": [
        (3, r"(versicherten|gesundheits)karte|ihr(en)? schaden\b|leistungsantrag|kostenübernahme|gutachten", "Versicherungsvorgang"),
        (4, r"versicherungs(schein|nummer|police|bestätigung|fall|bescheinigung)|schadennummer|schadenmeldung", "Versicherungsunterlagen"),
        (3, r"beitrags(anpassung|rechnung|bescheid)|(ihre|deine) (\w+-?)*(versicherung|krankenkasse)\b.{0,60}(vertrag|beitrag|unterlagen|police)", "Beitrag/Police"),
        (1.5, r"versicherung|krankenkasse|haftpflicht|hausrat|berufsunfähigkeit", "Thema Versicherung"),
    ],
    "vertrag": [
        (4, r"(mitgliedschaft|abo(nnement)?|vertrag|tarif)\b.{0,80}(endet|beendet|gekündigt|läuft (aus|ab)|verlängert)", "Vertrags-/Aboende"),
        (3, r"\bmieter|hausverwaltung|wohnungsübergabe|mieterhöhung", "Mietverhältnis"),
        (4, r"kündigungs(bestätigung|eingang|frist)|(ihre|deine) kündigung|bestätigen .{0,30}kündigung", "Kündigung"),
        (4, r"vertrags(nummer|unterlagen|bestätigung|verlängerung|änderung|ende|beginn|laufzeit)|vertragszusammenfassung", "Vertragsunterlagen"),
        (3, r"(ihr|dein|anbei der|neuer) \w*-?(vertrag|mietvertrag)\b", "Vertrag"),
        (3, r"preisanpassung|preiserhöhung|zählerstand|abschlag\w*|nebenkostenabrechnung", "Versorgung/Miete"),
    ],
    "steuer": [
        (4, r"finanzamt|\belster\b|steuerbescheid|steuererklärung|steuernummer|bescheid vom|aktenzeichen", "Behörde/Steuer"),
        (3, r"bürgeramt|stadtverwaltung|rentenversicherung|agentur für arbeit|familienkasse|jobcenter|zollamt", "Behörde"),
    ],
    "finanzen": [
        (4, r"\bpost-?box\b|neues? dokumente?\b.{0,80}(bank|konto|depot|postfach)", "Bankpostfach"),
        (3, r"zins(zahlung|gutschrift)|zinsen in höhe|dividende|gutgeschrieben|sparplan|\bkontostand", "Kontobewegung"),
        (4, r"kontoauszug|kontoauszüge|umsatzübersicht|depotauszug|kreditkartenabrechnung|wertpapierabrechnung", "Bankdokument"),
        (4, r"neue (nachricht|dokumente?) (in|im) .{0,30}(postfach|online-?banking|postbox)|elektronische[sn]? postfach", "Bankpostfach"),
        (3, r"überweisung|lastschrift|gutschrift auf|dauerauftrag|zahlungsauftrag|\bdarlehen", "Zahlungsverkehr"),
        (1.5, r"\bdepot\b|\bgirokonto|online-?banking|kreditkarte|\bbank\b|sparkasse|zinsen", "Thema Bank"),
    ],
    "gesundheit": [
        (4, r"(arzt|behandlungs|praxis|impf)-?termin|laborbefund|\bbefund\b|e-?rezept|terminbestätigung .{0,60}(praxis|dr\.|klinik)", "Arzttermin/Befund"),
        (2, r"\bpraxis\b|patient|klinik|zahnarzt|physiotherapie|hausarzt", "Thema Gesundheit"),
    ],
    "bewerbung": [
        (5, r"(andere|anderen|weitere) bewerber|(beruflichen|persönlichen) (weg|werdegang)|bewerbungs(verfahren|prozess|gespräch)|ausgeschriebene stelle", "Bewerbungsverfahren"),
        (5, r"(ihre|deine|meine|eingang|eingang der|unterlagen) bewerbung|bewerbung (als|um|auf)|vorstellungsgespräch|your application|bewerbungsunterlagen", "Bewerbung"),
        (2, r"stellenanzeige|lebenslauf|personalabteilung|recruiting|recruiter|\bhr\b", "Thema Bewerbung"),
    ],
    "reise": [
        (4, r"buchungs(bestätigung|nummer|code)|buchung bestätigt|booking (confirmation|reference)|reservierungs(bestätigung|nummer)|(reservierung|buchung) .{0,50}bestätigt", "Buchungsbestätigung"),
        (4, r"boarding ?pass|bordkarte|online check-?in|e-?ticket|flugnummer|check-in.{0,20}(verfügbar|möglich|ab)", "Reiseunterlagen"),
        (3, r"(ihre|deine) (reise|fahrt|bahnfahrt|buchung|flug|unterkunft)|(ihr|dein) (flug|hotel|aufenthalt|ticket)|\banreise\b.{0,100}\babreise\b", "Reisedaten"),
    ],
    "arbeit": [
        (3, r"\b(besprechung|meeting|projektplan|kick-?off|jour fixe|statusbericht|sprint)\b", "Besprechung/Projekt"),
        (2, r"\b(projekt|protokoll|deadline|kolleg\w+|kunde[n]?|abteilung|präsentation|agenda|entwurf|dienstplan|schicht)\b", "Berufliche Begriffe"),
        (2, r"sehr geehrte|mit freundlichen grüßen", "Geschäftlicher Ton"),
        (3, r"gehaltsabrechnung|lohnabrechnung|entgeltabrechnung|urlaubsantrag|arbeitsvertrag|krankmeldung", "Arbeitsverhältnis"),
    ],
    "privat": [
        (2, r"^(hallo|hi|hey|liebe[rs]?|moin|servus|huhu)\b", "Persönliche Anrede"),
        (2, r"\b(liebe grüße|lg|bis bald|viele grüße|vg|kuss|umarmung|gruß)\b", "Persönlicher Gruß"),
        (2, r"\b(geburtstag|wochenende|abendessen|grillen|familie|mama|papa|oma|opa|treffen wir|kommst du|hast du|kannst du|wie geht)\b", "Privates Thema"),
    ],
    "konto": [
        (4, r"passwort\b.{0,40}(zurück|ändern|geändert|neu)|sicherheits(warnung|hinweis)|zwei-?faktor|2fa", "Kontosicherheit"),
        (4, r"passwort (zurücksetzen|geändert|vergessen)|reset your password|neue[rs]? (anmeldung|login|gerät)|new (sign-?in|login)", "Login-Hinweis"),
        (4, r"(bestätigungs|sicherheits|verifizierungs|einmal|zugangs)-?code|verification code|\botp\b", "Bestätigungscode"),
        (3, r"e-?mail-?adresse (bestätigen|verifizieren)|konto (aktivieren|erstellt)|willkommen bei|verify your email", "Kontoeinrichtung"),
        (3, r"(änderung|aktualisierung) (unserer|der) (agb|nutzungsbedingungen|datenschutz)|privacy policy", "AGB-Änderung"),
    ],
    "social": [
        (4, r"(hat|haben) (dir|ihnen|dich|sie|deinen?|ihren?) .{0,50}(nachricht|markiert|kommentiert|hinzugefügt|kontaktanfrage|eingeladen|beitrag|foto)", "Netzwerk-Aktivität"),
        (4, r"freundschaftsanfrage|kontaktanfrage|neue follower|folgt dir|gefällt (dein|ihr)|connection request|started following|profilbesuch", "Netzwerk-Aktivität"),
    ],
    "newsletter": [
        (3, r"(liebe|sehr geehrte) (leserin|leser|abonnent|mitglied)|in dieser woche|aktuelles aus|neues aus", "Redaktionelle Ansprache"),
        (4, r"\bnewsletter\b|wochenrückblick|\bausgabe (nr\.?|\d+)|morning briefing|weekly digest|\bdigest\b|presseschau", "Newsletter"),
        (2, r"(themen|artikel|nachrichten) (der|dieser) woche|weiterlesen|mehr lesen|zum artikel|read more|im browser (ansehen|anzeigen|öffnen)", "Redaktioneller Aufbau"),
    ],
    "werbung": [
        (3, r"(bis zu|bis) [\d.,]+ ?(€|eur|euro) (sparen|bonus|rabatt)|knallerpreis|tiefpreis|\b\d für \d\b|bonus sichern|nicht verpassen|nur (dieses|an diesem) wochenende|(vergleichen|wechseln) (und|sie)", "Werbesprache"),
        (2, r"in (deiner|ihrer) filiale|highlights|jetzt neu|entdecke|lieblings", "Werbesprache"),
        (3, r"\d{1,2} ?(%|prozent)( rabatt| reduziert| sparen| off| auf)?", "Prozent-Rabatt"),
        (4, r"\b(rabatt|gutschein\w*|sale|schnäppchen|sonderangebot|black (friday|week)|cyber monday|aktionscode|rabattcode)\b", "Werbeaktion"),
        (3, r"jetzt (sichern|shoppen|kaufen|zugreifen|entdecken|sparen|bestellen|wechseln)|nur (heute|noch|für kurze zeit)|shop now|exklusiv für (dich|sie)", "Kaufaufforderung"),
        (2, r"\bangebote?\b|neuheiten|kollektion|gratis|versandkostenfrei|bestseller|gewinnspiel|\bdeals?\b", "Werbebegriffe"),
    ],
}
P = {c: [(w, re.compile(rx, re.I | re.M | re.S), why) for w, rx, why in v] for c, v in P.items()}

SPAM_TEXT = [
    (3, r"(konto|zugang|karte|online-?banking).{0,60}(gesperrt|eingeschränkt|deaktiviert|ausgesetzt)", "droht mit Kontosperrung"),
    (2, r"(innerhalb von|binnen) \d+ (stunden|std)|umgehend .{0,30}(bestätigen|handeln|verifizieren)|sofort handeln", "setzt unter Zeitdruck"),
    (3, r"(daten|identität|konto|zahlungs\w+).{0,40}(verifizieren|legitimieren|aktualisieren sie|bestätigen sie)", "fordert Daten-Bestätigung"),
    (4, r"(sie haben|you have|you've) .{0,40}(gewonnen|won)\b.{0,80}(million|euro|€|\$|preis|prize)|lotterie|erbschaft von|inheritance", "Gewinn-/Erbschaftsversprechen"),
    (4, r"bitcoin.{0,60}(verdienen|überweisen|wallet|gewinn)|passives einkommen|schnell reich|garantierte rendite", "Geldversprechen"),
    (4, r"viagra|cialis|potenzmittel|casino.{0,30}bonus|heiße singles|schnell abnehmen", "typisches Spam-Thema"),
    (4, r"(webcam|kamera).{0,80}(aufgenommen|aufgezeichnet).{0,200}(bitcoin|zahl)", "Erpressungsversuch"),
    (3, r"(zollgebühr|versandgebühr|nachzahlung).{0,80}(paket|sendung|zustellung)|paket.{0,60}(zollgebühr|konnte nicht zugestellt).{0,150}(bezahlen|gebühr|klicken)", "angebliche Paketgebühr"),
]
SPAM_TEXT = [(w, re.compile(rx, re.I | re.S), why) for w, rx, why in SPAM_TEXT]

# Marke -> echte Domains. Marke im Absendernamen, aber fremde Domain = Betrugsverdacht
BRANDS = {
    "paypal": ("paypal.",), "amazon": ("amazon.", "amazonses."), "sparkasse": ("sparkasse", "s-kreditpartner.de", "dsv-gruppe.de"),
    "volksbank": ("volksbank", "vr.de", "vr-", "atruvia.de", "raiffeisen"), "postbank": ("postbank.", "deutsche-bank."),
    "commerzbank": ("commerzbank.",), "deutsche bank": ("deutsche-bank.", "db.com"), "comdirect": ("comdirect.",),
    "ing-diba": ("ing.de", "ing-diba.de"), "dkb": ("dkb.",), "dhl": ("dhl.", "deutschepost."), "hermes": ("hermes", "myhermes"),
    "netflix": ("netflix.",), "telekom": ("telekom.", "t-online.", "magenta"), "vodafone": ("vodafone.",),
    "apple": ("apple.",), "microsoft": ("microsoft", "office.", "live.com", "outlook.com"), "gmx": ("gmx.", "1und1.", "united-internet"),
    "elster": ("elster.",), "finanzamt": ("elster.", "bund.de", ".nrw.de", "finanzamt", "bayern.de", "fv."), "klarna": ("klarna.",), "ebay": ("ebay.",),
}
BAD_TLD = re.compile(r"\.(xyz|top|click|icu|buzz|cam|rest|quest|loan|gq|tk|ml|cf|ga|sbs|cfd)$")
EXEC = re.compile(r"\.(exe|scr|js|vbs|bat|cmd|com|jar|iso|img|lnk|hta|ps1|docm|xlsm)$", re.I)
DOC = [("rechnung", re.compile(r"rechnung|invoice|mahnung|beleg|quittung", re.I)),
       ("vertrag", re.compile(r"vertrag|kündigung|kuendigung|contract", re.I)),
       ("versicherung", re.compile(r"police|versicherung|beitrag", re.I)),
       ("reise", re.compile(r"ticket|boarding|buchung|voucher|reservierung", re.I)),
       ("finanzen", re.compile(r"kontoauszug|depotauszug|abrechnung", re.I)),
       ("steuer", re.compile(r"bescheid|steuer", re.I)),
       ("bewerbung", re.compile(r"lebenslauf|bewerbung|\bcv\b", re.I))]
NOREPLY = re.compile(r"(no-?_?reply|donotreply|noreply|newsletter|news|info|service|mailer|notification|marketing|support|bestellung|rechnung|kundenservice)", re.I)
SOCIAL = re.compile(r"(facebook|facebookmail|instagram|linkedin|xing|twitter|x\.com|tiktok|pinterest|snapchat|reddit|nextdoor|nebenan|threads|mastodon|youtube)")
FREEMAIL = {"gmx.de", "gmx.net", "gmx.at", "gmx.ch", "web.de", "gmail.com", "googlemail.com", "t-online.de", "outlook.com", "outlook.de",
            "hotmail.com", "hotmail.de", "yahoo.com", "yahoo.de", "icloud.com", "me.com", "freenet.de", "posteo.de", "mailbox.org",
            "proton.me", "protonmail.com", "live.de", "live.com", "aol.com", "arcor.de"}
IMPORTANT = [
    (3, r"\b(mahnung|zahlungserinnerung|letzte erinnerung|inkasso)\b", "Zahlung angemahnt"),
    (3, r"\b(frist|fristablauf|spätestens (bis|am)|widerspruch|einspruch)\b", "Frist genannt"),
    (3, r"kündigung|vorstellungsgespräch|steuerbescheid|einschreiben|aktenzeichen", "bedeutsames Dokument"),
    (2, r"\b(dringend|wichtig:|bitte um (rückmeldung|antwort|bestätigung)|antwort bis)\b", "Rückmeldung erbeten"),
    (2, r"terminbestätigung|(ihr|dein) termin|versicherungsschein|vertragsunterlagen|zahlbar bis|fällig am", "Termin/Unterlagen"),
]
IMPORTANT = [(w, re.compile(rx, re.I), why) for w, rx, why in IMPORTANT]
WORD = re.compile(r"[a-zäöüß][a-zäöüß0-9-]{3,29}", re.I)


def base_domain(host: str) -> str:
    p = (host or "").lower().strip(".").split(".")
    if len(p) >= 3 and p[-2] in ("co", "com", "org", "ac", "gov") and len(p[-1]) == 2:
        return ".".join(p[-3:])
    return ".".join(p[-2:])


def token_hash(token: str, salt: str) -> bytes:
    return hashlib.blake2b(token.lower().encode(), key=salt.encode(), digest_size=4).digest()


def features(m: Mail, salt: str) -> bytes:
    toks = {"from:" + m.from_addr, "dom:" + base_domain(m.domain)}
    toks |= {"s:" + w.lower() for w in WORD.findall(m.subject)}
    seen = []
    for w in WORD.findall(m.subject + " " + m.text):
        w = w.lower()
        if w not in seen:
            seen.append(w)
        if len(seen) >= 120:
            break
    return b"".join(sorted({token_hash(t, salt) for t in toks | set(seen)}))


def feature_set(blob: bytes | None) -> set:
    blob = blob or b""
    return set(struct.unpack(f">{len(blob) // 4}I", blob))


def analyze(m: Mail, contacts=frozenset(), own_addr: str = "") -> dict:
    """Reine Inhaltsanalyse, ohne Nutzerkorrekturen."""
    subj, text = m.subject, m.text[:8000]
    scores, why, strong = {}, {}, set()
    for cat, pats in P.items():
        for w, rx, label in pats:
            hs, ht = bool(rx.search(subj)), bool(rx.search(text))
            if hs or ht:
                scores[cat] = scores.get(cat, 0) + w * (1.4 if hs else 0) + w * (0.8 if ht else 0)
                why.setdefault(cat, []).append(label)
                if w >= 3:
                    strong.add(cat)

    h = m.headers
    bulk = bool(h.get("list-unsubscribe") or h.get("list-id")
                or re.search(r"bulk|list|junk", h.get("precedence", ""), re.I)
                or re.search(r"abbestellen|abmelden|abzumelden|unsubscribe", m.footer, re.I))
    local = m.from_addr.partition("@")[0]
    auto = bool(NOREPLY.search(local)) or h.get("auto-submitted", "no").lower() not in ("no", "")
    known = m.from_addr in contacts
    domain = base_domain(m.domain)

    def add(cat, pts, label, is_strong=False):
        scores[cat] = scores.get(cat, 0) + pts
        why.setdefault(cat, []).append(label)
        if is_strong:
            strong.add(cat)

    for a in m.attachments:
        for cat, rx in DOC:
            if rx.search(a):
                add(cat, 4, "passender Anhang", True)
                break
    if SOCIAL.search(domain):
        add("social", 4, "Absender ist ein soziales Netzwerk")

    human = not bulk and not auto
    if human:
        if domain in FREEMAIL or known:
            add("privat", 2.5, "bekannter Kontakt" if known else "Person als Absender")
        if h.get("in-reply-to"):
            add("arbeit" if scores.get("arbeit", 0) > scores.get("privat", 0) else "privat", 2, "Teil einer Unterhaltung")
    else:
        # Rundmails sprechen auch mit "Hallo ..." an – das ist kein Beleg für Privates/Berufliches
        for c in ("privat", "arbeit"):
            if c in scores and not (c == "arbeit" and "arbeit" in strong and not bulk):
                scores[c] *= 0.25
                strong.discard(c)
    if bulk:
        if scores.get("werbung"):
            add("werbung", 3, "Massenversand")
        elif scores.get("newsletter"):
            add("newsletter", 2, "Massenversand")
        else:
            add("newsletter", 2.2, "Massenversand mit Abmeldelink")
    elif human:
        scores["werbung"] = scores.get("werbung", 0) * 0.5

    # --- Spam/Betrug: mehrere unabhängige Hinweise nötig ---
    spam, sw, kinds = 0.0, [], set()
    for w, rx, label in SPAM_TEXT:
        if rx.search(subj + "\n" + text):
            spam += w
            sw.append(label)
            kinds.add("text")
    disp = m.from_name.lower()
    for brand, doms in BRANDS.items():
        if re.search(rf"\b{re.escape(brand)}\b", disp) and m.domain and not any(d in m.domain for d in doms):
            spam += 4
            sw.append(f"gibt sich als „{brand}“ aus, sendet aber von {domain}")
            kinds.add("brand")
            break
    auth = h.get("authentication-results", "").lower()
    if re.search(r"\b(dkim|spf|dmarc)=fail", auth):
        spam += 2
        sw.append("Absenderprüfung (SPF/DKIM/DMARC) fehlgeschlagen")
        kinds.add("auth")
    if BAD_TLD.search(m.domain):
        spam += 2
        sw.append("verdächtige Absender-Domain")
        kinds.add("dom")
    for txt, href in m.links:
        shown = re.search(r"\b((?:[\w-]+\.)+[a-z]{2,})\b", txt.lower())
        try:
            real = urlparse(href).hostname or ""
        except ValueError:
            real = ""
        if real and BAD_TLD.search(real) or re.fullmatch(r"[\d.]+", real or "x"):
            spam += 2
            sw.append("Link zu verdächtiger Adresse")
            kinds.add("link")
            break
        if shown and real and not bulk and base_domain(shown.group(1)) != base_domain(real):
            spam += 3
            sw.append(f"Link zeigt {base_domain(shown.group(1))}, führt aber zu {base_domain(real)}")
            kinds.add("link")
            break
    if any(EXEC.search(a) for a in m.attachments):
        spam += 3
        sw.append("potenziell gefährlicher Anhang")
        kinds.add("file")
    if known:
        spam = max(0, spam - 4)
    if spam >= 4:
        scores["spam"] = spam * (1.6 if len(kinds) > 1 else 0.9)
        why["spam"] = sw

    imp, iw = 0, []
    for w, rx, label in IMPORTANT:
        if rx.search(subj) or rx.search(text[:3000]):
            imp += w
            iw.append(label)
    if human and (known or h.get("in-reply-to")):
        imp += 2
        iw.append("persönliche Unterhaltung")
    if bulk:
        imp -= 2
    return {"scores": {k: round(v, 2) for k, v in scores.items() if v > 0},
            "why": {k: list(dict.fromkeys(v))[:4] for k, v in why.items()},
            "strong": sorted(strong), "bulk": bulk, "human": human, "known": known,
            "spam_kinds": len(kinds) if spam >= 4 else 0, "imp": imp, "imp_why": iw[:3]}
