"""Frontier Tier 2: auto CONTRAST k (NegaRefParam +0x208A); opt-in, off by default."""
from dataclasses import fields

import numpy as np
import pytest

from spektrafilm.model import frontier_auto_setup as fas
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.params_schema import FrontierParams
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate

from .conftest import make_fast_test_params
from .frontier_tier2_synth import synth_contrast_table, synth_negaref_bytes, vm_file, write


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _scene(scale=1.0, flat=False):
    rng = np.random.default_rng(3)
    lo, hi = (0.15, 0.22) if flat else (0.02, 0.5)
    return rng.uniform(lo, hi, (6, 8, 3)) * scale


@pytest.fixture
def negaref_env(tmp_path, monkeypatch):
    path = write(tmp_path, "NegaRefParam.dat", synth_negaref_bytes())
    monkeypatch.setenv("SPEKTRAFILM_NEGAREFPARAM", path)
    return path


# ---------------------------------------------------------------- formula [CODE]

@pytest.mark.unit
def test_contrast_index_and_k_formula():
    t = synth_contrast_table()
    assert fas.contrast_index(1000, 700) == 150
    assert fas.contrast_index(700, 1000) == 0          # clamped
    assert fas.contrast_index(4000, 0) == 255
    assert fas.contrast_k_from_table(150, t) == 1333
    assert fas.contrast_k_from_table(250, t) == 1000
    # coverage weighting k = 1000 + cov (k_table - 1000) / 100
    assert fas.contrast_k_from_table(150, t, coverage=50) == 1000 + int(50 * 333 / 100)
    assert fas.contrast_k_from_table(150, t, coverage=0) == 1000
    assert fas.contrast_k_from_table(150, t, coverage=250) == 1333   # clamped to 100


@pytest.mark.unit
def test_auto_contrast_k_on_flat_and_contrasty_hub():
    t = synth_contrast_table()
    rng = np.random.default_rng(1)
    flat = 1000 + rng.integers(-60, 60, (60, 80, 3))          # span ~120 codes -> idx ~60
    st = fas.auto_contrast_k(flat, t)
    assert st["k"] == 1333 and st["idx"] < 153
    assert st["p97"] - st["p03"] == st["span_codes"] and st["idx"] == st["span_codes"] // 2
    wide = 1000 + rng.integers(-400, 400, (60, 80, 3))
    st2 = fas.auto_contrast_k(wide, t)
    assert st2["k"] == 1000 and st2["idx"] >= 204
    # DENSITY is a uniform shift: k does not depend on it
    assert fas.auto_contrast_k(flat + 300, t)["k"] == st["k"]


@pytest.mark.unit
def test_hub_mapping_and_helpers():
    fe = fas.film_end_codes([0.25, 0.68, 0.83])
    np.testing.assert_array_equal(fe, [128, 348, 425])
    np.testing.assert_array_equal(fas.film_end_codes(None), fas.DEFAULT_FILM_END)
    d = np.zeros((2, 2, 3))
    hub = fas.density_to_hub(d, None, fe)
    assert np.all(hub == 512 + 348)                     # 512 + fe_G + d*512
    hub2 = fas.density_to_hub(d + 0.5, [0.8, 0.9, 1.0], fe)
    np.testing.assert_array_equal(hub2[0, 0], 512 + 348 + np.rint((0.5 - np.array([0.8, 0.9, 1.0]) + 0.9) * 512))
    assert fas.analysis_image(np.zeros((900, 1300, 3))).shape[:2] == (128, 185)
    assert max(fas.analysis_image(np.zeros((40, 50, 3))).shape[:2]) == 50
    assert fas.crop_margins(np.zeros((100, 200, 3))).shape[:2] == (90, 180)
    np.testing.assert_array_equal(fas.luma_int(np.array([[[1, 1, 2]]])), [[1]])
    lv = fas.hist_levels(np.arange(100))
    assert (lv["p_lo"], lv["p_hi"], lv["lo"], lv["hi"]) == (2, 96, 0, 99)


