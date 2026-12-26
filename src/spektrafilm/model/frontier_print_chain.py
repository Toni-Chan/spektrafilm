"""Labeled Fujifilm Frontier negative print chain (stages 21, 23, 25 and the
10-bit code mapping that feeds them).

Order implemented here (docs/frontier/evidence.md V15, [CODE] IceScriptCore)::

    DippA (10-bit codes after RANGE_ADJ -> 12TO10)
      -> 21 STDTONE   (per-channel, DippA -> EZ2PD)
      -> 22 CHROMA    (frontier_look.apply_chroma, pure linear matrix)
      -> 23 COLOR3D   (EZ2PD -> EZ2PD)
      -> 25 FS3D_PD2Srgb (EZ2PD -> sRGB)

Stage sources (print_tables):

* STDTONE / COLOR3D: the official ColorData.dat set A tables when the file
  is available (SPEKTRAFILM_COLORDATA or the gitignored
  data/scanners/frontier_vm/ColorData.dat), otherwise the clean-room
  analytic fits published in sp500-native docs/FRONTIER_COLOR_SCIENCE.md
  (per-channel Richards H&D curve; 5-term neutral + 31-feature chroma
  polynomial). 'official' requires the file; 'analytic' always uses the fits.
* FS3D_PD2Srgb: the 33^3 table shipped in data/scanners/frontier_vm
  (official data). The analytic fit is available as print_output_lut='analytic'.

The analytic fits are parametric approximations, not copies of the tables.
"""
from __future__ import annotations

import numpy as np

from spektrafilm.model import frontier_look as fl

PRINT_CHAINS = ("labeled", "placeholder")
TABLE_CHOICES = ("auto", "official", "analytic")
PRINT_OUTPUT_LUTS = ("fs3d", "analytic")

PD_MAX = 1023.0

# --- clean-room analytic fits (sp500-native docs/FRONTIER_COLOR_SCIENCE.md section 3) ---
# Stage 21 Richards: (pd_min, pd_max, k, x0, nu) for R, G, B.
RICHARDS_STDTONE = np.array([
    [0.00000, 0.95461, 11.3375, 0.51855, 0.8131],
    [0.00000, 0.96828, 8.2813, 0.43016, 1.4281],
    [0.01586, 0.95656, 9.3281, 0.37977, 2.3863],
])
# Stage 23 COLOR3D
COLOR3D_NEUT = np.array([
    [-1.06817, 2.71085, 3.69205, -12.54301, 7.97117],
    [-0.77535, 1.01108, 6.63796, -14.36216, 8.27649],
    [-0.71556, 2.54620, -1.32229, -3.10893, 3.53638],
])
COLOR3D_CHROMA = np.array([
    [0.13815, 0.01248, -1.04533, 0.54327, 1.87465, -1.36851, -1.00507, 0.92526, -0.11055, 0.30871, -0.47250, 1.13307, -0.67484, 0.69985, -1.18881, 0.37792, -0.43621, -0.31214, -0.00309, 0.30580, -0.29085, 0.25094, 0.13103, -0.23974, 0.32548, -0.00100, -0.03172, 0.04181, -0.13050, -0.02789, 0.05046],
    [-0.20675, -0.05689, 2.20896, 0.10559, -5.65194, -0.15909, 3.94912, 0.20586, -0.70585, -0.65606, 0.37684, 2.26226, 1.81468, -0.55699, -2.38520, -1.80539, 0.28685, 0.25138, 0.28199, -0.76946, -0.62122, -0.35499, -0.56284, 1.50331, 1.32654, 0.07625, 0.16255, 0.23992, 0.20546, 0.18320, 0.16238],
    [0.09157, -0.11015, -1.54814, 0.74961, 2.18289, -0.38759, -0.77544, -0.37811, 0.23120, -0.10917, -0.22678, -0.85823, 1.03124, -0.38555, 0.24724, -1.53739, 1.32687, 0.15825, -0.12377, -0.05368, -0.16088, -0.17225, -0.23562, 0.21777, 0.95119, 0.14238, 0.04238, 0.21286, -0.15585, 0.13889, 0.00620],
])
# Stage 25 OUTPUT_3DLUT
FS3D_NEUT = np.array([
    [-0.41250, 0.13684, 2.84106, -5.72591, 4.03523],
    [-0.48096, 0.55210, 1.87375, -4.93629, 3.75853],
    [-0.50964, 0.87681, 0.50877, -2.50055, 2.17461],
])
FS3D_CHROMA = np.array([
    [-0.22579, 0.08851, 2.22630, -0.89672, -3.68876, 1.21485, 1.69071, -0.36849, 0.69540, 0.54033, -0.69506, -2.49812, -1.16198, 1.90944, 2.25658, 1.04891, -1.08411, -0.52945, 0.01835, 0.30205, 0.51164, 0.66875, 0.12751, -0.30142, -1.36424, -0.20522, -0.15418, -0.14268, -0.05114, 0.00604, -0.21439],
    [0.10914, 0.17175, -0.39360, -0.80998, 1.80986, 1.57419, -1.45680, -0.94704, 0.42219, -0.33682, 0.15617, -0.81400, 0.95538, -1.91784, 0.19776, -0.47451, 2.29053, -0.32282, -0.09922, -0.18222, 0.63564, 0.37974, 0.10258, 0.29679, -1.29528, -0.02703, -0.04655, -0.13950, -0.00003, -0.01093, -0.00337],
    [0.01373, -0.19275, -0.84612, 1.30022, 1.93908, -2.89313, -1.16356, 1.84213, 0.49413, 0.23855, -0.22247, -1.01179, -1.90131, 1.60850, 0.67610, 1.80012, -1.40375, -0.44407, -0.17122, 0.19739, 0.59345, 0.79451, 0.24359, -0.77896, -0.74405, 0.00232, 0.03262, -0.02554, -0.06788, -0.10366, -0.08200],
])


