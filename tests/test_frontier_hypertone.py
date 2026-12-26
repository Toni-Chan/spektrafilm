"""Frontier HYPER_TONE / Tone Adjust (manualHypertone) and RGB look-domain default."""
from pathlib import Path

import numpy as np
import pytest

from spektrafilm.model import frontier_hypertone as ht
from spektrafilm.model import frontier_look as fl
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params

NEGAREF_CANDIDATES = (
    Path("/workspace/frontier-vm/extract/StgLayer/Config/ImgSys/Profile/Setup/Scnrng/NegaRefParam.dat"),
    Path("/workspace/frontier-vm/extract/data/CnvServer1_Param/Setup/Scnrng/NegaRefParam.dat"),
)
NEGAREF = next((p for p in NEGAREF_CANDIDATES if p.is_file()), NEGAREF_CANDIDATES[0])
NEGAREF_AVAILABLE = NEGAREF.is_file() and NEGAREF.stat().st_size == ht.NEGAREF_SIZE

COLORDATA = Path("/workspace/frontier-vm/extract/data/ColorData.dat")
COLORDATA_AVAILABLE = COLORDATA.is_file() and COLORDATA.stat().st_size == fl.COLORDATA_SIZE

# Synthetic base with the official qualitative shape: +ve in shadows, ~0
# at mid, −ve in highlights. Enough to test T construction without the .dat.
SYNTH_BASE = np.concatenate([
    np.linspace(1152, 0, 512, endpoint=False),
    np.linspace(0, -512, 512),
]).astype(np.float64)


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _uniform(code, shape=(8, 8, 3)):
    return np.full(shape, float(code), dtype=np.float64)


# ---------------------------------------------------------------- loader / defaults


@pytest.mark.unit
def test_default_look_domain_is_rgb():
    assert fl.DEFAULT_LOOK_DOMAIN == "rgb"
    from spektrafilm.runtime.params_schema import FrontierParams
    assert FrontierParams().look_domain == "rgb"
    assert FrontierParams().tone_adjust == "standard"
    assert ht.DEFAULT_TONE_ADJUST == "standard"


@pytest.mark.unit
def test_seven_presets_match_convprmcond():
    expected = {
        "standard": (0, 0),
        "all_hard": (50, 50),
        "all_soft": (-50, -50),
        "highlight_hard": (50, 0),
        "highlight_soft": (-50, 0),
        "shadow_hard": (0, 50),
        "shadow_soft": (0, -50),
    }
    assert tuple(ht.TONE_ADJUST_PRESETS) == tuple(expected)
    for name, levels in expected.items():
        assert ht.tone_adjust_levels(name) == levels
    assert ht.tone_adjust_is_noop("standard")
    assert not ht.tone_adjust_is_noop("all_hard")
    with pytest.raises(ValueError, match="tone_adjust"):
        ht.tone_adjust_levels("extra_crispy")


@pytest.mark.unit
def test_negaref_missing_raises(tmp_path, monkeypatch):
    monkeypatch.delenv(ht.NEGAREF_ENV, raising=False)
    monkeypatch.setattr(ht, "_data_dir", lambda: tmp_path)
    with pytest.raises(ht.NegaRefParamNotFoundError):
        ht.resolve_negaref_path()
    # standard / zero table must not require the file
    pd = _uniform(512)
    np.testing.assert_array_equal(ht.apply_hypertone(pd, tone_adjust="standard"), pd)
    np.testing.assert_allclose(fl.apply_preference_look(pd), pd)


@pytest.mark.unit
def test_nonstandard_without_file_raises(tmp_path, monkeypatch):
    monkeypatch.delenv(ht.NEGAREF_ENV, raising=False)
    monkeypatch.setattr(ht, "_data_dir", lambda: tmp_path)
    with pytest.raises(ht.NegaRefParamNotFoundError):
        ht.apply_hypertone(_uniform(512), tone_adjust="all_hard")


# ---------------------------------------------------------------- T table: identity, monotone, bounds, polarity


