# SIGNAL 主站 / 演示站发布与 Agent 滚动升级

## 结论与授权

- 用户在本地验收后明确批准「现在部署到现有主站和演示站」，并说明当前任务空闲。
- **截至 2026-09-10 00:57（Asia/Shanghai），主站、演示站及两个启用中的远程 Agent 已更新完成。** 双站存活 / 就绪、前端资源一致性、数据库与指标采集已验证。
- 没有运行真实签到、重试、通知测试或脚本同步 / 删除操作；既有调度恢复正常运行。禁用的旧节点没有升级或启用。
- 用户已随后完成登录，正式监控 / 节点 / 系统就绪页面已复核；下一次时间缓存 +8h 的补修也已测试并发布，见 [UTC 缓存修复](2026-09-10-调度时间UTC缓存修复.md)。没有修改账号密码。
- 本次仍保留原有工作区 WIP，没有 Git 提交或推送。发布的是完整已测试工作区的受限发布包，不是旧 Git HEAD。

## 线上目标与版本

| 项目 | 已发布状态 |
|---|---|
| 主站 | `https://jb.aijiaxia.cc` |
| 演示站 | `https://test.179.253.254.111.sslip.io` |
| 运行主机 | `179.253.254.111` / LAX |
| 数据库 revision | 两库均 `0007_node_alerts` |
| 前端入口 | `index-HiVtK5P-.js` |
| 前端主样式 | `index-IfiO81iB.css` |
| 主 / 演示后端 | 首次发布 `signal-20260910`；登录后 UTC 补修为 `signin-panel-backend:signal-20260910-utc`，同时更新 `latest` 标签 |
| LAX Agent，节点 2 | `lax-as3-pocket`，**1.3.0** |
| UK Agent，节点 4 | `uk-9950x-android` / `45.146.4.161`，**1.3.0** |
| 旧节点 3 | `vps-jm-186`，保持禁用及原 **1.1.1**，未操作 |

## 发布包与依赖

- 本地发布包：`E:\签到脚本多合一\.tmp\signal-release-20260910\signal-release-20260910.tar.gz`
- 包大小：1,662,656 bytes；205 个 payload 文件及 2 个清单文件。
- SHA256：`643a150963e0e6523cd2d730e0c09def538774d4581fb11106dc427e9cfb0d5b`
- 内容仅为后端源码 / 迁移 / 必需构建描述、最终前端 dist、Agent 程序 / 安装脚本、Agent 下载发布脚本。
- 不含 `.env`、数据库、日志、主密钥、实际业务 scripts 或独立脚本货架；没有把新安装模板覆盖到生产。
- 生产与本地 `pyproject.toml`、Dockerfile、sandbox_runner 的 SHA256 相同。由于当前没有 uv.lock，使用既有生产镜像作为固定运行时，仅替换应用源码和迁移，避免本次发版重新解析 / 升级依赖。
- 旧运行时镜像 ID：`sha256:752d4888556a3982636329c7a5b065f219b6ef2150b9411c313ae4c098e11c18`。
- 新镜像构建输出：`sha256:b2513bc9aee7bcc440468ec7a99061266b4ac94061c86b324b6277f99e0d59dc`。
- 运行依赖检查：FastAPI 0.141.1、Pydantic 2.13.4、SQLAlchemy 2.0.52、APScheduler 3.11.3；新 API schema 在无网络、未启动调度的容器里通过构造验证。

## 实际执行顺序

1. **只读预检**：主 / 演示库均为 `0005_node_metrics`；没有 pending / running run；启用节点的待同步 / 删除队列为空；没有 15 分钟内到期的实例任务。实际最早实例计划仍为北京时间 09:00。
2. **备份**：在线 SQLite backup + integrity_check；停止后端后再生成 stopped-state 一致性快照；保留配置、主密钥、旧后端源码、旧前端入口、Agent 程序 / 配置及回滚镜像。
3. **升级演练**：把两份数据库快照分别挂入隔离容器，执行 `0005 → 0006 → 0007`，确认完整性、历史数据数量和「不生成旧失败重试意图」。此时生产仍在原版本运行。
4. **后端切换**：仅停止空闲的主 / 演示后端；分别显式执行 Alembic；保存新源码及 `/ready` 健康探针；使用新镜像重建两个后端。两个内部 `/ready` 成功后再继续。
5. **Caddy 与前端**：在原双站配置中增量加入 `/ready`，先通过真实 Caddy 容器校验，再原位写回同一文件并 reload。新 hash 资源先落地，最后替换挂载目录内的 `index.html`。没有交换 dist 目录、删除旧资源或重启 Caddy 容器。
6. **Agent 下载**：组合 signin_agent.py / sandbox_runner.py / install.sh，必要的 shell 行尾按 LF 处理；通过既有 publish-agent-dl.sh 更新规范副本与 dist，并验证双站下载真实文件及字节一致。
7. **Agent 滚动更新**：LAX 先升级，确认两个正常心跳与真实采样后，再升级 UK。每台只原子替换主 Python 文件并 restart 既有 service；没有执行 install.sh、改 unit、改配置、改 DNS 或升级依赖。UK 实际使用 Python 3.14.4，预编译及原依赖导入通过。