def richards_stdtone(pd: np.ndarray) -> np.ndarray:
    """Analytic per-channel STDTONE on absolute 10-bit codes.

    PD_c(x) = pd_min + (pd_max - pd_min) / (1 + exp(-k (x - x0)))^nu with
    x = code / 1023.

    The published formula maps a frame-normalised t onto
    x = 0.242 + 0.566 t; that normalisation (per-frame lo/hi percentiles) is an
    sp500-native addition, not a labeled Frontier stage. The simulation feeds
    absolute codes, so the curve is evaluated at x = code / 1023 directly
    (equivalent to t = (code/1023 - 0.242) / 0.566). [ESTIMATE]: this is the
    reading under which the fit reproduces the official table (RMS 4-12 codes
    over codes 248-827); with x from t = code/1023 it is off by more than 100.
    """
    x = np.clip(np.asarray(pd, dtype=np.float64), 0.0, PD_MAX) / PD_MAX
    out = np.empty_like(x)
    for c in range(3):
        pmin, pmax, k, x0, nu = RICHARDS_STDTONE[c]
        out[..., c] = pmin + (pmax - pmin) / (1.0 + np.exp(-k * (x[..., c] - x0))) ** nu
    return np.clip(out, 0.0, 1.0) * PD_MAX


def _neutral5(w: np.ndarray, p: np.ndarray) -> np.ndarray:
    p = np.clip(p, 0.0, 1.0)
    q = p * (1.0 - p)
    return np.clip(p + q * (w[0] + p * (w[1] + p * (w[2] + p * (w[3] + p * w[4])))), 0.0, 1.0)


def eval_color_poly31(neut: np.ndarray, chroma: np.ndarray, rgb01: np.ndarray) -> np.ndarray:
    """5-term pinned neutral curve + 31 zero-on-neutral chroma features."""
    x = np.clip(np.asarray(rgb01, dtype=np.float64), 0.0, 1.0)
    r, g, b = x[..., 0], x[..., 1], x[..., 2]
    u, v, y = r - g, b - g, (r + g + b) / 3.0
    y2, y3 = y * y, y * y * y
    u2, v2, uv = u * u, v * v, u * v
    feats = [
        u, v, u * y, v * y, u * y2, v * y2, u * y3, v * y3,
        u2, v2, uv, u2 * y, v2 * y, uv * y, u2 * y2, v2 * y2, uv * y2,
        u2 * u, v2 * v, u2 * v, u * v2, u2 * u * y, v2 * v * y, u2 * v * y, u * v2 * y,
        np.maximum(r - np.maximum(g, b), 0.0),
        np.maximum(np.minimum(r, g) - b, 0.0),
        np.maximum(g - np.maximum(r, b), 0.0),
        np.maximum(np.minimum(g, b) - r, 0.0),
        np.maximum(b - np.maximum(r, g), 0.0),
        np.maximum(np.minimum(r, b) - g, 0.0),
    ]
    f = np.stack(feats, axis=-1)
    out = np.empty_like(x)
    for c in range(3):
        out[..., c] = np.clip(_neutral5(neut[c], x[..., c]) + f @ chroma[c], 0.0, 1.0)
    return out


