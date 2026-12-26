"""Frontier auto colour balance -> ``GRAY_BALANCE`` (``NegaAwbParam.dat`` model; opt-in).

Off by default (``scanner.frontier.auto_wb=False``); when off nothing here runs.

Spec: ``AUTO_COLOR_AND_AE_FEATURES.md`` §3 (VM findings, not in this repo) and
the FdiaSetup ``V2_5_1_09`` decompilation of ``FUN_10052f90`` (driver),
``FUN_10049ba0`` (two-pass feature pool), ``FUN_1004a034`` (CFS mask),
``FUN_1004a4a4``, ``FUN_1004b2b4``, ``FUN_1004b3ec``, ``FUN_1004b820``,
``FUN_1004c160``, ``FUN_1004cf04``, ``FUN_1004d9c8`` (pool slots),
``FUN_1004e034`` / ``e18c`` / ``e268`` / ``e394`` / ``e470`` (model) and
``FUN_1004e768`` (selection + confidence), ``FUN_1004ebe8`` (writer).
See docs/frontier/evidence.md V29.

``NegaAwbParam.dat`` is Fujifilm data and is **not shipped**: point
``SPEKTRAFILM_NEGAAWBPARAM`` at a copy, or place it at
``src/spektrafilm/data/scanners/frontier_vm/NegaAwbParam.dat`` (gitignored).

Model **[CODE]** (all constants checked in the binary)::

    pool   = 200 doubles; pass 0 = all pixels, pass 1 = CFS-kept pixels
    x_i    = pool[idx_i]                       (25 features, idx from the file)
    z_i    = (x_i - mean_i) / scale_i          FUN_1004e18c
    h_j    = sum_i W_ji z_i                    FUN_1004e268 (5 hidden, no bias)
    d_p    = sum_j (h_j - c_pj)^2              FUN_1004e394 (6 prototypes)
    u_p    = sround(sum_k wu_pk pool[iu_pk])   FUN_1004e470 (raw pool, <= 35 terms)
    v_p    = sround(sum_k wv_pk pool[iv_pk])
    p*     = argmin_p d_p (first minimum)      FUN_1004e768
    W      = W1 W2 W3 W4                       FUN_1004e768
    gb     = (sround(u_p* W), 0, sround(v_p* W))  -> GRAY_BALANCE y = x + gb  (FUN_1003b024)

``sround(x) = sign(x) * ROUND(|x| + 0.5)`` (``0.5`` @0x10146580 / 0x101465b0)
**[CODE]**; ``ROUND`` is ``fistp``. The FPU control word in force is not
proven, so it is evaluated as ``floor(|x| + 0.5)`` (half away from zero)
**[ESTIMATE]**.

Confidence **[CODE]** (consts 0x10146590..0x101465f8)::

    m  = (AVG_R + 2 AVG_G) / 3            (raw, pre-FILM_END codes)
    d  = (fe_R + fe_G + fe_B) / 3         (NegaRef 0x38..0x3c if fe_R == 0)
    W1 = clamp((m - d) / 230.4, 0, 1)
    W2 = 1 if m - d < 588.8; 1.92 - 0.0015625 (m - d) up to 1228.8; 0 above
    W3 = 1 if |u| < 200 and |v| < 200 else 0
    W4 = (u < 0 and v < 0 only) r = sqrt((0.866025404 u)^2 + (v - 0.5 u)^2):
         1 if r < 50, 2 - 0.02 r up to 100, 0 beyond

At 512 codes/D, 230.4 / 588.8 / 1228.8 codes are 0.45 / 1.15 / 2.4 D above
the film base **[CODE]** scale; their meaning (suppress AWB on very thin or
very dense frames) is **[ESTIMATE]**.

Simulation mapping **[ESTIMATE]**: the analysis image is the block-mean
analysis grid of :mod:`frontier_auto_setup` on the stock-balanced
post-FILM_END hub ``512 + fe_G + d * 512``; ``AVG`` uses the raw codes
``fe_c + d_c * 512`` of the same grid. ``gb`` is added to R and B on the
12-bit bus before ``DENSITY`` (``d_R += gb_R / 512``, ``d_B += gb_B / 512``).
"""
from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np

