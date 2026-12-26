"""Rohnachricht -> Analyseobjekt. Der Text lebt nur im Arbeitsspeicher."""
import hashlib
import re
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.utils import getaddresses, parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

FOOTER = re.compile(r"(newsletter abbestellen|abmelden|abbestellen|abzumelden|unsubscribe|impressum|"
                    r"diese e-?mail wurde (automatisch|an)|sie erhalten diese e-?mail|"
                    r"you are receiving this|datenschutz(hinweise|erklärung))", re.I)


@dataclass
class Mail:
    key: str = ""
    message_id: str = ""
    from_name: str = ""
    from_addr: str = ""
    domain: str = ""
    to: list = field(default_factory=list)
    subject: str = ""
    date: int = 0
    text: str = ""
    footer: str = ""
    links: list = field(default_factory=list)      # (sichtbarer Text, Ziel)
    attachments: list = field(default_factory=list)
    headers: dict = field(default_factory=dict)
    list_id: str = ""
    text_hash: str = ""


class _Html(HTMLParser):
    BLOCK = {"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4", "table", "td"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self.skip, self.a = [], [], 0, None

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "title"):
            self.skip += 1
        elif tag == "a":
            self.a = [dict(attrs).get("href") or "", ""]
        if tag in self.BLOCK:
            self.out.append(" " if tag == "td" else "\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title") and self.skip:
            self.skip -= 1
        elif tag == "a" and self.a:
            self.links.append((self.a[1].strip()[:200], self.a[0][:500]))
            self.a = None

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)
            if self.a:
                self.a[1] += d


def html_to_text(html: str):
    p = _Html()
    try:
        p.feed(html)
        p.close()
    except Exception:
        pass
    return "".join(p.out), p.links


def _hdr(msg, name) -> str:
    try:
        v = msg.get(name)
    except Exception:
        v = None
    if v is None:
        return ""
    try:
        return re.sub(r"\s+", " ", str(make_header(decode_header(str(v))))).strip()
    except Exception:
        return re.sub(r"\s+", " ", str(v)).strip()


def message_key(raw_headers: bytes) -> str:
    """Stabile Kennung einer Nachricht, unabhängig von Ordner und UID."""
    msg = message_from_bytes(raw_headers, policy=policy.compat32)
    parts = [str(msg.get(h) or "").strip() for h in ("Message-ID", "Date", "From", "Subject")]
    norm = "\x1f".join(re.sub(r"\s+", " ", p) for p in parts)
    return hashlib.sha256(norm.encode("utf-8", "surrogateescape")).hexdigest()[:32]


KEY_FIELDS = "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID DATE FROM SUBJECT)]"


def parse(raw: bytes) -> Mail:
    msg = message_from_bytes(raw, policy=policy.compat32)
    m = Mail(key=message_key(raw))
    m.message_id = _hdr(msg, "Message-ID")
    name, addr = parseaddr(_hdr(msg, "From"))
    m.from_name, m.from_addr = name[:200], addr.lower()[:250]
    m.domain = m.from_addr.rpartition("@")[2]
    m.to = [a.lower() for _, a in getaddresses([_hdr(msg, "To"), _hdr(msg, "Cc")]) if "@" in a]
    m.subject = _hdr(msg, "Subject")[:500]
    try:
        m.date = int(parsedate_to_datetime(str(msg.get("Date"))).timestamp())
    except Exception:
        m.date = 0
    for h in ("List-Unsubscribe", "List-Id", "Precedence", "Auto-Submitted", "In-Reply-To", "Reply-To",
              "Authentication-Results", "X-Mailer", "Return-Path"):
        v = _hdr(msg, h)
        if v:
            m.headers[h.lower()] = v[:600]
    lid = re.search(r"<([^>]+)>", m.headers.get("list-id", ""))
    m.list_id = lid.group(1)[:150] if lid else ""

    plain, html = [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        fn = part.get_filename()
        if fn:
            try:
                fn = str(make_header(decode_header(fn)))
            except Exception:
                pass
            m.attachments.append(fn[:200])
            continue
        ct = part.get_content_type()
        if ct in ("text/plain", "text/html"):
            try:
                data = part.get_payload(decode=True) or b""
                try:
                    s = data.decode(part.get_content_charset() or "utf-8")
                except (LookupError, UnicodeDecodeError):
                    s = data.decode("cp1252", "replace")
            except Exception:
                continue
            (plain if ct == "text/plain" else html).append(s)
    html_text = ""
    if html:
        html_text, m.links = html_to_text("\n".join(html))
    text = "\n".join(plain)
    if len(text.strip()) < 40 and html_text:
        text = html_text
    text = re.sub(r"[ \t\u00a0\u200b\u200c\ufeff]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()[:20000]
    # Fußzeile abtrennen, damit Pflichtangaben die Einstufung nicht verfälschen
    cut = next((x.start() for x in FOOTER.finditer(text) if x.start() > len(text) * 0.45), None)
    m.text, m.footer = (text[:cut], text[cut:]) if cut else (text, "")
    norm = re.sub(r"\W+", "", text.lower()) + "|" + "|".join(sorted(m.attachments))
    m.text_hash = hashlib.sha256(norm.encode()).hexdigest()[:32]
    return m
