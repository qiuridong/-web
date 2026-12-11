"""signin-agent — 签到管家远程节点 agent。

设计稿:`进度/设计/远程VPS脚本执行调研.md` § 9
平台契约:配合 backend/app/api/v1/agent.py(4 个端点)+ backend/sandbox_runner.py

功能:
- HTTPS long-polling 从主面板拉 task(GET /api/v1/agent/poll?wait=30)
- 调本地 sandbox_runner.py 子进程跑脚本(独立 venv,Python 3.10+)
- 增量回传 stdout/stderr(POST /api/v1/agent/runs/{id}/stdout)
- 终态回传 result(POST /api/v1/agent/runs/{id}/result)
- 心跳每 30s(POST /api/v1/agent/heartbeat)

依赖:仅 ``httpx`` + ``PyYAML``(stdlib 之外)。不依赖 backend 任何模块。

启动:
    python3 signin_agent.py --config /etc/signin-agent/config.yaml
    # 或者命令行覆盖配置
    python3 signin_agent.py --master https://jb.aijiaxia.cc --token sa_xxx --scripts-dir /opt/signin-agent/scripts

systemd 部署见 ``install.sh``。

安全:
- node_token 在 ``/etc/signin-agent/config.yaml``,chmod 600
- 主面板下发的 task config 是**已解密的明文**(主密钥永不离开主面板)
- agent 跑完 task 立刻销毁 stdin 内容,不持久化 config
"""
from __future__ import annotations

import argparse
import contextlib
import fnmatch
import hashlib
import io
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass
from datetime import UTC
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

try:
    import httpx
except ImportError:
    sys.stderr.write("❌ 缺少依赖 httpx,运行:pip install httpx pyyaml\n")
    sys.exit(1)

try:
    import yaml
except ImportError:
    sys.stderr.write("❌ 缺少依赖 PyYAML,运行:pip install httpx pyyaml\n")
    sys.exit(1)


# ============================================================
# 常量
# ============================================================
AGENT_VERSION = "1.4.1"
DEFAULT_CONFIG_PATH = "/etc/signin-agent/config.yaml"
RESULT_MARKER = "__RUN_RESULT__"

# 主面板 long polling wait 时长(server max 60,这里取 30)
POLL_WAIT_SEC = 30
# HTTP 总超时 = wait + 10(给网络余量)
POLL_HTTP_TIMEOUT = POLL_WAIT_SEC + 10
# poll 失败后重试基础间隔(指数退避)
POLL_RETRY_BASE_SEC = 5
POLL_RETRY_MAX_SEC = 60

# 心跳间隔
HEARTBEAT_INTERVAL_SEC = 30
# 心跳失败后快速重试:等几秒再补发一次(跨洋链路单次抖动补偿,
# 否则 last_seen_at 空洞 ≥60s,面板 UI 会闪"离线"误报)
HEARTBEAT_RETRY_DELAY_SEC = 5

# stdout 增量上报频率(每多少 ms 一批,避免高频请求)
STDOUT_FLUSH_INTERVAL_MS = 1500

# stdout 单批最大行数(避免单次 payload 太大)
STDOUT_BATCH_MAX_LINES = 50

# 子进程最大 timeout(从 task.timeout_sec 拿,这里是 fallback)
TASK_TIMEOUT_FALLBACK_SEC = 600
MAX_STREAM_BYTES = 262144
CONTROL_INTERVAL_SEC = 2


class _TailBuffer:
    """Bound retained output while it is produced, including unterminated lines."""

    def __init__(self, limit: int = MAX_STREAM_BYTES) -> None:
        self.limit = limit
        self.data = bytearray()
        self.truncated = False
        self.lock = threading.Lock()

    def append(self, text: str) -> None:
        raw = text.encode("utf-8", errors="replace")
        with self.lock:
            self.truncated |= len(self.data) + len(raw) > self.limit
            self.data.extend(raw[-self.limit:])
            if len(self.data) > self.limit:
                del self.data[:-self.limit]

    def text(self) -> str:
        with self.lock:
            return bytes(self.data).decode("utf-8", errors="replace")


def _script_env(task: dict[str, Any], timezone: str) -> dict[str, str]:
    allowed = {"PATH", "HOME", "USERPROFILE", "LANG", "LC_ALL", "TEMP", "TMP",
               "SYSTEMROOT", "COMSPEC", "DISPLAY", "XAUTHORITY"}
    forbidden = {"PYTHONPATH", "PYTHONHOME", "ENCRYPTION_KEY", "ENCRYPTION_KEY_PATH",
                 "DATABASE_URL", "SECRET_KEY", "NODE_TOKEN", "MASTER_URL"}
    allowed.update(str(key).upper() for key in task.get("env_passthrough") or [])
    env = {key: value for key, value in os.environ.items()
           if key.upper() in allowed and key.upper() not in forbidden}
    env.update(TZ=timezone, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1",
               SCRIPT_SLUG=str(task["script_slug"]))
    return env


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    if sys.platform == "win32":
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5)
        # Kill descendants even when the group leader already exited.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)

# MVP-2 · Bundle 同步
# 本地脚本目录里的版本 marker 文件名(存远端 bundle_sha256)
BUNDLE_MARKER_FILE = ".bundle_sha256"
# 拉 bundle.zip HTTP 超时(主面板 <= 5 MiB,60s 充足)
BUNDLE_FETCH_TIMEOUT_SEC = 60
# bundle 单个文件上限(防恶意 zip)— 与主面板 MAX_FILE_BYTES 四端对齐 2 MiB
BUNDLE_FILE_MAX_BYTES = 2 * 1024 * 1024
# bundle 总未压缩上限 — 与主面板 MAX_ZIP_TOTAL_BYTES 四端对齐 5 MiB
BUNDLE_TOTAL_MAX_BYTES = 5 * 1024 * 1024
# bundle 条目数上限 — 与主面板 MAX_ZIP_ENTRIES 对齐 500
BUNDLE_MAX_ENTRIES = 500

# 滚动日志文件单文件大小与保留份数（10 MiB × 5）
LOG_ROTATE_MAX_BYTES = 10 * 1024 * 1024
LOG_ROTATE_BACKUP_COUNT = 5

# 本地磁盘日志与临时产物定时巡检清理间隔（每 6 小时）
ARTIFACT_CLEANUP_INTERVAL_SEC = 6 * 3600
# 单实例目录最多保留的最近 cf_error_* 截图数与保留天数
MAX_CF_ERROR_SCREENSHOTS = 15
CF_ERROR_RETENTION_DAYS = 14
# scripts_dir 下残留 .tmp-* / .backup-* 目录过期秒数（1 小时）
STALE_TMP_DIR_AGE_SEC = 3600
# MVP-2 · sync 时保留的"运行时产物目录"(bundle 不含这些,但本地有就保留)
# 这些目录由脚本运行时生成(selenium driver cache / 实例 data / cookies / etc),
# 全目录替换式 sync 会丢掉,所以在 os.replace 前先 move 到 tmp 里保留。
RUNTIME_PRESERVE_DIRS: frozenset[str] = frozenset({
    "downloaded_files",      # seleniumbase chromedriver lock 等
    "data",                  # 历史数据
    "__pycache__",           # 字节码 cache(下次重生成)
    "_dry_run_data",         # dry-run 产物
    ".backups",              # 在线编辑生成的备份
})

# Inventory report 周期(秒)— agent 主动报告本地部署 + 探测 pending_actions
INVENTORY_REPORT_INTERVAL_SEC = 300  # 5 min 兜底,避免 poll 漏 pending hint


