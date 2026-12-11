"""Agent 端 API — `/api/v1/agent/*`(MVP-1 远程 agent + MVP-2 Bundle 分发)。

设计稿:`进度/设计/远程VPS脚本执行调研.md` § 5 / § 9
MVP-2 Bundle 分发:`进度/变更/2026-05-25-通知UI增强+脚本同步Pull方案设计.md` § 2

端点清单(6 个)
---------------
- GET  /agent/poll?wait=30                       agent 长轮询拉任务
- POST /agent/runs/{run_id}/stdout                agent 增量回传 stdout/stderr
- POST /agent/runs/{run_id}/result                agent 回传终态
- POST /agent/heartbeat                           agent 心跳(每 30s)
- GET  /agent/scripts/{slug}/manifest             MVP-2 拉脚本 manifest + bundle_sha256
- GET  /agent/scripts/{slug}/bundle.zip           MVP-2 下载脚本 zip(zip 流)

鉴权:走 ``app.middleware.agent_auth.AgentNode`` 依赖(Bearer token);
**不走** session middleware。CSRF middleware 已豁免 ``/api/v1/agent/*``。

并发与租约
----------
领取后不自动重派不确定的业务任务，避免重复签到。Agent 1.4 持久化已生成的
终态回执，服务端幂等接收；执行中硬掉电、尚未落回执的任务仍需核对，不承诺
外部业务 exactly-once。取消请求须由执行端确认，离线不伪装成已终止。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Query, Response, status
from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.crypto import get_cipher
from app.core.exceptions import ConflictError, RunNotFound, ScriptNotFound, ValidationError
from app.db.models.instance import Instance
from app.db.models.node import Node
from app.db.models.run import Run
from app.db.models.script import Script
from app.db.session import SessionLocal
from app.deps import DBSession
from app.middleware.agent_auth import AgentNode
from app.runner.log_broker import get_log_broker
from app.scheduler.executor import _extract_env_passthrough
from app.scheduler.retry import compute_retry_delay, should_retry
from app.scheduler.retry_guard import cancel_obsolete_retry, retry_obsolete_reason
from app.schemas.node import (
    AgentHeartbeatRequest,
    AgentHeartbeatResponse,
    AgentInventoryReport,
    AgentInventoryResponse,
    AgentPollResponse,
    AgentResultRequest,
    AgentStdoutRequest,
    AgentTaskPayload,
    PendingActions,
)
from app.services import node_metric_service, node_service, script_upload_service

router = APIRouter(prefix="/agent", tags=["agent"])


# ============================================================
# 常量
# ============================================================
#: long polling 单次 wait 最大允许值
POLL_WAIT_MAX = 60

#: long polling 单次 wait 默认值
POLL_WAIT_DEFAULT = 30

#: poll 内部轮询间隔
POLL_TICK_SEC = 1.0


# ============================================================
# 辅助
# ============================================================
def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_pending_actions(raw: str | None) -> PendingActions:
    """从 nodes.pending_actions(JSON string)反序列化。

    失败 / 空 → 返回空 PendingActions(不抛)。
    """
    if not raw or raw == "{}":
        return PendingActions()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            return PendingActions()
        return PendingActions(
            sync=[str(s) for s in data.get("sync", []) if isinstance(s, str)],
            delete=[str(s) for s in data.get("delete", []) if isinstance(s, str)],
        )
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        logger.warning("parse_pending_actions 失败 raw={!r} err={}", raw, exc)
        return PendingActions()


def _dump_pending_actions(actions: PendingActions) -> str:
    """序列化 PendingActions 回 JSON string。"""
    return json.dumps(
        {"sync": actions.sync, "delete": actions.delete},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _peek_pending_actions(db: Session, node_id: int) -> PendingActions | None:
    """读节点当前 pending_actions;为空返 None(避免给 agent 空 dict 噪音)。"""
    node = db.get(Node, node_id)
    if node is None:
        return None
    actions = _parse_pending_actions(node.pending_actions)
    if not actions.sync and not actions.delete:
        return None
    return actions


def _remote_run_attempt(db: Session, run: Run) -> int:
    """推导远程 run 的尝试次数。

    远程执行的 ``runs`` 表没有单独的 attempt 列, 重试 run 通过
    ``trigger_type=retry`` + ``parent_run_id`` 串成链。首次 scheduled/manual
    run 为 1, 每经过一个 retry 节点加 1; 损坏的父链用 visited 集合兜底。
    """

    attempt = 1
    current = run
    visited: set[int] = set()
    while current.trigger_type == "retry" and current.parent_run_id:
        if current.id in visited:
            break
        visited.add(current.id)
        attempt += 1
        parent = db.get(Run, current.parent_run_id)
        if parent is None:
            break
        current = parent
    return attempt


def _schedule_remote_retry(db: Session, run: Run, instance: Instance | None) -> bool:
    """为远程 Agent 的失败结果补上与本地执行一致的重试链。"""

    if instance is None:
        return False
    attempt = _remote_run_attempt(db, run)
    if not should_retry(
        success=run.status == "success",
        status=run.status,
        attempt=attempt,
        max_retries=int(instance.max_retries or 0),
    ):
        return False

    try:
        from app.deps import get_scheduler_service

        scheduler = get_scheduler_service()
        if getattr(scheduler, "_started", True) is False:
            logger.warning(
                "agent.result: Scheduler 未启动，无法安排重试 run={} attempt={}",
                run.id,
                attempt,
            )
            return False
        delay = compute_retry_delay(
            retry_interval_sec=int(instance.retry_interval_sec or 1),
            attempt=attempt,
        )
        scheduled = scheduler.schedule_retry(
            instance_id=instance.id,
            parent_run_id=run.id,
            next_attempt=attempt + 1,
            delay_sec=delay,
        )
        if scheduled is False:
            return False
        logger.info(
            "agent.result: 已调度远程重试 run={} delay={}s next_attempt={}",
            run.id,
            delay,
            attempt + 1,
        )
        return True
    except Exception as exc:
        logger.error("agent.result: 调度远程重试失败 run={} err={}", run.id, exc)
        return False


def _pluck_pending_task(db: Session, node_slug: str) -> Run | None:
    """查找一条分配给此节点的 pending run,如果有就 reserve(翻 running)并返回。

    并发安全:SQLite + flush 已保证同进程内一次只翻一行(MemoryJobStore + 单 uvicorn worker)。
    """
    host_marker = f"node:{node_slug}"[:64]
    while True:
        run = db.scalars(
            select(Run)
            .where(Run.status == "pending", Run.host == host_marker)
            .order_by(Run.id)
            .limit(1)
        ).first()
        if run is None or run.trigger_type != "retry":
            return run
        reason = retry_obsolete_reason(db, run.instance_id, run.parent_run_id)
        if not reason:
            return run
        cancel_obsolete_retry(run, reason)
        db.commit()
        get_log_broker().close(run.id)
        logger.info("agent.poll: 取消已过期 retry run={} reason={}", run.id, reason)


def _build_task_payload(db: Session, run: Run) -> AgentTaskPayload | None:
    """组装 agent 拿走的 task 数据 — 含解密 config / env_passthrough / script meta。

    返回 None 表示 instance / script 已不存在(agent 端跑不了,run 应该作废)。
    """
    instance = db.get(Instance, run.instance_id)
    if instance is None:
        return None
    script = db.get(Script, instance.script_id)
    if script is None:
        return None

    # 解密 config — 主面板单点负责加解密,下发明文给 agent
    cipher = get_cipher()
    try:
        config = cipher.decrypt_dict(instance.config_blob) if instance.config_blob else {}
    except Exception as exc:
        logger.error(
            "agent.poll: 解密 config 失败 instance={} err={}",
            instance.id,
            exc,
        )
        config = {}

    env_passthrough = _extract_env_passthrough(script)

    return AgentTaskPayload(
        run_id=run.id,
        instance_id=instance.id,
        instance_name=instance.name,
        script_slug=script.slug,
        script_version=script.version,
        timeout_sec=instance.timeout_sec or script.default_timeout_sec,
        trigger_type=run.trigger_type,
        attempt=_remote_run_attempt(db, run),
        config=config,
        env_passthrough=env_passthrough,
    )


def _append_stream(text: str | None, lines: list[str]) -> str:
    """把新 lines 追加到现有 stdout/stderr 文本(末尾,带换行)。"""
    chunk = "\n".join(lines)
    if not text:
        return chunk
    if not chunk:
        return text
    return text + "\n" + chunk


# ============================================================
# poll — long polling 拉任务
# ============================================================
@router.get(
    "/poll",
    response_model=AgentPollResponse,
    summary="Long polling 拉任务",
)
async def agent_poll(
    node: AgentNode,
    wait: int = Query(
        default=POLL_WAIT_DEFAULT,
        ge=0,
        le=POLL_WAIT_MAX,
        description=f"最长等待秒数 (0..{POLL_WAIT_MAX})",
    ),
) -> AgentPollResponse:
    """agent long polling 拉取任务。

    - 立即查一次有无 pending(分配给本节点);有就返回
    - 没有 → 每 ``POLL_TICK_SEC`` 秒重查一次,直到 ``wait`` 秒
    - 仍无 → 返回 ``{"task": null}``

    任务被拉走时:
    - run.status: pending → running
    - run.started_at: 重置为现在(agent 真正开始跑的时间)
    """
    deadline = _utcnow().timestamp() + wait

    while True:
        with SessionLocal() as db:
            run = _pluck_pending_task(db, node.slug)
            if run is not None:
                # reserve — 翻 running
                payload = _build_task_payload(db, run)
                if payload is None:
                    # instance/script 不在了 — 标 error 并继续找下一条
                    run.status = "error"
                    run.result_message = "instance 或 script 已删除"
                    run.finished_at = _utcnow()
                    run.duration_ms = 0
                    db.commit()
                    continue
                claimed = db.execute(update(Run).where(
                    Run.id == run.id, Run.status == "pending",
                    Run.cancel_requested_at.is_(None),
                ).values(status="running", started_at=_utcnow()))
                if not claimed.rowcount:
                    db.rollback()
                    continue
                db.commit()
                logger.info(
                    "agent.poll: node {!r} 拉走 run {} (instance {})",
                    node.slug,
                    run.id,
                    run.instance_id,
                )
                # 顺手捎带 pending_actions(主面板 → agent 的 push 通道)
                pending = _peek_pending_actions(db, node.id)
                return AgentPollResponse(task=payload, pending_actions=pending)

            # 没拉到 task 也要看 pending_actions — 立即返,让 agent 别等
            pending = _peek_pending_actions(db, node.id)
            if pending is not None:
                return AgentPollResponse(task=None, pending_actions=pending)

        # 没拉到 + 无 pending — 看是否到 deadline
        if _utcnow().timestamp() >= deadline:
            return AgentPollResponse(task=None, pending_actions=None)
        # 间隔等
        await asyncio.sleep(POLL_TICK_SEC)


# ============================================================
# stdout — 增量回传
# ============================================================
@router.post(
    "/runs/{run_id}/stdout",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Agent 增量回传 stdout/stderr(SSE 透传 + append 落库)",
)
async def agent_stdout(
    run_id: int,
    payload: AgentStdoutRequest,
    node: AgentNode,
    db: DBSession,
) -> None:
    """agent 跑脚本期间每 1-2s POST 一批新行。

    主面板:
    - 立即 ``log_broker.publish(run_id, stream, line)`` → SSE 转发给浏览器订阅者
    - 追加到 ``runs.stdout`` / ``runs.stderr``(主程序断电也不丢)
    """
    # 校验 run 存在且分配给本节点
    run = db.get(Run, run_id)
    if run is None:
        raise RunNotFound(
            f"run {run_id} 不存在", details={"run_id": run_id}
        )
    expected_host = f"node:{node.slug}"[:64]
    if run.host != expected_host:
        raise ValidationError(
            f"该 run 不属于节点 {node.slug!r}",
            details={"run_id": run_id, "run_host": run.host},
        )

    # A late reader must not reopen a closed SSE channel or alter acknowledged history.
    if run.status != "running" or run.result_received_at is not None:
        return

    # 1) SSE 实时转发
    broker = get_log_broker()
    for line in payload.lines:
        try:
            broker.publish(run_id, payload.stream, line)
        except Exception as exc:
            logger.debug("agent.stdout: broker publish 失败 {}", exc)

    # 2) Append 到 DB(限制 256 KiB 上限)
    MAX_BYTES = 262144  # 256 KiB
    if payload.stream == "stdout":
        new_text = _append_stream(run.stdout, payload.lines)
        if len(new_text.encode("utf-8")) > MAX_BYTES:
            new_text = new_text.encode("utf-8")[-MAX_BYTES:].decode(
                "utf-8", errors="replace"
            )
            run.stdout_truncated = True
        run.stdout = new_text
    else:
        new_text = _append_stream(run.stderr, payload.lines)
        if len(new_text.encode("utf-8")) > MAX_BYTES:
            new_text = new_text.encode("utf-8")[-MAX_BYTES:].decode(
                "utf-8", errors="replace"
            )
            run.stderr_truncated = True
        run.stderr = new_text
    db.commit()


# ============================================================
# result — 终态回传
# ============================================================
@router.post(
    "/runs/{run_id}/result",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Agent 回传 run 终态",
)
async def agent_result(
    run_id: int,
    payload: AgentResultRequest,
    node: AgentNode,
    db: DBSession,
) -> None:
    """agent 跑完脚本后回传终态。

    主面板:
    - 写 ``run.status / exit_code / result_message / result_data / stdout / stderr / finished_at``
    - 同步 ``instance.last_run_*`` 冗余字段
    - 关闭 SSE broker channel(end 事件)
    - 失败时按 instance 的 ``max_retries/retry_interval_sec`` 安排重试,
      只有重试链结束后才触发通知 ``dispatch_run_event``
    """
    run = db.get(Run, run_id)
    if run is None:
        raise RunNotFound(
            f"run {run_id} 不存在", details={"run_id": run_id}
        )
    expected_host = f"node:{node.slug}"[:64]
    if run.host != expected_host:
        raise ValidationError(
            f"该 run 不属于节点 {node.slug!r}",
            details={"run_id": run_id, "run_host": run.host},
        )

    # A terminal response is an acknowledgement, not another execution. This
    # also protects historical rows predating result_received_at.
    if run.result_received_at is not None or run.status in {
        "success", "failure", "error", "timeout", "cancelled",
    }:
        return
    if run.status != "running":
        raise ConflictError("任务尚未领取，不能提交终态")
    finished_at = _utcnow()
    # Compare-and-set in the same transaction as the counters. Concurrent
    # retries can both read running, but only one may accept the receipt.
    accepted = db.execute(update(Run).where(
        Run.id == run_id, Run.status == "running", Run.result_received_at.is_(None),
    ).values(status=payload.status, exit_code=payload.exit_code,
             result_message=(payload.message or "")[:512],
             finished_at=finished_at, result_received_at=finished_at))
    if not accepted.rowcount:
        db.rollback()
        return
    db.refresh(run)
    if payload.stdout is not None:
        raw = payload.stdout.encode("utf-8")
        run.stdout = raw[-262144:].decode("utf-8", errors="replace")
        run.stdout_truncated = payload.stdout_truncated or len(raw) > 262144
    if payload.stderr is not None:
        raw = payload.stderr.encode("utf-8")
        run.stderr = raw[-262144:].decode("utf-8", errors="replace")
        run.stderr_truncated = payload.stderr_truncated or len(raw) > 262144
    if payload.duration_ms is not None:
        run.duration_ms = payload.duration_ms
    elif run.started_at is not None:
        started = run.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        run.duration_ms = max(0, int((finished_at - started).total_seconds() * 1000))

    # 写入 result_data（统一走体积上限安全包装，保证落库恒为合法 JSON）
    if payload.data:
        from app.scheduler.executor import _safe_dump_json

        run.result_data_json = _safe_dump_json(payload.data)
    db.flush()

    # 同步 instance 冗余字段
    instance = db.get(Instance, run.instance_id)
    if instance is not None:
        newer = db.scalar(select(Run.id).where(
            Run.instance_id == instance.id, Run.id > run.id,
        ).limit(1))
        if newer is None:
            instance.last_run_id = run.id
            instance.last_run_status = run.status
            instance.last_run_at = run.finished_at or run.started_at
        instance.total_runs = (instance.total_runs or 0) + 1
        if run.status == "success":
            instance.total_successes = (instance.total_successes or 0) + 1

    # Record retry intent before acknowledging a result. If the process exits
    # before registering the in-memory job, startup restores this exact intent.
    attempt = _remote_run_attempt(db, run)
    if instance is not None and should_retry(
        success=run.status == "success", status=run.status, attempt=attempt,
        max_retries=int(instance.max_retries or 0),
    ) and not retry_obsolete_reason(db, instance.id, run.id):
        from datetime import timedelta
        run.retry_at = finished_at + timedelta(seconds=compute_retry_delay(
            retry_interval_sec=int(instance.retry_interval_sec or 1), attempt=attempt,
        ))
        run.retry_attempt = attempt + 1
    db.commit()

    # SSE 广播终态 + 关 broker
    broker = get_log_broker()
    try:
        broker.publish_status(
            run_id,
            {
                "status": run.status,
                "exit_code": run.exit_code,
                "duration_ms": run.duration_ms,
                "result_message": run.result_message,
            },
        )
    except Exception as exc:
        logger.debug("agent.result: publish_status 失败 {}", exc)
    finally:
        with contextlib.suppress(Exception):
            broker.close(run_id)

    will_retry = _schedule_remote_retry(db, run, instance)
    will_retry = will_retry or run.retry_at is not None

    # 触发通知(safe wrapped — 不影响 agent 路径)
    if not will_retry:
        try:
            from app.scheduler.executor import _dispatch_notification

            await _dispatch_notification(run_id, run.status)
        except Exception as exc:
            logger.warning(
                "agent.result: dispatch_notification 失败 run={} {}",
                run_id,
                exc,
            )

    if run.status in ("failure", "error", "timeout"):
        logger.error(
            "远程任务执行失败 run_id={} instance_id={} script_slug={} host={} status={} exit_code={} result_message={}",
            run.id,
            run.instance_id,
            run.script_slug,
            run.host,
            run.status,
            run.exit_code,
            run.result_message,
        )
    else:
        logger.info(
            "agent.result: node {!r} run {} → {} ({})",
            node.slug,
            run_id,
            run.status,
            run.result_message,
        )


# ============================================================
# heartbeat — agent 心跳
# ============================================================
@router.get("/runs/{run_id}/control", summary="Agent 查询持久化取消请求")
def agent_run_control(run_id: int, node: AgentNode, db: DBSession) -> dict[str, bool]:
    run = db.get(Run, run_id)
    if run is None:
        raise RunNotFound("任务不存在")
    if run.host != f"node:{node.slug}"[:64]:
        raise ValidationError("任务不属于当前节点")
    return {"cancel_requested": run.cancel_requested_at is not None or run.status == "cancelled"}


@router.post(
    "/heartbeat",
    response_model=AgentHeartbeatResponse,
    summary="Agent 心跳(每 30s 一次,带 version + metadata)",
)
async def agent_heartbeat(
    payload: AgentHeartbeatRequest,
    node: AgentNode,
    db: DBSession,
) -> AgentHeartbeatResponse:
    """agent 心跳。

    - ``last_seen_at`` **只**在这里更新(``authenticate_agent`` 故意不写,
      避免 poll + heartbeat 并发时 SQLite 撞写锁)→ 节点"在线"判定完全依赖
      本端点 30s 一次的调用,勿在别处随意加写
    - 顺便存 ``version / metadata``
    """
    heartbeat_node = node_service.update_heartbeat(
        db,
        node.id,
        version=payload.version,
        metadata=payload.metadata,
    )
    verified_digest = getattr(node, "_verified_token_digest", None)
    if verified_digest and (heartbeat_node.auth_token_hash or "").startswith("$2"):
        heartbeat_node.auth_token_legacy_hash = heartbeat_node.auth_token_hash
        heartbeat_node.auth_token_hash = verified_digest
    # 资源指标(agent >= 1.2.0)。写在同一个事务里 —— 心跳本来就要写
    # last_seen_at,合并成一次提交,避免 SQLite 多一次写锁争用。
    # 采集失败/旧 agent 不带 metrics 时 payload.metrics 为 None,跳过即可,
    # **绝不能因为指标问题让心跳失败** —— 那会直接导致节点误判离线。
    if payload.metrics is not None:
        try:
            # Keep a failed optional telemetry INSERT from poisoning the outer
            # heartbeat transaction. Roll back the savepoint, not last_seen_at.
            with db.begin_nested():
                row = node_metric_service.record_metrics(db, node.id, payload.metrics)
            node_service.update_metric_receipt(
                heartbeat_node,
                observed=row is not None,
                sample_at=row.ts if row is not None else None,
                error=None if row is not None else "empty_sample",
            )
        except Exception as exc:
            node_service.update_metric_receipt(heartbeat_node, observed=False, error="storage_error")
            logger.warning(
                "节点 {} 指标落库失败(心跳继续): {}", node.id, type(exc).__name__
            )
    db.commit()
    return AgentHeartbeatResponse(
        ok=True,
        server_time=_utcnow(),
        node_id=node.id,
        node_slug=node.slug,
    )


# ============================================================
# MVP-2 · Bundle 分发(agent 拉脚本)
# ============================================================
@router.get(
    "/scripts/{slug}/manifest",
    summary="Agent 拉脚本 manifest(版本 + bundle hash)",
)
async def agent_get_script_manifest(
    slug: str,
    node: AgentNode,
    db: DBSession,
) -> dict[str, Any]:
    """返回脚本元数据 + bundle.zip 的 sha256,供 agent 判断是否需要拉。

    流程:
    1. agent 收到 task 后,先 GET 本端点拿 ``bundle_sha256``
    2. 比对本地 ``.bundle_sha256`` marker
    3. 不一致 → GET ``/scripts/<slug>/bundle.zip`` 拉 zip 解压

    每次重新计算 sha256(小脚本 < 100ms,可接受)。
    """
    script = db.scalars(select(Script).where(Script.slug == slug)).first()
    if script is None:
        raise ScriptNotFound(
            f"脚本 {slug!r} 未在主面板入库",
            details={"slug": slug, "node": node.slug},
        )

    settings = get_settings()
    scripts_root = settings.scripts_dir.resolve()

    _data, sha, size = script_upload_service.compute_script_bundle(
        scripts_root, slug
    )

    return {
        "slug": slug,
        "version": script.version,
        "manifest_hash": script.manifest_hash,
        "bundle_sha256": sha,
        "bundle_size": size,
    }


@router.get(
    "/scripts/{slug}/bundle.zip",
    summary="Agent 下载脚本 bundle(zip 流)",
)
async def agent_get_script_bundle(
    slug: str,
    node: AgentNode,
    db: DBSession,
) -> Response:
    """返 ``scripts/<slug>/`` 打包成 zip 的二进制流。

    过滤:跳过 ``.backups/`` / ``__pycache__/`` / ``data/`` / ``.git/`` /
    ``_dry_run_data/`` / ``node_modules/`` / ``.pytest_cache/`` 等目录,
    跳过 ``.pyc / .log / .tmp / .DS_Store`` 等后缀。

    Response header ``X-Bundle-SHA256`` 也带 sha256,供 agent 额外校验。
    """
    script = db.scalars(select(Script).where(Script.slug == slug)).first()
    if script is None:
        raise ScriptNotFound(
            f"脚本 {slug!r} 未在主面板入库",
            details={"slug": slug, "node": node.slug},
        )

    settings = get_settings()
    scripts_root = settings.scripts_dir.resolve()

    data, sha, size = script_upload_service.compute_script_bundle(
        scripts_root, slug
    )

    logger.info(
        "agent.bundle: node {!r} → slug={} size={} sha={}",
        node.slug, slug, size, sha[:12],
    )

    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{slug}.zip"',
            "X-Bundle-SHA256": sha,
            "X-Bundle-Size": str(size),
            "Cache-Control": "no-store",
        },
    )


# ============================================================
# MVP-2 · Inventory Report(agent → 主面板 ack + 报告本地部署)
# ============================================================
@router.post(
    "/inventory-report",
    response_model=AgentInventoryResponse,
    summary="Agent 报告本地部署 + ack 已处理的 pending_actions",
)
async def agent_inventory_report(
    payload: AgentInventoryReport,
    node: AgentNode,
    db: DBSession,
) -> AgentInventoryResponse:
    """Agent 调:报告本地实际部署的脚本 + ack 刚处理完的 pending_actions。

    流程:
    1. 主面板用 payload.deployed_scripts **覆盖** ``nodes.deployed_scripts``
       (agent 是单一事实源)
    2. 主面板从 ``nodes.pending_actions.sync`` 移除 acked.sync 里的 slug
    3. 主面板从 ``nodes.pending_actions.delete`` 移除 acked.delete 里的 slug
    4. 返回 ack 后的剩余 pending_actions(可能有新加的,告诉 agent 还要做)
    """
    node_row = db.get(Node, node.id)
    if node_row is None:
        # 不可能 — middleware 拿到的 node 一定在 DB
        raise ValidationError(
            "node 不存在(middleware 状态异常)",
            details={"node_id": node.id},
        )

    # 1. 覆盖 deployed_scripts(agent 是事实源)
    try:
        node_row.deployed_scripts = json.dumps(
            payload.deployed_scripts,
            ensure_ascii=False,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        logger.warning(
            "inventory: 序列化 deployed_scripts 失败 node={} err={}",
            node.slug, exc,
        )

    # 2 + 3. 从 pending_actions 移除 acked entry
    current = _parse_pending_actions(node_row.pending_actions)
    acked_sync = set(payload.acked_actions.sync)
    acked_delete = set(payload.acked_actions.delete)

    new_actions = PendingActions(
        sync=[s for s in current.sync if s not in acked_sync],
        delete=[s for s in current.delete if s not in acked_delete],
    )
    node_row.pending_actions = _dump_pending_actions(new_actions)

    db.commit()

    logger.info(
        "agent.inventory: node {!r} deployed={} acked_sync={} acked_delete={} remaining_sync={} remaining_delete={}",
        node.slug,
        list(payload.deployed_scripts.keys()),
        list(acked_sync),
        list(acked_delete),
        new_actions.sync,
        new_actions.delete,
    )

    return AgentInventoryResponse(
        ok=True,
        pending_actions_after=new_actions,
    )
