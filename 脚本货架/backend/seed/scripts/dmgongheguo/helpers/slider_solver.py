"""Local-only two-frame slider matching; no OCR models, API tokens or disk images.

The first frame contains the puzzle at rest. A non-releasing calibration drag
reveals its old background in the second frame, letting us recover the alpha
silhouette without downloading private image URLs. All distances are *rendered
screen pixels*: the beta app itself converts these to intrinsic image units.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sys

import cv2
import numpy as np
from PIL import Image

MAX_REQUEST = 12 * 1024 * 1024


class Reject(ValueError):
    """Only a fixed reason code, never input data, may cross the worker boundary."""


def decode(value: str) -> np.ndarray:
    if not isinstance(value, str) or len(value) > 5 * 1024 * 1024:
        raise Reject("invalid_image")
    raw = base64.b64decode(value, validate=True)
    with Image.open(io.BytesIO(raw)) as image:
        if image.format != "PNG" or image.size != (720, 1280):
            raise Reject("invalid_image")
        return np.array(image.convert("RGB"))


def box(value) -> tuple[int, int, int, int]:
    if not isinstance(value, list) or len(value) != 4 or any(type(n) is not int for n in value):
        raise Reject("invalid_geometry")
    x, y, right, bottom = value
    if not (0 <= x < right <= 720 and 0 <= y < bottom <= 1280):
        raise Reject("invalid_geometry")
    return x, y, right, bottom


def crop(image, rect):
    x, y, right, bottom = rect
    return image[y:bottom, x:right]


def geometry(value):
    background, piece = box(value["background"]), box(value["piece"])
    bx, by, br, bb = background
    px, py, pr, pb = piece
    if not (300 <= br - bx <= 660 and abs(br - bx - 2 * (bb - by)) <= 4
            and bx <= px < pr <= br and by <= py < pb <= bb
            and 32 <= pr - px <= (br - bx) / 3 and 32 <= pb - py <= (bb - by) * .7):
        raise Reject("invalid_geometry")
    return background, piece


def unchanged(before, after, initial, moved):
    background, piece = geometry(initial)
    new_background, new_piece = geometry(moved)
    if (background != new_background or piece[1::2] != new_piece[1::2]
            or piece[2] - piece[0] != new_piece[2] - new_piece[0]):
        raise Reject("layout_changed")
    delta = np.max(np.abs(crop(before, background).astype(np.int16)
                          - crop(after, background).astype(np.int16)), axis=2)
    valid = np.ones(delta.shape, dtype=bool)
    bx, by, br, bb = background
    for x, y, right, bottom in (piece, new_piece):
        valid[max(0, y - by - 4):min(bb - by, bottom - by + 4),
              max(0, x - bx - 4):min(br - bx, right - bx + 4)] = False
    if valid.mean() < .35 or np.mean(delta[valid] > 5) > .002:
        raise Reject("challenge_changed")


def silhouette(before, after, piece):
    delta = np.max(np.abs(crop(before, piece).astype(np.int16)
                          - crop(after, piece).astype(np.int16)), axis=2)
    mask = (delta > 9).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, components, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count < 2:
        raise Reject("piece_not_visible")
    index = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    if stats[index, cv2.CC_STAT_AREA] < np.count_nonzero(mask) * .85:
        raise Reject("piece_mask_ambiguous")
    component = (components == index).astype(np.uint8) * 255
    contours, _ = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    mask[:] = 0
    cv2.drawContours(mask, contours, -1, 255, cv2.FILLED)
    if not .30 <= np.mean(mask > 0) <= .94:
        raise Reject("unsupported_piece_shape")
    return mask


def ncc_scores(windows, template, mask):
    target = template[mask].astype(np.float32)
    values = windows[:, mask].astype(np.float32)
    target -= target.mean()
    values -= values.mean(axis=1, keepdims=True)
    denominator = np.sqrt(np.sum(values * values, axis=1) * np.sum(target * target))
    return np.divide(values @ target, denominator, out=np.zeros(len(values), np.float32), where=denominator > 1)


def locate(image, anchors) -> dict:
    """Measure picture edges when Compose flattens non-semantic containers.

    Only the exact beta layout is supported: centered dialog, piece at x=0,
    2:1 picture, 36dp track. We require all four visible image borders and a
    unique vertical placement; title/icon anchors alone are not sufficient.
    """
    piece, thumb, title, caption = (box(anchors[k]) for k in ("piece", "thumb", "title", "caption"))
    left = piece[0]
    right = 720 - left
    width, height = right - left, (right - left) // 2
    hx, hy = (thumb[0] + thumb[2]) // 2, (thumb[1] + thumb[3]) // 2
    track = [left, hy - 36, right, hy + 36]
    if not (300 <= width <= 640 and 20 <= hx - left <= 56
            and abs((title[0] + title[2]) / 2 - 360) <= 8
            and abs((caption[0] + caption[2]) / 2 - 360) <= 8
            and abs((caption[1] + caption[3]) / 2 - hy) <= 4):
        raise Reject("visual_anchors_unsupported")
    first = max(title[3] + 4, piece[3] - height, track[1] - 80 - height)
    last = min(piece[1], track[1] - 8 - height)
    if first > last or first < 5 or track[3] > 1280:
        raise Reject("picture_borders_missing")
    pixels = image.astype(np.int16)
    candidates = []
    for top in range(first, last + 1):
        bottom = top + height
        differences = (
            pixels[top + 2, left + 8:right - 8] - pixels[top - 3, left + 8:right - 8],
            pixels[bottom - 3, left + 8:right - 8] - pixels[bottom + 2, left + 8:right - 8],
            pixels[top + 8:bottom - 8, left + 2] - pixels[top + 8:bottom - 8, left - 3],
            pixels[top + 8:bottom - 8, right - 3] - pixels[top + 8:bottom - 8, right + 2],
        )
        supports = [float(np.mean(np.max(np.abs(d), axis=1) > 22)) for d in differences]
        candidates.append((float(np.mean(supports)), min(supports), top))
    best = max(candidates)
    rivals = [score for score, _minimum, top in candidates if abs(top - best[2]) > 8]
    if best[0] < .75 or best[1] < .55 or (rivals and best[0] - max(rivals) < .10):
        raise Reject("picture_borders_ambiguous")
    return {"ok": True, "geometry": {"background": [left, best[2], right, best[2] + height],
                                       "piece": list(piece), "thumb": list(thumb), "track": track}}


def solve(before, after, initial, moved) -> dict:
    unchanged(before, after, initial, moved)
    background, piece = geometry(initial)
    _, moved_piece = geometry(moved)
    bx, by, br, _ = background
    px, py, pr, pb = piece
    width, height = pr - px, pb - py
    if abs(px - bx) > 2 or moved_piece[0] - px < width + 4:
        raise Reject("calibration_incomplete")
    mask = silhouette(before, after, piece)
    interior = cv2.erode(mask, np.ones((7, 7), np.uint8)) > 0
    boundary = cv2.morphologyEx(mask, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8)) > 0
    if np.count_nonzero(interior) < 180 or np.count_nonzero(boundary) < 80:
        raise Reject("piece_mask_too_small")
    gray = cv2.cvtColor(before, cv2.COLOR_RGB2GRAY)
    template = crop(gray, piece)
    band = gray[py:pb, bx:br]
    windows = np.lib.stride_tricks.sliding_window_view(band, (height, width))[0]
    textures = ncc_scores(windows, template, interior)

    picture = crop(gray, background)
    edges = cv2.Canny(picture, 45, 110)
    distance = cv2.distanceTransform(255 - edges, cv2.DIST_L2, 3)
    support = np.exp(-(distance * distance) / 4.5)
    edge_windows = np.lib.stride_tricks.sliding_window_view(support[py - by:pb - by], (height, width))[0]
    outlines = edge_windows[:, boundary].mean(axis=1)
    # Compare with distant peaks too: the best of many poor matches is NOT proof.
    scores = .65 * np.maximum(textures, 0) + .35 * outlines
    first = width + 8
    if first >= len(scores) - 4:
        raise Reject("search_area_too_small")
    scores[:first] = -1
    best = int(np.argmax(scores))
    exclusion = max(6, width // 6)
    others = scores.copy()
    others[max(first, best - exclusion):best + exclusion + 1] = -1
    margin = float(scores[best] - others.max())
    confidence = float(scores[best])
    method = "masked_texture_and_outline"
    accepted = (template[interior].std() >= 8 and textures[best] >= .88
                and outlines[best] >= .55 and confidence >= .78 and margin >= .10)

    if not accepted:
        # Opaque cut-outs preserve no texture. Only a unique, strong silhouette
        # with a dark, low-variance interior can use the contour-only path.
        shape_scores = outlines.copy()
        shape_scores[:first] = -1
        shape_best = int(np.argmax(shape_scores))
        rivals = shape_scores.copy()
        rivals[max(first, shape_best - exclusion):shape_best + exclusion + 1] = -1
        shape_margin = float(shape_scores[shape_best] - rivals.max())
        candidate = windows[shape_best]
        outer = cv2.dilate(mask, np.ones((5, 5), np.uint8)) > 0
        ring = outer & (mask == 0)
        dark_contrast = (float(candidate[ring].mean() - candidate[interior].mean())
                         if np.count_nonzero(ring) > 40 else 0)
        if (shape_scores[shape_best] >= .88 and shape_margin >= .10
                and candidate[interior].std() < 14 and dark_contrast >= 22):
            best, confidence, margin = shape_best, float(shape_scores[shape_best]), shape_margin
            method, accepted = "opaque_outline", True
    if not accepted:
        raise Reject("low_confidence_or_ambiguous")
    if best >= len(scores) - 3:
        raise Reject("target_at_boundary")
    return {"ok": True, "offset": best, "confidence": round(confidence, 4),
            "margin": round(margin, 4), "method": method}


def handle(request: dict) -> dict:
    before = decode(request["before"])
    if request["op"] == "locate":
        return locate(before, request["anchors"])
    initial = request["initial"]
    background, _ = geometry(initial)
    if request["op"] == "inspect":
        roi = crop(before, background)
        if roi.std() < 10:
            raise Reject("image_not_loaded")
        fingerprint = hashlib.sha256((roi // 4).tobytes()).hexdigest()
        return {"ok": True, "fingerprint": fingerprint}
    after = decode(request["after"])
    moved = request["moved"]
    if request["op"] == "solve":
        return solve(before, after, initial, moved)
    if request["op"] == "stable":
        unchanged(before, after, initial, moved)
        return {"ok": True}
    raise Reject("invalid_operation")


def main():
    if sys.argv[1:] == ["--self-check"]:
        print(json.dumps({"ok": True, "opencv": cv2.__version__, "numpy": np.__version__}))
        return
    try:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise Reject("request_too_large")
        result = handle(json.loads(raw))
    except Reject as exc:
        result = {"ok": False, "reason": str(exc)}
    except Exception:
        result = {"ok": False, "reason": "invalid_input_or_vision_error"}
    print(json.dumps(result, separators=(",", ":")))


if __name__ == "__main__":
    main()
