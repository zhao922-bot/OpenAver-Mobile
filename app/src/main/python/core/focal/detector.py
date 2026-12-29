"""Faithful port of MetaTube detector + selection + crop.

Ported from archives/metatube-sdk-go/detector/{detector.go,compute.go},
detector/internal/{geomath,position}, common/cluster, imageutil/crop.go.

Selection is NOT "biggest face": each detection is weighted by Scale*Q,
projected onto the cropped axis, grouped within 0.05 distance, and the
strongest group's weighted-average position is returned.
"""
import ctypes
import math
from contextlib import ExitStack
import os
import sys
import threading

from PIL import Image

from core.logger import get_logger

from .pigo import Pigo, rgb_to_grayscale

logger = get_logger(__name__)

# detector.go constants
MAX_IMAGE_WIDTH = 650
MIN_FACE_SIZE = 20
MAX_FACE_SIZE = MAX_IMAGE_WIDTH * 0.8   # 520
SHIFT_FACTOR = 0.10
SCALE_FACTOR = 1.08
CLUSTER_TOLERANCE = 0.05                # compute.go

# Canonical product work-width the background worker feeds detect_focal
# (CD-98a-10, T2 bench 2026-07-13): 650 kept. Narrower widths (256/384/512)
# diverged from the P0 owner-validated 650 focal on 3/4 uncensored covers
# (consistency 1-2/4; 256 missed a face); speed gain (0.33-1.35s vs ~2.2s)
# didn't justify the lost hit quality. ~2.2s/img on a background single
# worker is within spec A.5's accepted ~3s. See TASK-98a-T2.md.
WORK_WIDTH = MAX_IMAGE_WIDTH            # 650

# advanced multi-angle scan (detector.go)
_FIXED_ANGLES = [0.00, 0.13, 0.87]      # pigo internal rotation (radians frac)
_ROTATED_ANGLES = [0.0, 90.0, 270.0]    # physical image rotation (degrees)

# cascade is packaged alongside this module (core/focal/facefinder), unlike
# the harness which read it from the harness/ dir one level up.
_CASCADE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'facefinder')

_classifier = None


_lib = None
_lib_lock = threading.Lock()


def _get_lib():
    """Load the Android NDK pigo accelerator on demand."""
    global _lib
    lib = _lib
    if lib is not None:
        return lib
    with _lib_lock:
        if _lib is None:
            lib_path = os.environ.get('OPENAVER_NATIVE_LIB') or os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.abspath(__file__)
                )))),
                'lib', 'libopenaver_mobile.so',
            )
            loaded = ctypes.CDLL(lib_path)
            loaded.openaver_focal_detect.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_char_p, ctypes.POINTER(ctypes.c_float),
            ]
            loaded.openaver_focal_detect.restype = ctypes.c_int
            loaded.openaver_focal_detect_timed.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(ctypes.c_float),
            ]
            loaded.openaver_focal_detect_timed.restype = ctypes.c_int
            if hasattr(loaded, 'openaver_portrait_count'):
                loaded.openaver_portrait_count.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_char_p,
                ]
                loaded.openaver_portrait_count.restype = ctypes.c_int
            if hasattr(loaded, 'openaver_focal_detect_timed_ratio'):
                loaded.openaver_focal_detect_timed_ratio.argtypes = [
                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_char_p, ctypes.c_int, ctypes.c_float,
                    ctypes.POINTER(ctypes.c_float),
                ]
                loaded.openaver_focal_detect_timed_ratio.restype = ctypes.c_int
            _lib = loaded
        return _lib


def _cascade_path():
    configured = os.environ.get('OPENAVER_CASCADE_PATH')
    if configured and os.path.isfile(configured):
        return configured
    return _CASCADE_PATH


def _get_classifier():
    global _classifier
    if _classifier is None:
        with open(_CASCADE_PATH, 'rb') as f:
            _classifier = Pigo().unpack(f.read())
    return _classifier


def _make_cascade_params(pixels, rows, cols):
    return {
        'pixels': pixels, 'rows': rows, 'cols': cols, 'dim': cols,
        'min': MIN_FACE_SIZE, 'max': int(MAX_FACE_SIZE),
        'shift': SHIFT_FACTOR, 'scale': SCALE_FACTOR,
    }


def detect_faces(img, angles=None):
    """detector.go DetectFaces: single param-set, one or more pigo angles."""
    if angles is None:
        angles = [0.0]
    pg = _get_classifier()
    pixels, w, h = rgb_to_grayscale(img)
    cp = _make_cascade_params(pixels, h, w)
    faces = []
    for a in angles:
        faces.extend(pg.run_cascade(cp, a))
    return faces


