from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from spektrafilm.profiles.io import Profile
from spektrafilm.utils.gamut_compression import (
    InputGamutCompressSpec,
    OutputGamutCompressSpec,
)
from spektrafilm.utils.morph_curves import PrintCurvesMorphParams



@dataclass
class DiffusionFilterParams:
    active: bool = False
    # filter_family selects PSF shape and absorption regime. Allowed values
    # are the keys of `_DIFFUSION_FILTER_SHAPES` in spektrafilm.model.diffusion.
    filter_family: str = "black_pro_mist"
    # commercial filter stops: 0, 1/8, 1/4, 1/2, 1, 2 (interpolated in between)
    strength: float = 0.5
    # multiplier on image-plane PSF widths (all per-group lambdas)
    spatial_scale: float = 1.0
    # additive bias to the family's halo warmth axis. The halo is energy-
    # conservingly redistributed across its sub-components per channel:
    # warmth > 0 pushes warm light (R + slight G) toward the OUTER halo
    # and cool light (B) toward the inner halo (and vice versa for
    # warmth < 0). 0 = use family default. Effective warmth is soft-
    # clamped to [-1.5, +1.5].
    halo_warmth: float = 0.0
    # Per-group fine-tune multipliers (advanced). Default 1.0 = use the
    # family preset unchanged. `*_intensity` scales the corresponding
    # group weight (w_c / w_h / w_b); the three weights are then
    # renormalized so they still sum to 1, i.e. the kernel stays
    # unit-normalised and the strength → p_s mapping is unchanged. So
    # these knobs reshuffle the relative split of energy between core,
    # halo and bloom, not the total deflected fraction. `*_size` scales
    # each group's lambda_um uniformly (all sub-components in that group
    # stretched by the same factor).
    core_intensity: float = 1.0
    core_size: float = 1.0
    halo_intensity: float = 1.0
    halo_size: float = 1.0
    bloom_intensity: float = 1.0
    bloom_size: float = 1.0


@dataclass
class CameraParams:
    exposure_compensation_ev: float = 0.0
    auto_exposure: bool = True
    auto_exposure_method: str = "center_weighted"
    lens_blur_um: float = 0.0
    film_format_mm: float = 35.0
    filter_uv: tuple[float, float, float] = (0.0, 410.0, 8.0)
    filter_ir: tuple[float, float, float] = (0.0, 675.0, 15.0)
    diffusion_filter: DiffusionFilterParams = field(default_factory=DiffusionFilterParams)


@dataclass
class EnlargerParams:
    illuminant: str = "TH-KG3"
    print_exposure: float = 1.0
    print_exposure_compensation: bool = True
    normalize_print_exposure: bool = True
    y_filter_shift: float = 0.0
    m_filter_shift: float = 0.0
    y_filter_neutral: float = 55 # kodak cc values
    m_filter_neutral: float = 65 # kodak cc values
    c_filter_neutral: float = 0 # kodak cc values
    lens_blur: float = 0.0
    diffusion_filter: DiffusionFilterParams = field(default_factory=DiffusionFilterParams)
    preflash_exposure: float = 0.0
    preflash_y_filter_shift: float = 0.0
    preflash_m_filter_shift: float = 0.0


FRONTIER_SCANNER_METHODS = ("default", "frontier_sp3000", "frontier_sp500")


