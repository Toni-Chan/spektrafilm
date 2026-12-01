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

      code = anchor + (d - d_mid) / density_per_code

  Two anchors are used, because 512 is not mid-scale of the 12-bit bus:

  * Pre-``DENSITY`` (``density_to_codes`` default): ``anchor = PRE_AE_ANCHOR``
    = 2048 (mid-12-bit). **[ESTIMATE]**. The 12-bit bus is ``0..4095``; 512 is
    only the post-``DENSITY`` midpoint of the 10-bit ``0..1023`` window
    (``12TO10 = clamp(x, 0, 1023)``). Anchoring ``d_mid`` at 512 *before*
    ``DENSITY`` left only 0.50 D of headroom at ``dpc = 1/1024``, so
    underexposed shadows clipped to 0 and were then lifted into a flat grey
    plateau. Mid-12-bit 2048 is an estimate (the ``dsp25.cbf`` log table covers
    ~4 D; ``Setup12_10.dat`` uses a 256..2302 window; the raw ADC black point
    is unproven). The ``DENSITY`` formula ``x + (512 - (f34 + 38 + corr))`` is
    invariant to the pre-AE offset as long as ``x`` does not hit 0 or 4095
    before the shift.
  * Post-``DENSITY`` / ``12TO10`` (``codes_to_density`` default):
    ``anchor = AE_PIVOT`` = 512. **[CODE]** pivot of the ``DENSITY`` and
    ``12TO10`` stages. After a successful (unclipped) ``DENSITY`` pass, the
    frame's luminance mean sits at 474 when ``C = 0``.

  ``density_per_code`` defaults to ``key_steps().density_per_code_d`` (0.0067
  D/code, the same estimate DCMY uses). The firmware log table in
  ``dsp25.cbf`` suggests 1/1024 D per code if its input is linear
  transmittance; that is not proven to be this bus, so it is only available as
  a keyword argument.
* ``DENSITY`` therefore becomes a uniform density shift that lands post-AE
  codes on the 512 pivot (``C = 0`` mean → 474), applied before DCMY and
  before the gradation (CONTRAST).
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

AE_PIVOT = 512                      # [CODE] post-DENSITY / 12TO10 pivot (not mid-12-bit)
AE_BIAS = 38                        # [CODE] fixed bias below the pivot
AE_C_SCALE = 512 * 0.0079           # [CODE] = 4.0448 codes per unit of C
AE_C_MIN = -100.0                   # [CODE] clamp of the prototype model output
AE_C_MAX = 100.0
CODE_MAX_12 = 4095                  # 12-bit bus
CODE_MAX_10 = 1023                  # 12TO10 clamp, [CODE] FUN_1005545c
# [ESTIMATE] mid-12-bit headroom for the pre-DENSITY bus. 512 is only the
# post-DENSITY midpoint of the 10-bit 0..1023 window; see module docstring.
PRE_AE_ANCHOR = 2048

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


