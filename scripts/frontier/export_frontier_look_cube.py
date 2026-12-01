#!/usr/bin/env python3
"""Export a combined Frontier-look 3D LUT (STDTONE set A + COLOR3D set A + FS3D_PD2Srgb).

The .cube and any sample renders are written under --out-dir (default
/workspace/frontier-vm/findings/). They are Fujifilm-derived and must not be
committed to the spektrafilm repository.

Input encodings
---------------
pd10 (default, defined):
    Cube RGB in [0, 1] maps linearly to Frontier 10-bit PD codes 0..1020,
    the same domain as the FS3D_PD2Srgb lattice.

cineon ([ESTIMATE] placeholder):
    Cube RGB in [0, 1] maps to Cineon 10-bit codes 0..1023. Printing density
    D = (code - 95) * 0.002 is then scaled linearly onto PD 0..1020 by
    PD = 1020 * D / ((1023-95)*0.002). This is not a calibrated Cineon→PD
    conversion.

Stage order HYPER_TONE → STDTONE → CHROMA → COLOR3D → FS3D_PD2Srgb is
[CODE] IceScriptCore @ 0x100363e8, with a residual [ESTIMATE] that
Execute() was not single-stepped. A 3D LUT cannot represent the spatial
IIR, so Tone Adjust is baked as the uniform-field curve (L' = L − 12).
Default look_domain is rgb (verified increasing-lightness polarity);
cmy is an optional [ESTIMATE] invert around the look tables only.
Sources: FdiaPreference.dll GetProfile @ 0x1000ba78, ColorData.dat 0x404 / 0xdc04;
FS3D_PD2Srgb official LUT. Requires ColorData.dat (SPEKTRAFILM_COLORDATA)
and, when tone_adjust is not standard, NegaRefParam.dat (SPEKTRAFILM_NEGAREFPARAM).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

DEFAULT_OUT = Path("/workspace/frontier-vm/findings")
PD10_MAX = 1020.0
CINEON_BLACK = 95.0
CINEON_MAX = 1023.0
CINEON_D_PER_CODE = 0.002  # standard Cineon printing-density scale


def _pd_from_unit(unit: np.ndarray, encoding: str) -> np.ndarray:
    if encoding == "pd10":
        return np.clip(unit, 0.0, 1.0) * PD10_MAX
    if encoding == "cineon":
        code = np.clip(unit, 0.0, 1.0) * CINEON_MAX
        density = np.clip(code - CINEON_BLACK, 0.0, None) * CINEON_D_PER_CODE
        d_white = (CINEON_MAX - CINEON_BLACK) * CINEON_D_PER_CODE
        return PD10_MAX * density / d_white
    raise ValueError(f"unknown encoding {encoding!r}")


def build_lut(size: int, encoding: str, chroma: float = 0.0,
              look_domain: str = "rgb", stdtone_strength: float = 0.75,
              tone_adjust: str = "standard") -> np.ndarray:
    from spektrafilm.model.frontier_look import apply_preference_look
    from spektrafilm.model.frontier_vm import apply_fs3d_pd2srgb

    u = np.linspace(0.0, 1.0, size)
    grid = np.stack(np.meshgrid(u, u, u, indexing="ij"), axis=-1)  # (S,S,S,3) r,g,b
    pd = _pd_from_unit(grid, encoding)
    # hypertone_spatial=False: bake the uniform-field T curve, not a
    # spatial IIR across LUT lattice neighbours.
    pd = apply_preference_look(pd, stdtone=True, chroma=chroma, color3d=True,
                               look_domain=look_domain, stdtone_strength=stdtone_strength,
                               tone_adjust=tone_adjust, hypertone_spatial=False)
    return apply_fs3d_pd2srgb(pd)


def write_cube(path: Path, table: np.ndarray, encoding: str, chroma: float,
               look_domain: str = "rgb", stdtone_strength: float = 0.75,
               tone_adjust: str = "standard") -> None:
    size = table.shape[0]
    if encoding == "pd10":
        enc_comment = (
            f"Input encoding: pd10 (defined). Domain [0,1] = 10-bit PD codes 0..{int(PD10_MAX)}, "
            "the FS3D_PD2Srgb input domain."
        )
    else:
        enc_comment = (
            "Input encoding: cineon ([ESTIMATE] placeholder). Domain [0,1] = Cineon 10-bit 0..1023; "
            f"D=(code-{int(CINEON_BLACK)})*{CINEON_D_PER_CODE}, PD = {int(PD10_MAX)} * D / Dmax."
        )
    lines = [
        "TITLE \"Frontier look (STDTONE set A + COLOR3D set A + FS3D_PD2Srgb)\"",
        "# Fujifilm-derived. Do not redistribute or commit this file to spektrafilm.",
        f"# {enc_comment}",
        "# Stages: STDTONE set A (ColorData.dat 0x404) -> CHROMA"
        + (f" s={chroma}" if chroma else " (off)")
        + " -> COLOR3D set A (0xdc04) -> FS3D_PD2Srgb.",
        f"# look_domain={look_domain} (rgb is the verified 10-bit polarity; "
        "[ESTIMATE] if cmy: invert 1023-x into STDTONE/CHROMA/COLOR3D only; "
        "HYPER_TONE and the output LUT stay RGB).",
        f"# stdtone_strength={stdtone_strength} ([ESTIMATE] blend toward identity).",
        f"# tone_adjust={tone_adjust} (uniform-field HYPER_TONE; spatial IIR not baked).",
        "# [CODE] FdiaPreference.dll CNegaPreference::GetProfile @ 0x1000ba78;",
        "#        FUN_10007fe4 (CHROMA); IceScriptCore @ 0x100363e8; FS3D_PD2Srgb official LUT.",
        "# Residual [ESTIMATE]: Execute() not single-stepped. RGB order is an assumption.",
        f"LUT_3D_SIZE {size}",
        "DOMAIN_MIN 0.0 0.0 0.0",
        "DOMAIN_MAX 1.0 1.0 1.0",
        "",
    ]
    # .cube 3D data is blue-fastest, then green, then red (B changes first).
    # Our table is indexed [r, g, b].
    for ir in range(size):
        for ig in range(size):
            for ib in range(size):
                r, g, b = table[ir, ig, ib]
                lines.append(f"{r:.8f} {g:.8f} {b:.8f}")
    path.write_text("\n".join(lines) + "\n")


def render_sample(out_dir: Path, colordata: Path | None) -> Path:
    """Side-by-side before/after of a synthetic chart through the Frontier pipeline."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from spektrafilm.model import frontier_look as fl
    from spektrafilm.runtime.params_builder import digest_params, init_params
    from spektrafilm.runtime.process import simulate

    if colordata is not None:
        import os
        os.environ[fl.COLORDATA_ENV] = str(colordata)

    # Scene-referred linear RGB: gray ramp + colour patches, 96 x 256.
    h, w = 96, 256
    img = np.ones((h, w, 3), dtype=np.float64) * 0.18
    # top third: gray ramp 0.01..1
    img[: h // 3] = np.geomspace(0.01, 1.0, w)[None, :, None]
    # middle: primary / secondary patches
    colours = [
        (0.4, 0.08, 0.06), (0.08, 0.35, 0.08), (0.06, 0.08, 0.4),
        (0.35, 0.35, 0.06), (0.35, 0.08, 0.35), (0.06, 0.3, 0.3),
        (0.184, 0.184, 0.184), (0.6, 0.6, 0.6),
    ]
    bw = w // len(colours)
    for i, c in enumerate(colours):
        img[h // 3: 2 * h // 3, i * bw:(i + 1) * bw] = c
    # bottom: skin-ish / foliage / sky
    img[2 * h // 3:, : w // 3] = (0.45, 0.28, 0.20)
    img[2 * h // 3:, w // 3: 2 * w // 3] = (0.12, 0.25, 0.08)
    img[2 * h // 3:, 2 * w // 3:] = (0.10, 0.18, 0.40)

    def run(**fr):
        p = init_params(film_profile="kodak_portra_400", print_profile="kodak_portra_endura")
        p.debug.deactivate_spatial_effects = True
        p.debug.deactivate_stochastic_effects = True
        p.settings.use_enlarger_lut = False
        p.settings.use_scanner_lut = False
        p.io.upscale_factor = 1.0
        p.io.crop = False
        p.camera.auto_exposure = False
        p.camera.exposure_compensation_ev = 0.0
        p.scanner.method = "frontier_sp500"
        for k, v in fr.items():
            setattr(p.scanner.frontier, k, v)
        return np.clip(simulate(img, digest_params(p), digest_params_first=False), 0, 1)

    off = run()
    look = run(stdtone=True, color3d=True)
    look_lut = run(stdtone=True, color3d=True, output_lut="fs3d_pd2srgb")
    lut_only = run(output_lut="fs3d_pd2srgb")

    fig, axes = plt.subplots(2, 2, figsize=(10, 5.6))
    panels = (
        (axes[0, 0], off, "stages off (current default)"),
        (axes[0, 1], lut_only, "output LUT only (fs3d_pd2srgb)"),
        (axes[1, 0], look, "STDTONE+COLOR3D on, output LUT off"),
        (axes[1, 1], look_lut, "STDTONE+COLOR3D + output LUT"),
    )
    for ax, im, title in panels:
        ax.imshow(im)
        ax.set_title(title, fontsize=9)
        ax.set_xticks([])
        ax.set_yticks([])
    fig.suptitle(
        "Frontier SP500 + Portra 400, synthetic chart. "
        "Optional stages default off. PD mapping and stage order are estimates.",
        fontsize=9,
    )
    fig.tight_layout()
    dest = out_dir / "plots" / "frontier_look_before_after.png"
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest, dpi=120)
    plt.close(fig)
    # also write the four panels as a single contact strip
    strip = np.concatenate([off, look, look_lut], axis=0)
    fig, ax = plt.subplots(figsize=(8, 9))
    ax.imshow(strip)
    ax.axis("off")
    ax.set_title("top: off  ·  mid: STDTONE+COLOR3D  ·  bottom: look + FS3D LUT", fontsize=9)
    fig.tight_layout()
    strip_path = out_dir / "plots" / "frontier_look_before_after_strip.png"
    fig.savefig(strip_path, dpi=120)
    plt.close(fig)
    return dest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--encoding", choices=("pd10", "cineon"), default="pd10")
    ap.add_argument("--size", type=int, default=33, help="LUT_3D_SIZE (default 33, matches FS3D nodes)")
    ap.add_argument("--chroma", type=float, default=0.0)
    ap.add_argument("--look-domain", choices=("rgb", "cmy"), default="rgb")
    ap.add_argument("--stdtone-strength", type=float, default=0.75)
    ap.add_argument(
        "--tone-adjust",
        choices=("standard", "all_hard", "all_soft",
                 "highlight_hard", "highlight_soft",
                 "shadow_hard", "shadow_soft"),
        default="standard",
        help="Tone Adjust preset baked as the uniform-field HYPER_TONE curve "
             "(spatial IIR is not represented in a 3D LUT). Default standard is a no-op.",
    )
    ap.add_argument("--colordata", type=Path, default=None, help="Path to ColorData.dat")
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--render-sample", action="store_true", help="Also render a before/after PNG")
    args = ap.parse_args(argv)

    if args.colordata is not None:
        import os
        from spektrafilm.model.frontier_look import COLORDATA_ENV
        os.environ[COLORDATA_ENV] = str(args.colordata)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    table = build_lut(args.size, args.encoding, args.chroma,
                     look_domain=args.look_domain, stdtone_strength=args.stdtone_strength,
                     tone_adjust=args.tone_adjust)
    name = f"frontier_look_stdtone_color3d_pd2srgb_{args.encoding}_{args.size}.cube"
    dest = out_dir / name
    write_cube(dest, table, args.encoding, args.chroma,
               look_domain=args.look_domain, stdtone_strength=args.stdtone_strength,
               tone_adjust=args.tone_adjust)
    print(f"wrote {dest}  ({dest.stat().st_size} bytes, size={args.size}, encoding={args.encoding})")

    if args.render_sample:
        png = render_sample(out_dir, args.colordata)
        print(f"wrote {png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