from spektrafilm.model import frontier_auto_setup as fas

NEGAAWB_ENV = "SPEKTRAFILM_NEGAAWBPARAM"
NEGAAWB_SIZE = 6944                   # [DATA] file size; [CODE] FUN_1001fcb8 counted arrays
POOL_SIZE = 200                       # [CODE] operator_new(0x640) in FUN_10049ba0
DEFAULT_AUTO_WB = False

CFS_LIMIT = 39999                     # [CODE] FUN_1004a034: round(...) > 39999 excluded
CFS_MILLI = 1000                      # [CODE] milli-D normalisation
W1_SPAN = 230.4                       # [CODE] 0x101465f0
W2_KNEE = 588.8                       # [CODE] 0x101465e0
W2_END = 1228.8                       # [CODE] 0x101465d8
W2_A, W2_B = 1.92, -0.0015625         # [CODE] 0x101465c0 / 0x101465c8
W3_LIMIT = 200                        # [CODE] |u|, |v| < 200
W4_COS = 0.866025404                  # [CODE] 0x101465b8
W4_R0, W4_R1, W4_SLOPE = 50.0, 100.0, -0.02  # [CODE] 0x101465a8 / a0 / 98, intercept 2.0 @0x10146590
HUE_X = 0x377                         # [CODE] FUN_1004cf04: x = (R - G) * 887 >> 10
HUE_T = 0xE6DC                        # [CODE] t = x * 59100 >> 10 (tan 30 deg boundary)


class NegaAwbParamNotFoundError(FileNotFoundError):
    pass


@dataclass(frozen=True)
class AwbModel:
    """Decoded NegaAwbParam.dat [DATA] (layout [CODE] FUN_1001fcb8)."""
    n_feat: int
    n_hidden: int
    n_proto: int
    n_reg: int
    feat_idx: np.ndarray      # (25,) pool indices
    feat_mean: np.ndarray     # (25,)
    feat_scale: np.ndarray    # (25,)
    hidden: np.ndarray        # (5, 25)
    centres: np.ndarray       # (6, 5)
    u_idx: tuple              # n_reg tuples of pool indices (length cnt_u)
    u_w: tuple
    v_idx: tuple
    v_w: tuple


def _data_dir() -> Path:
    from spektrafilm.model.frontier_vm import _data_dir as dd
    return Path(dd())


def resolve_negaawb_path(path: str | os.PathLike | None = None) -> Path:
    """Return the NegaAwbParam.dat path, or raise NegaAwbParamNotFoundError."""
    cands = []
    if path is not None:
        cands.append(Path(path))
    env = os.environ.get(NEGAAWB_ENV)
    if env:
        cands.append(Path(env))
    cands.append(_data_dir() / "NegaAwbParam.dat")
    for p in cands:
        if p.is_file():
            return p
    raise NegaAwbParamNotFoundError(
        "NegaAwbParam.dat not found (Fujifilm auto colour-balance model, not shipped). "
        f"Set {NEGAAWB_ENV} to the file, or place it at {_data_dir() / 'NegaAwbParam.dat'}."
    )


