"""全栈模块解耦与分层单向依赖契约测试（Architecture Fitness Functions）。

守护目标：
1. 后端模块静态导入图无跨层循环（尤其消除 ``main ↔ deps ↔ scheduler ↔ tasks`` 循环）。
2. 后端禁止跨模块导入私有下划线符号（``from app.xxx import _private``）或直接掏取 ``._cache``。
3. API 路由层 ``scripts.py`` / ``notifications.py`` 不越权编写 ORM 查询或操纵通知连接池内部缓存。
4. 双端 ``sandbox_runner.py`` 保持完全同步，且严禁导入 ``app.*`` 宿主包。
5. 前端底层 ``src/lib/`` 与 ``src/types/`` 严禁反向依赖 ``api/``、``components/``、``features/``、``pages/``。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND_APP = ROOT / "backend" / "app"
FRONTEND_SRC = ROOT / "frontend" / "src"


def _collect_runtime_imports(py_path: Path) -> tuple[set[str], list[tuple[int, str, str]]]:
    """解析单个 Python 模块的非 TYPE_CHECKING 导入，返回 (依赖模块集合, 跨模块私有导入列表)。"""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    deps: set[str] = set()
    private_imports: list[tuple[int, str, str]] = []

    def _walk(nodes: list[ast.stmt], *, in_type_checking: bool = False) -> None:
        for node in nodes:
            if isinstance(node, ast.If):
                is_tc = (
                    isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING"
                ) or (
                    isinstance(node.test, ast.Attribute) and node.test.attr == "TYPE_CHECKING"
                )
                _walk(node.body, in_type_checking=in_type_checking or is_tc)
                _walk(node.orelse, in_type_checking=in_type_checking)
                continue
            if in_type_checking:
                continue
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app"):
                deps.add(node.module)
                for alias in node.names:
                    if alias.name.startswith("_") and not alias.name.startswith("__"):
                        private_imports.append((node.lineno, node.module, alias.name))
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                _walk(node.body, in_type_checking=False)
            elif isinstance(node, (ast.Try, ast.With, ast.AsyncWith, ast.For, ast.AsyncFor, ast.While)):
                for attr in ("body", "orelse", "finalbody"):
                    sub = getattr(node, attr, None)
                    if isinstance(sub, list):
                        _walk(sub, in_type_checking=False)
                for handler in getattr(node, "handlers", []):
                    _walk(handler.body, in_type_checking=False)

    _walk(tree.body)
    return deps, private_imports


def test_backend_no_cross_module_private_imports_or_cache_peeking() -> None:
    """禁止跨模块导入 ``_private`` 函数，也禁止外部模块直接读写 ``pool._cache``。"""
    private_imports: list[str] = []
    cache_peeks: list[str] = []

    for py in sorted(BACKEND_APP.rglob("*.py")):
        rel = py.relative_to(ROOT).as_posix()
        _, privs = _collect_runtime_imports(py)
        for lineno, target_mod, sym in privs:
            private_imports.append(f"{rel}:{lineno} imports {target_mod}.{sym}")

        tree = ast.parse(py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "_cache"
                and isinstance(node.value, ast.Name)
                and node.value.id not in {"self", "cls"}
            ):
                cache_peeks.append(f"{rel}:{node.lineno} accesses {node.value.id}._cache")

    assert not private_imports, f"发现跨模块私有符号导入: {private_imports}"
    assert not cache_peeks, f"发现跨对象直接访问私有 _cache: {cache_peeks}"


def test_backend_layered_direction_no_upward_deps_to_main_or_http_deps() -> None:
    """底层与后台模块（scheduler/tasks/runner/services/notifications）不得反向导入 app.main 或 app.deps。"""
    violations: list[str] = []
    lower_prefixes = (
        "app.scheduler",
        "app.tasks",
        "app.runner",
        "app.services",
        "app.notifications",
        "app.plugins",
        "app.db",
        "app.core",
    )

    for py in sorted(BACKEND_APP.rglob("*.py")):
        mod = ".".join(py.relative_to(BACKEND_APP.parent).with_suffix("").parts)
        if mod.endswith(".__init__"):
            mod = mod[:-9]
        if mod == "app.deps":
            deps, _ = _collect_runtime_imports(py)
            if "app.main" in deps:
                violations.append("app.deps 反向依赖了 app.main")
            continue
        if not mod.startswith(lower_prefixes):
            continue
        deps, _ = _collect_runtime_imports(py)
        for forbidden in ("app.main", "app.deps", "app.api"):
            for d in deps:
                if d == forbidden or d.startswith(f"{forbidden}."):
                    violations.append(f"{mod} -> {d}")

    assert not violations, f"发现下层模块向上反向依赖违规: {violations}"


def test_scripts_and_notifications_routes_stay_thin_without_orm_or_pool_coupling() -> None:
    """路由层 scripts.py 与 notifications.py 保持薄控制器，不直接导入 ORM 模型或 apprise_client。"""
    scripts_deps, _ = _collect_runtime_imports(BACKEND_APP / "api" / "v1" / "scripts.py")
    notif_deps, _ = _collect_runtime_imports(BACKEND_APP / "api" / "v1" / "notifications.py")

    assert not any(d.startswith("app.db.models") for d in scripts_deps), (
        f"api/v1/scripts.py 不应直接导入 ORM 模型: {scripts_deps}"
    )
    assert "app.notifications.apprise_client" not in notif_deps, (
        "api/v1/notifications.py 不应绕过 service 直接访问 apprise_client"
    )


def test_sandbox_runner_dual_end_sync_and_app_isolation() -> None:
    """双端 sandbox_runner.py 必须保持一致，且零 app.* 宿主导入。"""
    backend_runner = (ROOT / "backend" / "sandbox_runner.py").read_text(encoding="utf-8")
    agent_runner = (ROOT / "agent" / "sandbox_runner.py").read_text(encoding="utf-8")
    assert backend_runner == agent_runner, "backend/sandbox_runner.py 与 agent/sandbox_runner.py 必须保持同步"

    tree = ast.parse(backend_runner)
    app_imports = [
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("app")
    ]
    assert not app_imports, f"sandbox_runner.py 严禁导入宿主 app.* 模块: {app_imports}"


def test_frontend_lib_and_types_have_zero_upward_dependencies() -> None:
    """前端底层 src/lib 与 src/types 不得反向依赖 api、components、features 或 pages。"""
    import_re = re.compile(r"""from\s+['"](@/[^'"]+|\.\.?/[^'"]+)['"]""")
    forbidden_top = {"api", "components", "features", "pages", "stores", "hooks"}
    violations: list[str] = []

    for sub in ("lib", "types"):
        folder = FRONTEND_SRC / sub
        if not folder.is_dir():
            continue
        for ts_file in sorted(folder.rglob("*")):
            if not ts_file.is_file() or ts_file.suffix not in {".ts", ".tsx"} or ".test." in ts_file.name:
                continue
            rel = ts_file.relative_to(FRONTEND_SRC).as_posix()
            text = ts_file.read_text(encoding="utf-8")
            for match in import_re.finditer(text):
                raw = match.group(1)
                if raw.startswith("@/"):
                    target = raw[2:]
                else:
                    resolved = (ts_file.parent / raw).resolve()
                    try:
                        target = resolved.relative_to(FRONTEND_SRC.resolve()).as_posix()
                    except ValueError:
                        continue
                top_dir = target.split("/")[0]
                if top_dir in forbidden_top:
                    violations.append(f"{rel} -> {target}")

    assert not violations, f"前端底层 lib/types 存在跨层反向依赖: {violations}"
