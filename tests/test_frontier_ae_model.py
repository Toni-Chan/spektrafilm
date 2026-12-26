"""Frontier Tier 2: 52-feature NegaAeParam.dat auto-exposure model -> DENSITY C; opt-in."""
import numpy as np
import pytest

from spektrafilm.model import frontier_ae_model as aem
from spektrafilm.model import frontier_auto_exposure as ae
from spektrafilm.model import frontier_auto_setup as fas
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.params_schema import FrontierParams
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params
from .frontier_tier2_synth import synth_negaae_bytes, synth_negaref_bytes, vm_file, write


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _scene():
    rng = np.random.default_rng(3)
    return rng.uniform(0.02, 0.5, (6, 8, 3))


def _hub(seed=0, shape=(60, 80)):
    rng = np.random.default_rng(seed)
    y = 1000 + rng.integers(-250, 250, shape)
    return np.clip(y[..., None] + rng.integers(-10, 10, shape + (3,)), 0, 4095)


@pytest.fixture
def ae_env(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEKTRAFILM_NEGAAEPARAM", write(tmp_path, "NegaAeParam.dat", synth_negaae_bytes()))
    monkeypatch.setenv("SPEKTRAFILM_NEGAREFPARAM", write(tmp_path, "NegaRefParam.dat", synth_negaref_bytes()))


# ---------------------------------------------------------------- parser / constants

@pytest.mark.unit
def test_constants_and_defaults():
    assert aem.NEGAAE_SIZE == 34872 and aem.N_FEATURES == 52 and aem.BANK_STRIDE == 0x3F68
    assert aem.BANK_BASES == (0x08, 0x3F70) and aem.CLIP_BASE == 0x7ED8
    assert (aem.RES_A, aem.RES_B) == (0.092928825, -5.913805567)
    assert aem.GROW_R == (80, 40) and aem.GROW_VALUE_SPLIT == 1500
    assert aem.DEFAULT_AUTO_EXPOSURE_MODEL is False and FrontierParams().auto_exposure_model is False


@pytest.mark.unit
def test_parse_synthetic_file():
    m = aem.parse_negaae(synth_negaae_bytes())
    assert m.version == "V01R00074"
    b0, b1 = m.banks
    assert (b0.n_proto, b0.n_hidden, b1.n_proto, b1.n_hidden) == (5, 6, 3, 4)
    assert b0.hidden.shape == (52, 6) and b1.centres.shape == (3, 4) and b0.out_w.shape == (5, 52)
    assert np.all(m.clip_flags[:, :52] == 1) and np.all(m.clip_bounds[:, :52] == 4.0)
    with pytest.raises(ValueError):
        aem.parse_negaae(b"\0" * 10)


# ---------------------------------------------------------------- evaluation [CODE]

@pytest.mark.unit
def test_two_nearest_blend_clamp_and_winsorise():
    w0 = np.zeros((5, 52))
    w0[:, 3] = [0.1, 0.2, 0.3, 0.4, 0.5]           # out_p = bias_p + w_p * f3
    cen = np.zeros((5, 6))
    cen[1] = 0.001                                  # prototype 0 nearest (h = 0), then 1
    cen[2:] = 5.0
    m = aem.parse_negaae(synth_negaae_bytes(bias0=(1.0, 2.0, 3.0, 4.0, 5.0), w0=w0, centres0=cen))
    f = np.zeros(52)
    f[3] = 100.0
    r = aem.evaluate_bank(f, m, 0)
    assert r["top2"] == [0, 1]
    assert r["blend"] == pytest.approx((2 * (1 + 10) + (2 + 20)) / 3)
    assert r["C"] == float(np.rint(r["blend"]))
    f[3] = 1e6                                      # winsorised to mean + 4 * scale = 400
    r2 = aem.evaluate_bank(f, m, 0)
    assert r2["n_winsorised"] == 1 and r2["z_absmax"] == pytest.approx(1e4)  # z from unclipped x
    assert r2["blend"] == pytest.approx((2 * (1 + 40) + (2 + 80)) / 3)
    w0[:, 3] = 10.0
    m3 = aem.parse_negaae(synth_negaae_bytes(w0=w0, centres0=cen))
    assert aem.evaluate_bank(f, m3, 0)["C"] == 100.0       # clamp


@pytest.mark.unit
def test_bank1_residual_and_bank0_thin_correction():
    assert aem.bank1_residual(0.0, 300, 300, 300) == 0         # f44 > 256 -> off
    assert aem.bank1_residual(0.0, 300, 200, 400) == 0         # f3 > 380 -> off
    t = min(max(0.092928825 * 100 - 5.913805567, -20), 10)    # 3.379...
    assert aem.bank1_residual(0.0, 100, 200, 300) == int(np.trunc(t))
    assert aem.bank1_residual(-50.0, 300, 200, 300) == 30      # capped
    assert aem.bank1_residual(20.0, 0, 200, 300) == -5         # r < -4 -> -5
    assert aem.bank0_thin_correction(1100, 900, 200, 112) == -5    # t = 200 < 257
    assert aem.bank0_thin_correction(1260, 900, 200, 112) == int(np.rint(-10 * (-(36000 - 46000) / 204) / 100 * 0.5))
    assert aem.bank0_thin_correction(1500, 900, 200, 112) == 0     # t >= 460
    assert aem.bank0_thin_correction(1100, 900, 300, 112) == 0     # not thin
    assert aem.bank0_thin_correction(1100, 900, 200, 0) == 0       # no film end


# ---------------------------------------------------------------- feature extractor

@pytest.mark.unit
def test_helpers():
    np.testing.assert_array_equal(aem.max_weighted_luma(np.array([[[10, 20, 30]]])), [[(10 + 60 + 180) // 10]])
    img = np.full((20, 20, 3), 1000)
    img[5:8, 5:8] = 1030
    seeds = np.zeros((20, 20), bool)
    seeds[6, 6] = True
    # patch edge step: RGB distance^2 = 3 * 30^2 = 2700
    g = aem.region_grow(img, seeds, np.ones((20, 20), bool), 60)     # 3600 >= 2700: crosses
    assert g.sum() == 400
    g2 = aem.region_grow(img, seeds, np.ones((20, 20), bool), 40)    # 1600 < 2700: stays in patch
    assert g2.sum() == 9
    allowed = np.ones((20, 20), bool)
    allowed[:, 10:] = False
    assert aem.region_grow(img, seeds, allowed, 60)[:, 10:].sum() == 0
    m = aem.face_mask_from_boxes((10, 20), [(0.25, 0.2, 0.5, 0.6)])
    assert m.sum() == 5 * 4


@pytest.mark.unit
def test_subject_mean_uniform_and_fallback():
    tabs = {"ae_bin_weight": np.minimum(np.arange(1024) + 1, 160), "ae_spatial_weight": np.full(100, 100)}
    img = np.full((30, 40, 3), 900)
    img[..., 0] += np.arange(40)[None, :]
    Y = fas.luma_int(img)
    s = aem.subject_mean(img, Y, np.ones(Y.shape, bool), int(Y.mean()), [900, 900, 900], [939, 901, 901],
                         tabs["ae_bin_weight"], tabs["ae_spatial_weight"])
    assert Y.min() <= s <= Y.max()
    # zero-span channel -> f34 fallback [CODE]
    assert aem.subject_mean(img, Y, np.ones(Y.shape, bool), 123, [900] * 3, [900] * 3,
                            tabs["ae_bin_weight"], tabs["ae_spatial_weight"]) == 123


@pytest.mark.unit
def test_extract_features_definitions():
    tabs = {"ae_bin_weight": np.minimum(np.arange(1024) + 1, 160), "ae_spatial_weight": np.full(100, 100)}
    img = _hub()
    f, aux = aem.extract_features(img, 300.0, tabs)
    assert f.shape == (52,) and f[0] == 0
    assert f[3] == aux["hi"] - aux["lo"] and f[4] == aux["hi"] - aux["f34_luma_mean"]
    assert 0 <= f[5] <= 100 and f[42] == f[49] and f[48] == 2 and f[44] == 300.0
    assert all(0 <= f[i] <= 100 for i in list(range(6, 10)) + list(range(14, 22)) + list(range(24, 32)))
    assert f[38] == f[1] and f[46] == f[1] and f[41] == f[5]            # no-face fallbacks
    assert f[12] > 0
    face = np.zeros(img.shape[:2], bool)
    face[20:30, 30:40] = True
    ff, faux = aem.extract_features(img, 300.0, tabs, face)
    assert faux["face"] and ff[38] == faux["face_luma"] - faux["f34_luma_mean"]


@pytest.mark.unit
def test_auto_exposure_c_bank_selection(ae_env):
    rng = np.random.default_rng(2)
    d = 0.6 + rng.normal(0, 0.2, (80, 120, 3))
    r0 = aem.auto_exposure_c(d, None, (0.2, 0.6, 0.8))
    assert r0["bank"] == 0 and r0["C"] == r0["C_bank"] + r0["thin_correction"]
    assert r0["C_bank"] == 9.0                                  # synthetic bank-0 bias, zero weights
    r1 = aem.auto_exposure_c(d, None, (0.2, 0.6, 0.8), face_boxes=[(0.4, 0.3, 0.6, 0.6)])
    assert r1["bank"] == 1 and r1["C"] == r1["C_bank"] + r1["residual"]
    assert set(r0["key_features"]) >= {"f1", "f3", "f44"} and len(r0["top2"]) == 2
    thin = aem.auto_exposure_c(0.1 + rng.normal(0, 0.05, (80, 120, 3)), None, (0.2, 0.6, 0.8))
    assert thin["thin_correction"] == -5 and thin["C"] == 4.0


# ---------------------------------------------------------------- pipeline

@pytest.mark.integration
def test_model_off_by_default_and_ignored_without_density(monkeypatch, ae_env):
    base = simulate(_scene(), _p(), digest_params_first=False)

    def boom(*a, **k):
        raise AssertionError("AE model ran while off")

    monkeypatch.setattr(aem, "auto_exposure_c", boom)
    for kw in ({"auto_exposure_model": False}, {"auto_exposure_model": True}):  # DENSITY off -> ignored
        np.testing.assert_array_equal(base, simulate(_scene(), _p(**kw), digest_params_first=False))
    manual = simulate(_scene(), _p(auto_exposure=True), digest_params_first=False)
    again = simulate(_scene(), _p(auto_exposure=True, auto_exposure_model=False), digest_params_first=False)
    np.testing.assert_array_equal(manual, again)


@pytest.mark.integration
def test_model_sets_density_c(ae_env):
    pipe = SimulationPipeline(_p(auto_exposure=True, ae_correction=-40.0))
    pipe.process(_scene())
    manual = dict(pipe._frontier_stage.last_auto_exposure)
    assert manual["c_source"] == "manual" and manual["c"] == -40.0
    pipe.soft_update(frontier_auto_exposure_model=True)
    pipe.process(_scene())
    st = pipe._frontier_stage.last_auto_exposure
    assert st["c_source"] == "model" and st["c"] == st["model"]["C"]
    assert st["density_code"] == pytest.approx(st["f34"] + 38 + ae.ae_correction_codes(st["model"]["C"]))
    assert st["model"]["bank"] == 0


# ---------------------------------------------------------------- real file (optional)

@pytest.mark.integration
def test_real_negaae_file():
    path = vm_file("SPEKTRAFILM_NEGAAEPARAM")
    ref = vm_file("SPEKTRAFILM_NEGAREFPARAM")
    if path is None or ref is None:
        pytest.skip("SPEKTRAFILM_NEGAAEPARAM / SPEKTRAFILM_NEGAREFPARAM not set (Fujifilm files, not shipped)")
    m = aem.load_negaae(path)
    assert m.version == "V01R00074"
    b0, b1 = m.banks
    assert (b0.n_proto, b0.n_hidden, b1.n_proto, b1.n_hidden) == (5, 6, 3, 4)
    assert b0.out_b == pytest.approx([9.34482705] * 5)                     # [DATA]
    assert b1.out_b == pytest.approx([-45.67548612, -54.01575444, -44.51395588])
    assert b0.mean[3] == pytest.approx(574.7841512) and b0.mean[42] == pytest.approx(b0.mean[49])
    # bank 0: all five prototypes share weights / bias -> one linear model [DATA]
    assert np.allclose(b0.out_w, b0.out_w[0]) and np.allclose(b0.out_b, b0.out_b[0])
    # output layer reads RAW features: at its own means C = bias + w . mean ~ -12.67 [DATA + CODE]
    at_mean = aem.evaluate_bank(b0.mean, m, 0)
    assert at_mean["blend"] == pytest.approx(b0.out_b[0] + b0.out_w[0] @ b0.mean)
    assert at_mean["blend"] == pytest.approx(-12.668, abs=1e-3) and at_mean["z_absmax"] == 0.0
    rng = np.random.default_rng(7)
    d = 0.6 + rng.normal(0, 0.2, (120, 180, 1)) + rng.normal(0, 0.01, (120, 180, 3))
    r = aem.auto_exposure_c(d, None, (0.25, 0.68, 0.83), m, fas.load_negaref_tables(ref))
    assert -100 <= r["C"] <= 100 and r["bank"] == 0
