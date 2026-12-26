"""Frontier VM data: SP500 input matrix + gains, key steps, FS3D_PD2Srgb LUT."""
import json

import numpy as np
import pytest

from spektrafilm.model import frontier_vm as fv
from spektrafilm.model.scanner_profiles import ALLOWED_LABELS
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate
from spektrafilm.runtime.topology import Tap

from .conftest import make_fast_test_params

UNIT_3163563 = [[1.092624, -0.002239, 0.018843],
                [-0.029642, 1.137953, -0.048383],
                [0.112119, -0.053149, 0.985528]]


def _p(method="frontier_sp500", **fr):
    p = make_fast_test_params()
    p.scanner.method = method
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _ramp():
    return np.ones((2, 12, 3)) * np.geomspace(0.01, 1.0, 12)[None, :, None]


def _colour_patches():
    return np.array([[[0.4, 0.1, 0.08], [0.08, 0.3, 0.1], [0.06, 0.1, 0.4], [0.184, 0.184, 0.184]]])


@pytest.mark.unit
def test_every_entry_has_provenance_and_source():
    d = fv.load_vm_data()
    entries = list(d["input_matrices"].values()) + [d["post_matrix_gains"]] + list(d["key_steps"].values()) \
        + [v for v in d["output_lut_fs3d_pd2srgb"].values() if isinstance(v, dict)]
    for e in entries:
        pr = e["provenance"]
        assert pr["label"] in ALLOWED_LABELS and pr["source"]
        if pr["label"] == "official":
            assert pr["locator"], e
    # user-supplied click scales stay estimate placeholders
    for k in ("density_click_D", "cmy_click_D"):
        assert d["key_steps"][k]["provenance"]["label"] == "estimate"
    # the 12-bit hub scale 1/512 D/code is [CODE] (FdiaSetup FUN_1004d9c8, ScanMain Abso = 512)
    dpc = d["key_steps"]["density_per_code_D"]
    assert dpc["provenance"]["label"] == "official" and dpc["value"] == 1 / 512
    assert "FUN_1004d9c8" in dpc["provenance"]["locator"]
    assert d["input_matrices"]["sp500_mean_3units"]["provenance"]["label"] == "estimate"
    # channel order is flagged as an assumption on every matrix
    for e in d["input_matrices"].values():
        assert "assumed R,G,B" in e["provenance"]["notes"]


@pytest.mark.unit
def test_matrix_and_gain_values_match_vm():
    im = fv.load_input_matrix("sp500_unit_3163563")
    np.testing.assert_allclose(im.matrix, UNIT_3163563, atol=5e-7)
    np.testing.assert_allclose(im.gains * 1024, [1135, 1078, 914], atol=1e-9)
    units = [fv.load_input_matrix(f"sp500_unit_{s}").matrix for s in ("3160040", "3163030", "3163563")]
    np.testing.assert_allclose(fv.load_input_matrix("sp500_mean_3units").matrix, np.mean(units, 0), atol=1e-6)
    assert fv.load_input_matrix("none") is None


@pytest.mark.unit
def test_auto_resolution_and_unknown():
    assert fv.resolve_input_matrix_id("auto", "frontier_sp500") == "sp500_unit_3163563"
    assert fv.resolve_input_matrix_id("auto", "frontier_sp3000") == "none"
    with pytest.raises(ValueError):
        fv.resolve_input_matrix_id("bogus", "frontier_sp500")


@pytest.mark.unit
def test_apply_input_matrix_keeps_base_flag():
    from spektrafilm.model.frontier_render import InstrumentDensity
    im = fv.load_input_matrix("sp500_unit_3163563")
    d = InstrumentDensity(np.array([[0.3, 0.5, 0.7]]), base_removed=True)
    out = fv.apply_input_matrix(d, im)
    assert out.base_removed
    np.testing.assert_allclose(out[0], im.gains * (im.matrix @ d[0]))
    assert fv.apply_input_matrix(d, None) is d


@pytest.mark.unit
def test_key_steps():
    ks = fv.key_steps()
    assert (ks.codes_per_density_click, ks.codes_per_cmy_click) == (15, 8)
    assert ks.density_click_d == pytest.approx(0.10)
    assert ks.density_per_code_d == 1 / 512  # [CODE], replaces the refuted 0.10/15 placeholder
    assert ks.cmy_click_d == pytest.approx(0.05)
    assert ks.codes_per_key_unit == pytest.approx(10000 / 4296)
    # one DCMY key unit = 10000/4296 codes ~ 0.00455 D at 1/512 D/code
    assert ks.codes_per_key_unit * ks.density_per_code_d == pytest.approx(0.004546, abs=1e-6)
    np.testing.assert_allclose(fv.dcmy_keys_to_code_offset(1, 0, -1), [-10000 / 4296, 0, 10000 / 4296])
    off, stops = fv.key_clicks_to_offsets(c=2, m=-1, y=0, d=3)
    np.testing.assert_allclose(off, (0.10, -0.05, 0.0))
    assert stops == pytest.approx(-1.0)  # D+3 = one stop denser (darker)


@pytest.mark.unit
def test_pd2srgb_lut_data():
    nodes, t = fv.pd2srgb_lut()
    assert t.shape == (33, 33, 33, 3) and nodes[0] == 0 and nodes[-1] == 1020
    neutral = np.round(t[np.arange(33), np.arange(33), np.arange(33), 0] * 255)
    np.testing.assert_array_equal(neutral[[0, 4, 8, 12, 16, 20, 24, 28, 32]],
                                  [0, 22, 49, 86, 121, 159, 199, 235, 255])
    np.testing.assert_allclose(np.round(t[32, 0, 0] * 255), [232, 31, 0])
    # nodes reproduce the table exactly
    np.testing.assert_allclose(fv._trilinear(nodes, t, np.array([nodes[5], nodes[9], nodes[30]])), t[5, 9, 30])


