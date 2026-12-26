"""Frontier 12-bit bus: ``DENSITY`` auto-exposure, ``RANGE_ADJ`` and ``12TO10``.

Optional and off by default (``scanner.frontier.auto_exposure=False``); when
off the render path is untouched, bit for bit.

Spec: ``AUTO_EXPOSURE.md`` §4 / §8, ``BUS_SCALE_AND_12TO10.md`` and
``AUTO_COLOR_AND_AE_FEATURES.md`` in the VM findings (FdiaSetup.dll
``V2_5_1_09`` decompilation; see docs/frontier/evidence.md V6, V10, V15,
V26, V27). Runtime negative stage order, **[CODE]** (template T4 at
FdiaSetup 0x10026c30, emitter ``FUN_10025a24``)::

    FILM_END -> GRAY_BALANCE -> DENSITY -> DCMY -> CONTRAST -> RANGE_ADJ
             -> 12TO10 -> HYPER_TONE -> MONOTONE -> STDTONE -> CHROMA
             -> COLOR3D -> FS3D_PD2Srgb

(``UNDER_OVER``, ``BLSL``, ``CONTRAST_KEY``, ``FACE`` and others sit in the
same template but are not modelled; see :data:`RUNTIME_STAGE_ORDER`.)

Confidence labels: **[CODE]** read from disassembly with constants checked in
the binary; **[ESTIMATE]** interpretation or unit not proven in code.

Bus facts (negative):

* **Scale: 512 codes per 1.0 D** (``density_per_code = 1/512``) **[CODE]**.
  The AWB linearisation ``FUN_1004d9c8`` computes ``10^(code / 512.0)``,
  ``NegaRef+0x30 = 512`` is used as codes per D, and ScanMain builds the hub
  with ``Abso = 512`` for negative / B&W. Reversal uses ``Abso = 256``
  (``1/256`` D/code, :data:`DENSITY_PER_CODE_REVERSAL`) **[CODE]**. This
  replaces the refuted 0.0067 D/code placeholder (149 codes/D).
* **Polarity**: the hub carries *negative* density, so a higher code is a
  denser negative and a brighter print. The 10-bit domain after ``12TO10`` is
  increasing print lightness with no channel inversion; channels are
  ``(R, G, B)`` throughout (V6) **[CODE]**.
* ``DENSITY``: ``y = clamp(x + (512 - density_code), 0, 4095)`` on all three
  channels, ``density_code = f34 + 38 + round(512 * 0.0079 * C)``
  (``512 * 0.0079 = 4.0448``). **[CODE]** ``FUN_10037bac`` /
  ``FUN_1003aba0``; pivot ``P = 512``, bias ``38``.
* ``f34`` is the mean of the luma plane ``(R + G + B) / 3`` **[CODE]**
  (``FUN_1003396c``: integer ``(R+G+B)/3`` via ``imul 0x55555556``). The float
  pipeline uses the exact mean; the integer truncation (< 1 code,
  < 0.002 D) is not reproduced.
* ``C`` is the prototype-model correction, clamped to ``[-100, +100]``
  **[CODE]**. Default ``C = 0``: mean-centering only. ``C`` is exposed as
  ``ae_correction`` for manual use; the 52-feature ``NegaAeParam.dat`` model
  (:mod:`frontier_ae_model`, opt-in ``auto_exposure_model``, V30) can supply
  it instead.
* ``CONTRAST``: ``y = 512 + (k / 1000)(x - 512)`` **[CODE]**. The simulation's
  ``contrast`` preset slope plays the role of ``k / 1000`` (``standard`` =
  1.0 = ``k = 1000``) **[ESTIMATE]**; the opt-in auto-``k``
  (:mod:`frontier_auto_setup`, ``auto_contrast``, V28) multiplies on top.
* ``RANGE_ADJ``: ``y = 512 + 0.875 (x - 512)`` **[CODE]** (``FUN_100553d8``,
  ``a1 = 0.875`` @ 0x10147ca8, ``a0 = 64``), between ``CONTRAST`` and
  ``12TO10``. With 512 codes/D the 10-bit window therefore spans
  ``1024 / (512 * 0.875) ~ 2.29 D`` of negative density.
* ``12TO10`` (negative): ``y = clamp(x, 0, 1023)`` **[CODE]**
  (``FUN_1005545c``, tone+0x6180); ``Setup12_10.dat`` is not read by this
  build. Reversal: ``RANGE_ADJ = 128 + x/3`` then ``clamp(x, 0, 896)``
  (:func:`apply_reversal_range_adj_12to10`; the 896 limit is **[DATA]**,
  ReversalRefParam +0x3b2fc, raw-copy reading **[ESTIMATE]**). Reversal is
  documented and available as a function, not wired into the pipeline.
* COEF / LUT evaluation rounds half up: ``y = clamp(trunc(a0 + a1 x + a2 x^2
  + 0.5), 0, 2^bits - 1)`` (FdiaBase ``FUN_100527e0`` sets FPU chop, 0.5 @
  0x10073888) **[CODE]**. :func:`evaluate_coef` and the ``quantize=True``
  options reproduce it on integer codes; the float simulation path does not
  quantise (one code is 0.002 D).

Mapping onto ``spektrafilm``'s representation (all **[ESTIMATE]**):

* The simulation has no 12-bit scanner codes. Codes are tied linearly to the
  base-removed, matrixed instrument density ``d`` (the ``INSTRUMENT_DENSITY``
  tap; base removal is our ``FILM_END``)::

      code = anchor + (d - d_mid) / density_per_code

  * Pre-``DENSITY`` (``density_to_codes`` default): ``anchor = PRE_AE_ANCHOR``
    = 2048 (mid-12-bit). The FILM_END convention (``y = o + 512 + s x/1024``)
    would put the film base near code 512 instead, i.e.
    ``code = 512 + d / dpc``. At 1/512 D/code both conventions keep a normal
    or underexposed frame inside ``0..4095`` (no pre-AE clip), and the
    ``DENSITY`` formula is invariant to the pre-AE offset as long as nothing
    clips. 2048 is kept because it also leaves headroom for matrixed densities
    slightly below base (INPUT_MTX off-diagonals, noise).
  * Post-``DENSITY``: ``anchor = AE_PIVOT`` = 512 **[CODE]** pivot.
* ``12TO10`` is applied in the pipeline after the gradation and operator
  offsets, where the post-``CONTRAST`` code is ``512 + log_e * gamma / dpc``
  (``log_e`` already includes the contrast slope). ``RANGE_ADJ`` and the clamp
  run on that code; the result is mapped back through the inverse of
  ``RANGE_ADJ``, so ``RANGE_ADJ`` sets the clip window (``~2.29 D``) but does
  not flatten the simulation's own tone curve, which already normalises
  density to scene log-exposure **[ESTIMATE]** (see
  :func:`clamp_12to10_log_exposure`).

``f34`` is a statistic of the array handed to the render stage, i.e. the whole
frame when the pipeline renders a full image. Tiled rendering would compute it
per tile, which does not match the scanner's per-frame statistic.
"""
from __future__ import annotations