def density_to_codes(d, d_mid, density_per_code: float | None = None, *,
                    anchor: float | None = None, clip: bool = True) -> np.ndarray:
    """Base-removed instrument density -> 12-bit codes [ESTIMATE].

    ``code = anchor + (d - d_mid) / density_per_code``. By default this is
    then clipped to ``[0, 4095]`` (the 12-bit bus); pass ``clip=False`` to
    inspect unclamped values.

    The default ``anchor`` is ``PRE_AE_ANCHOR`` (2048, mid-12-bit): the
    pre-``DENSITY`` bus, an **[ESTIMATE]** chosen so underexposed shadows
    keep headroom above 0 (anchoring ``d_mid`` at 512 before ``DENSITY``
    left only 0.50 D of room at ``dpc = 1/1024`` and lifted a clipped
    black floor into a flat grey plateau). 512 is **[CODE]** as the
    post-``DENSITY`` / ``12TO10`` pivot, not as a pre-AE black-to-mid
    window. To read post-``DENSITY`` codes from a density image, pass
    ``anchor=AE_PIVOT``. Invertibility against :func:`codes_to_density`
    holds only when both sides use the same anchor and nothing was clipped.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    if anchor is None:
        anchor = PRE_AE_ANCHOR
    codes = float(anchor) + (np.asarray(d, dtype=np.float64) - np.asarray(d_mid, dtype=np.float64)) / dpc
    return np.clip(codes, 0.0, CODE_MAX_12) if clip else codes


def codes_to_density(codes, d_mid, density_per_code: float | None = None, *,
                     anchor: float | None = None) -> np.ndarray:
    """Inverse of :func:`density_to_codes` (no clip) [ESTIMATE].

    ``d = d_mid + (code - anchor) * density_per_code``.

    The default ``anchor`` is ``AE_PIVOT`` (512), the **[CODE]**
    post-``DENSITY`` / ``12TO10`` pivot. To invert a pre-``DENSITY``
    encoding, pass ``anchor=PRE_AE_ANCHOR`` (or the anchor that was used).
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    if anchor is None:
        anchor = AE_PIVOT
    return np.asarray(d_mid, dtype=np.float64) + (np.asarray(codes, dtype=np.float64) - float(anchor)) * dpc


def auto_exposure_density(d, d_mid, c: float = 0.0, density_per_code: float | None = None, *,
                          pre_ae_anchor: float | None = None):
    """Apply ``DENSITY`` to a base-removed instrument-density image.

    Pre-``DENSITY`` codes use ``pre_ae_anchor`` (default ``PRE_AE_ANCHOR`` =
    2048, **[ESTIMATE]** mid-12-bit headroom). After the **[CODE]** shift
    ``y = clamp(x + (512 - density_code), 0, 4095)``, codes are converted
    back to density on the post-``DENSITY`` pivot ``AE_PIVOT`` = 512.

    Returns ``(d_out, stats)``. ``d_out`` keeps the input's type
    (``InstrumentDensity`` and its ``base_removed`` flag). ``stats`` holds
    ``f34``, ``density_code``, ``shift_codes``, ``density_per_code``,
    ``pre_ae_anchor``, and pre- / post-shift clip fractions.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    anchor = PRE_AE_ANCHOR if pre_ae_anchor is None else float(pre_ae_anchor)
    raw = density_to_codes(d, d_mid, dpc, anchor=anchor, clip=False)
    codes = np.clip(raw, 0.0, CODE_MAX_12)
    f34 = luma_mean_code(codes)
    shift = density_shift_codes(f34, c)
    # The [CODE] DENSITY addend is `shift`. Re-anchoring pre-AE 2048 -> post-AE
    # 512 adds (anchor - AE_PIVOT) codes, so the net density change (no clip) is
    # (shift + anchor - 512) * dpc. For a mid-grey frame with C=0 that net is
    # -38 codes, same as when both sides used 512.
    effective_shift = shift + (anchor - AE_PIVOT)
    post = apply_density(codes, shift)
    out = codes_to_density(post, d_mid, dpc, anchor=AE_PIVOT)
    if hasattr(d, "base_removed"):
        out = type(d)(out, base_removed=d.base_removed)
    n = raw.size
    stats = {
        "f34": f34,
        "density_code": density_code(f34, c),
        "shift_codes": shift,
        "effective_shift_codes": effective_shift,
        "shift_density": effective_shift * dpc,
        "c": clamp_ae_correction(c),
        "density_per_code": dpc,
        "pre_ae_anchor": anchor,
        "pre_clip_low_frac": float(np.mean(raw < 0.0)) if n else 0.0,
        "pre_clip_high_frac": float(np.mean(raw > CODE_MAX_12)) if n else 0.0,
        "post_clip_low_frac": float(np.mean(post <= 0.0)) if n else 0.0,
        "post_clip_high_frac": float(np.mean(post >= CODE_MAX_12)) if n else 0.0,
        "post_12to10_low_frac": float(np.mean(post <= 0.0)) if n else 0.0,
        "post_12to10_high_frac": float(np.mean(post >= CODE_MAX_10)) if n else 0.0,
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
