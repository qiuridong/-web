"""为完全隔离的线上演示库创建 test 账户和不含真实信息的展示数据。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import random

from sqlalchemy import delete, select

from app.db.models.instance import Instance
from app.db.models.run import Run
from app.db.models.script import Script
from app.db.models.user import User
from app.db.session import SessionLocal
from app.services import auth_service


USERNAME = "test"
PASSWORD = "123456"


def main() -> None:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.username == USERNAME))
        if user is None:
            user = auth_service.create_admin(
                db,
                username=USERNAME,
                password=PASSWORD,
                display_name="演示账户",
            )
            db.flush()

        scripts = list(db.scalars(select(Script).order_by(Script.id)))
        if not scripts:
            raise RuntimeError("脚本尚未扫描，请等待后端完成启动后重试")

        # 脚本扫描可重复执行；演示业务数据每次重建，确保不混入任何真实信息。
        db.execute(delete(Instance))
        db.flush()

        now = datetime.now(timezone.utc)
        instances: list[Instance] = []
        labels = {
            "jmcomic": "漫画站每日签到（演示）",
            "ptfans": "影音站积分签到（演示）",
            "coklw": "社区自动签到（演示）",
            "cyanbug": "论坛每日任务（演示）",
        }
        for index, script in enumerate(scripts[:4]):
            total_runs = 30 - index * 3
            total_successes = total_runs - (1 if index == 2 else 0)
            instance = Instance(
                script_id=script.id,
                node_id=1,
                name=labels.get(script.slug, f"{script.name}（演示）"),
                description="这是为产品展示生成的虚拟实例，不关联任何真实账号。",
                cron_expr=script.default_cron or "15 8 * * *",
                timeout_sec=script.default_timeout_sec,
                enabled=False,
                config_blob="",
                max_retries=1,
                retry_interval_sec=60,
                total_runs=total_runs,
                total_successes=total_successes,
                last_run_status="success",
                last_run_at=now - timedelta(hours=2 + index),
                next_run_at=None,
            )
            db.add(instance)
            db.flush()
            instances.append(instance)

        rng = random.Random(20260821)
        for day in range(30):
            for index, instance in enumerate(instances):
                if day % (index + 5) == 4:
                    continue
                started = now - timedelta(days=day, hours=2 + index, minutes=index * 7)
                failed = index == 2 and day == 6
                duration = rng.randint(1800, 12500)
                run = Run(
                    instance_id=instance.id,
                    script_slug=instance.script.slug,
                    trigger_type="scheduled",
                    trigger_user_id=user.id,
                    status="failure" if failed else "success",
                    exit_code=1 if failed else 0,
                    result_message=(
                        "演示：网络短暂波动，稍后自动重试"
                        if failed
                        else "演示：签到成功，今日积分已领取"
                    ),
                    result_data_json='{"demo":true}',
                    stdout=(
                        "[DEMO] 正在连接演示服务\n"
                        "[DEMO] 已完成身份校验（虚拟数据）\n"
                        "[DEMO] 签到任务执行完成\n"
                    ),
                    stderr="演示环境模拟的网络波动\n" if failed else None,
                    started_at=started,
                    finished_at=started + timedelta(milliseconds=duration),
                    duration_ms=duration,
                    host="demo-node",
                )
                db.add(run)
                db.flush()
                if day == 0:
                    instance.last_run_id = run.id

        db.commit()
        print(f"DEMO_READY username={USERNAME} scripts={len(scripts)} instances={len(instances)}")


if __name__ == "__main__":
    main()

