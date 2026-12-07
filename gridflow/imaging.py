"""Image statistics, tone matching and cropping.

All colour maths is done in CIE L*a*b* so that "match the grid" means matching
perceived brightness (L), the green-red axis (a) and the blue-yellow axis (b).
"""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageOps

Profile = Dict[str, object]

ANALYSIS_SIZE = 256  # images are downscaled to this on the long side for stats


# --------------------------------------------------------------------------- colour spaces

def _srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


_M_RGB2XYZ = np.array(
    [[0.4124564, 0.3575761, 0.1804375],
     [0.2126729, 0.7151522, 0.0721750],
     [0.0193339, 0.1191920, 0.9503041]]
)
_M_XYZ2RGB = np.linalg.inv(_M_RGB2XYZ)
_WHITE = np.array([0.95047, 1.0, 1.08883])


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """rgb: float array (..., 3) in 0..1 -> lab (..., 3), L in 0..100."""
    lin = _srgb_to_linear(np.asarray(rgb, dtype=np.float64))
    # Some BLAS backends (e.g. macOS Accelerate) raise spurious FP-flag warnings
    # from matmul even when the result is exact; silence them locally.
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        xyz = lin @ _M_RGB2XYZ.T / _WHITE
    eps, kappa = 216 / 24389, 24389 / 27
    f = np.where(xyz > eps, np.cbrt(xyz), (kappa * xyz + 16) / 116)
    L = 116 * f[..., 1] - 16
    a = 500 * (f[..., 0] - f[..., 1])
    b = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1)


def lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    lab = np.asarray(lab, dtype=np.float64)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16) / 116
    fx = fy + a / 500
    fz = fy - b / 200
    eps, kappa = 216 / 24389, 24389 / 27
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f ** 3 > eps, f ** 3, (116 * f - 16) / kappa) * _WHITE
    with np.errstate(divide="ignore", over="ignore", invalid="ignore"):
        lin = xyz @ _M_XYZ2RGB.T
    return _linear_to_srgb(lin)


# --------------------------------------------------------------------------- loading

def load_image(path: str) -> Image.Image:
    img = Image.open(path)
    icc = img.info.get("icc_profile")      # e.g. Display P3 on iPhone photos — keep it
    img = ImageOps.exif_transpose(img).convert("RGB")
    if icc:
        img.info["icc_profile"] = icc
    return img


def thumbnail_array(img: Image.Image, size: int = ANALYSIS_SIZE) -> np.ndarray:
    small = img.copy()
    small.thumbnail((size, size))
    return np.asarray(small, dtype=np.float32) / 255.0


# --------------------------------------------------------------------------- statistics

HUE_BINS = 12


