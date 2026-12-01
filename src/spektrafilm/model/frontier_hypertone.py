"""Frontier HYPER_TONE (Tone Adjust / manualHypertone) in the 10-bit domain.

HYPER_TONE runs after ``12TO10_1DTBL`` and before ``MONOTONE → STDTONE →
CHROMA → COLOR3D``, on increasing-lightness RGB 10-bit codes. It is off
by default (``tone_adjust='standard'`` is a no-op and does not need the
base table).

The correction-table source is Fujifilm ``NegaRefParam.dat`` (not shipped).
Point ``SPEKTRAFILM_NEGAREFPARAM`` at a copy, or drop the file in
``spektrafilm/data/scanners/frontier_vm/NegaRefParam.dat`` (gitignored).

Sources (see docs/frontier/evidence.md V15, V23, V25):

* Stage order HYPER_TONE before MONOTONE/STDTONE/CHROMA/COLOR3D: [CODE]
  IceScriptCore.dll stage-name table @ 0x100363e8 (and FdiaSetup /
  CNegaPreference::GetProfile). Residual [ESTIMATE]: CreateScript /
  Execute() was not single-stepped.
* T-table construction and engine: [CODE] FdiaSetup FUN_100502b0 /
  FUN_10050684; FdiaBase FdiaHyperTone @ 0x100587e0, FUN_100588d0,
  FUN_10059550. L = (40R + 48G + 40B) / 128; out = clamp(in + T[L']/4,
  0, 1023) added equally to R, G, B.
* 7 Tone Adjust presets (highlight, shadow) levels: [CODE] ConvPrmCond
  mapping of the 0..6 index to ±50 or 0 (Standard, All Hard, All Soft,
  Highlight Hard/Soft, Shadow Hard/Soft).
* ``k = level/50`` feeding FdiaHyperTone_Init kH / kS from
  ``manualHypertone`` hilightLev / shadowLev is [ESTIMATE] (last hop:
  SetFdiaManualHyperTone is a separate setter from SetFdiaHyperTone).
* Base table at NegaRefParam.dat +0x7490 is [ESTIMATE] source (FUN_100502b0
  reads param_2+0x7490; the pointer chain to that file was not fully
  followed, but the table shape fits).
* Full-resolution vs downscaled HYPER_TONE buffer is [ESTIMATE]. This
  implementation runs at the pipeline image resolution. Shipped IIR
  coefficients (DotageRefParam α = 50/128 and 64/128, Lutw = [12, 8, 0,
  ...]) have a ~1–1.5 px e-folding if they really run at full res.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from spektrafilm.model.frontier_vm import _data_dir

NEGAREF_ENV = "SPEKTRAFILM_NEGAREFPARAM"
NEGAREF_SIZE = 0xE528
HYPERTONE_BASE_OFFSET = 0x7490
HYPERTONE_BASE_N = 1024
PD_CODE_MAX = 1023.0

# (hilightLev, shadowLev). [CODE] ConvPrmCond defaults (ConvPrmCond.ini
# is absent on the analysed VM).
TONE_ADJUST_PRESETS: dict[str, tuple[int, int]] = {
    "standard": (0, 0),
    "all_hard": (50, 50),
    "all_soft": (-50, -50),
    "highlight_hard": (50, 0),
    "highlight_soft": (-50, 0),
    "shadow_hard": (0, 50),
    "shadow_soft": (0, -50),
}
DEFAULT_TONE_ADJUST = "standard"

# [CODE] FdiaSetup FUN_100502b0: k = user_level / 50, T clamp ±0x333.
# That manualHypertone ±50 occupy those user slots is [ESTIMATE].
_LEVEL_SCALE = 50.0
_T_BUILD_CLAMP = 819  # 0x333
_T_MONOTONE_CLAMP = 1024  # 0x400, after FUN_10050684

# [CODE] DotageRefParam.dat: every shipped record is
# (group_delay, small_α·128, big_α·128, big_hinit·128, small_hinit·128)
# = (48, 50, 64, 80, 50). LutwRefParam.dat tables are all {12, 8, 0, ...}.
_GROUP_DELAY = 48
_SMALL_A = 50
_SMALL_HINIT = 50
_BIG_A = 64
_BIG_HINIT = 80
_LUTW = np.zeros(512, dtype=np.float64)
_LUTW[0] = 12.0
_LUTW[1] = 8.0

# Luminance weights ×128 = 40, 48, 40. [CODE] FdiaSetup 0x10146a40/48
# (wR = 0.3125, wG = 0.375, wB = 0.3125).
_LW = np.array([40.0, 48.0, 40.0])


class NegaRefParamNotFoundError(FileNotFoundError):
    """Raised when HYPER_TONE needs NegaRefParam.dat and the file is absent."""


def resolve_negaref_path(path: str | os.PathLike | None = None) -> Path:
    """Return the NegaRefParam.dat path, or raise NegaRefParamNotFoundError."""
    candidates = []
    if path is not None:
        candidates.append(Path(path))
    env = os.environ.get(NEGAREF_ENV)
    if env:
        candidates.append(Path(env))
    candidates.append(Path(_data_dir()) / "NegaRefParam.dat")
    for p in candidates:
        if p.is_file():
            return p
    raise NegaRefParamNotFoundError(
        "NegaRefParam.dat not found (Fujifilm HYPER_TONE base table, not shipped). "
        f"Set {NEGAREF_ENV} to the file, or place it at "
        f"{Path(_data_dir()) / 'NegaRefParam.dat'}."
    )


def _read_negaref(path: str | os.PathLike | None = None) -> bytes:
    p = resolve_negaref_path(path)
    data = p.read_bytes()
    if len(data) != NEGAREF_SIZE:
        raise ValueError(f"NegaRefParam.dat at {p} is {len(data)} bytes, expected {NEGAREF_SIZE}")
    return data


def load_hypertone_base(path: str | os.PathLike | None = None) -> np.ndarray:
    """HYPER_TONE base table: shape (1024,) int16.

    [ESTIMATE] source: NegaRefParam.dat +0x7490 (see module docstring).
    Values are signed 1/4-code units. Shadows are large positive (~+1152
    at L=0); highlights are negative (~−512 at L=1023).
    """
    return _load_hypertone_base(str(resolve_negaref_path(path)))


@lru_cache(maxsize=4)
def _load_hypertone_base(resolved: str) -> np.ndarray:
    raw = np.frombuffer(
        _read_negaref(resolved), dtype="<i2",
        offset=HYPERTONE_BASE_OFFSET, count=HYPERTONE_BASE_N,
    )
    return np.array(raw, dtype=np.int16, copy=True)


def tone_adjust_levels(preset: str) -> tuple[int, int]:
    """Return (hilightLev, shadowLev) for a Tone Adjust preset name."""
    if preset not in TONE_ADJUST_PRESETS:
        raise ValueError(
            f"tone_adjust must be one of {tuple(TONE_ADJUST_PRESETS)}, got {preset!r}"
        )
    return TONE_ADJUST_PRESETS[preset]


def tone_adjust_is_noop(preset: str) -> bool:
    """True when the preset is Standard (0, 0) and HYPER_TONE is a no-op."""
    h, s = tone_adjust_levels(preset)
    return h == 0 and s == 0


def build_hypertone_t(
    base: np.ndarray | None = None,
    highlight_level: float = 0.0,
    shadow_level: float = 0.0,
    *,
    path: str | os.PathLike | None = None,
) -> np.ndarray:
    """Build the 1024-entry signed T table in 1/4-code units.

    ``T[i] = clamp(round(-base[i] * k), ±819)`` with ``kS = shadow_level/50``
    for i < 512 and ``kH = highlight_level/50`` for i ≥ 512, then
    ``i + T[i]/4`` is forced monotone outward from 512 and T is clamped
    to ±1024. [CODE] FUN_100502b0 / FUN_10050684.

    ``k = level/50`` as the link from Tone Adjust ±50 into these slots is
    [ESTIMATE]. When both levels are 0 the table is all zeros (Standard
    no-op) and ``base`` is not required.
    """
    k_h = float(highlight_level) / _LEVEL_SCALE
    k_s = float(shadow_level) / _LEVEL_SCALE
    if k_h == 0.0 and k_s == 0.0:
        return np.zeros(HYPERTONE_BASE_N, dtype=np.int16)
    if base is None:
        base = load_hypertone_base(path)
    base = np.asarray(base, dtype=np.float64).reshape(HYPERTONE_BASE_N)
    t = np.empty(HYPERTONE_BASE_N, dtype=np.float64)
    t[:512] = np.clip(np.round(-base[:512] * k_s), -_T_BUILD_CLAMP, _T_BUILD_CLAMP)
    t[512:] = np.clip(np.round(-base[512:] * k_h), -_T_BUILD_CLAMP, _T_BUILD_CLAMP)
    return _enforce_monotone_outward(t)


def _enforce_monotone_outward(t: np.ndarray) -> np.ndarray:
    """Force ``f[i] = i + T[i]/4`` monotone outward from 512; clamp T to ±1024.

    [CODE] FUN_10050684: walking down from 512, f[i] = min(f[i], f[i+1]);
    walking up, f[i] = max(f[i], f[i-1]); T[i] = round((f[i] - i) * 4),
    then clamp to ±0x400.
    """
    idx = np.arange(HYPERTONE_BASE_N, dtype=np.float64)
    f = idx + t.astype(np.float64) / 4.0
    for i in range(511, -1, -1):
        if f[i] > f[i + 1]:
            f[i] = f[i + 1]
    for i in range(513, HYPERTONE_BASE_N):
        if f[i] < f[i - 1]:
            f[i] = f[i - 1]
    out = np.clip(np.round((f - idx) * 4.0), -_T_MONOTONE_CLAMP, _T_MONOTONE_CLAMP)
    return out.astype(np.int16)


def _iir_rows(plane: np.ndarray, a: int, hinit: int, delay: int) -> np.ndarray:
    """Zero-phase two-sided exponential IIR along axis 1 (rows).

    [CODE] FUN_100588d0: ``s ← (s·a)/128 + x·128``,
    ``y = min(((128 − a)·s)/16384, 1023)``, ``s0 = x0·hinit``.
    Edges are extended by ``delay`` samples ([CODE] group_delay). The
    recurrence is applied in float so DC gain stays 1; integer inputs
    match the official path to within rounding of the original >> shifts.
    """
    plane = np.asarray(plane, dtype=np.float64)
    if plane.shape[1] == 0:
        return plane
    pad = np.pad(plane, ((0, 0), (delay, delay)), mode="edge")
    af = a / 128.0
    scale = (128 - a) / 16384.0
    s = pad[:, 0] * hinit
    y = np.empty_like(pad, dtype=np.float64)
    for i in range(pad.shape[1]):
        s = s * af + pad[:, i] * 128.0
        y[:, i] = np.minimum(s * scale, PD_CODE_MAX)
    s = y[:, -1] * hinit
    for i in range(pad.shape[1] - 1, -1, -1):
        s = s * af + y[:, i] * 128.0
        y[:, i] = np.minimum(s * scale, PD_CODE_MAX)
    return y[:, delay:delay + plane.shape[1]]


def _separable_blur(luma: np.ndarray, a: int, hinit: int, delay: int) -> np.ndarray:
    """Horizontal then vertical two-sided IIR. [ESTIMATE] full-res buffer."""
    horiz = _iir_rows(luma, a, hinit, delay)
    return _iir_rows(horiz.T, a, hinit, delay).T


def _luminance(pd: np.ndarray) -> np.ndarray:
    """``L = (40R + 48G + 40B) / 128`` on 10-bit codes. [CODE] weighted mode."""
    return pd @ (_LW / 128.0)


def _lookup_t(lp: np.ndarray, table: np.ndarray) -> np.ndarray:
    x = np.clip(np.asarray(lp, dtype=np.float64), 0.0, PD_CODE_MAX)
    i0 = np.floor(x).astype(np.intp)
    i1 = np.minimum(i0 + 1, HYPERTONE_BASE_N - 1)
    f = x - i0
    t = np.asarray(table, dtype=np.float64)
    return t[i0] * (1.0 - f) + t[i1] * f


def apply_hypertone(
    pd: np.ndarray,
    table: np.ndarray | None = None,
    *,
    tone_adjust: str = DEFAULT_TONE_ADJUST,
    spatial: bool = True,
    path: str | os.PathLike | None = None,
) -> np.ndarray:
    """Apply HYPER_TONE to 10-bit increasing-lightness RGB codes.

    ``tone_adjust='standard'`` (or a zero table) is a no-op and does not
    load NegaRefParam.dat. ``spatial=False`` skips the IIR and uses the
    uniform-field path ``L' = L − Lutw[0]`` (= L − 12), which is the
    form baked into a 3D LUT. Running the IIR at the full pipeline
    resolution is [ESTIMATE] (the stage may have used a downscaled
    buffer).
    """
    if table is None:
        if tone_adjust_is_noop(tone_adjust):
            return np.asarray(pd, dtype=np.float64)
        h, s = tone_adjust_levels(tone_adjust)
        table = build_hypertone_t(highlight_level=h, shadow_level=s, path=path)
    table = np.asarray(table)
    if np.all(table == 0):
        return np.asarray(pd, dtype=np.float64)

    x = np.asarray(pd, dtype=np.float64)
    # Normalise to (H, W, 3). A (N, 3) vector is a 1-row image; a LUT
    # grid should pass spatial=False so the IIR does not blur across nodes.
    if x.ndim == 3 and x.shape[-1] == 3:
        rgb = x
    elif x.ndim == 2 and x.shape[-1] == 3:
        rgb = x.reshape(1, -1, 3)
    else:
        rgb = x.reshape(1, -1, 3)

    luma = _luminance(rgb)
    if spatial and (rgb.shape[0] * rgb.shape[1] > 1):
        small = _separable_blur(luma, _SMALL_A, _SMALL_HINIT, _GROUP_DELAY)
        big = _separable_blur(luma, _BIG_A, _BIG_HINIT, _GROUP_DELAY)
    else:
        small = luma
        big = luma
    delta = small - big
    abs_d = np.abs(delta)
    idx = np.minimum(np.floor(abs_d).astype(np.intp), 511)
    lut = _LUTW[idx]
    # FUN_10059550 only negates Lutw when d < 0, so d == 0 subtracts Lutw[0]
    # (+12). [CODE]
    lut = np.where(delta < 0.0, -lut, lut)
    lp = np.clip(small - lut, 0.0, PD_CODE_MAX)
    corr = _lookup_t(lp, table) / 4.0
    out = np.clip(rgb + corr[..., None], 0.0, PD_CODE_MAX)
    return out.reshape(x.shape) if out.shape != x.shape else out
