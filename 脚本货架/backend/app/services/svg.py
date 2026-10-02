"""Static SVG only. Apply on reads as well as imports to protect legacy rows."""
import re
from xml.etree import ElementTree as ET

_TAGS = set("svg g defs path rect circle ellipse line polyline polygon text tspan title desc "
            "linearGradient radialGradient stop clipPath mask pattern use symbol".split())


def sanitize_svg(text: str | None) -> str | None:
    if not text or len(text.encode("utf-8")) > 50000 or re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.I):
        return None
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        return None
    if root.tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
        return None
    for parent in list(root.iter()):
        for child in list(parent):
            if child.tag.rsplit("}", 1)[-1] not in _TAGS or (
                "}" in child.tag and not child.tag.startswith("{http://www.w3.org/2000/svg}")
            ):
                parent.remove(child)
        for key in list(parent.attrib):
            name = key.rsplit("}", 1)[-1].lower()
            value = parent.attrib[key].strip()
            if name.startswith("on") or name in {"style", "src"} or (
                name == "href" and not value.startswith("#")
            ) or ("url(" in value.lower() and not value.lower().startswith("url(#")):
                del parent.attrib[key]
    return ET.tostring(root, encoding="unicode")
