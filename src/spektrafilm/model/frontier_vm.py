"""Data decoded from the Fujifilm Frontier 500 (SP500) software VM.

Everything numeric lives in ``data/scanners/frontier_vm/frontier_vm_sp500.json``
with a provenance block per entry (VM file path, or user statement). Labels:
``official`` = copied verbatim from a Fujifilm data file; ``estimate`` = our
interpretation or a user-supplied scale (estimate placeholder).

Contents:

* SP500 factory negative input matrices (FFPF stage ``INPUT_MTX``) and the
  post-matrix gains (stage ``INPUT_1DLUT_2``, 1135/1078/914 / 1024). Channel
  order R, G, B is an assumption (user decision), not stated in the file.
* Key-step scale constants (Condition Setup manual 4.3.5, corrch-sys.dat;
  density per click from a user statement).
* The ``FS3D_PD2Srgb`` 33^3 output LUT (PD print codes -> sRGB).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources

import numpy as np

from spektrafilm.model.scanner_profiles import Provenance

DATA_FILE = "frontier_vm_sp500.json"

#: "auto" picks the SP500 factory matrix for frontier_sp500 and no matrix for
#: frontier_sp3000 (no SP3000 matrix data available).
INPUT_MATRIX_CHOICES = ("auto", "sp500_unit_3163563", "sp500_mean_3units",
                        "fuji_generic_nega", "none")
OUTPUT_LUT_CHOICES = ("off", "fs3d_pd2srgb")


def _data_dir():
    return resources.files("spektrafilm").joinpath("data", "scanners", "frontier_vm")


@lru_cache(maxsize=1)
def load_vm_data() -> dict:
    d = json.loads(_data_dir().joinpath(DATA_FILE).read_text())
    from spektrafilm.model.scanner_profiles import _check_numeric_has_provenance
    _check_numeric_has_provenance({k: v for k, v in d.items() if k != "provenance"}, d["id"])
    return d


@dataclass(frozen=True)
class InputMatrix:
    """Frontier negative input stage: d' = diag(gains) @ M @ d (channels R, G, B)."""
    id: str
    matrix: np.ndarray
    gains: np.ndarray
    provenance: Provenance
    gains_provenance: Provenance

    @property
    def combined(self) -> np.ndarray:
        return self.gains[:, None] * self.matrix


def resolve_input_matrix_id(choice: str, method: str) -> str:
    if choice not in INPUT_MATRIX_CHOICES:
        raise ValueError(f"unknown Frontier input matrix {choice!r}; choose from {INPUT_MATRIX_CHOICES}")
    if choice == "auto":
        return "sp500_unit_3163563" if method == "frontier_sp500" else "none"
    return choice


def load_input_matrix(matrix_id: str) -> InputMatrix | None:
    """Return the matrix preset, or None for ``"none"`` (legacy behaviour: no input matrix)."""
    if matrix_id == "none":
        return None
    d = load_vm_data()
    if matrix_id not in d["input_matrices"]:
        raise ValueError(f"unknown Frontier input matrix {matrix_id!r}")
    e = d["input_matrices"][matrix_id]
    g = d["post_matrix_gains"]
    m = np.asarray(e["value"], dtype=np.float64)
    gains = np.asarray(g["value"], dtype=np.float64)
    if m.shape != (3, 3) or gains.shape != (3,):
        raise ValueError(f"bad input matrix data for {matrix_id!r}")
    return InputMatrix(matrix_id, m, gains,
                       Provenance.from_dict(e["provenance"], f"input_matrices.{matrix_id}"),
                       Provenance.from_dict(g["provenance"], "post_matrix_gains"))


def apply_input_matrix(d: np.ndarray, im: InputMatrix | None) -> np.ndarray:
    """Apply the input matrix + gains to (..., 3) density. Identity when ``im`` is None.

    The Frontier matrix is linear (constant and quadratic terms are zero for
    negative), so applying it to base-removed density equals applying it to
    raw density and removing the matrixed base.
    """
    if im is None:
        return d
    out = np.asarray(d, dtype=np.float64) @ im.combined.T
    if hasattr(d, "base_removed"):
        out = type(d)(out, base_removed=d.base_removed)
    return out


# ---------------------------------------------------------------- key steps