def _native_detect_focal_status(img, timeout_ms=0, ratio=0.71):
    """Return (focal, status) for an already-resized RGB image."""
    rgb = img.convert('RGB')
    width, height = rgb.size
    data = rgb.tobytes()
    pixel_buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    out = (ctypes.c_float * 2)()
    lib = _get_lib()
    effective_ratio = float(ratio) if ratio is not None and math.isfinite(ratio) and ratio > 0 else 0.71
    try:
        found = lib.openaver_focal_detect_timed_ratio(
            pixel_buffer,
            width,
            height,
            MIN_FACE_SIZE,
            os.fsencode(_cascade_path()),
            max(0, int(timeout_ms)),
            effective_ratio,
            out,
        )
    except AttributeError:
        try:
            found = lib.openaver_focal_detect_timed(
                pixel_buffer,
                width,
                height,
                MIN_FACE_SIZE,
                os.fsencode(_cascade_path()),
                max(0, int(timeout_ms)),
                out,
            )
        except AttributeError:
            found = lib.openaver_focal_detect(
                pixel_buffer,
                width,
                height,
                MIN_FACE_SIZE,
                os.fsencode(_cascade_path()),
                out,
            )
    if found == -2:
        return None, "timeout"
    if found <= 0:
        return None, "no_face" if found == 0 else "failed"
    x, y = float(out[0]), float(out[1])
    if not (math.isfinite(x) and math.isfinite(y)):
        return None, "failed"
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None, "failed"
    return (x, y), "found"


def _native_detect_focal(img, timeout_ms=0):
    """Return the native focal centroid for an already-resized RGB image."""
    focal, _status = _native_detect_focal_status(img, timeout_ms)
    return focal


def check_portrait(thumb):
    """Count plausible faces on-device. This never compares identities."""
    try:
        if thumb.mode != "RGB":
            thumb = thumb.convert("RGB")
        count = _get_lib().openaver_portrait_count(
            thumb.tobytes(), thumb.width, thumb.height, os.fsencode(_cascade_path()))
    except (AttributeError, OSError):
        return "unchecked"
    return {0: "none", 1: "single", 2: "multiple"}.get(count, "unchecked")


def native_focal_status():
    """Exercise the native entry point so health is not just a load check."""
    try:
        lib = _get_lib()
        path = _cascade_path()
        if not os.path.isfile(path):
            return "cascade_missing"
        out = (ctypes.c_float * 2)()
        probe = (ctypes.c_ubyte * 3)(0, 0, 0)
        res = lib.openaver_focal_detect(
            probe, 1, 1, MIN_FACE_SIZE, os.fsencode(path), out
        )
        return "unavailable" if isinstance(res, int) and res < 0 else "loaded"
    except Exception:
        logger.warning("native focal health check failed", exc_info=True)
        return "unavailable"


def _rotate_point(x, y, width, height, angle_deg):
    """Port of geomath.RotatePoint (maps a point back after image rotation)."""
    if width <= 0 or height <= 0:
        return 0, 0
    rad = angle_deg * math.pi / 180.0
    cos_v = math.cos(rad)
    sin_v = math.sin(rad)

    def rot(px, py):
        return px * cos_v + py * sin_v, -px * sin_v + py * cos_v

    w = float(width - 1)
    h = float(height - 1)
    corners = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
    rx0, ry0 = rot(*corners[0])
    min_x = max_x = rx0
    min_y = max_y = ry0
    for cx, cy in corners[1:]:
        rx, ry = rot(cx, cy)
        min_x = min(min_x, rx); max_x = max(max_x, rx)
        min_y = min(min_y, ry); max_y = max(max_y, ry)
    new_w = int(round(max_x - min_x + 1))
    new_h = int(round(max_y - min_y + 1))
    rx, ry = rot(float(x), float(y))
    ix = int(round(rx - min_x))
    iy = int(round(ry - min_y))
    if ix < 0:
        ix = 0
    elif ix >= new_w:
        ix = new_w - 1
    if iy < 0:
        iy = 0
    elif iy >= new_h:
        iy = new_h - 1
    return ix, iy


def detect_faces_with_rotation(img, rotated_angle, angles):
    """detector.go DetectFacesWithRotation."""
    orig_w, orig_h = img.size
    if rotated_angle == 0:
        return detect_faces(img, angles)
    # PIL rotate is counter-clockwise for positive angles, matching imaging.Rotate.
    rotated = img.rotate(rotated_angle, expand=True)
    faces = detect_faces(rotated, angles)
    inv_angle = (360 - rotated_angle) % 360
    rw, rh = rotated.size
    out = []
    for (row, col, scale, q) in faces:
        x, y = _rotate_point(col, row, rw, rh, inv_angle)
        x = max(min(x, orig_w), 0)
        y = max(min(y, orig_h), 0)
        out.append((y, x, scale, q))  # keep (row, col, scale, q)
    return out


