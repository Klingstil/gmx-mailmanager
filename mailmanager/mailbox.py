"""IMAP-Zugriff. Diese Klasse kennt bewusst keine Funktion zum endgültigen Löschen.
Das gibt es nur in purge.py und nur mit einer vom Nutzer bestätigten Einmal-Freigabe."""
import ssl

from imapclient import IMAPClient
from imapclient.exceptions import IMAPClientError, LoginError

from . import config
from .parsing import KEY_FIELDS, message_key

ROLE_FLAGS = {b"\\trash": "trash", b"\\junk": "spam", b"\\sent": "sent", b"\\drafts": "drafts"}
ROLE_NAMES = {"trash": ("gelöscht", "papierkorb", "trash", "deleted", "gelöschte objekte"),
              "spam": ("spamverdacht", "spam", "junk"), "sent": ("gesendet", "gesendete objekte", "sent"),
              "drafts": ("entwürfe", "drafts"), "outbox": ("postausgang", "outbox")}
MAX_BYTES = 262144


class MailError(Exception):
    """Fehler mit verständlicher Meldung für die Oberfläche."""


class AuthError(MailError):
    pass


LOGIN_HELP = ("GMX hat die Anmeldung abgelehnt. Bitte prüfen: (1) Ist in GMX unter E-Mail → Einstellungen → "
              "„POP3 & IMAP“ der Zugriff erlaubt? Er ist standardmäßig aus und wird bei längerer Nichtnutzung wieder "
              "abgeschaltet. (2) Bei aktiver Zwei-Faktor-Anmeldung wird ein anwendungsspezifisches Passwort benötigt. "
              "(3) Stimmen E-Mail-Adresse und Passwort?")