## 验证证据

### 双站公网

独立使用正常 TLS 校验的 curl.exe 进行公开 GET，未关闭证书验证：

- `/ready` 均 **200**：`status=ready`，`database=true`、`scheduler=true`。
- `/health` 均 **200**：`status=ok`。
- 首页、新 JS、新 CSS、登录 JPEG 均 **200**，与最终本地 dist 字节一致。
- JS SHA256：`8c39c24324c89135797ec508fed8ee760f50d8f270c6bfae370b134ff080002b`。
- CSS SHA256：`74890323fbefd023f8ed5f5ac0840b39e2cbd9ac090a47bbf289a950409f1c76`。
- JPEG 为 image/jpeg，153,694 bytes；不是 HTML fallback。
- 旧 `index-DNY5Lw60.js` 仍为 **200 真 JS**，未删除回滚资源。
- 三个 `agent-dl` 文件均为 **200 真源文件**、字节一致，主程序明确为 1.3.0。
- 两后端均 healthy；Caddy 保持运行三周的原容器，通过 reload 生效。
- 新后端自启动以来，主 / 演示日志的 ERROR / CRITICAL / Traceback 标记均为 **0**。

### 数据与配置保留

| 数据 | 主站发布前 / 后 | 演示站发布前 / 后 |
|---|---:|---:|
| 用户 | 1 / 1 | 1 / 1 |
| 脚本 | 5 / 5 | 5 / 5 |
| 实例 | 5 / 5 | 4 / 4 |
| 历史 run | 168 / 168 | 101 / 101 |
| 节点 | 4 / 4 | 1 / 1 |

- 两库 `integrity_check=ok`，revision 为 `0007_node_alerts`。
- 最终 active run 为 0；历史 retry_at / retry_attempt 均仍为 NULL，没有重放历史失败。
- 原用户密码 hash、角色和启用状态未变；原实例启用、节点、cron、超时和重试设置未变；原 settings 值未变。
- `.env`、两份 Fernet 主密钥、24 个业务脚本源文件的 SHA256 与发布前相同。
- LAX / UK Agent 配置及 sandbox_runner 保持 SHA256 一致，UK service unit 比较一致。
- 验收时告警与投递表均为 0，没有因发版主动制造告警或发送测试通知。

### 真实 Linux Agent 采集

两个启用中的远程节点均确认：

- `version=1.3.0`，连续心跳和连续两份指标时间推进。
- `metadata.monitoring.schema_version=1`、`metrics_supported=true`、`sample_interval_sec=30`。
- `collection_scope=host`，`collection_error=null`。
- 第二帧 CPU 为实际值，内存与磁盘总量非零。
- 核验时 LAX 样本年龄约 3 秒、UK 约 24 秒，均在 120 秒新鲜度阈值内。

没有调用会领取任务的 `/api/v1/agent/poll` 做探活，也没有触发真实业务执行或通知测试。

## 验收边界

1. 用户随后已完成正式登录，监控 / 节点 / 系统就绪页面可正常读取真实数据。本机旧凭据尝试曾返回 401；用发布前数据库快照与旧镜像离线校验同样不匹配，证明旧凭据在本次发布前已过期。没有改密码、重置账号或反复尝试登录。登录后发现的时间缓存问题单独记录并处理。
2. production 默认关闭公开 OpenAPI，因此两站 `/openapi.json` 的 404 是预期行为；没有为验收放开 docs。新路由已在容器内部 schema 与本地回归验证，生产管理员 HTTP 读接口可在用户登录后继续核对。
3. 真实签到与真实通知供应商投递没有主动测试；不把就绪检查或真实采样说成业务签到已验通。
4. 本机 urllib 自动走 Windows 代理时曾遇证书过期错误；服务器 curl、Windows curl.exe / Schannel、httpx 和浏览器正常验证 TLS。没有修改代理或关闭 TLS 校验，不将此客户端路径差异记为线上证书故障。

## 回滚与可追溯位置

LAX 的 root-only 发布目录：

`/opt/signin-panel/releases/signal-20260910`

其中包含：
- 原始发布包、逐文件清单及校验日志；
- `backups/` 在线快照、配置 / 密钥和旧源码；
- `backups/stopped/` 停止后端后的最终一致性快照；
- `backups/frontend/dist/index.html` 旧前端入口；
- `baseline.json`、配置 / 脚本指纹、`final-database-verification.json`。

旧镜像标签：`signin-panel-backend:rollback-signal-20260910`。

UK 的旧 Agent 和配置备份：

`/opt/signin-agent/releases/signal-20260910`

回滚注意：先确认无业务运行，再按需要恢复旧 Agent、旧前端入口和旧镜像。旧后端不接受新 Agent 的 metrics 字段，应先退 Agent。不要直接覆盖已经产生新业务写入的数据库；迁移均为增量，但若需要降级，应使用具备 0006 / 0007 的代码执行并另行验收。没有实际执行回滚。
