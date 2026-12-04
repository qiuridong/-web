"""验证实例配置 PATCH 合并时清空可选字段与保留 secret 字段的契约。"""
from __future__ import annotations

from app.plugins.fields import merge_secrets, validate_config
from app.plugins.manifest import ManifestField


def _sample_fields() -> list[ManifestField]:
    return [
        ManifestField(key="username", label="用户名", type="string", required=False),
        ManifestField(key="password", label="密码", type="secret", required=False),
        ManifestField(key="proxy", label="出口代理", type="string", required=False),
        ManifestField(key="retry_interval_sec", label="重试间隔", type="integer", required=False, default=300),
    ]


def test_merge_secrets_clears_string_with_empty_string_and_keeps_secret():
    fields = _sample_fields()
    old = {
        "username": "alice",
        "password": "top-secret",
        "proxy": "socks5://127.0.0.1:41080",
        "retry_interval_sec": 300,
    }
    merged = merge_secrets(old, {"username": "alice", "proxy": ""}, fields)
    cleaned = validate_config(merged, fields)
    assert cleaned["proxy"] == ""
    assert cleaned["password"] == "top-secret"


def test_merge_secrets_removes_optional_field_when_explicit_none():
    fields = _sample_fields()
    old = {
        "username": "alice",
        "password": "top-secret",
        "proxy": "socks5://127.0.0.1:41080",
        "retry_interval_sec": 600,
    }
    merged = merge_secrets(old, {"proxy": None, "password": None, "retry_interval_sec": None}, fields)
    cleaned = validate_config(merged, fields)
    assert "proxy" not in cleaned
    assert cleaned["password"] == "top-secret"
    # 有默认值的可选字段被清空后回到默认值
    assert cleaned["retry_interval_sec"] == 300