def parse_negaawb(data: bytes) -> AwbModel:
    """Parse the 6944-byte NegaAwbParam.dat [DATA]; layout [CODE] FUN_1001fcb8.

    ``int n1, n2, n3, n4``; ``n4 x (cnt_u, cnt_v)``; ``n4 x 35`` u-indices;
    ``n4 x 35`` v-indices; ``n1 x {int idx, int pad, double mean, double scale}``;
    ``n2 x n1`` hidden weights; ``n3 x n2`` centres; ``n4 x 35`` u-weights;
    ``n4 x 35`` v-weights.
    """
    if len(data) != NEGAAWB_SIZE:
        raise ValueError(f"NegaAwbParam.dat is {len(data)} bytes, expected {NEGAAWB_SIZE}")
    o = 0

    def ints(n):
        nonlocal o
        v = struct.unpack_from(f"<{n}i", data, o)
        o += 4 * n
        return v

    def dbls(n):
        nonlocal o
        v = struct.unpack_from(f"<{n}d", data, o)
        o += 8 * n
        return v

    n1, n2, n3, n4 = ints(4)
    if (n1, n2, n3, n4) != (25, 5, 6, 6):
        raise ValueError(f"unexpected NegaAwbParam.dat counts {(n1, n2, n3, n4)}")
    cnt = [ints(2) for _ in range(n4)]
    uidx = [ints(35) for _ in range(n4)]
    vidx = [ints(35) for _ in range(n4)]
    idx, mean, scale = [], [], []
    for _ in range(n1):
        i, _pad = struct.unpack_from("<ii", data, o)
        m, s = struct.unpack_from("<dd", data, o + 8)
        o += 0x18
        idx.append(i)
        mean.append(m)
        scale.append(s)
    hid = [dbls(n1) for _ in range(n2)]
    cen = [dbls(n2) for _ in range(n3)]
    uw = [dbls(35) for _ in range(n4)]
    vw = [dbls(35) for _ in range(n4)]
    if o != NEGAAWB_SIZE:
        raise ValueError(f"NegaAwbParam.dat parse ended at {o}, expected {NEGAAWB_SIZE}")
    for k, (cu, cv) in enumerate(cnt):
        if not (0 < cu <= 35 and 0 < cv <= 35):
            raise ValueError(f"bad regressor counts {cnt[k]}")
    idx_a = np.asarray(idx, dtype=np.int64)
    if np.any(idx_a < 0) or np.any(idx_a >= POOL_SIZE):
        raise ValueError("feature index outside the 200-slot pool")
    return AwbModel(
        n_feat=n1, n_hidden=n2, n_proto=n3, n_reg=n4,
        feat_idx=idx_a, feat_mean=np.asarray(mean), feat_scale=np.asarray(scale),
        hidden=np.asarray(hid), centres=np.asarray(cen),
        u_idx=tuple(tuple(uidx[k][: cnt[k][0]]) for k in range(n4)),
        u_w=tuple(tuple(uw[k][: cnt[k][0]]) for k in range(n4)),
        v_idx=tuple(tuple(vidx[k][: cnt[k][1]]) for k in range(n4)),
        v_w=tuple(tuple(vw[k][: cnt[k][1]]) for k in range(n4)),
    )


@lru_cache(maxsize=4)
def _load(resolved: str) -> AwbModel:
    return parse_negaawb(Path(resolved).read_bytes())


def load_negaawb(path: str | os.PathLike | None = None) -> AwbModel:
    return _load(str(resolve_negaawb_path(path)))


# ----------------------------------------------------------------------------- helpers


def _fistp(x):
    """x87 ``fistp`` under the default control word: round half to even [ESTIMATE mode]."""
    return np.rint(np.asarray(x, dtype=np.float64))


def sround(x: float) -> int:
    """``sign(x) * ROUND(|x| + 0.5)`` [CODE] structure, half-away evaluation [ESTIMATE]."""
    x = float(x)
    r = int(np.floor(abs(x) + 0.5))
    return -r if x < 0 else r


def _tail_levels(img, keep, n_thresh):
    """Per-channel 1 % hi / lo levels on 4096-bin histograms [CODE] FUN_1004a034 / a4a4."""
    hi = np.zeros(3, dtype=np.int64)
    lo = np.zeros(3, dtype=np.int64)
    for c in range(3):
        v = img[..., c][keep]
        h = np.bincount(np.clip(v, 0, 4095), minlength=4096)
        top = np.cumsum(h[::-1])
        i_top = np.nonzero(top >= n_thresh)[0]
        hi_c = 4095 - int(i_top[0]) if i_top.size else 0
        bot = np.cumsum(h)
        i_bot = np.nonzero(bot >= n_thresh)[0]
        lo_c = int(i_bot[0]) if i_bot.size else 0
        if hi_c <= lo_c:
            if lo_c < 4095:
                hi_c = lo_c + 1
            else:
                lo_c, hi_c = 4094, 4095
        hi[c], lo[c] = hi_c, lo_c
    return hi, lo


