"""独立子进程脚本执行入口 — 由调度执行器与远程 Agent 通过 ``python -u sandbox_runner.py`` 启动。

架构与导入隔离说明
------------------
本模块独立放置在 ``backend/`` 根目录（以及远程节点的 ``/opt/signin-agent/``），不隶属于 ``app/`` 包树：
1. 启动子进程时无需透传 ``PYTHONPATH=backend/``，启动首步即通过 ``_isolate_sys_path()`` 从
   ``sys.path`` 中剥离宿主后端目录并卸载 ``app.*`` 模块，避免脚本误导入宿主内部模块或密钥组件。
2. 保留 Python 标准库与虚拟环境 ``site-packages``，使脚本可正常导入 ``httpx`` 等运行依赖。
3. 注意：本机制属于 Python 解释器导入路径隔离，并非操作系统级安全沙箱；同一 OS 用户权限下的文件仍可被访问，
   生产环境仅应运行经审查的可信脚本。

stdio 通信协议
--------------
**输入（stdin 首行 JSON）**：

    {"config": {...}, "context": {"run_id": 1, "instance_id": 1, "script_dir": "...", ...}}

**输出（stdout）**：

    [脚本普通标准输出行...]
    __RUN_RESULT__{"success": true, "message": "...", "data": {...}}

执行约定
--------
- 退出码：``success=True`` → ``0``；失败或未捕获异常 → ``1``。
- 普通标准输出 / 标准错误实时回传给宿主日志流（SSE 与历史记录落库）。
- 仅依赖 Python 标准库，确保主面板本地与远程轻量 Agent 节点零额外依赖复用同一份执行器。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace
from typing import Any

# ============================================================
# stdio 协议常量（独立内联，避免依赖宿主 app 包）
# ============================================================
RESULT_MARKER: str = "__RUN_RESULT__"
RESULT_DATA_MAX: int = 16384  # 16 KiB，与宿主执行器保持一致

_TIMEOUT_CLASS_NAMES: frozenset[str] = frozenset({
    "TimeoutError",
    "TimeoutException",
    "ReadTimeout",
    "ConnectTimeout",
    "WriteTimeout",
    "PoolTimeout",
})

_NETWORK_CLASS_NAMES: frozenset[str] = frozenset({
    "ConnectError",
    "NetworkError",
    "ProxyError",
    "RemoteProtocolError",
    "SSLError",
})


def format_result(
    *,
    success: bool,
    message: str = "",
    data: dict[str, Any] | None = None,
) -> str:
    """将 RunResult 字典序列化为单行协议帧（不含末尾换行符）。"""
    payload = {
        "success": bool(success),
        "message": str(message or "")[:512],
        "data": data if isinstance(data, dict) else {},
    }
    return RESULT_MARKER + json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    )


def unpack_input(line: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """解析 stdin 首行 JSON 为 ``(config, context)`` 二元组。

    :raises ValueError: 输入为空、非合法 JSON 对象或字段类型错误
    """
    if not line:
        raise ValueError("stdin 输入为空")
    data = json.loads(line)
    if not isinstance(data, dict):
        raise ValueError(f"stdin 顶层必须是 dict,实际 {type(data).__name__}")
    config = data.get("config") or {}
    context = data.get("context") or {}
    if not isinstance(config, dict):
        raise ValueError(f"config 必须是 dict,实际 {type(config).__name__}")
    if not isinstance(context, dict):
        raise ValueError(f"context 必须是 dict,实际 {type(context).__name__}")
    return config, context


# ============================================================
# 导入路径隔离 — 启动首步剥离宿主目录，仅保留标准库与虚拟环境依赖
# ============================================================
def _isolate_sys_path() -> None:
    """从 ``sys.path`` 中移除宿主后端根目录，阻断脚本直接导入 ``app.*``。

    隔离策略：
    1. 移除 ``sandbox_runner.py`` 所在的宿主目录（防止导出同级 ``app`` 包）。
    2. 保留虚拟环境 ``site-packages``（如 ``.venv/Lib/site-packages``）与标准库目录。
    3. 主动清理 ``sys.modules`` 中可能预加载的 ``app`` 及其子模块。
    """
    runner_parent = str(Path(__file__).resolve().parent)
    new_path: list[str] = []
    for p in sys.path:
        if not p:
            new_path.append(p)
            continue
        try:
            abs_p = str(Path(p).resolve())
        except (OSError, ValueError):
            new_path.append(p)
            continue
        if abs_p == runner_parent:
            continue
        new_path.append(p)
    sys.path[:] = new_path

    for mod_name in list(sys.modules.keys()):
        if mod_name == "app" or mod_name.startswith("app."):
            del sys.modules[mod_name]


# ============================================================
# 结构化异常定位与人类可读诊断
# ============================================================
def _format_rel_filename(filename: str, script_dir: Path | None) -> str:
    """将异常文件路径格式化为相对于脚本目录的简短 POSIX 路径。"""
    if not filename or filename.startswith("<"):
        return ""
    try:
        file_path = Path(filename).resolve()
    except (OSError, ValueError):
        return Path(filename).name
    if script_dir is not None:
        try:
            return file_path.relative_to(script_dir.resolve()).as_posix()
        except ValueError:
            pass
    return file_path.name


def _extract_exception_location(
    exc: BaseException, script_dir: Path | None = None
) -> str:
    """从异常对象或回溯栈中提取精确的脚本文件位置（如 ``main.py:12 in do_sign``）。"""
    if isinstance(exc, SyntaxError):
        rel_name = _format_rel_filename(exc.filename or "", script_dir) or "main.py"
        if exc.lineno:
            return f"{rel_name}:{exc.lineno}"
        return rel_name

    frames = traceback.extract_tb(exc.__traceback__)
    if not frames:
        return ""

    runner_path = Path(__file__).resolve()
    resolved_script_dir = script_dir.resolve() if script_dir is not None else None

    # 优先从栈尾向上查找位于当前脚本目录内的最深调用帧
    if resolved_script_dir is not None:
        for frame in reversed(frames):
            if not frame.filename or frame.filename.startswith("<"):
                continue
            try:
                frame_path = Path(frame.filename).resolve()
            except (OSError, ValueError):
                continue
            if frame_path == runner_path:
                continue
            try:
                rel = frame_path.relative_to(resolved_script_dir).as_posix()
            except ValueError:
                continue
            if frame.name and frame.name != "<module>":
                return f"{rel}:{frame.lineno} in {frame.name}"
            return f"{rel}:{frame.lineno}"

    # 兜底：取最后一个非冻结内部模块且非 sandbox_runner 自身的帧
    for frame in reversed(frames):
        if not frame.filename or frame.filename.startswith("<"):
            continue
        try:
            frame_path = Path(frame.filename).resolve()
            if frame_path == runner_path:
                continue
            short_name = frame_path.name
        except (OSError, ValueError):
            short_name = Path(frame.filename).name
        if frame.name and frame.name != "<module>":
            return f"{short_name}:{frame.lineno} in {frame.name}"
        return f"{short_name}:{frame.lineno}"

    return ""


def _diagnose_exception(
    exc: BaseException,
    *,
    phase: str,
    script_dir: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """对未捕获异常生成包含阶段、精确行号、异常详情与中文修复建议的诊断结果。

    返回 ``(message, data)``，其中 ``message`` 始终保留 ``<ExcClass>: <exc>`` 子串以保持契约兼容。
    """
    error_class = type(exc).__name__
    file_location = _extract_exception_location(exc, script_dir)
    tb_text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)).strip()
    traceback_tail = tb_text[-1500:] if tb_text else f"{error_class}: {exc}"

    if isinstance(exc, IndentationError):
        stage = "script_load"
        summary = "代码缩进错误"
        suggestion = "请检查报错行附近的空格与 Tab 缩进是否混用或层级不对齐"
    elif isinstance(exc, SyntaxError):
        stage = "script_load"
        summary = "代码语法错误"
        suggestion = "请根据报错行号检查括号、引号、冒号闭合及 Python 语法拼写"
    elif isinstance(exc, ModuleNotFoundError):
        missing_pkg = getattr(exc, "name", None) or ""
        stage = "dependency_install"
        summary = "缺少依赖"
        pkg_hint = f"（{missing_pkg}）" if missing_pkg else ""
        suggestion = f"请在 requirements.txt 中声明或安装缺失的 Python 包{pkg_hint}"
    elif isinstance(exc, ImportError):
        stage = "dependency_install" if phase != "script_load" else "script_load"
        summary = "模块导入失败"
        suggestion = "请检查 requirements.txt 中依赖版本兼容性，或核对脚本本地子模块路径"
    elif isinstance(exc, json.JSONDecodeError):
        stage = "parse_response"
        summary = "响应 JSON 解析失败"
        suggestion = "目标站点返回非 JSON 内容（可能触发 Cloudflare 拦截、维护页或接口改版），请检查站点连通性与凭证"
    elif isinstance(exc, KeyError):
        stage = "runtime_exception"
        summary = "缺少关键字段"
        suggestion = "访问的字典键不存在，请检查实例配置项是否完整或目标站点返回结构是否变更"
    elif isinstance(exc, TimeoutError) or error_class in _TIMEOUT_CLASS_NAMES:
        stage = "timeout"
        summary = "请求或操作超时"
        suggestion = "访问目标站点超时，请检查节点网络连通性、代理设置或适当调大实例超时时间"
    elif isinstance(exc, ConnectionError) or error_class in _NETWORK_CLASS_NAMES:
        stage = "runtime_exception"
        summary = "网络连接失败"
        suggestion = "无法连接目标站点，请检查站点域名是否变更、DNS 解析或代理配置"
    elif isinstance(exc, (FileNotFoundError, PermissionError)):
        stage = "script_load" if phase == "script_load" else "runtime_exception"
        summary = "文件或权限错误"
        suggestion = "请检查脚本目录文件是否齐全，以及运行数据目录的读写权限"
    else:
        stage = "script_load" if phase == "script_load" else "runtime_exception"
        summary = "脚本加载异常" if phase == "script_load" else "未捕获运行异常"
        suggestion = "请结合报错文件行号与堆栈尾部信息排查脚本逻辑或站点接口变动"

    prefix = "[脚本加载失败]" if phase == "script_load" else "[脚本运行异常]"
    loc_part = f" {file_location}" if file_location else ""
    raw_exc_str = f"{error_class}: {exc}"
    exc_str = raw_exc_str if len(raw_exc_str) <= 320 else f"{raw_exc_str[:320]}..."
    message = f"{prefix}{loc_part} {summary} {exc_str} —— {suggestion}"

    data: dict[str, Any] = {
        "stage": stage,
        "error_class": error_class,
        "suggestion": suggestion,
        "traceback_tail": traceback_tail,
    }
    if file_location:
        data["file_location"] = file_location

    return message, data


# ============================================================
# Logger / notify / context 构造
# ============================================================
def _build_logger(slug: str) -> logging.Logger:
    """构建子进程内的脚本日志器，直输 stderr 供宿主实时采集。"""
    logger = logging.getLogger(f"script.{slug}")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    h = logging.StreamHandler(stream=sys.stderr)
    h.setFormatter(
        logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(h)
    logger.propagate = False
    return logger


def _make_notify(slug: str, logger: logging.Logger):
    """构建 RunContext.notify 回调（当前输出至脚本日志流）。"""

    def notify(title: str, body: str = "", level: str = "info") -> None:
        logger.info(f"[notify {level}] {title}: {body}")

    return notify


def _load_main_module(script_dir: Path) -> Any:
    """从 ``script_dir/main.py`` 动态加载并返回脚本主模块。"""
    main_path = script_dir / "main.py"
    if not main_path.is_file():
        raise FileNotFoundError(f"脚本 main.py 不存在: {main_path}")

    script_dir_str = str(script_dir)
    if script_dir_str not in sys.path:
        sys.path.insert(0, script_dir_str)

    module_name = "_sandbox_script_main"
    spec = importlib.util.spec_from_file_location(module_name, main_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法构造模块加载 spec: {main_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def _build_context(
    raw: dict[str, Any], logger: logging.Logger, slug: str
) -> SimpleNamespace:
    """组装传入脚本 ``run(config, context)`` 的上下文对象。"""
    ctx = SimpleNamespace(
        run_id=int(raw.get("run_id") or 0),
        instance_id=int(raw.get("instance_id") or 0),
        instance_name=str(raw.get("instance_name") or ""),
        script_slug=str(raw.get("script_slug") or slug),
        script_dir=str(raw.get("script_dir") or ""),
        data_dir=str(raw.get("data_dir") or ""),
        timeout_sec=int(raw.get("timeout_sec") or 300),
        trigger_type=str(raw.get("trigger_type") or "manual"),
        attempt=int(raw.get("attempt") or 1),
        logger=logger,
        notify=_make_notify(slug, logger),
    )
    if ctx.data_dir:
        try:
            Path(ctx.data_dir).mkdir(parents=True, exist_ok=True)
        except OSError as exc:  # pragma: no cover
            logger.warning(f"data_dir 创建失败 {ctx.data_dir}: {exc}")
    return ctx


def _result_to_dict(result: Any) -> dict[str, Any]:
    """兼容多种脚本返回值形态（dict / 带 to_dict() 对象 / 属性对象）。"""
    if isinstance(result, dict):
        return {
            "success": bool(result.get("success", False)),
            "message": str(result.get("message", "") or ""),
            "data": result.get("data") if isinstance(result.get("data"), dict) else (result.get("data") or {}),
        }
    if hasattr(result, "to_dict") and callable(result.to_dict):
        d = result.to_dict()
        if isinstance(d, dict):
            return _result_to_dict(d)
    if hasattr(result, "success"):
        return {
            "success": bool(getattr(result, "success", False)),
            "message": str(getattr(result, "message", "") or ""),
            "data": getattr(result, "data", None) or {},
        }
    return {
        "success": False,
        "message": (
            f"脚本 run() 返回值无法识别:type={type(result).__name__}, "
            f"repr={result!r}"[:480]
        ),
        "data": {
            "stage": "runtime_exception",
            "error_class": "InvalidReturnType",
            "suggestion": "请确保脚本 run(config, context) 返回 RunResult 实例或包含 success/message/data 的字典",
        },
    }


def _emit_result(payload: dict[str, Any]) -> None:
    """将最终协议帧写到 stdout 末尾并立即刷新缓冲区。"""
    raw_data = payload.get("data")
    safe_data = raw_data if isinstance(raw_data, dict) else {"_raw": str(raw_data)}
    line = format_result(
        success=bool(payload.get("success", False)),
        message=str(payload.get("message", "")),
        data=safe_data,
    )
    print("", flush=True)
    print(line, flush=True)


def main() -> int:
    """子进程执行器主入口。返回进程退出码：0=成功，1=失败或异常。"""
    # ===== 0. 立即隔离导入路径，剥离宿主包 =====
    _isolate_sys_path()

    slug_fallback = os.environ.get("SCRIPT_SLUG", "unknown")

    # ===== 1. 读取并解析 stdin 载荷 =====
    raw_line = sys.stdin.readline()
    if not raw_line:
        logger = _build_logger(slug_fallback)
        logger.error("sandbox 未从 stdin 收到任何输入")
        _emit_result(
            {
                "success": False,
                "message": "sandbox 未从 stdin 收到任何输入",
                "data": {
                    "stage": "script_load",
                    "error_class": "EmptyStdinError",
                    "suggestion": "执行器未收到配置输入，请重试运行或检查宿主进程管道状态",
                },
            }
        )
        return 1

    try:
        config, ctx_raw = unpack_input(raw_line)
    except (ValueError, json.JSONDecodeError) as exc:
        logger = _build_logger(slug_fallback)
        logger.error(f"stdin JSON 解析失败: {exc}")
        traceback.print_exc(file=sys.stderr)
        _emit_result(
            {
                "success": False,
                "message": f"sandbox stdin 解析失败: {exc}",
                "data": {
                    "stage": "script_load",
                    "error_class": type(exc).__name__,
                    "suggestion": "执行器输入 JSON 格式损坏，请检查实例配置是否包含异常字符",
                },
            }
        )
        return 1

    slug = str(ctx_raw.get("script_slug") or slug_fallback)
    logger = _build_logger(slug)

    # ===== 平台统一交互契约：手动触发(manual)与试运行(test)强制跳过随机延迟 =====
    # 定时调度(scheduled)保留脚本配置的 random_delay_sec 以实现错峰防风控；
    # 用户主动点击立即运行或试运行时统一将 random_delay_sec 归零，确保即时反馈。
    trigger_type = str(ctx_raw.get("trigger_type") or "")
    if trigger_type in ("manual", "test") and isinstance(config, dict):
        original_delay = config.get("random_delay_sec")
        config = {**config, "random_delay_sec": 0}
        try:
            had_positive_delay = int(original_delay or 0) > 0
        except (TypeError, ValueError):
            had_positive_delay = False
        if had_positive_delay:
            logger.info(
                f"平台策略: trigger_type={trigger_type}，强制 random_delay_sec=0 "
                f"(原配置 {original_delay}s，即时运行跳过随机等待)"
            )

    # ===== 2. 切换工作目录到 script_dir 并加载 main.py =====
    script_dir_str = str(ctx_raw.get("script_dir") or "")
    if not script_dir_str:
        msg = "context.script_dir 为空,无法定位脚本"
        logger.error(msg)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": {
                    "stage": "script_load",
                    "error_class": "ScriptDirMissingError",
                    "suggestion": "脚本目录路径为空，请重新扫描脚本目录后重试",
                },
            }
        )
        return 1

    script_dir = Path(script_dir_str).resolve()
    if not script_dir.is_dir():
        msg = f"script_dir 不存在或不是目录: {script_dir}"
        logger.error(msg)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": {
                    "stage": "script_load",
                    "error_class": "FileNotFoundError",
                    "suggestion": "脚本目录在磁盘上不存在，请检查脚本是否已上传或同步到当前节点",
                },
            }
        )
        return 1

    try:
        os.chdir(script_dir)
    except OSError as exc:
        msg = f"切换工作目录失败 {script_dir}: {exc}"
        logger.error(msg)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": {
                    "stage": "script_load",
                    "error_class": type(exc).__name__,
                    "suggestion": "无法进入脚本工作目录，请检查目录访问权限",
                },
            }
        )
        return 1

    try:
        module = _load_main_module(script_dir)
    except Exception as exc:
        msg, diag_data = _diagnose_exception(exc, phase="script_load", script_dir=script_dir)
        logger.error(msg)
        traceback.print_exc(file=sys.stderr)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": diag_data,
            }
        )
        return 1

    run_func = getattr(module, "run", None)
    if not callable(run_func):
        msg = "脚本 main 模块未定义可调用的 run(config, context) 函数"
        logger.error(msg)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": {
                    "stage": "script_load",
                    "error_class": "EntryPointMissingError",
                    "file_location": "main.py",
                    "suggestion": "请在 main.py 中定义符合平台规范的 def run(config, context) 入口函数",
                },
            }
        )
        return 1

    # ===== 3. 构造执行上下文并调用 run(config, context) =====
    context = _build_context(ctx_raw, logger, slug)
    logger.info(
        f"sandbox 启动 slug={slug} instance_id={context.instance_id} "
        f"run_id={context.run_id} timeout={context.timeout_sec}s"
    )

    try:
        result = run_func(config, context)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        msg = f"脚本调用 SystemExit({exc.code})"
        logger.error(msg)
        diag_data = (
            {}
            if code == 0
            else {
                "stage": "runtime_exception",
                "error_class": "SystemExit",
                "suggestion": "脚本主动调用了 sys.exit() 退出，建议改为返回 RunResult(success=False, message=...)",
            }
        )
        _emit_result({"success": code == 0, "message": msg, "data": diag_data})
        return 0 if code == 0 else 1
    except KeyboardInterrupt:
        msg = "脚本被 KeyboardInterrupt 中断"
        logger.warning(msg)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": {
                    "stage": "runtime_exception",
                    "error_class": "KeyboardInterrupt",
                    "suggestion": "执行进程收到中断信号终止",
                },
            }
        )
        return 1
    except Exception as exc:
        msg, diag_data = _diagnose_exception(exc, phase="runtime", script_dir=script_dir)
        logger.error(msg)
        traceback.print_exc(file=sys.stderr)
        _emit_result(
            {
                "success": False,
                "message": msg,
                "data": diag_data,
            }
        )
        return 1

    # ===== 4. 输出最终 RunResult =====
    payload = _result_to_dict(result)
    _emit_result(payload)
    logger.info(
        f"sandbox 结束 success={payload['success']} msg={payload['message']!r}"
    )
    return 0 if payload["success"] else 1


if __name__ == "__main__":
    sys.exit(main())
