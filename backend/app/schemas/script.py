"""脚本 API schemas(Pydantic v2)。

详见 `进度/设计/后端架构.md` § 2.2 / § 3.1-3.2。

模型清单:
- ``ScriptListItem``      列表响应单项
- ``ScriptListResponse``  列表响应包(items + 分页)
- ``ScriptDetail``        详情响应(含 fields_schema、readme、icon_url、requirements_present)
- ``ScanResultResponse``  扫描响应:added/updated/removed/errors
- ``ScanError``           扫描中单个失败项
- ``ScriptOption``        select/multiselect 选项(字段 schema 输出)
- ``FieldDefinition``     字段 schema 单项(给前端渲染表单用)
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import UTCDateTime


class ScriptOption(BaseModel):
    """select / multiselect 选项(详情响应 fields_schema 中)。"""

    model_config = ConfigDict(extra="ignore")
    value: str
    label: str
    description: str | None = None


class FieldDefinition(BaseModel):
    """字段 schema 单项 — 详情响应给前端渲染表单。

    与 :class:`app.plugins.manifest.ManifestField` 字段一致,但去掉内部 alias
    并保证 JSON 友好(无 Python None 默认隐藏)。
    """

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    key: str
    label: str
    type: str
    required: bool = False
    description: str | None = None
    placeholder: str | None = None
    group: str | None = None
    default: Any | None = None

    # type-specific
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    min: int | None = None
    max: int | None = None
    step: int | None = None
    options: list[ScriptOption] | None = None
    min_items: int | None = None
    max_items: int | None = None
    rows: int | None = None
    schemes: list[str] | None = None
    json_schema: str | None = Field(default=None, alias="schema")


class ScriptDailyStat(BaseModel):
    """某个自然日(设置时区)的执行结果计数。失败包含 failure / error / timeout。"""

    date: str = Field(..., description="YYYY-MM-DD")
    success: int = Field(..., ge=0)
    failure: int = Field(..., ge=0)


class ScriptListItem(BaseModel):
    """``GET /scripts`` 列表响应单项。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    description: str | None = None
    version: str
    default_cron: str | None = None
    enabled: bool
    requires_secret: bool = False
    instance_count: int = 0
    instance_enabled_count: int = 0
    # 脚本级执行聚合(从其实例的冗余字段汇总;无运行则为 None/0 → 前端"尚未执行")
    last_run_at: datetime | None = None
    next_run_at: UTCDateTime | None = None
    last_run_status: str | None = None
    total_runs: int = 0
    total_successes: int = 0
    last_scanned_at: datetime
    # —— 展示用聚合(2026-10 前端重构)——
    icon_svg: str | None = Field(default=None, description="脚本自带 SVG 图标(扫描时校验);无则 null")
    success_rate_7d: float | None = Field(
        default=None, ge=0.0, le=1.0, description="近 7 个自然日终态成功率;没有终态执行为 null"
    )
    daily_14d: list[ScriptDailyStat] = Field(
        default_factory=list, description="近 14 天每日成功/失败次数,末位是今天(设置时区)"
    )


class ScriptListResponse(BaseModel):
    """``GET /scripts`` 完整响应,带分页元信息。"""

    items: list[ScriptListItem]
    total: int
    page: int
    page_size: int


class ScriptDetail(BaseModel):
    """``GET /scripts/{slug}`` 详情响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    description: str | None = None
    version: str
    author: str | None = None
    homepage: str | None = None
    default_cron: str | None = None
    default_timeout_sec: int
    enabled: bool
    requires_secret: bool = False
    instance_count: int = 0
    instance_enabled_count: int = 0
    # 脚本级执行聚合(同列表)
    last_run_at: datetime | None = None
    next_run_at: UTCDateTime | None = None
    last_run_status: str | None = None
    total_runs: int = 0
    total_successes: int = 0
    manifest_path: str
    manifest_hash: str
    last_scanned_at: datetime
    created_at: datetime
    updated_at: datetime

    # —— 解析后的额外字段 ——
    fields_schema: list[FieldDefinition] = Field(
        default_factory=list,
        description="manifest.fields 解析后的数组,前端按此渲染表单",
    )
    readme_md: str | None = Field(default=None, description="README.md 原文(若存在)")
    requirements_present: bool = Field(
        default=False, description="requirements.txt 是否存在"
    )
    icon_url: str | None = Field(
        default=None,
        description="保留字段,恒为 None;图标见 ``icon_svg``",
    )
    icon_svg: str | None = Field(default=None, description="脚本自带 SVG 图标(扫描时校验);无则 null")
    success_rate_7d: float | None = Field(default=None, ge=0.0, le=1.0)
    daily_14d: list[ScriptDailyStat] = Field(default_factory=list)


class ScanError(BaseModel):
    """扫描期间单个脚本目录的失败信息。"""

    slug: str
    error: str


class ScanResultResponse(BaseModel):
    """``POST /scripts/scan`` 响应。"""

    added: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    removed: list[str] = Field(default_factory=list)
    errors: list[ScanError] = Field(default_factory=list)
