#!/usr/bin/env bash
# signin-agent 一键安装脚本
#
# 真·一键(从主面板自举,无需先手动 scp 任何文件):
#   curl -fsSL https://jb.aijiaxia.cc/agent-dl/install.sh | sudo bash -s -- \
#     --master https://jb.aijiaxia.cc --token sa_xxxxx --node-slug vps-jm
#
# 或(已把 agent/ 目录 scp 到本机时,离线用本地文件):
#   sudo bash install.sh --master https://jb.aijiaxia.cc --token sa_xxxxx --node-slug vps-jm
#
# 自动:
#   - 装 Python 依赖(httpx + PyYAML)
#   - 建目录 /opt/signin-agent + /etc/signin-agent + /var/log/signin-agent + /var/lib/signin-agent
#   - 获取 signin_agent.py + sandbox_runner.py(本地有就用本地,否则从 $MASTER/agent-dl/ 下载)
#   - 写 /etc/signin-agent/config.yaml(chmod 600)
#   - 写 /etc/systemd/system/signin-agent.service
#   - systemctl enable --now signin-agent
#   - 验证 + 显示状态

set -euo pipefail

# ============================================================
# 默认
# ============================================================
INSTALL_DIR=/opt/signin-agent
CONFIG_DIR=/etc/signin-agent
LOG_DIR=/var/log/signin-agent
DATA_DIR=/var/lib/signin-agent/data
SCRIPTS_DIR=$INSTALL_DIR/scripts
PYTHON_BIN=/usr/bin/python3
SERVICE_NAME=signin-agent
TIMEZONE=Asia/Shanghai

# ============================================================
# 参数解析
# ============================================================
MASTER_URL=""
NODE_TOKEN=""
NODE_SLUG=""
# 这三项有内置默认值,所以要单独记「用户是否显式传了」——
# 升级模式下只有没显式传时才沿用旧 config.yaml 的值
EXPLICIT_SCRIPTS=0
EXPLICIT_PYTHON=0
EXPLICIT_TZ=0
EXPLICIT_LOG_DIR=0
LOG_RETENTION_DAYS=30
# 脚本所在目录 —— 仅当作为真实文件运行(离线本地安装)时可用;
# `curl … | bash` 管道运行时 BASH_SOURCE 不是文件,SOURCE_DIR 留空 → 后续走网络下载。
SOURCE_DIR=""
if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
  SOURCE_DIR=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --master) MASTER_URL="$2"; shift 2 ;;
    --token) NODE_TOKEN="$2"; shift 2 ;;
    --node-slug) NODE_SLUG="$2"; shift 2 ;;
    --scripts-dir) SCRIPTS_DIR="$2"; EXPLICIT_SCRIPTS=1; shift 2 ;;
    --python) PYTHON_BIN="$2"; EXPLICIT_PYTHON=1; shift 2 ;;
    --timezone) TIMEZONE="$2"; EXPLICIT_TZ=1; shift 2 ;;
    --install-dir) INSTALL_DIR="$2"; shift 2 ;;
    --log-dir) LOG_DIR="$2"; EXPLICIT_LOG_DIR=1; shift 2 ;;
    -h|--help)
      cat <<HELP
signin-agent 一键安装

用法:
  sudo bash install.sh --master URL --token TOKEN --node-slug SLUG [options]

升级已装节点(无需再找 token,自动沿用 /etc/signin-agent/config.yaml):
  curl -fsSL https://<面板域名>/agent-dl/install.sh | sudo bash

必需参数(**首次安装**必填;升级时可省略):
  --master URL          主面板地址(如 https://jb.aijiaxia.cc)
  --token TOKEN         节点 token(由主面板创建节点时返回,sa_ 开头)
  --node-slug SLUG      节点标识符(只用于日志显示)

可选参数:
  --scripts-dir PATH    脚本目录(默认 $SCRIPTS_DIR)
  --python BIN          Python 解释器(默认 $PYTHON_BIN)
  --timezone TZ         时区(默认 $TIMEZONE)
  --install-dir DIR     安装目录(默认 $INSTALL_DIR)
  --log-dir DIR         日志目录(默认 $LOG_DIR,含滚动 agent.log 与 error.log)

完成后:
  - systemctl status signin-agent  # 看状态
  - journalctl -u signin-agent -f  # 看日志
HELP
      exit 0 ;;
    *)
      echo "❌ 未知参数: $1(--help 看用法)"
      exit 1 ;;
  esac