import numpy as np

DEFAULT_AUTO_EXPOSURE = False
DEFAULT_AE_CORRECTION = 0.0

#: [CODE] runtime negative stage order (FdiaSetup template T4 / emitter
#: FUN_10025a24, IceScriptCore SetIceTemplate walks it in order). Paired with
#: the spektrafilm step that plays each role ("—" = not modelled).
RUNTIME_STAGE_ORDER = (
    ("FILM_END", "frontier_render.remove_base (stock base, not per-roll)"),
    ("GRAY_BALANCE", "stock mid-grey balance inside apply_gradation (per-channel d_mid); "
                     "opt-in scene auto WB: frontier_auto_wb (NegaAwbParam.dat)"),
    ("DENSITY", "frontier_auto_exposure.auto_exposure_density (C: ae_correction or frontier_ae_model)"),
    ("DCMY", "frontier_vm.apply_dcmy_keys"),
    ("CONTRAST", "frontier_render.apply_gradation (+ opt-in auto k, frontier_auto_setup; + apply_user_offsets)"),
    ("RANGE_ADJ", "frontier_auto_exposure.apply_range_adj"),
    ("12TO10", "frontier_auto_exposure.apply_12to10"),
    ("HYPER_TONE", "frontier_hypertone (Tone Adjust) / frontier_local_tone.hyper_tone"),
    ("MONOTONE", "—"),
    ("STDTONE", "frontier_look"),
    ("CHROMA", "frontier_look"),
    ("COLOR3D", "frontier_look"),
    ("FS3D_PD2Srgb", "frontier_vm.apply_fs3d_pd2srgb"),
)
STAGE_NAMES = tuple(name for name, _ in RUNTIME_STAGE_ORDER)