def analytic_color3d(pd: np.ndarray) -> np.ndarray:
    return eval_color_poly31(COLOR3D_NEUT, COLOR3D_CHROMA, np.asarray(pd, dtype=np.float64) / PD_MAX) * PD_MAX


def analytic_fs3d(pd: np.ndarray) -> np.ndarray:
    """Analytic OUTPUT_3DLUT fit: 10-bit PD -> encoded sRGB in [0, 1]."""
    return eval_color_poly31(FS3D_NEUT, FS3D_CHROMA, np.asarray(pd, dtype=np.float64) / PD_MAX)


def colordata_available() -> bool:
    try:
        fl.resolve_colordata_path()
        return True
    except fl.ColorDataNotFoundError:
        return False


def resolve_tables(tables: str = "auto") -> str:
    """Return 'official' or 'analytic' for the STDTONE / COLOR3D source."""
    if tables not in TABLE_CHOICES:
        raise ValueError(f"print_tables must be one of {TABLE_CHOICES}, got {tables!r}")
    if tables == "official":
        fl.resolve_colordata_path()  # raises ColorDataNotFoundError with a clear message
        return "official"
    if tables == "analytic":
        return "analytic"
    return "official" if colordata_available() else "analytic"


def apply_stdtone_stage(pd: np.ndarray, source: str, strength: float = 1.0) -> np.ndarray:
    """Stage 21 STDTONE. strength blends toward identity (1 = full curve)."""
    strength = float(strength)
    if not 0.0 <= strength <= 1.0:
        raise ValueError(f"print_stdtone_strength must be in [0, 1], got {strength}")
    x = np.clip(np.asarray(pd, dtype=np.float64), 0.0, PD_MAX)
    curve = fl.apply_stdtone(x, strength=1.0) if source == "official" else richards_stdtone(x)
    return x + strength * (curve - x) if strength != 1.0 else curve


def apply_color3d_stage(pd: np.ndarray, source: str) -> np.ndarray:
    """Stage 23 COLOR3D."""
    return fl.apply_color3d(pd) if source == "official" else analytic_color3d(pd)


def apply_output_stage(pd: np.ndarray, output_lut: str = "fs3d") -> np.ndarray:
    """Stage 25 FS3D_PD2Srgb -> encoded sRGB."""
    from spektrafilm.model.frontier_vm import apply_fs3d_pd2srgb
    if output_lut not in PRINT_OUTPUT_LUTS:
        raise ValueError(f"print_output_lut must be one of {PRINT_OUTPUT_LUTS}, got {output_lut!r}")
    return analytic_fs3d(pd) if output_lut == "analytic" else apply_fs3d_pd2srgb(pd)


def apply_print_chain(pd: np.ndarray, *, source: str, stdtone_strength: float = 1.0,
                      chroma: float = 0.0, output_lut: str = "fs3d",
                      trace: list | None = None) -> np.ndarray:
    """Stages 21 -> 22 -> 23 -> 25 on 10-bit DippA codes. trace records stage names."""
    def mark(name):
        if trace is not None:
            trace.append(name)
    out = apply_stdtone_stage(pd, source, stdtone_strength)
    mark("21_STDTONE")
    if chroma != 0.0:
        out = fl.apply_chroma(out, chroma)
    mark("22_CHROMA")
    out = apply_color3d_stage(out, source)
    mark("23_COLOR3D")
    out = apply_output_stage(out, output_lut)
    mark("25_FS3D_PD2Srgb")
    return out