done

# ============================================================
# 升级模式:已装过就沿用旧 config.yaml 的值
# ============================================================
# 为什么需要(2026-08-26):原先 --master/--token 是硬性必填,于是
# `curl … | sudo bash` 不带参数重跑会直接 `❌ 缺少 --master 或 --token` 退出 ——
# 也就是说**根本没有升级路径**,用户想升 agent 必须回去翻当初的 token
# (而 token 是创建节点时一次性显示的,大概率早就找不到了)。
#
# 现在:检测到 $CONFIG_DIR/config.yaml 存在,就把里面的 master_url / node_token /
# scripts_dir / python_bin / timezone 读出来当默认值。命令行显式传的仍然优先,
# 所以「换 token」「迁面板」这些场景不受影响。
#
# 解析方式刻意用 sed 而不是引 yq/python:install.sh 的前提是目标机可能什么都没装。
# 只认 `key: value` 这种平铺写法 —— 这个文件本来就是本脚本自己生成的,格式可控。
UPGRADE_MODE=0
if [[ -f "$CONFIG_DIR/config.yaml" ]]; then
  UPGRADE_MODE=1
  _cfg_get() {
    sed -nE "s/^[[:space:]]*$1[[:space:]]*:[[:space:]]*(.+?)[[:space:]]*$/\1/p" \
      "$CONFIG_DIR/config.yaml" | head -1
  }
  [[ -z "$MASTER_URL"  ]] && MASTER_URL=$(_cfg_get master_url)
  [[ -z "$NODE_TOKEN"  ]] && NODE_TOKEN=$(_cfg_get node_token)
  if [[ "$EXPLICIT_SCRIPTS" -eq 0 ]]; then
    _v=$(_cfg_get scripts_dir); [[ -n "$_v" ]] && SCRIPTS_DIR="$_v"
  fi
  if [[ "$EXPLICIT_PYTHON" -eq 0 ]]; then
    _v=$(_cfg_get python_bin); [[ -n "$_v" ]] && PYTHON_BIN="$_v"
  fi
  if [[ "$EXPLICIT_TZ" -eq 0 ]]; then
    _v=$(_cfg_get timezone); [[ -n "$_v" ]] && TIMEZONE="$_v"
  fi
  if [[ "$EXPLICIT_LOG_DIR" -eq 0 ]]; then
    _v=$(_cfg_get log_dir); [[ -n "$_v" ]] && LOG_DIR="$_v"
  fi
  _v_ret=$(_cfg_get log_retention_days); [[ -n "$_v_ret" ]] && LOG_RETENTION_DAYS="$_v_ret"
  echo "ℹ️  检测到已有安装 → 升级模式(沿用 $CONFIG_DIR/config.yaml 的配置)"
fi

# ============================================================
# 校验
# ============================================================
if [[ -z "$MASTER_URL" || -z "$NODE_TOKEN" ]]; then
  if [[ "$UPGRADE_MODE" -eq 1 ]]; then
    echo "❌ 检测到 $CONFIG_DIR/config.yaml 但没能从中读出 master_url / node_token,"
    echo "   请显式传 --master 与 --token(或修好该文件后重试)"
  else
    echo "❌ 缺少 --master 或 --token,见 --help"
    echo "   首次安装必须传;已安装过的机器直接重跑本脚本即可升级(自动沿用旧配置)"
  fi
  exit 1
fi

if [[ $EUID -ne 0 ]]; then
  echo "❌ 必须以 root 运行(systemd unit + /etc 写入)"
  exit 1
fi

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "❌ Python 不存在: $PYTHON_BIN"
  exit 1