# [CODE] bus scale: 512 codes per 1.0 D (negative / B&W), 256 for reversal.
CODES_PER_DENSITY_NEGATIVE = 512
CODES_PER_DENSITY_REVERSAL = 256
DENSITY_PER_CODE_NEGATIVE = 1.0 / CODES_PER_DENSITY_NEGATIVE   # 0.001953125
DENSITY_PER_CODE_REVERSAL = 1.0 / CODES_PER_DENSITY_REVERSAL   # 0.00390625

AE_PIVOT = 512                      # [CODE] COEF bus pivot P (DENSITY, CONTRAST, RANGE_ADJ)
AE_BIAS = 38                        # [CODE] fixed bias below the pivot
AE_C_SCALE = 512 * 0.0079           # [CODE] = 4.0448 codes per unit of C
AE_C_MIN = -100.0                   # [CODE] clamp of the prototype model output
AE_C_MAX = 100.0
CODE_MAX_12 = 4095                  # 12-bit bus
CODE_MAX_10 = 1023                  # 12TO10 clamp, [CODE] FUN_1005545c
RANGE_ADJ_GAIN = 0.875              # [CODE] FUN_100553d8, a1 @ 0x10147ca8
REVERSAL_12TO10_MAX = 896           # [DATA] ReversalRefParam +0x3b2fc
# [ESTIMATE] mid-12-bit headroom for the pre-DENSITY bus; see module docstring.
PRE_AE_ANCHOR = 2048

# [CODE] f34 luma plane = (R + G + B) / 3 (FUN_1003396c, imul 0x55555556).
AE_LUMA_WEIGHTS = np.array([1.0, 1.0, 1.0]) / 3.0

# Target mean of the luminance plane after DENSITY with C = 0 [CODE].
AE_TARGET_MEAN = AE_PIVOT - AE_BIAS  # 474


def round_half_up(x):
    """``floor(x + 0.5)``: FdiaBase COEF/LUT rounding (FPU chop + 0.5) [CODE]."""
    return np.floor(np.asarray(x, dtype=np.float64) + 0.5)


def evaluate_coef(x, a0: float, a1: float = 1.0, a2: float = 0.0, bits: int = 12):
    """FdiaBase COEF unit: ``clamp(trunc(a0 + a1 x + a2 x^2 + 0.5), 0, 2^bits - 1)`` [CODE].

    For the non-negative values the bus carries this is round-half-up.
    """
    x = np.asarray(x, dtype=np.float64)
    y = round_half_up(float(a0) + float(a1) * x + float(a2) * x * x)
    return np.clip(y, 0.0, float(2 ** int(bits) - 1))


def clamp_ae_correction(c: float) -> float:
    """Clamp the prototype-model correction ``C`` to ``[-100, +100]`` [CODE]."""
    c = float(c)
    if not np.isfinite(c):
        raise ValueError(f"ae_correction must be finite, got {c!r}")
    return float(min(max(c, AE_C_MIN), AE_C_MAX))


def ae_correction_codes(c: float) -> int:
    """``round(512 * 0.0079 * C)`` for the clamped ``C`` (round half up)."""
    return int(round_half_up(AE_C_SCALE * clamp_ae_correction(c)))


def density_code(f34: float, c: float = 0.0) -> float:
    """``f34 + 38 + round(4.0448 * C)`` [CODE]."""
    return float(f34) + AE_BIAS + ae_correction_codes(c)


def density_shift_codes(f34: float, c: float = 0.0) -> float:
    """12-bit code shift added by DENSITY: ``512 - density_code``."""
    return AE_PIVOT - density_code(f34, c)


def apply_density(codes, shift: float, *, quantize: bool = False):
    """DENSITY on 12-bit codes: ``clamp(x + shift, 0, 4095)``, all channels [CODE].

    ``quantize=True`` evaluates it as the integer COEF unit (round half up).
    """
    if quantize:
        return evaluate_coef(codes, float(shift), 1.0, bits=12)
    return np.clip(np.asarray(codes, dtype=np.float64) + float(shift), 0.0, CODE_MAX_12)


