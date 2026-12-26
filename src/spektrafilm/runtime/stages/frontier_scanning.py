"""Simulated Fujifilm Frontier (SP500 / SP3000) film scanning.

Physical path: developed film CMY densities -> spectral density D(lambda)
-> per-channel narrowband capture through LED x filters x sensor QE
-> instrument RGB -> instrument density -> fixed positive rendering
-> output colour space. All physical constants come from the capture and
render profiles (``spektrafilm.model.scanner_profiles``).
"""
from __future__ import annotations

from typing import NewType

import warnings

import numpy as np

from spektrafilm.model.film_spectral import film_spectral_density
from spektrafilm.model.scanner_profiles import ScannerCaptureProfile

InstrumentRGB = NewType("InstrumentRGB", np.ndarray)


def film_valid_wavelengths(film_profile) -> np.ndarray:
    """Boolean mask of grid wavelengths where the film's dye and base data are defined."""
    cd = np.asarray(film_profile.data.channel_density, dtype=np.float64)
    bd = np.asarray(film_profile.data.base_density, dtype=np.float64)
    return np.all(np.isfinite(cd), axis=1) & np.isfinite(bd)


def capture_kernels(capture: ScannerCaptureProfile, valid: np.ndarray | None = None) -> np.ndarray:
    """Normalised per-channel kernels (n_wl, 3); each column sums to 1.

    ``valid`` restricts the kernels to wavelengths where film data exist;
    kernel weight outside is dropped (with a warning above 1%) rather than
    treated as opaque or clear film.
    """
    k = capture.channel_kernels().astype(np.float64)
    total = k.sum(axis=0)
    if valid is not None:
        k = np.where(valid[:, None], k, 0.0)
        lost = 1.0 - k.sum(axis=0) / np.where(total > 0, total, 1.0)
        if np.any(lost > 0.01):
            warnings.warn(
                f"capture profile {capture.id!r}: {np.round(lost * 100, 1)}% of R,G,B kernel weight "
                "falls where the film profile has no spectral data and is ignored",
                stacklevel=2,
            )
    s = k.sum(axis=0)
    if np.any(s <= 0):
        raise ValueError(f"capture profile {capture.id!r} has an empty channel kernel")
    return k / s


def capture_direct(cmy: np.ndarray, film_profile, capture: ScannerCaptureProfile) -> InstrumentRGB:
    """S_c = sum_l K_c(l) 10^-D(l) / sum_l K_c(l), for (..., 3) CMY input."""
    valid = film_valid_wavelengths(film_profile)
    d = film_spectral_density(cmy, film_profile, include_base=True)
    t = np.where(valid, 10.0 ** (-np.nan_to_num(d)), 0.0)
    return InstrumentRGB(t @ capture_kernels(capture, valid))


def capture_crosstalk_matrix(film_profile, capture: ScannerCaptureProfile) -> np.ndarray:
    """3x3 matrix M[c, j]: fraction of scanner channel c's kernel absorbed by dye j.

    Rows are scanner channels R, G, B; columns are dyes C, M, Y. Each dye's
    spectral density is normalised to unit peak, so a perfectly selective
    scanner gives a diagonal-dominant matrix.
    """
    k = capture_kernels(capture, film_valid_wavelengths(film_profile))
    dyes = np.asarray(film_profile.data.channel_density, dtype=np.float64)
    dyes = dyes / np.nanmax(dyes, axis=0)
    dyes = np.nan_to_num(dyes)
    return k.T @ dyes


DEFAULT_CAPTURE_PRESET = "community_spd"
DEFAULT_RENDER_PROFILE = "frontier_estimate"


