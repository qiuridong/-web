---
name: JM 出口切换至 Nosla 德国新 IP、SSH 加固与 v1.8.0/表单清空修复上线
description: 德国出口机 169.40.117.155 排查爆破并改为仅密钥登录(含 PPK3)；美东节点 jm-proxy 切至新 IP；升级 jmcomic v1.8.0 根治 Chrome 158 弹窗拦截杀进程并增加代理预检/崩溃识别；修复面板无法清空可选字段 Bug 并原地发布前端；run 526 58.4s 一次签到成功
date: 2026-11-29
type: change
---

# 2026-11-29 · JM 出口切换至 Nosla 德国新 IP、SSH 加固与 v1.8.0/表单清空修复上线

> 父索引：[../README.md](../README.md)；前置：[2026-10-03 JM 出口切换到德国 Hysteria2](2026-10-03-JM出口切换到德国Hysteria2.md)、[2026-10-22 安全排查](2026-10-22-服务器漏洞排查与证书信任库缓解.md)。
> 本文时间统一为北京时间（UTC+8）；服务器日志核验标注 UTC。

## 结论与范围

1. **德国机（`169.40.117.155`，`aijiaxia2026DG`）即原 `188.95.70.58` 迁移换 IP**：主机 Ed25519 指纹一致（`SHA256:mUb57Li83tcY91GfsiaR01BkIfO0Lbwet0KEFPLb+IQ`），原有 `sing-box` Hysteria2（`53778/udp`）与认证密码哈希（`2dfc2ed1adfa32dc`）完全一致。
2. **SSH 爆破排查与加固完成**：存在高频持续密码爆破但**未被攻破**；已部署专用 Ed25519 密钥（同时导出 PuTTY PPK3 存至本机 `J:\密钥\nosla德国\`）并关闭密码登录，实测 OpenSSH、PuTTY `plink`（PPK3）免密登录通过，原密码登录被服务端拒绝。
3. **JM 代理链路已切换**：JM 实例 3（`jm-主用`）绑定在美东节点 `node_id=5`（`us` / `108.165.122.185` / `s40061.dartnode.com`），原 `/etc/jm-proxy/client.json` 仍指旧 IP `188.95.70.58` 导致超时回退。已切换为 `169.40.117.155:53778`，出口核验 `169.40.117.155`（`loc=DE`，`colo=FRA`）。
4. **修复两项核心 Bug 并完成端到端验收**：
   - 升级 `jmcomic` 至 **`v1.8.0`**（同步主面板 + 货架 seed，美东节点自动同步 `main.py` SHA-256 `8cbd48509cf71a6d`）：启动加 `chromium_arg="--disable-popup-blocking"`、站内导航全改同标签 `driver.default_get()`、新增 5 秒代理预检与 Chrome 错误页识别、驱动死亡快止为 `JmBrowserCrashed`、区分源站 5xx 与 CF 封锁、主代理过盾后不再回退直连烧分。
   - 修复面板「编辑模式清空可选字段（如 `proxy`）无法清空」Bug：前端 [DynamicForm.tsx](../../frontend/src/components/common/DynamicForm.tsx) 对原先有值的无约束可选 `string`/`multiline` 清空后显式提交 `""`（兼容当前线上后端，已原地发布至 `index-BKVWjXU8.js`）；后端 [fields.py](../../backend/app/plugins/fields.py) 同步补齐非 secret 字段显式传 `None` 删除 key（待后续后端发版生效）。
   - **最终端到端实测 `run 526`**：美东节点走新德国代理 `169.40.117.155` **58.39 秒一次签到成功**（代理预检 OK → 0 点击过 CF → 登录 → 3 秒同标签进 `/user/` 拿到 `data-dailyid=74` → 签到 → 5 秒重载确认「今日已簽到」，`status=success`, `exit=0`）。

## 1. 德国机 SSH 爆破审计与密钥加固

### 审计事实（2026-11-29 10:52 CST / 02:52 UTC）

- **爆破规模**：
  - `/var/log/btmp`（2026-11-01 起）：**363,548 次**失败登录（139 MB）；上月 `/var/log/btmp.1` 为 169 MB。
  - `/var/log/auth.log`（当日 UTC 00:00–02:52）：**716 次**爆破尝试，高频攻击源包括 `202.165.25.8`、`176.53.159.198`、`154.125.228.145`、`176.53.159.197`、`54.38.109.115` 等；昨日 `/var/log/auth.log.1` 达 27.6 MB。
  - 原因：`/etc/ssh/sshd_config.d/50-cloud-init.conf` 内为 `PasswordAuthentication yes`，按 OpenSSH first-match-wins 覆盖了 `60-cloudimg-settings.conf` 中的 `no`。
- **入侵排查（结论：干净，未被攻破）**：
  - 全量 `auth.log*` 中 `Accepted` 仅 4 条，全部来自 `179.253.254.111`；`last -a` 自 2026-04-27 建机起全部成功登录 IP 仅 `179.253.254.111`、`113.84.209.10`、`154.9.238.251`。
  - 无异常 shell 用户（仅 `root`）、无异常 crontab、无异常监听/常驻进程（仅 `sing-box`、`argo`、`nginx`、`komari-agent` 及系统服务）；原有 `/root/.ssh/authorized_keys` 仅含 `aitrader-de-188.95.70.58`（已完整保留）。

### 实施与验证

- 本机生成 Ed25519 密钥对并在本地转为 PuTTY PPK3（私钥未离开本机），存放在 `J:\密钥\nosla德国\`：
  - `nosla-de-155-ed25519`（OpenSSH 私钥，副本已放入 `~/.ssh/` 并收紧 ACL）
  - `nosla-de-155-ed25519.pub`（指纹 `SHA256:KZ1RTu211rvw00Oe+7z2v8X6Sba88s5xdvpwRaRGDz0`）
  - `nosla-de-155-ed25519.ppk`（PuTTY PPK v3，`Encryption: none`）
- 本机 `~/.ssh/known_hosts` 固定 `169.40.117.155` 主机密钥，`~/.ssh/config` 新增别名 `Host nosla-de-155`。
- 德国机新增 `/etc/ssh/sshd_config.d/00-key-only.conf`（`0600`）：`PasswordAuthentication no`、`KbdInteractiveAuthentication no`、`PubkeyAuthentication yes`、`PermitRootLogin prohibit-password`；同步修改 `50-cloud-init.conf` 为 `no`（旧文件备份至 `/root/50-cloud-init.conf.bak-20261129`）。
- 验收：`sshd -t` 通过、`sshd -T` 生效、`systemctl reload ssh` 后：
  - OpenSSH 密钥登录与 `ssh nosla-de-155` 成功；
  - PuTTY `plink.exe -i nosla-de-155-ed25519.ppk` 登录成功；
  - 密码登录被拒（`BadAuthenticationType`, allowed types: `['publickey']`）。

## 2. JM 代理切换（美东节点 `108.165.122.185`）

```text
JM 实例 3（美东 9950X 节点 node:us 108.165.122.185 + Agent 1.3.0）
  → socks5://127.0.0.1:41080
  → jm-proxy.service（独立 sing-box Hysteria2 客户端）
  → Nosla 德国 169.40.117.155:53778（UDP）
  → 18comic.vip
