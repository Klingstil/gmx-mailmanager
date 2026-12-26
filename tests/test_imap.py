"""Ende-zu-Ende gegen einen echten IMAP-Server (Dovecot, TLS)."""
import json
import time

import pytest

from mailmanager.cleanup import candidates
from mailmanager.mailbox import AuthError, Mailbox, MailError
from .conftest import PW, run
from .corpus import BULK, build, mk


def fill(svc, mails, folder="INBOX", flags=()):
    with svc.raw() as b:
        for m in mails:
            b.c.append(folder, m, flags)


def subjects(svc, folder):
    with svc.raw() as b:
        if folder not in b.folders:
            return None
        b.select(folder)
        u = b.uids()
        from mailmanager.parsing import parse
        return sorted(parse(v[0]).subject for v in b.fetch(u).values()) if u else []


def prepare(svc):
    fill(svc, [m for _, m in build()] * 1)
    run(svc, "scan", svc.scan)
    svc.propose_folders()
    return svc.apply_folders([f["id"] for f in svc.folder_list()])


def sort_all(svc):
    plan = {i["id"]: g["path"] for g in svc.sort_plan()["groups"] for i in g["items"]}
    return plan, run(svc, "sort", svc.sort_execute, plan)


def test_wrong_password_and_tls(server):
    with pytest.raises(AuthError):
        Mailbox("a@gmx.de", "falsch", "localhost", server["port"], server["ca"])
    with pytest.raises(MailError, match="Zertifikat"):
        Mailbox("a@gmx.de", PW, "localhost", server["port"])


def test_scan_reads_only_and_learns_contacts(env):
    fill(env, [m for _, m in build()])
    fill(env, [mk("ich@gmx.de", "x", "y", to="kontakt@irgendwo.de")], "Gesendet")
    run(env, "scan", env.scan)
    assert env.db.one("SELECT COUNT(*) n FROM messages")["n"] == len(build())
    assert "kontakt@irgendwo.de" in env.contacts()
    with env.raw() as b:
        b.select("INBOX")
        assert not b.uids("SEEN")
    assert "0 E-Mails neu" in run(env, "scan", env.scan)


def test_full_cycle_sort_and_undo(env):
    prepare(env)
    before = subjects(env, "INBOX")
    plan, _ = sort_all(env)
    assert len(plan) > 20
    after = subjects(env, "INBOX")
    assert len(after) == len(before) - len(plan)
    assert env.sort_plan()["groups"] == []                      # keine erneuten Verschiebungen
    run(env, "scan", env.scan)
    assert env.db.one("SELECT COUNT(*) n FROM messages")["n"] == len(before)
    for a in env.db.q("SELECT id FROM actions WHERE undoable=1"):
        run(env, "undo", env.undo, a["id"])
    assert subjects(env, "INBOX") == before


def test_cleanup_trash_undo_and_protection(env):
    prepare(env)
    inv = env.db.one("SELECT * FROM messages WHERE category='rechnung'")
    ids = [c["id"] for c in candidates(env.db) if c["preselect"]]
    assert len(ids) >= 8
    msg = run(env, "clean", env.cleanup_execute, ids + [inv["id"]])
    assert "1 geschützte" in msg
    trash = subjects(env, "Gelöscht")
    assert len(trash) == len(ids) and inv["subject"] not in trash
    run(env, "undo", env.undo, env.db.one("SELECT MAX(id) i FROM actions WHERE undoable=1")["i"])
    assert subjects(env, "Gelöscht") == [] and len(subjects(env, "INBOX")) == len(build())