fi

# ============================================================
# 系统包管理器辅助(多发行版;apt 首次自动刷新索引 —— 全新机 /var/lib/apt/lists 常为空,
# 不 update 直接 install 会报 "E: Unable to locate package")
# ============================================================
_PKG_MGR=""
_detect_pkgmgr() {
  [[ -n "$_PKG_MGR" ]] && { echo "$_PKG_MGR"; return 0; }
  local m
  for m in apt-get dnf yum zypper pacman apk; do
    if command -v "$m" >/dev/null 2>&1; then _PKG_MGR="$m"; echo "$m"; return 0; fi
  done
  return 1
}

_PKG_UPDATED=""
# 用系统包管理器安装若干包。best-effort:调用处用 `|| true` 或后置校验判断成败,不因单次失败中止。
_pkg_install() {
  local mgr; mgr=$(_detect_pkgmgr) || { echo "  ⚠️ 未找到系统包管理器(apt/dnf/yum/zypper/pacman/apk),无法自动装 $*"; return 1; }
  case "$mgr" in
    apt-get)
      if [[ -z "$_PKG_UPDATED" ]]; then
        echo "  · apt-get update(刷新软件源索引)..."
        DEBIAN_FRONTEND=noninteractive apt-get update -y >/dev/null 2>&1 || true
        _PKG_UPDATED=1
      fi
      DEBIAN_FRONTEND=noninteractive apt-get install -y "$@" ;;
    dnf)    dnf install -y "$@" ;;
    yum)    yum install -y "$@" ;;
    zypper) zypper --non-interactive install "$@" ;;
    pacman) pacman -Sy --noconfirm --needed "$@" ;;
    apk)    apk add "$@" ;;
  esac
}

# 逻辑名 → 当前发行版的具体包名(pip / venv / yaml / httpx)
_pkgname() {
  local logical="$1" mgr; mgr=$(_detect_pkgmgr) || mgr="apt-get"
  case "$logical:$mgr" in
    pip:pacman)         echo "python-pip" ;;
    pip:apk)            echo "py3-pip" ;;
    pip:*)              echo "python3-pip" ;;
    venv:apt-get)       echo "python3-venv" ;;    # Debian/Ubuntu 的 ensurepip 在此包
    venv:*)             echo "" ;;                # 其它发行版 ensurepip 在 stdlib,无需单独包
    yaml:dnf|yaml:yum)  echo "python3-pyyaml" ;;
    yaml:zypper)        echo "python3-PyYAML" ;;
    yaml:pacman)        echo "python-yaml" ;;
    yaml:apk)           echo "py3-yaml" ;;
    yaml:*)             echo "python3-yaml" ;;
    httpx:pacman)       echo "python-httpx" ;;
    httpx:apk)          echo "py3-httpx" ;;
    httpx:*)            echo "python3-httpx" ;;
  esac
}

echo "============================================================"
echo "signin-agent 安装 $(date '+%Y-%m-%d %H:%M:%S')"
echo "============================================================"
echo "  master_url : $MASTER_URL"
echo "  node_slug  : ${NODE_SLUG:-(未填,仅日志用)}"
echo "  install_dir: $INSTALL_DIR"
echo "  scripts_dir: $SCRIPTS_DIR"
echo "  python_bin : $PYTHON_BIN ($($PYTHON_BIN --version))"
echo "  timezone   : $TIMEZONE"
echo

# ============================================================
# [1] Python 依赖(httpx + PyYAML)—— 全新机常缺 pip,自动按发行版补齐
# ============================================================
echo "[1/7] 装 Python 依赖(httpx + PyYAML)..."
if $PYTHON_BIN -c "import httpx, yaml" 2>/dev/null; then
  echo "  ✓ 已装"