@pytest.mark.unit
def test_negaref_loader(negaref_env):
    t = fas.load_contrast_table()
    assert t.shape == (256,) and t[0] == 1333 and t[255] == 1000
    tabs = fas.load_negaref_tables()
    assert tabs["ae_bin_weight"].shape == (1024,) and tabs["ae_spatial_weight"].shape == (100,)


# ---------------------------------------------------------------- schema / wiring

@pytest.mark.unit
def test_schema_defaults_off_and_manifest():
    fr = FrontierParams()
    assert fr.auto_contrast is False and fr.auto_contrast_coverage == 100.0
    assert fas.DEFAULT_AUTO_CONTRAST is False
    names = {f.name for f in fields(FrontierParams)}
    assert {"auto_contrast", "auto_contrast_coverage", "auto_wb", "auto_exposure_model"} <= names
    from spektrafilm_gui.param_manifest import FRONTIER_MANIFEST
    specs = {s.path: s for s in FRONTIER_MANIFEST.fields}
    assert "[CODE]" in specs["scanner.frontier.auto_contrast"].tooltip
    assert "[ESTIMATE]" in specs["scanner.frontier.auto_contrast_coverage"].tooltip


@pytest.mark.integration
def test_soft_update_wires_tier2_flags():
    pipe = SimulationPipeline(_p())
    pipe.soft_update(frontier_auto_contrast=True, frontier_auto_contrast_coverage=40,
                     frontier_auto_wb=True, frontier_auto_exposure_model=True)
    fr = pipe.scanner.frontier
    assert fr.auto_contrast and fr.auto_wb and fr.auto_exposure_model and fr.auto_contrast_coverage == 40.0
    pipe.soft_update(frontier_auto_contrast=False)
    assert fr.auto_contrast is False and fr.auto_wb is True


@pytest.mark.integration
def test_off_by_default_never_touches_contrast(monkeypatch):
    base = simulate(_scene(), _p(), digest_params_first=False)

    def boom(*a, **k):
        raise AssertionError("auto CONTRAST ran while off")

    monkeypatch.setattr(fas, "auto_contrast_k", boom)
    monkeypatch.setattr(fas, "load_contrast_table", boom)
    again = simulate(_scene(), _p(auto_contrast=False, auto_contrast_coverage=10.0), digest_params_first=False)
    np.testing.assert_array_equal(base, again)


@pytest.mark.integration
def test_auto_contrast_steepens_a_flat_frame(negaref_env):
    pipe = SimulationPipeline(_p(auto_exposure=True))
    off = pipe.process(_scene(flat=True))
    pipe.soft_update(frontier_auto_contrast=True)
    on = pipe.process(_scene(flat=True))
    st = pipe._frontier_stage.last_auto_contrast
    assert st["k"] == 1333 and {"p03", "p97", "idx", "k_table"} <= set(st)
    assert np.std(on) > np.std(off)
    pipe.soft_update(frontier_auto_contrast_coverage=0)
    zero = pipe.process(_scene(flat=True))
    assert pipe._frontier_stage.last_auto_contrast["k"] == 1000
    np.testing.assert_allclose(zero, off, atol=1e-12)


@pytest.mark.integration
def test_auto_contrast_missing_file_raises(tmp_path, monkeypatch):
    monkeypatch.setenv("SPEKTRAFILM_NEGAREFPARAM", str(tmp_path / "missing.dat"))
    from spektrafilm.model import frontier_vm
    monkeypatch.setattr(frontier_vm, "_data_dir", lambda: str(tmp_path))
    pipe = SimulationPipeline(_p(auto_contrast=True))
    with pytest.raises(FileNotFoundError):
        pipe.process(_scene())


# ---------------------------------------------------------------- real file (optional)

@pytest.mark.integration
def test_real_negaref_contrast_table():
    path = vm_file("SPEKTRAFILM_NEGAREFPARAM")
    if path is None:
        pytest.skip("SPEKTRAFILM_NEGAREFPARAM not set (Fujifilm file, not shipped)")
    t = fas.load_contrast_table(path)
    assert t.shape == (256,)
    assert np.all(t[:154] == 1333) and np.all(t[204:] == 1000)
    assert np.all(np.diff(t[153:205]) <= 0)
