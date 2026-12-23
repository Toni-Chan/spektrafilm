"""Labeled Frontier print chain: NegaInput -> FdiaSetup -> DCMY -> RANGE_ADJ -> 12TO10
-> 21 STDTONE -> 22 CHROMA -> 23 COLOR3D -> 25 FS3D_PD2Srgb."""
import hashlib
from pathlib import Path

import numpy as np
import pytest

from spektrafilm.model import frontier_look as fl
from spektrafilm.model import frontier_print_chain as pc
from spektrafilm.model import frontier_vm as fv
from spektrafilm.runtime.params_builder import digest_params
from spektrafilm.runtime.pipeline import SimulationPipeline
from spektrafilm.runtime.process import simulate
from spektrafilm.runtime.topology import Tap

from .conftest import make_fast_test_params

COLORDATA = Path("/workspace/frontier-vm/extract/data/ColorData.dat")
COLORDATA_AVAILABLE = COLORDATA.is_file() and COLORDATA.stat().st_size == fl.COLORDATA_SIZE
needs_colordata = pytest.mark.skipif(not COLORDATA_AVAILABLE, reason="ColorData.dat not present on this machine")

# FRONTIER_COLOR_SCIENCE.md section 2.3: (v, v, v) -> STDTONE -> COLOR3D -> OUTPUT_3DLUT, 10-bit / 8-bit codes
DOC_23 = {
    256: ((70, 85, 35), (12, 37, 6), (3.3, 4.1, 1.2)),
    320: ((154, 169, 93), (72, 123, 68), (13.2, 18.0, 12.4)),
    384: ((243, 259, 199), (155, 184, 159), (26.3, 30.6, 27.7)),
    448: ((338, 377, 338), (308, 360, 329), (62.8, 74.1, 69.6)),
    512: ((496, 523, 505), (528, 557, 522), (125.5, 129.9, 123.6)),
    576: ((672, 661, 665), (729, 714, 703), (185.7, 179.7, 175.0)),
    640: ((801, 767, 778), (848, 811, 820), (222.5, 211.1, 210.3)),
    704: ((874, 843, 862), (920, 894, 913), (240.0, 233.8, 233.5)),
    768: ((918, 901, 915), (965, 952, 967), (247.7, 245.3, 245.1)),
    832: ((950, 936, 940), (991, 982, 989), (251.8, 250.6, 249.5)),
}


def _p(**fr):
    p = make_fast_test_params()
    p.scanner.method = "frontier_sp500"
    for k, v in fr.items():
        setattr(p.scanner.frontier, k, v)
    return digest_params(p)


def _patches():
    return np.array([[[0.4, 0.1, 0.08], [0.08, 0.3, 0.1], [0.06, 0.1, 0.4], [0.184, 0.184, 0.184]]])


def _ramp():
    return np.ones((2, 12, 3)) * np.geomspace(0.01, 1.0, 12)[None, :, None]


def _neutral(v):
    return np.full((1, 1, 3), float(v))


# ---------------------------------------------------------------- defaults / API

@pytest.mark.unit
def test_defaults():
    fr = make_fast_test_params().scanner.frontier
    assert fr.print_chain == "labeled"
    assert fr.print_tables == "auto"
    assert fr.print_output_lut == "fs3d"
    assert fr.print_stdtone_strength == 1.0


@pytest.mark.integration
def test_unknown_choices_rejected():
    with pytest.raises(ValueError, match="print_chain"):
        SimulationPipeline(_p(print_chain="v4"))
    with pytest.raises(ValueError, match="print_tables"):
        SimulationPipeline(_p(print_tables="fitted"))
    with pytest.raises(ValueError, match="print_output_lut"):
        SimulationPipeline(_p(print_output_lut="off"))


@pytest.mark.integration
def test_placeholder_only_options_rejected_in_labeled_chain():
    for kw in ({"stdtone": True}, {"color3d": True}, {"output_lut": "fs3d_pd2srgb"}, {"look_domain": "cmy"}):
        with pytest.raises(ValueError, match="placeholder print chain"):
            SimulationPipeline(_p(**kw))


@pytest.mark.integration
def test_labeled_chain_requires_srgb():
    with pytest.raises(ValueError, match="sRGB"):
        SimulationPipeline(_p(output_space="AdobeRGB"))
    SimulationPipeline(_p(output_space="AdobeRGB", print_chain="placeholder"))


@pytest.mark.integration
def test_placeholder_chain_is_legacy_rendering():
    a = simulate(_patches(), _p(print_chain="placeholder"), digest_params_first=False)
    b = simulate(_patches(), _p(print_chain="placeholder", stdtone=False, output_lut="off"), digest_params_first=False)
    np.testing.assert_array_equal(a, b)
    labeled = simulate(_patches(), _p(), digest_params_first=False)
    assert np.max(np.abs(labeled - a)) > 1e-2


