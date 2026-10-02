#!/usr/bin/env bash
# 发布 agent bootstrap 文件到 /agent-dl/(供 install.sh 与 agent 升级下载)
#
# 为什么需要这个脚本(2026-08-26)
# --------------------------------
# `/agent-dl/*` 不是后端路由,而是靠 caddy 的 `root * /srv` + `file_server` 直接
# 命中静态文件。所以文件必须落在 **frontend/dist/agent-dl/** 里(dist 才是被
# bind mount 成 /srv 的目录)。
#
# 但 dist 是构建产物,前端每次上线都会往里写;如果只把文件放 dist,
# 哪天有人整目录替换 dist 就把 agent-dl 冲掉了 —— 而且**冲掉后不会报错**,
# 只会让 `/agent-dl/xxx` 悄悄变成 SPA 的 index.html(2026-08-26 之前就是这个状态:
# install.sh 下载到一坨 HTML)。
#
# 所以约定:
#   - 规范副本放 /opt/signin-panel/agent-dl/(不受前端上线影响)
#   - 本脚本负责把它镜像进 dist/agent-dl/
#   - **每次改了 agent/signin_agent.py 或 agent/install.sh,先更新规范副本再跑本脚本**
#
# 用法:
#   ./publish-agent-dl.sh                    # 规范副本 → dist,并自检
#   ./publish-agent-dl.sh /path/to/newfiles  # 先从指定目录更新规范副本,再镜像
set -euo pipefail

CANON=/opt/signin-panel/agent-dl
DIST=/opt/signin-panel/frontend/dist/agent-dl
NEEDED=(signin_agent.py sandbox_runner.py install.sh)

if [[ $# -ge 1 ]]; then
  SRC="$1"
  echo "[1/3] 从 $SRC 更新规范副本 $CANON"
  mkdir -p "$CANON"
  for f in "${NEEDED[@]}"; do
    [[ -f "$SRC/$f" ]] || { echo "  ❌ $SRC/$f 不存在"; exit 1; }
    install -m 0644 "$SRC/$f" "$CANON/$f"
    echo "  ✓ $f"
  done
else
  echo "[1/3] 跳过(未指定源目录,直接用现有规范副本)"
fi

echo "[2/3] 镜像 $CANON → $DIST"
mkdir -p "$DIST"
for f in "${NEEDED[@]}"; do
  [[ -f "$CANON/$f" ]] || { echo "  ❌ 规范副本缺 $f"; exit 1; }
  install -m 0644 "$CANON/$f" "$DIST/$f"
done
echo "  ✓ 已镜像 ${#NEEDED[@]} 个文件"

echo "[3/3] 自检:公网必须拿到真文件而不是 SPA 兜底"
DOMAIN=$(grep -oE '^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}' /opt/signin-panel/Caddyfile 2>/dev/null | head -1 || true)
: "${DOMAIN:=}"
if [[ -z "$DOMAIN" ]]; then
  # Caddyfile 用 {$DOMAIN} 占位时从 .env 取
  DOMAIN=$(grep -oP '(?<=^DOMAIN=).*' /opt/signin-panel/.env 2>/dev/null | head -1 || true)
fi

if [[ -z "$DOMAIN" ]]; then
  echo "  ⚠️  没能自动判断域名,请手工验证:curl -sI https://<域名>/agent-dl/install.sh"
  exit 0
fi

FAIL=0
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
for f in "${NEEDED[@]}"; do
  # ⚠️ 必须下载到**文件**再比 md5,不能用 $(curl ...) 存进变量:
  # 命令替换会吃掉结尾换行,算出来的 md5 永远和本地不一样 ——
  # 那样自检就变成天天误报,比没有还糟。
  if ! curl -fsS "https://$DOMAIN/agent-dl/$f" -o "$TMP/$f" 2>/dev/null; then
    echo "  ❌ $f 取不到"; FAIL=1; continue
  fi
  # 与 install.sh 内同款守卫:像 HTML 就说明被 SPA 兜底吞了
  if head -c 200 "$TMP/$f" | grep -qiE '<html|<!doctype'; then
    echo "  ❌ $f 返回的是 HTML(被 SPA 兜底吞掉,agent-dl 未生效)"; FAIL=1; continue
  fi
  LOCAL_MD5=$(md5sum "$CANON/$f" | cut -d' ' -f1)
  REMOTE_MD5=$(md5sum "$TMP/$f" | cut -d' ' -f1)
  if [[ "$LOCAL_MD5" == "$REMOTE_MD5" ]]; then
    echo "  ✓ $f  md5 一致 (${LOCAL_MD5:0:12})"
  else
    echo "  ❌ $f md5 不一致(本地 ${LOCAL_MD5:0:12} / 线上 ${REMOTE_MD5:0:12})"
    FAIL=1
  fi
done

if [[ "$FAIL" -ne 0 ]]; then
  echo
  echo "❌ 自检未通过 —— /agent-dl/ 没有正常提供文件,新节点安装与 agent 升级都会失败"
  exit 1
fi
echo
echo "✅ agent-dl 发布完成"
grep -m1 'AGENT_VERSION' "$CANON/signin_agent.py" | sed 's/^/   当前发布的 agent 版本: /'
