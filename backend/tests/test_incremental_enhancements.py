"""增量加固与诊断契约专项单元测试。

覆盖范围：
1. sandbox_runner 精确异常文件行号定位、结构化建议诊断及 manual/test 随机延迟归零；
2. executor._safe_dump_json 超长数据合法 JSON 截断包装（杜绝拼接破坏 JSON 语法）；
3. 子进程 OOM(137/-9) / 语法 / 缺依赖崩溃诊断与本地失败 Run 写入 logs/error.log；
4. settings_service 默认开启自动清理，cleanup_runs 数据库 + 磁盘日志/备份/试运行/失败截图联合清理；
5. signin_agent v1.4.1 双文件滚动日志分流（agent.log + 独立 error.log）、包体积阈值对齐与本地产物清理。
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from loguru import logger
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401
from app.core.exceptions import PayloadTooLarge
from app.core.logging import configure_logging
from app.db.base import Base
from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.models.run import Run
from app.db.models.script import Script
from app.runner.stdio_protocol import parse_result_line
from app.scheduler import executor
from app.services import script_upload_service, settings_service
from app.tasks import cleanup_runs

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_SANDBOX = REPO_ROOT / "backend" / "sandbox_runner.py"
AGENT_SANDBOX = REPO_ROOT / "agent" / "sandbox_runner.py"
AGENT_SOURCE = REPO_ROOT / "agent" / "signin_agent.py"


def _load_signin_agent():
    spec = importlib.util.spec_from_file_location("signin_agent_incremental_test", AGENT_SOURCE)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def _run_sandbox_script(
    script_dir: Path,
    *,
    config: dict | None = None,
    trigger_type: str = "manual",
) -> tuple[int, dict, str]:
    payload = json.dumps(
        {
            "config": config or {},
            "context": {
                "run_id": 11,
                "instance_id": 22,
                "instance_name": "diag-test",
                "script_slug": script_dir.name,
                "script_dir": str(script_dir),
                "data_dir": str(script_dir / "_data"),
                "timeout_sec": 30,
                "trigger_type": trigger_type,
                "attempt": 1,
            },
        },
        ensure_ascii=False,
    )
    proc = subprocess.run(
        [sys.executable, "-u", str(BACKEND_SANDBOX)],
        input=payload + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    parsed = None
    for line in reversed(proc.stdout.splitlines()):
        parsed = parse_result_line(line)
        if parsed is not None:
            break
    assert parsed is not None, f"未输出 __RUN_RESULT__, stdout={proc.stdout!r}, stderr={proc.stderr!r}"
    return proc.returncode, parsed, proc.stderr


# ============================================================
# 1. sandbox_runner 精确行号、诊断建议与 manual/test 零延迟
# ============================================================
def test_sandbox_runner_parity_and_trigger_delay_override(tmp_path):
    """backend 与 agent 的 sandbox_runner.py 必须完全一致，且 manual/test 均将 random_delay_sec 置 0。"""
    assert BACKEND_SANDBOX.read_text(encoding="utf-8") == AGENT_SANDBOX.read_text(encoding="utf-8")

    script_dir = tmp_path / "delay_probe"
    script_dir.mkdir()
    (script_dir / "main.py").write_text(
        "def run(config, context):\n"
        "    return {'success': True, 'message': 'ok', 'data': {'delay': config.get('random_delay_sec')}}\n",
        encoding="utf-8",
    )

    for trig in ("manual", "test"):
        code, res, _ = _run_sandbox_script(
            script_dir, config={"random_delay_sec": 1800}, trigger_type=trig
        )
        assert code == 0
        assert res["success"] is True
        assert res["data"]["delay"] == 0

    code_sched, res_sched, _ = _run_sandbox_script(
        script_dir, config={"random_delay_sec": 1800}, trigger_type="scheduled"
    )
    assert code_sched == 0
    assert res_sched["data"]["delay"] == 1800


def test_sandbox_runner_diagnoses_syntax_dependency_and_runtime_locations(tmp_path):
    """SyntaxError / ModuleNotFoundError / 运行期异常均提取精确行号并保留异常类名子串。"""
    # 1) SyntaxError 精确到行号
    syn_dir = tmp_path / "syn_err"
    syn_dir.mkdir()
    (syn_dir / "main.py").write_text(
        "x = 1\n"
        "y = 2\n"
        "def broken(:\n"
        "    pass\n",
        encoding="utf-8",
    )
    code, res, _ = _run_sandbox_script(syn_dir)
    assert code == 1
    assert res["success"] is False
    assert "SyntaxError:" in res["message"]
    assert res["data"]["stage"] == "script_load"
    assert res["data"]["error_class"] == "SyntaxError"
    assert res["data"]["file_location"] == "main.py:3"
    assert res["data"]["suggestion"]

    # 2) ModuleNotFoundError 提示 requirements.txt
    dep_dir = tmp_path / "dep_err"
    dep_dir.mkdir()
    (dep_dir / "main.py").write_text(
        "import os\n"
        "import sys\n"
        "import nonexistent_pkg_for_hake_test_xyz\n"
        "def run(config, context):\n"
        "    return {'success': True}\n",
        encoding="utf-8",
    )
    code, res, _ = _run_sandbox_script(dep_dir)
    assert code == 1
    assert res["success"] is False
    assert "ModuleNotFoundError: No module named 'nonexistent_pkg_for_hake_test_xyz'" in res["message"]
    assert res["data"]["stage"] == "dependency_install"
    assert res["data"]["error_class"] == "ModuleNotFoundError"
    assert res["data"]["file_location"] == "main.py:3"
    assert "requirements.txt" in res["data"]["suggestion"]

    # 3) 运行期函数内 KeyError 定位到 main.py:<line> in <fn>
    rt_dir = tmp_path / "rt_err"
    rt_dir.mkdir()
    (rt_dir / "main.py").write_text(
        "def do_sign(payload):\n"
        "    return payload['missing_nonce']\n"
        "\n"
        "def run(config, context):\n"
        "    return do_sign({})\n",
        encoding="utf-8",
    )
    code, res, _ = _run_sandbox_script(rt_dir)
    assert code == 1
    assert res["success"] is False
    assert "KeyError: 'missing_nonce'" in res["message"]
    assert res["data"]["stage"] == "runtime_exception"
    assert res["data"]["error_class"] == "KeyError"
    assert res["data"]["file_location"] == "main.py:2 in do_sign"
    assert "do_sign" in res["data"]["traceback_tail"]


# ============================================================
# 2. _safe_dump_json 超长合法 JSON 与四端包体积阈值契约
# ============================================================
def test_safe_dump_json_oversized_produces_valid_json():
    """超过 RESULT_DATA_MAX(16 KiB) 时必须包装为合法 JSON，不能拼接 ...[truncated] 破坏语法。"""
    oversized = {"blob": "中A" * (executor.RESULT_DATA_MAX + 500)}
    dumped = executor._safe_dump_json(oversized)
    parsed = json.loads(dumped)
    assert parsed["_truncated"] is True
    assert isinstance(parsed["_preview"], str)
    assert len(parsed["_preview"]) == executor.RESULT_DATA_MAX

    unserializable = {"bad": object()}
    parsed_bad = json.loads(executor._safe_dump_json(unserializable))
    assert "_unserializable" in parsed_bad


def test_package_size_limits_aligned_5mib_2mib_500_entries(tmp_path):
    """主后端与远程 Agent 包体积限制统一为 5 MiB 总大小、2 MiB 单文件、500 条目。"""
    agent_mod = _load_signin_agent()
    assert script_upload_service.MAX_ZIP_TOTAL_BYTES == 5 * 1024 * 1024
    assert script_upload_service.MAX_FILE_BYTES == 2 * 1024 * 1024
    assert script_upload_service.MAX_ZIP_ENTRIES == 500
    assert agent_mod.BUNDLE_TOTAL_MAX_BYTES == 5 * 1024 * 1024
    assert agent_mod.BUNDLE_FILE_MAX_BYTES == 2 * 1024 * 1024
    assert agent_mod.BUNDLE_MAX_ENTRIES == 500

    # 300 个小条目 + 1.5 MiB 单文件应通过校验（旧阈值 200 条目 / 256 KiB 会误杀）
    ok_zip = tmp_path / "valid_large.zip"
    with zipfile.ZipFile(ok_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("main.py", b"#" + b"x" * (1536 * 1024))
        for i in range(299):
            zf.writestr(f"extra/f_{i}.txt", f"item-{i}")
    infos = script_upload_service.validate_zip_safety(ok_zip)
    assert len(infos) == 300

    # 超过 500 个条目应拒绝
    too_many_zip = tmp_path / "too_many.zip"
    with zipfile.ZipFile(too_many_zip, "w") as zf:
        for i in range(501):
            zf.writestr(f"f_{i}.txt", "x")
    with pytest.raises(PayloadTooLarge):
        script_upload_service.validate_zip_safety(too_many_zip)


# ============================================================
# 3. OOM 137 异常退出诊断与失败 Run 写入 logs/error.log
# ============================================================
@pytest.mark.asyncio
async def test_oom_137_diagnosis_and_error_log_persistence(tmp_path, monkeypatch):
    """OOM 137 退出能识别为 OutOfMemoryOrKilled，且本地失败 Run 必须写入 logs/error.log。"""
    msg_oom, data_oom = executor._diagnose_abnormal_exit(137, "Memory cgroup out of memory\nKilled")
    assert "exit_code=137" in msg_oom
    assert "OOM" in msg_oom
    assert data_oom["stage"] == "runtime_exception"
    assert data_oom["error_class"] == "OutOfMemoryOrKilled"
    assert data_oom["suggestion"]

    _msg_dep, data_dep = executor._diagnose_abnormal_exit(
        1, "Traceback...\nModuleNotFoundError: No module named 'playwright'"
    )
    assert data_dep["stage"] == "dependency_install"
    assert data_dep["error_class"] == "ModuleNotFoundError"

    # 验证 execute_run 失败时向 logs/error.log 写入 ERROR 记录
    logs_dir = tmp_path / "logs"
    configure_logging(level="INFO", logs_dir=logs_dir)
    try:
        db_path = tmp_path / "exec_err.db"
        engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(bind=engine)

        script_dir = tmp_path / "scripts" / "fail_demo"
        script_dir.mkdir(parents=True)
        manifest_path = script_dir / "manifest.yaml"
        manifest_path.write_text(
            "slug: fail_demo\nname: Fail Demo\nversion: 1.0.0\ndefault_cron: '0 9 * * *'\nfields: []\n",
            encoding="utf-8",
        )
        (script_dir / "main.py").write_text(
            "def run(config, context):\n"
            "    return {'success': False, 'message': '模拟签到鉴权失败', 'data': {'stage': 'login'}}\n",
            encoding="utf-8",
        )

        with TestingSession() as db:
            db.add(Node(id=1, slug="local", name="本地节点", is_local=True, enabled=True))
            sc = Script(
                slug="fail_demo",
                name="Fail Demo",
                version="1.0.0",
                manifest_path=str(manifest_path),
                manifest_hash="h1",
                fields_schema_json="[]",
                enabled=True,
            )
            db.add(sc)
            db.flush()
            inst = Instance(
                script_id=sc.id,
                node_id=1,
                name="失败实例",
                cron_expr="0 9 * * *",
                config_blob=b"",
                enabled=True,
                max_retries=0,
            )
            db.add(inst)
            db.commit()
            inst_id = inst.id

        monkeypatch.setattr(executor, "SessionLocal", TestingSession)
        monkeypatch.setattr(
            executor,
            "get_settings",
            lambda: type(
                "_S",
                (),
                {
                    "app_data_dir": tmp_path / "data",
                    "scripts_dir": tmp_path / "scripts",
                    "logs_dir": logs_dir,
                },
            )(),
        )

        async def _noop_notify(*_a, **_kw):
            return None

        monkeypatch.setattr(executor, "_dispatch_notification", _noop_notify)

        run_id = await executor.execute_run(None, inst_id, trigger_type="manual")
        logger.complete()

        error_log = logs_dir / "error.log"
        assert error_log.is_file()
        err_text = error_log.read_text(encoding="utf-8")
        assert f"run_id={run_id}" in err_text
        assert "script_slug=fail_demo" in err_text
        assert "status=failure" in err_text
    finally:
        logger.remove()
        engine.dispose()


# ============================================================
# 4. 默认开启自动清理 + 数据库与磁盘日志/备份/截图定时清理
# ============================================================
def test_autoclean_default_true_and_joint_db_disk_cleanup(tmp_path, monkeypatch):
    """runs_autoclean_enabled 默认为 True，清理任务同时清理旧 Run 及磁盘过期日志、备份、试运行目录和截图。"""
    assert settings_service.DEFAULT_SETTINGS["runs_autoclean_enabled"]["default"] is True
    assert settings_service.SETTING_APPLIES["runs_autoclean_enabled"] == "immediate"
    assert settings_service.SETTING_APPLIES["retention_days"] == "immediate"

    db_path = tmp_path / "cleanup.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    logs_dir = tmp_path / "logs"
    scripts_dir = tmp_path / "scripts"
    app_data_dir = tmp_path / "app_data"
    logs_dir.mkdir()
    scripts_dir.mkdir()
    app_data_dir.mkdir()

    now_ts = time.time()
    old_40d_ts = now_ts - 40 * 86400
    old_20d_ts = now_ts - 20 * 86400

    # ① 准备日志文件：活跃 app.log / error.log（即使 mtime 很旧也绝不能被删！）+ 过期归档 + 近期归档
    for protected_name in ("app.log", "error.log"):
        p = logs_dir / protected_name
        p.write_text("active", encoding="utf-8")
        os.utime(p, (old_40d_ts, old_40d_ts))

    expired_archive = logs_dir / "app.log.2025-01-01.zip"
    expired_archive.write_bytes(b"old-zip")
    os.utime(expired_archive, (old_40d_ts, old_40d_ts))

    recent_archive = logs_dir / "error.log.2026-12-05.gz"
    recent_archive.write_bytes(b"recent-gz")

    # ② 准备脚本目录：_dry_run_data/ + .backups/（12 份近期备份 + 1 份 40 天超期备份）
    demo_script = scripts_dir / "coklw"
    dry_run_dir = demo_script / "_dry_run_data"
    dry_run_dir.mkdir(parents=True)
    (dry_run_dir / "scratch.json").write_text("{}", encoding="utf-8")

    backups_dir = demo_script / ".backups"
    backups_dir.mkdir(parents=True)
    expired_bak = backups_dir / "helper.py.2025-01-01T000000Z.bak"
    expired_bak.write_text("old", encoding="utf-8")
    os.utime(expired_bak, (old_40d_ts, old_40d_ts))

    for i in range(12):
        bak = backups_dir / f"main.py.2026-12-01T1000{i:02d}Z.bak"
        bak.write_text(f"ver-{i}", encoding="utf-8")
        t = now_ts - (20 - i) * 60
        os.utime(bak, (t, t))

    # ③ 准备运行时数据目录：20 天前的 cf_error_* 截图与 _test/ 目录 + 近期截图
    inst_runtime = app_data_dir / "scripts" / "jmcomic" / "1"
    inst_runtime.mkdir(parents=True)
    old_shot = inst_runtime / "cf_error_old.png"
    old_shot.write_bytes(b"png")
    os.utime(old_shot, (old_20d_ts, old_20d_ts))

    fresh_shot = inst_runtime / "cf_error_fresh.png"
    fresh_shot.write_bytes(b"png")

    stale_test_dir = inst_runtime / "_test"
    stale_test_dir.mkdir()
    stale_test_file = stale_test_dir / "tmp.txt"
    stale_test_file.write_text("tmp", encoding="utf-8")
    os.utime(stale_test_file, (old_20d_ts, old_20d_ts))
    os.utime(stale_test_dir, (old_20d_ts, old_20d_ts))

    monkeypatch.setattr(
        cleanup_runs,
        "get_settings",
        lambda: type(
            "_Cfg",
            (),
            {
                "logs_dir": logs_dir,
                "scripts_dir": scripts_dir,
                "app_data_dir": app_data_dir,
            },
        )(),
    )

    try:
        with TestingSession() as db:
            settings_service.invalidate_cache()
            settings_service.ensure_defaults(db)
            assert settings_service.get(db, "runs_autoclean_enabled") is True

            db.add(Node(id=1, slug="local", name="本地节点", is_local=True, enabled=True))
            sc = Script(
                slug="coklw",
                name="COKLW",
                version="1.2.1",
                manifest_path=str(demo_script / "manifest.yaml"),
                manifest_hash="h",
                fields_schema_json="[]",
                enabled=True,
            )
            db.add(sc)
            db.flush()
            inst = Instance(
                script_id=sc.id,
                node_id=1,
                name="清理测试实例",
                cron_expr="0 9 * * *",
                config_blob=b"",
                enabled=True,
            )
            db.add(inst)
            db.flush()

            now_dt = datetime.now(UTC)
            old_run = Run(
                instance_id=inst.id,
                script_slug="coklw",
                trigger_type="scheduled",
                status="failure",
                started_at=now_dt - timedelta(days=45),
                finished_at=now_dt - timedelta(days=45),
            )
            recent_run = Run(
                instance_id=inst.id,
                script_slug="coklw",
                trigger_type="scheduled",
                status="success",
                started_at=now_dt - timedelta(days=2),
                finished_at=now_dt - timedelta(days=2),
            )
            active_old_run = Run(
                instance_id=inst.id,
                script_slug="coklw",
                trigger_type="scheduled",
                status="running",
                started_at=now_dt - timedelta(days=45),
            )
            db.add_all([old_run, recent_run, active_old_run])
            db.flush()
            inst.last_run_id = old_run.id
            db.commit()

            deleted, resets = cleanup_runs.run_cleanup_with_session(db, retention_days=30)
            assert deleted == 1
            assert resets == 1
            db.refresh(inst)
            assert inst.last_run_id == recent_run.id
            assert db.get(Run, active_old_run.id) is not None

        # 验证磁盘清理结果
        assert (logs_dir / "app.log").is_file()
        assert (logs_dir / "error.log").is_file()
        assert not expired_archive.exists()
        assert recent_archive.is_file()

        assert not dry_run_dir.exists()
        assert not expired_bak.exists()
        remaining_main_baks = sorted(backups_dir.glob("main.py.*.bak"))
        assert len(remaining_main_baks) == 10
        assert remaining_main_baks[0].name.endswith("100002Z.bak")

        assert not old_shot.exists()
        assert fresh_shot.is_file()
        assert not stale_test_dir.exists()
    finally:
        settings_service.invalidate_cache()
        engine.dispose()


# ============================================================
# 5. signin_agent v1.4.1 双日志分流与本地产物自动清理
# ============================================================
def test_signin_agent_dual_rotating_logs_and_local_artifact_cleanup(tmp_path):
    """signin_agent 同时维护 agent.log 与独立 error.log，并自动清理过期日志、超量截图与残留 tmp 目录。"""
    agent_mod = _load_signin_agent()
    assert agent_mod.AGENT_VERSION == "1.4.1"

    log_dir = tmp_path / "agent_logs"
    scripts_dir = tmp_path / "agent_scripts"
    data_dir = tmp_path / "agent_data"

    cfg = agent_mod.AgentConfig(
        master_url="https://panel.example.com",
        node_token="sa_" + "x" * 40,
        scripts_dir=scripts_dir,
        sandbox_runner=AGENT_SANDBOX,
        data_dir=data_dir,
        log_dir=log_dir,
        log_retention_days=30,
        log_level="INFO",
    )

    ag_logger = agent_mod.configure_agent_logging(cfg)
    try:
        ag_logger.info("心跳正常上报 node=hk-1")
        ag_logger.error("任务执行异常 run=99 exit=137")
        for h in ag_logger.handlers:
            h.flush()

        agent_log_text = (log_dir / "agent.log").read_text(encoding="utf-8")
        error_log_text = (log_dir / "error.log").read_text(encoding="utf-8")
        assert "心跳正常上报 node=hk-1" in agent_log_text
        assert "任务执行异常 run=99 exit=137" in agent_log_text
        assert "心跳正常上报 node=hk-1" not in error_log_text
        assert "任务执行异常 run=99 exit=137" in error_log_text

        # OOM 137 子进程崩溃诊断
        crash_msg, crash_data = agent_mod._diagnose_subprocess_crash(137, "Killed")
        assert "137" in crash_msg and "OOM" in crash_msg
        assert crash_data["error_class"] == "OutOfMemoryOrKilled"
        assert crash_data["stage"] == "runtime_exception"

        # 构造待清理的过期轮转日志、超 15 张截图、超 1 小时 .tmp-* 目录
        now_ts = time.time()
        old_35d = now_ts - 35 * 86400
        old_2h = now_ts - 7200

        old_rot = log_dir / "agent.log.3"
        old_rot.write_text("stale", encoding="utf-8")
        os.utime(old_rot, (old_35d, old_35d))

        inst_dir = data_dir / "instance-5"
        inst_dir.mkdir(parents=True)
        for i in range(18):
            shot = inst_dir / f"cf_error_{i:02d}.png"
            shot.write_bytes(b"img")
            t = now_ts - (30 - i) * 60
            os.utime(shot, (t, t))
        expired_shot = inst_dir / "cf_error_ancient.png"
        expired_shot.write_bytes(b"img")
        os.utime(expired_shot, (old_35d, old_35d))

        scripts_dir.mkdir(parents=True)
        stale_tmp = scripts_dir / ".tmp-coklw-1000"
        stale_tmp.mkdir()
        os.utime(stale_tmp, (old_2h, old_2h))

        fresh_tmp = scripts_dir / ".tmp-coklw-fresh"
        fresh_tmp.mkdir()

        ag = agent_mod.Agent(cfg)
        try:
            stats = ag._cleanup_local_artifacts()
        finally:
            ag.client.close()

        assert stats["logs_deleted"] == 1
        assert not old_rot.exists()
        assert (log_dir / "agent.log").is_file()
        assert (log_dir / "error.log").is_file()

        assert stats["screenshots_deleted"] == 4  # 1 张超 14 天 + 18 张中超出 15 张的 3 张
        assert not expired_shot.exists()
        assert len(list(inst_dir.glob("cf_error_*.png"))) == 15

        assert stats["tmp_dirs_deleted"] == 1
        assert not stale_tmp.exists()
        assert fresh_tmp.is_dir()
    finally:
        for h in list(ag_logger.handlers):
            ag_logger.removeHandler(h)
            h.close()
