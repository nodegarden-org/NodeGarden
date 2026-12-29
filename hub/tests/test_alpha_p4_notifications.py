"""D-9. Only public Settings projections cross into the connected reference."""
import io
import json
import os
from pathlib import Path
from urllib import request

from test_settings_api import client, db  # noqa: F401

ROOT = "/api/settings/notifications"
FIXTURE = (Path(__file__).resolve().parents[2] /
           "frontend/reference/manage/fixtures/notification-hub.json")


def test_notification_reference(client, db, monkeypatch, caplog):
    clock = "2026-12-17T10:00:00Z"
    monkeypatch.setattr("nodegarden.settings.api._now", lambda: clock)
    # Local test database only. Never issue a Telegram request.
    monkeypatch.setattr(request, "urlopen", lambda *_a, **_kw: io.BytesIO(b"{}"))
    config = dict(bot_token="fixture-" + "x" * 15, chat_id="fixture-" + "y" * 12)
    ids = {}

    def public(value):
        text = json.dumps(value)
        if any(v in text for v in config.values()):
            raise AssertionError("Unexpected credential echo")
        for original, stable in ids.items():
            text = text.replace(original, stable)
        # Compare the frozen P5 fields exactly. Check for credential leaks
        # above, before projecting out only the new correlation metadata.
        result = json.loads(text)
        if isinstance(result, dict):
            for item in result.get("items", [result]):
                if "success" in item:
                    for key in ("channel_id", "config_version", "test_id"):
                        item.pop(key)
                else:
                    for key in ("config_version", "last_test_id", "last_sent_current"):
                        item.pop(key)
        return result

    def read():
        return public(client.get(ROOT).json())

    expected = {"empty": read()}

    def add(label, enabled):
        response = client.post(ROOT, json=dict(channel_type="telegram", label=label,
                                              config=config, enabled=enabled))
        assert response.status_code == 201
        channel = response.json()
        key = channel["channel_id"]
        ids[key] = f"nc_{len(ids) + 1:016x}"
        assert public(channel) == read()["items"][-1]
        assert channel["enabled"] is enabled and channel["last_sent_at"] is None
        return ROOT + "/" + key

    path = add("Garden alerts", True)
    expected["newChannel"] = read()["items"][0]
    assert client.post(path + "/test").json()["success"]
    expected["typical"] = read()
    clock = "2026-12-17T12:00:00Z"
    second = add("Greenhouse", False)
    expected["multiple"] = read()
    assert client.delete(second).status_code == 204
    assert client.patch(path, json={"enabled": False}).status_code == 200
    expected["disabled"] = read()
    assert client.patch(ROOT + "/global", json={"enabled": False}).status_code == 200
    expected["muted"] = read()
    assert expected["muted"]["global_notifications_enabled"] is False
    assert expected["muted"]["items"][0]["enabled"] is False
    expected["sent"] = public(client.post(path + "/test").json())
    assert expected["sent"]["success"]
    before = read()["items"][0]
    expected["sentAt"] = before["last_sent_at"]
    assert expected["sentAt"] == clock
    conn = db.get_connection()

    def secret():
        return conn.execute("""SELECT secret_blob FROM hub_secrets
            JOIN notification_channels USING (secret_id)""").fetchone()[0]

    original = secret()
    for bad in ({"chat_id": "partial"}, dict(config, bot_token=" "),
                dict(config, bot_token="x"*513), dict(config, chat_id="y"*129)):
        assert client.patch(path, json={"config": bad}).status_code == 422
        assert secret() == original and read()["items"][0] == before

    def fail(*_args, **_kwargs):
        raise OSError(" ".join(config.values()))

    monkeypatch.setattr(request, "urlopen", fail)
    failure = client.post(path + "/test")
    assert failure.status_code == 200 and not public(failure.json())["success"]
    public(caplog.text)
    assert read()["items"][0] == before
    expected["failure"] = {"success": failure.json()["success"], "message": "Send failed"}
    conn.execute("UPDATE notification_channels SET secret_id=NULL")
    expected["missing"] = read()
    assert not expected["missing"]["items"][0]["configured"]
    expected["unconfigured"] = public(client.post(path + "/test").json())
    assert not expected["unconfigured"]["success"]
    replacement = dict(bot_token="x"*512, chat_id="y"*128)
    assert public(client.patch(path, json={"config": replacement}).json()) == before
    assert read()["items"][0] == before and secret() != original
    assert public(client.patch(path, json={"label": " Terrace "}).json()) == dict(before, label="Terrace")
    assert client.delete(path).status_code == 204
    assert read()["items"] == []
    if os.environ.get("NG_UPDATE_P45C_FIXTURE") == "1":
        FIXTURE.write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n")
    assert json.loads(FIXTURE.read_text()) == expected