@pytest.mark.unit
def test_pd2srgb_keeps_neutrals_and_range():
    g = np.linspace(0, 1, 41)[:, None] * np.ones(3)
    out = fv.apply_pd2srgb(g)
    assert np.max(np.abs(out - g)) < 4e-3  # per-channel grey balance of the table
    x = np.random.default_rng(1).uniform(0, 1, (500, 3))
    y = fv.apply_pd2srgb(x)
    assert y.min() >= 0 and y.max() <= 1


@pytest.mark.integration
def test_matrix_changes_colour_not_grey_order():
    legacy = simulate(_colour_patches(), _p(input_matrix="none"), digest_params_first=False)
    fac = simulate(_colour_patches(), _p(), digest_params_first=False)
    assert np.max(np.abs(fac - legacy)) > 1e-3
    ramp = simulate(_ramp(), _p(), digest_params_first=False)
    assert np.all(np.diff(ramp[0].mean(axis=1)) > 0)
    assert np.ptp(fac[0, 3]) < 0.08  # mid grey stays near neutral (labeled chain: slightly warm, see FRONTIER_COLOR_SCIENCE.md 2.3)


@pytest.mark.integration
def test_gains_cancel_in_rendered_output(monkeypatch):
    """Placeholder chain: gradation re-normalises by the stock gamma in the same space, so gains drop out."""
    with_g = simulate(_colour_patches(), _p(print_chain="placeholder"), digest_params_first=False)
    orig = fv.load_input_matrix

    def no_gains(mid):
        im = orig(mid)
        return None if im is None else fv.InputMatrix(im.id, im.matrix, np.ones(3), im.provenance, im.gains_provenance)
    monkeypatch.setattr(fv, "load_input_matrix", no_gains)
    without = simulate(_colour_patches(), _p(print_chain="placeholder"), digest_params_first=False)
    np.testing.assert_allclose(with_g, without, atol=2e-6)


@pytest.mark.integration
def test_labeled_chain_keeps_input_gains(monkeypatch):
    """Labeled chain: STDTONE is a fixed curve on absolute codes, so INPUT_1DLUT_2 gains do not drop out."""
    with_g = simulate(_colour_patches(), _p(print_chain="labeled"), digest_params_first=False)
    orig = fv.load_input_matrix

    def no_gains(mid):
        im = orig(mid)
        return None if im is None else fv.InputMatrix(im.id, im.matrix, np.ones(3), im.provenance, im.gains_provenance)
    monkeypatch.setattr(fv, "load_input_matrix", no_gains)
    without = simulate(_colour_patches(), _p(print_chain="labeled"), digest_params_first=False)
    assert np.max(np.abs(with_g - without)) > 1e-3



@pytest.mark.integration
def test_sp3000_default_unchanged_and_selectable():
    a = simulate(_colour_patches(), _p("frontier_sp3000"), digest_params_first=False)
    b = simulate(_colour_patches(), _p("frontier_sp3000", input_matrix="none"), digest_params_first=False)
    np.testing.assert_allclose(a, b)
    c = simulate(_colour_patches(), _p("frontier_sp3000", input_matrix="sp500_mean_3units"), digest_params_first=False)
    assert np.max(np.abs(c - a)) > 1e-4


@pytest.mark.integration
def test_density_tap_is_matrixed_and_injectable():
    pipe = SimulationPipeline(_p())
    d = pipe.process(_ramp(), collect=Tap.INSTRUMENT_DENSITY)
    np.testing.assert_allclose(pipe.process(np.asarray(d), inject=Tap.INSTRUMENT_DENSITY), pipe.process(_ramp()))
    raw = SimulationPipeline(_p(input_matrix="none")).process(_ramp(), collect=Tap.INSTRUMENT_DENSITY)
    im = fv.load_input_matrix("sp500_unit_3163563")
    np.testing.assert_allclose(np.asarray(d), np.asarray(raw) @ im.combined.T, atol=1e-10)


@pytest.mark.integration
def test_output_lut_optional_stage():
    # placeholder chain: the optional output LUT stacked on the rendered sRGB
    off = simulate(_colour_patches(), _p(print_chain="placeholder"), digest_params_first=False)
    on = simulate(_colour_patches(), _p(print_chain="placeholder", output_lut="fs3d_pd2srgb"), digest_params_first=False)
    assert on.shape == off.shape and on.min() >= 0 and on.max() <= 1
    assert np.max(np.abs(on - off)) > 1e-3
    assert np.max(np.abs(on[0, 3] - off[0, 3])) < 5e-3  # grey patch nearly unchanged
    with pytest.raises(ValueError):
        SimulationPipeline(_p(print_chain="placeholder", output_lut="fs3d_pd2srgb", output_space="AdobeRGB"))


@pytest.mark.unit
def test_community_spd_preset_untouched():
    from spektrafilm.model.scanner_profiles import load_capture_profile
    from pathlib import Path
    import spektrafilm
    root = Path(spektrafilm.__file__).parent / "data" / "scanners" / "capture"
    for m in ("frontier_sp500", "frontier_sp3000"):
        raw = json.loads((root / f"{m}_community_spd.json").read_text())
        assert raw["id"] == f"{m}_community_spd"
        load_capture_profile(f"{m}_community_spd")
