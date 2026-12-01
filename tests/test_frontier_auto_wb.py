"""Frontier Tier 2: NegaAwbParam.dat auto colour balance -> GRAY_BALANCE; opt-in, off by default."""
import numpy as np
import pytest

from spektrafilm.model import frontier_auto_wb as awb
from spektrafilm.model.frontier_render import InstrumentDensity
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.params_schema import FrontierParams
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params
from .frontier_tier2_synth import synth_negaawb_bytes, vm_file, write


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _scene():
    rng = np.random.default_rng(3)
    return rng.uniform(0.02, 0.5, (6, 8, 3))


def _hub(seed=0, shape=(40, 60), cast=(0, 0, 0)):
    rng = np.random.default_rng(seed)
    base = 1000 + rng.integers(-150, 150, shape)[..., None]
    return np.clip(base + np.asarray(cast) + rng.integers(-8, 8, shape + (3,)), 0, 4095)


@pytest.fixture
def awb_env(tmp_path, monkeypatch):
    path = write(tmp_path, "NegaAwbParam.dat", synth_negaawb_bytes(u_const=-20.0, v_const=30.0))
    monkeypatch.setenv("SPEKTRAFILM_NEGAAWBPARAM", path)
    return path


# ---------------------------------------------------------------- parser / constants

@pytest.mark.unit
def test_parse_synthetic_file_layout():
    m = awb.parse_negaawb(synth_negaawb_bytes(u_extra=[(5, 0.25)]))
    assert (m.n_feat, m.n_hidden, m.n_proto, m.n_reg) == (25, 5, 6, 6)
    assert m.feat_idx.tolist()[:3] == [1, 2, 3] and m.feat_idx.tolist()[-2:] == [169, 170]
    assert m.hidden.shape == (5, 25) and m.centres.shape == (6, 5)
    assert m.u_idx[0] == (0, 5) and m.u_w[0] == (-20.0, 0.25) and m.v_idx[3] == (0,)
    with pytest.raises(ValueError):
        awb.parse_negaawb(b"\0" * 100)


@pytest.mark.unit
def test_constants_match_spec():
    assert awb.NEGAAWB_SIZE == 6944 and awb.POOL_SIZE == 200
    assert (awb.W1_SPAN, awb.W2_KNEE, awb.W2_END) == (230.4, 588.8, 1228.8)
    assert (awb.W2_A, awb.W2_B) == (1.92, -0.0015625)
    assert awb.CFS_LIMIT == 39999 and awb.W3_LIMIT == 200
    assert awb.DEFAULT_AUTO_WB is False and FrontierParams().auto_wb is False


@pytest.mark.unit
def test_sround_half_away():
    assert awb.sround(2.5) == 3 and awb.sround(-2.5) == -3
    assert awb.sround(2.49) == 2 and awb.sround(-0.4) == 0


# ---------------------------------------------------------------- confidence W1..W4 [CODE]

@pytest.mark.unit
def test_confidence_breakpoints():
    fe = (100, 100, 100)                      # d = 100
    w = awb.confidence(10, 10, 100 + 115.2, 100 + 115.2, fe)
    assert w["W1"] == pytest.approx(0.5)      # (m - d)/230.4
    assert awb.confidence(10, 10, 400, 400, fe)["W1"] == 1.0
    assert awb.confidence(10, 10, 50, 50, fe)["W1"] == 0.0
    assert awb.confidence(10, 10, 600, 600, fe)["W2"] == 1.0            # m - d = 500 < 588.8
    assert awb.confidence(10, 10, 1000, 1000, fe)["W2"] == pytest.approx(1.92 - 0.0015625 * 900)
    assert awb.confidence(10, 10, 1400, 1400, fe)["W2"] == 0.0          # m - d > 1228.8
    assert awb.confidence(250, 10, 600, 600, fe)["W3"] == 0.0
    assert awb.confidence(-30, -30, 600, 600, fe)["W4"] == 1.0          # r = 30
    r = np.hypot(0.866025404 * -80, -80 + 40)
    assert awb.confidence(-80, -80, 600, 600, fe)["W4"] == pytest.approx(2 - 0.02 * r)
    assert awb.confidence(-150, -150, 600, 600, fe)["W4"] == 0.0
    assert awb.confidence(-150, 20, 600, 600, fe)["W4"] == 1.0          # only u<0 and v<0
    # film-end R == 0 -> NegaRef defaults (130, 350, 423)
    assert awb.confidence(0, 0, 300, 300, (0, 0, 0))["d"] == pytest.approx((130 + 350 + 423) / 3)
    # m uses (R + 2G)/3
    assert awb.confidence(0, 0, 400, 100, fe)["m"] == pytest.approx(200.0)


