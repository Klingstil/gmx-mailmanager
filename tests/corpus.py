"""Realistische, frei erfundene Beispiel-E-Mails mit erwarteter Kategorie."""
import time
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timezone

BULK = {"List-Unsubscribe": "<https://example.com/u>", "Precedence": "bulk"}
_n = 0


def mk(frm, subj, body, days=1, headers=None, html=None, attach=(), to="ich@gmx.de", mid=None):
    global _n
    _n += 1
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subj
    m["Date"] = format_datetime(datetime.fromtimestamp(time.time() - days * 86400, timezone.utc))
    m["Message-ID"] = mid or f"<{_n}.{int(days)}@test.local>"
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body)
    if html:
        m.add_alternative(html, subtype="html")
    for a in attach:
        m.add_attachment(b"%PDF-1.4 test", maintype="application", subtype="pdf", filename=a)
    return m.as_bytes()


# (erwartet, Absender, Betreff, Text, weitere Argumente)
MAILS = [
    ("rechnung", "Stadtwerke Musterstadt <rechnung@stadtwerke-muster.de>", "Ihre Rechnung für Oktober", "Sehr geehrte Damen und Herren,\nanbei Ihre Rechnung.\nRechnungsnummer: 4711-22\nRechnungsbetrag: 89,20 EUR, zahlbar bis 15.11.", dict(attach=["Rechnung_4711.pdf"])),
    ("rechnung", "Hosting GmbH <billing@hosting-muster.com>", "Zahlungserinnerung zu RE-2231", "Guten Tag,\nleider konnten wir noch keinen Zahlungseingang feststellen. Der Betrag von 24,00 EUR war fällig am 01.10.", {}),
    ("rechnung", "PayPal <service@paypal.de>", "Beleg für Ihre Zahlung an Fahrradladen Nord", "Hallo,\nSie haben eine Zahlung über 45,00 EUR an Fahrradladen Nord gesendet. Transaktionscode 8XY.", {}),
    ("bestellung", "Amazon.de <versandbestaetigung@amazon.de>", "Ihre Amazon.de-Bestellung wurde versandt", "Hallo,\nIhr Paket ist unterwegs. Bestellnummer 302-1234567-1234567. Lieferung morgen.", {}),
    ("bestellung", "Buchhandel <service@buch-muster.de>", "Danke für deine Bestellung", "Hallo Alex,\nwir haben deine Bestellung erhalten. Bestellnummer: B-9931\n1x Roman 14,99 EUR", {}),
    ("bestellung", "DHL Paket <noreply@dhl.de>", "Ihre DHL Sendung ist abholbereit", "Guten Tag,\nIhre Sendung liegt in der Packstation 112 für Sie bereit. Sendungsnummer 00340.", {}),
    ("versicherung", "Muster Versicherung AG <kundenservice@musterversicherung.de>", "Ihr Versicherungsschein zur Haftpflicht", "Sehr geehrte Damen und Herren,\nanbei erhalten Sie Ihren Versicherungsschein. Versicherungsnummer HP-88123.", dict(attach=["Police_HP88123.pdf"])),
    ("versicherung", "Gesunde Kasse <info@gesundekasse.de>", "Beitragsanpassung zum 1. Januar", "Guten Tag,\nder Zusatzbeitrag Ihrer Krankenkasse ändert sich zum Jahreswechsel. Ihre neue Beitragsanpassung finden Sie anbei.", {}),
    ("vertrag", "Mobilfunk Muster <service@mobil-muster.de>", "Kündigungsbestätigung", "Guten Tag,\nhiermit bestätigen wir Ihre Kündigung zum 31.12. Vertragsnummer 55512.", {}),
    ("vertrag", "Energie Nord <service@energie-nord.de>", "Preisanpassung Ihres Stromvertrags", "Sehr geehrte Damen und Herren,\nzum 1. März ändert sich Ihr Abschlag. Vertragsnummer 9911. Sie haben ein Sonderkündigungsrecht.", {}),
    ("steuer", "ELSTER <portal@elster.de>", "Neue Mitteilung zu Ihrer Steuererklärung", "Guten Tag,\nin Ihrem ELSTER-Postfach liegt der Steuerbescheid Ihres Finanzamts vor.", {}),
    ("finanzen", "Musterbank <info@musterbank.de>", "Ihr Kontoauszug liegt bereit", "Guten Tag,\nein neuer Kontoauszug ist in Ihrem elektronischen Postfach im Online-Banking verfügbar.", {}),
    ("finanzen", "Depot Direkt <service@depotdirekt.de>", "Wertpapierabrechnung vom 12.10.", "Guten Tag,\nzu Ihrem Depot liegt eine neue Wertpapierabrechnung vor.", {}),
    ("gesundheit", "Zahnarztpraxis Dr. Beispiel <praxis@zahnarzt-beispiel.de>", "Terminbestätigung", "Guten Tag,\nwir bestätigen Ihren Behandlungstermin am 14.11. um 9:30 Uhr in unserer Praxis.", {}),
    ("bewerbung", "HR Beispiel AG <jobs@beispiel-ag.de>", "Eingang Ihrer Bewerbung als Sachbearbeiter", "Sehr geehrte Damen und Herren,\nvielen Dank für Ihre Bewerbung. Gerne laden wir Sie zu einem Vorstellungsgespräch ein.", {}),
    ("reise", "Hotel Seeblick <reservierung@hotel-seeblick.de>", "Ihre Buchungsbestätigung", "Guten Tag,\nIhre Reservierung ist bestätigt. Buchungsnummer 7781. Anreise: 03.05., Abreise: 07.05.", {}),
    ("reise", "Deutsche Bahn <buchungsbestaetigung@bahn.de>", "Ihre Fahrkarte nach Hamburg", "Guten Tag,\nvielen Dank für Ihre Buchung. Auftragsnummer Q7X. Ihre Fahrt am 12.12. Das Online-Ticket finden Sie anbei.", dict(attach=["Ticket_Q7X.pdf"])),
    ("arbeit", "Kim Berger <kim.berger@firma-xy.de>", "Protokoll der Besprechung und Projektplan", "Hallo,\nanbei das Protokoll vom Meeting. Bitte bis Freitag Rückmeldung zum Projektplan, der Kunde wartet.\nViele Grüße\nKim", dict(headers={"In-Reply-To": "<x@y>"})),
    ("privat", "Toni Sommer <toni.sommer@gmx.de>", "Samstag", "Hi,\nkommst du am Wochenende zum Grillen? Bring gern Salat mit.\nLiebe Grüße\nToni", {}),
    ("privat", "Oma Erna <erna1941@t-online.de>", "Fotos vom Geburtstag", "Liebe Alex,\nhier die Bilder. Es war so schön mit der ganzen Familie.\nKuss, Oma", {}),
    ("konto", "Musterdienst <no-reply@musterdienst.com>", "Ihr Bestätigungscode", "Ihr Sicherheitscode lautet 123456. Er ist 10 Minuten gültig.", dict(days=120)),
    ("konto", "Streaming <no-reply@streaming-muster.com>", "Neue Anmeldung bei deinem Konto", "Hallo,\nes gab eine neue Anmeldung auf einem Gerät in Berlin.", dict(days=100)),
    ("social", "LinkedIn <messages-noreply@linkedin.com>", "Sie haben eine neue Kontaktanfrage", "Robin möchte sich mit Ihnen vernetzen.\nAbmelden", dict(days=90, headers=BULK)),
    ("social", "Facebook <notification@facebookmail.com>", "Jo hat dich in einem Beitrag markiert", "Jo hat dich in einem Beitrag markiert. Jetzt ansehen.", dict(days=80, headers=BULK)),
    ("newsletter", "Zeitung am Morgen <newsletter@zeitung-muster.de>", "Morning Briefing: Die Themen der Woche", "Guten Morgen,\ndas sind die Nachrichten dieser Woche. Zum Artikel. Weiterlesen im Browser.\n" + "Text " * 60 + "\nNewsletter abbestellen", dict(days=50, headers=BULK)),
    ("newsletter", "Garten Magazin <redaktion@garten-muster.de>", "Ausgabe 44: So kommt der Rasen durch den Winter", "Hallo,\nin dieser Ausgabe lesen Sie, wie Sie den Rasen pflegen. Mehr lesen.\n" + "Garten " * 60 + "\nNewsletter abbestellen", dict(days=60, headers=BULK)),
    ("werbung", "ModeShop <news@modeshop-muster.de>", "Nur heute: 30% Rabatt auf alles", "Hallo Alex,\nSALE! Jetzt shoppen und mit dem Gutschein HERBST sparen. Versandkostenfrei.\nHier abmelden", dict(days=40, headers=BULK)),
    ("werbung", "Versicherungsvergleich <info@vergleich-muster.de>", "Jetzt Kfz-Versicherung wechseln und sparen", "Hallo,\nexklusiv für Sie: bis zu 50% sparen. Jetzt wechseln und Gutschein sichern!\nNewsletter abbestellen", dict(days=45, headers=BULK)),
    ("werbung", "Elektro Markt <angebote@elektro-muster.de>", "Black Week Angebote", "Schnäppchen bis zu 60% reduziert. Kauf auf Rechnung möglich. Jetzt entdecken.\nAbmelden", dict(days=33, headers=BULK)),
    ("spam", "Sparkasse Kundenservice <info@sicherheit-konto.xyz>", "Ihr Konto wurde eingeschränkt", "Sehr geehrter Kunde,\nIhr Online-Banking wurde gesperrt. Bestätigen Sie Ihre Daten innerhalb von 24 Stunden.", dict(html='<p>Ihr Online-Banking wurde gesperrt. Bestätigen Sie Ihre Daten innerhalb von 24 Stunden.</p><a href="http://boese.top/x">www.sparkasse.de</a>')),
    ("spam", "DHL Support <track@paket-info.click>", "Zollgebühr für Ihre Sendung", "Ihr Paket konnte nicht zugestellt werden. Bitte die Zollgebühr von 1,99 EUR bezahlen.", {}),
    ("spam", "Lotto Zentrale <win@gewinn.top>", "Herzlichen Glückwunsch", "Sie haben 850.000 Euro gewonnen! Der Preis wartet. Senden Sie uns Ihre Daten.", {}),
]


def build():
    out = []
    for exp, frm, subj, body, kw in MAILS:
        out.append((exp, mk(frm, subj, body, **kw)))
    return out