# ---------------------------------------------------------------- stage order

@pytest.mark.integration
def test_labeled_stage_order(monkeypatch):
    import spektrafilm.model.frontier_auto_exposure as ae
    import spektrafilm.model.frontier_render as fr_mod
    import spektrafilm.runtime.stages.frontier_scanning as fs

    calls = []

    def spy(mod, name, tag):
        orig = getattr(mod, name)

        def wrapper(*a, **k):
            calls.append(tag)
            return orig(*a, **k)
        monkeypatch.setattr(mod, name, wrapper)

    spy(fv, "apply_input_matrix", "NegaInput")
    spy(fv, "apply_dcmy_keys", "DCMY")
    spy(fr_mod, "apply_gradation", "CONTRAST")
    spy(ae, "apply_range_adj", "RANGE_ADJ")
    spy(ae, "apply_12to10", "12TO10")
    spy(pc, "apply_stdtone_stage", "21_STDTONE")
    spy(fl, "apply_chroma", "22_CHROMA")
    spy(pc, "apply_color3d_stage", "23_COLOR3D")
    spy(pc, "apply_output_stage", "25_FS3D")
    spy(fr_mod, "tone_map", "placeholder_tonemap")
    simulate(_patches(), _p(dcmy_keys=(4.0, 0.0, 0.0), chroma=2.0), digest_params_first=False)
    order = [c for c in calls if c != "NegaInput"]
    assert "placeholder_tonemap" not in calls
    idx = [order.index(s) for s in ("DCMY", "CONTRAST", "RANGE_ADJ", "12TO10", "21_STDTONE",
                                    "22_CHROMA", "23_COLOR3D", "25_FS3D")]
    assert idx == sorted(idx), order
    assert "NegaInput" in calls


@pytest.mark.integration
def test_stage_trace_records_labeled_order():
    pipe = SimulationPipeline(_p(dcmy_keys=(4.0, 0.0, 0.0)))
    pipe.process(_patches())
    assert pipe._frontier_stage.stage_trace == [
        "NegaInput", "DCMY", "CONTRAST", "RANGE_ADJ", "12TO10",
        "21_STDTONE", "22_CHROMA", "23_COLOR3D", "25_FS3D_PD2Srgb"]


@pytest.mark.integration
def test_rendered_tap_is_10bit_dippa_codes():
    pipe = SimulationPipeline(_p())
    codes = pipe.process(_ramp(), collect=Tap.FRONTIER_RENDERED)
    assert codes.min() >= 0 and codes.max() <= 1023
    # brighter scene -> denser negative -> higher code (increasing print lightness)
    assert np.all(np.diff(codes[0].mean(axis=1)) > 0)


# ---------------------------------------------------------------- section 2.3 neutral ramp

def _cascade(source, v):
    x = _neutral(v)
    st = pc.apply_stdtone_stage(x, source, 1.0)[0, 0]
    c3 = pc.apply_color3d_stage(st[None, None], source)[0, 0]
    out = pc.apply_output_stage(c3[None, None], "fs3d")[0, 0] * 255
    return st, c3, out


@needs_colordata
@pytest.mark.unit
def test_neutral_ramp_official_tables_match_doc_2_3(monkeypatch):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    assert pc.resolve_tables("auto") == "official"
    for v, (st_doc, c3_doc, out_doc) in DOC_23.items():
        st, c3, out = _cascade("official", v)
        np.testing.assert_allclose(st, st_doc, atol=0.6, err_msg=f"STDTONE v={v}")
        np.testing.assert_allclose(c3, c3_doc, atol=1.1, err_msg=f"COLOR3D v={v}")
        np.testing.assert_allclose(out, out_doc, atol=0.06, err_msg=f"FS3D v={v}")


@pytest.mark.unit
def test_neutral_ramp_analytic_fallback_close_to_doc_2_3():
    errs_st, errs_out, signs = [], [], []
    for v, (st_doc, c3_doc, out_doc) in DOC_23.items():
        st, c3, out = _cascade("analytic", v)
        errs_st.append(np.abs(st - np.array(st_doc)).max())
        errs_out.append(np.abs(out - np.array(out_doc)).max())
        if v in (320, 384, 448):
            signs.append(out[0] - out[1] < 0 and out[2] - out[1] < 0)  # olive shadows
        if v in (576, 640, 704):
            signs.append(out[0] - out[1] > 0)  # warm / rosy highlights
    assert max(errs_st) < 30, errs_st
    assert max(errs_out) < 8, errs_out
    assert all(signs)


