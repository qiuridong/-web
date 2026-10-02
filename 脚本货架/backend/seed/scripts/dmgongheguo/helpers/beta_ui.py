"""公测版 1.0.8 的原生 Compose 语义合同；不沿用 Flutter 坐标或金币判定。"""

# Exact Chinese UI labels must not be normalized by the linter.
# ruff: noqa: RUF001, RUF002

from __future__ import annotations

import hashlib
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

PACKAGE = "com.sdmnfowa.soad.p1"
ACTIVITY = "com.yy.myuko.app.MainActivityTinker"
VERSION = "1.0.8"
VERSION_CODE = "109"
WIDTH, HEIGHT = 720, 1280
NAV_LABELS = ("首页", "新片", "任务", "我的")


class BetaError(RuntimeError):
    """Only curated, non-sensitive messages may cross the script boundary."""


class HumanVerificationRequired(BetaError):
    pass


class UiChanged(BetaError):
    """Fresh pre-dispatch read invalidated a target; no action has been sent."""


def identity_hash(text: str) -> str:
    return hashlib.sha256(("dmg-beta-identity-v1\0" + text.strip()).encode()).hexdigest()


@dataclass(frozen=True)
class Target:
    bounds: tuple[int, int, int, int]

    @property
    def center(self) -> tuple[int, int]:
        left, top, right, bottom = self.bounds
        return (left + right) // 2, (top + bottom) // 2


@dataclass(frozen=True)
class SliderGeometry:
    background: Target
    piece: Target
    thumb: Target
    track: Target

    def payload(self) -> dict:
        return {name: list(getattr(self, name).bounds) for name in ("background", "piece", "thumb", "track")}

    def valid(self, *, initial: bool = False) -> bool:
        bx, by, br, bb = self.background.bounds
        px, py, pr, pb = self.piece.bounds
        tx, ty, tr, tb = self.track.bounds
        hx, hy = self.thumb.center
        width, height = br - bx, bb - by
        return (300 <= width <= 660 and abs(width - height * 2) <= 4
                and 32 <= pr - px <= width / 3 and 32 <= pb - py <= height * .7
                and bx <= px < pr <= br and by <= py < pb <= bb
                and abs(tx - bx) <= 4 and abs(tr - br) <= 4
                and bb <= ty <= bb + 80 and 48 <= tb - ty <= 96
                and tx < hx < tr and ty < hy < tb
                and (not initial or (abs(px - bx) <= 2 and hx < tx + 80)))


@dataclass
class Surface:
    name: str = "unknown"
    proof: str = "unrecognized_beta_ui"
    actions: dict[str, Target] = field(default_factory=dict)
    identity: str = ""
    captured_at: float = field(default_factory=lambda: time.monotonic())
    captcha_state: str = ""
    captcha_geometry: SliderGeometry | None = None
    captcha_anchors: dict[str, Target] = field(default_factory=dict)

    def summary(self) -> dict:
        # Never return entered text, nickname, email, or raw hierarchy.
        return {"surface": self.name, "proof": self.proof, "action_names": sorted(self.actions)}


