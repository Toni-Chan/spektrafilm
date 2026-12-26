"""Optional Frontier preference-look stages decoded from ColorData.dat and FdiaPreference.

STDTONE set A, COLOR3D set A and CHROMA run in the 10-bit PD code domain,
after Hyper Tone and before the FS3D_PD2Srgb LUT. They are off by default.

The ColorData.dat tables are Fujifilm data and are not shipped in this
repository. Point ``SPEKTRAFILM_COLORDATA`` at a copy, or drop the file in
``spektrafilm/data/scanners/frontier_vm/ColorData.dat`` (gitignored).

Sources (see docs/frontier/evidence.md):

* STDTONE / COLOR3D offsets and stage types: [CODE] FdiaPreference.dll
  ``CNegaPreference::GetProfile`` @ 0x1000ba78 and ``FUN_10006588`` @ 0x10006588,
  ColorData.dat size 0x13c880, STDTONE set A at 0x404, COLOR3D set A at 0xdc04.
* CHROMA formula: [CODE] FdiaPreference.dll ``FUN_10007fe4`` @ 0x10007fe4,
  constants at 0x100121c0..e0; s = -9 is special-cased to full desaturation.
* Stage order STDTONE → CHROMA → COLOR3D is [ESTIMATE], from IceScript.ini
  section order, not a traced run-time engine.
* Mapping our encoded sRGB into 10-bit PD uses the same invert-neutral-axis
  rule as ``apply_pd2srgb`` ([ESTIMATE] placeholder; the simulation has no
  native PD signal). 10-bit channel order R, G, B is the same assumption as
  the input matrix.
* After ``12TO10_1DTBL``, the 10-bit bus shared by HYPER_TONE, STDTONE,
  CHROMA, COLOR3D and FS3D_PD2Srgb is increasing-lightness RGB: [DATA]
  FS3D_PD2Srgb maps (0,0,0) → sRGB black and (max,max,max) → white,
  (max,0,0) is red; Setup12_10.dat and PD10_8.prf are polarity-preserving;
  STDTONE set A is an increasing S-curve. See docs/frontier/evidence.md V23.
* Default ``look_domain='rgb'`` follows that verified polarity (user
  decision 2026-12-01). ``look_domain='cmy'`` remains an optional
  [ESTIMATE] / experimental look-match: it inverts 10-bit codes (1023 − x)
  around STDTONE / CHROMA / COLOR3D only and inverts back; HYPER_TONE and
  the FS3D_PD2Srgb LUT stay in RGB polarity. Residual colour shifts versus
  camera JPEGs or emulation LUTs are more likely to come from upstream
  mismatches (CCD-to-density scale, Setup12_10, stock model) than from
  look-table polarity.
* HYPER_TONE (Tone Adjust / manualHypertone) runs *before* the optional
  CMY invert, in RGB polarity, then STDTONE → CHROMA → COLOR3D. Stage
  order is [CODE] from IceScriptCore @ 0x100363e8, with a residual
  [ESTIMATE] that Execute() was not single-stepped.
* ``stdtone_strength`` in [0, 1] blends the STDTONE table toward identity.
  The default is an [ESTIMATE], tuned on two frames, not a Fujifilm value.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from spektrafilm.model.frontier_hypertone import DEFAULT_TONE_ADJUST
from spektrafilm.model.frontier_vm import _data_dir, _trilinear

COLORDATA_ENV = "SPEKTRAFILM_COLORDATA"
COLORDATA_SIZE = 0x13C880
STDTONE_A_OFFSET = 0x404
COLOR3D_A_OFFSET = 0xDC04
COLOR3D_AXIS_STRIDE = 0x44
COLOR3D_DATA_OFFSET = 0xCC  # 3 * 0x44
STDTONE_N = 1024
COLOR3D_N = 32
# 10-bit code used for the CMY invert (1023 − x). The H5 diagnosis used
# this, not 1020 (the last FS3D node).
PD_CODE_MAX = 1023.0
LOOK_DOMAINS = ("rgb", "cmy")
# Default when the preference stages are on. [DATA]/[CODE] increasing-
# lightness RGB polarity after 12TO10 (user decision 2026-12-01).
# ``cmy`` remains available as an [ESTIMATE] experimental look-match.
# See evidence.md V23.
DEFAULT_LOOK_DOMAIN = "rgb"
# Blend of STDTONE set A toward identity. [ESTIMATE] placeholder, chosen
# 2026-11-28 after an exposure-matched sweep on T1101248 and PS522328:
# 0.75 best matches the contrasty T110 Sony JPEG at ~+0.83 stop; the PS
# frame prefers a lower strength. Two frames only. Not a Fujifilm value.
DEFAULT_STDTONE_STRENGTH = 0.75


class ColorDataNotFoundError(FileNotFoundError):
    """Raised when STDTONE or COLOR3D is requested but ColorData.dat is absent."""


def resolve_colordata_path(path: str | os.PathLike | None = None) -> Path:
    """Return the ColorData.dat path, or raise ColorDataNotFoundError."""
    candidates = []
    if path is not None:
        candidates.append(Path(path))
    env = os.environ.get(COLORDATA_ENV)
    if env:
        candidates.append(Path(env))
    candidates.append(Path(_data_dir()) / "ColorData.dat")
    for p in candidates:
        if p.is_file():
            return p
    raise ColorDataNotFoundError(
        "ColorData.dat not found (Fujifilm preference tables, not shipped). "
        f"Set {COLORDATA_ENV} to the file, or place it at "
        f"{Path(_data_dir()) / 'ColorData.dat'}."
    )


def _read_colordata(path: str | os.PathLike | None = None) -> bytes:
    p = resolve_colordata_path(path)
    data = p.read_bytes()
    if len(data) != COLORDATA_SIZE:
        raise ValueError(f"ColorData.dat at {p} is {len(data)} bytes, expected {COLORDATA_SIZE}")
    return data


def load_stdtone_a(path: str | os.PathLike | None = None) -> np.ndarray:
    """STDTONE set A: shape (3, 1024) float, 10-bit codes. [CODE] offset 0x404."""
    return _load_stdtone_a(str(resolve_colordata_path(path)))


@lru_cache(maxsize=4)
def _load_stdtone_a(resolved: str) -> np.ndarray:
    raw = np.frombuffer(_read_colordata(resolved), dtype="<u2", offset=STDTONE_A_OFFSET, count=3 * STDTONE_N)
    return raw.reshape(3, STDTONE_N).astype(np.float64)


def load_color3d_a(path: str | os.PathLike | None = None) -> tuple[np.ndarray, np.ndarray]:
    """COLOR3D set A: (nodes (32,) float, table (32, 32, 32, 3) float), 10-bit codes.

    [CODE] offset 0xdc04. Axis 0 is the outermost index. Nodes and output are
    10-bit PD codes. RGB channel order is an assumption ([ESTIMATE]).
    """
    return _load_color3d_a(str(resolve_colordata_path(path)))


@lru_cache(maxsize=4)
def _load_color3d_a(resolved: str) -> tuple[np.ndarray, np.ndarray]:
    data = _read_colordata(resolved)
    off = COLOR3D_A_OFFSET
    nodes = []
    for ax in range(3):
        n = int(np.frombuffer(data, dtype="<i4", offset=off + ax * COLOR3D_AXIS_STRIDE, count=1)[0])
        if n != COLOR3D_N:
            raise ValueError(f"COLOR3D set A axis {ax} has n={n}, expected {COLOR3D_N}")
        nodes.append(np.frombuffer(data, dtype="<u2",
                                   offset=off + ax * COLOR3D_AXIS_STRIDE + 4, count=COLOR3D_N).astype(np.float64))
    if not all(np.array_equal(n, nodes[0]) for n in nodes):
        raise ValueError("COLOR3D set A axis node tables differ; this loader expects a common grid")
    table = np.frombuffer(data, dtype="<u2", offset=off + COLOR3D_DATA_OFFSET,
                          count=COLOR3D_N ** 3 * 3).reshape(COLOR3D_N, COLOR3D_N, COLOR3D_N, 3)
    return nodes[0], table.astype(np.float64)


def apply_stdtone(pd: np.ndarray, table: np.ndarray | None = None,
                  strength: float = 1.0) -> np.ndarray:
    """Per-channel 1D LUT on 10-bit PD codes, linearly interpolated. [CODE] table values.

    ``strength`` in [0, 1] blends the table toward the identity
    ``table[i] = i``. 1 is the official set A curve; 0 is a no-op.
    Callers that want the softened default pass ``DEFAULT_STDTONE_STRENGTH``.
    """
    strength = float(strength)
    if strength < 0.0 or strength > 1.0:
        raise ValueError(f"stdtone_strength must be in [0, 1], got {strength}")
    if table is None:
        table = load_stdtone_a()
    if strength == 0.0:
        return np.clip(np.asarray(pd, dtype=np.float64), 0.0, STDTONE_N - 1)
    if strength != 1.0:
        identity = np.arange(STDTONE_N, dtype=np.float64)
        table = (1.0 - strength) * identity + strength * np.asarray(table, dtype=np.float64)
    x = np.clip(np.asarray(pd, dtype=np.float64), 0.0, STDTONE_N - 1)
    i0 = np.floor(x).astype(np.intp)
    i1 = np.minimum(i0 + 1, STDTONE_N - 1)
    f = x - i0
    out = np.empty_like(x)
    for ch in range(3):
        t = table[ch]
        out[..., ch] = t[i0[..., ch]] * (1.0 - f[..., ch]) + t[i1[..., ch]] * f[..., ch]
    return out


def apply_color3d(pd: np.ndarray, nodes: np.ndarray | None = None, table: np.ndarray | None = None) -> np.ndarray:
    """Trilinear 32³ LUT on 10-bit PD codes. [CODE] ColorData.dat 0xdc04."""
    if nodes is None or table is None:
        nodes, table = load_color3d_a()
    return _trilinear(nodes, table, np.asarray(pd, dtype=np.float64))


def apply_chroma(pd: np.ndarray, s: float) -> np.ndarray:
    """CHROMA on 10-bit PD: ``out = mean + (1 + 0.06 s)(in - mean)``.

    ``s`` is in [-9, 9]. Equal-weight RGB mean. At ``s == -9`` the matrix is
    special-cased to full desaturation (all entries 1/3).
    [CODE] FdiaPreference.dll FUN_10007fe4 @ 0x10007fe4, constants
    0x100121c0 = 1, 0x100121e0 = 0.04, 0x100121d8 = -0.02, 0x100121d0 = -2/3,
    0x100121c8 = 1/3. Equivalent form: diagonal 1+0.04s, off-diagonal -0.02s
    (rows sum to 1), which is ``mean + (1 + 0.06 s)(in - mean)``.
    """
    s = float(s)
    if s < -9 or s > 9:
        raise ValueError(f"chroma s must be in [-9, 9], got {s}")
    x = np.asarray(pd, dtype=np.float64)
    if s == 0.0:
        return x
    mean = x.mean(axis=-1, keepdims=True)
    if s == -9.0:
        return np.broadcast_to(mean, x.shape).copy()
    return mean + (1.0 + 0.06 * s) * (x - mean)


def apply_preference_look(pd: np.ndarray, *, stdtone: bool = False, chroma: float = 0.0,
                          color3d: bool = False, look_domain: str = DEFAULT_LOOK_DOMAIN,
                          stdtone_strength: float = DEFAULT_STDTONE_STRENGTH,
                          tone_adjust: str = DEFAULT_TONE_ADJUST,
                          hypertone_spatial: bool = True) -> np.ndarray:
    """Apply enabled 10-bit stages in IceScriptCore order.

    Order is HYPER_TONE (Tone Adjust) → STDTONE → CHROMA → COLOR3D.
    HYPER_TONE placement before the look tables is [CODE]
    (IceScriptCore @ 0x100363e8); residual [ESTIMATE]: Execute() was
    not single-stepped.

    HYPER_TONE always runs in increasing-lightness RGB polarity.
    ``look_domain='cmy'`` is an optional [ESTIMATE] invert (``1023 − x``)
    around STDTONE / CHROMA / COLOR3D only; the invert is *not* applied
    to HYPER_TONE or to the FS3D_PD2Srgb LUT. Default ``look_domain`` is
    ``'rgb'``. ``tone_adjust='standard'`` is a no-op. See
    docs/frontier/evidence.md V23 and V25.
    """
    from spektrafilm.model.frontier_hypertone import apply_hypertone, tone_adjust_is_noop

    if look_domain not in LOOK_DOMAINS:
        raise ValueError(f"look_domain must be one of {LOOK_DOMAINS}, got {look_domain!r}")
    out = np.asarray(pd, dtype=np.float64)
    if not tone_adjust_is_noop(tone_adjust):
        out = apply_hypertone(out, tone_adjust=tone_adjust, spatial=hypertone_spatial)
    if look_domain == "cmy":
        out = PD_CODE_MAX - out
    if stdtone:
        out = apply_stdtone(out, strength=stdtone_strength)
    if chroma != 0.0:
        out = apply_chroma(out, chroma)
    if color3d:
        out = apply_color3d(out)
    if look_domain == "cmy":
        out = PD_CODE_MAX - out
    return out
