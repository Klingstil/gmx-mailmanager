"""Zugang zur App: Einrichtungscode -> App-Passwort (scrypt) -> Geräte-Sitzung."""
import hashlib
import hmac
import os
import secrets
import time
from collections import defaultdict

MAX_AGE = 180 * 86400


def _hash(pw: str, salt: bytes) -> str:
    return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 2 ** 20).hex()


def sha(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


class Auth:
    def __init__(self, db, setup_code: str | None):
        self.db, self.setup_code = db, setup_code
        self.fails: dict[str, list[float]] = defaultdict(list)

    @property
    def configured(self):
        return bool(self.db.get("auth"))

    def _gate(self, ip):
        now = time.time()
        for k in list(self.fails):
            self.fails[k] = [t for t in self.fails[k] if now - t < 900]
            if not self.fails[k]:
                del self.fails[k]
        if len(self.fails.get(ip, [])) >= 5 or sum(map(len, self.fails.values())) >= 60:
            raise PermissionError("Zu viele Fehlversuche. Bitte 15 Minuten warten.")

    def _fail(self, ip, msg):
        self.fails[ip].append(time.time())
        raise PermissionError(msg)

    def setup(self, ip, code, password, device):
        if self.configured:
            raise PermissionError("Die App ist bereits eingerichtet.")
        self._gate(ip)
        if not self.setup_code or not hmac.compare_digest(code.strip().upper().encode(), self.setup_code.upper().encode()):
            self._fail(ip, "Der Einrichtungscode stimmt nicht.")
        if not 12 <= len(password) <= 200:
            raise ValueError("Das App-Passwort braucht mindestens 12 Zeichen.")
        self._store(password)
        return self._session(device)

    def _store(self, password):
        salt = os.urandom(16)
        self.db.put("auth", {"salt": salt.hex(), "hash": _hash(password, salt)})

    def check(self, ip, password):
        self._gate(ip)
        a = self.db.get("auth")
        if not a or len(password) > 200 or not hmac.compare_digest(_hash(password, bytes.fromhex(a["salt"])), a["hash"]):
            self._fail(ip, "Das App-Passwort stimmt nicht.")

    def login(self, ip, password, device):
        self.check(ip, password)
        self.fails.pop(ip, None)
        return self._session(device)

    def change(self, ip, old, new, device):
        self.check(ip, old)
        if not 12 <= len(new) <= 200:
            raise ValueError("Das App-Passwort braucht mindestens 12 Zeichen.")
        self._store(new)
        self.db.x("DELETE FROM sessions")
        return self._session(device)

    def _session(self, device):
        t, now = secrets.token_urlsafe(32), int(time.time())
        self.db.x("INSERT INTO sessions VALUES(?,?,?,?)", sha(t), now, now, device[:60])
        self.db.action("Anmeldung", f"App geöffnet auf: {device[:60]}")
        return t

    def valid(self, token) -> bool:
        if not token:
            return False
        r, now = self.db.one("SELECT * FROM sessions WHERE hash=?", sha(token)), time.time()
        if not r or now - r["last"] > MAX_AGE:
            return False
        if now - r["last"] > 3600:
            self.db.x("UPDATE sessions SET last=? WHERE hash=?", int(now), r["hash"])
        return True