@dataclass(frozen=True)
class KeySteps:
    codes_per_density_click: int
    codes_per_cmy_click: int
    density_click_d: float    # estimate placeholder (user statement)
    density_per_code_d: float  # estimate placeholder (derived)
    cmy_click_d: float        # estimate placeholder


@lru_cache(maxsize=1)
def key_steps() -> KeySteps:
    k = load_vm_data()["key_steps"]
    return KeySteps(int(k["codes_per_density_click"]["value"]), int(k["codes_per_cmy_click"]["value"]),
                    float(k["density_click_D"]["value"]), float(k["density_per_code_D"]["value"]),
                    float(k["cmy_click_D"]["value"]))


def key_clicks_to_offsets(c: float = 0, m: float = 0, y: float = 0, d: float = 0) -> tuple[tuple[float, float, float], float]:
    """Frontier key clicks -> (``density_offset`` (R, G, B), ``brightness_offset`` stops).

    One C/M/Y click = ``cmy_click_d`` (~0.05 D, estimate placeholder) on the
    complementary channel (C->R, M->G, Y->B). One D click = 1/3 stop
    (user statement; ~0.10 D). Frontier key convention (estimate of the sign,
    consistent with the operator manual's "+ = more of that colour / denser"):
    C+ gives a more cyan print (less red), D+ a darker print. Mapped onto
    ``apply_user_offsets``, where a positive density_offset removes that
    channel and a positive brightness_offset brightens.
    """
    ks = key_steps()
    off = (c * ks.cmy_click_d, m * ks.cmy_click_d, y * ks.cmy_click_d)
    return off, -d / 3.0


# ---------------------------------------------------------------- PD2Srgb LUT

@lru_cache(maxsize=1)
def pd2srgb_lut() -> tuple[np.ndarray, np.ndarray]:
    """(nodes (33,) in 10-bit PD codes, table (33, 33, 33, 3) float sRGB in [0, 1])."""
    e = load_vm_data()["output_lut_fs3d_pd2srgb"]
    with _data_dir().joinpath(e["file"]).open("rb") as f:
        t = np.load(f)
    if t.shape != (33, 33, 33, 3) or t.dtype != np.uint8:
        raise ValueError("bad FS3D_PD2Srgb table")
    nodes = np.asarray(e["grid_nodes_pd10"]["value"], dtype=np.float64)
    return nodes, t.astype(np.float64) / 255.0


def _trilinear(nodes: np.ndarray, table: np.ndarray, x: np.ndarray) -> np.ndarray:
    x = np.clip(x, nodes[0], nodes[-1])
    idx = np.clip(np.searchsorted(nodes, x, side="right") - 1, 0, len(nodes) - 2)
    f = (x - nodes[idx]) / (nodes[idx + 1] - nodes[idx])
    i0, i1, i2 = idx[..., 0], idx[..., 1], idx[..., 2]
    f0, f1, f2 = f[..., 0:1], f[..., 1:2], f[..., 2:3]
    out = 0.0
    for a in (0, 1):
        wa = f0 if a else 1 - f0
        for b in (0, 1):
            wb = f1 if b else 1 - f1
            for c in (0, 1):
                wc = f2 if c else 1 - f2
                out = out + wa * wb * wc * table[i0 + a, i1 + b, i2 + c]
    return out


def apply_pd2srgb(srgb_encoded: np.ndarray) -> np.ndarray:
    """Optional Frontier output stage: encoded sRGB -> PD (estimate) -> FS3D_PD2Srgb -> sRGB.

    The simulation has no Fujifilm PD signal, so each channel is mapped to
    PD by inverting the LUT's own neutral axis (estimate placeholder). Grey
    therefore passes through unchanged; chromatic colours take the Fuji
    print-gamut shaping encoded in the table.
    """
    nodes, table = pd2srgb_lut()
    neutral = table[np.arange(33), np.arange(33), np.arange(33)]  # (33, 3)
    x = np.asarray(srgb_encoded, dtype=np.float64)
    pd = np.empty_like(x)
    for ch in range(3):
        v = np.maximum.accumulate(neutral[:, ch])
        v = v + np.arange(33) * 1e-9  # strictly increasing for interp
        pd[..., ch] = np.interp(x[..., ch], v, nodes)
    return np.clip(_trilinear(nodes, table, pd), 0.0, 1.0)
