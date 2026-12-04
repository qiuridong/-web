---
name: JM 出口切换到德国 Hysteria2
description: LAX 保留 Chrome 与 41080 SOCKS5 入口，英国 SSH 隧道替换为 DE-xTom Hysteria2；出口与匿名首页预检通过，真实签到待下次调度
date: 2026-10-03
type: change
---

# 2026-10-03 · JM 出口切换到德国 Hysteria2

> 父索引：[../README.md](../README.md)；前置：[英国出口切换记录](2026-08-23-JM出口切换到英国9950x.md)、[Aurora 上线记录](2026-10-03-Aurora与安全修复上线.md)。
> 本文时间统一为北京时间（UTC+8）；服务器日志默认时区不同，核验时使用 UTC。

## 结论与范围

用户要求重新读取更新后的项目，并将 JMComic 每日签到原英国出口改为其提供的 DE-xTom Hysteria2 节点。
已重新核实 Aurora 前端、后端插件/调度/安全约定、当前分支与 JM 代理链路。
**2026-10-03 15:48:42 起，生产 `jm-proxy.service` 已切换并运行。**

```text
JM 实例 3（LAX 宿主 Chrome + Agent 1.3.0）
  → socks5://127.0.0.1:41080
  → 独立 sing-box Hysteria2 客户端
  → DE-xTom 188.95.70.58:53778（UDP）
  → JM 站点
```

实测公网出口 `188.95.70.58`，Cloudflare trace 地区 `DE`。
一次匿名首页预检通过，真实登录/签到未触发；数据库中 JM 历史任务数前后均为 61。
原计划下一次执行为 **2026-10-04 01:00 北京时间**（库内 `2026-10-03 17:00:00 UTC`），最终签到结果待该次任务验收。

## 变更前事实

- 本地 `feat/script-hub` HEAD 为 `4a3301a`，比 origin 超前 11 个提交；原有未跟踪文件为 `frontend/public/images/` 和 `frontend/swatch_ctx.txt`。
- 生产 LAX 为 `179.253.254.111`；原 `jm-proxy.service` 为 `disabled / inactive`，`41080` 无监听，配置仍为到 `45.146.4.161` 的 SSH 动态转发。
- JM 实例 3 启用、绑定节点 2（`LAX.AS3.Pro.Pocket`），配置中的代理仍是 `socks5://127.0.0.1:41080`。
- 切换前无 JM pending/running 任务。动漫共和国在英国节点积压的 12 个 pending 任务不属于本次范围。
- 前端根据 manifest 动态渲染 `proxy` 字段；平台下发的实例 `config.proxy` 直接传给 Chrome。`JM_PROXY` 仅属于独立 CLI 入口，本次不需要改环境变量、前端或实例配置。

## 已实施

| 项目 | 实际路径 / 行为 |
|---|---|
| 服务 | `/etc/systemd/system/jm-proxy.service`，保留旧服务名，改为独立 sing-box 客户端，已启用开机启动 |
| 运行时 | `/usr/local/libexec/jm-proxy/sing-box`，从本机既有 `/etc/s-box/sing-box` 复制的独立 1.13.19 二进制；原 sing-box 服务和配置未改 |
| 私密配置 | `/etc/jm-proxy/client.json`，root 所有、权限 `0600`，父目录 `0700` |
| 参数 | `server=188.95.70.58`、`server_port=53778`、`server_name=www.bing.com`、`insecure=true`，认证值使用用户提供的值 |
| 入站 | 仅监听 `127.0.0.1:41080`，不开放公网 SOCKS |
| 出站 | 唯一 `hysteria2` 出站，`route.final` 指向它 |
| 服务权限 | `DynamicUser` + `LoadCredential`，启动参数只引用凭据文件路径；不以 root 运行客户端 |
| 维护文件 | 仓库新增 [服务单元](../../deploy/jm-proxy.service) 和 [脱敏配置示例](../../deploy/jm-proxy.client.example.json)，真实密码和完整 URI 不入库 |