def apply_contrast(codes, k: float = 1.0, *, quantize: bool = False):
    """CONTRAST: ``y = 512 + k (x - 512)`` with ``k = k_frontier / 1000`` [CODE], clamped to 12 bits."""
    k = float(k)
    if quantize:
        return evaluate_coef(codes, AE_PIVOT * (1.0 - k), k, bits=12)
    return np.clip(AE_PIVOT + k * (np.asarray(codes, dtype=np.float64) - AE_PIVOT), 0.0, CODE_MAX_12)


def apply_range_adj(codes, *, quantize: bool = False):
    """RANGE_ADJ (negative): ``y = 512 + 0.875 (x - 512)`` [CODE] FUN_100553d8.

    ``a0 = 64``, ``a1 = 0.875``. Not clamped in float mode, so the 12TO10
    clip statistics see the true out-of-window values; ``quantize=True``
    evaluates the integer COEF unit (round half up, clamp ``0..4095``).
    """
    if quantize:
        return evaluate_coef(codes, AE_PIVOT * (1.0 - RANGE_ADJ_GAIN), RANGE_ADJ_GAIN, bits=12)
    return AE_PIVOT + RANGE_ADJ_GAIN * (np.asarray(codes, dtype=np.float64) - AE_PIVOT)


def range_adj_inverse(codes):
    """Inverse of :func:`apply_range_adj` (float). Not a Frontier stage; see
    :func:`clamp_12to10_log_exposure`."""
    return AE_PIVOT + (np.asarray(codes, dtype=np.float64) - AE_PIVOT) / RANGE_ADJ_GAIN


def apply_12to10(codes):
    """Negative ``12TO10``: ``clamp(x, 0, 1023)`` [CODE] FUN_1005545c (no Setup12_10.dat)."""
    return np.clip(np.asarray(codes, dtype=np.float64), 0.0, CODE_MAX_10)


def apply_reversal_range_adj_12to10(codes, limit: float = REVERSAL_12TO10_MAX):
    """Reversal ``RANGE_ADJ = 128 + x/3`` then ``12TO10 = clamp(x, 0, min(limit, 1023))``.

    [CODE] FUN_100a8028 -> FUN_100a8434 (0x10253b30..40); ``limit`` = 896 is
    [DATA] (ReversalRefParam +0x3b2fc). Documented for completeness; the
    simulation only models negatives.
    """
    y = 128.0 + np.asarray(codes, dtype=np.float64) / 3.0
    return np.clip(y, 0.0, min(float(limit), float(CODE_MAX_10)))


def luma_plane(codes) -> np.ndarray:
    """``(R + G + B) / 3`` luma plane of (..., 3) 12-bit codes [CODE]."""
    c = np.clip(np.asarray(codes, dtype=np.float64), 0.0, CODE_MAX_12)
    if c.shape[-1] != 3:
        raise ValueError(f"expected (..., 3) RGB codes, got shape {c.shape}")
    return c @ AE_LUMA_WEIGHTS


def luma_mean_code(codes) -> float:
    """``f34``: frame mean of the ``(R + G + B) / 3`` luma plane [CODE]."""
    return float(np.mean(luma_plane(codes)))


def _default_density_per_code() -> float:
    from spektrafilm.model.frontier_vm import key_steps
    return float(key_steps().density_per_code_d)