# ============================================================
# 配置加载
# ============================================================
@dataclass
class AgentConfig:
    master_url: str
    node_token: str
    scripts_dir: Path
    python_bin: str = "/usr/bin/python3"
    sandbox_runner: Path = Path("/opt/signin-agent/sandbox_runner.py")
    data_dir: Path = Path("/var/lib/signin-agent/data")
    log_dir: Path = Path("/var/log/signin-agent")
    log_retention_days: int = 30
    timezone: str = "Asia/Shanghai"
    log_level: str = "INFO"

    @classmethod
    def load(cls, path: str | Path) -> AgentConfig:
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"config 文件不存在: {path}")
        with path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AgentConfig:
        try:
            return cls(
                master_url=str(data["master_url"]).rstrip("/"),
                node_token=str(data["node_token"]),
                scripts_dir=Path(data["scripts_dir"]),
                python_bin=str(data.get("python_bin", "/usr/bin/python3")),
                sandbox_runner=Path(
                    data.get("sandbox_runner", "/opt/signin-agent/sandbox_runner.py")
                ),
                data_dir=Path(data.get("data_dir", "/var/lib/signin-agent/data")),
                log_dir=Path(data.get("log_dir", "/var/log/signin-agent")),
                log_retention_days=max(1, int(data.get("log_retention_days", 30) or 30)),
                timezone=str(data.get("timezone", "Asia/Shanghai")),
                log_level=str(data.get("log_level", "INFO")).upper(),
            )
        except KeyError as exc:
            raise ValueError(f"config 缺关键字段: {exc}") from exc

    def merge_args(self, args: argparse.Namespace) -> None:
        """命令行参数覆盖配置文件。"""
        if getattr(args, "master", None):
            self.master_url = args.master.rstrip("/")
        if getattr(args, "token", None):
            self.node_token = args.token
        if getattr(args, "scripts_dir", None):
            self.scripts_dir = Path(args.scripts_dir)
        if getattr(args, "python", None):
            self.python_bin = args.python
        if getattr(args, "log_dir", None):
            self.log_dir = Path(args.log_dir)
        if getattr(args, "log_level", None):
            self.log_level = args.log_level.upper()