@pytest.mark.unit
def test_standard_t_is_zero_without_base():
    t = ht.build_hypertone_t(highlight_level=0, shadow_level=0)
    np.testing.assert_array_equal(t, np.zeros(1024, dtype=np.int16))


@pytest.mark.unit
@pytest.mark.parametrize("preset", list(ht.TONE_ADJUST_PRESETS))
def test_preset_t_monotone_and_bounds(preset):
    h, s = ht.tone_adjust_levels(preset)
    t = ht.build_hypertone_t(SYNTH_BASE, highlight_level=h, shadow_level=s)
    assert t.dtype == np.int16
    assert t.shape == (1024,)
    assert int(t.min()) >= -1024 and int(t.max()) <= 1024
    f = np.arange(1024) + t.astype(np.float64) / 4.0
    # monotone outward from 512
    assert np.all(np.diff(f[:513][::-1]) <= 1e-9)  # decreasing or flat toward 0
    assert np.all(np.diff(f[512:]) >= -1e-9)  # increasing or flat toward 1023
    if preset == "standard":
        np.testing.assert_array_equal(t, 0)


@pytest.mark.unit
def test_t_polarity_hard_deepens_shadows_and_lifts_highlights():
    # [CODE] T = -base * k, k_hard = +1. Shadows (base > 0) get T < 0
    # (darker); highlights (base < 0) get T > 0 (brighter). Soft is the
    # opposite. This is increasing-lightness RGB polarity.
    t_hard = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    t_soft = ht.build_hypertone_t(SYNTH_BASE, -50, -50)
    assert t_hard[0] < 0
    assert t_hard[1023] > 0
    assert t_soft[0] > 0
    assert t_soft[1023] < 0
    # highlight-only must not move the shadow half (before monotone, and
    # synth base is already monotone-friendly at kH-only).
    t_hh = ht.build_hypertone_t(SYNTH_BASE, 50, 0)
    t_sh = ht.build_hypertone_t(SYNTH_BASE, 0, 50)
    assert t_hh[0] == 0
    assert t_hh[1023] > 0
    assert t_sh[0] < 0
    assert t_sh[1023] == 0


@pytest.mark.unit
def test_t_build_clamp_and_k_scale():
    # |base| * 1 at L=0 is 1152, clamped to 819 during the build step.
    t = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    assert t[0] == -819 or t[0] == -1024  # build clamp 819; monotone may not widen it
    assert abs(int(t[0])) <= 1024
    # half-level is half the unclamped value (base[256] = 576, *0.5 = 288)
    t_half = ht.build_hypertone_t(SYNTH_BASE, 25, 25)
    # k = 25/50 = 0.5; T[0] = round(-1152 * 0.5) = -576, inside ±819
    assert t_half[0] == -576


# ---------------------------------------------------------------- engine: identity, polarity, bounds, Lutw offset


@pytest.mark.unit
def test_apply_standard_is_identity():
    rng = np.random.default_rng(0)
    pd = rng.uniform(0, 1023, (6, 7, 3))
    out = ht.apply_hypertone(pd, tone_adjust="standard")
    np.testing.assert_array_equal(out, pd)
    np.testing.assert_allclose(
        fl.apply_preference_look(pd, tone_adjust="standard"), pd
    )


@pytest.mark.unit
def test_uniform_field_follows_t_at_l_minus_lutw0():
    # On a uniform field the IIR has DC gain 1, d = 0, and FUN_10059550
    # subtracts Lutw[0] = 12, so L' = L − 12. [CODE]
    table = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    for code in (40.0, 200.0, 512.0, 800.0, 1000.0):
        pd = _uniform(code)
        out = ht.apply_hypertone(pd, table, spatial=True)
        lp = np.clip(code - 12.0, 0.0, 1023.0)
        expected = np.clip(code + float(table[int(round(lp))]) / 4.0, 0.0, 1023.0)
        # interpolate path at the exact (possibly integer) L'
        np.testing.assert_allclose(out, expected, atol=1e-6)
        # all three channels receive the same offset
        assert np.allclose(out[..., 0], out[..., 1]) and np.allclose(out[..., 1], out[..., 2])