def test_old_order_goes_to_trash_but_invoice_refused(env):
    fill(env, [mk("Shop <a@shop.de>", "Ihre Bestellung 4711 wurde versandt", "Bestellnummer 4711, Sendungsnummer 99.", 800),
               mk("Werk <r@werk.de>", "Ihre Rechnung", "Rechnungsnummer 5, Rechnungsbetrag 30 EUR", 2000)])
    run(env, "scan", env.scan)
    c = candidates(env.db)
    assert [(x["kind"], x["preselect"]) for x in c] == [("old", False)]
    msg = run(env, "clean", env.cleanup_execute, [r["id"] for r in env.db.q("SELECT id FROM messages")])
    assert "1 geschützte" in msg
    assert subjects(env, "Gelöscht") == ["Ihre Bestellung 4711 wurde versandt"] and subjects(env, "INBOX") == ["Ihre Rechnung"]


def test_duplicate_only_removed_if_original_exists(env):
    raw = build()[0][1]
    fill(env, [raw, raw])
    run(env, "scan", env.scan)
    c = candidates(env.db)[0]
    keep = env.db.one("SELECT * FROM messages WHERE id=?", c["keeper"])
    with env.raw() as b:                                       # Original verschwindet nach der Analyse
        b.select("INBOX", readonly=False)
        b.c.move([keep["uid"]], "Gelöscht")
    run(env, "clean", env.cleanup_execute, [c["id"]])
    assert len(subjects(env, "INBOX")) == 1


@pytest.mark.parametrize("missing", [("MOVE",), ("MOVE", "UIDPLUS")])
def test_move_without_extensions(env, missing):
    fill(env, [m for _, m in build()[:4]])
    with env.raw() as b:
        orig = b.c.has_capability
        b.c.has_capability = lambda c: c not in missing and orig(c)
        b.ensure_folder("Ziel/Unter & Ä")
        uv = b.select("INBOX")
        u = b.uids()
        k = b.keys(u)
        assert b.move("INBOX", uv, {u[0]: k[u[0]], u[1]: "falsche-kennung"}, b.name("Ziel/Unter & Ä")).keys() == {u[0]}
        if len(missing) == 2:                                   # fremde Löschmarkierung darf nicht mit entfernt werden
            b.select("INBOX", readonly=False)
            b.c.add_flags([u[2]], [b"\\Deleted"])
            with pytest.raises(MailError):
                b.move("INBOX", uv, {u[1]: k[u[1]]}, b.name("Ziel/Unter & Ä"))
    assert len(subjects(env, "INBOX")) == 3


def test_rename_and_merge(env):
    prepare(env)
    sort_all(env)
    f = {x["path"]: x for x in env.folder_list()}
    a = next(p for p in f if p.endswith("Rechnungen"))
    n = len(subjects(env, a))
    env.rename_folder(f[a]["id"], "Belege/Alle Rechnungen")
    assert len(subjects(env, "Belege/Alle Rechnungen")) == n
    assert env.sort_plan()["groups"] == []
    dst = next(x for x in env.folder_list() if x["path"] == "Bestellungen")
    old = len(subjects(env, "Bestellungen"))
    run(env, "merge", env.merge_folder, f[a]["id"], dst["id"])
    assert len(subjects(env, "Bestellungen")) == old + n
    run(env, "scan", env.scan)
    assert env.db.one("SELECT COUNT(*) n FROM messages")["n"] == len(build())


def wait(cond, sec=15):
    end = time.time() + sec
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def items(svc, kind=None):
    return svc.db.q("SELECT i.*, a.kind, a.origin FROM action_items i JOIN actions a ON a.id=i.action_id WHERE ? IS NULL OR a.kind=?", kind, kind)


