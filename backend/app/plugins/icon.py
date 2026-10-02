"""脚本图标读取与校验。

manifest 的 ``icon``(默认 ``icon.svg``)是脚本目录内的相对路径。扫描时读取一次存入
``scripts.icon_svg``,前端以 CSS mask 方式着色显示 —— mask 图片本身不会执行脚本,
这里的白名单校验是纵深防御:任何不认识的元素、事件属性或外部引用都会让图标被丢弃,
前端自动退回默认图标,而不是带着可疑内容继续显示。
"""
from __future__ import annotations

import re
from pathlib import Path
from xml.etree import ElementTree

from loguru import logger

#: 图标文件体积上限(字符)。正常的线框图标只有几百字节。
MAX_ICON_CHARS = 32 * 1024

_ALLOWED_TAGS = frozenset({
    "svg", "g", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
    "text", "tspan", "defs", "title", "desc", "lineargradient", "radialgradient",
    "stop", "clippath", "mask", "symbol", "use",
})
_FORBIDDEN_TEXT = re.compile(r"<!DOCTYPE|<!ENTITY|javascript:|<\?xml-stylesheet", re.IGNORECASE)
_URL_REF = re.compile(r"url\(\s*(['\"]?)(?!#)", re.IGNORECASE)


def _local(name: str) -> str:
    """去掉 ``{namespace}`` 前缀并小写,便于和白名单比较。"""
    return name.rsplit("}", 1)[-1].lower()


def sanitize_svg(text: str) -> str | None:
    """通过白名单校验则返回去首尾空白的原文,否则返回 ``None``。"""
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_ICON_CHARS:
        return None
    if _FORBIDDEN_TEXT.search(stripped):
        return None
    try:
        root = ElementTree.fromstring(stripped)
    except ElementTree.ParseError:
        return None
    if _local(root.tag) != "svg":
        return None
    for element in root.iter():
        if _local(element.tag) not in _ALLOWED_TAGS:
            return None
        for raw_name, value in element.attrib.items():
            name = _local(raw_name)
            if name.startswith("on"):
                return None
            if name == "href" and not value.strip().startswith("#"):
                return None
            if _URL_REF.search(value):
                return None
    return stripped


def load_script_icon(script_dir: Path, icon_rel: str | None) -> str | None:
    """读取脚本目录内的图标;越界路径、非 SVG、过大或校验失败都返回 ``None``。"""
    if not icon_rel:
        return None
    try:
        base = script_dir.resolve()
        candidate = (base / icon_rel).resolve()
    except OSError:
        return None
    if candidate.suffix.lower() != ".svg" or not candidate.is_relative_to(base):
        return None
    if not candidate.is_file():
        return None
    try:
        if candidate.stat().st_size > MAX_ICON_CHARS * 4:
            return None
        text = candidate.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("脚本图标读取失败 path={} err={}", candidate, exc)
        return None
    icon = sanitize_svg(text)
    if icon is None:
        logger.warning("脚本图标未通过校验,改用默认图标 path={}", candidate)
    return icon
