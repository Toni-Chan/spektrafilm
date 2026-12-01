"""Frontier ``DENSITY`` auto-exposure stage (minimum useful model, ``C = 0``).

Optional and off by default (``scanner.frontier.auto_exposure=False``); when
off the render path is untouched, bit for bit.

Spec: ``AUTO_EXPOSURE.md`` §4 / §8 (FdiaSetup.dll ``V2_5_1_09`` decompilation;
see docs/frontier/evidence.md V26). Stage order on the increasing-lightness
12-bit RGB bus (after INPUT_MTX / FILM_END / GRAY_BALANCE)::

    DENSITY -> DCMY -> CONTRAST -> 12TO10 -> HYPER_TONE -> MONOTONE
            -> STDTONE -> CHROMA -> COLOR3D -> FS3D_PD2Srgb

Confidence labels: **[CODE]** read from disassembly with constants checked in
the binary; **[ESTIMATE]** interpretation or unit not proven in code.

* ``DENSITY``: ``y = clamp(x + (512 - density_code), 0, 4095)`` on all three
  channels, with ``density_code = f34 + 38 + round(512 * 0.0079 * C)`` and
  ``512 * 0.0079 = 4.0448``. **[CODE]** ``FUN_10037bac`` / ``FUN_1003aba0``
  and the ``DENSITY`` builder; pivot ``P = 512``, bias ``38``.
* ``C`` is the prototype-model correction, clamped to ``[-100, +100]``
  **[CODE]**. Here the default is ``C = 0``: mean-centering only, without the
  52-feature ``NegaAeParam.dat`` extractor / two-bank prototype model
  (AUTO_EXPOSURE.md §3, §8 "full model", not implemented). With the trained
  model at its feature means ``C ~ 9.3`` (midtone pulled to ~438 rather than
  474), so ``C`` is exposed as ``ae_correction`` for manual use.
* ``12TO10`` on the auto-setup path is the plain clamp
  ``y = clamp(x, 0, 1023)`` (``FUN_1005545c``), **not** ``Setup12_10.dat``'s
  256..2302 window. **[CODE]**; that the negative's runtime ``12TO10`` uses
  that table rather than reloading ``Setup12_10.dat`` is **[ESTIMATE]**
  (Execute() not single-stepped).
* ``f34`` is the mean of the int16 luminance plane at ``work+0x7A210`` /
  ``+0x222E4``. **[CODE]** that it is the mean of a luminance plane; the
  plane's channel mixer is **[ESTIMATE]**. We use the HYPER_TONE luma
  ``L = (40R + 48G + 40B) / 128`` (frontier_hypertone ``_LW``), the only luma
  with constants checked in this codebase; it differs from MONOTONE's
  Rec.601 ``(0.30, 0.59, 0.11)``.
* Polarity: increasing-lightness RGB, no CMY inversion **[CODE]**
  (DRIVER_AND_UI.md, SCANMAIN_DENSITY.md).

Mapping to ``spektrafilm``'s representation (all **[ESTIMATE]**, shared with
``frontier_vm.apply_dcmy_keys``):

* The simulation has no 12-bit scanner codes. Codes are tied linearly to the
  base-removed, matrixed instrument density ``d`` (the ``INSTRUMENT_DENSITY``
  tap), increasing with density as DCMY already assumes::

      code = 512 + (d - d_mid) / density_per_code

  The stock's mid-grey density ``d_mid`` (``StockReference``) is anchored at the
  ``512`` pivot (neutral-axis PD code of an 18 % grey in our pipeline is
  ~503). ``density_per_code`` defaults to ``key_steps().density_per_code_d``
  (0.0067 D/code, the same estimate DCMY uses). The firmware log table in
  ``dsp25.cbf`` suggests 1/1024 D per code if its input is linear
  transmittance; that is not proven to be this bus, so it is only available as
  a keyword argument.
* ``DENSITY`` therefore becomes a uniform density shift of
  ``(512 - density_code) * density_per_code`` on R, G, B, applied before DCMY
  and before the gradation (CONTRAST).
* ``12TO10`` is applied after the gradation and the operator offsets, where
  the codes are ``512 + log_e * gamma / (k * density_per_code)``, i.e.
  ``log_e`` clamped to ``[-512, +511] * density_per_code * k / gamma`` per
  channel (``k`` = contrast slope, ``gamma`` = stock instrument gamma).

``f34`` is a statistic of the array handed to the render stage, i.e. the whole
frame when the pipeline renders a full image. Tiled rendering would compute it
per tile, which does not match the scanner's per-frame statistic.
"""
from __future__ import annotations

import numpy as np

DEFAULT_AUTO_EXPOSURE = False
DEFAULT_AE_CORRECTION = 0.0

AE_PIVOT = 512                      # [CODE] DENSITY pivot (12-bit mid-scale)
AE_BIAS = 38                        # [CODE] fixed bias below the pivot
AE_C_SCALE = 512 * 0.0079           # [CODE] = 4.0448 codes per unit of C
AE_C_MIN = -100.0                   # [CODE] clamp of the prototype model output
AE_C_MAX = 100.0
CODE_MAX_12 = 4095                  # 12-bit bus
CODE_MAX_10 = 1023                  # 12TO10 clamp, [CODE] FUN_1005545c

