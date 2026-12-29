import json

from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.settings.api import _SETTING_VALIDATORS


def test_multiplier_validator_accepts_only_sane_integers():
    validator = _SETTING_VALIDATORS["multiplier"]

    assert validator(1)
    assert validator(2)
    assert validator(10)
    assert not validator(0)
    assert not validator(11)
    assert not validator(2.0)
    assert not validator(True)


def test_multiplier_is_seeded_with_default_two(tmp_path):
    db_path = str(tmp_path / "nodegarden.db")
    run_migrations(db_path)
    run_seed(db_path)

    import sqlite3

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT value_json FROM hub_settings WHERE setting_key = 'multiplier'"
    ).fetchone()
    conn.close()

    assert row is not None
    assert json.loads(row[0]) == 2