@dataclass
class FrontierParams:
    """Operator-facing settings of the simulated Fujifilm Frontier scanner.

    Only used when ``ScannerParams.method`` is a Frontier method. The
    defaults are neutral (no roll setup, no offsets, no sharpening).
    """
    roll_density_setup: Literal["off", "roll"] = "off"
    density_offset: tuple[float, float, float] = (0.0, 0.0, 0.0)
    brightness_offset: float = 0.0
    contrast: Literal["soft", "standard", "hard"] = "standard"
    sharpness: Literal["off", "low", "std", "high"] = "off"
    hyper_tone: float = 0.0
    output_space: Literal["sRGB", "AdobeRGB"] = "sRGB"
    # Negative input matrix + post-matrix gains decoded from the SP500 VM
    # (spektrafilm.model.frontier_vm). "auto": SP500 factory matrix of unit
    # 3163563 for frontier_sp500, none for frontier_sp3000. "none" is the
    # previous behaviour (no input matrix, only the spectral capture crosstalk).
    input_matrix: Literal["auto", "sp500_unit_3163563", "sp500_mean_3units",
                          "fuji_generic_nega", "none"] = "auto"
    # Print chain of the Frontier negative rendering.
    # "labeled" (default): the labeled Frontier stages in runtime order
    #   NegaInput -> GRAY_BALANCE / DENSITY (opt-in) -> DCMY -> CONTRAST ->
    #   RANGE_ADJ -> 12TO10 -> 21 STDTONE -> 22 CHROMA -> 23 COLOR3D -> 25 FS3D_PD2Srgb.
    #   STDTONE is the DippA -> PD positive tone curve (replaces the placeholder
    #   log-linear gradation + extended Reinhard). STDTONE strength 1.0 by default.
    # "placeholder": the previous rendering (stock-anchored log-linear gradation,
    #   extended Reinhard, sRGB matrix placeholder) with the optional look stages
    #   (stdtone / color3d / chroma / output_lut) stacked on the rendered sRGB.
    print_chain: Literal["labeled", "placeholder"] = "labeled"
    # STDTONE / COLOR3D source in the labeled chain: "auto" uses the official
    # ColorData.dat set A tables when available (SPEKTRAFILM_COLORDATA), else the
    # clean-room analytic fits; "official" requires the file; "analytic" forces the fits.
    print_tables: Literal["auto", "official", "analytic"] = "auto"
    # Stage 25 in the labeled chain: the shipped official FS3D_PD2Srgb 33^3 LUT,
    # or the clean-room analytic fit.
    print_output_lut: Literal["fs3d", "analytic"] = "fs3d"
    # Blend of STDTONE toward identity in the labeled chain (1 = full curve).
    print_stdtone_strength: float = 1.0
    # Placeholder chain only: optional FS3D_PD2Srgb 33^3 output LUT (sRGB output only); off by default.
    output_lut: Literal["off", "fs3d_pd2srgb"] = "off"
    # Optional preference-look stages in the 10-bit PD domain, after Hyper Tone
    # and before the PD->sRGB LUT. Off by default (current output unchanged).
    # Tables come from ColorData.dat (not shipped; see frontier_look).
    stdtone: bool = False
    color3d: bool = False
    chroma: float = 0.0  # s in [-9, 9]; 0 is identity. [CODE] FUN_10007fe4
    # Domain of the 10-bit preference block (STDTONE / CHROMA / COLOR3D).
    # Default "rgb" follows the [DATA]/[CODE] increasing-lightness polarity
    # after 12TO10 (user decision 2026-12-01). "cmy" inverts codes
    # (1023 − x) into STDTONE / CHROMA / COLOR3D only and back; HYPER_TONE
    # and the FS3D_PD2Srgb LUT stay in RGB polarity. "cmy" is an
    # [ESTIMATE] / experimental look-match. Look stages themselves stay
    # off by default. Must match frontier_look.DEFAULT_LOOK_DOMAIN.
    look_domain: Literal["rgb", "cmy"] = "rgb"
    # Tone Adjust / 覆い焼き (manualHypertone) 7-setting presets, applied
    # as HYPER_TONE before STDTONE / CHROMA / COLOR3D. "standard" (0, 0)
    # is a no-op. Off by default. The k=level/50 hop, NegaRef +0x7490
    # source, and full-res buffer are [ESTIMATE]; see evidence.md V25.
    tone_adjust: Literal["standard", "all_hard", "all_soft",
                         "highlight_hard", "highlight_soft",
                         "shadow_hard", "shadow_soft"] = "standard"
    # Blend of STDTONE set A toward identity, used only when stdtone is on.
    # [ESTIMATE] placeholder (user choice 2026-11-28 after an exposure-matched
    # sweep on T1101248 / PS522328: 0.75 best on T110 at ~+0.83 stop; PS
    # prefers lower. Two frames only, not a Fujifilm value). Must match
    # frontier_look.DEFAULT_STDTONE_STRENGTH.
    stdtone_strength: float = 0.75
    # Optional DCMY C/M/Y key units, applied before contrast as 12-bit offsets
    # scaled by 10000/4296 (~0.00455 D at 1/512 D/code) and sign-negated for
    # negatives. (0,0,0) is a no-op.
    dcmy_keys: tuple[float, float, float] = (0.0, 0.0, 0.0)
    # Optional Frontier ``DENSITY`` auto-exposure (the scanner's per-frame
    # exposure stage, not ``camera.auto_exposure``): shifts all channels so the
    # frame's (R+G+B)/3 luma mean lands at 512 - 38 = 474 on the 12-bit bus
    # (1/512 D/code), before DCMY / contrast, then RANGE_ADJ (x 0.875 about
    # 512) and 12TO10 = clamp [0, 1023]. Off by default (output
    # unchanged). ``ae_correction`` is the prototype-model C in [-100, 100];
    # 0 = mean-centering only (no NegaAeParam.dat model). See evidence.md V26.
    auto_exposure: bool = False
    ae_correction: float = 0.0
    # Tier 2 Frontier auto-setup (all opt-in, off by default; see evidence.md
    # V28-V30). They read Fujifilm parameter files that are not shipped:
    # NegaRefParam.dat (SPEKTRAFILM_NEGAREFPARAM), NegaAwbParam.dat
    # (SPEKTRAFILM_NEGAAWBPARAM), NegaAeParam.dat (SPEKTRAFILM_NEGAAEPARAM).
    # auto_contrast: CONTRAST k from the luma P97 - P3 span (NegaRef +0x208A),
    # k = 1000 + coverage (k_table - 1000) / 100, applied as k/1000 on top of
    # the contrast preset. auto_contrast_coverage is the COL_POINT coverage
    # term (untraced, [ESTIMATE]; 100 = full table value).
    auto_contrast: bool = False
    auto_contrast_coverage: float = 100.0
    # auto_wb: NegaAwbParam.dat colour balance -> GRAY_BALANCE (dR, 0, dB)
    # added on the 12-bit bus before DENSITY.
    auto_wb: bool = False
    # auto_exposure_model: 52-feature NegaAeParam.dat model sets DENSITY's C
    # (replaces ae_correction). Only used when auto_exposure is on.
    auto_exposure_model: bool = False
    seed: int | None = None


