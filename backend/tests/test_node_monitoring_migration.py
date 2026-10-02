"""Upgrade the complete Alembic chain only against a disposable database."""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app import config as app_config


def test_complete_chain_node_alert_upgrade_downgrade_and_cascade(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'migration.sqlite3'}"
    monkeypatch.setattr(app_config, "get_settings", lambda: SimpleNamespace(database_url=url))
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    assert ScriptDirectory.from_config(config).get_heads() == ["0009_script_icon"]
    command.upgrade(config, "0007_node_alerts")
    legacy = create_engine(url)
    from app.core.security import hash_password, verify_password
    token = 'sa_' + 'x' * 43
    legacy_hash = hash_password(token)
    with legacy.begin() as db:
        db.execute(text("INSERT INTO nodes (id,slug,is_local,enabled,auth_token_hash) VALUES (40,'legacy-auth',0,1,:hash)"), {'hash': legacy_hash})
        db.execute(text("INSERT INTO scripts (id,slug,name,manifest_path,manifest_hash) VALUES (30,'fixture','Fixture','synthetic','synthetic')"))
        db.execute(text("INSERT INTO instances (id,script_id,name) VALUES (30,30,'Fixture')"))
        db.execute(text("INSERT INTO runs (id,instance_id,script_slug,trigger_type,status,started_at,finished_at) VALUES (30,30,'fixture','manual','success','2026-01-01','2026-01-01')"))
        db.execute(text("INSERT INTO runs (id,instance_id,script_slug,trigger_type,status,started_at) VALUES (31,30,'fixture','manual','running','2026-01-01')"))
        db.execute(text("UPDATE instances SET last_run_id=30 WHERE id=30"))
    legacy.dispose()
    command.upgrade(config, "head")
    engine = create_engine(url)
    try:
        columns = {column["name"] for column in inspect(engine).get_columns("runs")}
        assert {"retry_at", "retry_attempt", "cancel_requested_at", "result_received_at"} <= columns
        assert "icon_svg" in {column["name"] for column in inspect(engine).get_columns("scripts")}
        with engine.connect() as db:
            assert db.scalar(text("SELECT icon_svg FROM scripts WHERE id=30")) is None
        with engine.connect() as db:
            assert db.scalar(text("SELECT result_received_at FROM runs WHERE id=30")) is not None
            assert db.scalar(text("SELECT result_received_at FROM runs WHERE id=31")) is None
            assert db.scalar(text("SELECT last_run_id FROM instances WHERE id=30")) == 30
        assert 'ix_nodes_auth_token_hash' in {i['name'] for i in inspect(engine).get_indexes('nodes')}
        with engine.begin() as db:
            assert db.scalar(text("SELECT auth_token_legacy_hash FROM nodes WHERE id=40")) == legacy_hash
            db.execute(text("UPDATE nodes SET auth_token_hash='sha256:synthetic' WHERE id=40"))
        assert {"node_alerts", "node_alert_deliveries", "node_metrics"} <= set(inspect(engine).get_table_names())
        now = datetime.now(UTC).isoformat()
        with engine.begin() as db:
            db.exec_driver_sql("PRAGMA foreign_keys=ON")
            db.execute(text("INSERT INTO node_metrics (node_id,ts,cpu_percent) VALUES (1,:now,5)"), {"now": now})
            db.execute(text("INSERT INTO nodes (id,slug,is_local,enabled) VALUES (20,'migration-test',0,1)"))
            db.execute(text("INSERT INTO notification_channels (id,name,type,apprise_url_blob,enabled) VALUES (20,'mock','mock','synthetic',1)"))
            db.execute(text("INSERT INTO notification_rules (id,name,scope,event,channel_id,min_interval_sec,enabled) VALUES (20,'mock','global','node_resource',20,0,1)"))
            db.execute(text("INSERT INTO node_alerts (id,node_id,kind,status,severity,started_at,activated_at,last_observed_at,observations) VALUES (20,20,'cpu','active','warning',:now,:now,:now,2)"), {"now": now})
            db.execute(text("INSERT INTO node_alert_deliveries (alert_id,rule_id,event,status,attempts,next_attempt_at) VALUES (20,20,'node_resource','pending',0,:now)"), {"now": now})
            db.execute(text("DELETE FROM nodes WHERE id=20"))
            assert db.scalar(text("SELECT count(*) FROM node_alerts")) == 0
            assert db.scalar(text("SELECT count(*) FROM node_alert_deliveries")) == 0
        engine.dispose()
        command.downgrade(config, "0006_retry_intent")
        assert "node_alerts" not in inspect(engine).get_table_names()
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM node_metrics")) == 1
            assert db.scalar(text("SELECT count(*) FROM runs")) == 2
            assert db.scalar(text("SELECT last_run_id FROM instances WHERE id=30")) == 30
            assert verify_password(token, db.scalar(text("SELECT auth_token_hash FROM nodes WHERE id=40")))
        engine.dispose()
        command.upgrade(config, "head")
        assert "node_alerts" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