@pytest.mark.unit
def test_apply_polarity_and_bounds():
    table_hard = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    table_soft = ht.build_hypertone_t(SYNTH_BASE, -50, -50)
    dark = ht.apply_hypertone(_uniform(80), table_hard)
    bright = ht.apply_hypertone(_uniform(900), table_hard)
    assert dark.mean() < 80  # All Hard deepens shadows
    assert bright.mean() > 900  # All Hard lifts highlights
    dark_s = ht.apply_hypertone(_uniform(80), table_soft)
    bright_s = ht.apply_hypertone(_uniform(900), table_soft)
    assert dark_s.mean() > 80
    assert bright_s.mean() < 900
    # clipped input stays in range
    hi = ht.apply_hypertone(_uniform(1020), table_hard)
    lo = ht.apply_hypertone(_uniform(0), table_hard)
    assert hi.min() >= 0 and hi.max() <= 1023
    assert lo.min() >= 0 and lo.max() <= 1023


@pytest.mark.unit
def test_same_offset_on_chromatic_rgb():
    table = ht.build_hypertone_t(SYNTH_BASE, 50, 0)  # highlight hard
    rgb = np.full((4, 4, 3), 800.0)
    rgb[..., 0] = 900.0
    rgb[..., 2] = 700.0
    out = ht.apply_hypertone(rgb, table, spatial=False)
    delta = out - rgb
    np.testing.assert_allclose(delta[..., 0], delta[..., 1])
    np.testing.assert_allclose(delta[..., 1], delta[..., 2])


# ---------------------------------------------------------------- official NegaRef table (optional)


@pytest.mark.unit
@pytest.mark.skipif(not NEGAREF_AVAILABLE, reason="NegaRefParam.dat not present on this machine")
def test_official_base_shape_and_presets(monkeypatch):
    monkeypatch.setenv(ht.NEGAREF_ENV, str(NEGAREF))
    base = ht.load_hypertone_base(NEGAREF)
    assert base.shape == (1024,)
    assert base[0] == 1152
    assert abs(int(base[500])) <= 32  # ~0 around mid
    assert base[1023] < 0
    # official base is ~0 around mid-grey, so a 512 field barely moves;
    # shadows and highlights do. Standard stays identity everywhere.
    mid = _uniform(512, shape=(16, 16, 3))
    dark = _uniform(80, shape=(16, 16, 3))
    bright = _uniform(900, shape=(16, 16, 3))
    np.testing.assert_array_equal(ht.apply_hypertone(mid, tone_adjust="standard"), mid)
    np.testing.assert_array_equal(ht.apply_hypertone(dark, tone_adjust="standard"), dark)
    for preset in ht.TONE_ADJUST_PRESETS:
        if preset == "standard":
            continue
        for pd in (dark, mid, bright):
            out = ht.apply_hypertone(pd, tone_adjust=preset)
            assert out.min() >= 0 and out.max() <= 1023
            assert out.shape == pd.shape
        # All Hard / All Soft must move both ends (RGB polarity)
        if preset == "all_hard":
            assert ht.apply_hypertone(dark, tone_adjust=preset).mean() < 80
            assert ht.apply_hypertone(bright, tone_adjust=preset).mean() > 900
        if preset == "all_soft":
            assert ht.apply_hypertone(dark, tone_adjust=preset).mean() > 80
            assert ht.apply_hypertone(bright, tone_adjust=preset).mean() < 900


# ---------------------------------------------------------------- ordering: HYPER_TONE before STDTONE; cmy invert does not wrap it


