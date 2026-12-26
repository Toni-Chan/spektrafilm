"""Optional Frontier STDTONE, COLOR3D, CHROMA and DCMY-code stages."""
from pathlib import Path

import numpy as np
import pytest

from spektrafilm.model import frontier_look as fl
from spektrafilm.model import frontier_vm as fv
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params

COLORDATA = Path("/workspace/frontier-vm/extract/data/ColorData.dat")
COLORDATA_AVAILABLE = COLORDATA.is_file() and COLORDATA.stat().st_size == fl.COLORDATA_SIZE


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    # The optional stacked look stages (stdtone / color3d / output_lut / look_domain /
    # stdtone_strength) belong to the placeholder chain; the labeled chain is the default.
    p.scanner.frontier.print_chain = "placeholder"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _colour_patches():
    return np.array([[[0.4, 0.1, 0.08], [0.08, 0.3, 0.1], [0.06, 0.1, 0.4], [0.184, 0.184, 0.184]]])


def _ramp():
    return np.ones((2, 12, 3)) * np.geomspace(0.01, 1.0, 12)[None, :, None]


# ---------------------------------------------------------------- CHROMA (no ColorData)

@pytest.mark.unit
def test_chroma_identity_and_range():
    x = np.array([[10.0, 40.0, 70.0], [100.0, 100.0, 100.0]])
    np.testing.assert_array_equal(fl.apply_chroma(x, 0), x)
    with pytest.raises(ValueError):
        fl.apply_chroma(x, 10)
    with pytest.raises(ValueError):
        fl.apply_chroma(x, -9.1)


@pytest.mark.unit
def test_chroma_formula_and_minus_nine():
    x = np.array([10.0, 40.0, 70.0])
    mean = 40.0
    # [CODE] FUN_10007fe4: out = mean + (1 + 0.06 s)(in - mean)
    np.testing.assert_allclose(fl.apply_chroma(x, 5), mean + (1 + 0.06 * 5) * (x - mean))
    np.testing.assert_allclose(fl.apply_chroma(x, -2), mean + (1 + 0.06 * -2) * (x - mean))
    # s = -9 is special-cased to full desaturation (all 1/3), not 1 + 0.06*(-9) = 0.46
    out = fl.apply_chroma(x, -9)
    np.testing.assert_allclose(out, [mean, mean, mean])
    # greys are unchanged at any s
    g = np.array([200.0, 200.0, 200.0])
    np.testing.assert_allclose(fl.apply_chroma(g, 7), g)


@pytest.mark.unit
def test_chroma_matches_matrix_form():
    """Equivalent [CODE] matrix: diagonal 1+0.04s, off-diagonal -0.02s."""
    rng = np.random.default_rng(0)
    x = rng.uniform(0, 1023, (20, 3))
    s = 3.0
    d, off = 1 + 0.04 * s, -0.02 * s
    m = np.full((3, 3), off)
    np.fill_diagonal(m, d)
    np.testing.assert_allclose(fl.apply_chroma(x, s), x @ m.T, atol=1e-12)


# ---------------------------------------------------------------- DCMY

@pytest.mark.unit
def test_dcmy_scale_and_sign():
    # [CODE] 10000/4296, sign negated for negatives
    np.testing.assert_allclose(fv.dcmy_keys_to_code_offset(1, 0, 0, negative=True),
                               [-10000 / 4296, 0, 0])
    np.testing.assert_allclose(fv.dcmy_keys_to_code_offset(0, 2, -4, negative=True),
                               [0, -2 * 10000 / 4296, 4 * 10000 / 4296])
    np.testing.assert_allclose(fv.dcmy_keys_to_code_offset(1, 0, 0, negative=False),
                               [10000 / 4296, 0, 0])
    assert fv.key_steps().codes_per_key_unit == pytest.approx(10000 / 4296)


@pytest.mark.unit
def test_key_clicks_to_dcmy_keys_is_estimate():
    # [ESTIMATE] 8 key units per C/M/Y click (official step width, unconfirmed as tag units)
    assert fv.key_clicks_to_dcmy_keys(c=2, m=-1, y=0.5) == (16.0, -8.0, 4.0)


@pytest.mark.unit
def test_apply_dcmy_keys_noop_and_offset():
    from spektrafilm.model.frontier_render import InstrumentDensity
    d = InstrumentDensity(np.array([[0.5, 0.4, 0.3]]), base_removed=True)
    out = fv.apply_dcmy_keys(d, (0.0, 0.0, 0.0))
    assert out is d or np.array_equal(out, d)
    # hub = negative density (higher code = brighter print); a0 is added as density
    # a0_R = -1 * 10000/4296 codes; d' = d + a0 * (1/512 D/code)
    ks = fv.key_steps()
    got = fv.apply_dcmy_keys(d, (1.0, 0.0, 0.0), negative=True)
    assert got.base_removed
    expected = 0.5 + (-10000 / 4296) * ks.density_per_code_d
    assert ks.density_per_code_d == 1 / 512
    np.testing.assert_allclose(expected, 0.5 - 0.0045461, atol=1e-6)
    np.testing.assert_allclose(got[0, 0], expected)
    np.testing.assert_allclose(got[0, 1], 0.4)


