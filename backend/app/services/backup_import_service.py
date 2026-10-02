"""Bounded, validated staging only. Never replaces a live database or key."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import BinaryIO
from zipfile import ZipFile

from cryptography.fernet import Fernet

from app.core.exceptions import PayloadTooLarge, ValidationError
from app.schemas.setting import BackupExportMeta

MAX_ARCHIVE_BYTES = 64 * 1024 * 1024
MAX_DATABASE_BYTES = 256 * 1024 * 1024
_LIMITS = {"db.sqlite3": MAX_DATABASE_BYTES, "meta.json": 65536, "encryption.key": 1024}


def stage_backup(source: BinaryIO, data_dir: Path) -> tuple[BackupExportMeta, Path]:
    source.seek(0, 2)
    if source.tell() > MAX_ARCHIVE_BYTES:
        raise PayloadTooLarge("备份压缩包超过 64 MiB")
    source.seek(0)
    root = (data_dir / "backups").resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    staging = Path(tempfile.mkdtemp(prefix="staging-", dir=root)).resolve()
    try:
        with ZipFile(source) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if len(names) != len(set(names)) or not {"db.sqlite3", "meta.json"} <= set(names) or set(names) - _LIMITS.keys():
                raise ValidationError("备份只能包含唯一的 meta.json、db.sqlite3 和可选 encryption.key")
            for entry in entries:
                if entry.file_size > _LIMITS[entry.filename]:
                    raise PayloadTooLarge("备份解压后文件超过允许大小")
                mode = entry.external_attr >> 16
                if mode & 0o170000 == 0o120000 or entry.flag_bits & 1:
                    raise ValidationError("备份不允许软链接或加密 ZIP 条目")
                target = staging / entry.filename
                with archive.open(entry) as incoming, target.open("wb") as outgoing:
                    os.chmod(target, 0o600)
                    size = 0
                    while chunk := incoming.read(65536):
                        size += len(chunk)
                        if size > _LIMITS[entry.filename]:
                            raise PayloadTooLarge("备份解压后文件超过允许大小")
                        outgoing.write(chunk)
        meta = BackupExportMeta.model_validate(json.loads((staging / "meta.json").read_text(encoding="utf-8")))
        if meta.includes_key != ("encryption.key" in names):
            raise ValidationError("备份元信息与实际主密钥文件不一致")
        if meta.includes_key:
            Fernet((staging / "encryption.key").read_bytes().strip())
        with closing(sqlite3.connect((staging / "db.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            deadline = time.monotonic() + 5
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
            db.execute("PRAGMA trusted_schema=OFF")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValidationError("备份数据库完整性检查失败")
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"users", "scripts", "instances", "runs", "settings"} <= tables:
                raise ValidationError("备份不是签到管家数据库，缺少必要数据表")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise ValidationError("备份数据库外键一致性检查失败")
        return meta, staging
    except Exception as exc:
        # Only remove the unique directory created by this call, never data_dir.
        if staging.parent == root and staging.name.startswith("staging-"):
            shutil.rmtree(staging)
        if isinstance(exc, (ValidationError, PayloadTooLarge)):
            raise
        raise ValidationError("备份解析或完整性校验失败；未修改现有数据") from exc