class FrontierScanningStage:
    """Film CMY -> Frontier capture -> fixed positive rendering -> output RGB.

    Replaces both PrintingStage and ScanningStage for the Frontier methods.
    """

    def __init__(self, film, film_render_params, scanner_params, io_params, settings_params, lut_service,
                 resize_service=None, debug_params=None):
        from spektrafilm.model.frontier_render import StockReference, instrument_density
        from spektrafilm.model.scanner_profiles import load_capture_profile, load_render_profile

        self._film = film
        self._film_render = film_render_params
        self._scanner = scanner_params
        self._fr = scanner_params.frontier
        self._io = io_params
        self._settings = settings_params
        self._lut_service = lut_service
        self._resize_service = resize_service
        self._debug = debug_params
        self.timings = {}
        self.last_auto_exposure = None  # stats of the last DENSITY pass (diagnostic)
        self.last_auto_wb = None        # GRAY_BALANCE auto WB diagnostics (Tier 2, opt-in)
        self.last_auto_contrast = None  # auto CONTRAST k diagnostics (Tier 2, opt-in)
        # Optional face input for the NegaAeParam model (bank 1): an (H, W) bool
        # mask on the rendered grid, or normalised (x0, y0, x1, y1) boxes.
        self.ae_face_mask = None
        self.ae_face_boxes = None

        method = scanner_params.method
        if method not in ("frontier_sp3000", "frontier_sp500"):
            raise ValueError(f"FrontierScanningStage needs a frontier method, got {method!r}")
        self.capture_profile = load_capture_profile(
            scanner_params.capture_profile or f"{method}_{DEFAULT_CAPTURE_PRESET}")
        self.render_profile = load_render_profile(scanner_params.render_profile or DEFAULT_RENDER_PROFILE)
        from spektrafilm.model.frontier_vm import load_input_matrix, resolve_input_matrix_id
        self.input_matrix = load_input_matrix(
            resolve_input_matrix_id(getattr(self._fr, "input_matrix", "auto"), method))
        from spektrafilm.model.frontier_print_chain import PRINT_CHAINS, PRINT_OUTPUT_LUTS, resolve_tables
        self.print_chain = getattr(self._fr, "print_chain", "labeled")
        if self.print_chain not in PRINT_CHAINS:
            raise ValueError(f"unknown Frontier print_chain {self.print_chain!r}; choose from {PRINT_CHAINS}")
        self.print_tables = getattr(self._fr, "print_tables", "auto")
        self.print_output_lut = getattr(self._fr, "print_output_lut", "fs3d")
        if self.print_output_lut not in PRINT_OUTPUT_LUTS:
            raise ValueError(f"unknown Frontier print_output_lut {self.print_output_lut!r}")
        self.print_stdtone_strength = float(getattr(self._fr, "print_stdtone_strength", 1.0))
        self.labeled = self.print_chain == "labeled"
        self.table_source = resolve_tables(self.print_tables) if self.labeled else None
        self.output_lut = getattr(self._fr, "output_lut", "off")
        if self.output_lut not in ("off", "fs3d_pd2srgb"):
            raise ValueError(f"unknown Frontier output LUT {self.output_lut!r}")
        from spektrafilm.model.frontier_hypertone import (
            DEFAULT_TONE_ADJUST, resolve_negaref_path, tone_adjust_is_noop,
        )
        from spektrafilm.model.frontier_look import DEFAULT_LOOK_DOMAIN, DEFAULT_STDTONE_STRENGTH

        self.stdtone = bool(getattr(self._fr, "stdtone", False))
        self.color3d = bool(getattr(self._fr, "color3d", False))
        self.chroma = float(getattr(self._fr, "chroma", 0.0))
        self.look_domain = getattr(self._fr, "look_domain", DEFAULT_LOOK_DOMAIN)
        self.stdtone_strength = float(getattr(self._fr, "stdtone_strength", DEFAULT_STDTONE_STRENGTH))
        self.tone_adjust = getattr(self._fr, "tone_adjust", DEFAULT_TONE_ADJUST)
        self.dcmy_keys = tuple(getattr(self._fr, "dcmy_keys", (0.0, 0.0, 0.0)))
        self._look_on = (
            self.stdtone or self.color3d or self.chroma != 0.0
            or not tone_adjust_is_noop(self.tone_adjust)
        )
        if self.labeled and self._fr.output_space != "sRGB":
            raise ValueError(
                "the labeled Frontier print chain (FS3D_PD2Srgb) produces sRGB; "
                "set output_space='sRGB' or print_chain='placeholder'"
            )
        if not self.labeled and (self.output_lut == "fs3d_pd2srgb" or self._look_on) and self._fr.output_space != "sRGB":
            raise ValueError(
                "output_lut / STDTONE / COLOR3D / CHROMA / Tone Adjust produce sRGB; "
                "set output_space='sRGB'"
            )
        if not self.labeled and (self.stdtone or self.color3d):
            from spektrafilm.model.frontier_look import resolve_colordata_path
            resolve_colordata_path()  # fail early with a clear message
        if self.labeled:
            legacy = [n for n, on in (("stdtone", self.stdtone), ("color3d", self.color3d),
                                      ("output_lut", self.output_lut != "off"),
                                      ("look_domain", self.look_domain != DEFAULT_LOOK_DOMAIN),
                                      ("stdtone_strength", self.stdtone_strength != DEFAULT_STDTONE_STRENGTH)) if on]
            if legacy:
                raise ValueError(
                    f"{', '.join(legacy)} belong to the placeholder print chain (they stack the look on the "
                    "rendered sRGB). The labeled chain always runs STDTONE, COLOR3D and FS3D_PD2Srgb; use "
                    "print_tables / print_stdtone_strength / print_output_lut, or set print_chain='placeholder'."
                )
        if not tone_adjust_is_noop(self.tone_adjust):
            resolve_negaref_path()  # fail early with a clear message
        self.stage_trace: list[str] = []

        dc = np.asarray(film.data.density_curves, dtype=np.float64)
        self._data_min = np.minimum(0.0, -np.asarray(film_render_params.grain.density_min, dtype=np.float64))
        self._data_max = np.nanmax(dc, axis=0) + 0.2
        self._capture_lut = None
        if settings_params.use_scanner_lut:
            self._capture_lut = lut_service.spectral_compute_frontier_capture(
                film, self.capture_profile, self._data_min, self._data_max)

        # film base in instrument density (CMY = 0)
        self.base_density = np.asarray(instrument_density(self._capture_direct(np.zeros((1, 3))))).reshape(3)

        # per-stock mid-grey anchor (fixed film-type setup, not per-roll)
        le = np.asarray(film.data.log_exposure, dtype=np.float64)
        probes = []
        for x in (-0.5, 0.0, 0.5):
            cmy = []
            for c in range(3):
                ok = np.isfinite(dc[:, c])
                cmy.append(np.interp(x, le[ok], dc[ok, c]))
            probes.append(cmy)
        d = np.asarray(instrument_density(self._capture_direct(np.asarray(probes)))) - self.base_density
        from spektrafilm.model.frontier_vm import apply_input_matrix
        d = np.asarray(apply_input_matrix(d, self.input_matrix))  # reference in matrixed space
        self.stock_reference = StockReference(d_mid=d[1], gamma=(d[2] - d[0]) / 1.0)
        if np.any(self.stock_reference.gamma <= 0):
            raise ValueError("film stock gives a non-positive instrument gamma; cannot render")

    def _capture_direct(self, cmy):
        return capture_direct(cmy, self._film, self.capture_profile)

    # pipeline nodes

    def _spatial_on(self) -> bool:
        return not (self._debug is not None and self._debug.deactivate_spatial_effects)

    def _stochastic_on(self) -> bool:
        return not (self._debug is not None and self._debug.deactivate_stochastic_effects)

    def _pixel_size_um(self):
        return None if self._resize_service is None else self._resize_service.pixel_size_um

    def capture(self, cmy_film: np.ndarray) -> InstrumentRGB:
        from spektrafilm.model.frontier_optics import add_sensor_noise, apply_flare, apply_mtf, quantise
        if self._capture_lut is not None:
            s = 10.0 ** self._capture_lut(cmy_film)
        else:
            s = self._capture_direct(cmy_film)
        cap = self.capture_profile
        if self._spatial_on() and np.ndim(s) == 3:
            s = apply_mtf(s, cap.mtf, self._pixel_size_um())
            s = apply_flare(s, cap.mtf.get("flare"), self._pixel_size_um())
        if self._stochastic_on():
            s = add_sensor_noise(s, cap.noise, np.random.default_rng(self._fr.seed))
        s = quantise(s, cap.adc_bits)
        return InstrumentRGB(s)

    def to_density(self, s: InstrumentRGB):
        """Base-removed instrument density after the Frontier input matrix + gains.

        This is the INSTRUMENT_DENSITY tap: with ``input_matrix='none'`` it is
        the raw instrument density (previous behaviour); otherwise it is in the
        matrixed space, the same space as ``stock_reference`` and the roll setup.
        """
        from spektrafilm.model.frontier_render import instrument_density, remove_base
        from spektrafilm.model.frontier_vm import apply_input_matrix
        return apply_input_matrix(remove_base(instrument_density(s), self.base_density), self.input_matrix)

    def render(self, d) -> np.ndarray:
        from spektrafilm.model.frontier_render import (
            InstrumentDensity, apply_gradation, apply_user_offsets, tone_map,
        )
        if not isinstance(d, InstrumentDensity):
            d = InstrumentDensity(d, base_removed=True)  # tap contract: injected density is base-removed
        trace = self.stage_trace = ["NegaInput"]
        # Runtime order [CODE] (frontier_auto_exposure.RUNTIME_STAGE_ORDER): FILM_END (base
        # removal, in to_density) -> GRAY_BALANCE (stock mid-grey, per-channel d_mid inside
        # apply_gradation; it commutes with the uniform DENSITY shift) -> DENSITY -> DCMY ->
        # CONTRAST -> RANGE_ADJ -> 12TO10 -> HYPER_TONE -> ... -> FS3D_PD2Srgb.
        # DENSITY auto-exposure on the 12-bit bus (1/512 D/code [CODE]; the code <-> density
        # anchor is [ESTIMATE], see model/frontier_auto_exposure.py).
        ae_on = bool(getattr(self._fr, "auto_exposure", False))
        # Tier 2 auto-setup (each opt-in, off by default; evidence.md V28-V30). They read
        # the stock-balanced post-FILM_END hub (512 + fe_G + d*512, [ESTIMATE] mapping).
        if bool(getattr(self._fr, "auto_wb", False)):
            # GRAY_BALANCE: NegaAwbParam.dat model -> (dR, 0, dB) codes, before DENSITY [CODE].
            from spektrafilm.model.frontier_auto_wb import apply_gray_balance, auto_wb_codes
            self.last_auto_wb = auto_wb_codes(d, self.stock_reference.d_mid, self.base_density)
            d = apply_gray_balance(d, (self.last_auto_wb["dR"], 0, self.last_auto_wb["dB"]))
            trace.append("GRAY_BALANCE")
        else:
            self.last_auto_wb = None
        if ae_on:
            from spektrafilm.model.frontier_auto_exposure import (
                DEFAULT_AE_CORRECTION, auto_exposure_density,
            )
            c = getattr(self._fr, "ae_correction", DEFAULT_AE_CORRECTION)
            model = None
            if bool(getattr(self._fr, "auto_exposure_model", False)):
                # 52-feature NegaAeParam.dat model sets C [CODE]; replaces ae_correction.
                from spektrafilm.model.frontier_ae_model import auto_exposure_c
                model = auto_exposure_c(d, self.stock_reference.d_mid, self.base_density,
                                        face_mask=self.ae_face_mask, face_boxes=self.ae_face_boxes)
                c = model["C"]
            d, self.last_auto_exposure = auto_exposure_density(d, self.stock_reference.d_mid, c=c)
            trace.append("DENSITY")
            self.last_auto_exposure["c_source"] = "model" if model is not None else "manual"
            if model is not None:
                self.last_auto_exposure["model"] = model
        else:
            self.last_auto_exposure = None
        k_auto = None
        if bool(getattr(self._fr, "auto_contrast", False)):
            # CONTRAST k from the pre-CONTRAST luma P97 - P3 span [CODE] FUN_100551d8;
            # DENSITY is a uniform shift so measuring after it does not change k.
            from spektrafilm.model.frontier_auto_setup import (
                DEFAULT_AUTO_CONTRAST_COVERAGE, auto_contrast_k, hub_analysis_image, load_contrast_table,
            )
            self.last_auto_contrast = auto_contrast_k(
                hub_analysis_image(d, self.stock_reference.d_mid, self.base_density),
                load_contrast_table(),
                getattr(self._fr, "auto_contrast_coverage", DEFAULT_AUTO_CONTRAST_COVERAGE))
            k_auto = self.last_auto_contrast["k"]
        else:
            self.last_auto_contrast = None
        # DCMY 12-bit key offsets (10000/4296 codes/unit at 1/512 D/code), before contrast
        # ([CODE] scale and sign; click -> unit V19 is [ESTIMATE]).
        dcmy = tuple(getattr(self._fr, "dcmy_keys", (0.0, 0.0, 0.0)))
        if any(dcmy):
            from spektrafilm.model.frontier_vm import apply_dcmy_keys
            d = apply_dcmy_keys(d, dcmy, negative=True)
        if any(dcmy):
            trace.append("DCMY")
        log_e = apply_gradation(d, self.render_profile, self._fr.contrast, self.stock_reference)
        if k_auto is not None and k_auto != 1000:
            # CONTRAST y = 512 + (k/1000)(x - 512) [CODE]; pivot 512 <-> log_e 0 (d = d_mid),
            # applied on top of the contrast preset slope [ESTIMATE composition].
            log_e = np.asarray(log_e) * (k_auto / 1000.0)
        log_e = apply_user_offsets(log_e, self._fr.density_offset, self._fr.brightness_offset)
        if self.labeled:
            return self._labeled_codes(log_e, trace)
        if ae_on:
            # RANGE_ADJ (512 + 0.875 (x - 512)) then 12TO10 = clamp(x, 0, 1023), after
            # DCMY / CONTRAST / offsets ([CODE] FUN_100553d8, FUN_1005545c). The
            # code <-> log_e mapping is [ESTIMATE]; see clamp_12to10_log_exposure.
            from spektrafilm.model.frontier_auto_exposure import clamp_12to10_log_exposure
            log_e, clip = clamp_12to10_log_exposure(
                log_e, self.stock_reference.gamma, return_stats=True)
            if self.last_auto_exposure is not None:
                self.last_auto_exposure["post_12to10_low_frac"] = clip["low_frac"]
                self.last_auto_exposure["post_12to10_high_frac"] = clip["high_frac"]
        if self._fr.hyper_tone and self._spatial_on() and np.ndim(log_e) == 3:
            from spektrafilm.model.frontier_local_tone import hyper_tone
            log_e = hyper_tone(np.asarray(log_e), self._fr.hyper_tone)
        lin = np.asarray(tone_map(log_e, self.render_profile))
        if self._fr.sharpness != "off" and self._spatial_on() and lin.ndim == 3:
            from spektrafilm.model.frontier_local_tone import frontier_sharpen
            lin = frontier_sharpen(lin, self._fr.sharpness)
        return lin

    def _labeled_codes(self, log_e, trace) -> np.ndarray:
        """Labeled chain: post-CONTRAST log_e -> 10-bit DippA codes (FRONTIER_RENDERED tap).

        CONTRAST -> RANGE_ADJ (512 + 0.875 (x - 512)) -> 12TO10 = clamp(x, 0, 1023),
        with the [ESTIMATE] code <-> density mapping of frontier_auto_exposure
        (stock mid-grey at the 512 pivot, 1/512 D per code). Unlike the placeholder
        chain, the 0.875 RANGE_ADJ gain is kept: it sets the density span that
        enters the fixed STDTONE curve.
        """
        from spektrafilm.model.frontier_auto_exposure import (
            apply_12to10, apply_range_adj, codes_to_log_exposure, log_exposure_to_codes,
        )
        gamma = self.stock_reference.gamma
        codes = apply_12to10(apply_range_adj(log_exposure_to_codes(log_e, gamma)))
        trace += ["CONTRAST", "RANGE_ADJ", "12TO10"]
        tone_adjust = getattr(self._fr, "tone_adjust", "standard")
        from spektrafilm.model.frontier_hypertone import apply_hypertone, tone_adjust_is_noop
        if not tone_adjust_is_noop(tone_adjust):
            codes = apply_hypertone(codes, tone_adjust=tone_adjust,
                                    spatial=self._spatial_on() and np.ndim(codes) == 3)
            trace.append("HYPER_TONE(tone_adjust)")
        if self._fr.hyper_tone and self._spatial_on() and np.ndim(codes) == 3:
            from spektrafilm.model.frontier_local_tone import hyper_tone
            le = codes_to_log_exposure(codes, gamma)
            codes = apply_12to10(log_exposure_to_codes(hyper_tone(np.asarray(le), self._fr.hyper_tone), gamma))
            trace.append("HYPER_TONE")
        return np.asarray(codes)

    def output(self, rendered: np.ndarray) -> np.ndarray:
        from spektrafilm.model.frontier_render import to_output
        from spektrafilm.model.frontier_hypertone import DEFAULT_TONE_ADJUST, tone_adjust_is_noop
        from spektrafilm.model.frontier_look import DEFAULT_LOOK_DOMAIN, DEFAULT_STDTONE_STRENGTH

        stdtone = bool(getattr(self._fr, "stdtone", False))
        color3d = bool(getattr(self._fr, "color3d", False))
        chroma = float(getattr(self._fr, "chroma", 0.0))
        look_domain = getattr(self._fr, "look_domain", DEFAULT_LOOK_DOMAIN)
        stdtone_strength = float(getattr(self._fr, "stdtone_strength", DEFAULT_STDTONE_STRENGTH))
        tone_adjust = getattr(self._fr, "tone_adjust", DEFAULT_TONE_ADJUST)
        look_on = stdtone or color3d or chroma != 0.0 or not tone_adjust_is_noop(tone_adjust)
        if self.labeled:
            from spektrafilm.model.frontier_print_chain import apply_print_chain
            trace = self.stage_trace
            enc = apply_print_chain(
                rendered, source=self.table_source, stdtone_strength=self.print_stdtone_strength,
                chroma=chroma, output_lut=self.print_output_lut, trace=trace,
            )
            if self._fr.sharpness != "off" and self._spatial_on() and np.ndim(enc) == 3:
                import colour
                from spektrafilm.model.frontier_local_tone import frontier_sharpen
                enc = colour.cctf_encoding(
                    frontier_sharpen(colour.cctf_decoding(np.clip(enc, 0, 1), function="sRGB"), self._fr.sharpness),
                    function="sRGB")
                trace.append("YMIX_HYPER_SHARP(surrogate)")
            if not self._io.output_cctf_encoding:
                import colour
                enc = colour.cctf_decoding(np.clip(enc, 0, 1), function="sRGB")
            return np.asarray(enc)
        if self.output_lut == "fs3d_pd2srgb" or look_on:
            from spektrafilm.model.frontier_look import apply_preference_look
            from spektrafilm.model.frontier_vm import (
                apply_fs3d_pd2srgb, pd_to_srgb_encoded_neutral, srgb_encoded_to_pd,
            )
            # Shared mapping into 10-bit PD ([ESTIMATE], same as apply_pd2srgb).
            enc = np.asarray(to_output(rendered, self.render_profile, "sRGB"))
            pd = srgb_encoded_to_pd(enc)
            # HYPER_TONE → STDTONE → CHROMA → COLOR3D is [CODE] IceScriptCore
            # @ 0x100363e8; residual [ESTIMATE]: Execute() not single-stepped.
            # look_domain 'cmy' invert is [ESTIMATE] and wraps the look tables
            # only; HYPER_TONE and the output LUT stay RGB.
            pd = apply_preference_look(
                pd, stdtone=stdtone, chroma=chroma, color3d=color3d,
                look_domain=look_domain, stdtone_strength=stdtone_strength,
                tone_adjust=tone_adjust,
            )
            if self.output_lut == "fs3d_pd2srgb":
                enc = apply_fs3d_pd2srgb(pd)
            else:
                enc = pd_to_srgb_encoded_neutral(pd)
            if not self._io.output_cctf_encoding:
                import colour
                enc = colour.models.eotf_sRGB(enc)
            return np.asarray(enc)
        return np.asarray(to_output(rendered, self.render_profile, self._fr.output_space,
                                    cctf_encoding=self._io.output_cctf_encoding))

    def scan(self, cmy_film: np.ndarray) -> np.ndarray:
        return self.output(self.render(self.to_density(self.capture(cmy_film))))
