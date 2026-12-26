"""Frontier negative auto-setup helpers and auto ``CONTRAST`` (opt-in, off by default).

Shared by the three Tier 2 auto-setup stages (runtime order **[CODE]**, worker
``FUN_10052568`` / emitter ``FUN_10025a24`` in FdiaSetup ``V2_5_1_09``)::

    FILM_END -> GRAY_BALANCE (auto WB, frontier_auto_wb)
             -> DENSITY (C from the NegaAeParam model, frontier_ae_model)
             -> DCMY -> CONTRAST (auto k, this module) -> RANGE_ADJ -> 12TO10

Spec: ``AUTO_COLOR_AND_AE_FEATURES.md`` §1, §2, §4.1, §5, §6 and
``AUTO_EXPOSURE.md`` in the VM findings (not in this repo); see
docs/frontier/evidence.md V28-V30.

Labels: **[CODE]** read from FdiaSetup instructions (function VA or constant);
**[DATA]** read from a parameter file at a given offset; **[ESTIMATE]**
inference or a simulation mapping not proven in code.

Hub mapping (the 12-bit bus the auto-setup analysis reads):

* Scale: 512 codes per 1.0 D **[CODE]** (``FUN_1004d9c8`` ``10^(code/512)``,
  ``NegaRef+0x30 = 512``).
* Film-end codes ``fe_c = base_density_c * 512`` from the stock's simulated
  film base **[ESTIMATE]** (the scanner measures ``dwBaseDensityR/G/B`` /
  detects the base per frame; spektrafilm knows the stock base exactly).
  Default when unknown: ``NegaRef 0x38..0x3c = (130, 350, 423)`` **[DATA]**.
* Raw (pre-``FILM_END``) code ``raw_c = fe_c + d_c * 512``; post-``FILM_END``
  code with ``s = 1024`` and ``o_c = fe_G - fe_c`` (``FUN_100493d0``)::

      hub_c = clamp(o_c + 512 + s raw_c / 1024, 0, 4095) = 512 + fe_G + d_c * 512

  The ``y = o + 512 + s x / 1024`` LUT is **[CODE]** (``FUN_100496f0``); the
  offset algebra is **[ESTIMATE]**. Support: with a typical 0.55 D frame and
  ``fe_G = 350`` the hub mean is ~1150 codes, which reproduces the
  ``NegaAwbParam.dat`` norm-table means of ``r = R/(R+G+B) = 0.337`` and
  ``b = 0.330`` around ``G-R = -14.7``, ``G-B = 11.5`` (implied mean level
  ~1140-1170 codes) **[DATA]** + arithmetic.
* ``d_c`` is the base-removed density **after the stock mid-grey balance**
  ``d_c - d_mid_c + d_mid_G`` **[ESTIMATE]**: spektrafilm's ``apply_gradation``
  already plays the per-stock grey-balance role, so the auto stages see a
  stock-neutral hub and only correct the scene.
* Analysis image: block mean down to at most 200 x 200 pixels **[ESTIMATE]**
  (the AE region map at ``work+40000`` is 200 x 200 bytes with row stride 200
  **[CODE]** ``FUN_10037170``; the prescan size is not traced).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import numpy as np

CODES_PER_D = 512                     # [CODE] FUN_1004d9c8 / NegaRef+0x30
HUB_PIVOT = 512                       # [CODE] FILM_END LUT "+512" / COEF pivot
CODE_MAX_12 = 4095
ANALYSIS_MAX = 200                    # [CODE] 200 x 200 region map; [ESTIMATE] as image size
DEFAULT_FILM_END = (130, 350, 423)    # [DATA] NegaRefParam 0x38..0x3c
AE_CROP_PERCENT = (5, 5)              # [DATA] NegaRef+0x34/+0x36 = 5/5; [ESTIMATE] percent margins

# NegaRefParam.dat tables [DATA] (offsets used by FdiaSetup [CODE])
NEGAREF_CONTRAST_K = 0x208A           # 256 x int16, CONTRAST k (FUN_100551d8)
NEGAREF_AE_BIN_WEIGHT = 0x228A        # 1024 x int16, subject bin weight (FUN_10037170)
NEGAREF_AE_SPATIAL_WEIGHT = 0x3B92    # 100 x int16, row/col spatial weight (FUN_10037170)

# Auto CONTRAST [CODE] FUN_100551d8
CONTRAST_K_IDENTITY = 1000
DEFAULT_AUTO_CONTRAST = False
DEFAULT_AUTO_CONTRAST_COVERAGE = 100.0   # [ESTIMATE] COL_POINT not traced; safe default


# ----------------------------------------------------------------------------- NegaRefParam


def resolve_negaref(path: str | os.PathLike | None = None) -> Path:
    """NegaRefParam.dat path (``SPEKTRAFILM_NEGAREFPARAM`` or the gitignored data dir)."""
    from spektrafilm.model.frontier_hypertone import resolve_negaref_path
    return resolve_negaref_path(path)


@lru_cache(maxsize=4)
def _negaref_tables(resolved: str) -> dict:
    from spektrafilm.model.frontier_hypertone import NEGAREF_SIZE
    data = Path(resolved).read_bytes()
    if len(data) != NEGAREF_SIZE:
        raise ValueError(f"NegaRefParam.dat at {resolved} is {len(data)} bytes, expected {NEGAREF_SIZE}")

    def i16(off, n):
        t = np.frombuffer(data, dtype="<i2", count=n, offset=off).astype(np.int64)
        t.setflags(write=False)
        return t

    return {
        "contrast_k": i16(NEGAREF_CONTRAST_K, 256),
        "ae_bin_weight": i16(NEGAREF_AE_BIN_WEIGHT, 1024),
        "ae_spatial_weight": i16(NEGAREF_AE_SPATIAL_WEIGHT, 100),
        "header": i16(0, 0x4A // 2),
    }


def load_negaref_tables(path: str | os.PathLike | None = None) -> dict:
    """Auto-setup tables from NegaRefParam.dat [DATA]: ``contrast_k`` (256),
    ``ae_bin_weight`` (1024), ``ae_spatial_weight`` (100), ``header`` shorts."""
    return _negaref_tables(str(resolve_negaref(path)))


def load_contrast_table(path: str | os.PathLike | None = None) -> np.ndarray:
    """CONTRAST ``k`` table, NegaRefParam.dat ``+0x208A``, 256 x int16 [DATA].

    On the VM file: 1333 for ``idx <= 153`` (P97-P3 span <= 306 codes, ~0.6 D),
    ramping to 1000 by ``idx = 204`` (~0.8 D) and 1000 beyond.
    """
    return load_negaref_tables(path)["contrast_k"]


# ----------------------------------------------------------------------------- hub / analysis grid


def film_end_codes(base_density) -> np.ndarray:
    """Film-end (base) codes ``round(base_density * 512)`` per channel [ESTIMATE mapping]."""
    if base_density is None:
        return np.asarray(DEFAULT_FILM_END, dtype=np.int64)
    b = np.asarray(base_density, dtype=np.float64).reshape(3)
    return np.rint(b * CODES_PER_D).astype(np.int64)


def balanced_density(d, d_mid) -> np.ndarray:
    """Stock-grey-balanced base-removed density ``d_c - d_mid_c + d_mid_G`` [ESTIMATE]."""
    d = np.asarray(d, dtype=np.float64)
    if d_mid is None:
        return d
    dm = np.asarray(d_mid, dtype=np.float64).reshape(3)
    return d - dm + dm[1]


def density_to_hub(d, d_mid=None, film_end=None) -> np.ndarray:
    """Post-FILM_END 12-bit hub codes ``512 + fe_G + d_bal * 512`` (int, clamped) [ESTIMATE]."""
    fe = film_end_codes(None) if film_end is None else np.asarray(film_end, dtype=np.int64)
    x = HUB_PIVOT + fe[1] + balanced_density(d, d_mid) * CODES_PER_D
    return np.clip(np.rint(x), 0, CODE_MAX_12).astype(np.int64)


def analysis_image(img, max_size: int = ANALYSIS_MAX) -> np.ndarray:
    """Block-mean downsample of an (H, W, 3) image to at most ``max_size`` per side [ESTIMATE]."""
    a = np.asarray(img, dtype=np.float64)
    if a.ndim == 2:
        a = a[None, :, :]
    if a.ndim != 3 or a.shape[-1] != 3:
        raise ValueError(f"expected (H, W, 3) codes, got {a.shape}")
    h, w = a.shape[:2]
    f = int(np.ceil(max(h, w) / float(max_size)))
    if f <= 1:
        return a
    hh, ww = h // f, w // f
    if hh == 0 or ww == 0:
        return a
    return a[: hh * f, : ww * f].reshape(hh, f, ww, f, 3).mean(axis=(1, 3))


def hub_analysis_image(d, d_mid=None, film_end=None, max_size: int = ANALYSIS_MAX) -> np.ndarray:
    """(h, w, 3) int hub codes of the analysis grid (block mean in density, then hub)."""
    small = analysis_image(np.asarray(d, dtype=np.float64), max_size)
    return density_to_hub(small, d_mid, film_end)


def crop_margins(img, percent=AE_CROP_PERCENT) -> np.ndarray:
    """Crop ``percent`` of width / height from each side (``FUN_1003396c``) [ESTIMATE on unit]."""
    h, w = img.shape[:2]
    mx = int(w * percent[0] / 100)
    my = int(h * percent[1] / 100)
    if w - 2 * mx < 2 or h - 2 * my < 2:
        return img
    return img[my: h - my, mx: w - mx]


def luma_int(img) -> np.ndarray:
    """Integer ``(R + G + B) / 3`` luma plane [CODE] (``imul 0x55555556``, truncation)."""
    a = np.asarray(img, dtype=np.int64)
    return (a[..., 0] + a[..., 1] + a[..., 2]) // 3


def hist_levels(values, lo_pct: float = 3.0, hi_pct: float = 97.0, tail_pct: float = 1.0) -> dict:
    """``FUN_1003811c`` on a 4096-bin histogram [CODE structure; DATA percents].

    NegaRef shorts ``+4 = 1``, ``+6 = 3``, ``+8 = 99``, ``+0xA = 97``: returns the
    P97 / P3 levels (``A+0x28`` / ``A+0x2A``) and the means of the top / bottom
    1 % (``hi`` / ``lo``, work+0x29814 / +0x29816). Exact tie / rounding of the
    cumulative count is **[ESTIMATE]**.
    """
    v = np.sort(np.asarray(values, dtype=np.int64).ravel())
    n = v.size
    if n == 0:
        return {"p_lo": 0, "p_hi": 0, "hi": 0, "lo": 0}
    k_lo = min(n - 1, max(0, int(np.ceil(n * lo_pct / 100.0)) - 1))
    k_hi = min(n - 1, max(0, int(np.ceil(n * hi_pct / 100.0)) - 1))
    t = max(1, int(np.ceil(n * tail_pct / 100.0)))
    return {
        "p_lo": int(v[k_lo]),
        "p_hi": int(v[k_hi]),
        "hi": int(np.sum(v[-t:]) // t),
        "lo": int(np.sum(v[:t]) // t),
    }


# ----------------------------------------------------------------------------- auto CONTRAST


def contrast_index(p97: int, p3: int) -> int:
    """``idx = (P97 - P3) / 2`` of the ``(R+G+B)/3`` luma, clamped to ``0..255`` [CODE]."""
    return int(min(max(int((int(p97) - int(p3)) / 2), 0), 255))


def contrast_k_from_table(idx: int, table, coverage: float = DEFAULT_AUTO_CONTRAST_COVERAGE) -> int:
    """``k = 1000 + coverage (k_table[idx] - 1000) / 100`` [CODE] FUN_100551d8.

    ``coverage = clamp(133 - (COL_POINT*100/(w*h))*100/15, 0, 100)`` in the
    scanner; ``COL_POINT`` is not traced, so it is a parameter (default 100,
    i.e. full table value) **[ESTIMATE]**. Integer arithmetic, truncation
    **[ESTIMATE]** (``k`` is stored as a short at ``S+0x72c``).
    """
    t = np.asarray(table, dtype=np.int64)
    cov = float(min(max(float(coverage), 0.0), 100.0))
    kt = int(t[int(min(max(idx, 0), t.size - 1))])
    return int(CONTRAST_K_IDENTITY + int(cov * (kt - CONTRAST_K_IDENTITY) / 100.0))


def auto_contrast_k(hub_img, table, coverage: float = DEFAULT_AUTO_CONTRAST_COVERAGE, *,
                    crop: bool = True) -> dict:
    """Auto CONTRAST on the pre-CONTRAST 12-bit hub (luma P97 / P3, [CODE] FUN_100551d8).

    ``hub_img`` is (h, w, 3) codes at 512 codes/D. ``DENSITY`` is a uniform
    shift, so the span (and therefore ``k``) does not depend on where in the
    pipeline before ``CONTRAST`` it is measured. Returns ``k`` (1000 = identity)
    and the diagnostics ``p03``, ``p97``, ``idx``, ``k_table``, ``coverage``.
    """
    img = crop_margins(hub_img) if crop else hub_img
    lv = hist_levels(luma_int(img))
    idx = contrast_index(lv["p_hi"], lv["p_lo"])
    t = np.asarray(table, dtype=np.int64)
    k = contrast_k_from_table(idx, t, coverage)
    return {
        "k": int(k),
        "k_table": int(t[idx]),
        "idx": int(idx),
        "p03": int(lv["p_lo"]),
        "p97": int(lv["p_hi"]),
        "span_codes": int(lv["p_hi"] - lv["p_lo"]),
        "span_density": float(lv["p_hi"] - lv["p_lo"]) / CODES_PER_D,
        "coverage": float(min(max(float(coverage), 0.0), 100.0)),
    }
