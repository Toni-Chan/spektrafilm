"""Frontier DENSITY auto-exposure stage (C = 0 mean-centering, off by default)."""
from dataclasses import fields

import numpy as np
import pytest

from spektrafilm.model import frontier_auto_exposure as ae
from spektrafilm.model import frontier_vm as fv
from spektrafilm.model.frontier_render import InstrumentDensity
from spektrafilm.runtime.params_builder import clone_runtime_params, digest_params
from spektrafilm.runtime.params_schema import FrontierParams
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params

D_MID = np.array([0.8, 0.9, 1.0])


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _scene(scale=1.0):
    rng = np.random.default_rng(3)
    base = rng.uniform(0.02, 0.5, (6, 8, 3))
    return base * scale


def _dens(offset, noise=0.05, seed=0):
    rng = np.random.default_rng(seed)
    d = D_MID + offset + rng.normal(0.0, noise, (10, 12, 3))
    return InstrumentDensity(d, base_removed=True)


# ---------------------------------------------------------------- constants and formula [CODE]

@pytest.mark.unit
def test_constants_match_spec():
    assert ae.AE_PIVOT == 512 and ae.AE_BIAS == 38 and ae.AE_TARGET_MEAN == 474
    assert ae.AE_C_SCALE == pytest.approx(4.0448)
    assert (ae.AE_C_MIN, ae.AE_C_MAX) == (-100.0, 100.0)
    assert (ae.CODE_MAX_12, ae.CODE_MAX_10) == (4095, 1023)
    assert ae.PRE_AE_ANCHOR == 2048
    np.testing.assert_allclose(ae.AE_LUMA_WEIGHTS * 128, [40, 48, 40])
    assert ae.AE_LUMA_WEIGHTS.sum() == pytest.approx(1.0)


@pytest.mark.unit
def test_density_code_formula_and_c_rounding():
    assert ae.ae_correction_codes(0) == 0
    assert ae.ae_correction_codes(10) == round(4.0448 * 10) == 40
    assert ae.ae_correction_codes(-10) == -40
    assert ae.ae_correction_codes(1) == 4
    assert ae.density_code(300.0, 0.0) == 338.0
    assert ae.density_code(300.0, 10.0) == 300.0 + 38 + 40
    # DENSITY shift = 512 - density_code
    assert ae.density_shift_codes(300.0, 0.0) == 512 - 338
    assert ae.density_shift_codes(474.0, 0.0) == 0.0  # already at target mean


@pytest.mark.unit
def test_c_is_clamped_to_plus_minus_100():
    assert ae.clamp_ae_correction(250) == 100.0
    assert ae.clamp_ae_correction(-250) == -100.0
    assert ae.clamp_ae_correction(37.5) == 37.5
    assert ae.ae_correction_codes(1e6) == ae.ae_correction_codes(100) == round(404.48)
    assert ae.ae_correction_codes(-1e6) == ae.ae_correction_codes(-100) == -404
    assert ae.density_code(500.0, 123) == ae.density_code(500.0, 100)
    with pytest.raises(ValueError):
        ae.clamp_ae_correction(float("nan"))
    with pytest.raises(ValueError):
        ae.clamp_ae_correction(float("inf"))


@pytest.mark.unit
def test_apply_density_and_12to10_clamps():
    x = np.array([0.0, 100.0, 4000.0, 4095.0])
    np.testing.assert_array_equal(ae.apply_density(x, 200), [200, 300, 4095, 4095])
    np.testing.assert_array_equal(ae.apply_density(x, -150), [0, 0, 3850, 3945])
    y = np.array([-5.0, 0.0, 512.0, 1023.0, 1500.0, 4095.0])
    np.testing.assert_array_equal(ae.apply_12to10(y), [0, 0, 512, 1023, 1023, 1023])