else
  # (a) 确保 pip 可用 —— 全新 Debian/Ubuntu 默认不带 pip(python3 -m pip → 'No module named pip')
  if ! $PYTHON_BIN -m pip --version >/dev/null 2>&1; then
    PIP_PKG="$(_pkgname pip)"; VENV_PKG="$(_pkgname venv)"
    echo "  · 未检测到 pip,按发行版安装 ${PIP_PKG} ${VENV_PKG}..."
    _pkg_install $PIP_PKG $VENV_PKG || true
    # 仍无 pip → ensurepip 兜底(需要 venv 包提供)
    $PYTHON_BIN -m pip --version >/dev/null 2>&1 || $PYTHON_BIN -m ensurepip --upgrade >/dev/null 2>&1 || true
  fi
  # (b) 有 pip 就用 pip 装(PEP 668 externally-managed 环境加 --break-system-packages)
  if $PYTHON_BIN -m pip --version >/dev/null 2>&1; then
    $PYTHON_BIN -m pip install --break-system-packages --quiet httpx pyyaml 2>/dev/null \
      || $PYTHON_BIN -m pip install --quiet httpx pyyaml 2>/dev/null || true
  fi
  # (c) 还没装齐 → 直接用系统包兜底(python3-httpx / python3-yaml 等,发行版包名不同)
  if ! $PYTHON_BIN -c "import httpx, yaml" 2>/dev/null; then
    echo "  · pip 路线未装齐,改用系统包 $(_pkgname httpx) / $(_pkgname yaml) 兜底..."
    _pkg_install "$(_pkgname httpx)" "$(_pkgname yaml)" || true
  fi
  # (d) 最终校验
  if $PYTHON_BIN -c "import httpx, yaml" 2>/dev/null; then
    echo "  ✓ 完成"
  else
    echo "  ❌ 无法装齐 httpx + PyYAML(pip 与系统包都失败)。请手动执行后重试:"
    echo "       $(_detect_pkgmgr 2>/dev/null || echo apt-get) 安装 $(_pkgname pip)"
    echo "       $PYTHON_BIN -m pip install --break-system-packages httpx pyyaml"
    exit 1
  fi
fi

# ============================================================
# [2] 建目录
# ============================================================
echo "[2/7] 创建目录..."
mkdir -p "$INSTALL_DIR" "$CONFIG_DIR" "$LOG_DIR" "$DATA_DIR" "$SCRIPTS_DIR"
chmod 700 "$CONFIG_DIR"
echo "  ✓ $INSTALL_DIR / $CONFIG_DIR / $LOG_DIR / $DATA_DIR / $SCRIPTS_DIR"

# ============================================================
# [3] 部署主程序 + sandbox_runner(本地有就用本地,否则从主面板 /agent-dl/ 下载)
# ============================================================
echo "[3/7] 获取 signin_agent.py + sandbox_runner.py..."

# 从 URL 下载一个文件到目标路径(curl 优先,回退 wget);失败返回非零
_download() {
  local url="$1" dest="$2"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$url" -o "$dest"
  elif command -v wget >/dev/null 2>&1; then
    wget -q -O "$dest" "$url"
  else
    echo "  ❌ 需要 curl 或 wget 才能从主面板下载文件"; return 1
  fi
}

# 获取一个 bootstrap 文件:本地 SOURCE_DIR 有则拷贝(离线安装),否则从 $MASTER_URL/agent-dl/ 下载
_fetch_bootstrap() {
  local name="$1" dest="$2"
  if [[ -n "$SOURCE_DIR" && -f "$SOURCE_DIR/$name" ]]; then
    cp "$SOURCE_DIR/$name" "$dest"
    echo "  ✓ $name(本地拷贝)"
  else
    local url="$MASTER_URL/agent-dl/$name"
    echo "  ↓ 下载 $name ← $url"
    if ! _download "$url" "$dest"; then
      echo "  ❌ 下载 $name 失败(检查 $MASTER_URL 是否可达、/agent-dl/ 是否已在主面板启用)"
      exit 1
    fi
    # 基本完整性校验:非空 + 首行像 Python(防止把 404 HTML 当成脚本)
    if [[ ! -s "$dest" ]] || head -c 200 "$dest" | grep -qiE "<html|<!doctype|404 not found"; then
      echo "  ❌ 下载到的 $name 内容异常(疑似 404/HTML 而非源码),已中止。URL: $url"
      exit 1
    fi
    echo "  ✓ $name(已下载 $(wc -c < "$dest") 字节)"
  fi
  chmod 755 "$dest"
}