# ---------------------------------------------------------------- PD mapping shared with the output LUT

@pytest.mark.unit
def test_pd_mapping_matches_existing_apply_pd2srgb():
    rng = np.random.default_rng(2)
    x = rng.uniform(0, 1, (40, 3))
    np.testing.assert_allclose(fv.apply_fs3d_pd2srgb(fv.srgb_encoded_to_pd(x)), fv.apply_pd2srgb(x))
    # identity look through the neutral axis almost preserves the image
    pd = fv.srgb_encoded_to_pd(x)
    back = fv.pd_to_srgb_encoded_neutral(pd)
    np.testing.assert_allclose(back, x, atol=4e-3)


# ---------------------------------------------------------------- ColorData tables

@pytest.mark.unit
def test_colordata_missing_raises(tmp_path, monkeypatch):
    monkeypatch.delenv(fl.COLORDATA_ENV, raising=False)
    monkeypatch.setattr(fl, "_data_dir", lambda: tmp_path)
    with pytest.raises(fl.ColorDataNotFoundError):
        fl.resolve_colordata_path()


@pytest.mark.unit
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_stdtone_set_a_sample_points():
    t = fl.load_stdtone_a(COLORDATA)
    assert t.shape == (3, 1024)
    # sampled every 128 codes, last is 1023; values from the VM file at 0x404
    idx = [0, 128, 256, 384, 512, 640, 768, 896]
    np.testing.assert_array_equal(t[0, idx], [31, 22, 70, 243, 496, 801, 918, 962])
    np.testing.assert_array_equal(t[1, idx], [32, 32, 85, 259, 523, 767, 901, 953])
    np.testing.assert_array_equal(t[2, idx], [31, 31, 35, 199, 505, 778, 915, 953])
    np.testing.assert_array_equal(t[:, 1023], [964, 959, 959])
    # integer codes hit the table exactly
    pd = np.array([[512.0, 512.0, 512.0]])
    np.testing.assert_allclose(fl.apply_stdtone(pd, t), [[496, 523, 505]])


@pytest.mark.unit
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_color3d_set_a_nodes_and_primaries():
    nodes, table = fl.load_color3d_a(COLORDATA)
    assert table.shape == (32, 32, 32, 3)
    np.testing.assert_array_equal(nodes[:6], [0, 32, 64, 96, 128, 160])
    np.testing.assert_array_equal(nodes[-3:], [928, 960, 991])
    np.testing.assert_array_equal(table[31, 0, 0], [886, 27, 0])
    np.testing.assert_array_equal(table[0, 31, 0], [55, 1016, 119])
    np.testing.assert_array_equal(table[0, 0, 31], [168, 0, 1015])
    # node centres reproduce the table
    np.testing.assert_allclose(fl.apply_color3d(np.array([nodes[5], nodes[9], nodes[20]]), nodes, table),
                               table[5, 9, 20])


# ---------------------------------------------------------------- pipeline: default off, optional on

@pytest.mark.integration
def test_new_stages_default_off_unchanged():
    a = simulate(_colour_patches(), _p(), digest_params_first=False)
    b = simulate(_colour_patches(), _p(stdtone=False, color3d=False, chroma=0.0, dcmy_keys=(0.0, 0.0, 0.0)),
                 digest_params_first=False)
    np.testing.assert_array_equal(a, b)


@pytest.mark.integration
def test_dcmy_keys_change_colour_before_contrast():
    off = simulate(_colour_patches(), _p(), digest_params_first=False)
    on = simulate(_colour_patches(), _p(dcmy_keys=(20.0, 0.0, 0.0)), digest_params_first=False)
    assert np.max(np.abs(on - off)) > 1e-3
    # positive C key, negatives: a0_R < 0 → lower R density ([ESTIMATE] polarity) → less red
    assert on[0, 0, 0] < off[0, 0, 0]


@pytest.mark.integration
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_look_stages_change_image_and_keep_range(monkeypatch):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    off = simulate(_colour_patches(), _p(), digest_params_first=False)
    tone = simulate(_colour_patches(), _p(stdtone=True), digest_params_first=False)
    look = simulate(_colour_patches(), _p(stdtone=True, color3d=True), digest_params_first=False)
    chroma = simulate(_colour_patches(), _p(chroma=4), digest_params_first=False)
    assert tone.min() >= 0 and tone.max() <= 1
    assert look.min() >= 0 and look.max() <= 1
    assert np.max(np.abs(tone - off)) > 1e-3
    assert np.max(np.abs(look - tone)) > 1e-3
    assert np.max(np.abs(chroma - off)) > 1e-3
    # chroma should increase the spread of the red patch's channels
    def sat(img):
        return np.ptp(img[0, 0])
    assert sat(chroma) > sat(off)
    # combining look with the output LUT still works
    lut = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb"),
                   digest_params_first=False)
    assert lut.min() >= 0 and lut.max() <= 1
    assert np.max(np.abs(lut - look)) > 1e-4