@pytest.mark.unit
def test_luma_mean_uses_documented_weights():
    codes = np.zeros((4, 5, 3))
    codes[..., 0], codes[..., 1], codes[..., 2] = 1000.0, 2000.0, 3000.0
    assert ae.luma_mean_code(codes) == pytest.approx((40 * 1000 + 48 * 2000 + 40 * 3000) / 128)
    grey = np.full((3, 3, 3), 700.0)
    assert ae.luma_mean_code(grey) == pytest.approx(700.0)
    with pytest.raises(ValueError):
        ae.luma_mean_code(np.zeros((4, 2)))


# ---------------------------------------------------------------- density-domain stage: mean-centering

@pytest.mark.unit
def test_code_density_mapping_anchors_and_invertibility():
    dpc = fv.key_steps().density_per_code_d
    # pre-DENSITY default is mid-12-bit 2048 [ESTIMATE]
    np.testing.assert_allclose(ae.density_to_codes(D_MID, D_MID), [2048, 2048, 2048])
    np.testing.assert_allclose(ae.density_to_codes(D_MID + 100 * dpc, D_MID), [2148, 2148, 2148])
    # post-DENSITY / 12TO10 pivot is 512 [CODE]
    np.testing.assert_allclose(ae.density_to_codes(D_MID, D_MID, anchor=ae.AE_PIVOT), [512, 512, 512])
    np.testing.assert_allclose(ae.density_to_codes(D_MID + 100 * dpc, D_MID, anchor=ae.AE_PIVOT), [612, 612, 612])
    # invertibility only holds when both sides share an anchor and nothing clips
    for anchor in (ae.PRE_AE_ANCHOR, ae.AE_PIVOT, 1000.0):
        codes = np.array([[100.0, float(anchor), 2000.0]])
        dens = ae.codes_to_density(codes, D_MID, anchor=anchor)
        np.testing.assert_allclose(ae.density_to_codes(dens, D_MID, anchor=anchor), codes)
        np.testing.assert_allclose(
            ae.codes_to_density(ae.density_to_codes(D_MID, D_MID, anchor=anchor), D_MID, anchor=anchor),
            D_MID,
        )
    # mismatched anchors are not inverses
    with_pre = ae.density_to_codes(D_MID, D_MID)  # 2048
    back = ae.codes_to_density(with_pre, D_MID)   # default post-AE 512
    assert not np.allclose(back, D_MID)


@pytest.mark.unit
@pytest.mark.parametrize("offset", [-1.2, -0.4, 0.3, 0.9])
def test_mean_centering_on_dark_and_bright_frames(offset):
    d = _dens(offset)
    out, st = ae.auto_exposure_density(d, D_MID, c=0.0)
    assert isinstance(out, InstrumentDensity) and out.base_removed
    # after DENSITY the frame's luminance mean sits at 512 - 38 = 474 (no clipping here)
    post = ae.density_to_codes(out, D_MID, anchor=ae.AE_PIVOT)
    assert ae.luma_mean_code(post) == pytest.approx(474.0, abs=1e-6)
    assert st["f34"] == pytest.approx(ae.luma_mean_code(ae.density_to_codes(d, D_MID)))
    assert st["pre_ae_anchor"] == ae.PRE_AE_ANCHOR
    assert st["density_code"] == pytest.approx(st["f34"] + 38)
    assert st["shift_codes"] == pytest.approx(474.0 - st["f34"])
    # uniform shift on all three channels, equal to shift * density_per_code
    delta = np.asarray(out) - np.asarray(d)
    np.testing.assert_allclose(delta, st["shift_density"], atol=1e-12)
    # dark frames are lifted, bright frames are lowered
    assert (delta.mean() > 0) == (offset < 0)


@pytest.mark.unit
def test_c_shifts_the_target_mean_and_clamps():
    d = _dens(0.2)
    for c, target in [(10, 474 - 40), (-10, 474 + 40), (100, 474 - 404), (-100, 474 + 404),
                      (500, 474 - 404), (-500, 474 + 404)]:
        out, _ = ae.auto_exposure_density(d, D_MID, c=c)
        post = ae.density_to_codes(out, D_MID, anchor=ae.AE_PIVOT)
        assert ae.luma_mean_code(post) == pytest.approx(target, abs=1e-6)