def _hue_histogram(rgb: np.ndarray, sat_floor: float = 0.12) -> np.ndarray:
    """Saturation-weighted hue histogram (12 bins). Grey pixels barely count."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = rgb.max(axis=-1)
    mn = rgb.min(axis=-1)
    delta = mx - mn
    sat = np.where(mx > 0, delta / np.maximum(mx, 1e-6), 0)
    hue = np.zeros_like(mx)
    nz = delta > 1e-6
    rm, gm, bm = (mx == r) & nz, (mx == g) & nz & (mx != r), (mx == b) & nz & (mx != r) & (mx != g)
    hue[rm] = ((g - b)[rm] / delta[rm]) % 6
    hue[gm] = ((b - r)[gm] / delta[gm]) + 2
    hue[bm] = ((r - g)[bm] / delta[bm]) + 4
    hue = hue / 6.0  # 0..1
    weights = np.where(sat > sat_floor, sat, 0.0)
    hist, _ = np.histogram(hue.ravel(), bins=HUE_BINS, range=(0, 1), weights=weights.ravel())
    total = hist.sum()
    return hist / total if total > 0 else np.full(HUE_BINS, 1.0 / HUE_BINS)


def _palette(rgb: np.ndarray, k: int = 5, iters: int = 12) -> List[Tuple[str, float]]:
    """Tiny k-means in Lab for a dominant palette. Returns [(hex, share)] sorted by share."""
    pixels = rgb.reshape(-1, 3)
    if pixels.shape[0] > 6000:
        idx = np.random.default_rng(0).choice(pixels.shape[0], 6000, replace=False)
        pixels = pixels[idx]
    lab = rgb_to_lab(pixels)
    # init with quantiles along L to be deterministic
    order = np.argsort(lab[:, 0])
    centers = lab[order[np.linspace(0, len(order) - 1, k).astype(int)]]
    for _ in range(iters):
        d = ((lab[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
        labels = d.argmin(1)
        for i in range(k):
            m = labels == i
            if m.any():
                centers[i] = lab[m].mean(0)
    d = ((lab[:, None, :] - centers[None, :, :]) ** 2).sum(-1)
    labels = d.argmin(1)
    shares = np.bincount(labels, minlength=k) / len(labels)
    rgbc = np.clip(lab_to_rgb(centers) * 255, 0, 255).astype(int)
    out = [("#%02x%02x%02x" % tuple(c), float(s)) for c, s in zip(rgbc, shares)]
    out.sort(key=lambda t: -t[1])
    return out


def analyze(img: Image.Image) -> Profile:
    """Compute a colour profile for an image."""
    rgb = thumbnail_array(img)
    lab = rgb_to_lab(rgb)
    mean = lab.reshape(-1, 3).mean(0)
    std = lab.reshape(-1, 3).std(0) + 1e-6
    chroma = np.sqrt(lab[..., 1] ** 2 + lab[..., 2] ** 2)
    hist = _hue_histogram(rgb)
    w, h = img.size
    return {
        "lab_mean": [float(x) for x in mean],
        "lab_std": [float(x) for x in std],
        "brightness": float(mean[0]),            # 0..100
        "contrast": float(std[0]),               # std of L
        "warmth": float(mean[2]),                # +yellow / -blue
        "tint": float(mean[1]),                  # +red / -green
        "saturation": float(chroma.mean()),      # mean chroma
        "hue_hist": [float(x) for x in hist],
        "palette": _palette(rgb),
        "orientation": "portrait" if h > w else ("landscape" if w > h else "square"),
        "size": [w, h],
    }


def average_profile(profiles: Sequence[Profile], weights: Optional[Sequence[float]] = None) -> Optional[Profile]:
    """Weighted average of several profiles; used for the grid's target look."""
    profiles = [p for p in profiles if p]
    if not profiles:
        return None
    if weights is None:
        weights = [1.0] * len(profiles)
    w = np.asarray(weights, dtype=float)
    w = w / w.sum()

    def avg(key):
        return (np.asarray([p[key] for p in profiles], dtype=float) * w[:, None]).sum(0)

    mean = avg("lab_mean")
    std = avg("lab_std")
    hist = avg("hue_hist")
    hist = hist / hist.sum()
    # merge palettes: take every colour, weight shares, keep top 6
    pal: Dict[str, float] = {}
    for p, wi in zip(profiles, w):
        for hexc, share in p["palette"]:
            pal[hexc] = pal.get(hexc, 0) + share * wi
    palette = sorted(pal.items(), key=lambda t: -t[1])[:6]
    return {
        "lab_mean": [float(x) for x in mean],
        "lab_std": [float(x) for x in std],
        "brightness": float(mean[0]),
        "contrast": float(std[0]),
        "warmth": float(mean[2]),
        "tint": float(mean[1]),
        "saturation": float(np.mean([p["saturation"] for p in profiles])),
        "hue_hist": [float(x) for x in hist],
        "palette": palette,
        "count": len(profiles),
    }


# --------------------------------------------------------------------------- distance

def _circular_hist_distance(h1: np.ndarray, h2: np.ndarray) -> float:
    """Earth-mover-like distance between two circular hue histograms (0..1)."""
    n = len(h1)
    best = math.inf
    for shift in range(n):  # circular 1D EMD: min over the cut point
        c1 = np.cumsum(np.roll(h1, shift))
        c2 = np.cumsum(np.roll(h2, shift))
        best = min(best, float(np.abs(c1 - c2).sum()))
    return best / (n / 2)


