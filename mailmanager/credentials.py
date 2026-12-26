"""Zugangsdaten verschlüsselt in der Datenbank (AES-256-GCM).

Der Schlüssel liegt getrennt von der Datenbank in einer nur für den Dienst lesbaren Datei.
Er muss auf dem Server liegen, weil der Dienst auch bei ausgeschaltetem Handy arbeiten soll.
"""
import base64
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def load_key() -> bytes:
    cred = os.environ.get("CREDENTIALS_DIRECTORY")
    p = os.environ.get("MAILMANAGER_KEY_FILE") or (f"{cred}/key" if cred else None)
    if not p:
        raise SystemExit("MAILMANAGER_KEY_FILE fehlt (Datei mit 64 Hex-Zeichen, z. B. aus: openssl rand -hex 32)")
    key = bytes.fromhex(Path(p).read_text().strip())
    if len(key) != 32:
        raise SystemExit("Der Schlüssel muss 32 Byte lang sein")
    return key


class Credentials:
    NAMES = ("gmx_password", "anthropic_api_key")

    def __init__(self, db, key: bytes):
        self.db, self.aes = db, AESGCM(key)

    def get(self, name: str) -> str | None:
        v = self.db.get("secret:" + name)
        if not v:
            return None
        raw = base64.b64decode(v)
        try:
            return self.aes.decrypt(raw[:12], raw[12:], name.encode()).decode()
        except InvalidTag:
            return None      # anderer Schlüssel: neu eingeben

    def set(self, name: str, value: str):
        assert name in self.NAMES
        n = os.urandom(12)
        self.db.put("secret:" + name, base64.b64encode(n + self.aes.encrypt(n, value.encode(), name.encode())).decode())

    def delete(self, name: str):
        self.db.x("DELETE FROM kv WHERE k=?", "secret:" + name)