@pytest.mark.unit
def test_already_centered_frame_is_unchanged():
    dpc = fv.key_steps().density_per_code_d
    d = InstrumentDensity(np.broadcast_to(D_MID - 38 * dpc, (4, 4, 3)).copy(), base_removed=True)
    out, st = ae.auto_exposure_density(d, D_MID)
    # Density is already at the C=0 target, so it is unchanged. The pre-AE
    # codes sit at 2048-38=2010, so DENSITY still shifts by 512-2048=-1536
    # onto the post-AE 512 pivot; the two anchors cancel.
    assert st["shift_codes"] == pytest.approx(ae.AE_PIVOT - ae.PRE_AE_ANCHOR, abs=1e-9)
    np.testing.assert_allclose(out, d, atol=1e-12)


@pytest.mark.unit
def test_density_per_code_scale_is_overridable():
    d = _dens(0.5)
    a, sa = ae.auto_exposure_density(d, D_MID, density_per_code=1 / 1024)
    assert sa["density_per_code"] == pytest.approx(1 / 1024)
    codes = ae.density_to_codes(a, D_MID, 1 / 1024, anchor=ae.AE_PIVOT)
    assert ae.luma_mean_code(codes) == pytest.approx(474.0, abs=1e-6)
    assert sa["pre_clip_low_frac"] == 0.0


@pytest.mark.unit
def test_12to10_on_log_exposure_clamps_codes_0_to_1023():
    gamma, k, dpc = np.array([0.5, 0.6, 0.7]), 1.2, fv.key_steps().density_per_code_d
    lo = -512 * dpc * k / gamma
    hi = 511 * dpc * k / gamma
    x = np.array([[-100.0, -100.0, -100.0], [0.0, 0.0, 0.0], [100.0, 100.0, 100.0]])
    out = ae.clamp_12to10_log_exposure(x, gamma, k)
    np.testing.assert_allclose(out[0], lo)
    np.testing.assert_allclose(out[2], hi)
    np.testing.assert_allclose(out[1], 0.0)  # mid-grey (code 512) untouched


@pytest.mark.unit
def test_underexposed_shadows_keep_separation_at_firmware_scale():
    """Shadows 0.8–1.2 D below d_mid at dpc=1/1024 must not flatten.

    Anchoring d_mid at 512 before DENSITY left only 0.50 D of headroom, so
    those shadows clipped to code 0 and were then lifted into a flat grey
    plateau. The pre-AE mid-12-bit anchor (2048) keeps them above 0; the
    DENSITY shift then preserves their relative separation.
    """
    dpc = 1 / 1024
    # Whole frame ~1.0 D below d_mid (underexposed), plus a shadow column
    # ramping 0.8…1.2 D below d_mid so the mean stays dark enough that the
    # post-DENSITY / 12TO10 window still has room below 474.
    mid = np.broadcast_to(D_MID - 1.0, (8, 8, 3)).copy()
    depths = np.linspace(0.8, 1.2, 8)
    shadows = D_MID - depths[:, None]
    mid[:, 0, :] = shadows
    d = InstrumentDensity(mid, base_removed=True)

    pre = ae.density_to_codes(d, D_MID, dpc, clip=False)
    assert pre.min() > 0
    np.testing.assert_allclose(pre[:, 0, :].min(), 2048 - 1.2 * 1024, atol=0.5)

    out, st = ae.auto_exposure_density(d, D_MID, c=0.0, density_per_code=dpc)
    assert st["pre_clip_low_frac"] == 0.0 and st["pre_clip_high_frac"] == 0.0
    assert st["pre_ae_anchor"] == 2048
    assert st["post_12to10_low_frac"] == 0.0

    # uniform density shift: the 0.4 D shadow ramp is preserved, not flattened
    in_level = shadows.mean(axis=1)
    out_level = np.asarray(out)[:, 0, :].mean(axis=1)
    np.testing.assert_allclose(np.diff(out_level), np.diff(in_level), atol=1e-12)
    assert np.ptp(out_level) == pytest.approx(0.4, abs=1e-12)
    # and it is not a single plateau (the old 512-anchor bug)
    assert len(np.unique(np.round(out_level, 10))) == 8

    post = ae.density_to_codes(out, D_MID, dpc, anchor=ae.AE_PIVOT, clip=False)
    post_sh = post[:, 0, :].mean(axis=1)
    assert post_sh.min() > 0 and post_sh.max() < 1023
    assert np.ptp(post_sh) == pytest.approx(0.4 * 1024, abs=1e-6)

    # the old 512-anchor encoding would have clipped this ramp to 0
    old_pre = ae.density_to_codes(d, D_MID, dpc, anchor=ae.AE_PIVOT, clip=False)
    assert old_pre[:, 0, :].max() < 0


