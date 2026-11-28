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
* Whether higher PD codes mean a lighter print follows the FS3D_PD2Srgb
  neutral axis (higher node → higher sRGB) and is otherwise [ESTIMATE].
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import numpy as np

from spektrafilm.model.frontier_vm import _data_dir, _trilinear

COLORDATA_ENV = "SPEKTRAFILM_COLORDATA"
COLORDATA_SIZE = 0x13C880
STDTONE_A_OFFSET = 0x404
COLOR3D_A_OFFSET = 0xDC04
COLOR3D_AXIS_STRIDE = 0x44
COLOR3D_DATA_OFFSET = 0xCC  # 3 * 0x44
STDTONE_N = 1024
COLOR3D_N = 32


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


def apply_stdtone(pd: np.ndarray, table: np.ndarray | None = None) -> np.ndarray:
    """Per-channel 1D LUT on 10-bit PD codes, linearly interpolated. [CODE] table values."""
    if table is None:
        table = load_stdtone_a()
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
                          color3d: bool = False) -> np.ndarray:
    """Apply enabled preference stages in IceScript.ini order ([ESTIMATE] of run-time order)."""
    out = np.asarray(pd, dtype=np.float64)
    if stdtone:
        out = apply_stdtone(out)
    if chroma != 0.0:
        out = apply_chroma(out, chroma)
    if color3d:
        out = apply_color3d(out)
    return out