def configure_agent_logging(config: AgentConfig) -> logging.Logger:
    """初始化 Agent 日志系统：stderr + RotatingFileHandler(agent.log + 独立 error.log)。

    若日志目录无写权限或不可创建，自动降级为仅输出到 stderr，不阻断服务启动。
    """
    level_num = getattr(logging, str(config.log_level).upper(), logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(threadName)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    agent_logger = logging.getLogger("signin-agent")
    agent_logger.setLevel(level_num)
    agent_logger.propagate = False

    # 关闭并移除旧 handler，防止测试或重入时产生重复日志与文件句柄泄漏
    for old_handler in list(agent_logger.handlers):
        agent_logger.removeHandler(old_handler)
        with contextlib.suppress(Exception):
            old_handler.close()

    stderr_handler = logging.StreamHandler(sys.stderr)
    stderr_handler.setLevel(level_num)
    stderr_handler.setFormatter(formatter)
    agent_logger.addHandler(stderr_handler)

    if config.log_dir:
        try:
            log_dir = Path(config.log_dir)
            log_dir.mkdir(parents=True, exist_ok=True)

            app_file_handler = RotatingFileHandler(
                log_dir / "agent.log",
                maxBytes=LOG_ROTATE_MAX_BYTES,
                backupCount=LOG_ROTATE_BACKUP_COUNT,
                encoding="utf-8",
            )
            app_file_handler.setLevel(level_num)
            app_file_handler.setFormatter(formatter)
            agent_logger.addHandler(app_file_handler)

            err_file_handler = RotatingFileHandler(
                log_dir / "error.log",
                maxBytes=LOG_ROTATE_MAX_BYTES,
                backupCount=LOG_ROTATE_BACKUP_COUNT,
                encoding="utf-8",
            )
            err_file_handler.setLevel(logging.ERROR)
            err_file_handler.setFormatter(formatter)
            agent_logger.addHandler(err_file_handler)
        except OSError as exc:
            agent_logger.warning(
                f"日志目录 {config.log_dir} 不可写，降级为仅 stderr 输出: {exc}"
            )

    return agent_logger


def _diagnose_subprocess_crash(
    exit_code: int, stderr_full: str
) -> tuple[str, dict[str, Any]]:
    """子进程未输出 __RUN_RESULT__ 即异常退出时，识别 OOM / 语法 / 依赖错误并提取关键行。"""
    lines = [ln.strip() for ln in (stderr_full or "").splitlines() if ln.strip()]
    tail_line = lines[-1][:220] if lines else ""
    stderr_tail = "\n".join(lines[-8:])[-1000:] if lines else ""

    def _find_line(keywords: tuple[str, ...]) -> str:
        for ln in reversed(lines):
            if any(ln.startswith(k) or f"{k}:" in ln for k in keywords):
                return ln[:240]
        return tail_line

    if exit_code in (-9, 137):
        stage = "runtime_exception"
        error_class = "OutOfMemoryOrKilled"
        suggestion = (
            "远程节点子进程被 SIGKILL(-9/137) 强杀，通常是内存耗尽触发内核 OOM 或触及 systemd MemoryMax，"
            "请检查节点可用内存、开启 Swap 或降低浏览器并发负载"
        )
        message = (
            f"子进程 exit={exit_code}（疑似 OOM 内存不足被强杀）且未输出 __RUN_RESULT__，"
            f"stderr 尾部: {tail_line or '(空)'} —— {suggestion}"
        )
    elif "ModuleNotFoundError" in stderr_full or "ImportError" in stderr_full:
        is_mnf = "ModuleNotFoundError" in stderr_full
        stage = "dependency_install"
        error_class = "ModuleNotFoundError" if is_mnf else "ImportError"
        matched = _find_line(("ModuleNotFoundError", "ImportError"))
        suggestion = "远程节点缺少脚本所需的 Python 依赖包，请在节点运行环境中按 requirements.txt 安装对应包"
        message = (
            f"子进程 exit={exit_code} 且未输出 __RUN_RESULT__，缺少依赖: {matched} —— {suggestion}"
        )
    elif "IndentationError" in stderr_full or "SyntaxError" in stderr_full:
        is_indent = "IndentationError" in stderr_full
        stage = "script_load"
        error_class = "IndentationError" if is_indent else "SyntaxError"
        matched = _find_line(("IndentationError", "SyntaxError"))
        suggestion = "脚本存在语法或缩进错误，请修复后重新同步至远程节点"
        message = (
            f"子进程 exit={exit_code} 且未输出 __RUN_RESULT__，语法错误: {matched} —— {suggestion}"
        )
    else:
        stage = "runtime_exception"
        error_class = "NoResultMarker"
        suggestion = "子进程未输出协议结果即崩溃退出，请结合 stderr 日志排查远程节点运行环境"
        message = (
            f"子进程 exit={exit_code} 且未输出 __RUN_RESULT__,"
            f"stderr 尾部: {stderr_full[-200:] if stderr_full else '(空)'}"
        )

    data: dict[str, Any] = {
        "stage": stage,
        "error_class": error_class,
        "exit_code": exit_code,
        "suggestion": suggestion,
    }
    if stderr_tail:
        data["traceback_tail"] = stderr_tail
    return message[:512], data

# ============================================================
# 全局停止标志(SIGTERM 触发)
# ============================================================
_stop_event = threading.Event()


def _on_signal(signum: int, _frame: Any) -> None:
    name = signal.Signals(signum).name
    logging.getLogger("signin-agent").info(
        f"收到信号 {name},准备退出..."
    )
    _stop_event.set()


# ============================================================
# Agent 主类
# ============================================================
class Agent:
    """signin-agent 主类 — 持有 httpx Session、配置、运行状态。"""

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.logger = logging.getLogger("signin-agent")
        self.client = httpx.Client(
            base_url=config.master_url,
            headers={
                "Authorization": f"Bearer {config.node_token}",
                "User-Agent": f"signin-agent/{AGENT_VERSION}",
            },
            timeout=POLL_HTTP_TIMEOUT,
            follow_redirects=False,
        )
        self._heartbeat_thread: threading.Thread | None = None
        self._poll_retry_sec = POLL_RETRY_BASE_SEC
        # Bind receipts to the exact control plane + credential. Never replay an
        # old installation's run IDs into another database after reconfiguration.
        identity = hashlib.sha256((config.master_url + "\0" + config.node_token).encode()).hexdigest()[:24]
        self._outbox = config.data_dir / ".result-outbox" / identity

    # ----------------------------------------------------------
    # 主循环
    # ----------------------------------------------------------
    def run(self) -> int:
        """主循环:启动心跳 + long-polling。

        return: exit code(0 正常停止,1 致命错误)
        """
        self.logger.info(
            f"signin-agent {AGENT_VERSION} 启动,master={self.config.master_url}"
        )
        # 启动前自检
        if not self._sanity_check():
            return 1

        # 启动期执行一次本地超期日志与临时产物清理
        try:
            self._cleanup_local_artifacts()
        except Exception as exc:
            self.logger.warning(f"启动期本地产物清理失败(忽略): {exc}")

        # 启动心跳线程
        self._start_heartbeat()

        # 启动时报告本地 inventory(让主面板的 nodes.deployed_scripts 与现实对齐)
        try:
            self._post_inventory_report(acked_sync=[], acked_delete=[])
        except Exception as exc:
            self.logger.warning(f"启动 inventory-report 失败(忽略): {exc}")

        # 主 poll 循环
        last_inventory_report_at = time.monotonic()
        last_artifact_cleanup_at = time.monotonic()
        try:
            while not _stop_event.is_set():
                # Drain durable receipts before accepting more business work.
                # Network errors never cause the completed script to run again.
                if not self._flush_outbox():
                    self._wait_with_backoff()
                    continue
                try:
                    task, pending_actions = self._poll()
                except (httpx.TimeoutException, httpx.NetworkError) as exc:
                    hint = ""
                    msg = str(exc).lower()
                    if "name resolution" in msg or "getaddrinfo" in msg:
                        # DNS 故障是 VPS 系统层问题(resolv.conf 损坏 /
                        # systemd-resolved 被 OOM 杀等),agent 无法自愈,
                        # 直接在日志里给可操作修复命令
                        hint = (
                            " [DNS 解析失败 — 修复: printf 'nameserver 8.8.8.8"
                            "\\nnameserver 1.1.1.1\\n' > /etc/resolv.conf"
                            " 后无需重启 agent,自动恢复]"
                        )
                    self.logger.warning(
                        f"poll 网络错误({type(exc).__name__}): {exc},"
                        f"{self._poll_retry_sec}s 后重试{hint}"
                    )
                    self._wait_with_backoff()
                    continue
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == 401:
                        self.logger.error(
                            "poll 401 — token 失效或节点被禁用,请检查 config"
                        )
                        # token 错就别再重试浪费请求
                        time.sleep(60)
                        continue
                    self.logger.error(
                        f"poll HTTP {exc.response.status_code}: {exc.response.text[:200]}"
                    )
                    self._wait_with_backoff()
                    continue
                except Exception as exc:
                    self.logger.exception(f"poll 未知异常: {exc}")
                    self._wait_with_backoff()
                    continue

                # MVP-2 推送同步:先处理 pending_actions(主面板 → agent 的 push)
                if pending_actions is not None and (
                    pending_actions.get("sync") or pending_actions.get("delete")
                ):
                    try:
                        self._handle_pending_actions(pending_actions)
                    except Exception as exc:
                        self.logger.exception(
                            f"处理 pending_actions 未捕获异常: {exc}"
                        )

                # 拿到任务就跑(单线程,串行)
                if task is not None:
                    # 重置 backoff(刚有任务 = 网络通畅)
                    self._poll_retry_sec = POLL_RETRY_BASE_SEC
                    try:
                        self._execute(task)
                    except Exception as exc:
                        # execute 内部已 try/catch + post_result,这里是最后兜底
                        self.logger.exception(
                            f"execute 未捕获异常 run_id={task.get('run_id')}: {exc}"
                        )
                else:
                    # 无任务 — 立即再 poll(server long-polling 已经等了 30s)
                    pass

                # 周期 inventory-report 兜底(防 pending_actions 在 poll 间隙
                # 被新加的、agent 漏掉:周期上报会触发主面板再 push)
                if (
                    time.monotonic() - last_inventory_report_at
                    > INVENTORY_REPORT_INTERVAL_SEC
                ):
                    try:
                        self._post_inventory_report(
                            acked_sync=[], acked_delete=[]
                        )
                        last_inventory_report_at = time.monotonic()
                    except Exception as exc:
                        self.logger.debug(
                            f"周期 inventory-report 失败(忽略): {exc}"
                        )

                # 每 6 小时巡检清理本地过期日志、截图与残留临时目录
                if (
                    time.monotonic() - last_artifact_cleanup_at
                    >= ARTIFACT_CLEANUP_INTERVAL_SEC
                ):
                    try:
                        self._cleanup_local_artifacts()
                    except Exception as exc:
                        self.logger.warning(f"周期清理本地产物失败(忽略): {exc}")
                    last_artifact_cleanup_at = time.monotonic()

        except KeyboardInterrupt:
            self.logger.info("被 Ctrl-C 中断,退出")
        finally:
            self.client.close()
            self.logger.info("signin-agent 退出")
        return 0

    # ----------------------------------------------------------
    # 自检(启动时跑一次)
    # ----------------------------------------------------------
    def _sanity_check(self) -> bool:
        ok = True

        # Python 检查
        if not Path(self.config.python_bin).is_file() and not _which(
            self.config.python_bin
        ):
            self.logger.error(f"python_bin 不存在: {self.config.python_bin}")
            ok = False
        else:
            self.logger.info(f"✓ python_bin: {self.config.python_bin}")

        # sandbox_runner 检查
        if not self.config.sandbox_runner.is_file():
            self.logger.error(
                f"sandbox_runner 不存在: {self.config.sandbox_runner};"
                f"请从主面板 backend/sandbox_runner.py 拷贝过来"
            )
            ok = False
        else:
            self.logger.info(
                f"✓ sandbox_runner: {self.config.sandbox_runner}"
            )

        # scripts_dir 检查
        if not self.config.scripts_dir.is_dir():
            self.logger.warning(
                f"scripts_dir 不存在,自动创建: {self.config.scripts_dir}"
            )
            try:
                self.config.scripts_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self.logger.error(f"scripts_dir 创建失败: {exc}")
                ok = False
        else:
            scripts = [
                d.name for d in self.config.scripts_dir.iterdir() if d.is_dir()
            ]
            self.logger.info(
                f"✓ scripts_dir: {self.config.scripts_dir} (已部署 {len(scripts)} 个: {scripts})"
            )

        # data_dir 检查
        try:
            self.config.data_dir.mkdir(parents=True, exist_ok=True)
            self.logger.info(f"✓ data_dir: {self.config.data_dir}")
        except OSError as exc:
            self.logger.error(f"data_dir 创建失败 {self.config.data_dir}: {exc}")
            ok = False

        # 主面板连通性测试 + token 验证(用 heartbeat)
        try:
            r = self.client.post(
                "/api/v1/agent/heartbeat",
                json={
                    "version": AGENT_VERSION,
                    "metadata": {"sanity_check": True},
                },
                timeout=10,
            )
            if r.status_code == 200:
                node_info = r.json()
                if int(node_info.get("execution_protocol_version", 0)) < 2:
                    self.logger.error("主面板不支持幂等回执协议；请先升级后端并完成 0008 迁移，再启动 Agent 1.4.0")
                    return False
                self.logger.info(
                    f"✓ 主面板连通,节点 id={node_info.get('node_id')} "
                    f"slug={node_info.get('node_slug')}"
                )
            elif r.status_code == 401:
                self.logger.error(
                    "✗ heartbeat 401 — node_token 失效或节点被禁用,请检查"
                )
                ok = False
            else:
                self.logger.error(
                    f"✗ heartbeat HTTP {r.status_code}: {r.text[:200]}"
                )
                ok = False
        except Exception as exc:
            self.logger.error(f"✗ heartbeat 测试失败: {exc}")
            ok = False

        return ok

    # ----------------------------------------------------------
    # 心跳后台线程
    # ----------------------------------------------------------
    def _start_heartbeat(self) -> None:
        def _send_once() -> bool:
            try:
                metrics = _collect_node_metrics()
                r = self.client.post(
                    "/api/v1/agent/heartbeat",
                    json={
                        "version": AGENT_VERSION,
                        "metadata": _collect_node_metadata(),
                        # v1.2.0+:资源指标。**要求主面板 >= 对应版本** ——
                        # AgentHeartbeatRequest 是 extra="forbid",老后端收到
                        # 未知字段会 422,心跳失败会让节点误判离线。
                        # 升级顺序必须是:主面板 → agent。
                        "metrics": metrics,
                    },
                    timeout=10,
                )
                if r.status_code != 200:
                    self.logger.debug(f"heartbeat HTTP {r.status_code}")
                    return False
                return True
            except Exception as exc:
                self.logger.debug(f"heartbeat 失败: {exc}")
                return False

        def _interruptible_sleep(seconds: int) -> None:
            # 分块等待支持 SIGTERM 中断
            for _ in range(seconds):
                if _stop_event.is_set():
                    break
                time.sleep(1)

        def _loop() -> None:
            while not _stop_event.is_set():
                ok = _send_once()
                if not ok and not _stop_event.is_set():
                    # 失败快速补发一次:单次网络抖动若等满 30s,
                    # last_seen_at 空洞就 ≥60s,面板 UI 会闪"离线"
                    _interruptible_sleep(HEARTBEAT_RETRY_DELAY_SEC)
                    if not _stop_event.is_set() and not _send_once():
                        self.logger.warning(
                            "heartbeat 连续 2 次失败,等下一周期"
                        )
                _interruptible_sleep(HEARTBEAT_INTERVAL_SEC)

        t = threading.Thread(target=_loop, name="heartbeat", daemon=True)
        t.start()
        self._heartbeat_thread = t

    # ----------------------------------------------------------
    # poll
    # ----------------------------------------------------------
    def _poll(self) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """Long-polling 拉 task + 读 pending_actions(piggyback push)。

        :returns: ``(task | None, pending_actions | None)``
        """
        r = self.client.get(
            "/api/v1/agent/poll",
            params={"wait": POLL_WAIT_SEC},
        )
        r.raise_for_status()
        data = r.json()
        return data.get("task"), data.get("pending_actions")

    def _wait_with_backoff(self) -> None:
        # 分块等待,响应 SIGTERM
        for _ in range(self._poll_retry_sec):
            if _stop_event.is_set():
                return
            time.sleep(1)
        # 指数退避(上限 POLL_RETRY_MAX_SEC)
        self._poll_retry_sec = min(
            self._poll_retry_sec * 2, POLL_RETRY_MAX_SEC
        )

    # ----------------------------------------------------------
    # MVP-2 · 同步脚本 bundle(从主面板 Pull)
    # ----------------------------------------------------------
    def _ensure_script_synced(self, script_slug: str) -> None:
        """确保本地 ``scripts_dir/<slug>/`` 与主面板一致(按需同步)。

        流程:
        1. GET /api/v1/agent/scripts/<slug>/manifest → 拿 ``bundle_sha256``
        2. 比对本地 ``.bundle_sha256`` marker:一致 + main.py 存在 → return
        3. GET /api/v1/agent/scripts/<slug>/bundle.zip → 校验 sha256
        4. 解压到 tmp → 原子 ``os.replace`` 到 ``scripts_dir/<slug>/``
        5. 写新 ``.bundle_sha256`` marker

        失败时**只 log 不抛**,让 _execute 后续的 "main.py 不存在" 检查兜底报错。

        :raises RuntimeError: bundle sha256 校验失败 / zip slip 攻击(此时主动抛,
            因为主面板的 bundle 不可信 = 系统出大问题,不该继续跑)
        """
        script_dir = self.config.scripts_dir / script_slug
        marker_path = script_dir / BUNDLE_MARKER_FILE

        # 步 1: 拉 manifest
        try:
            r = self.client.get(
                f"/api/v1/agent/scripts/{script_slug}/manifest",
                timeout=15,
            )
            r.raise_for_status()
            manifest = r.json()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                self.logger.warning(
                    f"主面板没有脚本 {script_slug!r}(404),跳过同步"
                )
            else:
                self.logger.warning(
                    f"拉 manifest 失败 slug={script_slug} HTTP {exc.response.status_code}:"
                    f" {exc.response.text[:200]}"
                )
            return
        except Exception as exc:
            self.logger.warning(
                f"拉 manifest 网络错误 slug={script_slug}: {exc}"
            )
            return

        remote_sha = str(manifest.get("bundle_sha256") or "")
        remote_size = int(manifest.get("bundle_size") or 0)
        if not remote_sha:
            self.logger.warning(
                f"manifest 缺 bundle_sha256,跳过同步 slug={script_slug}"
            )
            return

        # 步 2: 比对本地 marker
        local_sha = ""
        if marker_path.is_file():
            with contextlib.suppress(OSError):
                local_sha = marker_path.read_text(encoding="utf-8").strip()

        if local_sha == remote_sha and (script_dir / "main.py").is_file():
            self.logger.debug(
                f"脚本已最新 slug={script_slug} sha={remote_sha[:12]}"
            )
            return

        # 步 3: 拉 bundle.zip
        self.logger.info(
            f"⤓ 同步脚本 {script_slug}: local={local_sha[:12] or '(无)'} → "
            f"remote={remote_sha[:12]} ({remote_size} bytes)"
        )
        try:
            r = self.client.get(
                f"/api/v1/agent/scripts/{script_slug}/bundle.zip",
                timeout=BUNDLE_FETCH_TIMEOUT_SEC,
            )
            r.raise_for_status()
            bundle_bytes = r.content
        except Exception as exc:
            self.logger.error(f"拉取 bundle 失败 slug={script_slug}: {exc}")
            return

        if len(bundle_bytes) > BUNDLE_TOTAL_MAX_BYTES:
            self.logger.error(
                f"bundle 超过本地上限 {BUNDLE_TOTAL_MAX_BYTES} 字节"
                f" slug={script_slug} size={len(bundle_bytes)}"
            )
            return

        # 步 4: 校验 sha256
        actual_sha = hashlib.sha256(bundle_bytes).hexdigest()
        if actual_sha != remote_sha:
            raise RuntimeError(
                f"bundle sha256 不匹配 slug={script_slug} "
                f"expected={remote_sha[:16]} actual={actual_sha[:16]}"
            )

        # 步 5: 原子解压
        self.config.scripts_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = self.config.scripts_dir / f".tmp-{script_slug}-{int(time.time())}"
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir()

        try:
            with zipfile.ZipFile(io.BytesIO(bundle_bytes), "r") as zf:
                # 安全校验
                infos = zf.infolist()
                if len(infos) > BUNDLE_MAX_ENTRIES:
                    raise RuntimeError(
                        f"bundle 条目数 {len(infos)} > 上限 {BUNDLE_MAX_ENTRIES}"
                    )
                total_uncompressed = 0
                for info in infos:
                    name = info.filename
                    if name.endswith("/"):
                        continue
                    # Zip slip 防御:绝对路径 / .. / 反斜杠
                    normalized = name.replace("\\", "/")
                    if normalized.startswith("/") or ":" in normalized.split("/")[0]:
                        raise RuntimeError(
                            f"bundle 含绝对路径条目: {name!r}"
                        )
                    if any(p == ".." for p in normalized.split("/")):
                        raise RuntimeError(
                            f"bundle 含 .. 路径段: {name!r}"
                        )
                    if info.file_size > BUNDLE_FILE_MAX_BYTES:
                        raise RuntimeError(
                            f"bundle 单文件 {name!r} {info.file_size} > 上限"
                            f" {BUNDLE_FILE_MAX_BYTES}"
                        )
                    total_uncompressed += info.file_size
                    if total_uncompressed > BUNDLE_TOTAL_MAX_BYTES:
                        raise RuntimeError(
                            f"bundle 解压后总大小 {total_uncompressed} > 上限"
                            f" {BUNDLE_TOTAL_MAX_BYTES}"
                        )

                # 解压
                for info in zf.infolist():
                    if info.filename.endswith("/"):
                        continue
                    normalized = info.filename.replace("\\", "/")
                    target = tmp_dir / normalized
                    # 双保险:resolve 后必须在 tmp_dir 下
                    try:
                        target.resolve().relative_to(tmp_dir.resolve())
                    except ValueError as err:
                        raise RuntimeError(
                            f"解压逃出 tmp_dir: {target}"
                        ) from err
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, length=64 * 1024)

            # 写 marker
            (tmp_dir / BUNDLE_MARKER_FILE).write_text(
                remote_sha, encoding="utf-8"
            )

            # MVP-2 · 保留运行时产物:把旧目录里的 RUNTIME_PRESERVE_DIRS move 到
            # tmp_dir 对应位置,这样 os.replace 之后不会丢
            # (bundle 不含这些目录,所以 tmp_dir 里同名位置必然为空,不会冲突)
            preserved: list[str] = []
            if script_dir.exists():
                for preserve_name in RUNTIME_PRESERVE_DIRS:
                    src = script_dir / preserve_name
                    if not src.exists():
                        continue
                    dst = tmp_dir / preserve_name
                    if dst.exists():
                        # tmp 里已有同名(不太可能,bundle 过滤了)— 跳过保留旧
                        self.logger.debug(
                            f"sync: tmp 已含 {preserve_name},跳过保留 src"
                        )
                        continue
                    try:
                        os.replace(src, dst)
                        preserved.append(preserve_name)
                    except OSError as exc:
                        self.logger.warning(
                            f"保留运行时目录失败 {src}: {exc}(不阻断 sync)"
                        )
            if preserved:
                self.logger.info(
                    f"sync: 保留运行时产物 {preserved} from {script_slug}"
                )

            # 备份旧目录(若存在)
            backup_dir: Path | None = None
            if script_dir.exists():
                backup_dir = (
                    self.config.scripts_dir
                    / f".backup-{script_slug}-{int(time.time())}"
                )
                os.replace(script_dir, backup_dir)

            # 原子搬过去
            try:
                os.replace(tmp_dir, script_dir)
            except OSError as exc:
                # 回滚
                if backup_dir is not None and backup_dir.exists():
                    try:
                        os.replace(backup_dir, script_dir)
                    except OSError:
                        self.logger.exception(
                            f"回滚失败 backup={backup_dir} target={script_dir}"
                        )
                raise RuntimeError(
                    f"原子替换失败 slug={script_slug}: {exc}"
                ) from exc

            # 成功 → 清旧备份
            if backup_dir is not None and backup_dir.exists():
                try:
                    shutil.rmtree(backup_dir)
                except OSError as exc:
                    self.logger.warning(
                        f"清旧备份失败(可手动 rm) {backup_dir}: {exc}"
                    )

            self.logger.info(
                f"✓ 脚本同步完成 {script_slug} sha={remote_sha[:12]}"
            )

        except Exception:
            # 清 tmp(只清没被 rename 走的情况)
            if tmp_dir.exists():
                with contextlib.suppress(OSError):
                    shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    # ----------------------------------------------------------
    # MVP-2 · pending_actions 处理 + inventory report
    # ----------------------------------------------------------
    def _handle_pending_actions(self, actions: dict[str, Any]) -> None:
        """处理主面板 push 来的待办指令:sync / delete。

        :param actions: ``{"sync": [...], "delete": [...]}``

        流程:
        1. 对每个 sync slug → 跑 ``_ensure_script_synced``;成功的进 acked_sync
        2. 对每个 delete slug → ``rm -rf scripts/<slug>/``;成功的进 acked_delete
        3. 调 ``POST /agent/inventory-report`` 带 acked + 本地最新 deployed
        """
        sync_slugs = [s for s in actions.get("sync") or [] if isinstance(s, str)]
        delete_slugs = [s for s in actions.get("delete") or [] if isinstance(s, str)]

        if not sync_slugs and not delete_slugs:
            return

        self.logger.info(
            f"⤓ 主面板推送指令: sync={sync_slugs} delete={delete_slugs}"
        )

        acked_sync: list[str] = []
        acked_delete: list[str] = []

        for slug in sync_slugs:
            try:
                self._ensure_script_synced(slug)
                acked_sync.append(slug)
            except Exception as exc:
                self.logger.error(f"推送同步失败 slug={slug}: {exc}")

        for slug in delete_slugs:
            target = self.config.scripts_dir / slug
            try:
                if target.is_dir():
                    shutil.rmtree(target)
                    self.logger.info(f"✗ 已删除脚本目录 {target}")
                else:
                    self.logger.info(f"删除请求 — 目录已不存在 {target}")
                acked_delete.append(slug)
            except OSError as exc:
                self.logger.error(f"删除脚本失败 slug={slug}: {exc}")

        # ack + 报告本地 inventory
        try:
            self._post_inventory_report(
                acked_sync=acked_sync,
                acked_delete=acked_delete,
            )
        except Exception as exc:
            self.logger.warning(
                f"inventory-report 失败(ack 未送达,下轮 poll 会重收): {exc}"
            )

    def _scan_local_deployed_scripts(self) -> dict[str, dict[str, Any]]:
        """扫 scripts_dir 列出所有部署的 slug + sha256 marker。

        :returns: ``{slug: {"sha256": "...", "deployed_at": "ISO"}}``
        """
        out: dict[str, dict[str, Any]] = {}
        if not self.config.scripts_dir.is_dir():
            return out
        for entry in self.config.scripts_dir.iterdir():
            if not entry.is_dir():
                continue
            # 跳过 tmp / backup 目录
            if entry.name.startswith(".tmp-") or entry.name.startswith(".backup-"):
                continue
            slug = entry.name
            marker = entry / BUNDLE_MARKER_FILE
            sha = ""
            if marker.is_file():
                with contextlib.suppress(OSError):
                    sha = marker.read_text(encoding="utf-8").strip()
            # main.py 的 mtime 当 deployed_at(若无 marker)
            main_py = entry / "main.py"
            if main_py.is_file():
                deployed_at = (
                    main_py.stat().st_mtime if not sha else marker.stat().st_mtime
                )
                from datetime import datetime as _dt
                iso = _dt.fromtimestamp(deployed_at, tz=UTC).isoformat()
                out[slug] = {"sha256": sha, "deployed_at": iso}
        return out

    def _post_inventory_report(
        self,
        *,
        acked_sync: list[str],
        acked_delete: list[str],
    ) -> None:
        """POST /api/v1/agent/inventory-report — 报告本地 + ack 已处理指令。"""
        deployed = self._scan_local_deployed_scripts()
        body = {
            "deployed_scripts": deployed,
            "acked_actions": {
                "sync": acked_sync,
                "delete": acked_delete,
            },
        }
        r = self.client.post(
            "/api/v1/agent/inventory-report",
            json=body,
            timeout=15,
        )
        r.raise_for_status()
        # 响应里 pending_actions_after 是 ack 后剩余的;我们这里不复杂处理,
        # 下次 poll 自然会拿到(同样的内容)。极小概率会重复处理,但 sync 是
        # 幂等的(sha256 一致 = no-op),delete 也是(rm 不存在 = no-op)。
        try:
            after = r.json().get("pending_actions_after") or {}
            self.logger.debug(
                f"inventory-report OK acked_sync={acked_sync} "
                f"acked_delete={acked_delete} "
                f"remaining={after}"
            )
        except Exception:
            pass


    # ----------------------------------------------------------
    # 本地过期日志、失败截图与残留临时目录自动清理
    # ----------------------------------------------------------
    def _cleanup_local_artifacts(self) -> dict[str, int]:
        """清理远程节点本地过期轮转日志、超期/超量失败截图与残留同步临时目录。"""
        now_ts = time.time()
        retention_days = max(1, int(getattr(self.config, "log_retention_days", 30) or 30))
        log_cutoff = now_ts - retention_days * 86400
        screenshot_cutoff = now_ts - CF_ERROR_RETENTION_DAYS * 86400
        tmp_cutoff = now_ts - STALE_TMP_DIR_AGE_SEC

        stats = {
            "logs_deleted": 0,
            "screenshots_deleted": 0,
            "tmp_dirs_deleted": 0,
        }

        # 1) 清理 log_dir 下超期归档日志（严格保护活跃 agent.log 与 error.log）
        log_dir = getattr(self.config, "log_dir", None)
        if log_dir and Path(log_dir).is_dir():
            for entry in list(Path(log_dir).iterdir()):
                if entry.name in {"agent.log", "error.log"} or not entry.is_file():
                    continue
                if not any(
                    fnmatch.fnmatch(entry.name, pat)
                    for pat in ("*.log.*", "*.gz", "*.zip", "*.old", "*.bak")
                ):
                    continue
                try:
                    if entry.stat().st_mtime < log_cutoff:
                        entry.unlink(missing_ok=True)
                        stats["logs_deleted"] += 1
                except OSError:
                    continue

        # 2) 清理 data_dir/instance-*/ 下超 14 天或单实例超出最近 15 张的 cf_error_* 截图
        if self.config.data_dir.is_dir():
            for inst_dir in list(self.config.data_dir.iterdir()):
                if not inst_dir.is_dir() or not inst_dir.name.startswith("instance-"):
                    continue
                remaining: list[tuple[float, Path]] = []
                for shot in list(inst_dir.glob("cf_error_*")):
                    if not shot.is_file():
                        continue
                    try:
                        mtime = shot.stat().st_mtime
                    except OSError:
                        continue
                    if mtime < screenshot_cutoff:
                        try:
                            shot.unlink(missing_ok=True)
                            stats["screenshots_deleted"] += 1
                        except OSError:
                            pass
                    else:
                        remaining.append((mtime, shot))
                remaining.sort(key=lambda pair: (pair[0], pair[1].name), reverse=True)
                for _, excess_shot in remaining[MAX_CF_ERROR_SCREENSHOTS:]:
                    try:
                        excess_shot.unlink(missing_ok=True)
                        stats["screenshots_deleted"] += 1
                    except OSError:
                        pass

        # 3) 清理 scripts_dir 下超 1 小时的 .tmp-* / .backup-* 同步残留目录
        if self.config.scripts_dir.is_dir():
            for entry in list(self.config.scripts_dir.iterdir()):
                if not entry.is_dir():
                    continue
                if not (entry.name.startswith(".tmp-") or entry.name.startswith(".backup-")):
                    continue
                try:
                    if entry.stat().st_mtime < tmp_cutoff:
                        shutil.rmtree(entry, ignore_errors=True)
                        stats["tmp_dirs_deleted"] += 1
                except OSError:
                    continue

        if any(stats.values()):
            self.logger.info(f"本地产物自动清理完成: {stats}")
        return stats
    # ----------------------------------------------------------
    # 执行 task
    # ----------------------------------------------------------
    def _execute(self, task: dict[str, Any]) -> None:
        run_id = int(task["run_id"])
        instance_id = int(task["instance_id"])
        script_slug = str(task["script_slug"])
        timeout_sec = int(task.get("timeout_sec") or TASK_TIMEOUT_FALLBACK_SEC)

        self.logger.info(
            f"▶ run {run_id} (instance {instance_id} / script {script_slug}) "
            f"timeout={timeout_sec}s"
        )

        # MVP-2 · 拉脚本(按需同步,sha256 比对一致则跳过)
        # 失败时不抛(只 log),让下面 main.py 检查兜底报错
        try:
            self._ensure_script_synced(script_slug)
        except Exception as exc:
            self.logger.error(
                f"脚本同步 raised(本次跳过同步,试用本地版本) "
                f"slug={script_slug}: {exc}"
            )

        # 检查脚本本地是否存在(同步失败 / 主面板没此脚本时的兜底)
        script_dir = self.config.scripts_dir / script_slug
        if not (script_dir / "main.py").is_file():
            msg = (
                f"脚本未部署到 agent 节点:{script_dir}/main.py 不存在。"
                "Pull 同步也失败 — 请到主面板 web 检查脚本是否已上传,"
                "或手动 scp 同步过来。"
            )
            self.logger.error(msg)
            self._post_result(
                run_id,
                {
                    "success": False,
                    "status": "error",
                    "exit_code": 127,
                    "duration_ms": 0,
                    "message": msg,
                    "data": {"error_class": "ScriptNotFound", "slug": script_slug},
                    "stdout": "",
                    "stderr": msg,
                },
            )
            return

        # data_dir(实例独立目录,持久化)
        instance_data_dir = (
            self.config.data_dir / f"instance-{instance_id}"
        )
        instance_data_dir.mkdir(parents=True, exist_ok=True)

        # 构造 sandbox_runner 的 stdin JSON
        stdin_payload = json.dumps(
            {
                "config": task.get("config") or {},
                "context": {
                    "run_id": run_id,
                    "instance_id": instance_id,
                    "instance_name": task.get("instance_name", ""),
                    "script_slug": script_slug,
                    "script_dir": str(script_dir.resolve()),
                    "data_dir": str(instance_data_dir.resolve()),
                    "timeout_sec": timeout_sec,
                    "trigger_type": task.get("trigger_type", "manual"),
                    "attempt": int(task.get("attempt", 1)),
                },
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )

        env = _script_env(task, self.config.timezone)

        # 启动子进程
        started_at = time.monotonic()
        try:
            proc = subprocess.Popen(
                [self.config.python_bin, "-u", str(self.config.sandbox_runner)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                cwd=str(script_dir),
                text=True,
                encoding="utf-8",
                errors="replace",
                **({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
                   if sys.platform == "win32" else {"start_new_session": True}),
            )
        except (FileNotFoundError, PermissionError) as exc:
            msg = f"启动 sandbox_runner 失败: {type(exc).__name__}: {exc}"
            self.logger.error(msg)
            self._post_result(
                run_id,
                {
                    "success": False,
                    "status": "error",
                    "exit_code": 126,
                    "duration_ms": 0,
                    "message": msg,
                    "data": {"error_class": type(exc).__name__},
                    "stdout": "",
                    "stderr": msg,
                },
            )
            return

        # 喂 stdin,立即关
        try:
            proc.stdin.write(stdin_payload + "\n")
            proc.stdin.flush()
            proc.stdin.close()
        except (BrokenPipeError, OSError) as exc:
            self.logger.warning(f"stdin 写入失败(子进程可能立刻退): {exc}")

        # 开 2 个后台线程读 stdout / stderr,各自批量回传
        stdout_lines = _TailBuffer()
        stderr_lines = _TailBuffer()
        protocol_result: list[dict[str, Any]] = []
        stdout_seq = [0]
        stderr_seq = [0]
        stop_readers = threading.Event()

        def _drain(
            pipe,
            stream_name: str,
            collector: _TailBuffer,
            seq_ref: list[int],
        ) -> None:
            buffer: list[str] = []
            buffer_bytes = 0
            last_flush = time.monotonic()
            # readline(size) also bounds a script that never prints a newline.
            for line in iter(lambda: pipe.readline(65536), ""):
                line_rstripped = line.rstrip("\r\n")
                collector.append(line)
                if stream_name == "stdout":
                    result = _parse_result_marker([line_rstripped])
                    if result is not None:
                        protocol_result[:] = [result]
                buffer.append(line_rstripped)
                buffer_bytes += len(line.encode("utf-8", errors="replace"))
                now = time.monotonic()
                if (
                    len(buffer) >= STDOUT_BATCH_MAX_LINES
                    or buffer_bytes >= 65536
                    or (now - last_flush) * 1000 >= STDOUT_FLUSH_INTERVAL_MS
                ):
                    self._post_stdout(
                        run_id, stream_name, buffer, seq_ref[0]
                    )
                    seq_ref[0] += 1
                    buffer.clear()
                    buffer_bytes = 0
                    last_flush = now
            # 收尾 flush
            if buffer:
                self._post_stdout(
                    run_id, stream_name, buffer, seq_ref[0]
                )
                seq_ref[0] += 1
            stop_readers.set()

        t_out = threading.Thread(
            target=_drain,
            args=(proc.stdout, "stdout", stdout_lines, stdout_seq),
            name=f"reader-stdout-{run_id}",
            daemon=True,
        )
        t_err = threading.Thread(
            target=_drain,
            args=(proc.stderr, "stderr", stderr_lines, stderr_seq),
            name=f"reader-stderr-{run_id}",
            daemon=True,
        )
        t_out.start()
        t_err.start()

        timed_out = False
        cancelled = False
        next_control = 0.0
        while proc.poll() is None:
            now = time.monotonic()
            if _stop_event.is_set():
                cancelled = True
            elif now >= next_control:
                next_control = now + CONTROL_INTERVAL_SEC
                cancelled = self._cancel_requested(run_id)
            timed_out = now - started_at >= timeout_sec
            if cancelled or timed_out:
                _terminate_process_tree(proc)
                break
            time.sleep(0.1)
        exit_code = proc.returncode if proc.returncode is not None else -1

        # 等 reader 线程收尾
        t_out.join(timeout=3)
        t_err.join(timeout=3)
        if t_out.is_alive() or t_err.is_alive():
            _terminate_process_tree(proc)
            t_out.join(timeout=3)
            t_err.join(timeout=3)

        duration_ms = int((time.monotonic() - started_at) * 1000)

        # 解析 stdout 找 __RUN_RESULT__
        stdout_full = stdout_lines.text()
        stderr_full = stderr_lines.text()
        result_payload = protocol_result[-1] if protocol_result else None

        # 决定终态
        if cancelled:
            status_str = "cancelled"
            success = False
            message = "执行进程已响应取消请求并终止"
            data = {}
        elif timed_out:
            status_str = "timeout"
            success = False
            message = f"超时 {timeout_sec}s,子进程被强杀"
            data = {
                "stage": "timeout",
                "error_class": "TimeoutExpired",
                "timeout_sec": timeout_sec,
                "suggestion": f"脚本执行超过 {timeout_sec}s 被强制终止，请检查目标站点网络延迟或调大实例超时时间",
            }
        elif result_payload is not None:
            success = bool(result_payload.get("success", False))
            status_str = "success" if success else "failure"
            message = str(result_payload.get("message", ""))[:512]
            data = result_payload.get("data") or {}
        elif exit_code != 0:
            success = False
            status_str = "error"
            message, data = _diagnose_subprocess_crash(exit_code, stderr_full)
        else:
            # exit=0 但没 RUN_RESULT 也算异常
            success = False
            status_str = "error"
            message = "子进程 exit=0 但未输出 __RUN_RESULT__"
            data = {
                "stage": "runtime_exception",
                "error_class": "NoResultMarker",
                "exit_code": 0,
                "suggestion": "子进程退出码为 0 但未输出协议结果帧，请确认脚本未直接调用 os._exit(0)",
            }
        # truncate stdout/stderr(主面板限 256 KiB,我们这里也截一下避免大 payload)
        stdout_truncated = stdout_lines.truncated
        stderr_truncated = stderr_lines.truncated
        if len(stdout_full.encode("utf-8")) > MAX_STREAM_BYTES:
            stdout_full = stdout_full.encode("utf-8")[-MAX_STREAM_BYTES:].decode(
                "utf-8", errors="replace"
            )
            stdout_truncated = True
        if len(stderr_full.encode("utf-8")) > MAX_STREAM_BYTES:
            stderr_full = stderr_full.encode("utf-8")[-MAX_STREAM_BYTES:].decode(
                "utf-8", errors="replace"
            )
            stderr_truncated = True

        if status_str not in ("success", "cancelled"):
            self.logger.error(
                f"◀ run {run_id} 失败 instance={instance_id} script={script_slug} "
                f"status={status_str} exit={exit_code} duration={duration_ms}ms msg={message!r}"
            )
        else:
            self.logger.info(
                f"◀ run {run_id} 结束 status={status_str} exit={exit_code} "
                f"duration={duration_ms}ms msg={message[:80]!r}"
            )

        self._post_result(
            run_id,
            {
                "success": success,
                "status": status_str,
                "exit_code": exit_code,
                "duration_ms": duration_ms,
                "message": message,
                "data": data,
                "stdout": stdout_full,
                "stderr": stderr_full,
                "stdout_truncated": stdout_truncated,
                "stderr_truncated": stderr_truncated,
            },
        )

    # ----------------------------------------------------------
    # API POST helpers
    # ----------------------------------------------------------
    def _cancel_requested(self, run_id: int) -> bool:
        try:
            response = self.client.get(f"/api/v1/agent/runs/{run_id}/control", timeout=3)
            # Old control planes do not expose this endpoint. They remain
            # usable during backend-first rolling upgrades (404 => no signal).
            return response.status_code == 200 and response.json().get("cancel_requested") is True
        except (httpx.HTTPError, ValueError):
            return False

    def _post_stdout(
        self, run_id: int, stream: str, lines: list[str], seq: int
    ) -> None:
        try:
            self.client.post(
                f"/api/v1/agent/runs/{run_id}/stdout",
                json={"stream": stream, "lines": list(lines), "seq": seq},
                timeout=3,
            )
        except Exception as exc:
            self.logger.debug(
                f"post_stdout 失败(忽略,终态会带完整 stdout): {exc}"
            )

    def _post_result(self, run_id: int, payload: dict[str, Any]) -> None:
        """Persist before sending; a lost HTTP acknowledgement is safe to replay."""
        payload = dict(payload)
        payload["message"] = str(payload.get("message", ""))[:512]
        data = payload.get("data") or {}
        try:
            if not isinstance(data, dict) or len(json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")) > 16384:
                data = {"_truncated": True}
        except (ValueError, TypeError):
            data = {"_unserializable": True}
        payload["data"] = data
        path = self._outbox / f"{int(run_id)}.json"
        temporary = None
        try:
            self._outbox.mkdir(parents=True, exist_ok=True, mode=0o700)
            os.chmod(self._outbox, 0o700)
            raw = json.dumps({"run_id": run_id, "payload": payload}, ensure_ascii=False).encode("utf-8")
            with tempfile.NamedTemporaryFile(dir=self._outbox, prefix=".pending-", delete=False) as f:
                temporary = Path(f.name)
                os.chmod(temporary, 0o600)
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, path)
            if os.name != "nt":
                fd = os.open(self._outbox, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
        except OSError:
            # Do not silently accept more tasks if a receipt cannot be saved.
            _stop_event.set()
            self.logger.exception("无法持久化结果 run=%s，停止领取新任务", run_id)
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        self._flush_outbox()

    def _flush_outbox(self) -> bool:
        if not self._outbox.exists():
            return True
        for path in sorted(self._outbox.glob("*.json")):
            try:
                if path.stat().st_size > 2 * 1024 * 1024:
                    raise ValueError("receipt exceeds limit")
                record = json.loads(path.read_text(encoding="utf-8"))
                run_id = int(record["run_id"])
                if path.stem != str(run_id):
                    raise ValueError("receipt identity mismatch")
                response = self.client.post(f"/api/v1/agent/runs/{run_id}/result",
                                            json=record["payload"], timeout=30)
                if response.status_code == 204:
                    path.unlink()
                elif response.status_code in {404, 409, 422}:
                    # Keep rejected evidence for operator recovery, never rerun
                    # the script or post it against a different run ID.
                    path.replace(path.with_suffix(".rejected"))
                    self.logger.error("结果被拒绝 run=%s HTTP=%s；已保留 .rejected 文件",
                                      run_id, response.status_code)
                else:
                    self.logger.warning("结果待重传 run=%s HTTP=%s", run_id, response.status_code)
                    return False
            except (ValueError, KeyError, TypeError):
                path.replace(path.with_suffix(".rejected"))
                self.logger.error("损坏的结果文件已隔离: %s", path.name)
            except (httpx.HTTPError, OSError) as exc:
                self.logger.warning("结果队列待重传: %s", type(exc).__name__)
                return False
        return True


# ============================================================
# helpers
# ============================================================
def _which(cmd: str) -> str | None:
    """简易 shutil.which 替代(避免 import shutil)。"""
    for p in os.environ.get("PATH", "").split(os.pathsep):
        full = Path(p) / cmd
        if full.is_file() and os.access(full, os.X_OK):
            return str(full)
    return None


def _collect_node_metadata() -> dict[str, Any]:
    """收集节点基本信息上报。"""
    meta: dict[str, Any] = {
        "agent_version": AGENT_VERSION,
        "python_version": sys.version.split()[0],
        "platform": sys.platform,
        "monitoring": _monitor_collection_info(),
    }
    try:
        import platform

        meta["os"] = platform.platform()
        meta["hostname"] = platform.node()
    except Exception:
        pass
    return meta


def _monitor_collection_info() -> dict[str, Any]:
    """Versioned, optional metadata keeps older heartbeat APIs compatible."""
    supported = sys.platform.startswith("linux")
    container = os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")
    return {
        "schema_version": 1,
        "metrics_supported": supported,
        "sample_interval_sec": HEARTBEAT_INTERVAL_SEC,
        "collection_scope": "unsupported" if not supported else "mixed" if container else "host",
        "collection_scope_detail": (
            "此平台不支持 /proc 资源采集" if not supported else
            "容器混合口径：CPU/内存为宿主 /proc；进程/连接/流量为当前命名空间；磁盘仅根挂载点" if container else
            "当前主机口径：磁盘仅根挂载点，网络为过滤回环及容器/隧道接口后的累计量"
        ),
        "collection_error": "partial_collection" if _metric_collection_failed else None,
    }


def _parse_result_marker(stdout_lines: list[str]) -> dict[str, Any] | None:
    """从 stdout 倒序找 ``__RUN_RESULT__{...}`` 行,返回解析后的 dict。"""
    for line in reversed(stdout_lines):
        if line.startswith(RESULT_MARKER):
            try:
                return json.loads(line[len(RESULT_MARKER):])
            except json.JSONDecodeError:
                return None
    return None


# ============================================================
# 资源指标采集(v1.2.0+,支撑主面板 /monitor 页)
# ============================================================
# ⚠️ 这份逻辑与后端 ``app/services/host_metrics.py`` 是**刻意的近似重复**。
# agent 必须能单文件分发、不 import backend 任何模块,所以无法共用。
# 改采集口径时**务必两边同步改**,否则面板上本地节点与远程节点的
# 数字含义会悄悄分叉,横向比较就失真了。
#
# 只依赖 stdlib(读 /proc + os 系统调用)—— 不引入 psutil:
# 装它要编译扩展,最小化 VPS 常缺 gcc/python3-dev 直接装不上,
# 而 agent 的硬约束是 httpx + PyYAML 之外零依赖。
#
# 非 Linux(读不到 /proc)时各字段为 None,**不抛异常** ——
# 指标缺失绝不能影响心跳,否则会把节点搞成"离线"。

# /proc/net/dev 里要跳过的接口:回环 + 容器/隧道虚拟网卡,
# 否则容器流量会被重复计一遍
_SKIP_IFACE_RE = re.compile(
    r"^(lo|veth|docker|br-|virbr|tun|tap|kube|cni|flannel)"
)

# CPU 占用率靠两次 /proc/stat 差值,需要跨调用保留基线:
# (total_jiffies, idle_jiffies)
_cpu_baseline: tuple[int, int] | None = None
_metric_collection_failed = False


def _metric_cpu_percent() -> float | None:
    """/proc/stat 差值法。**首次调用返回 None**(没有基线算不出占用率)。"""
    global _cpu_baseline
    try:
        with open("/proc/stat", encoding="ascii") as fh:
            first = fh.readline()
    except OSError:
        return None
    if not first.startswith("cpu "):
        return None
    try:
        vals = [int(v) for v in first.split()[1:]]
    except ValueError:
        return None
    if len(vals) < 5:
        return None

    idle = vals[3] + vals[4]  # idle + iowait
    # guest and guest_nice are already counted in user and nice.
    total = sum(vals[:8])
    prev = _cpu_baseline
    _cpu_baseline = (total, idle)
    if prev is None:
        return None

    d_total = total - prev[0]
    d_idle = idle - prev[1]
    if d_total <= 0:
        return None
    pct = (1.0 - d_idle / d_total) * 100.0
    return round(max(0.0, min(100.0, pct)), 2)


def _metric_meminfo() -> dict[str, int | None]:
    """MemTotal / MemAvailable / Swap*,单位换成 byte。

    已用内存按 ``MemTotal - MemAvailable`` 算而不是减 MemFree ——
    Linux 会把空闲内存拿去做 page cache,MemFree 看着永远很低,
    用它会一直误报"内存快满了"。
    """
    out: dict[str, int | None] = {
        "mem_used": None,
        "mem_total": None,
        "swap_used": None,
        "swap_total": None,
    }
    try:
        with open("/proc/meminfo", encoding="ascii") as fh:
            raw = fh.read()
    except OSError:
        return out

    fields: dict[str, int] = {}
    for line in raw.splitlines():
        key, _, rest = line.partition(":")
        piece = rest.strip().split(" ")[0]
        try:
            fields[key] = int(piece) * 1024  # /proc/meminfo 单位是 kB
        except ValueError:
            continue

    mem_total = fields.get("MemTotal")
    mem_avail = fields.get("MemAvailable")
    swap_total = fields.get("SwapTotal")
    swap_free = fields.get("SwapFree")
    out["mem_total"] = mem_total
    if mem_total is not None and mem_avail is not None:
        out["mem_used"] = mem_total - mem_avail
    out["swap_total"] = swap_total
    if swap_total is not None and swap_free is not None:
        out["swap_used"] = swap_total - swap_free
    return out


def _metric_disk() -> tuple[int | None, int | None]:
    """根分区 ``(used, total)``,单位 byte。"""
    try:
        st = os.statvfs("/")
    except (OSError, AttributeError):
        return None, None
    # f_frsize 才是真实块大小(f_bsize 是"首选 IO 块大小")
    frsize = st.f_frsize or st.f_bsize
    total = st.f_blocks * frsize
    # 已用按 available 算:f_bfree 含 root 保留块,普通进程拿不到,
    # 按 free 算会让已用量虚高
    used = (st.f_blocks - st.f_bavail) * frsize
    return used, total


def _metric_net_counters() -> tuple[int | None, int | None]:
    """网卡累计 ``(rx_bytes, tx_bytes)``。速率由主面板查询侧做差得出。"""
    try:
        with open("/proc/net/dev", encoding="ascii") as fh:
            lines = fh.readlines()
    except OSError:
        return None, None

    rx = tx = 0
    found = False
    for line in lines[2:]:  # 前两行表头
        name, _, rest = line.partition(":")
        iface = name.strip()
        if not iface or _SKIP_IFACE_RE.match(iface):
            continue
        cols = rest.split()
        if len(cols) < 9:
            continue
        try:
            received, transmitted = int(cols[0]), int(cols[8])
        except ValueError:
            continue
        if received < 0 or transmitted < 0:
            continue
        rx += received
        tx += transmitted
        found = True
    return (rx, tx) if found else (None, None)


def _metric_tcp_count() -> int | None:
    """/proc/net/tcp + tcp6 的连接条数(减表头)。"""
    total = 0
    found = False
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="ascii") as fh:
                total += max(0, sum(1 for _ in fh) - 1)
            found = True
        except OSError:
            continue
    return total if found else None


def _collect_node_metrics() -> dict[str, Any]:
    """Collect independently: one failed collector cannot suppress other fields."""
    global _metric_collection_failed
    _metric_collection_failed = False
    metrics: dict[str, Any] = {}

    def read(collector: Any, fallback: Any = None) -> Any:
        global _metric_collection_failed
        try:
            return collector()
        except Exception:
            _metric_collection_failed = True
            return fallback

    metrics["cpu_percent"] = read(_metric_cpu_percent)
    metrics.update(read(_metric_meminfo, {}))
    metrics["disk_used"], metrics["disk_total"] = read(_metric_disk, (None, None))
    metrics["net_rx_bytes"], metrics["net_tx_bytes"] = read(_metric_net_counters, (None, None))

    def loadavg() -> tuple[float, float, float]:
        return tuple(round(value, 2) for value in os.getloadavg())

    def uptime() -> float:
        with open("/proc/uptime", encoding="ascii") as fh:
            return round(float(fh.read().split()[0]), 1)

    if sys.platform.startswith("linux"):
        metrics["load1"], metrics["load5"], metrics["load15"] = read(loadavg, (None, None, None))
        metrics["uptime_sec"] = read(uptime)
        metrics["process_count"] = read(lambda: sum(name.isdigit() for name in os.listdir("/proc")))
    metrics["tcp_count"] = read(_metric_tcp_count)
    # httpx rejects NaN/Infinity before the request leaves the agent. Keep such
    # optional telemetry from becoming an apparent missed heartbeat.
    clean = {
        key: value for key, value in metrics.items()
        if isinstance(value, (int, float)) and not isinstance(value, bool)
        and 0 <= value <= 2**63 - 1 and math.isfinite(value)
    }
    if not clean and sys.platform.startswith("linux"):
        _metric_collection_failed = True
    return clean


# ============================================================
# main
# ============================================================
def main() -> int:
    parser = argparse.ArgumentParser(
        prog="signin-agent",
        description=f"签到管家远程节点 agent(v{AGENT_VERSION},Pull + Long Polling)",
    )
    parser.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help=f"配置文件路径(默认 {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument("--master", help="覆盖 master_url")
    parser.add_argument("--token", help="覆盖 node_token")
    parser.add_argument("--scripts-dir", help="覆盖 scripts_dir")
    parser.add_argument("--python", help="覆盖 python_bin")
    parser.add_argument("--log-dir", help="覆盖日志落盘目录(默认 /var/log/signin-agent)")
    parser.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="覆盖 log_level",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"signin-agent {AGENT_VERSION}",
    )
    args = parser.parse_args()

    # 加载配置(允许 --master + --token 不靠文件)
    if Path(args.config).is_file():
        try:
            config = AgentConfig.load(args.config)
        except (FileNotFoundError, ValueError, yaml.YAMLError) as exc:
            sys.stderr.write(f"❌ 配置加载失败: {exc}\n")
            return 1
    else:
        # 全命令行模式
        if not (args.master and args.token):
            sys.stderr.write(
                f"❌ 配置文件不存在({args.config}),"
                f"且未提供 --master / --token\n"
            )
            return 1
        config = AgentConfig(
            master_url=args.master.rstrip("/"),
            node_token=args.token,
            scripts_dir=Path(args.scripts_dir or "/opt/signin-agent/scripts"),
            python_bin=args.python or "/usr/bin/python3",
            log_dir=Path(args.log_dir or "/var/log/signin-agent"),
        )
    config.merge_args(args)

    # 日志初始化（stderr + agent.log + 独立 error.log）
    configure_agent_logging(config)

    # 信号处理
    signal.signal(signal.SIGTERM, _on_signal)
    signal.signal(signal.SIGINT, _on_signal)

    agent = Agent(config)
    return agent.run()


if __name__ == "__main__":
    sys.exit(main())