@pytest.mark.unit
@pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")
def test_hypertone_runs_before_stdtone_and_outside_cmy_invert(monkeypatch):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    monkeypatch.setattr(ht, "load_hypertone_base", lambda path=None: SYNTH_BASE)
    rng = np.random.default_rng(1)
    pd = rng.uniform(80, 940, (8, 8, 3))

    official = fl.apply_preference_look(
        pd, stdtone=True, stdtone_strength=1.0, look_domain="rgb",
        tone_adjust="all_hard", hypertone_spatial=False,
    )
    table = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    composed = fl.apply_stdtone(
        ht.apply_hypertone(pd, table, spatial=False), strength=1.0,
    )
    np.testing.assert_allclose(official, composed, atol=1e-9)

    swapped = ht.apply_hypertone(fl.apply_stdtone(pd, strength=1.0), table, spatial=False)
    assert np.max(np.abs(official - swapped)) > 1.0

    # cmy invert wraps STDTONE only, not HYPER_TONE
    cmy = fl.apply_preference_look(
        pd, stdtone=True, stdtone_strength=1.0, look_domain="cmy",
        tone_adjust="all_hard", hypertone_spatial=False,
    )
    expected_cmy = 1023.0 - fl.apply_stdtone(
        1023.0 - ht.apply_hypertone(pd, table, spatial=False), strength=1.0,
    )
    np.testing.assert_allclose(cmy, expected_cmy, atol=1e-9)
    # inverting hypertone as well would disagree
    wrong = 1023.0 - fl.apply_stdtone(
        ht.apply_hypertone(1023.0 - pd, table, spatial=False), strength=1.0,
    )
    assert np.max(np.abs(cmy - wrong)) > 1.0


@pytest.mark.unit
def test_cmy_domain_does_not_invert_hypertone():
    table = ht.build_hypertone_t(SYNTH_BASE, 50, 50)
    pd = _uniform(200, shape=(4, 4, 3))

    def run(domain):
        # standard apply_preference_look has no table hook; inject by
        # applying hypertone first in RGB, then the (optional) cmy look block
        # with no other stages — which must equal hypertone(pd) in both domains.
        pre = ht.apply_hypertone(pd, table, spatial=False)
        return fl.apply_preference_look(pre, look_domain=domain, tone_adjust="standard")

    np.testing.assert_allclose(run("rgb"), run("cmy"))
    # and both equal the RGB hypertone output
    np.testing.assert_allclose(run("rgb"), ht.apply_hypertone(pd, table, spatial=False))


# ---------------------------------------------------------------- pipeline


@pytest.mark.integration
def test_tone_adjust_default_is_noop_in_pipeline():
    img = np.array([[[0.4, 0.1, 0.08], [0.184, 0.184, 0.184]]])
    a = simulate(img, _p(), digest_params_first=False)
    b = simulate(img, _p(tone_adjust="standard"), digest_params_first=False)
    np.testing.assert_array_equal(a, b)


@pytest.mark.integration
def test_tone_adjust_requires_srgb():
    with pytest.raises(ValueError, match="sRGB"):
        SimulationPipeline(_p(tone_adjust="all_hard", output_space="AdobeRGB"))


@pytest.mark.integration
@pytest.mark.skipif(not NEGAREF_AVAILABLE, reason="NegaRefParam.dat not present on this machine")
def test_tone_adjust_changes_pipeline_output(monkeypatch):
    monkeypatch.setenv(ht.NEGAREF_ENV, str(NEGAREF))
    img = np.array([[[0.4, 0.1, 0.08], [0.184, 0.184, 0.184], [0.8, 0.8, 0.75]]])
    off = simulate(img, _p(), digest_params_first=False)
    hard = simulate(img, _p(tone_adjust="all_hard"), digest_params_first=False)
    soft = simulate(img, _p(tone_adjust="all_soft"), digest_params_first=False)
    assert hard.min() >= 0 and hard.max() <= 1
    assert soft.min() >= 0 and soft.max() <= 1
    assert np.max(np.abs(hard - off)) > 1e-3
    assert np.max(np.abs(soft - off)) > 1e-3
    assert np.max(np.abs(hard - soft)) > 1e-3
