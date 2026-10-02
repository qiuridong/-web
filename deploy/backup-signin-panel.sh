#!/usr/bin/env bash
set -Eeuo pipefail

umask 077

APP_DIR="${APP_DIR:-/opt/signin-panel}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/signin-panel}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
HOST="$(hostname -s)"
NAME="signin-panel-${HOST}-${STAMP}.tar.gz"

mkdir -p "$BACKUP_ROOT"
chmod 700 "$BACKUP_ROOT"
STAGE="$(mktemp -d "$BACKUP_ROOT/.stage-${STAMP}-XXXXXX")"
ARCHIVE_TMP="$BACKUP_ROOT/.${NAME}.tmp"
trap 'rm -rf "$STAGE" "$ARCHIVE_TMP"' EXIT

mkdir -p "$STAGE/database" "$STAGE/config"

# SQLite online backup: includes committed WAL data without stopping the panel.
/usr/bin/python3 - "$APP_DIR/data/db.sqlite3" "$STAGE/database/db.sqlite3" <<'PY'
import sqlite3
import sys

source_path, backup_path = sys.argv[1:3]
source = sqlite3.connect(f"file:{source_path}?mode=ro", uri=True)
target = sqlite3.connect(backup_path)
try:
    source.backup(target)
    result = target.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise RuntimeError(f"SQLite integrity_check failed: {result}")
finally:
    target.close()
    source.close()
PY

copy_if_present() {
  local source="$1"
  local target="$2"
  if [[ -e "$source" ]]; then
    mkdir -p "$(dirname "$STAGE/$target")"
    cp -a -- "$source" "$STAGE/$target"
  fi
}

copy_if_present "$APP_DIR/data/encryption.key" "database/encryption.key"
copy_if_present "$APP_DIR/.env" "config/panel.env"
copy_if_present "/etc/signin-agent/config.yaml" "config/agent-config.yaml"
copy_if_present "/etc/systemd/system/signin-agent.service" "config/signin-agent.service"
copy_if_present "/etc/systemd/system/signin-agent.service.d/20-pocket-resources.conf" "config/20-pocket-resources.conf"
copy_if_present "/etc/systemd/resolved.conf.d/99-signin-agent-fallback-dns.conf" "config/99-signin-agent-fallback-dns.conf"
copy_if_present "/usr/local/sbin/backup-signin-panel" "config/backup-signin-panel"
copy_if_present "/etc/systemd/system/signin-panel-backup.service" "config/signin-panel-backup.service"
copy_if_present "/etc/systemd/system/signin-panel-backup.timer" "config/signin-panel-backup.timer"
copy_if_present "/etc/logrotate.d/signin-agent" "config/signin-agent.logrotate"

# Keep a restorable copy of the exact deployed source while excluding runtime/build bulk.
tar -C "$APP_DIR" \
  --exclude='./.git' \
  --exclude='./backups' \
  --exclude='./data' \
  --exclude='./logs' \
  --exclude='./frontend/node_modules' \
  --exclude='./backend/.venv' \
  --exclude='*/__pycache__' \
  -czf "$STAGE/deployed-source.tar.gz" .

cat > "$STAGE/MANIFEST.txt" <<EOF
created_utc=$STAMP
hostname=$HOST
database_integrity=ok
app_dir=$APP_DIR
EOF

tar -C "$STAGE" -czf "$ARCHIVE_TMP" .
chmod 600 "$ARCHIVE_TMP"
mv -f "$ARCHIVE_TMP" "$BACKUP_ROOT/$NAME"
sha256sum "$BACKUP_ROOT/$NAME" > "$BACKUP_ROOT/$NAME.sha256"
chmod 600 "$BACKUP_ROOT/$NAME.sha256"

# Remove complete backup pairs older than the retention window.
find "$BACKUP_ROOT" -maxdepth 1 -type f \
  \( -name 'signin-panel-*.tar.gz' -o -name 'signin-panel-*.tar.gz.sha256' \) \
  -mtime "+$RETENTION_DAYS" -delete

printf '%s\n' "$BACKUP_ROOT/$NAME"
