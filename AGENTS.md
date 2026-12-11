# 项目规范：签到管家（签到脚本聚合管理面板）

## 概况
- 类型：软件工程（Web 控制台 + 分布式 Agent + 多站点签到脚本插件）｜质量档位：正式
- 目标：把零散的 Python 签到脚本统一到一个 Web 控制台，提供字段级加密配置、子进程沙箱隔离、多节点远程执行与接力、节点资源监控、结构化故障诊断、独立报错日志及定时自动清理。
- 完成标准：脚本在本地与远程 Agent 节点稳定运行，失败时明确给出故障阶段、位置与修复建议，报错写入独立 `error.log` 并具备默认开启的自动定时清理，前后端类型检查、单元测试与构建全绿，Git 主分支与生产环境保持实时同步且无滞后旧分支残留。

## 常用命令
- 后端单元测试：`cd backend && .venv/Scripts/python.exe -m pytest -o addopts="" -q`（Orca worktree 下若无本地 `.venv` 可使用 `E:/签到脚本多合一/backend/.venv/Scripts/python.exe`）
- 后端静态检查：`cd backend && .venv/Scripts/python.exe -m ruff check app tests sandbox_runner.py`
- 后端数据库迁移：`cd backend && .venv/Scripts/python.exe -m alembic upgrade head`
- 后端开发服务（必须单 worker）：`cd backend && .venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000 --workers 1`
- 前端全套检查：`cd frontend && pnpm test && pnpm typecheck && pnpm lint && pnpm build`
- 前端 OpenAPI 类型更新：`cd frontend && pnpm gen:api`（或离线运行 `backend/export_openapi.py`）
- 密钥安全扫描：`python tools/check_secrets.py`
- 脚本货架后端测试：`cd 脚本货架/backend && ../../backend/.venv/Scripts/python.exe -m pytest -q`

## 结构
- `backend/`：主面板 FastAPI 后端（`app/` 业务层、`alembic/` 迁移、`sandbox_runner.py` 独立隔离沙箱入口、`tests/` 单元测试）
- `frontend/`：主面板 Aurora 前端（React 18 + Vite 6 + TypeScript + Tailwind v4 + shadcn/Radix，`src/features/` 按域拆分面板）
- `agent/`：远程 Linux 节点单文件 Pull Agent（`signin_agent.py` + `sandbox_runner.py` + `install.sh`，上报主机资源指标与持久执行回执）
- `scripts/`：内置签到脚本插件（`coklw`、`ptfans`、`cyanbug`、`jmcomic`、`dmgongheguo`，每个 `<slug>/` 目录独立自包含）
- `脚本货架/`：附属公共脚本仓库子项目（`脚本货架/backend/seed/scripts/` 必须与根目录 `scripts/` 同步）
- `deploy/`：生产双实例 Compose、自动备份定时器与 `/agent-dl` 发布脚本
- `进度/`：当前状态索引（`进度/README.md`）、架构设计稿、ADR 决策与变更档案

## 选型
- 后端核心：Python 3.12 + FastAPI + SQLAlchemy 2 + Alembic + SQLite（WAL）+ APScheduler 3.11（同进程）
- 安全与通知：cryptography.Fernet 字段级加密 + bcrypt + Apprise 多渠道通知
- 前端核心：React 18 + Vite 6 + TanStack Query v5 + Zustand + Tailwind CSS v4 + CodeMirror 6 + xterm.js + Vitest
- 重反爬浏览器引擎：SeleniumBase Pure CDP（`sb_cdp`）+ UC 自动降级 + Xvfb（仅在远程 Linux 宿主机 Agent 节点运行）

## 约定
- **Git 最新版本同步与滞后清理铁律**：
  1. 开工或建 worktree 前必须先核实本地 `main`、`origin/main` 与生产服务器版本一致，始终基于最新代码工作；
  2. 每次线上变更或部署完成后，必须立即将代码回流提交并同步更新到 `main`（及 `origin/main`），严禁只在服务器热改不入 Git，也严禁长期停留在偏离 `main` 的分支单线演进；
  3. 已合并、已被取代或废弃的滞后分支与历史临时快照文件应及时删除，保持仓库分支干净唯一。
- **单进程调度强约束**：APScheduler 运行在应用进程内，Uvicorn 必须保持 `--workers 1`。
- **模块分层与单向解耦约束**：
  1. **后端单向依赖**：`api`（仅做 HTTP 参数解析与 Schema 转换）→ `services` / `scheduler` → `runner` / `notifications` / `plugins` → `db` / `schemas` / `core`；禁止 `api` 层绕过 `services` 直接编写 ORM 查询或操纵下层私有成员（如 `_cache`），禁止下层（`scheduler`、`tasks`、`runner`）反向导入 `api`、`deps` 或 `main`；跨模块协作一律通过公开无下划线接口，不得跨模块导入 `_private` 符号。
  2. **前端单向依赖**：`pages` → `features` → `components/{layout,common,ui}` → `api` / `stores` / `hooks` → `lib` / `types`；底层 `lib/` 与 `types/` 严禁反向引用 `api/`、`components/`、`features/` 或 `pages/`。
  3. **脚本插件物理隔离**：每个 `scripts/<slug>/` 必须完全独立自包含（可单独打包 `.zip` 上传脚本货架或分发至远程节点独立 venv 运行），严禁在多个签到脚本之间抽取宿主机公共包或跨脚本目录相对引用；`sandbox_runner.py` 与 `app.*` 物理隔离，仅通过 stdin/stdout JSON 协议通信。
- **沙箱隔离与自包含脚本**：子进程统一由 `sandbox_runner.py` 在独立进程组启动，剔除 `backend/` 路径禁止脚本 `import app.*`；每个 `scripts/<slug>/` 必须零外部相对依赖，修改后同步 `脚本货架/backend/seed/scripts/<slug>/`。
- **脚本包体积统一口径**：主面板、远程 Agent、前端与脚本货架统一限制整包 `5 MiB`、单文件 `2 MiB`、最多 `500` 条目。
- **结构化报错与双通道日志定时清理**：失败 `RunResult` 需在 `data` 携带 `stage`、`error_class`、`suggestion`（及异常时的 `file_location`）；所有失败/超时/异常必须记录到独立 `error.log`；默认开启 `runs_autoclean_enabled=True` 定时清理超期 `runs`、轮转日志归档、`.backups/`、`_dry_run_data/` 及过期失败截图。

## 质量与验证
- 日常：改后端或脚本跑对应 `pytest` 用例与 `ruff check`；改前端跑 `pnpm typecheck` 与对应 `vitest` 用例。
- 验收：上线前执行全量 `pytest`、前端 `vitest` + `tsc` + `vite build`，生产部署前先在线备份数据库与待替换目录。

## 边界
- 必须：保持 `data/encryption.key`、`.env` 在 `.gitignore` 中，绝不提交任何密钥、Token、真实账号密码或未脱敏私有 IP；生产发布保留服务器本机 `Caddyfile`，主站与演示站双 compose 一起迁移重建，前端 `dist` 采用原地替换 `assets` + `mv index.html`。
- 先问：修改生产数据库表结构、新增重型第三方依赖、连续手动重跑高风控站点（如 `jmcomic` 会消耗出口 IP 的 Cloudflare 信任分）。
- 禁止：在脚本 `run()` 内调 `sys.exit` 或手打 `__RUN_RESULT__`；在生产前端代码中回退展示假 Mock 数据；在 `frontend/` 根下生成字面量 `@/` 目录。
