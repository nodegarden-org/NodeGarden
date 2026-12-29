from datetime import datetime, timezone

from demo_liveness_fixture import NODES, device_config, insert_demo_nodes

from nodegarden.api.nodes import get_node
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.liveness.service import LivenessService
from nodegarden.onboarding.config_validator import validate


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)


def test_demo_configs_use_the_canonical_schema():
    for node in NODES:
        config = device_config(node)
        assert "power_policy" in config
        assert "intervals" in config
        assert "power" not in config
        assert validate(
            config,
            has_camera=node.has_camera,
            psram_size=4 * 1024 * 1024 if node.has_camera else 0,
        ) == []


def test_demo_seed_leaves_connectivity_for_evaluator_and_air_aux_converges(tmp_path, request):
    db_path = str(tmp_path / "demo.db")
    run_migrations(db_path)
    run_seed(db_path)
    db = SQLiteManager(db_path)
    request.addfinalizer(db.close)
    with db.transaction() as conn:
        insert_demo_nodes(conn, NOW)

    conn = db.get_connection()
    assert conn.execute("SELECT COUNT(*) FROM node_runtime_state").fetchone()[0] == len(NODES)
    seeded_statuses = conn.execute(
        "SELECT DISTINCT connectivity_status FROM node_runtime_state"
    ).fetchall()
    assert [row["connectivity_status"] for row in seeded_statuses] == ["unknown"]
    assert conn.execute(
        "SELECT value_json FROM hub_settings WHERE setting_key = 'multiplier'"
    ).fetchone()["value_json"] == "2"

    conn.execute(
        "UPDATE node_runtime_state SET last_seen_at = '2026-07-26T12:00:00Z' "
        "WHERE node_id = 'demo_air_aux'"
    )
    before = get_node("demo_air_aux", db=db)
    assert before["connectivity_status"] == "unknown"
    assert before["last_seen_at"] == "2026-07-26T12:00:00Z"

    LivenessService(db, now_fn=lambda: NOW).evaluate_all(emit_transitions=False)
    after = get_node("demo_air_aux", db=db)
    assert after["connectivity_status"] == "offline"
    assert after["offline_since"] == "2026-08-01T12:00:00Z"
    assert conn.execute(
        "SELECT COUNT(*) FROM node_events "
        "WHERE node_id = 'demo_air_aux' AND category = 'connectivity'"
    ).fetchone()[0] == 0