def bounds(node: ET.Element) -> tuple[int, int, int, int] | None:
    match = re.fullmatch(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", node.get("bounds", ""))
    if match is None:
        return None
    left, top, right, bottom = map(int, match.groups())
    if not (0 <= left < right <= WIDTH and 0 <= top < bottom <= HEIGHT):
        return None
    return left, top, right, bottom


class Tree:
    def __init__(self, root: ET.Element):
        self.parents = {child: parent for parent in root.iter() for child in parent}
        self.nodes = [n for n in root.iter("node") if n.get("package") == PACKAGE]

    @staticmethod
    def text(node: ET.Element) -> str:
        return (node.get("text") or node.get("content-desc") or "").strip()

    def labels(self, value: str, within: ET.Element | None = None) -> list[ET.Element]:
        nodes = within.iter("node") if within is not None else self.nodes
        return [n for n in nodes if n.get("package") == PACKAGE and self.text(n) == value]

    def target(self, node: ET.Element | None, *, allow_disabled: bool = False) -> Target | None:
        while node is not None and node.get("package") == PACKAGE:
            box = bounds(node)
            if node.get("clickable") == "true":
                # The first clickable ancestor is authoritative: never climb past a
                # disabled submit button to a larger enabled container.
                if node.get("enabled") != "true" and not allow_disabled:
                    return None
                if box and box[2] - box[0] <= 700 and box[3] - box[1] <= 260:
                    return Target(box)
                return None
            node = self.parents.get(node)
        return None

    def action(self, label: str, *, bottom: bool = False) -> Target | None:
        matches = self.labels(label)
        if bottom:
            matches = [n for n in matches if (box := bounds(n)) and box[1] >= 1100]
        targets = {target for n in matches if (target := self.target(n)) is not None}
        return next(iter(targets)) if len(targets) == 1 else None


def slider_surface(tree: Tree, labels: set[str]) -> Surface:
    states = {"向右拖动滑块完成拼图": "ready", "释放完成验证": "dragging",
              "验证中": "verifying", "验证失败": "failed", "验证通过": "verified"}
    phases = {phase for label, phase in states.items() if label in labels}
    phase = next(iter(phases)) if len(phases) == 1 else "unknown"
    result = Surface("captcha", "beta_slider_geometry_unconfirmed", captcha_state=phase)
    pieces, thumbs = tree.labels("滑块拼图"), tree.labels("CaptchaIcon")
    if len(pieces) != 1 or len(thumbs) != 1:
        return result
    piece_box, thumb_box = bounds(pieces[0]), bounds(thumbs[0])
    if not piece_box or not thumb_box:
        return result
    titles = tree.labels("安全验证")
    captions = [n for label in states for n in tree.labels(label)]
    if len(titles) == len(captions) == 1 and bounds(titles[0]) and bounds(captions[0]):
        result.captcha_anchors = {"piece": Target(piece_box), "thumb": Target(thumb_box),
                                  "title": Target(bounds(titles[0])), "caption": Target(bounds(captions[0]))}

    def containers(node):
        boxes = set()
        while (node := tree.parents.get(node)) is not None and node.get("package") == PACKAGE:
            if box := bounds(node):
                boxes.add(box)
        return boxes

    # Native 1.0.8 uses a measured 2:1 picture and a separate 36dp track.
    # Flattened Compose trees are allowed to supply anchors, not guessed targets:
    # the image worker must independently measure the picture borders first.
    candidates = set()
    for background in containers(pieces[0]):
        for track in containers(thumbs[0]):
            geometry = SliderGeometry(Target(background), Target(piece_box), Target(thumb_box), Target(track))
            if geometry.valid():
                candidates.add(geometry)
    if len(candidates) == 1:
        result.captcha_geometry = candidates.pop()
        result.proof = "beta_slider_native_geometry"
    return result


def parse_ui(raw: str) -> Surface:
    if not isinstance(raw, str) or len(raw.encode("utf-8")) > 512 * 1024:
        return Surface(proof="invalid_xml")
    try:
        root = ET.fromstring(raw)
    except (ET.ParseError, ValueError):
        return Surface(proof="invalid_xml")
    tree = Tree(root)
    if not tree.nodes:
        return Surface(proof="wrong_package")
    # Reject another foreground app's tree, even when it contains a buried beta node.
    top = next(root.iter("node"), None)
    if top is None or top.get("package") != PACKAGE:
        return Surface(proof="wrong_package")
    labels = {tree.text(n) for n in tree.nodes if tree.text(n)}

    # Modals take precedence over content behind them.
    if "安全验证" in labels and ("滑块拼图" in labels or "CaptchaIcon" in labels or any("滑块" in s for s in labels)):
        return slider_surface(tree, labels)
    if "需要登录" in labels and "登录一下就能用啦～" in labels:
        target = tree.action("确认")
        return Surface("login_required", "beta_login_prompt", {"confirm_login": target} if target else {})
    if "系统公告" in labels:
        target = tree.action("我知道了") or tree.action("关闭")
        return Surface("announcement", "beta_announcement", {"close_announcement": target} if target else {})
    if "立即开启" in labels and (target := tree.action("立即开启")):
        return Surface("welcome", "beta_first_start", {"start": target})

    sign_dialog = "每日签到赚金币" in labels and any(s.startswith("累计签到") for s in labels)
    if sign_dialog:
        actions = {}
        if target := tree.action("关闭"):
            actions["close_signin"] = target
        ready = tree.action("签到领金币")
        signed = "今日已签到" in labels
        # Historical calendar icons have content-desc=已签到; those are NOT today.
        if signed and not ready:
            return Surface("sign_signed", "beta_dialog_today_signed", actions)
        if ready and not signed:
            return Surface("sign_ready", "beta_dialog_signin_button", {**actions, "submit_signin": ready})
        return Surface("sign_dialog", "beta_dialog_not_ready", actions)

    edits = [n for n in tree.nodes if n.get("class") == "android.widget.EditText" and bounds(n)]
    if "password-visibility" in labels and "登录" in labels and len(edits) == 2:
        edits.sort(key=lambda n: bounds(n)[1])
        actions = {}
        for role, node in zip(("account", "password"), edits, strict=True):
            if target := tree.target(node):
                actions["input_" + role] = target
        if target := tree.action("登录"):
            actions["submit_login"] = target
        return Surface("login_form", "beta_combined_account_form", actions)

    nav = {"nav_" + label: tree.action(label, bottom=True) for label in NAV_LABELS}
    if not all(nav.values()):
        # Do not act on labels visible under an unrecognized overlay / foreign dialog.
        return Surface()
    actions = {key: value for key, value in nav.items() if value}

    if {"任务中心", "每日签到", "我的金币"} <= labels:
        todays = tree.labels("今天")
        if len(todays) != 1:
            return Surface("task", "beta_today_cell_missing_or_ambiguous", actions)
        today = todays[0]
        cell = tree.parents.get(today)
        box = bounds(cell) if cell is not None else None
        # Scope to ONE card; never use a check mark from a previous day or the balance.
        if not box or box[2] - box[0] > 180 or box[3] - box[1] > 250:
            return Surface("task", "beta_today_cell_invalid", actions)
        cell_labels = {tree.text(n) for n in cell.iter("node") if n.get("package") == PACKAGE}
        signed = "已签" in cell_labels
        reward = any(re.fullmatch(r"\+\d+(?:\.\d+)?", label) for label in cell_labels)
        target = tree.target(today)
        if signed and not reward and target is None:
            return Surface("task_signed", "beta_today_cell_signed", actions)
        if not signed and reward and target:
            return Surface("task_ready", "beta_today_cell_open_dialog", {**actions, "open_signin": target})
        return Surface("task", "beta_today_state_ambiguous", actions)

    if {"设置中心", "历史记录", "我的收藏"} <= labels:
        if "未登录" in labels:
            if target := tree.action("未登录"):
                actions["open_login"] = target
            return Surface("my_logged_out", "beta_profile_logged_out", actions)
        # Source-confirmed UserProfileSection: nickname, or 用户+ID suffix, in the
        # header. Hash text in memory; neither nickname nor an old bitmap is stored.
        names = [tree.text(n) for n in tree.nodes
                 if n.get("class") == "android.widget.TextView"
                 and (box := bounds(n)) and 140 <= box[0] < box[2] <= 700
                 and 145 <= box[1] < box[3] <= 315
                 and tree.text(n) and tree.text(n) != "未绑定邮箱，去绑定"]
        if len(names) == 1:
            return Surface("my_logged_in", "beta_profile_identity", actions, identity_hash(names[0]))
        return Surface("my_identity_unknown", "beta_profile_identity_ambiguous", actions)
    if tree.action("首页", bottom=True):
        return Surface("root", "beta_root_navigation", actions)
    return Surface()