@dataclass
class ScannerParams:
    lens_blur: float = 0.0
    white_correction: bool = False
    black_correction: bool = False
    white_level: float = 0.98
    black_level: float = 0.01
    unsharp_mask: tuple[float, float] = (0.7, 0.7)
    # "default" keeps the original scanner path untouched.
    method: Literal["default", "frontier_sp3000", "frontier_sp500"] = "default"
    capture_profile: str | None = None
    render_profile: str | None = None
    frontier: FrontierParams = field(default_factory=FrontierParams)


@dataclass
class GrainParams:
    active: bool = True
    sublayers_active: bool = True
    particle_area_um2: float = 0.2
    particle_scale: tuple[float, float, float] = (1.6, 1.6, 3.2)
    particle_scale_layers: tuple[float, float, float] = (2.0, 1.0, 0.5)
    density_min: tuple[float, float, float] = (0.03, 0.03, 0.03)
    uniformity: tuple[float, float, float] = (0.97, 0.99, 0.97)
    blur: float = 0.65
    blur_dye_clouds_um: float = 1.0
    micro_structure: tuple[float, float] = (0.2, 30)
    n_sub_layers: int = 1


@dataclass
class HalationParams:
    active: bool = True
    # high-level scalars (default 1.0 preserves the physical low-level defaults)
    scatter_amount: float = 1.0
    scatter_spatial_scale: float = 1.0
    halation_amount: float = 1.0
    halation_spatial_scale: float = 1.0
    # in-emulsion scatter — energy-preserving mixture: Gaussian core + exponential
    # tail (scatter_tail_um is the exponential decay constant, internally
    # dispatched to a Gaussian mixture by fast_exponential_filter)
    scatter_core_um: tuple[float, float, float] = (2.2, 2.0, 1.6)
    scatter_tail_um: tuple[float, float, float] = (9.3, 9.7, 9.1)
    scatter_tail_weight: tuple[float, float, float] = (0.78, 0.65, 0.67)
    # highlight boost — reconstructs pre-clip irradiance before propagation
    boost_ev: float = 0.0
    boost_range: float = 0.3
    protect_ev: float = 4.0
    # back-reflection halation — additive sum of N Gaussians with sqrt(k) widths
    halation_strength: tuple[float, float, float] = (0.05, 0.015, 0.0)
    halation_first_sigma_um: tuple[float, float, float] = (65.0, 65.0, 65.0)
    halation_n_bounces: int = 3
    halation_bounce_decay: float = 0.5
    halation_renormalize: bool = True


@dataclass
class DirCouplersParams:
    active: bool = True
    amount: float = 1.0
    inhibition_samelayer: float = 1.0
    inhibition_interlayer: float = 1.0
    gamma_samelayer_rgb: tuple[float, float, float] = (0.341, 0.324, 0.273)
    gamma_interlayer_r_to_gb: tuple[float, float] = (0.355, 0.305)
    gamma_interlayer_g_to_rb: tuple[float, float] = (0.154, 0.358)
    gamma_interlayer_b_to_rg: tuple[float, float] = (0.171, 0.225)
    diffusion_size_um: float = 20.0
    diffusion_tail_um: float = 200.0 # exponential tail for Lévy-like processes or environmental heterogeneity
    diffusion_tail_weight: float = 0.06

