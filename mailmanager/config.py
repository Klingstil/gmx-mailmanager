"""Serverdaten, Pfade und Standardeinstellungen (alles über Umgebungsvariablen)."""
import os
from pathlib import Path

IMAP_HOST = os.environ.get("MAILMANAGER_IMAP_HOST", "imap.gmx.net")
IMAP_PORT = int(os.environ.get("MAILMANAGER_IMAP_PORT", "993"))
# Nur für Tests mit eigenem Server: zusätzliches CA-Zertifikat (Prüfung bleibt immer aktiv)
IMAP_CAFILE = os.environ.get("MAILMANAGER_IMAP_CAFILE") or None
PORT = int(os.environ.get("MAILMANAGER_PORT", "8765"))
PUBLIC_HOST = os.environ.get("MAILMANAGER_PUBLIC_HOST", f"localhost:{PORT}")

REVIEW = "KI-Prüfung"            # unklare Nachrichten
SPAMCHECK = "KI-Spamprüfung"     # erkannter Spam, wird nie automatisch geleert


def data_dir() -> Path:
    d = Path(os.environ.get("MAILMANAGER_HOME") or "data")
    d.mkdir(parents=True, exist_ok=True)
    d.chmod(0o700)
    return d


DEFAULTS = {
    "monitor": True,                # neue Mails erkennen und analysieren
    "auto_sort": False,             # neue Mails selbstständig verschieben (nach Bestätigung der Ordner)
    "auto_flag": True,              # Wichtiges mit Stern markieren (nur wenn auto_sort an)
    "keep_important_in_inbox": False,
    "auto_threshold": 0.65,         # darunter gilt eine Mail als unklar
    "poll_seconds": 300,            # Abrufintervall, falls IMAP-IDLE fehlt
    "sort_scope": "inbox",          # inbox | all
    "ad_days": 14, "newsletter_days": 14, "notify_days": 60, "old_days": 365,
    "ai_provider": "local",         # local | claude
    "ai_scope": "uncertain",        # uncertain | all
    "claude_model": "claude-haiku-5-5",
    "external_consent": False,
}
