"""Settings N1. Real SQLite connections with controlled, local transports only."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
import secrets
from threading import Event
import urllib.request

import pytest
from fastapi import HTTPException

from nodegarden.alerts.notifier import NotificationDispatcher
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.init.seed import run_seed
from nodegarden.settings import api


@pytest.fixture
def db(tmp_path, monkeypatch):
    path = str(tmp_path / "notification.db")
    migrate.run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    monkeypatch.setattr(api, "_now", lambda: "2026-12-25T12:00:00Z")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *_a, **_k: io.BytesIO(b"{}"))
    yield manager
    manager.close()


def config():
    return {"bot_token": secrets.token_hex(12), "chat_id": secrets.token_hex(8)}


def add(db, pair):
    return api.create_notification(api.CreateChannelRequest(
        channel_type="telegram", label="same", config=pair), db)["channel_id"]


def current(db, cid):
    return next((item for item in api.list_notifications(db)["items"]
                 if item["channel_id"] == cid), None)


def patch(db, cid, **updates):
    return api.patch_notification(cid, api.PatchChannelRequest(**updates), db)


@pytest.mark.parametrize("action", ["replace", "replace_again", "delete", "new_test"])
@pytest.mark.parametrize("first_finishes_first", [False, True])
def test_late_test_cannot_stamp_another_target_or_attempt(
        db, monkeypatch, action, first_finishes_first):
    """A succeeds. B fails. No ordering of responses makes A current."""
    original = config()
    cid = add(db, original)
    began, release, second, finish = Event(), Event(), Event(), Event()

    def send(*args, **kwargs):
        assert not db.get_connection().in_transaction
        if not began.is_set():
            began.set()
            assert release.wait(5)
            return io.BytesIO(b"{}")
        second.set()
        assert finish.wait(5)
        raise OSError("local delivery failure")

    monkeypatch.setattr(urllib.request, "urlopen", send)
    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(api.test_notification, cid, db)
        try:
            assert began.wait(5)
            if action == "delete":
                api.delete_notification(cid, db)
                release.set()
                assert not a.result()["success"]
                assert current(db, cid) is None
                return
            if action.startswith("replace"):
                patch(db, cid, config=config())
            if action == "replace_again":
                patch(db, cid, config=original)
            b = pool.submit(api.test_notification, cid, db)
            assert second.wait(5)
            if first_finishes_first:
                release.set()
                older = a.result()
                finish.set()
                newer = b.result()
            else:
                finish.set()
                newer = b.result()
                release.set()
                older = a.result()
        finally:
            release.set()
            finish.set()
    row = current(db, cid)
    assert row["last_sent_at"] is None
    assert not older["success"] and not newer["success"]
    assert newer["test_id"] == row["last_test_id"] != older["test_id"]
    assert row["config_version"] == newer["config_version"]
    assert (older["config_version"] == row["config_version"]) == (action == "new_test")


def test_same_second_replacement_and_manual_test_identity(db, monkeypatch):
    pair = config()
    cid = add(db, pair)
    initial = current(db, cid)
    patch(db, cid, enabled=False)
    api.patch_global_notifications(api.GlobalNotifRequest(enabled=False), db)
    result = api.test_notification(cid, db)
    old = current(db, cid)
    assert result["success"] and old["last_sent_at"]
    assert result["channel_id"] == cid
    assert initial["config_version"] == result["config_version"] == old["config_version"]
    assert result["test_id"] == old["last_test_id"] and old["last_sent_current"]
    new = patch(db, cid, config=pair)
    assert new["config_version"] > old["config_version"]
    assert new["last_test_id"] is None
    assert new["last_sent_at"] == old["last_sent_at"] and not new["last_sent_current"]
    with pytest.raises(HTTPException) as conflict:
        api.test_notification(cid, db, api.TestChannelRequest(config_version=old["config_version"]))
    assert conflict.value.status_code == 409
    assert current(db, cid) == new
    fresh = api.test_notification(cid, db)
    assert fresh["success"] and current(db, cid)["last_sent_current"]
    assert not any(value in json.dumps([initial, old, result, new, fresh]) for value in pair.values())


@pytest.mark.parametrize("change,expected,following", [
    ("delete", "AC", "AC"), ("disable", "AC", "AC"),
    ("replace", "AC", "ADC"), ("revoke", "AC", "AC"),
    ("replace_again", "AC", "ABC"), ("mute", "A", ""),
    ("regular", "ABC", "ABC"), ("muted", "", ""),
])
def test_check_each_recipient_at_handoff(db, change, expected, following):
    """The second address has not reached the transport when A blocks."""
    pairs = {k: config() for k in "ABCD"}
    ids = {k: add(db, pairs[k]) for k in "ABC"}
    started, release = Event(), Event()
    calls = []

    def send(token, chat, text):
        assert not db.get_connection().in_transaction
        calls.append(next(k for k, p in pairs.items()
                          if p["bot_token"] == token and p["chat_id"] == chat))
        if len(calls) == 1:
            started.set()
            assert release.wait(5)

    def dispatch():
        NotificationDispatcher(db, sender=send)._dispatch("triggered", {"notify": True})

    if change == "muted":
        api.patch_global_notifications(api.GlobalNotifRequest(enabled=False), db)
        dispatch()
        assert not calls
        return

    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(dispatch)
        try:
            assert started.wait(5) and calls == ["A"]
            b = ids["B"]
            if change == "delete":
                api.delete_notification(b, db)
                assert current(db, b) is None
            elif change == "disable":
                assert not patch(db, b, enabled=False)["enabled"]
            elif change.startswith("replace"):
                patch(db, b, config=pairs["D"])
                if change == "replace_again":
                    patch(db, b, config=pairs["B"])
            elif change == "revoke":
                db.get_connection().execute(
                    "UPDATE hub_secrets SET status='revoked' WHERE secret_id="
                    "(SELECT secret_id FROM notification_channels WHERE channel_id=?)", (b,))
            elif change == "mute":
                api.patch_global_notifications(api.GlobalNotifRequest(enabled=False), db)
            assert calls == ["A"]
        finally:
            release.set()
        pending.result()
    assert "".join(calls) == expected
    if change.startswith("replace"):
        assert current(db, b)["last_sent_at"] is None
    calls.clear()
    dispatch()
    assert "".join(calls) == following
    if change.startswith("replace"):
        assert current(db, b)["last_sent_current"]


def test_upgrade_preserves_channel_and_marks_unattributed_history(tmp_path, monkeypatch):
    path = str(tmp_path / "upgrade.db")
    discover = migrate._discover_migrations
    with monkeypatch.context() as m:
        m.setattr(migrate, "_discover_migrations", lambda: [x for x in discover() if x[0] <= 24])
        migrate.run_migrations(path)
    db = SQLiteManager(path)
    db.get_connection().execute(
        "INSERT INTO notification_channels (channel_id,channel_type,label,enabled,"
        "last_sent_at,created_at,updated_at) VALUES ('nc_old','telegram','Old',0,'t','t','t')")
    migrate.run_migrations(path)
    migrate.run_migrations(path)
    row = current(db, "nc_old")
    assert not row["enabled"] and row["last_sent_at"] == "t"
    assert row["config_version"] == 1 and row["last_test_id"] is None
    assert not row["last_sent_current"]
    db.close()


def test_waiting_alert_cannot_move_to_new_destination(db):
    """An earlier job still occupies the worker when this one is queued."""
    original, replacement = config(), config()
    cid = add(db, original)
    calls = []

    def send(token, chat, text):
        calls.append("replacement" if chat == replacement["chat_id"] else "other")

    dispatcher = NotificationDispatcher(db, sender=send)
    dispatcher.notify("triggered", {"notify": True})
    patch(db, cid, config=replacement)
    add(db, config())
    dispatcher._dispatch(*dispatcher._q.get_nowait())
    assert calls == []
    dispatcher.notify("triggered", {"notify": True})
    dispatcher._dispatch(*dispatcher._q.get_nowait())
    assert calls == ["replacement", "other"]
