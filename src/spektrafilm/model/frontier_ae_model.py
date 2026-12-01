"""Frontier 52-feature auto-exposure model (``NegaAeParam.dat``) -> ``DENSITY`` C (opt-in).

Off by default (``scanner.frontier.auto_exposure_model=False``). It only takes
effect when ``scanner.frontier.auto_exposure`` (the ``DENSITY`` stage) is on;
it then replaces the manual ``ae_correction`` with the model's ``C``.

Spec: ``AUTO_COLOR_AND_AE_FEATURES.md`` §4 and ``AUTO_EXPOSURE.md`` §2-§3 (VM
findings, not in this repo); FdiaSetup ``V2_5_1_09`` ``FUN_1005488c`` (feature
pipeline), ``FUN_10037170`` (subject-weighted mean), ``FUN_1003aba0`` /
``FUN_1003a230`` / ``2cc`` / ``448`` / ``710`` / ``86c`` / ``aa5c`` (model),
``FUN_1003ac10`` (bank-1 residual), ``FUN_10037bac`` (bank-0 thin/flat
correction and ``density_code``). See docs/frontier/evidence.md V30.

``NegaAeParam.dat`` (34,872 bytes, version ``V01R00074``) is Fujifilm data and
is **not shipped**: point ``SPEKTRAFILM_NEGAAEPARAM`` at a copy, or place it at
``src/spektrafilm/data/scanners/frontier_vm/NegaAeParam.dat`` (gitignored).
The subject-weighted mean also reads ``NegaRefParam.dat`` ``+0x228A`` (bin
weights) and ``+0x3B92`` (spatial weights) **[DATA]**.

File layout **[CODE]** + **[DATA]**: header (``V01R00074``), two banks of stride
``0x3F68`` at file ``0x08`` / ``0x3F70`` (``n_feat = 52``; bank 0: 5 prototypes,
6 hidden; bank 1: 3 prototypes, 4 hidden), each with feature index table
(``+0x0C``), means (``+0x1A0``), scales (``+0x4C0``), hidden weights
(``+0x7E0``, stride ``0x50``), prototype centres (``+0x2720``, stride ``0x38``),
output weights (``+0x2950 + p*8 + f*0x38``) and biases (``+0x3F30``); then two
clip tables (``0x7ED8``, stride ``0x4B0``: 100 int32 flags + 100 float64 bounds).

Evaluation **[CODE]** (``FUN_1003aba0`` call order a230 -> 2cc -> 448 -> 710 -> 9c0 -> aa5c)::

    x_i = f[idx_i]                           (features are stored as int32)
    z_i = (x_i - mean_i) / scale_i           (0 if scale_i == 0; from the UNCLIPPED x)
    h_j = sum_i W_ji z_i                     (no bias)
    d_p = sqrt(sum_j (h_j - c_pj)^2)
    xw_i = clamp(x_i, mean_i - bound_i scale_i, mean_i + bound_i scale_i)  (selected bank's clip table)
    out_p = bias_p + sum_i w_pi xw_i         (winsorised RAW features, not z)
    C_bank = ROUND(clamp((2 out_1st + out_2nd) / 3, -100, 100))   (1 prototype -> out_1st)
    bank = 1 iff a face with non-zero weight was found, else 0 (selected, not blended)
    bank 1 residual (0 if f44 > 256 or f3 > 380):
        T = clamp(0.092928825 f38 - 5.913805567, -20, 10)
        r = trunc(T - C); r = min(r, 30); r = -5 if r < -4;  C += r
    bank 0 thin/flat (film-end R != 0 and mean density above base < 257):
        t = hi - lo; s = 100 (t < 257), -(100 t - 46000)/204 (t < 460), else 0
        C += ROUND(-10 s / 100 * 0.5)
    density_code = f34 + 38 + round(4.0448 C)   (frontier_auto_exposure.density_code)

``ROUND`` is x87 ``fistp`` under the default control word (round half to even)
**[CODE]**; the residual's inner rounding is taken as chop (0xC00) per the
findings **[ESTIMATE]** on the control word in force.

Note: because the output layer reads raw (not normalised) features, the
bank-0 model emits ``C = 9.345 + sum_i w_i mean_i = -12.67`` at its own
feature means **[DATA]** + **[CODE]**, not ``+9.3`` as first estimated in
``AUTO_EXPOSURE.md`` (that figure assumed normalised inputs). On the VM file
bank 0's five prototypes share identical output weights and biases, so the
2:1 blend reduces to one linear model there **[DATA]**.

Feature extractor: the definitions of ``f0..f51`` follow the findings §4.3
table (**[CODE]** for the formulas listed there; f0 is never written and is 0).
Parts not traced in the binary are **[ESTIMATE]** and are listed in
:data:`ESTIMATE_NOTES`; the most important are the seed classifier for the
highlight / shadow region-growing masks and the analysis image size.
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from spektrafilm.model import frontier_auto_setup as fas

NEGAAE_ENV = "SPEKTRAFILM_NEGAAEPARAM"
NEGAAE_SIZE = 0x8838                  # 34,872 [DATA]
NEGAAE_VERSION = "V01R00074"          # [DATA]
N_FEATURES = 52                       # [CODE] *(int *)(NegaAe + 8)
BANK_STRIDE = 0x3F68                  # [CODE] FUN_1003a2cc / FUN_1003a710
BANK_BASES = (0x08, 0x08 + 0x3F68)
CLIP_BASE = 0x7ED8                    # [CODE] FUN_1003a710
CLIP_STRIDE = 0x4B0
DEFAULT_AUTO_EXPOSURE_MODEL = False

C_BLEND = (2.0, 1.0)                  # [CODE] 0x10125c40 / 0x10125c38
C_LIMIT = 100.0                       # [CODE] 0x10125c28 / 0x10125c30
RES_A, RES_B = 0.092928825, -5.913805567   # [CODE] 0x10125c60 / 0x10125c68
RES_LO, RES_HI = -20.0, 10.0          # [CODE] 0x10125c50 / 0x10125c48
RES_F44_MAX, RES_F3_MAX = 0x100, 0x17C     # [CODE] residual gate
THIN_MEAN_MAX = 0x101                 # [CODE] FUN_10037bac
THIN_T0, THIN_T1 = 257, 460           # [CODE]
GROW_R = (80, 40)                     # [DATA] NegaRef+0x14 / +0x16 (label 10 / 20)
GROW_VALUE_SPLIT = 0x5DC              # [CODE] 1500
GROW_RESET_PCT = 97                   # [DATA] NegaRef+0x0e
SKIN_RG = (49, 251)                   # [CODE] FUN_10036290, exclusive bounds
SKIN_GB = (-101, 101)
NEIGHBOUR_EDGE = 19                   # [CODE] f13: |delta| > 19
POSITION_MIN_RANGE = 0x33             # [CODE] f5: 50 if range < 0x33
SUBJECT_POS_MIN_SPAN = 50             # [CODE] f43
DEFAULT_F48 = 2                       # [ESTIMATE] (data mean 1.88 in both banks)

ESTIMATE_NOTES = (
    "analysis image: block mean to <= 200 x 200 on the stock-balanced post-FILM_END hub, 5 % crop",
    "percent features are integer count*100//N; centre zone w/5..4w/5, h/5..4h/5 (AWB convention)",
    "region-growing seeds (FUN_1003447c not traced): label 10 = luma >= t90 and Y' > 1500, "
    "label 20 = luma <= t10 and Y' < 1500; growth value plane work+0x72bf8 taken as Y'",
    "masked per-channel P97/P3 (f10/f11) use region A",
    "f36 = subject algorithm over region B; f37 = subject algorithm on the Y' plane",
    "f39 uses 5 columns x 4 rows; 'lower'/'upper' = luma means below/above (hi+lo)/2",
    "f44 = mean base-removed density in codes (channel mean - film end)",
    "f45 without a face = position of the subject mean in [lo, hi]",
    "face path: one face, weight 100 when >= 4 pixels; 0x8B740 = 0x8B73C and 0x8B748 = 0x8B744",
    "f48 = 2 (A+0x1854c semantics untraced; data mean 1.88)",
)


class NegaAeParamNotFoundError(FileNotFoundError):
    pass


@dataclass(frozen=True)
class AeBank:
    n_feat: int
    n_proto: int
    n_hidden: int
    feat_idx: np.ndarray
    mean: np.ndarray
    scale: np.ndarray
    hidden: np.ndarray        # (n_feat, n_hidden)
    centres: np.ndarray       # (n_proto, n_hidden)
    out_w: np.ndarray         # (n_proto, n_feat)
    out_b: np.ndarray         # (n_proto,)


@dataclass(frozen=True)
class AeModel:
    version: str
    banks: tuple              # (AeBank, AeBank)
    clip_flags: np.ndarray    # (2, 100) int
    clip_bounds: np.ndarray   # (2, 100) float


def _data_dir() -> Path:
    from spektrafilm.model.frontier_vm import _data_dir as dd
    return Path(dd())


def resolve_negaae_path(path: str | os.PathLike | None = None) -> Path:
    cands = []
    if path is not None:
        cands.append(Path(path))
    env = os.environ.get(NEGAAE_ENV)
    if env:
        cands.append(Path(env))
    cands.append(_data_dir() / "NegaAeParam.dat")
    for p in cands:
        if p.is_file():
            return p
    raise NegaAeParamNotFoundError(
        "NegaAeParam.dat not found (Fujifilm auto-exposure model, not shipped). "
        f"Set {NEGAAE_ENV} to the file, or place it at {_data_dir() / 'NegaAeParam.dat'}."
    )


def _f64(b, off, n):
    return np.frombuffer(b, dtype="<f8", count=n, offset=off).copy()


def parse_negaae(data: bytes) -> AeModel:
    """Parse NegaAeParam.dat (34,872 bytes) [DATA]; offsets [CODE] (see module docstring)."""
    if len(data) != NEGAAE_SIZE:
        raise ValueError(f"NegaAeParam.dat is {len(data)} bytes, expected {NEGAAE_SIZE}")
    version = data[:12].split(b"\0", 1)[0].decode("ascii", "replace")
    banks = []
    for base in BANK_BASES:
        n_feat, n_proto, n_hidden = struct.unpack_from("<3i", data, base)
        if n_feat != N_FEATURES or not (1 <= n_proto <= 10) or not (1 <= n_hidden <= 10):
            raise ValueError(f"unexpected NegaAeParam bank header {(n_feat, n_proto, n_hidden)}")
        idx = np.frombuffer(data, dtype="<i4", count=n_feat, offset=base + 0x0C).astype(np.int64)
        mean = _f64(data, base + 0x1A0, n_feat)
        scale = _f64(data, base + 0x4C0, n_feat)
        hid = np.array([[struct.unpack_from("<d", data, base + 0x7E0 + f * 0x50 + h * 8)[0]
                         for h in range(n_hidden)] for f in range(n_feat)])
        cen = np.array([[struct.unpack_from("<d", data, base + 0x2720 + p * 0x38 + h * 8)[0]
                         for h in range(n_hidden)] for p in range(n_proto)])
        ow = np.array([[struct.unpack_from("<d", data, base + 0x2950 + p * 8 + f * 0x38)[0]
                        for f in range(n_feat)] for p in range(n_proto)])
        ob = _f64(data, base + 0x3F30, n_proto)
        if np.any(idx < 0) or np.any(idx >= n_feat):
            raise ValueError("feature index outside 0..51")
        banks.append(AeBank(n_feat, n_proto, n_hidden, idx, mean, scale, hid, cen, ow, ob))
    flags = np.zeros((2, 100), dtype=np.int64)
    bounds = np.zeros((2, 100))
    for m in range(2):
        off = CLIP_BASE + m * CLIP_STRIDE
        flags[m] = np.frombuffer(data, dtype="<i4", count=100, offset=off)
        bounds[m] = _f64(data, off + 400, 100)
    return AeModel(version, tuple(banks), flags, bounds)


@lru_cache(maxsize=4)
def _load(resolved: str) -> AeModel:
    return parse_negaae(Path(resolved).read_bytes())


def load_negaae(path: str | os.PathLike | None = None) -> AeModel:
    return _load(str(resolve_negaae_path(path)))


# ----------------------------------------------------------------------------- model evaluation


def evaluate_bank(f, model: AeModel, bank: int) -> dict:
    """One bank: winsorise, normalise, hidden, nearest-two blend [CODE] FUN_1003aba0."""
    b = model.banks[bank]
    x = np.asarray(f, dtype=np.float64)[b.feat_idx]
    fl = model.clip_flags[bank][: b.n_feat] != 0
    k = model.clip_bounds[bank][: b.n_feat]
    lo, hi = b.mean - k * b.scale, b.mean + k * b.scale
    # FUN_1003a230 normalises the *unclipped* raw features; FUN_1003a710 then
    # winsorises the raw copy that only the output layer reads [CODE].
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.where(b.scale != 0, (x - b.mean) / b.scale, 0.0)
    xw = np.where(fl, np.where(x < lo, lo, np.where(x >= hi, hi, x)), x)
    h = z @ b.hidden
    dist = np.sqrt(((b.centres - h[None, :]) ** 2).sum(axis=1))
    out = b.out_b + b.out_w @ xw
    order = np.argsort(dist, kind="stable")
    if b.n_proto == 1:
        blend = out[order[0]]
    else:
        blend = (C_BLEND[0] * out[order[0]] + C_BLEND[1] * out[order[1]]) / (C_BLEND[0] + C_BLEND[1])
    c = float(np.rint(np.clip(blend, -C_LIMIT, C_LIMIT)))
    return {"C": c, "blend": float(blend), "top2": [int(order[0]), int(order[min(1, b.n_proto - 1)])],
            "dist": [float(v) for v in dist], "out": [float(v) for v in out],
            "n_winsorised": int(np.count_nonzero(fl & (xw != x))),
            "z_absmax": float(np.max(np.abs(z)))}


def bank1_residual(c: float, f38: float, f44: float, f3: float) -> int:
    """FUN_1003ac10 [CODE]."""
    if f44 > RES_F44_MAX or f3 > RES_F3_MAX:
        return 0
    t = min(max(RES_A * float(f38) + RES_B, RES_LO), RES_HI)
    r = int(np.trunc(np.trunc(t - c) * 1.0))
    r = min(r, 30)
    if r < -4:
        r = -5
    return r


def bank0_thin_correction(hi: int, lo: int, mean_above_base: float, film_end_r: int) -> int:
    """FUN_10037bac bank-0 thin / flat negative correction (0..-5 C units) [CODE]."""
    if film_end_r == 0 or not (mean_above_base < THIN_MEAN_MAX):
        return 0
    t = int(hi) - int(lo)
    if t < THIN_T0:
        s = 100.0
    elif t < THIN_T1:
        s = -(100.0 * t - 46000.0) / 204.0
    else:
        s = 0.0
    return int(np.rint((-10.0 * s / 100.0) * 0.5))


# ----------------------------------------------------------------------------- feature extractor


def _pct(mask, sel=None) -> int:
    if sel is None:
        n = mask.size
        k = int(np.count_nonzero(mask))
    else:
        n = int(np.count_nonzero(sel))
        k = int(np.count_nonzero(mask & sel))
    return (k * 100) // n if n else 0


def _pos(v, lo, hi, min_range=POSITION_MIN_RANGE) -> int:
    rng = int(hi) - int(lo)
    if rng < min_range:
        return 50
    return int((int(v) - int(lo)) * 100 / rng)


def _imean(a, sel=None) -> int:
    v = a if sel is None else a[sel]
    return int(np.sum(v) // v.size) if v.size else 0


def max_weighted_luma(img) -> np.ndarray:
    """``Y' = (min + 3 mid + 6 max) / 10`` of the sorted RGB [CODE] FUN_10038518 / 100384bc."""
    s = np.sort(np.asarray(img, dtype=np.int64), axis=-1)
    return (s[..., 0] + 3 * s[..., 1] + 6 * s[..., 2]) // 10