def cfs_mask(img) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Colour-failure (high-chroma) exclusion mask, pass 1 [CODE] FUN_1004a034.

    Per-channel 1 % hi / lo over all pixels (``n = ROUND(N/100 + 0.5)``);
    ``r' = (R - lo_R)(hi_G - lo_G) 1000 / ((hi_R - lo_R) 512)`` (milli-D,
    channel range normalised to G), likewise ``g'``, ``b'``, clamped >= 0;
    excluded if ``ROUND(s^2 - 3(r'g' + g'b' + r'b') + 0.5) > 39999`` with
    ``s = r' + g' + b'`` (i.e. ``1/2 sum (pair differences)^2 > 200^2``).
    Returns ``(excluded, hi, lo)``. The 32-bit product overflow of the
    original for extreme ranges is not reproduced.
    """
    n = img.shape[0] * img.shape[1]
    keep_all = np.ones(img.shape[:2], dtype=bool)
    hi, lo = _tail_levels(img, keep_all, int(_fistp(n / 100.0 + 0.5)))
    g_rng = float((hi[1] - lo[1]) * CFS_MILLI)
    p = []
    for c in range(3):
        v = (img[..., c] - lo[c]).astype(np.float64) * g_rng / float((hi[c] - lo[c]) * fas.CODES_PER_D)
        p.append(np.maximum(v, 0.0))
    r, g, b = p
    s = r + g + b
    q = _fistp(s * s - (g * b + r * g + r * b) * 3.0 + 0.5)
    return q > CFS_LIMIT, hi, lo


def _chroma_int(r, g, b):
    s = r + g + b
    return float(_fistp(s * s - 3.0 * (g * b + r * g + r * b)))


def _sextant(X: int, Y: int, T: int) -> int:
    """Hue sextant decision tree transcribed from FUN_1004cf04 [CODE]."""
    def l0fd():
        return 4 if Y < -T else 5

    def l95c():
        return l0fd() if T < Y else 3

    def l0ca():
        if Y < -T:
            return l95c() if X < 0 else 2
        if X < 0:
            return l95c()
        return l0fd() if T < Y else 5

    if X >= 1:
        if Y < T:
            return l0ca() if Y < -T else 1
        return 0
    if Y < T:
        return l0ca() if Y < -T else 1
    return l0ca()


def _hue_stats(R, G, B, Rv, Gv, Bv):
    """Sextant fractions and dominant-sextant ``G-R``, ``G-B`` (raw codes) [CODE]."""
    cnt = np.zeros(6, dtype=np.int64)
    sums = np.zeros((6, 3), dtype=np.float64)
    n_total = R.size
    for i in range(n_total):
        r, g, b = int(R[i]), int(G[i]), int(B[i])
        if r == g == b:
            continue
        x = ((r - g) * HUE_X) >> 10
        X = x * 100
        Y = (b - (((r + g) * 0x200) >> 10)) * 100
        T = (x * HUE_T) >> 10
        k = _sextant(X, Y, T)
        cnt[k] += 1
        sums[k] += (Rv[i], Gv[i], Bv[i])
    dom = int(np.argmax(cnt))  # first maximum, as the original's strict '<' scan
    out = np.zeros(8)
    if n_total:
        out[:6] = cnt / float(n_total)
    if cnt[dom] > 0:
        m = sums[dom] / cnt[dom]
        out[6] = m[1] - m[0]
        out[7] = m[1] - m[2]
    return out


# ----------------------------------------------------------------------------- pool


def _channel_block(img, keep, n_all, pass_index):
    """FUN_1004a4a4: 19 slots (pass 0: 0..18; pass 1: 84..102) [CODE]."""
    k = int(np.count_nonzero(keep))
    hi, lo = _tail_levels(img, keep, int(_fistp(0.5 + k / 100.0)))
    out = np.zeros(19)
    px = img[keep].astype(np.float64)
    if k == 0:
        mean = np.zeros(3)
        r = b = 0.0
    else:
        mean = px.mean(axis=0)
        ssum = mean.sum()
        r, b = mean[0] / ssum, mean[2] / ssum
    dev = px - mean
    var = (dev ** 2).sum(axis=0)                     # sums of squares
    cov_rg = float((dev[:, 0] * dev[:, 1]).sum())
    cov_gb = float((dev[:, 1] * dev[:, 2]).sum())
    cov_rb = float((dev[:, 0] * dev[:, 2]).sum())
    std = np.sqrt(var / (k - 1)) if k >= 2 else np.zeros(3)

    def corr(c, a, bb):
        return 1.0 if (a == 0 or bb == 0) else c / np.sqrt(a * bb)

    c_rg = corr(cov_rg, var[0], var[1])
    c_gb = corr(cov_gb, var[1], var[2])
    c_rb = corr(cov_rb, var[2], var[0])
    sa = 0.0 if var[0] == 0 else cov_rg / var[0]
    sb = 0.0 if var[1] == 0 else cov_gb / var[1]
    sc = 0.0 if var[2] == 0 else cov_rb / var[2]
    if sa == 0 or sb == 0 or sc == 0:
        f17 = f18 = 1.0
    else:
        f17 = 3.0 * sa / (sa * sb * sc + 2.0)
        f18 = 3.0 * sa * sc / (sa * 2.0 * sb * sc + 1.0)
    out[0] = 1.0 if pass_index == 0 else k / float(n_all)
    out[1], out[2] = mean[1] - mean[0], mean[1] - mean[2]
    out[3], out[4] = r, b
    out[5:8] = (hi - lo).astype(np.float64)
    out[8:11] = hi - mean
    out[11:14] = std
    out[14], out[15], out[16] = c_rg, c_gb, c_rb
    out[17], out[18] = f17, f18
    return out, hi, lo


def _neighbour_fraction(keep):
    """FUN_1004b2b4: kept 4-neighbour pairs / (4 * kept) [CODE] -> slot 103."""
    k = keep
    n = 0
    n += np.count_nonzero(k[1:, :] & k[:-1, :]) * 2
    n += np.count_nonzero(k[:, 1:] & k[:, :-1]) * 2
    tot = 4 * np.count_nonzero(k)
    return n / tot if tot else 0.0


def _centre_block(img, keep, pass_index):
    """FUN_1004b3ec: centre zone (h/5 < y < 4h/5, w/5 < x < 4w/5) [CODE]."""
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    zone = (yy > h // 5) & (yy < (h * 4) // 5) & (xx > w // 5) & (xx < (w * 4) // 5)
    inner = zone & keep
    outer = (~zone) & keep
    ci = int(np.count_nonzero(inner))
    if ci == 0:
        vals = [0.0, 0.0, 0.0, 0.0]
    else:
        m = img[inner].astype(np.float64).mean(axis=0)
        s = m.sum()
        vals = [m[1] - m[0], m[1] - m[2], m[0] / s, m[2] / s]
    if pass_index == 0:
        return np.asarray(vals)
    co = int(np.count_nonzero(outer))
    share = ci / float(ci + co) if (ci + co) else 0.0
    return np.asarray([share] + vals)


def _grid_block(img, keep):
    """FUN_1004b820: 5x5 cell means, 3x3-smoothed inner cells, symmetric pairs [CODE]."""
    h, w = img.shape[:2]
    ry = np.searchsorted([h // 5, (h * 2) // 5, (h * 3) // 5, (h * 4) // 5], np.arange(h), side="right")
    rx = np.searchsorted([w // 5, (w * 2) // 5, (w * 3) // 5, (w * 4) // 5], np.arange(w), side="right")
    cell = ry[:, None] * 5 + rx[None, :]
    means = np.zeros((25, 3))
    for c in range(25):
        sel = (cell == c) & keep
        n = np.count_nonzero(sel)
        if n:
            means[c] = img[sel].astype(np.float64).mean(axis=0)
    sm = []
    for r in (1, 2, 3):
        for cc in (1, 2, 3):
            idx = [(r + dr) * 5 + (cc + dc) for dr in (-1, 0, 1) for dc in (-1, 0, 1)]
            sm.append(means[idx].sum(axis=0) / 9.0)
    sm = np.asarray(sm)  # 9 x 3 (R, G, B)
    out = []
    for a, b in ((0, 8), (1, 7), (2, 6), (3, 5)):
        out.append(((sm[b, 1] - sm[b, 0]) + (sm[a, 1] - sm[a, 0])) / 2.0)
        out.append(((sm[b, 1] - sm[b, 2]) + (sm[a, 1] - sm[a, 2])) / 2.0)
    return np.asarray(out)


def _band_block(img, keep):
    """FUN_1004c160: 5 equal luminance-sum bands over [min, max] of R+G+B [CODE].

    Per band: fraction, ``G-R``, ``G-B``, ``r``, ``b``, chroma^2 of the band mean;
    then the sum of band chroma^2; separately the luminance-sum span.
    The chroma^2 slot and the band-sum slot are partly garbled in the
    decompile (float stores) **[ESTIMATE]** reading per the findings.
    """
    out = np.zeros(31)
    k = int(np.count_nonzero(keep))
    span = 0
    if k <= 1:
        return out, span
    s = img[keep].astype(np.int64).sum(axis=1)
    px = img[keep].astype(np.float64)
    smin, smax = int(s.min()), int(s.max())
    span = smax - smin
    if span <= 4:
        return out, span
    e1 = span // 5 + smin
    e2 = (span * 2) // 5 + smin
    e3 = (span * 3) // 5 + smin
    e4 = (span * 4) // 5 + smin
    band = np.full(s.shape, 4, dtype=np.int64)
    band[(s > e3) & (s <= e4)] = 3
    band[(s > e2) & (s <= e3)] = 2
    band[(s > e1) & (s <= e2)] = 1
    band[(s >= smin) & (s <= e1)] = 0
    total_chroma = 0.0
    for bi in range(5):
        sel = band == bi
        n = int(np.count_nonzero(sel))
        base = bi * 6
        out[base] = n / float(k)
        if n:
            m = px[sel].mean(axis=0)
            ss = m.sum()
            ch = _chroma_int(m[0], m[1], m[2])
            out[base + 1:base + 6] = (m[1] - m[0], m[1] - m[2], m[0] / ss, m[2] / ss, ch)
            total_chroma += ch
    out[30] = total_chroma
    return out, span


def _hue_block(img, keep, hi, lo):
    """FUN_1004cf04: hue sextants on raw codes and on range-normalised codes [CODE]."""
    px = img[keep].astype(np.int64)
    R, G, B = px[:, 0], px[:, 1], px[:, 2]
    raw = _hue_stats(R, G, B, R, G, B)
    g_rng = float(hi[1] - lo[1])
    norm = []
    for c in range(3):
        v = g_rng * (px[:, c] - lo[c]).astype(np.float64) / float(hi[c] - lo[c])
        norm.append(_fistp(np.maximum(v, 0.0) + 0.5).astype(np.int64))
    rn = _hue_stats(norm[0], norm[1], norm[2], R, G, B)
    return np.concatenate([raw, rn])


def _linear_block(img, keep, n_all, pass_index):
    """FUN_1004d9c8: linearised ``10^(code/512)`` stats, normalised to the brightest pixel [CODE]."""
    px = img[keep].astype(np.float64)
    k = px.shape[0]
    if k == 0:
        return np.zeros(6 if pass_index == 0 else 7)
    mag = np.sqrt((px ** 2).sum(axis=1))
    j = int(np.nonzero(mag >= mag.max())[0][-1])  # '<=' scan keeps the last maximum
    lin = 10.0 ** (px / float(fas.CODES_PER_D))
    norm = np.sqrt((lin[j] ** 2).sum())
    L = lin / norm
    mean_r, mean_b = L[:, 0].mean(), L[:, 2].mean()
    dr, db = L[:, 0] - mean_r, L[:, 2] - mean_b
    vr, vb, cv = float((dr * dr).sum()), float((db * db).sum()), float((dr * db).sum())
    std_r, std_b = np.sqrt(vr / k), np.sqrt(vb / k)
    corr = 1.0 if (vr == 0 or vb == 0) else cv / np.sqrt(vr * vb)
    if vr == 0:
        slope = 0.0 if mean_r == 0 else mean_b / mean_r
    else:
        slope = cv / vr
    vals = [L[:, 0].max() - L[:, 0].min(), L[:, 2].max() - L[:, 2].min(), std_r, std_b, corr, slope]
    if pass_index == 1:
        vals = [k / float(n_all)] + vals
    return np.asarray(vals)


def feature_pool(img) -> tuple[np.ndarray, dict]:
    """Two-pass 200-slot feature pool [CODE] FUN_10049ba0 on an (h, w, 3) int hub image.

    Slot map (pass 0 / pass 1): 0 / 84 bias / kept fraction; 1-18 / 85-102
    channel stats; - / 103 neighbour pairs; 19-22 / 104-108 centre zone;
    23-30 / 109-116 5x5 grid pairs; 31-61 / 117-147 luminance bands;
    62-77 / 148-163 hue sextants; 78-83 / 164-170 linearised stats;
    171 / 172 luminance-sum span.
    """
    img = np.clip(np.asarray(img, dtype=np.int64), 0, 4095)
    n_all = img.shape[0] * img.shape[1]
    pool = np.zeros(POOL_SIZE)
    excluded, cfs_hi, cfs_lo = cfs_mask(img)
    info = {"cfs_excluded_frac": float(np.mean(excluded))}
    for pi, keep in ((0, np.ones(img.shape[:2], dtype=bool)), (1, ~excluded)):
        ch, hi, lo = _channel_block(img, keep, n_all, pi)
        if pi == 1:  # pass 1 hue normalisation uses FUN_1004a034's all-pixel levels
            hi, lo = cfs_hi, cfs_lo
        if pi == 0:
            pool[0:19] = ch
            pool[19:23] = _centre_block(img, keep, 0)
            pool[23:31] = _grid_block(img, keep)
            bands, span = _band_block(img, keep)
            pool[31:62] = bands
            pool[171] = span
            pool[62:78] = _hue_block(img, keep, hi, lo)
            pool[78:84] = _linear_block(img, keep, n_all, 0)
        else:
            pool[84:103] = ch
            pool[103] = _neighbour_fraction(keep)
            pool[104:109] = _centre_block(img, keep, 1)
            pool[109:117] = _grid_block(img, keep)
            bands, span = _band_block(img, keep)
            pool[117:148] = bands
            pool[172] = span
            pool[148:164] = _hue_block(img, keep, hi, lo)
            pool[164:171] = _linear_block(img, keep, n_all, 1)
    return pool, info


# ----------------------------------------------------------------------------- model


def evaluate_model(pool: np.ndarray, model: AwbModel) -> dict:
    """Hidden units, nearest prototype and its regressor outputs ``(u, v)`` [CODE]."""
    x = pool[model.feat_idx]
    with np.errstate(divide="ignore", invalid="ignore"):
        z = np.where(model.feat_scale != 0, (x - model.feat_mean) / model.feat_scale, 0.0)
    h = model.hidden @ z
    d = ((model.centres - h[None, :]) ** 2).sum(axis=1)
    us = [sround(float(np.dot(model.u_w[p], pool[list(model.u_idx[p])]))) for p in range(model.n_reg)]
    vs = [sround(float(np.dot(model.v_w[p], pool[list(model.v_idx[p])]))) for p in range(model.n_reg)]
    p = int(np.argmin(d))  # first minimum (strict '<' scan)
    return {"features": x, "z": z, "hidden": h, "dist2": d, "proto": p,
            "u_all": us, "v_all": vs, "u": us[p], "v": vs[p]}


def confidence(u: int, v: int, avg_r: float, avg_g: float, film_end) -> dict:
    """``W = W1 W2 W3 W4`` [CODE] FUN_1004e768 (see module docstring)."""
    fe = np.asarray(film_end, dtype=np.int64).reshape(3)
    if fe[0] == 0:
        fe = np.asarray(fas.DEFAULT_FILM_END, dtype=np.int64)
    d = float(fe.sum()) / 3.0
    m = (float(avg_r) + 2.0 * float(avg_g)) / 3.0
    if m > d + W1_SPAN:
        w1 = 1.0
    else:
        w1 = (max(m, d) - d) / W1_SPAN
    mm = max(m, d)
    if (m < W2_KNEE + d) or (W2_END + d < m):
        w2 = 1.0 if m <= W2_END + d else 0.0
    else:
        w2 = W2_B * (mm - d) + W2_A
    w3 = 1.0 if (abs(int(u)) < W3_LIMIT and abs(int(v)) < W3_LIMIT) else 0.0
    if int(u) < 0 and int(v) < 0:
        a = float(u) * W4_COS
        b = float(v) - 0.5 * float(u)
        r = (b * b + a * a) ** 0.5
        if r < W4_R0:
            w4 = 1.0
        elif r <= W4_R1:
            w4 = 2.0 + W4_SLOPE * r
        else:
            w4 = 0.0
    else:
        w4 = 1.0
    return {"W1": float(w1), "W2": float(w2), "W3": float(w3), "W4": float(w4),
            "W": float(w1 * w2 * w3 * w4), "m": m, "d": d, "m_minus_d": m - d}


def auto_wb_codes(d, d_mid=None, base_density=None, model: AwbModel | None = None, *,
                  path=None) -> dict:
    """Run the NegaAwbParam auto colour balance on a base-removed density image.

    Returns ``{"dR", "dG", "dB", "proto", "u", "v", "W1".."W4", "W", ...}``
    (``dG = 0`` [CODE]); codes on the 512 codes/D hub.
    """
    model = load_negaawb(path) if model is None else model
    fe = fas.film_end_codes(base_density)
    small = fas.analysis_image(np.asarray(d, dtype=np.float64))
    img = fas.density_to_hub(small, d_mid, fe)
    pool, info = feature_pool(img)
    ev = evaluate_model(pool, model)
    raw = fe[None, None, :] + fas.balanced_density(small, d_mid) * fas.CODES_PER_D
    avg = raw.reshape(-1, 3).mean(axis=0)
    w = confidence(ev["u"], ev["v"], avg[0], avg[1], fe)
    dr = sround(ev["u"] * w["W"])
    db = sround(ev["v"] * w["W"])
    return {
        "dR": int(dr), "dG": 0, "dB": int(db),
        "proto": ev["proto"], "u": int(ev["u"]), "v": int(ev["v"]),
        "u_all": [int(x) for x in ev["u_all"]], "v_all": [int(x) for x in ev["v_all"]],
        "dist2": [float(x) for x in ev["dist2"]],
        **{k: w[k] for k in ("W1", "W2", "W3", "W4", "W", "m_minus_d")},
        "film_end": [int(x) for x in fe],
        "hub_mean": [float(x) for x in img.reshape(-1, 3).mean(axis=0)],
        "analysis_shape": list(img.shape[:2]),
        "features": [float(x) for x in ev["features"]],
        "z_absmax": float(np.max(np.abs(ev["z"]))),
        **info,
    }


def apply_gray_balance(d, gb, density_per_code: float = 1.0 / fas.CODES_PER_D):
    """GRAY_BALANCE ``y = x + gb`` [CODE] FUN_1003b024, as density ``d_c += gb_c / 512``."""
    g = np.asarray(gb, dtype=np.float64).reshape(3) * float(density_per_code)
    out = np.asarray(d, dtype=np.float64) + g
    if hasattr(d, "base_removed"):
        out = type(d)(out, base_removed=d.base_removed)
    return out