@pytest.mark.integration
def test_look_requires_srgb():
    with pytest.raises(ValueError, match="sRGB"):
        SimulationPipeline(_p(chroma=1, output_space="AdobeRGB"))


@pytest.mark.integration
def test_ramp_stays_monotonic_with_dcmy_zero():
    ramp = simulate(_ramp(), _p(dcmy_keys=(0.0, 0.0, 0.0)), digest_params_first=False)
    assert np.all(np.diff(ramp[0].mean(axis=1)) > 0)


# ---------------------------------------------------------------- look_domain / stdtone_strength

@pytest.mark.unit
def test_stdtone_strength_blend_and_range():
    t = np.vstack([np.arange(1024), np.arange(1024)[::-1], np.full(1024, 512)])
    pd = np.array([[100.0, 100.0, 100.0], [800.0, 800.0, 800.0]])
    # strength 1 is the official/table values; 0 is identity; 0.5 is the midpoint
    np.testing.assert_allclose(fl.apply_stdtone(pd, t, strength=1.0), [[100, 923, 512], [800, 223, 512]])
    np.testing.assert_allclose(fl.apply_stdtone(pd, t, strength=0.0), pd)
    mid = fl.apply_stdtone(pd, t, strength=0.5)
    np.testing.assert_allclose(mid, 0.5 * pd + 0.5 * fl.apply_stdtone(pd, t, strength=1.0))
    with pytest.raises(ValueError):
        fl.apply_stdtone(pd, t, strength=-0.1)
    with pytest.raises(ValueError):
        fl.apply_stdtone(pd, t, strength=1.1)


@pytest.mark.unit
def test_look_domain_identity_and_cmy_invert_matches_manual():
    rng = np.random.default_rng(3)
    pd = rng.uniform(0, 1023, (16, 3))
    # no stages: both domains are a no-op (cmy inverts twice)
    np.testing.assert_allclose(fl.apply_preference_look(pd, look_domain="rgb"), pd)
    np.testing.assert_allclose(fl.apply_preference_look(pd, look_domain="cmy"), pd)
    with pytest.raises(ValueError, match="look_domain"):
        fl.apply_preference_look(pd, look_domain="yuv")
    # chroma is polarity-symmetric (equal-weight mean), so rgb and cmy agree
    np.testing.assert_allclose(
        fl.apply_preference_look(pd, chroma=3, look_domain="rgb"),
        fl.apply_preference_look(pd, chroma=3, look_domain="cmy"),
    )


@pytest.mark.unit
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_cmy_domain_is_invert_apply_invert(monkeypatch):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    rng = np.random.default_rng(4)
    pd = rng.uniform(40, 980, (12, 3))
    # [ESTIMATE] H5: 1023 − look(1023 − x) in the official (rgb, strength 1) polarity
    got = fl.apply_preference_look(pd, stdtone=True, color3d=True, look_domain="cmy",
                                   stdtone_strength=1.0)
    inv = 1023.0 - pd
    ref = 1023.0 - fl.apply_preference_look(inv, stdtone=True, color3d=True, look_domain="rgb",
                                            stdtone_strength=1.0)
    np.testing.assert_allclose(got, ref, atol=1e-9)
    # and it actually differs from the rgb polarity on a chromatic input
    rgb = fl.apply_preference_look(pd, stdtone=True, color3d=True, look_domain="rgb",
                                   stdtone_strength=1.0)
    assert np.max(np.abs(got - rgb)) > 1.0


@pytest.mark.integration
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_look_domain_and_strength_change_pipeline_output(monkeypatch):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    # "old" path: rgb domain, full official STDTONE
    old = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb",
                                         look_domain="rgb", stdtone_strength=1.0),
                   digest_params_first=False)
    cmy_full = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb",
                                              look_domain="cmy", stdtone_strength=1.0),
                        digest_params_first=False)
    cmy_soft = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb",
                                              look_domain="cmy", stdtone_strength=0.75),
                        digest_params_first=False)
    # default look_domain/strength when stages are enabled (rgb, 0.75)
    defaulted = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb"),
                         digest_params_first=False)
    rgb_soft = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb",
                                              look_domain="rgb", stdtone_strength=0.75),
                        digest_params_first=False)
    assert old.min() >= 0 and old.max() <= 1
    assert np.max(np.abs(cmy_full - old)) > 1e-3
    assert np.max(np.abs(cmy_soft - cmy_full)) > 1e-3
    np.testing.assert_allclose(defaulted, rgb_soft, atol=1e-12)
    assert np.max(np.abs(defaulted - cmy_soft)) > 1e-3
    # strength 0 is STDTONE off (COLOR3D still runs)
    no_tone = simulate(_colour_patches(), _p(stdtone=False, color3d=True, output_lut="fs3d_pd2srgb",
                                             look_domain="cmy"),
                       digest_params_first=False)
    zero = simulate(_colour_patches(), _p(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb",
                                          look_domain="cmy", stdtone_strength=0.0),
                    digest_params_first=False)
    np.testing.assert_allclose(zero, no_tone, atol=2e-6)