@dataclass
class GlareParams:
    active: bool = True
    percent: float = 0.03
    roughness: float = 0.7
    blur: float = 0.5


@dataclass
class FilmRenderingParams:
    density_curve_gamma: float = 1.0
    grain: GrainParams = field(default_factory=GrainParams)
    halation: HalationParams = field(default_factory=HalationParams)
    dir_couplers: DirCouplersParams = field(default_factory=DirCouplersParams)
    glare: GlareParams = field(default_factory=GlareParams)


@dataclass
class PrintRenderingParams:
    glare: GlareParams = field(default_factory=GlareParams)
    density_curves_morph: PrintCurvesMorphParams = field(
        default_factory=lambda: PrintCurvesMorphParams(active=False)
    )


@dataclass
class IOParams:
    input_color_space: str = "ProPhoto RGB"
    input_cctf_decoding: bool = False
    output_color_space: str = "sRGB"
    output_cctf_encoding: bool = True
    # Input gamut compression: smoothly pulls input chromaticities that
    # fall outside the visible spectral locus back inside (where Hanatos
    # 2025's spectral upsampling is well-defined). Baked into the
    # per-film tc_lut at build time so the per-pixel hot path is
    # untouched. See spektrafilm-research/studies/a00/a40_lut_system/n100
    # for the design.
    input_gamut_compress: InputGamutCompressSpec = field(default_factory=InputGamutCompressSpec)
    # Output gamut compression: smoothly compresses out-of-output-gamut
    # chromaticities (via the chroma knee) and above-white lightnesses
    # (via lightness_compression, a one-sided soft roll-off that leaves
    # black at 0) into the output primaries cube. With both engaged the
    # simulation output is guaranteed in [0, 1] and no downstream clip
    # is needed. See spektrafilm-research/studies/a00/a40_lut_system/n110
    # for the design and b40 for the smoothness analysis.
    output_gamut_compress: OutputGamutCompressSpec = field(default_factory=OutputGamutCompressSpec)
    crop: bool = False
    crop_center: tuple[float, float] = (0.5, 0.5)
    crop_size: tuple[float, float] = (0.1, 0.1)
    upscale_factor: float = 1.0
    scan_film: bool = False


@dataclass
class DebugParams:
    deactivate_spatial_effects: bool = False
    deactivate_stochastic_effects: bool = False
    print_timings: bool = False
    # When True, the pipeline behaves as a deterministic per-pixel transform
    # suitable for LUT sampling: spatial effects, stochastic effects,
    # auto-exposure, and scanner white/black/unsharp corrections are all
    # forced off, regardless of the underlying settings.
    lut_mode: bool = False


@dataclass
class TapsParams:
    """Pipeline tap configuration.

    ``inject`` and ``collect`` name the entry and exit points in the
    pipeline topology. Defaults of None mean "normal end-to-end run"
    (inject at rgb_in, collect at rgb_out).
    """
    inject: str | None = None
    collect: str | None = None


@dataclass
class SettingsParams:
    rgb_to_raw_method: str = "hanatos2025"
    apply_hanatos2025_adaptation_window: bool = True
    apply_hanatos2025_adaptation_surface: bool = False
    spectral_gaussian_blur: float = 0.0
    use_enlarger_lut: bool = False
    use_scanner_lut: bool = False
    lut_resolution: int = 17
    use_fast_stats: bool = False
    preview_max_size: int = 640
    preview_mode: bool = False
    neutral_print_filters_from_database: bool = True
    

@dataclass
class RuntimePhotoParams:
    film: Profile
    print: Profile
    film_render: FilmRenderingParams = field(default_factory=FilmRenderingParams)
    print_render: PrintRenderingParams = field(default_factory=PrintRenderingParams)
    camera: CameraParams = field(default_factory=CameraParams)
    enlarger: EnlargerParams = field(default_factory=EnlargerParams)
    scanner: ScannerParams = field(default_factory=ScannerParams)
    io: IOParams = field(default_factory=IOParams)
    debug: DebugParams = field(default_factory=DebugParams)
    settings: SettingsParams = field(default_factory=SettingsParams)
    taps: TapsParams = field(default_factory=TapsParams)

    def __post_init__(self):
        if not isinstance(self.film, Profile):
            raise TypeError("film must be a Profile instance")
        if not isinstance(self.print, Profile):
            raise TypeError("print must be a Profile instance")