def detect_faces_with_multi_angles(img):
    """detector.go DetectFacesWithMultiAngles: 3 rotations x 3 pigo angles."""
    faces = []
    for ra in _ROTATED_ANGLES:
        faces.extend(detect_faces_with_rotation(img, ra, _FIXED_ANGLES))
    return faces


# --- selection (compute.go) ------------------------------------------------

def _dominant_axis_by_ratio(width, height, ratio):
    """compute.go dominantAxisByRatio: 0=X, 1=Y."""
    if int(height * ratio) < width:
        return 0
    return 1


class _UnionFind:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def _cluster_and_select(width, height, faces, axis):
    """compute.go clusterFaceVectors + getDominantVector.

    Returns (pos, found). pos is a single ratio on the dominant axis."""
    if not faces:
        return 0.0, False
    # weighted vectors projected onto the dominant axis
    positions = []
    weights = []
    for (row, col, scale, q) in faces:
        if axis == 0:
            pos = col / width
        else:
            pos = row / height
        positions.append(pos)
        weights.append(float(scale) * float(q))

    n = len(positions)
    uf = _UnionFind(n)
    for i in range(n):
        for j in range(i + 1, n):
            if abs(positions[i] - positions[j]) <= CLUSTER_TOLERANCE:
                uf.union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    # sort groups by total weight (descending); take strongest
    group_list = list(groups.values())
    group_list.sort(key=lambda members: sum(weights[m] for m in members), reverse=True)
    best = group_list[0]

    total_w = sum(weights[m] for m in best)
    if total_w <= 0:
        return 0.0, False
    pos = sum(positions[m] * weights[m] for m in best) / total_w
    return pos, True


def _cluster_and_select_2d(width, height, faces, axis):
    """2D extension of _cluster_and_select (CD-98a-4).

    Reuses the exact clustering/group-selection of _cluster_and_select
    (dominant-axis projection -> 0.05 union-find clustering -> strongest
    group by summed Scale*Q weight). For the winning group, computes the
    weighted-average centroid on BOTH axes (x = col/width, y = row/height)
    instead of only the dominant axis.

    Returns (x_ratio, y_ratio) or None (no faces / degenerate zero-weight
    group). The x component equals _cluster_and_select's value when
    axis == 0, and the y component equals it when axis == 1 — 2D selection
    does not change which group is chosen, only which axes are averaged.
    """
    if not faces:
        return None

    positions = []   # dominant-axis projection, used only for clustering
    xs = []
    ys = []
    weights = []
    for (row, col, scale, q) in faces:
        pos = col / width if axis == 0 else row / height
        positions.append(pos)
        xs.append(col / width)
        ys.append(row / height)
        weights.append(float(scale) * float(q))

    n = len(positions)
    uf = _UnionFind(n)
    for i in range(n):
        for j in range(i + 1, n):
            if abs(positions[i] - positions[j]) <= CLUSTER_TOLERANCE:
                uf.union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(uf.find(i), []).append(i)

    group_list = list(groups.values())
    group_list.sort(key=lambda members: sum(weights[m] for m in members), reverse=True)
    best = group_list[0]

    total_w = sum(weights[m] for m in best)
    if total_w <= 0:
        return None
    x_ratio = sum(xs[m] * weights[m] for m in best) / total_w
    y_ratio = sum(ys[m] * weights[m] for m in best) / total_w
    return x_ratio, y_ratio


def select_focal_from_boxes(boxes, work_w, work_h, ratio):
    """Map normalized remote face boxes into the local focal clustering path."""
    if not boxes:
        return None
    faces = []
    for box in boxes:
        x, y, w, h, score = box.x, box.y, box.w, box.h, box.score
        col = min(max((x + w / 2) * work_w, 0.0), float(work_w))
        row = min(max((y + h / 2) * work_h, 0.0), float(work_h))
        faces.append((row, col, w * work_w, score))
    axis = _dominant_axis_by_ratio(work_w, work_h, ratio)
    return _cluster_and_select_2d(work_w, work_h, faces, axis)


def find_primary_face_axis_ratio(img, ratio, advanced, work_width=MAX_IMAGE_WIDTH):
    """detector.go FindPrimaryFaceAxisRatio.

    Returns (pos, found, faces, work_img_size, axis). Extra returns are for
    the harness debug overlay (not in the Go signature)."""
    w, h = img.size
    if w > work_width:
        nh = max(1, int(round(work_width * h / w)))
        work = img.resize((work_width, nh), Image.NEAREST)
    else:
        work = img
    ww, wh = work.size

    if advanced:
        faces = detect_faces_with_multi_angles(work)
    else:
        faces = detect_faces(work)

    axis = _dominant_axis_by_ratio(ww, wh, ratio)
    pos, found = _cluster_and_select(ww, wh, faces, axis)
    return pos, found, faces, (ww, wh), axis