_fetch_bootstrap "signin_agent.py"  "$INSTALL_DIR/signin_agent.py"
_fetch_bootstrap "sandbox_runner.py" "$INSTALL_DIR/sandbox_runner.py"

# ============================================================
# [4] 写 config.yaml
# ============================================================
echo "[4/7] 写 $CONFIG_DIR/config.yaml..."
cat > "$CONFIG_DIR/config.yaml" <<CFGEOF
# signin-agent 配置(install.sh 自动生成 $(date '+%Y-%m-%d %H:%M:%S'))
# 参考: $INSTALL_DIR/README.md
#
# 修改后需要 systemctl restart signin-agent

# 主面板地址
master_url: $MASTER_URL

# 节点 token(由主面板创建节点时一次性生成)
node_token: $NODE_TOKEN

# 脚本目录(放置 scripts/<slug>/main.py + manifest.yaml + ...)
scripts_dir: $SCRIPTS_DIR

# Python 解释器
python_bin: $PYTHON_BIN

# sandbox_runner.py 路径
sandbox_runner: $INSTALL_DIR/sandbox_runner.py

# 实例 data_dir 根(每个实例独立子目录 instance-<id>/)
data_dir: $DATA_DIR

# 时区(影响子进程 TZ 环境变量)
timezone: $TIMEZONE

# 日志目录与保留天数(进程内置 RotatingFileHandler 自动轮转 agent.log 与独立 error.log)
log_dir: $LOG_DIR
log_retention_days: $LOG_RETENTION_DAYS

# 日志级别(DEBUG / INFO / WARNING / ERROR)
log_level: INFO
CFGEOF
chmod 600 "$CONFIG_DIR/config.yaml"
echo "  ✓ chmod 600 $CONFIG_DIR/config.yaml"

# ============================================================
# [5] systemd unit
# ============================================================
echo "[5/7] 写 /etc/systemd/system/$SERVICE_NAME.service..."
# ---- DNS 兜底(systemd-resolved 系统) ----
# 2026-07-16 hk-vps 实锅:宿主机 KVM 卡顿(soft lockup 76s)→ systemd-networkd
# 重启时接口初始化超时失败 → netplan 静态 DNS 从未推送给 resolved → 链路级
# DNS 全空 → 全系统域名解析失败 2 天,agent 断连(IP 层仍通)。
# FallbackDNS = resolved 在"链路级 DNS 一个都没有"时的全局兜底,直接免疫此类故障。
if systemctl is-active --quiet systemd-resolved 2>/dev/null; then
  mkdir -p /etc/systemd/resolved.conf.d
  cat > /etc/systemd/resolved.conf.d/99-signin-agent-fallback-dns.conf <<'DNSEOF'
[Resolve]
# signin-agent install.sh 写入:链路级 DNS 全部丢失时的全局兜底
FallbackDNS=8.8.8.8 1.1.1.1 114.114.114.114
DNSEOF
  systemctl restart systemd-resolved || true
  echo "  ✓ systemd-resolved FallbackDNS 兜底已配置"