def test_monitor_sorts_new_mail(env):
    """Regeln 4, 5, 6, 8: klar -> Ordner, unklar -> KI-Prüfung, Spam -> KI-Spamprüfung, alles protokolliert, nichts gelöscht."""
    prepare(env)
    env.db.update_settings({"monitor": True, "auto_sort": True})
    env.start()
    assert wait(lambda: env.db.get("marks") and env.mon["state"] == "aktiv")
    before = subjects(env, "INBOX")
    fill(env, [mk("Stadtwerke <r@neu.de>", "Mahnung zu Ihrer Rechnung", "Rechnungsnummer 99, Rechnungsbetrag 10 EUR, letzte Mahnung"),
               mk("Sparkasse <x@boese.xyz>", "Konto gesperrt", "Ihr Konto wurde gesperrt. Bestätigen Sie Ihre Daten innerhalb von 24 Stunden."),
               mk("Unklar <u@unklar.de>", "Zettel", "Lorem ipsum")])
    folder = next(x["path"] for x in env.folder_list() if "Rechnungen" in x["maps"])
    assert wait(lambda: len(items(env, "Automatisch sortiert")) == 3 and not env.db.q("SELECT 1 FROM messages WHERE pending=1"))
    assert "Mahnung zu Ihrer Rechnung" in subjects(env, folder)
    assert subjects(env, "KI-Spamprüfung") == ["Konto gesperrt"] and subjects(env, "KI-Prüfung") == ["Zettel"]
    assert subjects(env, "INBOX") == before and subjects(env, "Gelöscht") == [] and subjects(env, "Spamverdacht") == []
    assert all(i["state"] == "bestätigt" and i["reason"] and i["origin"] == "Automatik" for i in items(env, "Automatisch sortiert"))
    with env.raw() as b:
        b.select(folder)
        assert len(b.uids("FLAGGED")) == 1 and not b.uids("SEEN")
    env.disconnect()
    assert wait(lambda: env.mon["state"] == "aus") and not env.creds.get("gmx_password")


def test_one_click_back_to_inbox_is_permanent(env):
    """Regel 9"""
    fill(env, [mk("Unklar <u@unklar.de>", "Zettel", "Lorem ipsum")])
    run(env, "scan", env.scan)
    sort_all(env)
    assert subjects(env, "KI-Prüfung") == ["Zettel"]
    r = env.db.one("SELECT * FROM messages")
    assert env.move_one(r["id"], "inbox")["folder"] == "INBOX"
    assert subjects(env, "INBOX") == ["Zettel"] and subjects(env, "KI-Prüfung") == []
    assert env.sort_plan()["groups"] == [] and tuple(env.db.one("SELECT protected, review FROM messages")) == (1, 0)


def test_never_claims_unconfirmed_success(env, monkeypatch):
    """Regel 13: Ziel nicht bestätigt -> Fehler statt Erfolgsmeldung."""
    fill(env, [mk("Unklar <u@unklar.de>", "Zettel", "Lorem ipsum")] * 2)
    run(env, "scan", env.scan)
    ids = [r["id"] for r in env.db.q("SELECT id FROM messages")]
    monkeypatch.setattr(Mailbox, "_new_keys", lambda *a: {})
    with pytest.raises(MailError, match="nicht bestätigt"):
        env.move_one(ids[0], "target")
    assert [i["state"] for i in items(env)] == ["unbestätigt"]
    assert env.db.one("SELECT count FROM actions WHERE undoable=1")["count"] == 0
    monkeypatch.setattr(Mailbox, "move", lambda *a: {})                   # Server bewegt nichts
    with pytest.raises(MailError):
        env.move_one(ids[1], "target")
    assert "0 E-Mails nachweislich" in run(env, "sort", env.sort_execute, {ids[1]: "KI-Prüfung"})
    monkeypatch.undo()
    run(env, "undo", env.undo, env.db.one("SELECT id FROM actions WHERE undoable=1")["id"])   # auch Unbestätigtes ist auffindbar
    assert len(subjects(env, "INBOX")) == 2


def test_crash_during_move_is_reported_after_restart(env, monkeypatch):
    fill(env, [mk("Unklar <u@unklar.de>", "Zettel", "Lorem ipsum")])
    run(env, "scan", env.scan)
    aid = env.db.action("Automatisch sortiert", "→ x", "Automatik")
    env.db.x("INSERT INTO action_items(action_id,key,subject,from_folder,to_folder) VALUES(?,'k','Zettel','INBOX','KI-Prüfung')", aid)
    from mailmanager.service import Service
    Service(env.db, env.creds, env.factory)
    assert items(env)[0]["state"] == "unbestätigt" and "unterbrochen" in env.db.one("SELECT message m FROM errors")["m"]


