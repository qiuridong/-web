"""沙箱子进程运行器与结果序列化原语。

职责边界
--------
本模块属于 ``app.runner`` 执行层，仅依赖标准库与 ``app.runner.stdio_protocol``，
**不依赖** ``app.db``、``app.services``、``app.scheduler`` 或 ``app.api``：
- 供 ``app.services.script_upload_service`` 执行脚本 ``dry-run`` 沙箱校验；
- 供 ``app.scheduler.executor`` 与 ``app.api.v1.agent`` 复用异常退出诊断、白名单环境变量构造及
  ``result_data_json`` 体积安全序列化，消除各模块对 ``executor`` 私有函数的反向耦合。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from loguru import logger

from app.runner.stdio_protocol import (
    RunContextPayload,
    pack_input,
    parse_result_line,
)

#: 子进程超时后发送 SIGTERM 等待升级 SIGKILL 的宽限秒数
KILL_GRACE_SEC: int = 5

#: stdout / stderr 各自落库上限（256 KiB）；超出部分保留尾部并标记截断
DEFAULT_MAX_LOG_BYTES: int = 262144

#: result_data_json 单字段落库体积上限（16 KiB）
RESULT_DATA_MAX: int = 16384

#: backend/ 根目录绝对路径（用于定位独立 sandbox_runner.py 并从 PYTHONPATH 剥离）
BACKEND_DIR: Path = Path(__file__).resolve().parents[2]

#: 严禁透传给脚本子进程的宿主机敏感环境变量
FORBIDDEN_ENV_KEYS: frozenset[str] = frozenset({
    "PYTHONPATH",
    "ENCRYPTION_KEY",
    "ENCRYPTION_KEY_PATH",
    "DATABASE_URL",
    "SECRET_KEY",
})


def safe_dump_result_json(data: Any, *, max_bytes: int = RESULT_DATA_MAX) -> str:
    """安全序列化 ``RunResult.data``；超长或不可序列化时包装为合法 JSON 对象。"""
    try:
        text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return json.dumps(
            {"_unserializable": str(data)[:max_bytes]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    if len(text) > max_bytes:
        return json.dumps(
            {"_truncated": True, "_preview": text[:max_bytes]},
            ensure_ascii=False,
            separators=(",", ":"),
        )
    return text


def truncate_output_bytes(buf: bytes, limit: int) -> tuple[str, bool]:
    """将字节流解码为 UTF-8 字符串；超过 ``limit`` 时截取尾部并冠以省略标记。"""
    if len(buf) <= limit:
        return buf.decode("utf-8", errors="replace"), False
    tail = buf[-limit:]
    head = b"[...truncated...]\n"
    return (head + tail).decode("utf-8", errors="replace"), True


def build_sandbox_env(
    *,
    instance_id: int,
    run_id: int,
    script_slug: str,
    data_dir: str,
    env_passthrough: Iterable[str],
    backend_dir: Path = BACKEND_DIR,
) -> dict[str, str]:
    """构造子进程最小白名单环境变量，剥离 ``backend/`` 路径以禁止脚本 ``import app.*``。"""
    env: dict[str, str] = {}
    if sys.platform == "win32":
        for key in ("PATH", "SYSTEMROOT", "SystemRoot", "COMSPEC", "TEMP", "TMP"):
            if key in os.environ:
                env[key] = os.environ[key]
        env.setdefault("HOME", os.environ.get("USERPROFILE", ""))
    else:
        if "PATH" in os.environ:
            env["PATH"] = os.environ["PATH"]
        env.setdefault("HOME", os.environ.get("HOME", "/tmp"))
    env["LANG"] = os.environ.get("LANG", "C.UTF-8")
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    env["RUN_ID"] = str(run_id)
    env["INSTANCE_ID"] = str(instance_id)
    env["SCRIPT_SLUG"] = script_slug
    env["DATA_DIR"] = data_dir

    parent_pythonpath = os.environ.get("PYTHONPATH", "")
    if parent_pythonpath:
        safe_paths: list[str] = []
        for raw_path in parent_pythonpath.split(os.pathsep):
            if not raw_path:
                continue
            try:
                abs_p = Path(raw_path).resolve()
            except (OSError, ValueError):
                continue
            if abs_p == backend_dir or abs_p.is_relative_to(backend_dir):
                continue
            safe_paths.append(raw_path)
        if safe_paths:
            env["PYTHONPATH"] = os.pathsep.join(safe_paths)

    for name in env_passthrough or []:
        if name in FORBIDDEN_ENV_KEYS:
            logger.warning("env_passthrough 含敏感变量 {!r}，已强制拒绝", name)
            continue
        if name in os.environ:
            env[name] = os.environ[name]

    return env


def spawn_process_group_kwargs() -> dict[str, Any]:
    """返回 ``asyncio.create_subprocess_exec`` 创建独立进程组的跨平台参数。"""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


async def terminate_process_tree(
    proc: asyncio.subprocess.Process,
    *,
    grace_sec: int = KILL_GRACE_SEC,
) -> None:
    """终止子进程及其派生的全部孙进程（Linux 走 killpg，Windows 走 taskkill /T /F）。"""
    if sys.platform == "win32":
        if proc.returncode is not None:
            return
        try:
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(proc.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            await asyncio.wait_for(killer.wait(), timeout=5)
        except (TimeoutError, OSError):
            if proc.returncode is None:
                proc.kill()
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(proc.wait(), timeout=5)
        return

    pgid = proc.pid
    try:
        os.killpg(pgid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return

    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=grace_sec)

    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        return
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(proc.wait(), timeout=5)


def diagnose_abnormal_exit(
    exit_code: int, stderr_text: str
) -> tuple[str, dict[str, Any]]:
    """当子进程异常退出且未输出 ``__RUN_RESULT__`` 协议帧时，生成结构化诊断与修复建议。"""
    lines = [ln.strip() for ln in (stderr_text or "").splitlines() if ln.strip()]
    tail_line = lines[-1][:220] if lines else ""
    stderr_tail = "\n".join(lines[-8:])[-1000:] if lines else ""

    def _find_exc_line(prefixes: tuple[str, ...]) -> str:
        for ln in reversed(lines):
            if any(ln.startswith(p) or f"{p}:" in ln for p in prefixes):
                return ln[:240]
        return tail_line

    if exit_code in (-9, 137):
        stage = "runtime_exception"
        error_class = "OutOfMemoryOrKilled"
        suggestion = (
            "子进程被 SIGKILL(-9/137) 强制终止，通常是内存耗尽触发系统 OOM Killer"
            "（例如无头浏览器或大数据解析峰值内存超限），请检查可用内存、配置 Swap 或优化脚本内存占用"
        )
        detail = f" (stderr: {tail_line})" if tail_line else ""
        message = f"子进程异常退出 exit_code={exit_code}（疑似 OOM 内存不足被强杀）{detail} —— {suggestion}"
    elif "ModuleNotFoundError" in stderr_text or "ImportError" in stderr_text:
        is_mnf = "ModuleNotFoundError" in stderr_text
        stage = "dependency_install"
        error_class = "ModuleNotFoundError" if is_mnf else "ImportError"
        matched = _find_exc_line(("ModuleNotFoundError", "ImportError"))
        suggestion = "运行环境缺少所需 Python 依赖包，请在脚本 requirements.txt 中声明并在运行节点安装该依赖"
        message = f"子进程异常退出 exit_code={exit_code}: {matched} —— {suggestion}"
    elif "IndentationError" in stderr_text or "SyntaxError" in stderr_text:
        is_indent = "IndentationError" in stderr_text
        stage = "script_load"
        error_class = "IndentationError" if is_indent else "SyntaxError"
        matched = _find_exc_line(("IndentationError", "SyntaxError"))
        suggestion = "脚本存在 Python 语法或缩进错误，请结合 stderr 报错行号检查括号、冒号与缩进对齐"
        message = f"子进程异常退出 exit_code={exit_code}: {matched} —— {suggestion}"
    else:
        stage = "runtime_exception"
        error_class = "SubprocessCrash"
        suggestion = "子进程未输出协议结果即崩溃退出，请结合 stderr 日志排查解释器环境或底层崩溃原因"
        suffix = f": {tail_line}" if tail_line else ",未拿到 RunResult"
        message = f"子进程异常退出 exit_code={exit_code}{suffix} —— {suggestion}"

    data: dict[str, Any] = {
        "stage": stage,
        "error_class": error_class,
        "exit_code": exit_code,
        "suggestion": suggestion,
    }
    if stderr_tail:
        data["traceback_tail"] = stderr_tail
    return message[:512], data


async def run_sandbox_subprocess(
    *,
    script_dir: Path,
    config: dict[str, Any],
    context: RunContextPayload,
    timeout_sec: int,
    env_passthrough: Iterable[str],
    broker_publish: Callable[[str, str], None] | None = None,
    max_log_bytes: int = DEFAULT_MAX_LOG_BYTES,
    on_spawn: Callable[[asyncio.subprocess.Process], Any] | None = None,
    on_exit: Callable[[], bool] | None = None,
    terminate_fn: Callable[[asyncio.subprocess.Process], Any] = terminate_process_tree,
) -> dict[str, Any]:
    """启动独立 ``sandbox_runner.py`` 子进程并流式收集输出与结构化 ``RunResult``。"""
    env = build_sandbox_env(
        instance_id=context.instance_id,
        run_id=context.run_id,
        script_slug=context.script_slug,
        data_dir=context.data_dir,
        env_passthrough=env_passthrough,
    )
    sandbox_path = BACKEND_DIR / "sandbox_runner.py"
    cmd = [sys.executable, "-u", str(sandbox_path)]

    start_ts = time.monotonic()
    started_at = datetime.now(UTC)

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(script_dir),
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            **spawn_process_group_kwargs(),
        )
    except (OSError, FileNotFoundError) as exc:
        return {
            "status": "error",
            "exit_code": None,
            "duration_ms": int((time.monotonic() - start_ts) * 1000),
            "result_message": f"子进程启动失败: {type(exc).__name__}: {exc}",
            "result_data": {
                "stage": "script_load",
                "error_class": type(exc).__name__,
                "suggestion": "无法拉起 Python 子进程，请检查解释器路径、脚本工作目录是否存在及执行权限",
            },
            "stdout": "",
            "stderr": f"[exec failed] {exc}",
            "stdout_truncated": False,
            "stderr_truncated": False,
            "started_at": started_at,
            "finished_at": datetime.now(UTC),
        }

    if on_spawn is not None:
        maybe_coro = on_spawn(proc)
        if asyncio.iscoroutine(maybe_coro):
            await maybe_coro

    stdin_payload = pack_input(config=config, context=context)
    try:
        assert proc.stdin is not None
        proc.stdin.write(stdin_payload.encode("utf-8"))
        await proc.stdin.drain()
        proc.stdin.close()
    except (BrokenPipeError, ConnectionResetError):
        pass

    stdout_buf = bytearray()
    stderr_buf = bytearray()
    stdout_truncated = False
    stderr_truncated = False
    protocol_result: dict[str, Any] | None = None

    async def _pump(
        reader: asyncio.StreamReader | None,
        sink: bytearray,
        stream_name: str,
    ) -> None:
        nonlocal stdout_truncated, stderr_truncated, protocol_result
        if reader is None:
            return
        while True:
            try:
                line = await reader.readline()
            except (asyncio.LimitOverrunError, ValueError):
                line = await reader.read(65536)
            if not line:
                return

            if stream_name == "stdout":
                parsed = parse_result_line(line.decode("utf-8", errors="replace"))
                if parsed is not None:
                    protocol_result = parsed

            if len(sink) + len(line) <= max_log_bytes:
                sink.extend(line)
            else:
                remaining = max(0, max_log_bytes - len(sink))
                if remaining:
                    sink.extend(line[:remaining])
                if stream_name == "stdout":
                    stdout_truncated = True
                else:
                    stderr_truncated = True

            if broker_publish is not None:
                with contextlib.suppress(Exception):
                    text = line.decode("utf-8", errors="replace").rstrip()
                    if text:
                        broker_publish(stream_name, text)

    pumps = [
        asyncio.create_task(_pump(proc.stdout, stdout_buf, "stdout")),
        asyncio.create_task(_pump(proc.stderr, stderr_buf, "stderr")),
    ]

    timed_out = False
    cancelled = False
    try:
        async with asyncio.timeout(timeout_sec):
            await proc.wait()
    except TimeoutError:
        timed_out = True
        logger.warning(
            "子进程超时 instance_id={} run_id={} timeout={}s pid={}",
            context.instance_id,
            context.run_id,
            timeout_sec,
            proc.pid,
        )
        marker = f"[TIMEOUT after {timeout_sec}s, killing process tree]\n".encode()
        stderr_buf.extend(marker)
        if broker_publish is not None:
            with contextlib.suppress(Exception):
                broker_publish("stderr", marker.decode("utf-8").rstrip())
        await terminate_fn(proc)
    except asyncio.CancelledError:
        await terminate_fn(proc)
        raise
    except Exception as exc:
        logger.error(
            "子进程执行异常 instance_id={} run_id={} err={}",
            context.instance_id,
            context.run_id,
            exc,
        )
        await terminate_fn(proc)
        raise
    finally:
        for task in pumps:
            try:
                await asyncio.wait_for(task, timeout=2)
            except (TimeoutError, asyncio.CancelledError):
                task.cancel()
        if on_exit is not None:
            cancelled = bool(on_exit())

    exit_code = proc.returncode if proc.returncode is not None else -1
    finished_at = datetime.now(UTC)
    duration_ms = int((time.monotonic() - start_ts) * 1000)

    stdout_text, was_so_trunc = truncate_output_bytes(bytes(stdout_buf), max_log_bytes)
    stderr_text, was_se_trunc = truncate_output_bytes(bytes(stderr_buf), max_log_bytes)
    stdout_truncated = stdout_truncated or was_so_trunc
    stderr_truncated = stderr_truncated or was_se_trunc

    result_dict = protocol_result
    if result_dict is None:
        for line in reversed(stdout_text.splitlines()):
            parsed = parse_result_line(line)
            if parsed is not None:
                result_dict = parsed
                break

    if cancelled:
        status = "cancelled"
        message = "执行进程已响应取消请求并终止"
        data: dict[str, Any] = {}
    elif timed_out:
        status = "timeout"
        exit_code = -15
        message = f"脚本超时(>{timeout_sec}s),已强制终止"
        data = {
            "stage": "timeout",
            "error_class": "TimeoutError",
            "timeout_sec": timeout_sec,
            "suggestion": (
                f"脚本执行超过 {timeout_sec}s 上限被终止，请检查是否存在网络卡死，"
                "或在实例配置中调大超时时间（需大于 random_delay_sec + 60）"
            ),
        }
    elif result_dict is not None:
        success = bool(result_dict.get("success", False))
        status = "success" if success else "failure"
        message = str(result_dict.get("message", ""))[:512]
        raw_data = result_dict.get("data") or {}
        data = raw_data if isinstance(raw_data, dict) else {"_raw": str(raw_data)[:RESULT_DATA_MAX]}
    elif exit_code == 0:
        status = "error"
        message = "子进程退出 0 但未输出 __RUN_RESULT__ 行(协议异常)"
        data = {
            "stage": "runtime_exception",
            "error_class": "NoResultMarker",
            "suggestion": "脚本可能提前调用了 os._exit(0) 或劫持了标准输出，请确保由 run(config, context) 正常返回 RunResult",
        }
    else:
        status = "error"
        message, data = diagnose_abnormal_exit(exit_code, stderr_text)

    return {
        "status": status,
        "exit_code": exit_code,
        "duration_ms": duration_ms,
        "result_message": message,
        "result_data": data,
        "stdout": stdout_text,
        "stderr": stderr_text,
        "stdout_truncated": stdout_truncated,
        "stderr_truncated": stderr_truncated,
        "started_at": started_at,
        "finished_at": finished_at,
    }