@pytest.mark.unit
def test_analytic_poly_neutral_axis_is_pinned():
    for neut, ch in ((pc.COLOR3D_NEUT, pc.COLOR3D_CHROMA), (pc.FS3D_NEUT, pc.FS3D_CHROMA)):
        ends = pc.eval_color_poly31(neut, ch, np.array([[0.0, 0.0, 0.0], [1.0, 1.0, 1.0]]))
        np.testing.assert_allclose(ends, [[0, 0, 0], [1, 1, 1]], atol=1e-12)
        g = np.linspace(0, 1, 1001)
        n = pc.eval_color_poly31(neut, ch, np.stack([g, g, g], -1))
        assert np.all(np.diff(n, axis=0) >= -1e-9)


@pytest.mark.unit
def test_table_source_selection(monkeypatch, tmp_path):
    monkeypatch.setenv(fl.COLORDATA_ENV, str(tmp_path / "missing.dat"))
    monkeypatch.setattr(fl, "_data_dir", lambda: tmp_path)
    assert pc.resolve_tables("auto") == "analytic"
    assert pc.resolve_tables("analytic") == "analytic"
    with pytest.raises(fl.ColorDataNotFoundError):
        pc.resolve_tables("official")
    if COLORDATA_AVAILABLE:
        monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
        assert pc.resolve_tables("auto") == "official"


@needs_colordata
@pytest.mark.integration
def test_pipeline_uses_official_tables_when_colordata_set(monkeypatch):
    ana = simulate(_patches(), _p(print_tables="analytic"), digest_params_first=False)
    monkeypatch.setenv(fl.COLORDATA_ENV, str(COLORDATA))
    off = simulate(_patches(), _p(), digest_params_first=False)
    forced = simulate(_patches(), _p(print_tables="official"), digest_params_first=False)
    np.testing.assert_array_equal(off, forced)
    assert np.max(np.abs(off - ana)) > 1e-3


@pytest.mark.integration
def test_pipeline_analytic_matches_manual_cascade():
    pipe = SimulationPipeline(_p(print_tables="analytic"))
    codes = pipe.process(_patches(), collect=Tap.FRONTIER_RENDERED)
    out = pipe.process(_patches())
    manual = pc.apply_print_chain(codes, source="analytic")
    np.testing.assert_allclose(out, manual, atol=1e-12)


# ---------------------------------------------------------------- chroma, DCMY

@pytest.mark.integration
def test_chroma_is_pure_linear_matrix():
    base = simulate(_patches(), _p(print_tables="analytic"), digest_params_first=False)
    vivid = simulate(_patches(), _p(print_tables="analytic", chroma=3.0), digest_params_first=False)
    assert np.max(np.abs(vivid - base)) > 1e-3
    # s = -9 is exact monochrome in EZ2PD: neutral output axis
    mono = simulate(_patches(), _p(print_tables="analytic", chroma=-9.0), digest_params_first=False)
    assert mono.min() >= 0 and mono.max() <= 1
    x = np.array([[200.0, 500.0, 800.0]])
    m = fl.apply_chroma(x, -9.0)
    np.testing.assert_allclose(m, [[500.0] * 3])
    # pure matrix: out - mean = (1 + 0.06 s) (in - mean), no vibrance damping
    o = fl.apply_chroma(x, 3.0)
    np.testing.assert_allclose(o - o.mean(), (1 + 0.18) * (x - x.mean()))


@pytest.mark.integration
def test_dcmy_key_scaling_unchanged():
    ks = fv.key_steps()
    assert ks.codes_per_cmy_click == 8 and ks.codes_per_density_click == 15
    np.testing.assert_allclose(fv.dcmy_keys_to_code_offset(8, 0, 0), [-8 * 10000 / 4296, 0, 0])
    a = simulate(_patches(), _p(), digest_params_first=False)
    c = simulate(_patches(), _p(dcmy_keys=(8.0, 0.0, 0.0)), digest_params_first=False)
    assert c[0, 0, 0] < a[0, 0, 0]


# ---------------------------------------------------------------- community_spd untouched

SP500_SPD_SHA256 = "ad45b5589fe0addf9ba805cebe2283503dfe1b61a4125557052e5b9d6d9b73c7"
SP3000_SPD_SHA256 = "e98f39249e6b886a184bc6e37bc2033cee0077aad3aa66c41e793848ab718722"


@pytest.mark.unit
def test_community_spd_presets_unchanged():
    import spektrafilm
    root = Path(spektrafilm.__file__).parent / "data" / "scanners" / "capture"
    assert hashlib.sha256((root / "frontier_sp500_community_spd.json").read_bytes()).hexdigest() == SP500_SPD_SHA256
    assert hashlib.sha256((root / "frontier_sp3000_community_spd.json").read_bytes()).hexdigest() == SP3000_SPD_SHA256