# ---------------------------------------------------------------- pool pieces [CODE]

@pytest.mark.unit
def test_hue_sextants_cover_six_directions_and_skip_grey():
    seen = set()
    for ang in np.arange(0, 360, 60) + 30:
        a = np.deg2rad(ang)
        r = int(1000 + 100 * np.cos(a))
        g = int(1000 + 100 * np.cos(a - 2 * np.pi / 3))
        b = int(1000 + 100 * np.cos(a + 2 * np.pi / 3))
        x = ((r - g) * awb.HUE_X) >> 10
        seen.add(awb._sextant(x * 100, (b - (((r + g) * 512) >> 10)) * 100, (x * awb.HUE_T) >> 10))
    assert seen == set(range(6))
    out = awb._hue_stats(np.array([5, 7]), np.array([5, 6]), np.array([5, 9]),
                         np.array([5, 7]), np.array([5, 6]), np.array([5, 9]))
    assert out[:6].sum() == pytest.approx(0.5)  # the grey pixel is counted in N but not binned


@pytest.mark.unit
def test_cfs_mask_excludes_high_chroma_only():
    img = _hub()
    # strongly coloured patch, smaller than the 1 % tails so the levels stay put
    img[5:8, 5:8] = (1400, 900, 900)
    excl, hi, lo = awb.cfs_mask(img)
    assert excl[5:8, 5:8].all()
    assert excl.mean() < 0.1
    assert np.all(hi > lo)


@pytest.mark.unit
def test_feature_pool_on_neutral_image():
    img = _hub()
    img[...] = img[..., 1:2]                    # exact neutral
    pool, info = awb.feature_pool(img)
    assert pool[0] == 1.0 and pool[84] == pytest.approx(1.0)   # bias / kept fraction
    assert pool[1] == pytest.approx(0) and pool[2] == pytest.approx(0)
    assert pool[3] == pytest.approx(1 / 3) and pool[4] == pytest.approx(1 / 3)
    assert pool[14] == pytest.approx(1.0) and pool[17] == pytest.approx(1.0)
    assert pool[103] == pytest.approx(np.count_nonzero(np.ones((39, 60))) * 2 * 2 / (4 * 2400), rel=0.05)
    assert pool[62:68].sum() == 0               # grey pixels are not binned
    assert pool[82] == pytest.approx(1.0) and pool[83] == pytest.approx(1.0)
    assert pool[171] > 0 and info["cfs_excluded_frac"] == 0.0


@pytest.mark.unit
def test_feature_pool_sees_a_cast():
    pool0, _ = awb.feature_pool(_hub(cast=(0, 0, 0)))
    pool1, _ = awb.feature_pool(_hub(cast=(40, 0, -30)))
    assert pool1[1] == pytest.approx(pool0[1] - 40, abs=1)   # mean(G - R)
    assert pool1[2] == pytest.approx(pool0[2] + 30, abs=1)   # mean(G - B)
    assert pool1[3] > pool0[3] and pool1[4] < pool0[4]


# ---------------------------------------------------------------- model + stage