def distance(p: Profile, q: Profile) -> float:
    """How visually different two images feel. ~0 identical, ~1 very different.

    Combines mean colour (Lab), overall brightness/contrast, saturation and the
    hue palette distribution. Hue matters a lot: sea -> sea is close, sea -> autumn is far.
    """
    pm, qm = np.asarray(p["lab_mean"]), np.asarray(q["lab_mean"])
    d_lab = float(np.linalg.norm(pm - qm)) / 60.0
    d_contrast = abs(p["contrast"] - q["contrast"]) / 30.0
    d_sat = abs(p["saturation"] - q["saturation"]) / 40.0
    d_hue = _circular_hist_distance(np.asarray(p["hue_hist"]), np.asarray(q["hue_hist"]))
    # saturated images make hue more important; grey ones less
    sat_weight = min(1.0, (p["saturation"] + q["saturation"]) / 40.0)
    return 0.40 * d_lab + 0.15 * d_contrast + 0.10 * d_sat + (0.35 * sat_weight + 0.1) * d_hue


# --------------------------------------------------------------------------- tone matching

MAX_SHIFT_L = 10.0   # max lightness (exposure) shift at full strength (0..100 scale)
EXPOSURE_PULL = 0.55 # fraction of the lightness gap we actually close (keeps each photo's own exposure)
MAX_SHIFT_AB = 5.0   # max white-balance shift on each colour axis at full strength
WB_FACTOR = 0.5      # colour-cast matching is gentler than exposure matching
CAST_PROTECT = 32.0  # the more colourful a photo already is, the less its cast is shifted
CHROMA_BOOST_CAP = 1.4  # how much vibrancy may be restored/added (per pixel)

FILTERS: Dict[str, Dict[str, float]] = {
    # name: offsets applied after matching. dL, da, db, chroma multiplier, contrast multiplier
    "none":   {"dL": 0, "da": 0, "db": 0, "chroma": 1.0, "contrast": 1.0},
    "warm":   {"dL": 1, "da": 2, "db": 7, "chroma": 1.05, "contrast": 1.0},
    "cool":   {"dL": 0, "da": -1, "db": -7, "chroma": 1.0, "contrast": 1.0},
    "faded":  {"dL": 5, "da": 0, "db": 1, "chroma": 0.8, "contrast": 0.85},
    "vivid":  {"dL": 0, "da": 0, "db": 0, "chroma": 1.25, "contrast": 1.1},
    "moody":  {"dL": -6, "da": 0, "db": -2, "chroma": 0.9, "contrast": 1.15},
    "mono":   {"dL": 0, "da": 0, "db": 0, "chroma": 0.0, "contrast": 1.05},
}