```

- 先在临时端口 `127.0.0.1:41081` 验证出口 `169.40.117.155`（`loc=DE`、`colo=FRA`、`warp=off`），随后清理临时文件。
- 备份原配置至 `/root/backups/jm-proxy-20261129/client.json.before`（`0600`），原子替换 `/etc/jm-proxy/client.json`（`server` 改 `169.40.117.155`，`tag` 改 `jm-de-nosla`，权限 `0600`；原密码、端口 `53778`、SNI `www.bing.com`、`insecure=true` 及监听 `127.0.0.1:41080` 不变）。
- 校验与服务状态：`sing-box check` 通过，`jm-proxy.service` 为 `active/running`、`enabled`、`NRestarts=0`、`ss` 仅监听 `127.0.0.1:41080`，重启后日志 0 报错。
- 实例 3 数据库加密配置、后端容器镜像、Agent 及 LAX 上已停用的旧 `jm-proxy.service` 均未改动；同步更新仓库脱敏示例 [deploy/jm-proxy.client.example.json](../../deploy/jm-proxy.client.example.json)。

## 3. 已实施的脚本与面板 Bug 修复及端到端验收

### 3.1 `jmcomic v1.8.0`（根治 Chrome 158 弹窗杀进程 + 误诊）

原 `v1.7.4` 在美东节点（`Chrome 158.0.8127.88` + `ChromeDriver 158.0.8127.88` + `SeleniumBase 4.59.1`）上暴露出 4 处缺陷：
1. `uc_open_with_reconnect()` 内部用 `window.open` + `driver.close()`，从真实网页第二次调用时弹窗被拦（`handles=1`），`driver.close()` 关掉唯一标签页杀死 Chrome，63s/64s 后报 `Connection refused`（`run 521` / `run 525` 的直连清关与新代理跳 `/user/` 全栽在这里）。
2. 驱动报 `Connection refused` 后被吞成空页，继续空转点击 Turnstile 并误报 `JmCloudflareBlocked`。
3. 代理超时渲染的 185KB `chrome-error://chromewebdata/` 页面被误判成 `✓ CF 通过`。
4. 源站 502/503/504 模板含 `cf-error-details` 易误判封锁；主代理已过 CF 后的后续异常仍盲目回退直连消耗备用 IP 信任分。

