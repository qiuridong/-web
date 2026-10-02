"""Disposable local UI fixture using the real API. Never imports .env or real scripts.

Run with backend's Python. Every invocation creates a new directory under .tmp;
all nodes, accounts, runs and samples are synthetic. Only loopback is bound.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
PREVIEW_ROOT = ROOT / ".tmp"
PREVIEW_ROOT.mkdir(exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="signal-preview-", dir=PREVIEW_ROOT))
for folder in ("scripts", "logs", "data"):
    (WORK / folder).mkdir()
os.environ.update({
    "ENVIRONMENT": "development", "DATABASE_URL": f"sqlite:///{(WORK/'data/db.sqlite3').as_posix()}",
    "APP_DATA_DIR": str(WORK/"data"), "SCRIPTS_DIR": str(WORK/"scripts"),
    "LOGS_DIR": str(WORK/"logs"), "ENCRYPTION_KEY_PATH": str(WORK/"data/key"),
    "SCHEDULER_DB_URL": "sqlite:///:memory:", "COOKIE_SECURE": "false",
})
import app.config as config
isolated = config.Settings(_env_file=None)
config.get_settings = lambda: isolated

from app.db.base import Base
from app.db.session import engine, SessionLocal
from app.db.models import User, Node, Script, Instance, Run
from app.db.models.node_metric import NodeMetric
from app.db.models.node_alert import NodeAlert
from app.core.security import hash_password
from app.services import settings_service
from app.services.node_metric_service import record_metrics
from app.main import create_app
import uvicorn

Base.metadata.create_all(engine)
now = datetime.now(timezone.utc)
GIB = 1024**3
def metrics(index: int, step: int):
    wave=math.sin(step/23 + index)
    return dict(cpu_percent=round(13+index*7+wave*10,2),
        mem_used=int((.31+index*.06+wave*.02)*8*GIB), mem_total=8*GIB,
        swap_used=int(.08*GIB),swap_total=2*GIB,
        disk_used=int((.24+index*.1)*80*GIB),disk_total=80*GIB,
        load1=round(.15+index*.1+abs(wave)*.2,2),load5=.36,load15=.24,
        net_rx_bytes=int((80+index)*GIB+step*400_000),net_tx_bytes=int((28+index)*GIB+step*230_000),
        uptime_sec=86400*(14+index)+step*30,process_count=78+index*12,tcp_count=22+index*4)

with SessionLocal() as db:
    db.add(User(username="preview",display_name="本地预览",password_hash=hash_password("Signal-Local-2026"),is_admin=True,is_active=True))
    settings_service.ensure_defaults(db)
    settings_service.set_value(db, key="appearance", value={
        "site_title":"签到管家","site_subtitle":"本地预览 · 合成数据","sidebar_logo_text":"签",
        "logo_image_data_url":"","background_image_data_url":"","background_blur":0,
        "background_opacity":.15,"background_blend_mode":"normal"})
    settings_service.set_value(db,key="script_scan_on_startup",value=False)
    settings_service.set_value(db,key="script_scan_interval_sec",value=0)
    nodes=[
        Node(id=1,slug="local",name="本地控制面板",is_local=True,enabled=True),
        Node(id=2,slug="edge-north",name="北区执行节点",enabled=True,last_seen_at=now,version="1.3.0"),
        Node(id=3,slug="edge-west",name="西区执行节点",enabled=True,last_seen_at=now,version="1.3.0"),
        Node(id=4,slug="standby-east",name="东区备用节点",enabled=False,last_seen_at=now-timedelta(hours=2),version="1.2.0"),
    ]
    for node in nodes:
        node.description="仅用于本地界面验收的合成节点，不连接任何真实主机。"
        node.metadata_json=json.dumps({"os":"Linux · local fixture","metrics_supported":True,
            "capabilities":{"metrics":True},"collection_scope":"host","platform":"Linux"},ensure_ascii=False)
        db.add(node)
    db.commit()
    for index,node in enumerate(nodes):
        for step in range(2880):
            # A true null gap: do not backfill data during this interval.
            if node.id==3 and 2360<step<2400: continue
            timestamp=now-timedelta(seconds=(2879-step)*30)
            if node.id==4 and timestamp>now-timedelta(hours=2):continue
            db.add(NodeMetric(node_id=node.id,ts=timestamp,**metrics(index,step)))
    script_defs=[("daily-archive","每日归档","把日常执行整理成有序的记录。"),
                 ("resource-watch","资源巡检","观测资源变化，记录每一个重要信号。"),
                 ("service-snapshot","服务快照","为每次运行留下清晰、可追踪的结果。")]
    for index,(slug,name,description) in enumerate(script_defs):
        folder=WORK/"scripts"/slug; folder.mkdir()
        manifest=f'slug: {slug}\nname: {name}\nversion: 1.0.0\ndescription: {description}\nauthor: local-preview\nfields: []\n'
        (folder/"manifest.yaml").write_text(manifest,encoding="utf-8")
        (folder/"main.py").write_text('from dataclasses import dataclass, field\n@dataclass\nclass Result:\n    success: bool = True\n    message: str = "本地合成脚本执行完成，未访问外部服务"\n    data: dict = field(default_factory=dict)\ndef run(config, context):\n    return Result()\n',encoding="utf-8")
        (folder/"README.md").write_text(f"# {name}\n\n这是本地验收用的合成脚本。\n\n- 无外部网络请求\n- 无真实账号\n- 可测试配置、执行与日志流程\n",encoding="utf-8")
        script=Script(slug=slug,name=name,description=description,version="1.0.0",manifest_path=str(folder/"manifest.yaml"),
                      manifest_hash=hashlib.sha256(manifest.encode()).hexdigest(),enabled=True,fields_schema_json="[]")
        db.add(script);db.flush()
        # Disabled schedules: no automatic execution or remote task dispatch.
        inst=Instance(script_id=script.id,name=name+" · 预览",enabled=False,node_id=1,cron_expr="0 9 * * *",
                      total_runs=24,total_successes=22,next_run_at=now+timedelta(hours=index+1))
        db.add(inst);db.flush()
        last=None
        for iteration in range(18):
            when=now-timedelta(hours=(17-iteration)*7+index*.4)
            ok=(iteration+index)%9 != 0
            last=Run(instance_id=inst.id,script_slug=slug,trigger_type="scheduled",status="success" if ok else "failure",
                     started_at=when,finished_at=when+timedelta(seconds=8+index*2),
                     duration_ms=8000+index*2000,host="node:edge-north" if index%2==0 else "node:edge-west",
                     result_message="合成任务执行完成" if ok else "合成失败：等待依赖响应超时",
                     stdout="[local fixture] 已加载配置\n[local fixture] 无外部服务调用\n",
                     stderr="" if ok else "[local fixture] timeout")
            db.add(last);db.flush()
        inst.last_run_id=last.id;inst.last_run_status=last.status;inst.last_run_at=last.started_at
    db.add(NodeAlert(node_id=3,kind="cpu",status="resolved",severity="warning",
        started_at=now-timedelta(hours=4),activated_at=now-timedelta(hours=3,minutes=55),
        resolved_at=now-timedelta(hours=3),resolution_reason="normal",last_observed_at=now-timedelta(hours=3),value=43,threshold=90))
    db.commit()

app=create_app()
original=app.router.lifespan_context
from contextlib import asynccontextmanager
@asynccontextmanager
async def lifespan(application):
    async with original(application):
        async def sample_fixture():
            step=2880
            while True:
                with SessionLocal() as db:
                    for index,node_id in enumerate((2,3),start=1):
                        node=db.get(Node,node_id);node.last_seen_at=datetime.now(timezone.utc)
                        record_metrics(db,node_id,metrics(index,step))
                    db.commit()
                step+=1
                await asyncio.sleep(30)
        sampler=asyncio.create_task(sample_fixture())
        try:yield
        finally:
            sampler.cancel()
            try:await sampler
            except asyncio.CancelledError:pass
app.router.lifespan_context=lifespan
if __name__=="__main__":
    print(f"ISOLATED PREVIEW: {WORK}",flush=True)
    print("Local fixture login: preview / Signal-Local-2026",flush=True)
    uvicorn.run(app,host="127.0.0.1",port=8000,log_level="warning")
