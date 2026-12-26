import os
import shutil
import socket
import subprocess
import time

import pytest

from mailmanager.db import DB
from mailmanager.mailbox import Mailbox
from mailmanager.service import Service

USER, PW = "ich@gmx.de", "geheim-Pässwort1"
FOLDERS = {"Gesendet": "Sent", "Entwürfe": "Drafts", "Gelöscht": "Trash", "Spamverdacht": "Junk"}


class MemCreds:
    def __init__(self):
        self.d = {}

    def get(self, n):
        return self.d.get(n)

    def set(self, n, v, remember=True):
        self.d[n] = v
        return False

    def delete(self, n):
        self.d.pop(n, None)

    def source(self, n):
        return "Test" if n in self.d else "nicht gespeichert"

    def secure_store(self):
        return False


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def server():
    """Echter IMAP-Server mit TLS und GMX-ähnlichen deutschen Ordnern."""
    if not shutil.which("dovecot") or os.geteuid() != 0:
        pytest.skip("Dovecot (als root) nicht verfügbar")
    import tempfile
    d = tempfile.mkdtemp(prefix="dc")
    os.chmod(d, 0o755)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", d + "/k.pem", "-out", d + "/c.pem",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    port = _port()
    os.mkdir(d + "/mail")
    shutil.chown(d + "/mail", "nobody", "nogroup")
    boxes = "".join(f'mailbox "{n}" {{\n auto = subscribe\n special_use = \\{u}\n}}\n' for n, u in FOLDERS.items())
    with open(d + "/dc.conf", "w") as f:
        f.write(f"""base_dir = {d}/run
state_dir = {d}/state
log_path = {d}/log
protocols = imap
ssl = required
ssl_cert = <{d}/c.pem
ssl_key = <{d}/k.pem
auth_mechanisms = plain login
first_valid_uid = 1
mail_uid = nobody
mail_gid = nogroup
mail_home = {d}/mail/%u
mail_location = maildir:~/m:LAYOUT=fs
passdb {{
  driver = static
  args = password={PW}
}}
userdb {{
  driver = static
  args = uid=nobody gid=nogroup
}}
namespace inbox {{
  inbox = yes
  separator = /
{boxes}}}
service imap-login {{
  inet_listener imap {{
    port = 0
  }}
  inet_listener imaps {{
    address = 127.0.0.1
    port = {port}
    ssl = yes
  }}
}}
""")
    p = subprocess.Popen(["dovecot", "-F", "-c", d + "/dc.conf"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            if p.poll() is not None:
                raise RuntimeError(p.stdout.read().decode())
            time.sleep(0.05)
    yield {"port": port, "ca": d + "/c.pem", "dir": d}
    p.terminate()
    p.wait(10)
    shutil.rmtree(d, ignore_errors=True)


_u = 0


@pytest.fixture
def env(server, tmp_path):
    """Service + eigenes leeres Postfach je Test."""
    global _u
    _u += 1
    user = f"nutzer{_u}@gmx.de"

    def factory(email, pw):
        return Mailbox(email, pw, "localhost", server["port"], server["ca"])
    svc = Service(DB(tmp_path / "t.db"), MemCreds(), factory)
    svc.user = user
    svc.connect(user, PW)
    svc.raw = lambda: factory(user, PW)
    yield svc
    svc.shutdown()
    svc.db.c.close()


def run(svc, name, fn, *a):
    svc.start_job(name, fn, *a)
    svc.job_thread.join(60)
    assert svc.job["state"] == "fertig", svc.job
    return svc.job["message"]