def tone_match(img: Image.Image, target: Optional[Profile], strength: float = 0.6,
               filter_name: str = "none", match_contrast: bool = True) -> Image.Image:
    """Harmonise a photo with the grid's look, in Lab, blended by `strength`
    (0 = untouched, 1 = fully matched).

    Three independent, bounded moves — never a full statistics transfer, which
    would regress every photo to a dull average:
      * Exposure: pull lightness toward the grid (capped), optional gentle contrast.
      * White balance: shift only the colour cast toward the grid (capped), so a
        blue sea stays blue and a warm street stays warm.
      * Vibrancy: never reduce saturation; restore it if the cast shift lowered it,
        and nudge up toward the grid when the grid is more vivid.
    Only global tone changes: nothing is added, removed or retouched.
    """
    rgb = np.asarray(img, dtype=np.float32) / 255.0
    lab = rgb_to_lab(rgb)
    flat = lab.reshape(-1, 3)
    src_mean = flat.mean(0)
    src_std = flat.std(0) + 1e-6

    out = lab.copy()
    if target is not None and strength > 0:
        tgt_mean = np.asarray(target["lab_mean"], dtype=np.float32)
        tgt_std = np.asarray(target["lab_std"], dtype=np.float32)

        # --- Exposure: nudge lightness toward the grid, gently and capped. ---
        # Only EXPOSURE_PULL of the gap is closed, so a bright photo stays
        # brighter than a dark one instead of everything collapsing to one value.
        dL = np.clip(strength * EXPOSURE_PULL * (tgt_mean[0] - src_mean[0]),
                     -MAX_SHIFT_L * strength, MAX_SHIFT_L * strength)
        if match_contrast:
            # Only ever ADD contrast toward a punchier grid; never compress, which
            # was flattening photos and reading as "dull".
            rL = float(np.clip(tgt_std[0] / src_std[0], 1.0, 1.25))
            Lscale = 1 + strength * 0.5 * (rL - 1)
        else:
            Lscale = 1.0
        out[..., 0] = (lab[..., 0] - src_mean[0]) * Lscale + src_mean[0] + dL

        # --- White balance: align the colour cast toward the grid, gently. ---
        # The shift is scaled down the more colourful the photo already is, so a
        # vivid blue sky or teal lagoon barely moves while a flat, neutral photo
        # gets more harmonising.
        a, b = lab[..., 1], lab[..., 2]
        old_c = np.sqrt(a * a + b * b)                      # per-pixel chroma before
        src_chroma = float(old_c.mean())
        sat_guard = float(np.clip(1.0 - src_chroma / CAST_PROTECT, 0.25, 1.0))
        cap_ab = MAX_SHIFT_AB * strength
        da = np.clip(WB_FACTOR * strength * sat_guard * (tgt_mean[1] - src_mean[1]), -cap_ab, cap_ab)
        db = np.clip(WB_FACTOR * strength * sat_guard * (tgt_mean[2] - src_mean[2]), -cap_ab, cap_ab)
        na, nb = a + da, b + db

        # --- Per-pixel vibrancy floor: tone-matching must never make ANY region
        # duller than it was. Where the cast shift reduced a pixel's chroma, scale
        # it back to its original magnitude (keeping the new, harmonised hue). This
        # is what stops the washed-out skies: the hue nudges, the colour stays. ---
        new_c = np.sqrt(na * na + nb * nb) + 1e-6
        r = np.clip(old_c / new_c, 1.0, CHROMA_BOOST_CAP)
        na *= r; nb *= r

        # --- Then a gentle, uniform lift toward the grid when the grid as a whole
        # is more vivid than this photo (adds punch; never removes it). ---
        tgt_chroma = float(target.get("saturation", src_chroma))
        if tgt_chroma > src_chroma:
            boost = float(min(1.0 + strength * 0.5 * (tgt_chroma - src_chroma) / max(src_chroma, 1.0),
                              CHROMA_BOOST_CAP))
            na *= boost; nb *= boost

        out[..., 1] = na
        out[..., 2] = nb

    f = FILTERS.get(filter_name, FILTERS["none"])
    if f is not FILTERS["none"]:
        L = out[..., 0]
        Lm = L.mean()
        out[..., 0] = (L - Lm) * f["contrast"] + Lm + f["dL"]
        out[..., 1] = out[..., 1] * f["chroma"] + f["da"]
        out[..., 2] = out[..., 2] * f["chroma"] + f["db"]

    out[..., 0] = np.clip(out[..., 0], 0, 100)
    rgb_out = lab_to_rgb(out)
    return Image.fromarray((np.clip(rgb_out, 0, 1) * 255 + 0.5).astype(np.uint8))


# --------------------------------------------------------------------------- cropping

def parse_ratio(text: str) -> Optional[float]:
    """'4:5' -> 0.8 (width / height). 'original' -> None."""
    if not text or text == "original":
        return None
    w, h = text.split(":")
    return float(w) / float(h)


def crop_to_ratio(img: Image.Image, ratio: Optional[float], focus: Tuple[float, float] = (0.5, 0.5)) -> Image.Image:
    """Centre-ish crop to width/height = ratio. focus is the (x, y) fraction kept centred."""
    if ratio is None:
        return img
    w, h = img.size
    cur = w / h
    if abs(cur - ratio) < 1e-3:
        return img
    if cur > ratio:  # too wide
        nw = int(round(h * ratio))
        left = int(round((w - nw) * focus[0]))
        return img.crop((left, 0, left + nw, h))
    nh = int(round(w / ratio))
    top = int(round((h - nh) * focus[1]))
    return img.crop((0, top, w, top + nh))


def resize_max(img: Image.Image, max_side: int) -> Image.Image:
    if max(img.size) <= max_side:
        return img
    img = img.copy()
    img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img