def density_to_codes(d, d_mid, density_per_code: float | None = None, *,
                     anchor: float | None = None, clip: bool = True) -> np.ndarray:
    """Base-removed instrument density -> 12-bit codes [ESTIMATE mapping, CODE scale].

    ``code = anchor + (d - d_mid) / density_per_code`` (default 1/512 D/code,
    V10). By default this is then clipped to ``[0, 4095]`` (the 12-bit bus);
    pass ``clip=False`` to inspect unclamped values.

    The default ``anchor`` is ``PRE_AE_ANCHOR`` (2048, mid-12-bit), the
    pre-``DENSITY`` bus **[ESTIMATE]**. To read post-``DENSITY`` codes, pass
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

    ``d = d_mid + (code - anchor) * density_per_code``. Default ``anchor`` is
    ``AE_PIVOT`` (512), the **[CODE]** post-``DENSITY`` pivot.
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
    ``pre_ae_anchor``, pre- / post-shift clip fractions, and the 12TO10 clip
    fractions this frame would get at ``CONTRAST k = 1`` with no operator
    offsets (after ``RANGE_ADJ``). The pipeline overwrites the latter with the
    values measured after the real gradation and offsets.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    anchor = PRE_AE_ANCHOR if pre_ae_anchor is None else float(pre_ae_anchor)
    raw = density_to_codes(d, d_mid, dpc, anchor=anchor, clip=False)
    codes = np.clip(raw, 0.0, CODE_MAX_12)
    f34 = luma_mean_code(codes)
    shift = density_shift_codes(f34, c)
    # The [CODE] DENSITY addend is `shift`. Re-anchoring pre-AE 2048 -> post-AE
    # 512 adds (anchor - AE_PIVOT) codes, so the net density change (no clip) is
    # (shift + anchor - 512) * dpc.
    effective_shift = shift + (anchor - AE_PIVOT)
    post = apply_density(codes, shift)
    out = codes_to_density(post, d_mid, dpc, anchor=AE_PIVOT)
    if hasattr(d, "base_removed"):
        out = type(d)(out, base_removed=d.base_removed)
    ra = AE_PIVOT + RANGE_ADJ_GAIN * (post - AE_PIVOT)  # RANGE_ADJ at k = 1 (prediction only)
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
        "post_12to10_low_frac": float(np.mean(ra < 0.0)) if n else 0.0,
        "post_12to10_high_frac": float(np.mean(ra > CODE_MAX_10)) if n else 0.0,
    }
    return out, stats


def log_exposure_to_codes(log_e, gamma, density_per_code: float | None = None) -> np.ndarray:
    """Rendered ``log_e`` -> post-``CONTRAST`` 12-bit code [ESTIMATE mapping].

    ``log_e = k (d - d_mid) / gamma (+ offsets)``, and CONTRAST is
    ``512 + k (x - 512)`` on ``x = 512 + (d - d_mid)/dpc``, so the
    post-CONTRAST code is ``512 + log_e * gamma / dpc``.
    """
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    return AE_PIVOT + np.asarray(log_e, dtype=np.float64) * np.asarray(gamma, dtype=np.float64) / dpc


def codes_to_log_exposure(codes, gamma, density_per_code: float | None = None) -> np.ndarray:
    """Inverse of :func:`log_exposure_to_codes`."""
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    return (np.asarray(codes, dtype=np.float64) - AE_PIVOT) * dpc / np.asarray(gamma, dtype=np.float64)


def twelve_to_ten_window_density(density_per_code: float | None = None) -> float:
    """Negative density spanned by the 10-bit window after RANGE_ADJ: ``1024 dpc / 0.875``."""
    dpc = _default_density_per_code() if density_per_code is None else float(density_per_code)
    return (CODE_MAX_10 + 1) * dpc / RANGE_ADJ_GAIN


def clamp_12to10_log_exposure(log_e, gamma, density_per_code: float | None = None, *,
                              return_stats: bool = False):
    """``RANGE_ADJ -> 12TO10`` applied to rendered ``log_e`` (after CONTRAST + offsets).

    1. post-CONTRAST code ``x = 512 + log_e * gamma / dpc``;
    2. ``RANGE_ADJ``: ``512 + 0.875 (x - 512)`` [CODE];
    3. ``12TO10``: ``clamp(., 0, 1023)`` [CODE];
    4. back to ``log_e`` through the inverse of ``RANGE_ADJ`` and step 1.

    Step 4 is the **[ESTIMATE]** choice: spektrafilm's tone curve already maps
    the stock's density back to scene log-exposure, so the 0.875 gain only sets
    the clip window (``log_e`` in ``[-512, +511] / 0.875 * dpc / gamma``,
    ~2.29 D of negative at 1/512) and does not flatten the rendering.

    With ``return_stats`` returns ``(log_e, {"low_frac", "high_frac"})``,
    the fraction of channel values clipped at 0 and at 1023.
    """
    x = log_exposure_to_codes(log_e, gamma, density_per_code)
    y = apply_range_adj(x)
    z = apply_12to10(y)
    out = codes_to_log_exposure(range_adj_inverse(z), gamma, density_per_code)
    if not return_stats:
        return out
    n = y.size
    return out, {
        "low_frac": float(np.mean(y < 0.0)) if n else 0.0,
        "high_frac": float(np.mean(y > CODE_MAX_10)) if n else 0.0,
    }