# [ESTIMATE] f34 luma = HYPER_TONE's (40R + 48G + 40B) / 128, [CODE] weights
# but only an assumption that the AE luminance plane uses the same mixer.
AE_LUMA_WEIGHTS = np.array([40.0, 48.0, 40.0]) / 128.0

# Target mean of the luminance plane after DENSITY with C = 0 [CODE].
AE_TARGET_MEAN = AE_PIVOT - AE_BIAS  # 474


def clamp_ae_correction(c: float) -> float:
    """Clamp the prototype-model correction ``C`` to ``[-100, +100]`` [CODE]."""
    c = float(c)
    if not np.isfinite(c):
        raise ValueError(f"ae_correction must be finite, got {c!r}")
    return float(min(max(c, AE_C_MIN), AE_C_MAX))


def ae_correction_codes(c: float) -> int:
    """``round(512 * 0.0079 * C)`` for the clamped ``C`` (round half up [ESTIMATE])."""
    return int(np.floor(AE_C_SCALE * clamp_ae_correction(c) + 0.5))


def density_code(f34: float, c: float = 0.0) -> float:
    """``f34 + 38 + round(4.0448 * C)`` [CODE]."""
    return float(f34) + AE_BIAS + ae_correction_codes(c)


def density_shift_codes(f34: float, c: float = 0.0) -> float:
    """12-bit code shift added by DENSITY: ``512 - density_code``."""
    return AE_PIVOT - density_code(f34, c)


def apply_density(codes, shift: float):
    """DENSITY on 12-bit codes: ``clamp(x + shift, 0, 4095)``, all channels [CODE]."""
    return np.clip(np.asarray(codes, dtype=np.float64) + float(shift), 0.0, CODE_MAX_12)


def apply_12to10(codes):
    """The auto-setup path's ``12TO10``: ``clamp(x, 0, 1023)`` [CODE] FUN_1005545c."""
    return np.clip(np.asarray(codes, dtype=np.float64), 0.0, CODE_MAX_10)


def luma_mean_code(codes) -> float:
    """``f34``: frame mean of the luminance plane of 12-bit RGB codes (mixer [ESTIMATE])."""
    c = np.clip(np.asarray(codes, dtype=np.float64), 0.0, CODE_MAX_12)
    if c.shape[-1] != 3:
        raise ValueError(f"expected (..., 3) RGB codes, got shape {c.shape}")
    return float(np.mean(c @ AE_LUMA_WEIGHTS))


def _default_density_per_code() -> float:
    from spektrafilm.model.frontier_vm import key_steps
    return float(key_steps().density_per_code_d)


def density_to_codes(d, d_mid, density_per_code: float | None = None) -> np.ndarray:
    """Base-removed instrument density -> 12-bit codes, clipped to [0, 4095] [ESTIMATE]."""
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    codes = AE_PIVOT + (np.asarray(d, dtype=np.float64) - np.asarray(d_mid, dtype=np.float64)) / dpc
    return np.clip(codes, 0.0, CODE_MAX_12)


def codes_to_density(codes, d_mid, density_per_code: float | None = None) -> np.ndarray:
    """Inverse of :func:`density_to_codes` (without the clip) [ESTIMATE]."""
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    return np.asarray(d_mid, dtype=np.float64) + (np.asarray(codes, dtype=np.float64) - AE_PIVOT) * dpc


def auto_exposure_density(d, d_mid, c: float = 0.0, density_per_code: float | None = None):
    """Apply ``DENSITY`` to a base-removed instrument-density image.

    Returns ``(d_out, stats)``. ``d_out`` keeps the input's type
    (``InstrumentDensity`` and its ``base_removed`` flag). ``stats`` holds
    ``f34``, ``density_code``, ``shift_codes`` and ``density_per_code``.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    codes = density_to_codes(d, d_mid, dpc)
    f34 = luma_mean_code(codes)
    shift = density_shift_codes(f34, c)
    out = codes_to_density(apply_density(codes, shift), d_mid, dpc)
    if hasattr(d, "base_removed"):
        out = type(d)(out, base_removed=d.base_removed)
    stats = {
        "f34": f34,
        "density_code": density_code(f34, c),
        "shift_codes": shift,
        "shift_density": shift * dpc,
        "c": clamp_ae_correction(c),
        "density_per_code": dpc,
    }
    return out, stats


def clamp_12to10_log_exposure(log_e, gamma, k: float = 1.0, density_per_code: float | None = None):
    """``12TO10`` clamp ``[0, 1023]`` expressed on ``log_e`` after the gradation [ESTIMATE scale].

    ``code = 512 + log_e * gamma / (k * density_per_code)`` per channel, so the
    clamp is ``log_e in [-512, +511] * density_per_code * k / gamma``.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    scale = dpc * float(k) / np.asarray(gamma, dtype=np.float64)
    lo = (0 - AE_PIVOT) * scale
    hi = (CODE_MAX_10 - AE_PIVOT) * scale
    return np.clip(np.asarray(log_e, dtype=np.float64), lo, hi)