参数映射依据 [Hysteria2 URI 规范](https://v2.hysteria.network/docs/developers/URI-Scheme/) 与 [sing-box Hysteria2 出站配置](https://sing-box.sagernet.org/configuration/outbound/hysteria2/)。`insecure=true` 按用户 URI 原值保留。

运行时 SHA-256：`7e9dcd7239c49478a576d79f272751e5ed1c2aba7cc08ab1b2bd69c00c904ba1`。
最终 unit SHA-256：`191e01b4ae9f31fea083e876a0783a62962e7993d0902bf820daa16c81cd2bdb`。
部署后本地 unit 与生产文件按 LF 内容比对一致。

先在临时 `127.0.0.1:41081` 完成连通与出口验证，再启用正式服务。
正式服务首次启动发现 sing-box 订阅路由变化需要 `AF_NETLINK`；已补入 `RestrictAddressFamilies` 后重新校验启动，当前 `active/running`、`enabled`、`NRestarts=0`。
临时预检服务已停止，临时配置已删除，`41081` 已无监听。

## 验证证据

| 检查 | 结果 |
|---|---|
| `sing-box check -c /etc/jm-proxy/client.json` | 通过 |
| `systemd-analyze verify …/jm-proxy.service` | 通过 |
| 正式 systemd 服务 | `active / running`、`enabled`，动态用户 `jm-proxy`，启动后无再次重启 |
| `ss -lntp 'sport = :41080'` | 仅 `127.0.0.1:41080` |
| `curl --socks5-hostname 127.0.0.1:41080 https://api.ipify.org` | `188.95.70.58` |
| 同代理访问 Cloudflare trace | `ip=188.95.70.58`、`loc=DE`、`warp=off` |
| 线上脚本匿名浏览器预检 | 一次调用 `_open_browser_pass_cf`，23.414 秒完成，无需点击 CF 挑战；首页长度 549947 字符 |
| 页面判定与表单 | `cf_challenge=false`、`error_page=false`；用户名框、密码框、登录按钮各 1 个 |
| 实例配置保护 | `config_blob` SHA-256 前后一致，代理、账号配置、节点、cron、启用状态均未修改 |
| 业务动作边界 | 未调用 `run`、登录或签到函数；JM runs 数前后均为 61，预检无面板执行记录/通知 |
| 面板和 Agent | `/ready` 返回 `database=true, scheduler=true`；`signin-agent.service` 保持 active |
| 本地检查 | `git diff --check` 通过；`python tools/check_secrets.py` 报 0 项 |

JM 源码、manifest、前端、后端和 Agent 没有改动。本次验证针对实际代理链路和运行权限，没有重跑与变更无关的前后端单元测试。

## 备份与回退

服务器备份目录：`/opt/signin-panel/backups/jm-proxy-20261003-hy2/`（root，`0700`）。
包含旧 unit `jm-proxy.service.before`、变更前服务状态、实例配置哈希与 runs 数、运行时哈希、新 unit、匿名预检脚本和结果 JSON。
账号配置没有更改，无需数据库回退。

恢复变更前状态（当时旧代理为 disabled/inactive）：

```bash
systemctl disable --now jm-proxy.service
cp /opt/signin-panel/backups/jm-proxy-20261003-hy2/jm-proxy.service.before /etc/systemd/system/jm-proxy.service
systemctl daemon-reload
```

该回退只恢复旧配置与停用状态；英国节点仍不可达，不能恢复可用出口。
配置示例中的密码是占位符，迁移机器时必须私下写入真实值并维持权限，不能将示例直接用于生产启动。

## 后续与边界

- 下次定时任务会使用新出口；匿名首页通过只证明浏览器与 CF 链路正常，不等于真实账号签到成功。
- 新出口仍是单点；故障时先查 `jm-proxy`、监听、出口，再查业务代码。避免连续手动重试消耗 CF 信任。
- 脚本原有“代理失败后 LAX 直连回退”逻辑及 5xx 误判风险未改。
- 英国节点离线对动漫共和国的影响仍在，不能因本次 JM 恢复而关闭该问题。
- Agent 1.4.0 等此前待发布工作仍未部署；本次未新增定时监控、未提交或推送 Git。