def subject_mean(img, plane, region, f34, p3, p97, bin_w, sp_w, face_w=None) -> int:
    """Subject-weighted mean [CODE] FUN_10037170 (8x8x8 RGB bins over [P3, P97]_c).

    Only pixels with ``region`` set. Spatial weight
    ``(sp_w[y*100/h] + sp_w[x*100/w]) / 2`` (NegaRef+0x3B92); per-bin weight
    ``(mean spatial weight * bin_w[min(count*10000/N, 1023)]) / 10``
    (NegaRef+0x228A); subject = sum(bin mean * weight) / sum(weight), integer
    arithmetic; falls back to ``f34`` when no bin has weight.
    """
    h, w = plane.shape
    span = np.asarray(p97, dtype=np.int64) - np.asarray(p3, dtype=np.int64)
    if np.any(span == 0):
        return int(f34)
    yy, xx = np.mgrid[0:h, 0:w]
    sw = (sp_w[np.minimum((yy * 100) // h, 99)] + sp_w[np.minimum((xx * 100) // w, 99)]) // 2
    if face_w is not None:
        sw = np.where(face_w > 0, sw * face_w, sw)
    bins = []
    for c in range(3):
        b = ((img[..., c].astype(np.int64) - int(p3[c])) * 8)
        b = np.where(b < 0, -((-b) // int(span[c])), b // int(span[c]))  # C truncation
        bins.append(np.clip(b, 0, 7))
    idx = bins[0] * 64 + bins[1] * 8 + bins[2]
    sel = region.astype(bool)
    idx_s, y_s, w_s = idx[sel], plane[sel].astype(np.int64), sw[sel].astype(np.int64)
    cnt = np.bincount(idx_s, minlength=512)
    sy = np.bincount(idx_s, weights=y_s, minlength=512).astype(np.int64)
    ssw = np.bincount(idx_s, weights=w_s, minlength=512).astype(np.int64)
    total = 0
    num = 0
    n_all = h * w
    for bi in np.nonzero(cnt)[0]:
        share = min((int(cnt[bi]) * 10000) // n_all, 1023)
        if share > 0:
            wb = ((int(ssw[bi]) // int(cnt[bi])) * int(bin_w[share])) // 10
            total += wb
            num += (int(sy[bi]) // int(cnt[bi])) * wb
    return int(num // total) if total else int(f34)


def _shift(a, dy, dx, fill):
    out = np.full_like(a, fill)
    h, w = a.shape[:2]
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    out[yd, xd] = a[ys, xs]
    return out


def region_grow(img, seeds, allowed, radius, max_iter: int = 400) -> np.ndarray:
    """8-neighbour region growing with RGB distance^2 <= r^2 [CODE] FUN_10034a2c."""
    lab = seeds.copy()
    front = seeds.copy()
    rgb = np.asarray(img, dtype=np.int64)
    r2 = int(radius) ** 2
    for _ in range(max_iter):
        if not front.any():
            break
        new = np.zeros_like(lab)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                src_front = _shift(front, dy, dx, False)
                src_rgb = _shift(rgb, dy, dx, 0)
                d2 = ((rgb - src_rgb) ** 2).sum(axis=-1)
                new |= src_front & (d2 <= r2)
        new &= allowed & ~lab
        lab |= new
        front = new
    return lab


def face_mask_from_boxes(shape, boxes) -> np.ndarray:
    """Analysis-grid mask from normalised ``(x0, y0, x1, y1)`` boxes in [0, 1]."""
    h, w = shape
    m = np.zeros((h, w), dtype=bool)
    for x0, y0, x1, y1 in boxes or ():
        c0, c1 = int(np.floor(min(x0, x1) * w)), int(np.ceil(max(x0, x1) * w))
        r0, r1 = int(np.floor(min(y0, y1) * h)), int(np.ceil(max(y0, y1) * h))
        m[max(r0, 0):min(r1, h), max(c0, 0):min(c1, w)] = True
    return m


def extract_features(img, mean_above_base: float, negaref: dict, face=None) -> tuple[np.ndarray, dict]:
    """The 52 AE features ``f0..f51`` on an (h, w, 3) int hub image (cropped analysis grid).

    ``mean_above_base`` is ``f44`` (codes). ``face`` is an optional (h, w)
    bool mask on the same grid. Returns ``(f, aux)``.
    """
    img = np.clip(np.asarray(img, dtype=np.int64), 0, 4095)
    h, w = img.shape[:2]
    Y = fas.luma_int(img)
    Yp = max_weighted_luma(img)
    lv = fas.hist_levels(Y)
    hi, lo, p3, p97 = lv["hi"], lv["lo"], lv["p_lo"], lv["p_hi"]
    mean = _imean(Y)
    rng = hi - lo
    t90, t70, t30, t10 = (lo + a * rng for a in (0.9, 0.7, 0.3, 0.1))
    mid = (hi + lo) / 2.0
    below, above = Y < mid, Y >= mid
    lower = _imean(Y, below) if below.any() else mean
    upper = _imean(Y, above) if above.any() else mean

    # per-channel P97 / P3, all pixels (0x7a204 / 0x7a20a)
    ch_all = [fas.hist_levels(img[..., c]) for c in range(3)]
    p3_all = [c["p_lo"] for c in ch_all]
    p97_all = [c["p_hi"] for c in ch_all]

    # region-growing masks [ESTIMATE seeds]
    seed10 = (Y >= t90) & (Yp > GROW_VALUE_SPLIT)
    seed20 = (Y <= t10) & (Yp < GROW_VALUE_SPLIT)
    g10 = region_grow(img, seed10, Yp > GROW_VALUE_SPLIT, GROW_R[0])
    g20 = region_grow(img, seed20 & ~g10, (Yp < GROW_VALUE_SPLIT) & ~g10, GROW_R[1])
    grown = g10 | g20
    if np.count_nonzero(grown) * 100 >= GROW_RESET_PCT * Y.size:
        grown = np.zeros_like(grown)
        g10 = np.zeros_like(g10)
        seed10 = seed20 = np.zeros_like(grown)
    region_a = ~grown
    rg = img[..., 0] - img[..., 1]
    gb = img[..., 1] - img[..., 2]
    skin = (rg > SKIN_RG[0]) & (rg < SKIN_RG[1]) & (gb > SKIN_GB[0]) & (gb < SKIN_GB[1])
    region_a |= g10 & skin
    has_face = face is not None and np.count_nonzero(face) >= 4
    if has_face:
        region_a |= face
    region_b = ~(seed10 | seed20)
    if not region_a.any():
        region_a = np.ones_like(region_a)
    if not region_b.any():
        region_b = np.ones_like(region_b)

    bin_w = negaref["ae_bin_weight"]
    sp_w = negaref["ae_spatial_weight"]
    subject = subject_mean(img, Y, region_a, mean, p3_all, p97_all, bin_w, sp_w)
    subject_b = subject_mean(img, Y, region_b, mean, p3_all, p97_all, bin_w, sp_w)
    subject_yp = subject_mean(img, Yp, region_a, mean, p3_all, p97_all, bin_w, sp_w)

    # masked per-channel P97 / P3 (region A) [ESTIMATE mask]
    ch_m = [fas.hist_levels(img[..., c][region_a]) for c in range(3)]
    p97m = np.mean([c["p_hi"] for c in ch_m])
    p3m = np.mean([c["p_lo"] for c in ch_m])

    # neighbours
    dv = np.abs(Y[1:, :] - Y[:-1, :])
    dh = np.abs(Y[:, 1:] - Y[:, :-1])
    allabs = np.concatenate([dv.ravel(), dh.ravel()])
    sums = np.concatenate([(Y[1:, :] + Y[:-1, :]).ravel(), (Y[:, 1:] + Y[:, :-1]).ravel()])
    edge = allabs > NEIGHBOUR_EDGE

    yy, xx = np.mgrid[0:h, 0:w]
    centre = (yy > h // 5) & (yy < (h * 4) // 5) & (xx > w // 5) & (xx < (w * 4) // 5)
    peri = ~centre
    cmean = _imean(Y, centre) if centre.any() else mean
    pmean = _imean(Y, peri) if peri.any() else mean
    amean, bmean = _imean(Y, region_a), _imean(Y, region_b)

    def pcts(sel):
        return [_pct(Y > t90, sel), _pct(Y >= t70, sel), _pct(Y <= t30, sel), _pct(Y < t10, sel)]

    # 5 x 4 block luma means
    bm = []
    for r in range(4):
        for c in range(5):
            blk = Y[(r * h) // 4:((r + 1) * h) // 4, (c * w) // 5:((c + 1) * w) // 5]
            if blk.size:
                bm.append(int(blk.sum() // blk.size))

    # face statistics
    if has_face:
        fy = Y[face]
        face_l = int(fy.sum() // fy.size)
        fmid = (int(fy.min()) + int(fy.max())) / 2.0
        fb = fy[fy >= fmid]
        face_b = int(fb.sum() // fb.size) if fb.size else face_l
    else:
        face_l = face_b = 0

    f = np.zeros(N_FEATURES)
    f[0] = 0
    f[1] = subject - mean
    f[2] = int((hi + lo) / 2) - mean
    f[3] = rng
    f[4] = hi - mean
    f[5] = _pos(mean, lo, hi)
    f[6:10] = pcts(None)
    f[10] = p97m - p3m
    f[11] = p97m - mean
    f[12] = (10 * int(allabs.sum())) // allabs.size if allabs.size else 0
    f[13] = (int(sums[edge].sum() // np.count_nonzero(edge)) / 2.0 - mean) if edge.any() else 0
    f[14:18] = pcts(centre)
    f[18:22] = pcts(peri)
    f[22] = cmean - mean
    f[23] = cmean - pmean
    f[24:28] = pcts(region_a)
    f[28:32] = pcts(region_b)
    f[32] = amean - mean
    f[33] = bmean - mean
    f[34] = amean - pmean
    f[35] = bmean - pmean
    f[36] = subject_b - mean
    f[37] = subject_yp - mean
    f[38] = (face_l - mean) if has_face else f[1]
    f[39] = (max(bm) - min(bm)) if bm else 0
    f[40] = (face_l - lower) if has_face else subject - lower
    f[41] = _pos(face_l, lo, hi) if has_face else f[5]
    f[42] = max(upper - lower, 0)
    f[43] = _pos(subject, p3, p97, SUBJECT_POS_MIN_SPAN)
    f[44] = float(mean_above_base)
    f[45] = _pos(face_b, lo, hi) if has_face else _pos(subject, lo, hi)
    f[46] = (face_b - mean) if has_face else f[1]
    f[47] = (face_b - mean) if has_face else f[1]
    f[48] = DEFAULT_F48
    f[49] = upper - lower
    f[50] = (face_b - lower) if has_face else subject - lower
    f[51] = (face_b - lower) if has_face else subject - lower
    f = np.trunc(f)  # features are int32 slots (work+0x8B3EC + 4 i) [CODE]
    aux = {"f34_luma_mean": mean, "hi": hi, "lo": lo, "p03": p3, "p97": p97,
           "subject": subject, "region_a_frac": float(region_a.mean()),
           "region_b_frac": float(region_b.mean()), "face": bool(has_face),
           "face_luma": face_l, "face_bright": face_b}
    return f, aux


KEY_FEATURES = (1, 3, 5, 6, 9, 22, 23, 38, 43, 44)


def auto_exposure_c(d, d_mid=None, base_density=None, model: AeModel | None = None,
                    negaref: dict | None = None, *, face_mask=None, face_boxes=None,
                    path=None) -> dict:
    """Run the 52-feature model on a base-removed density image; returns ``C`` and diagnostics.

    ``d`` should already include ``GRAY_BALANCE`` (runtime order [CODE]).
    ``face_mask`` ((H, W) on the input grid) or ``face_boxes`` (normalised
    boxes) select bank 1; otherwise bank 0.
    """
    model = load_negaae(path) if model is None else model
    negaref = fas.load_negaref_tables() if negaref is None else negaref
    fe = fas.film_end_codes(base_density)
    dd = np.asarray(d, dtype=np.float64)
    small = fas.analysis_image(dd)
    face_small = None
    if face_mask is not None:
        fm = np.asarray(face_mask, dtype=np.float64)
        fm3 = np.repeat(fm[..., None], 3, axis=-1)
        face_small = fas.analysis_image(fm3)[..., 0] > 0.5
    elif face_boxes:
        face_small = face_mask_from_boxes(small.shape[:2], face_boxes)
    hub = fas.density_to_hub(small, d_mid, fe)
    hub_c = fas.crop_margins(hub)
    if face_small is not None:
        face_small = fas.crop_margins(face_small[..., None].repeat(3, axis=-1))[..., 0]
    bal = fas.balanced_density(fas.crop_margins(small), d_mid)
    mean_above_base = float(np.mean(bal) * fas.CODES_PER_D)   # f44 [ESTIMATE]
    f, aux = extract_features(hub_c, mean_above_base, negaref, face_small)
    bank = 1 if aux["face"] else 0
    ev = [evaluate_bank(f, model, b) for b in (0, 1)]
    c = ev[bank]["C"]
    residual = 0
    thin = 0
    if bank == 1:
        residual = bank1_residual(c, f[38], f[44], f[3])
        c = c + residual
    else:
        thin = bank0_thin_correction(aux["hi"], aux["lo"], f[44], int(fe[0]))
        c = c + thin
    c = float(min(max(c, -C_LIMIT), C_LIMIT))
    return {
        "C": c, "bank": bank, "C_bank": ev[bank]["C"], "C_other_bank": ev[1 - bank]["C"],
        "top2": ev[bank]["top2"], "dist": ev[bank]["dist"], "proto_out": ev[bank]["out"],
        "blend": ev[bank]["blend"], "residual": residual, "thin_correction": thin,
        "n_winsorised": ev[bank]["n_winsorised"], "z_absmax": ev[bank]["z_absmax"],
        "features": [float(v) for v in f],
        "key_features": {f"f{i}": float(f[i]) for i in KEY_FEATURES},
        "analysis_shape": list(hub_c.shape[:2]), "film_end": [int(x) for x in fe],
        **aux,
    }
