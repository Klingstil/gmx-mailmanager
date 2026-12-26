# KI-Mailmanager für GMX (iPhone und iPad)

Eine App für den Home-Bildschirm und ein kleiner Cloud-Dienst, der dein GMX-Postfach rund um die Uhr sortiert, auch wenn das iPhone aus ist. Ein PC wird weder zur Einrichtung noch im Betrieb gebraucht.

## So ist es aufgebaut

| Teil | Aufgabe |
|---|---|
| App (Web-App in Safari) | Anzeige und Bedienung. Kein App Store, kein Apple-Entwicklerkonto, kein Build. |
| Cloud-Dienst (Python, SQLite) | Hält die Verbindung zu GMX, analysiert, sortiert und protokolliert. |
| Caddy | Verschlüsselte Adresse (HTTPS) mit automatischem Zertifikat. |

**Laufende Kosten:** nur der Server. Ein kleiner Server mit 1 GB Arbeitsspeicher genügt, üblich sind etwa 4 bis 7 € im Monat. Das Sprachmodell Claude ist freiwillig und wird nach Verbrauch bezahlt (Haiku 5.5: grob geschätzt 0,30 $ je 1.000 gelesene E-Mails).

## Einrichtung auf dem iPhone

**1. GMX freischalten.** In Safari auf gmx.net anmelden, E-Mail → Einstellungen → „POP3 & IMAP“ öffnen, Zugriff erlauben. Mit Zwei-Faktor-Anmeldung zusätzlich in den Sicherheitseinstellungen ein anwendungsspezifisches Passwort erstellen. Stelle außerdem das Löschintervall für Papierkorb und Spam möglichst lang oder auf „nie“.

**2. Server mieten.** Bei einem Cloud-Anbieter mit Startskript-Feld („Cloud-init“ oder „User Data“, z. B. Hetzner Cloud) einen Server anlegen:
- Betriebssystem **Ubuntu 24.04**, kleinste Größe, öffentliche IPv4, Standort Deutschland
- Falls es eine Anbieter-Firewall gibt: Ports 80 und 443 erlauben
- In das Startskript-Feld den Inhalt von [`deploy/cloud-init.sh`](deploy/cloud-init.sh) einfügen und zwei Zeilen anpassen:
  - `REPO` = GitHub-Adresse dieses Projekts (`name/projekt`, muss öffentlich lesbar sein; es enthält keine Zugangsdaten)
  - `SETUP_CODE` = eigener Code mit mindestens 12 Zeichen (Buchstaben, Ziffern, Bindestrich)
- `DOMAIN` kann leer bleiben

**3. App öffnen.** Nach etwa 5 Minuten in Safari die Adresse aufrufen. Ohne eigene Domain besteht sie aus der Server-IP mit Bindestrichen, z. B. `https://203-0-113-5.sslip.io`. Einrichtungscode eingeben und ein eigenes App-Passwort festlegen.

**4. Auf den Home-Bildschirm.** In Safari auf Teilen → „Zum Home-Bildschirm“. Die App dort öffnen und einmal anmelden.

**5. Loslegen.** GMX verbinden → Analyse abwarten → Ordnervorschlag bestätigen → Sortier-Vorschau bestätigen → Mehr → Automatik → „Selbstständig einsortieren“ einschalten.

## Sicherheitsregeln

- **Keine KI-Löschung.** Endgültig löschen kannst nur du: Papierkorb → auswählen → das Wort LÖSCHEN eintippen. Die Freigabe gilt einmal, 5 Minuten und nur für genau diese E-Mails. Die Automatik legt auch nichts in den Papierkorb.
- **Im Zweifel geschützt.** Unklare E-Mails kommen nach „KI-Prüfung“ und sind nie zum Löschen vorausgewählt. Erst nach einem Jahr (einstellbar) erscheinen Unklares, alte Bestellungen und Reisen ohne Haken unter „Lange her“. Rechnungen, Verträge, Bank, Arbeit und Persönliches erscheinen dort nicht.
- **Spam bleibt abrufbar** in „KI-Spamprüfung“. Wichtige E-Mails, die GMX fälschlich als Spam ablegt, werden nach „KI-Prüfung“ geholt.
- **Keine falschen Erfolgsmeldungen.** Nach jeder Verschiebung sieht der Dienst bei GMX nach. Erst dann steht „von GMX bestätigt“ im Protokoll, sonst „nicht bestätigt“.
- **Ein Tipp zurück.** Jede E-Mail hat „Zurück in den Posteingang“ und wird danach nicht mehr automatisch bewegt.
- **Zugang.** App-Passwort (scrypt), Sperre nach 5 Fehlversuchen, nur HTTPS. Das GMX-Passwort liegt mit AES-256 verschlüsselt auf dem Server. Der Schlüssel liegt ebenfalls dort, sonst könnte der Dienst nicht ohne dich arbeiten: Wer den Server übernimmt, käme an das Passwort. Schütze deshalb das Konto beim Anbieter mit Zwei-Faktor-Anmeldung.
- **Gespeichert** werden Absender, Betreff, Datum, Einordnung, Wort-Prüfsummen und das Protokoll. E-Mail-Texte und Anhänge nicht.

## Grenzen

- Ohne Sprachmodell erkennt die Analyse Muster statt Zusammenhänge. Unklares landet dann häufiger in „KI-Prüfung“. Korrekturen verbessern das.
- Anhänge zeigt die App nur mit Namen an. Öffnen, Antworten und Schreiben gehen in der GMX-App.
- Die Hintergrundarbeit läuft nur, solange der Server läuft und bezahlt ist.

## Wenn etwas nicht klappt

| Problem | Lösung |
|---|---|
| Adresse lädt nicht | 10 Minuten warten, dann Ports 80/443 prüfen. Protokoll auf dem Server: `/var/log/mailmanager-install.log` |
| „GMX hat die Anmeldung abgelehnt“ | IMAP-Freigabe prüfen, bei Zwei-Faktor das anwendungsspezifische Passwort nutzen |
| App-Passwort vergessen | Server neu aufsetzen (wie Schritt 2). Dein Postfach bleibt unverändert, das Protokoll geht verloren. |
| Neue Programmversion | Server beim Anbieter neu aufsetzen, wie Schritt 2 |

## Für Entwickler

    pip install -r requirements-dev.txt
    python -m pytest            # IMAP-Tests brauchen Dovecot 2.3 und root, sonst werden sie übersprungen

    openssl rand -hex 32 > key
    MAILMANAGER_KEY_FILE=key MAILMANAGER_SETUP_CODE=TEST-CODE-1234 python -m mailmanager   # http://localhost:8765
