"""Synthetic puzzles only: numerical regression, NOT live CAPTCHA acceptance.

Run also under an image-capable Python with --noconftest when the backend venv
does not include the optional script image runtime.
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

cv2 = pytest.importorskip("cv2")
np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
WORKER = Path(__file__).parents[2] / "scripts/dmgongheguo/helpers/slider_solver.py"
spec = importlib.util.spec_from_file_location("beta_slider_vision", WORKER)
vision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vision)


def puzzle(*, size=596, target=340, opaque=False, duplicate=False, distractor=False, seed=42):
    rng = np.random.default_rng(seed)
    height = size // 2
    width = round(size * 74 / 596)
    py = round(height * .32)
    bx, by = (720 - size) // 2, 410
    noise = rng.uniform(15, 240, (height // 7, size // 7, 3)).astype(np.uint8)
    background = cv2.resize(noise, (size, height), interpolation=cv2.INTER_CUBIC)
    mask = np.zeros((74, 74), np.uint8)
    cv2.rectangle(mask, (8, 14), (61, 64), 255, -1)
    cv2.circle(mask, (35, 14), 10, 255, -1)
    cv2.circle(mask, (61, 40), 10, 255, -1)
    cv2.circle(mask, (8, 40), 9, 0, -1)
    mask = cv2.resize(mask, (width, width), interpolation=cv2.INTER_NEAREST) > 0
    source = background[py:py + width, target:target + width].copy()
    hole = np.full_like(source, 28) if opaque else (source.astype(float) * .42).astype(np.uint8)
    background[py:py + width, target:target + width][mask] = hole[mask]
    if duplicate or distractor:
        x = round(size * .32)
        alternative = background[py:py + width, x:x + width].copy()
        alternative = hole if duplicate else (alternative.astype(float) * .42).astype(np.uint8)
        background[py:py + width, x:x + width][mask] = alternative[mask]
    def frame(offset):
        image = np.full((1280, 720, 3), 245, np.uint8)
        image[by:by + height, bx:bx + size] = background
        image[by + py:by + py + width, bx + offset:bx + offset + width][mask] = source[mask]
        return image
    displacement = width + 16
    initial = {"background": [bx, by, bx + size, by + height],
               "piece": [bx, by + py, bx + width, by + py + width]}
    moved = {**initial, "piece": [bx + displacement, by + py, bx + displacement + width, by + py + width]}
    return frame(0), frame(displacement), initial, moved


@pytest.mark.parametrize("size,target", [(480, 270), (596, 340), (640, 415)])
@pytest.mark.parametrize("opaque", [False, True], ids=["translucent", "opaque"])
def test_synthetic_gap_in_rendered_pixels(size, target, opaque):
    result = vision.solve(*puzzle(size=size, target=target, opaque=opaque))
    assert abs(result["offset"] - target) <= 1
    assert result["confidence"] >= .78 and result["margin"] >= .10
    assert result["method"] == ("opaque_outline" if opaque else "masked_texture_and_outline")


@pytest.mark.parametrize("seed", [6, 17, 2026])
def test_shape_distractor_needs_texture_agreement(seed):
    assert abs(vision.solve(*puzzle(distractor=True, seed=seed))["offset"] - 340) <= 1


@pytest.mark.parametrize("opaque", [False, True])
def test_equally_good_second_gap_is_rejected(opaque):
    with pytest.raises(vision.Reject, match="ambiguous"):
        vision.solve(*puzzle(duplicate=True, opaque=opaque))


def test_changed_picture_is_not_a_new_answer_for_old_touch():
    before, after, initial, moved = puzzle()
    after[450:470, 400:450] = 255
    with pytest.raises(vision.Reject, match="challenge_changed"):
        vision.solve(before, after, initial, moved)


def test_missing_piece_and_overlapping_calibration_fail_closed():
    before, after, initial, moved = puzzle()
    with pytest.raises(vision.Reject, match="piece_not_visible"):
        vision.solve(after, after, initial, moved)
    moved["piece"] = initial["piece"]
    with pytest.raises(vision.Reject, match="calibration_incomplete"):
        vision.solve(before, before, initial, moved)


def encode(image):
    stream = io.BytesIO()
    Image.fromarray(image).save(stream, format="PNG")
    return base64.b64encode(stream.getvalue()).decode("ascii")


def test_memory_protocol_and_stable_check_do_not_return_images():
    before, after, initial, moved = puzzle()
    request = {"before": encode(before), "after": encode(after), "initial": initial, "moved": moved}
    result = vision.handle({**request, "op": "solve"})
    assert result["offset"] == 340
    assert set(result) == {"ok", "offset", "confidence", "margin", "method"}
    assert vision.handle({**request, "op": "stable"}) == {"ok": True}
    first = vision.handle({**request, "op": "inspect"})["fingerprint"]
    before[0:200] = 0  # Account/header changes cannot enter the puzzle fingerprint.
    assert vision.handle({**request, "before": encode(before), "op": "inspect"})["fingerprint"] == first


def test_wrong_size_and_flat_loading_placeholder_are_rejected():
    with pytest.raises(vision.Reject, match="invalid_image"):
        vision.decode(encode(np.zeros((100, 100, 3), np.uint8)))
    before, _, initial, _ = puzzle()
    before[:] = 120
    with pytest.raises(vision.Reject, match="image_not_loaded"):
        vision.handle({"op": "inspect", "before": encode(before), "initial": initial})


def test_final_layout_drift_is_rejected():
    before, after, initial, moved = puzzle()
    moved["piece"][1] += 1
    with pytest.raises(vision.Reject, match="layout_changed"):
        vision.unchanged(before, after, initial, moved)


def anchors(initial):
    left, _top, _right, bottom = initial["background"]
    cy = bottom + 16 + 36
    return {"piece": initial["piece"], "title": [280, 360, 440, 395],
            "thumb": [left + 25, cy - 10, left + 47, cy + 10],
            "caption": [180, cy - 20, 540, cy + 20]}


@pytest.mark.parametrize("size", [480, 596, 640])
def test_flattened_compose_uses_measured_four_picture_edges(size):
    before, _after, initial, _moved = puzzle(size=size, target=size // 2)
    result = vision.locate(before, anchors(initial))["geometry"]
    assert result["background"][::2] == initial["background"][::2]
    assert abs(result["background"][1] - initial["background"][1]) <= 2
    assert result["piece"] == initial["piece"]


def test_flattened_tree_never_suffices_without_visible_picture():
    before, _after, initial, _moved = puzzle()
    before[:] = 245
    with pytest.raises(vision.Reject, match="borders"):
        vision.locate(before, anchors(initial))
    invalid = anchors(initial)
    invalid["thumb"] = [200, 750, 222, 770]
    with pytest.raises(vision.Reject, match="anchors"):
        vision.locate(before, invalid)


def test_real_subprocess_stdio_roundtrip_has_no_image_or_error_output():
    before, after, initial, moved = puzzle()
    request = {"op": "solve", "before": encode(before), "after": encode(after), "initial": initial, "moved": moved}
    result = subprocess.run([sys.executable, str(WORKER)], input=json.dumps(request).encode("ascii"),
                            capture_output=True, timeout=20, check=False)
    assert result.returncode == 0 and not result.stderr and len(result.stdout) < 512
    assert json.loads(result.stdout)["offset"] == 340