fi
# MemoryMax 按机器内存动态:总内存 70%,上限 2G、下限 512M。
# 固定 2G 在小内存 VPS 上会放任 agent(如 Chrome 类任务 peak ~2G)把系统内存
# 压爆 → 内核 OOM killer 可能杀掉 systemd-resolved 等系统服务 → DNS 从此
# 失效、节点长期"离线"(hk-vps 2026-07 实锅)。宁可重任务被 cgroup 杀掉失败,
# 不可拖垮系统。
TOTAL_MEM_KB=$(awk '/^MemTotal/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)
MEM_MAX_MB=$(( TOTAL_MEM_KB * 7 / 10 / 1024 ))
[ "$MEM_MAX_MB" -gt 2048 ] && MEM_MAX_MB=2048
[ "$MEM_MAX_MB" -lt 512 ] && MEM_MAX_MB=512
echo "  MemoryMax=${MEM_MAX_MB}M(总内存 $(( TOTAL_MEM_KB / 1024 ))M 的 70%,cap 512M–2G)"
cat > /etc/systemd/system/$SERVICE_NAME.service <<SVCEOF
[Unit]
Description=signin-agent — 签到管家远程节点 agent
Documentation=https://github.com/qiuridong/-web
After=network-online.target
Wants=network-online.target
# 禁用 start-limit:默认 5 次快速失败(如开机网络未就绪 sanity_check 连挂、
# OOM 反复杀)会让服务进入 start-limit-hit 永久趴窝 → 节点从此"离线"且无人拉起。
# 无人值守远程 agent 宁可每 10s 无限重试。
StartLimitIntervalSec=0

[Service]
Type=simple
User=root
ExecStart=$PYTHON_BIN $INSTALL_DIR/signin_agent.py --config $CONFIG_DIR/config.yaml
Environment=TZ=$TIMEZONE
Environment=PYTHONIOENCODING=utf-8
# 标准流走 systemd journal，进程内置 RotatingFileHandler 独立维护 $LOG_DIR/{agent,error}.log，
# 避免 systemd append:$LOG_DIR/agent.log 绕过日志轮转导致磁盘无限增长
StandardOutput=journal
StandardError=journal
# always(而非 on-failure):进程无论因何退出都拉起(OOM SIGKILL/异常 exit/意外 exit 0);
# 手动 systemctl stop 不受影响(systemd 对手动 stop 不触发 Restart)
Restart=always
RestartSec=10s
KillSignal=SIGTERM
TimeoutStopSec=60s

# 资源约束(留够 Chrome 用)
# Chrome selenium 跑时一个实例可能起 50-100 个进程(renderer + utility + gpu + network 等)
# + Xvfb + chromedriver + signin_agent 主线程 + heartbeat thread + sandbox_runner 子进程
# 实测 128 会被 cgroup fork-rejected-by-pids-controller 拒;改 4096 留充裕空间
# 内存:动态 = min(总内存 70%, 2G)(Chrome 峰值 1.5G;小内存机宁可任务被杀不拖垮系统,
# 见上方 MEM_MAX_MB 计算处注释)
MemoryMax=${MEM_MAX_MB}M
TasksMax=4096

[Install]
WantedBy=multi-user.target
SVCEOF
echo "  ✓ $SERVICE_NAME.service 写入"

# ============================================================
# [6] 启动 systemd
# ============================================================
echo "[6/7] daemon-reload + enable --now..."
systemctl daemon-reload
systemctl enable --now $SERVICE_NAME

# ============================================================
# [7] 验证
# ============================================================
sleep 3
echo "[7/7] 验证..."
echo
echo "--- systemctl status $SERVICE_NAME ---"
systemctl status $SERVICE_NAME --no-pager -l | head -20
echo
echo "--- 最近日志(20 行)---"
tail -20 $LOG_DIR/agent.log 2>/dev/null || echo "(日志还没生成)"
echo
echo "============================================================"
echo "✅ 安装完成"
echo
echo "常用命令:"
echo "  systemctl status $SERVICE_NAME       # 看状态"
echo "  systemctl restart $SERVICE_NAME      # 重启"
echo "  systemctl stop $SERVICE_NAME         # 停止"
echo "  systemctl disable $SERVICE_NAME      # 禁用开机启动"
echo "  journalctl -u $SERVICE_NAME -f       # 跟踪日志"
echo "  tail -f $LOG_DIR/agent.log           # 跟踪全量滚动日志"
echo "  tail -f $LOG_DIR/error.log           # 仅跟踪错误日志(ERROR+)"
echo
echo "配置文件: $CONFIG_DIR/config.yaml(改完 restart 生效)"
echo "脚本目录: $SCRIPTS_DIR(放 scripts/<slug>/main.py 等)"
echo "============================================================"