# ---------------------------------------------------------------- schema / pipeline / GUI wiring

@pytest.mark.unit
def test_schema_defaults_off():
    fr = FrontierParams()
    assert fr.auto_exposure is False
    assert fr.ae_correction == 0.0
    assert ae.DEFAULT_AUTO_EXPOSURE is False and ae.DEFAULT_AE_CORRECTION == 0.0
    names = {f.name for f in fields(FrontierParams)}
    assert {"auto_exposure", "ae_correction"} <= names


@pytest.mark.unit
def test_params_clone_keeps_ae_fields():
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    p.scanner.frontier.auto_exposure = True
    p.scanner.frontier.ae_correction = 12.0
    c = clone_runtime_params(p)
    assert c.scanner.frontier.auto_exposure is True and c.scanner.frontier.ae_correction == 12.0
    c.scanner.frontier.auto_exposure = False
    assert p.scanner.frontier.auto_exposure is True


@pytest.mark.integration
def test_soft_update_wires_auto_exposure():
    pipe = SimulationPipeline(_p())
    assert pipe.scanner.frontier.auto_exposure is False
    pipe.soft_update(frontier_auto_exposure=True, frontier_ae_correction=12)
    assert pipe.scanner.frontier.auto_exposure is True
    assert pipe.scanner.frontier.ae_correction == 12.0
    pipe.soft_update(frontier_auto_exposure=False)
    assert pipe.scanner.frontier.auto_exposure is False
    assert pipe.scanner.frontier.ae_correction == 12.0  # untouched when not passed


@pytest.mark.unit
def test_gui_manifest_exposes_auto_exposure_fields():
    from spektrafilm_gui.param_manifest import FRONTIER_MANIFEST
    specs = {s.path: s for s in FRONTIER_MANIFEST.fields}
    ae_spec = specs["scanner.frontier.auto_exposure"]
    c_spec = specs["scanner.frontier.ae_correction"]
    assert "[ESTIMATE]" in ae_spec.tooltip and "[CODE]" in ae_spec.tooltip
    assert (c_spec.min, c_spec.max) == (-100, 100)
    # defaults the GUI would show come straight from the schema
    assert getattr(FrontierParams(), "auto_exposure") is False


# ---------------------------------------------------------------- full pipeline

@pytest.mark.integration
def test_off_by_default_is_identity_and_never_touches_the_stage(monkeypatch):
    base = simulate(_scene(), _p(), digest_params_first=False)

    def boom(*a, **k):
        raise AssertionError("DENSITY stage ran while auto_exposure is off")

    monkeypatch.setattr(ae, "auto_exposure_density", boom)
    monkeypatch.setattr(ae, "clamp_12to10_log_exposure", boom)
    explicit = simulate(_scene(), _p(auto_exposure=False, ae_correction=0.0), digest_params_first=False)
    np.testing.assert_array_equal(base, explicit)
    # ae_correction is ignored while the stage is off
    ignored = simulate(_scene(), _p(auto_exposure=False, ae_correction=50.0), digest_params_first=False)
    np.testing.assert_array_equal(base, ignored)


@pytest.mark.integration
def test_on_changes_image_and_keeps_range():
    off = simulate(_scene(), _p(), digest_params_first=False)
    on = simulate(_scene(), _p(auto_exposure=True), digest_params_first=False)
    assert on.min() >= 0 and on.max() <= 1
    assert np.max(np.abs(on - off)) > 1e-3