def detect_focal_with_status(fs_path, ratio, work_width=MAX_IMAGE_WIDTH,
                             timeout_s=0):
    """Return (focal, status) where status is found/no_face/timeout/failed."""
    try:
        with ExitStack() as stack:
            try:
                img = stack.enter_context(Image.open(fs_path))
            except Image.UnidentifiedImageError:
                if (os.environ.get("OPENAVER_MOBILE") != "1" or
                        not str(fs_path).lower().endswith(".webp")):
                    raise
                from io import BytesIO
                from core.portrait_codec import decoded_webp
                with open(fs_path, "rb") as src:
                    data = src.read(10 * 1024 * 1024 + 1)
                if len(data) > 10 * 1024 * 1024:
                    raise
                working = decoded_webp(data, 50_000_000)
                if not working:
                    raise
                img = stack.enter_context(Image.open(BytesIO(working)))
            w, h = img.size
            if w > work_width:
                nh = max(1, int(round(work_width * h / w)))
                work = img.resize((work_width, nh), Image.NEAREST)
                stack.callback(work.close)
            else:
                work = img
            ww, wh = work.size

            if sys.platform == 'android' or os.environ.get('OPENAVER_FOCAL_NATIVE') == '1':
                timeout_ms = max(0, int(float(timeout_s or 0) * 1000))
                return _native_detect_focal_status(work, timeout_ms, ratio=ratio)

            faces = detect_faces(work)  # single-angle only (CD-98a-2)

            axis = _dominant_axis_by_ratio(ww, wh, ratio)
            focal = _cluster_and_select_2d(ww, wh, faces, axis)
            return focal, "found" if focal is not None else "no_face"
    except Exception as e:
        logger.warning(f"detect_focal failed for {fs_path}: {e}")
        return None, "failed"


def detect_focal(fs_path, ratio, work_width=MAX_IMAGE_WIDTH, timeout_s=0):
    """Product entry point (CD-98a-1/-2/-4): single-angle face detection ->
    2D focal centroid.

    fs_path is a caller-resolved filesystem path (callers own the
    URI -> fs path resolution via core.path_utils; this function never
    touches file:// URIs). Returns (x_ratio, y_ratio) in [0,1]x[0,1], or
    None when no face is found. Never raises — on image-open failure or a
    missing/corrupt cascade it logs a warning and returns None so callers
    fall back to the existing right-crop behavior (load-bearing wall).
    """
    focal, _status = detect_focal_with_status(
        fs_path, ratio, work_width, timeout_s
    )
    if focal is not None:
        return focal
    return None


# --- serde (CD-98a-3: canonical "x,y" 4-decimal string) --------------------

def format_focal(focal):
    """(x, y) tuple -> "x.xxxx,y.xxxx"; None -> ''."""
    if focal is None:
        return ''
    x, y = focal
    return f"{x:.4f},{y:.4f}"


def parse_focal(s):
    """"x.xxxx,y.xxxx" -> (x, y) floats; '' / None / malformed -> None.

    Contract: x and y are ratios in the closed [0,1]x[0,1] unit square
    (inclusive bounds). Defensive: never raises; wrong # of parts,
    non-float, non-finite (nan/inf), or out-of-[0,1]-range -> None.
    Callers read this from persisted DB rows that could be hand-corrupted,
    so any of the above must degrade to "unset" (right-crop fallback)
    rather than leak into crop math / CSS object-position.
    """
    if not s:
        return None
    parts = s.split(',')
    if len(parts) != 2:
        return None
    try:
        x, y = float(parts[0]), float(parts[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    return x, y


# --- crop (imageutil/crop.go) ----------------------------------------------

def crop_image_position(img, ratio, pos):
    """Faithful port of imageutil.CropImagePosition."""
    min_ratio, max_ratio = 1e-2, 1e2
    if ratio < min_ratio or ratio > max_ratio:
        return img
    width, height = img.size
    w, h = width, height
    x, y = 0, 0
    # Mirror the Go control flow exactly (w is reassigned in the condition).
    w = int(height * ratio)
    if w < width:
        x = max(min(int(width * pos) - w // 2, width - w), 0)
    else:
        h = int(width / ratio)
        if h < height:
            y = max(min(int(height * pos) - h // 2, height - h), 0)
    # Go's SubImage intersects with image bounds; PIL.crop would pad instead,
    # so clamp the rect to bounds to reproduce the intersection behavior.
    right = min(x + w, width)
    bottom = min(y + h, height)
    return img.crop((x, y, right, bottom))