class Mailbox:
    def __init__(self, email: str, password: str, host=None, port=None, cafile=None):
        ctx = ssl.create_default_context()
        if cafile or config.IMAP_CAFILE:
            ctx.load_verify_locations(cafile or config.IMAP_CAFILE)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        try:
            self.c = IMAPClient(host or config.IMAP_HOST, port=port or config.IMAP_PORT, ssl=True,
                                ssl_context=ctx, timeout=60)
        except ssl.SSLError as e:
            raise MailError(f"Keine sichere Verbindung möglich, Zertifikatsprüfung fehlgeschlagen ({e.__class__.__name__}).")
        except OSError as e:
            raise MailError(f"Mailserver nicht erreichbar. Internetverbindung prüfen. ({e.__class__.__name__})")
        try:
            if not password.isascii() and self.c.has_capability("AUTH=PLAIN"):
                self.c.plain_login(email, password)
            else:
                self.c.login(email, password)
        except LoginError:
            self.close()
            raise AuthError(LOGIN_HELP)
        except (UnicodeError, IMAPClientError, OSError) as e:
            self.close()
            raise MailError(f"Anmeldung unterbrochen ({e.__class__.__name__}).")
        self.delim, self.prefix = "/", ""
        self.refresh()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        try:
            self.c.logout()
        except Exception:
            try:
                self.c.shutdown()
            except Exception:
                pass

    # --- Ordner ---
    def refresh(self):
        self.folders, self.roles = [], {"inbox": "INBOX"}
        for flags, delim, name in self.c.list_folders():
            low = {f.lower() for f in flags}
            if delim:
                self.delim = delim.decode() if isinstance(delim, bytes) else delim
            for f, role in ROLE_FLAGS.items():
                if f in low:
                    self.roles[role] = name
            if b"\\noselect" not in low and b"\\nonexistent" not in low:
                self.folders.append(name)
        for role, names in ROLE_NAMES.items():
            if role not in self.roles:
                hit = [f for f in self.folders if self.path(f).lower() in names]
                hit.sort(key=lambda f: names.index(self.path(f).lower()))
                if hit:
                    self.roles[role] = hit[0]
        if self.c.has_capability("NAMESPACE"):
            try:
                p = self.c.namespace().personal
                self.prefix = (p[0][0] or "") if p else ""
            except Exception:
                pass

    def path(self, name: str) -> str:
        if self.prefix and name.startswith(self.prefix):
            name = name[len(self.prefix):]
        return name.replace(self.delim, "/")

    def name(self, path: str) -> str:
        return path if path.upper() == "INBOX" else self.prefix + path.replace("/", self.delim)

    def ensure_folder(self, path: str) -> bool:
        """Legt Ordner samt Oberordnern an. True, wenn etwas Neues entstand."""
        created = False
        parts = path.split("/")
        for i in range(1, len(parts) + 1):
            n = self.name("/".join(parts[:i]))
            if n not in self.folders:
                if not self.c.folder_exists(n):
                    self.c.create_folder(n)
                    if not self.c.folder_exists(n):
                        raise MailError(f"Ordner „{self.path(n)}“ konnte in GMX nicht angelegt werden.")
                    created = True
                self.folders.append(n)
                try:
                    self.c.subscribe_folder(n)
                except IMAPClientError:
                    pass
        return created

    def rename_folder(self, old: str, new: str):
        parent = new.rpartition("/")[0]
        if parent:
            self.ensure_folder(parent)
        self.c.rename_folder(self.name(old), self.name(new))
        for f, call in ((old, self.c.unsubscribe_folder), (new, self.c.subscribe_folder)):
            try:
                call(self.name(f))
            except IMAPClientError:
                pass
        self.refresh()

    # --- Nachrichten ---
    def select(self, folder: str, readonly=True):
        r = self.c.select_folder(folder, readonly=readonly)
        self.uidvalidity = int(r[b"UIDVALIDITY"])
        self.uidnext = int(r.get(b"UIDNEXT") or 0)
        return self.uidvalidity

    def uids(self, criteria="ALL"):
        return self.c.search(criteria)

    def fetch(self, uids):
        """uid -> (Rohdaten bis 256 KB, Größe, gelesen, Stern). Ändert den Gelesen-Status nicht."""
        out = {}
        for uid, d in self.c.fetch(uids, [f"BODY.PEEK[]<0.{MAX_BYTES}>", "RFC822.SIZE", "FLAGS"]).items():
            raw = next((v for k, v in d.items() if k.startswith(b"BODY[]")), None)
            if raw is None:
                continue
            fl = {f.lower() for f in d.get(b"FLAGS", ())}
            out[uid] = (raw, int(d.get(b"RFC822.SIZE", len(raw))), b"\\seen" in fl, b"\\flagged" in fl)
        return out

    def flags(self, uids):
        return {u: {f.lower() for f in fl} for u, fl in self.c.get_flags(uids).items()}

    def keys(self, uids) -> dict:
        out = {}
        for uid, d in self.c.fetch(uids, [KEY_FIELDS]).items():
            raw = next((v for k, v in d.items() if k.startswith(b"BODY[HEADER")), None)
            if raw is not None:
                out[uid] = message_key(raw)
        return out

    def recipients(self, uids) -> set:
        from email import message_from_bytes
        from email.utils import getaddresses
        res = set()
        for d in self.c.fetch(uids, ["BODY.PEEK[HEADER.FIELDS (TO CC)]"]).values():
            raw = next((v for k, v in d.items() if k.startswith(b"BODY[HEADER")), b"")
            m = message_from_bytes(raw)
            res |= {a.lower() for _, a in getaddresses([str(v) for v in m.get_all("To", []) + m.get_all("Cc", [])]) if "@" in a}
        return res

    def star(self, uids):
        """Setzt den Stern und gibt nur die UIDs zurück, bei denen er nachweislich sitzt."""
        self.c.add_flags(uids, [b"\\Flagged"])
        return [u for u, f in self.flags(uids).items() if b"\\flagged" in f]

    def find(self, folder: str, key: str, message_id: str | None):
        """UID einer Nachricht anhand ihrer Kennung suchen (für Wiederherstellung)."""
        uv = self.select(folder)
        cand = self.uids(["HEADER", "Message-ID", message_id]) if message_id and message_id.isascii() else self.uids()[-500:]
        for uid, k in (self.keys(cand) if cand else {}).items():
            if k == key:
                return uv, uid
        return None

    def move(self, src: str, uidvalidity: int, items: dict, dst: str) -> dict:
        """items: uid -> erwartete Kennung. Rückgabe: uid -> (uidvalidity, neue uid | None).

        Vor dem Verschieben wird geprüft, dass jede UID noch zur analysierten Nachricht gehört."""
        if src == dst or not items:
            return {}
        if dst not in self.folders:
            raise MailError(f"Zielordner „{self.path(dst)}“ existiert nicht.")
        before = int(self.c.folder_status(dst, ["UIDNEXT"])[b"UIDNEXT"])
        if self.select(src, readonly=False) != uidvalidity:
            raise MailError(f"Ordner „{self.path(src)}“ wurde auf dem Server neu aufgebaut. Bitte Postfach neu analysieren.")
        actual = self.keys(list(items))
        ok = [u for u, k in items.items() if actual.get(u) == k]
        if not ok:
            return {}
        if self.c.has_capability("MOVE"):
            self.c.move(ok, dst)
        else:
            if not self.c.has_capability("UIDPLUS") and self.uids("DELETED"):
                raise MailError(f"Im Ordner „{self.path(src)}“ liegen zum Löschen vorgemerkte Nachrichten. Zur Sicherheit "
                                "wurde nichts verschoben. Bitte räume sie zuerst in GMX auf.")
            self.c.copy(ok, dst)
            arrived = self._new_keys(dst, before)
            self.select(src, readonly=False)
            # Quelle nur entfernen, wenn die Kopie nachweislich angekommen ist
            pool = list(arrived.values())
            ok = [u for u in ok if items[u] in pool and (pool.remove(items[u]) or True)]
            if not ok:
                raise MailError("Kopie im Zielordner nicht bestätigt, nichts wurde entfernt.")
            self.c.add_flags(ok, [b"\\Deleted"], silent=True)
            if self.c.has_capability("UIDPLUS"):
                self.c.uid_expunge(ok)
            else:
                self.c.expunge()
        left = set(self.uids()) if ok else set()
        moved = [u for u in ok if u not in left]
        new = self._new_keys(dst, before)
        res = {}
        for u in sorted(moved):
            hit = next((n for n in sorted(new) if new[n] == items[u]), None)
            if hit is not None:
                del new[hit]
            res[u] = (self.uidvalidity, hit)
        return res

    def _new_keys(self, folder, first_uid):
        self.select(folder)
        uids = [u for u in self.uids(["UID", f"{first_uid}:*"]) if u >= first_uid]
        return self.keys(uids) if uids else {}