@pytest.mark.integration
def test_on_reduces_exposure_dependence():
    """Mean-centering: a 3-stop under/over-exposed scene lands closer to the normal one."""
    def lum(img):
        return float(np.mean(img @ np.array([0.3125, 0.375, 0.3125])))

    scale = {"dark": 2.0 ** -3, "norm": 1.0, "bright": 2.0 ** 2}
    off = {k: lum(simulate(_scene(s), _p(), digest_params_first=False)) for k, s in scale.items()}
    on = {k: lum(simulate(_scene(s), _p(auto_exposure=True), digest_params_first=False)) for k, s in scale.items()}
    assert on["bright"] - on["dark"] < 0.5 * (off["bright"] - off["dark"])
    assert on["dark"] > off["dark"]  # dark frames are lifted
    assert on["bright"] < off["bright"]  # bright frames are lowered


@pytest.mark.integration
def test_ae_correction_clamps_in_the_pipeline():
    a = simulate(_scene(), _p(auto_exposure=True, ae_correction=100.0), digest_params_first=False)
    b = simulate(_scene(), _p(auto_exposure=True, ae_correction=900.0), digest_params_first=False)
    np.testing.assert_array_equal(a, b)
    # positive C lowers the 12-bit target mean -> darker rendering
    c0 = simulate(_scene(), _p(auto_exposure=True, ae_correction=0.0), digest_params_first=False)
    assert a.mean() < c0.mean()


@pytest.mark.integration
def test_stage_order_density_before_dcmy_before_contrast_before_12to10_before_look(monkeypatch):
    import spektrafilm.model.frontier_look as fl
    import spektrafilm.model.frontier_render as fr_mod

    calls = []

    def spy(mod, name, tag):
        orig = getattr(mod, name)

        def wrapper(*a, **k):
            calls.append(tag)
            return orig(*a, **k)

        monkeypatch.setattr(mod, name, wrapper)

    spy(ae, "auto_exposure_density", "DENSITY")
    spy(fv, "apply_dcmy_keys", "DCMY")
    spy(fr_mod, "apply_gradation", "CONTRAST")
    spy(fr_mod, "apply_user_offsets", "OFFSETS")
    spy(ae, "clamp_12to10_log_exposure", "12TO10")
    spy(fl, "apply_preference_look", "LOOK")  # HYPER_TONE -> MONOTONE -> STDTONE -> CHROMA -> COLOR3D
    simulate(_scene(), _p(auto_exposure=True, dcmy_keys=(4.0, 0.0, 0.0), chroma=1.0), digest_params_first=False)
    assert calls == ["DENSITY", "DCMY", "CONTRAST", "OFFSETS", "12TO10", "LOOK"]


@pytest.mark.integration
def test_density_runs_before_log_domain_hyper_tone(monkeypatch):
    import spektrafilm.model.frontier_local_tone as lt

    calls = []
    orig_ht, orig_ae = lt.hyper_tone, ae.auto_exposure_density
    monkeypatch.setattr(lt, "hyper_tone", lambda *a, **k: (calls.append("HYPER_TONE"), orig_ht(*a, **k))[1])
    monkeypatch.setattr(ae, "auto_exposure_density", lambda *a, **k: (calls.append("DENSITY"), orig_ae(*a, **k))[1])
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    p.debug.deactivate_spatial_effects = False
    p.scanner.frontier.auto_exposure = True
    p.scanner.frontier.hyper_tone = 0.5
    img = np.clip(np.random.default_rng(1).uniform(0.02, 0.6, (24, 24, 3)), 0, 1)
    simulate(img, digest_params(p), digest_params_first=False)
    assert calls == ["DENSITY", "HYPER_TONE"]


@pytest.mark.integration
def test_auto_exposure_does_not_touch_community_spd_led_presets():
    from spektrafilm.model.scanner_profiles import load_capture_profile
    before = load_capture_profile("frontier_sp500_community_spd")
    simulate(_scene(), _p(auto_exposure=True), digest_params_first=False)
    after = load_capture_profile("frontier_sp500_community_spd")
    assert before == after