升级方案与部署：
- 修改 `scripts/jmcomic/main.py` 与 `manifest.yaml`（同步逐字节一致至 `脚本货架/backend/seed/scripts/jmcomic/`），本地 `test_jmcomic.py` + `test_fields_clear.py` 40/40 通过，平台回归 52/52 通过。
- 备份旧脚本至 LAX `/opt/signin-panel/backups/jmcomic-before-1.8.0-20261129/`，上传 LF 规范文件并执行 `scan_all` 刷新为 `1.8.0`。
- 端到端触发 `run 526`（`node:us`），agent 自动同步新包（`main.py` SHA-256 `8cbd48509cf71a6de033cf27acacaa735b1399b5b48a15b36bbdf4e9a271c6fa`，`manifest.yaml` `f8566c0a5a59ffcefedeb85141c2dbbcaf21635bcfc143a512f964d3b283289f`）：
  - `11:31:12` 代理预检通过（`socks5://127.0.0.1:41080 → 18comic.vip:443`）
  - `11:31:35` 0 点击通过 CF（`cf_clearance=存在`，`page_len=551761`）
  - `11:31:49 → 11:31:52` 同标签页导航 `/user/` 3 秒拿到 `data-dailyid=74`
  - `11:32:01 → 11:32:10` 点击签到并同标签页重载确认「今日已簽到」，总耗时 **58.39 秒**，`status=success`。

### 3.2 面板清空可选字段 Bug 修复与前端上线

- 根因：`DynamicForm.tsx` 提交时对空串可选字段 `continue` 丢弃 key，后端 `merge_secrets` 以 `old_config` 为基底导致 `proxy` 等已填过的可选字段永远清不掉。
- 修复：前端 `DynamicForm.tsx` 在 `mode === 'edit'` 且原先填过值的无约束可选 `string`/`multiline` 清空时显式提交 `""`（`InstanceFormSheet.tsx` 同步加 `key` 防旧表单值残留），新增 `DynamicForm.test.tsx`；后端 `fields.py` 同步支持非 secret 字段显式 `None` 删除 key（新增 `test_fields_clear.py`）。
- 本地前端验收：`vitest` 18 文件 150 passed、`tsc -b --noEmit`、`eslint --max-warnings 0`、`vite build` 全通过。
- LAX 原地替换部署：旧 `index.html` 备份至 `/opt/signin-panel/backups/frontend-before-20261129/dist-index.html`，上传 51 个新 chunk（保留旧资源可秒回滚），校验全部引用后原子替换 `index.html`，公网核验 `index-BKVWjXU8.js` `HTTP 200`、`/ready` 正常。

## 回退

- 美东节点 `108.165.122.185` 恢复变更前 `jm-proxy` 配置：

```bash
cp -a /root/backups/jm-proxy-20261129/client.json.before /etc/jm-proxy/client.json
systemctl restart jm-proxy.service
```

- LAX 面板回滚前端静态入口或 `jmcomic` 脚本：

```bash
cp -a /opt/signin-panel/backups/frontend-before-20261129/dist-index.html /opt/signin-panel/frontend/dist/index.html
cp -a /opt/signin-panel/backups/jmcomic-before-1.8.0-20261129/jmcomic/* /opt/signin-panel/scripts/jmcomic/
```

- 德国机 `169.40.117.155` 若需回退 SSH 配置（不建议）：

```bash
rm -f /etc/ssh/sshd_config.d/00-key-only.conf
cp -a /root/50-cloud-init.conf.bak-20261129 /etc/ssh/sshd_config.d/50-cloud-init.conf
systemctl reload ssh
```
