"""2026-10 前端重构所需的展示字段:脚本图标、每日执行统计、实例最近执行、主题色。

全部使用合成脚本与内存 SQLite,不读取真实 scripts/ 目录,也不执行任何脚本。
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import models  # noqa: F401
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.models.script import Script
from app.plugins.icon import load_script_icon, sanitize_svg
from app.services import script_service, settings_service

ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="currentColor" stroke-width="2"><rect x="3" y="4" width="18" height="18" rx="2"/>'
    '<path d="M9 16l2 2 4-4"/></svg>'
)
MANIFEST = "slug: {slug}\nname: 合成脚本 {slug}\nversion: 1.0.0\nicon: {icon}\n"
HEADERS = {"X-Requested-With": "fetch"}
ACCOUNT = {"username": "fixture-admin", "password": "SyntheticPassword123!"}


@pytest.fixture
def factory(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    from app import main
    from app.scheduler import engine as scheduling, executor

    for module in (main, scheduling, executor):
        monkeypatch.setattr(module, "SessionLocal", factory)
    yield factory
    engine.dispose()


@contextmanager
def api_client(factory):
    from app.deps import get_db_session
    from app.main import create_app

    app = create_app()

    def get_test_db():
        with factory() as db:
            yield db

    app.dependency_overrides[get_db_session] = get_test_db
    client = TestClient(app, base_url="http://test")
    try:
        response = client.post("/api/v1/auth/setup", json=ACCOUNT, headers=HEADERS)
        assert response.status_code == 200, response.text
        yield client
    finally:
        client.close()


def write_script(root: Path, slug: str, *, icon: str = "icon.svg", svg: str | None = ICON) -> Path:
    directory = root / slug
    directory.mkdir(parents=True)
    (directory / "manifest.yaml").write_text(MANIFEST.format(slug=slug, icon=icon), encoding="utf-8")
    (directory / "main.py").write_text("print('synthetic')\n", encoding="utf-8")
    if svg is not None:
        (directory / icon).write_text(svg, encoding="utf-8")
    return directory


# ============================================================
# SVG 白名单
# ============================================================
def test_sanitize_accepts_plain_line_icon_and_text_badge():
    assert sanitize_svg(f"  {ICON}\n") == ICON
    badge = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect x="3" y="3" width="18" '
        'height="18" rx="3"/><text x="12" y="15.5" font-size="9">JM</text></svg>'
    )
    assert sanitize_svg(badge) == badge


@pytest.mark.parametrize(
    "svg",
    [
        '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><path d="M0 0"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<use xlink:href="https://evil.test/x.svg#a"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://evil.test/p)"/></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div/></foreignObject></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AA=="/></svg>',
        '<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg xmlns="http://www.w3.org/2000/svg">&a;</svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><path/></a></svg>',
        "<html><body/></html>",
        "<svg",
        "",
        '<svg xmlns="http://www.w3.org/2000/svg">' + "<path d='M0 0'/>" * 6000 + "</svg>",
    ],
    ids=["script", "event-attr", "external-use", "external-url", "foreign-object", "image",
         "entity", "javascript-link", "not-svg", "broken", "empty", "oversize"],
)
def test_sanitize_rejects_active_or_external_content(svg):
    assert sanitize_svg(svg) is None


def test_internal_gradient_reference_is_allowed():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><defs><linearGradient id="g">'
        '<stop offset="0"/></linearGradient></defs><rect fill="url(#g)" width="10" height="10"/></svg>'
    )
    assert sanitize_svg(svg) == svg


def test_load_icon_stays_inside_script_directory(tmp_path):
    script_dir = write_script(tmp_path / "scripts", "alpha")
    (tmp_path / "scripts" / "outside.svg").write_text(ICON, encoding="utf-8")
    (script_dir / "note.txt").write_text(ICON, encoding="utf-8")
    assert load_script_icon(script_dir, "icon.svg") == ICON
    assert load_script_icon(script_dir, "../outside.svg") is None
    assert load_script_icon(script_dir, "note.txt") is None
    assert load_script_icon(script_dir, "missing.svg") is None
    assert load_script_icon(script_dir, "") is None


# ============================================================
# 扫描写入图标
# ============================================================
def test_scan_stores_icon_and_refreshes_it_without_manifest_change(factory, tmp_path):
    root = tmp_path / "scripts"
    script_dir = write_script(root, "alpha")
    write_script(root, "plain", svg=None)
    write_script(root, "hostile", svg='<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>')
    with factory() as db:
        script_service.scan_all(db, root)
        db.commit()
        icons = {s.slug: s.icon_svg for s in db.query(Script).all()}
    assert icons == {"alpha": ICON, "plain": None, "hostile": None}

    updated = ICON.replace('rx="2"', 'rx="6"')
    (script_dir / "icon.svg").write_text(updated, encoding="utf-8")
    with factory() as db:
        result = script_service.scan_all(db, root)
        db.commit()
        assert result["updated"] == []  # manifest 未变,不算脚本更新
        assert db.query(Script).filter_by(slug="alpha").one().icon_svg == updated


# ============================================================
# 每日统计
# ============================================================
def seed_runs(db, script: Script, instance: Instance, now: datetime, plan: list[tuple[timedelta, str]]):
    for offset, status in plan:
        started = now - offset
        db.add(Run(instance_id=instance.id, script_slug=script.slug, trigger_type="scheduled",
                   status=status, started_at=started, finished_at=started + timedelta(seconds=5)))
    db.flush()


def make_script(db, slug: str) -> tuple[Script, Instance]:
    script = Script(slug=slug, name=slug, version="1.0.0", manifest_path=f"/synthetic/{slug}/manifest.yaml",
                    manifest_hash="synthetic", fields_schema_json="[]")
    db.add(script)
    db.flush()
    instance = Instance(script_id=script.id, name=f"{slug}-instance", cron_expr="0 8 * * *",
                        enabled=False, config_blob="")
    db.add(instance)
    db.flush()
    return script, instance


def test_daily_stats_use_configured_timezone_and_real_unknowns(factory):
    # 上海 2026-10-03 00:30 = UTC 2026-10-02 16:30
    now = datetime(2026, 10, 2, 16, 30, tzinfo=UTC)
    with factory() as db:
        settings_service.ensure_defaults(db)
        settings_service.set_value(db=db, key="timezone", value="Asia/Shanghai")
        alpha, alpha_instance = make_script(db, "alpha")
        quiet, _ = make_script(db, "quiet")
        seed_runs(db, alpha, alpha_instance, now, [
            (timedelta(minutes=10), "success"),   # 上海 10-03(今天)
            (timedelta(minutes=50), "failure"),   # 上海 10-02 23:40(昨天)
            (timedelta(hours=1), "timeout"),      # 昨天
            (timedelta(hours=2), "cancelled"),    # 昨天:计入分母但不是失败柱
            (timedelta(hours=3), "running"),      # 未结束:不计
            (timedelta(days=9), "success"),       # 超出 7 天,只进 14 天柱
            (timedelta(days=20), "error"),        # 超出窗口
        ])
        stats = script_service.script_run_stats(db, ["alpha", "quiet"], now=now)

    daily = stats["alpha"]["daily_14d"]
    assert len(daily) == 14
    assert daily[-1] == {"date": "2026-10-03", "success": 1, "failure": 0}
    assert daily[-2] == {"date": "2026-10-02", "success": 0, "failure": 2}
    assert sum(day["success"] for day in daily) == 2
    assert sum(day["failure"] for day in daily) == 2
    # 7 天终态:success, failure, timeout, cancelled → 1/4
    assert stats["alpha"]["success_rate_7d"] == 0.25
    assert stats["quiet"]["success_rate_7d"] is None
    assert all(day["success"] == day["failure"] == 0 for day in stats["quiet"]["daily_14d"])
    assert quiet.slug == "quiet"


# ============================================================
# API 字段
# ============================================================
def test_script_and_instance_lists_expose_display_fields(factory):
    now = datetime.now(UTC)
    with factory() as db:
        settings_service.ensure_defaults(db)
        script, instance = make_script(db, "alpha")
        script.icon_svg = ICON
        statuses = ["success"] * 10 + ["failure", "timeout", "success", "pending"]
        for index, status in enumerate(statuses):
            db.add(Run(instance_id=instance.id, script_slug="alpha", trigger_type="scheduled", status=status,
                       started_at=now - timedelta(minutes=len(statuses) - index)))
        db.commit()
        newest_ids = [run.id for run in db.query(Run).order_by(Run.id.desc()).limit(12)]

    with api_client(factory) as client:
        scripts = client.get("/api/v1/scripts", headers=HEADERS)
        assert scripts.status_code == 200, scripts.text
        item = scripts.json()["items"][0]
        assert item["icon_svg"] == ICON
        assert len(item["daily_14d"]) == 14
        assert item["success_rate_7d"] == pytest.approx(11 / 13, abs=1e-4)

        detail = client.get("/api/v1/scripts/alpha", headers=HEADERS).json()
        assert detail["icon_svg"] == ICON
        assert detail["daily_14d"] == item["daily_14d"]

        instances = client.get("/api/v1/instances", headers=HEADERS)
        assert instances.status_code == 200, instances.text
        recent = instances.json()["items"][0]["recent_runs"]
        assert [run["id"] for run in recent] == newest_ids
        assert recent[0]["status"] == "pending"
        assert recent[0]["started_at"].endswith("Z") or "+00:00" in recent[0]["started_at"]


def test_runs_carry_instance_and_script_names(factory):
    with factory() as db:
        settings_service.ensure_defaults(db)
        script, instance = make_script(db, "alpha")
        script.name = "合成脚本"
        instance.name = "主账号"
        db.add(Run(instance_id=instance.id, script_slug="alpha", trigger_type="manual", status="success",
                   started_at=datetime.now(UTC)))
        db.commit()
        run_id = db.query(Run).one().id
    with api_client(factory) as client:
        item = client.get("/api/v1/runs", headers=HEADERS).json()["items"][0]
        assert (item["instance_name"], item["script_name"]) == ("主账号", "合成脚本")
        detail = client.get(f"/api/v1/runs/{run_id}", headers=HEADERS).json()
        assert (detail["instance_name"], detail["script_name"]) == ("主账号", "合成脚本")


def test_instances_without_runs_have_empty_strip(factory):
    with factory() as db:
        settings_service.ensure_defaults(db)
        make_script(db, "alpha")
        db.commit()
    with api_client(factory) as client:
        items = client.get("/api/v1/instances", headers=HEADERS).json()["items"]
    assert items[0]["recent_runs"] == []


def test_current_user_exposes_account_creation_time(factory):
    with api_client(factory) as client:
        me = client.get("/api/v1/auth/me", headers=HEADERS).json()
    assert me["username"] == ACCOUNT["username"]
    assert me["created_at"]


# ============================================================
# 主题色
# ============================================================
@pytest.mark.parametrize("accent, ok", [("", True), ("#5048e5", True), ("#12ABef", True),
                                        ("red", False), ("#12345", False), ("#1234567", False),
                                        ("5048e5", False), (None, False), (123, False)])
def test_appearance_accent_color_validation(factory, accent, ok):
    with api_client(factory) as client:
        current = client.get("/api/v1/settings/appearance", headers=HEADERS).json()["value"]
        response = client.put(
            "/api/v1/settings/appearance",
            json={"value": {**current, "accent_color": accent}},
            headers=HEADERS,
        )
        assert (response.status_code == 200) is ok, response.text
        if ok:
            stored = client.get("/api/v1/settings/appearance", headers=HEADERS).json()["value"]
            assert stored["accent_color"] == accent