@pytest.mark.unit
def test_model_output_and_gray_balance():
    m = awb.parse_negaawb(synth_negaawb_bytes(u_const=-20.0, v_const=30.0))
    pool, _ = awb.feature_pool(_hub())
    ev = awb.evaluate_model(pool, m)
    assert ev["u"] == -20 and ev["v"] == 30 and 0 <= ev["proto"] < 6
    d = InstrumentDensity(np.zeros((2, 2, 3)), base_removed=True)
    out = awb.apply_gray_balance(d, (-20, 0, 30))
    assert isinstance(out, InstrumentDensity) and out.base_removed
    np.testing.assert_allclose(out[0, 0], [-20 / 512, 0, 30 / 512])


@pytest.mark.unit
def test_auto_wb_codes_scales_by_confidence():
    m = awb.parse_negaawb(synth_negaawb_bytes(u_const=-20.0, v_const=30.0))
    rng = np.random.default_rng(0)
    d = 0.6 + rng.normal(0, 0.15, (50, 70, 3))
    r = awb.auto_wb_codes(d, None, (0.2, 0.6, 0.8), m)
    assert r["dG"] == 0
    assert r["dR"] == awb.sround(-20 * r["W"]) and r["dB"] == awb.sround(30 * r["W"])
    assert r["W"] == pytest.approx(r["W1"] * r["W2"] * r["W3"] * r["W4"])
    thin = awb.auto_wb_codes(d * 0.0 + 0.05, None, (0.2, 0.6, 0.8), m)   # 0.05 D above base -> W1 small
    assert abs(thin["dR"]) < abs(r["dR"]) or r["dR"] == 0


@pytest.mark.integration
def test_off_by_default_never_runs(monkeypatch):
    base = simulate(_scene(), _p(), digest_params_first=False)

    def boom(*a, **k):
        raise AssertionError("auto WB ran while off")

    monkeypatch.setattr(awb, "auto_wb_codes", boom)
    again = simulate(_scene(), _p(auto_wb=False), digest_params_first=False)
    np.testing.assert_array_equal(base, again)


@pytest.mark.integration
def test_pipeline_applies_gray_balance(awb_env):
    pipe = SimulationPipeline(_p())
    off = pipe.process(_scene())
    assert pipe._frontier_stage.last_auto_wb is None
    pipe.soft_update(frontier_auto_wb=True)
    on = pipe.process(_scene())
    st = pipe._frontier_stage.last_auto_wb
    assert {"dR", "dB", "proto", "W1", "W2", "W3", "W4"} <= set(st) and st["dG"] == 0
    if st["dR"] or st["dB"]:
        assert not np.allclose(on, off)
        # dR < 0 lowers R density -> darker red in the print; dB > 0 -> bluer
        if st["dR"] < 0 and st["dB"] > 0:
            assert np.mean(on[..., 2] - on[..., 0]) > np.mean(off[..., 2] - off[..., 0])


# ---------------------------------------------------------------- real file (optional)

@pytest.mark.integration
def test_real_negaawb_file_parses_and_gives_sane_balance():
    path = vm_file("SPEKTRAFILM_NEGAAWBPARAM")
    if path is None:
        pytest.skip("SPEKTRAFILM_NEGAAWBPARAM not set (Fujifilm file, not shipped)")
    m = awb.load_negaawb(path)
    assert (m.n_feat, m.n_hidden, m.n_proto, m.n_reg) == (25, 5, 6, 6)
    assert [len(x) for x in m.u_idx] == [23, 34, 23, 28, 28, 20]
    assert [len(x) for x in m.v_idx] == [21, 25, 26, 19, 15, 31]
    assert all(ix[0] == 0 for ix in m.u_idx + m.v_idx)          # bias slot
    assert m.feat_mean[0] == pytest.approx(-14.65833198)         # [DATA] f1 mean
    rng = np.random.default_rng(5)
    d = 0.55 + rng.normal(0, 0.18, (120, 180, 1)) + rng.normal(0, 0.01, (120, 180, 3))
    r = awb.auto_wb_codes(d, None, (0.25, 0.68, 0.83), m)
    assert abs(r["dR"]) < 200 and abs(r["dB"]) < 200 and r["z_absmax"] < 10