def test_auto_retries_after_connection_loss(env, monkeypatch):
    prepare(env)
    env.db.update_settings({"auto_sort": True})
    with env.raw() as b:
        env.check_new(b)
        fill(env, [mk("Unklar <u@unklar.de>", "Zettel", "Lorem ipsum")])
        monkeypatch.setattr(Mailbox, "move", lambda *a: (_ for _ in ()).throw(OSError("weg")))
        with pytest.raises(OSError):
            env.check_new(b)
    monkeypatch.undo()
    assert "Zettel" in subjects(env, "INBOX")
    with env.raw() as b:
        env.check_new(b)
    assert "Zettel" in subjects(env, "KI-Prüfung")


def test_important_mail_rescued_from_gmx_spam(env):
    prepare(env)
    env.db.update_settings({"auto_sort": True})
    with env.raw() as b:
        env.check_new(b)
        fill(env, [mk("Hotel <r@hotel.de>", "Ihre Buchungsbestätigung", "Buchungsnummer 77, Ihre Reservierung ist bestätigt."),
                   mk("Lotto <a@g.top>", "Gewinn", "Sie haben 850.000 Euro gewonnen! Der Preis wartet.")], "Spamverdacht")
        env.check_new(b)
    assert subjects(env, "KI-Prüfung") == ["Ihre Buchungsbestätigung"] and subjects(env, "Spamverdacht") == ["Gewinn"]


def test_purge_needs_explicit_confirmation(env):
    from mailmanager import purge
    fill(env, [mk("A <a@b.de>", f"Müll {i}", "x") for i in range(3)], "Gelöscht")
    with env.raw() as b:
        l = purge.trash_list(env, b)
    two = [x["uid"] for x in l[:2]]
    p = purge.prepare(env, two)
    assert p["count"] == 2
    for t, w in ((p["token"], "ja"), ("falsch", "LÖSCHEN"), (p["token"], "")):
        with pytest.raises(MailError, match="nichts gelöscht"):
            purge.execute(env, t, w)
    assert len(subjects(env, "Gelöscht")) == 3
    purge._open[p["token"]]["until"] = 0
    with pytest.raises(MailError, match="abgelaufen"):
        purge.execute(env, p["token"], "LÖSCHEN")
    p = purge.prepare(env, two)
    assert purge.execute(env, p["token"], "löschen") == {"deleted": 2, "failed": 0}
    assert len(subjects(env, "Gelöscht")) == 1
    with pytest.raises(MailError):                                      # Freigabe gilt nur einmal
        purge.execute(env, p["token"], "LÖSCHEN")


def test_monitor_catches_up_after_offline_and_reconnects(env):
    fill(env, [build()[0][1]])
    env.db.update_settings({"monitor": True})
    with env.raw() as b:
        env.check_new(b)
    fill(env, [build()[3][1]])                                  # kommt an, während das Programm aus ist
    env.start()
    assert wait(lambda: env.mon["last_new"] == 1)
    env.stop.wait = lambda t: time.sleep(0.05)                  # Wartezeit im Test verkürzen
    env.mon_box.c.shutdown()
    fill(env, [build()[4][1]])
    assert wait(lambda: env.mon["last_new"] == 2)


def test_monitor_stops_after_rejected_login(env):
    env.db.update_settings({"monitor": True})
    env.creds.set("gmx_password", "falsch")
    tries = []
    f = env.factory
    env.factory = lambda *a: tries.append(1) or f(*a)
    env.start()
    assert wait(lambda: env.auth_failed)
    time.sleep(2.5)
    assert len(tries) == 1
    assert "falsch" not in json.dumps([dict(r) for r in env.db.q("SELECT * FROM errors")])
