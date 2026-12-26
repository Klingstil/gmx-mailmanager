"""Startpunkt des Cloud-Dienstes: python -m mailmanager"""
import os
import sys

import uvicorn

from . import config
from .auth import Auth
from .credentials import Credentials, load_key
from .db import DB
from .service import Service
from .web import create_app


def main():
    db = DB(config.data_dir() / "mailmanager.db")
    svc = Service(db, Credentials(db, load_key()))
    auth = Auth(db, os.environ.get("MAILMANAGER_SETUP_CODE"))
    if not auth.configured and not auth.setup_code:
        sys.exit("MAILMANAGER_SETUP_CODE fehlt (wird nur für die Ersteinrichtung gebraucht)")
    svc.start()
    try:
        # Nur lokal erreichbar; nach außen spricht ausschließlich der HTTPS-Proxy
        uvicorn.run(create_app(svc, auth, config.PUBLIC_HOST), host="127.0.0.1", port=config.PORT, log_level="warning",
                    access_log=False, proxy_headers=False, timeout_graceful_shutdown=5)
    finally:
        svc.shutdown()


if __name__ == "__main__":
    main()
