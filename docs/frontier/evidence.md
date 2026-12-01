# Frontier SP500 / SP3000 evidence register

Every number used by the Frontier scanning simulation must appear here with a
provenance label, a source and a locator.

Labels: **official** (Fujifilm document + page), **patent** (number + column),
**community** (URL; conflicting claims kept side by side), **estimate**
(rationale + lab ticket that will replace it), **measured** (dataset id).

Source keys refer to `references.bib` (R1–R28 in the development plan).

## Hardware facts

| # | Fact | Value | Label | Source | Locator |
|---|------|-------|-------|--------|---------|
| H1 | SP3000 light source | High-luminance LED type, diffusion box | official | R2 | SP3000 operator manual, specifications (PDF p.46) |
| H2 | SP3000 sensor | Super CCD Honeycomb, area type, precision pixel shifting | official | R2 | SP3000 operator manual, specifications (PDF p.46) |
| H3 | SP3000 LED board counts | R×64, G×40, B×50, IR×144 | official | R2 | SP3000 operator manual, "LED Light Source Unit" (PDF p.13) |
| H4 | SP3000 sensor colour | Black-and-white area CCD (colour via sequential LED exposure) | official | R2 | PDF p.13 |
| H5 | IR-cut and R-cut filters in optical path | present | unverified | R3 | Service manual FR355375; not found in R2, needs page check |
| H6 | SP500 light source / sensor | LED + area CCD | official | R1 | SP500 specifications page |

## LED peak wavelengths (no official value found)

| # | Claim (B / G / R nm) | Label | Source |
|---|----------------------|-------|--------|
| L1 | 460 / 550 / 630 | community | R9 |
| L2 | 475 / 525 / 630 | community | R10 |
| L3 | 465 (B) / 630 (R) | community | R14 |
| L4 | FWHM 20–30 nm typical for InGaN/AlInGaP colour LEDs | official (LED vendor, generic) | R15, R16 |
| L5 | SP3000 light-source spectrum plot: peaks 463.5 / 536.6 / 630.2 nm, FWHM 21.5 / 37.1 / 17.1 nm, Lorentzian-like tails; each LED normalised to its own peak, so no relative power | community (digitised plot, origin of measurement not stated) | R17 |

L5 is the basis of the `community_spd` capture preset, which is now the default for both `frontier_sp3000` and `frontier_sp500` (the SP500 is assumed to use the same LEDs). Digitised data and fit: `scripts/frontier/data/sp3000_led_envelope_pixls.csv`, `scripts/frontier/data/sp3000_led_fit.json`. The plot's region above 670 nm is hidden by its title, so the red long-wavelength tail beyond that is extrapolated by the fit.

## Sensor linearity

| # | Claim | Label | Source |
|---|-------|-------|--------|
| S1 | CCDs are essentially linear until the charge wells fill, then stop responding (hard clip) | community (trade press, 2003) | R18 |
| S2 | Fuji's 4th-gen Super CCD *SR* adds low-sensitivity R-pixels for ~4x highlight range, giving a non-linear combined response | official (Fujifilm press release quoted in R18) | R18 |

The capture model assumes S1. S2 applies to SR-type sensors only; the SP3000 is documented as a Super CCD Honeycomb area sensor (R2), with no evidence of SR dual pixels, so no SR response is modelled.

## Default template values (all `estimate`)

These live in `src/spektrafilm/data/scanners/frontier_default.json`.

| Parameter | Default | Rationale | Replaced by |
|-----------|---------|-----------|-------------|
| LED spectra B/G/R | tabulated from L5 (peaks 463.5 / 536.6 / 630.2 nm) | `community_spd` preset, default | FRT-15 |
| LED peaks/FWHM (older presets) | 460 / 550 / 630 nm, 20 / 30 / 20 nm | L1 + R15/R16, kept as `community_a/b/c` | FRT-15 |
| CCD relative QE | generic silicon front-illuminated curve | R8 comparator only | FRT-14 |
| Tone response | linear, 12-bit, black offset 0, hard clip at full scale | CCDs respond linearly up to well saturation (R18, general CCD behaviour, not a Frontier measurement) | FRT-13 |
| Sharpening | off | user setting dependent | FRT-16 |
| Hyper Tone | 0 | user setting dependent | FRT-16 |

## Frontier 500 software VM (SP500)

Decoded offline (read-only) from the user's Frontier DIC II v2.0-0E-350 VM disk image (`FUJI SP500.vmdk`, 2016-11-22, Drive folder `1D9BBJd56TNoHdaW0-zdb-WVS94e6P4Vr`). Data: `src/spektrafilm/data/scanners/frontier_vm/frontier_vm_sp500.json` (provenance per entry) and `fs3d_pd2srgb_33.npy`; code: `spektrafilm.model.frontier_vm`. **official** here means copied verbatim from a Fujifilm data file; how we read it (channel order, units, how it is applied) is marked separately.

| # | Fact | Value | Label | Locator |
|---|------|-------|-------|---------|
| V1 | SP500 negative input matrix, unit 3163563 (active unit), 3x3 of FFPF `INPUT_MTX` | [[1.092624, -0.002239, 0.018843], [-0.029642, 1.137953, -0.048383], [0.112119, -0.053149, 0.985528]] | official | `D:\Fujifilm\Frontier\Param\SCAN\Luke3163563\3163563_NEGA_BUNKO.BIN` = `D:\Fujifilm\StgLayer\Config\ImgSys\Profile\Profiles\Input\Nega\NegaInput_RD3.prf` |
| V2 | Units 3160040, 3163030 matrices | see JSON | official | `D:\Fujifilm\Frontier\Param\SCAN\Luke<serial>\<serial>_NEGA_BUNKO.BIN` |
| V3 | Mean of the 3 units | [[1.085957, 0.005237, 0.016772], [-0.032557, 1.120993, -0.033285], [0.115278, -0.029318, 0.957423]] | estimate (our averaging) | V1 + V2 |
| V4 | Generic (non-SP500) negative matrix | see JSON | official | `...\Profiles\Input\Nega\NegaInput.prf` (MODL=None) |
| V5 | Post-matrix gains | 1135/1024, 1078/1024, 914/1024 | official | `INPUT_1DLUT_2` a1, same in V1/V2/V4 files |
| V6 | Matrix/gain channel order | R, G, B | **estimate (assumption, user decision 2026-11-27)** | not stated in the file |
| V7 | Application `d' = diag(gains) M d` on base-removed instrument density | | estimate | stage order `INPUT_MTX` → `INPUT_1DLUT_2` from `IceScript.ini` |
| V8 | Key step width, negative: C/M/Y = 8 codes, D = 15 codes per click | 8 / 15 | official | Condition Setup manual pp3us-b1062e §4.3.5; `D:\Fujifilm\Frontier\Param\imgp\corrch-sys.dat` |
| V9 | 1 density click = 1/3 stop ≈ 0.10 D | 0.10 D | estimate placeholder (user statement 2026-11-27) | not printed |
| V10 | Density per 12-bit code | 0.10 / 15 ≈ 0.0067 D | estimate placeholder (derived from V8, V9) | |
| V11 | One C/M/Y click | ≈ 0.05 D (8 × 0.0067 = 0.053) | estimate placeholder | not printed |
| V12 | `FS3D_PD2Srgb` output LUT: 33³ grid, nodes 0..1020 step 32 (10-bit PD), uint8 sRGB out; neutral 0/22/49/86/121/159/199/235/255 | | official | `D:\Fujifilm\StgLayer\Config\ImgSys\Profile\Profiles\Output\FS3D_PD2Srgb.prf`; float twin `D:\Fujifilm\CompositeSS\Data\Dpen2Srgb.3dp` |
| V13 | PD input for V12 obtained by inverting the LUT's own neutral axis per channel | | estimate placeholder | our choice; the simulation has no PD signal |
| V14 | ColorData.dat size, STDTONE set A 3×1024 u16 at byte 0x404, COLOR3D set A 32³ at 0xdc04 (nodes 0,32,…,960,991) | | official | `D:\Fujifilm\...\Preference\Common\ColorData.dat`; reader `CNegaPreference` @ FdiaPreference.dll 0x1000b1b8 / GetProfile 0x1000ba78 / FUN_10006588 |
| V15 | HYPER_TONE runs after `12TO10_1DTBL` / FACE and before MONOTONE → STDTONE → CHROMA → COLOR3D (all 10-bit, type 0x122) | | official (stage-name table) with residual estimate | [CODE] IceScriptCore.dll stage-name table @ 0x100363e8 (and the FdiaSetup / `CNegaPreference::GetProfile` builders). Residual [ESTIMATE]: `CreateScript` / `Execute()` was not single-stepped. `IceScript.ini` section order is only debug flags and is not runtime order. |
| V16 | CHROMA: `out = mean + (1+0.06s)(in-mean)`, s ∈ [-9,9], equal-weight RGB mean; s = -9 fully desaturates (all entries 1/3) | | official (disassembly) | FdiaPreference.dll `FUN_10007fe4` @ 0x10007fe4, constants 0x100121c0..e0 |
| V17 | DCMY: `a0 = v·10000/K` 12-bit codes per key unit, K = 4296 for Scnrng (negative) | 10000/4296 ≈ 2.3277 | official (disassembly) | FdiaSetup.dll `FUN_1000251c`, `FUN_10004444` |
| V18 | DCMY sign is negated for Scnrng and Scnrbw; applied before CONTRAST as `y = x + a0` | | official (disassembly) | FdiaSetup.dll `FUN_100048f0`, `FUN_1000251c`; stage order `FUN_10025a24` |
| V19 | Click → DCMY key unit: one C/M/Y click = 8 key units (the official step width) | 8 | estimate placeholder | `SetFdiaDcmyCorr` @ ImgSysMgr.dll 0x1003f810 passes tags through unscaled; UI click → tag was not confirmed |
| V20 | 12-bit / PD code polarity: higher code = brighter print, same way as the FS3D_PD2Srgb neutral axis | | 10-bit half is now official (see V23); the 12-bit instrument-density use of this sign when adding V17 remains an estimate placeholder | 10-bit: `FS3D_PD2Srgb` / `Setup12_10.dat` / `PD10_8.prf` / STDTONE (V23). 12-bit application to instrument density is still our mapping. |
| V21 | RGB channel order of STDTONE / COLOR3D / DCMY C,M,Y → R,G,B | | estimate (same assumption as V6) | not stated in the file |
| V22 | ColorData.dat tables are Fujifilm data and are **not shipped** in this repository | | | set `SPEKTRAFILM_COLORDATA`, or place the file at `data/scanners/frontier_vm/ColorData.dat` (gitignored) |
| V23 | 10-bit domain after `12TO10_1DTBL` (shared by HYPER_TONE, STDTONE, CHROMA, COLOR3D, FS3D_PD2Srgb) is increasing-lightness RGB, not increasing-density CMY | `look_domain='rgb'` (default; look stages stay off until enabled) | **official (code-verified, user decision 2026-12-01 to follow this polarity)**. [DATA] `FS3D_PD2Srgb` maps axis 0 → sRGB black `(0,0,0)` and axis 1020 → sRGB white `(255,255,255)`; `LUT[max,0,0] = (232,31,0)` (red). [DATA] `Setup12_10.dat` and `PD10_8.prf` are polarity-preserving (0 stays 0). [DATA] STDTONE set A is an increasing S-curve. [CODE] HYPER_TONE treats L=0 as shadows (base table +1152 at L=0, added as `T[L']/4` to R/G/B) and MONOTONE is Rec.601 `(0.30, 0.59, 0.11)` on these codes. Optional `look_domain='cmy'` still inverts `1023 − x` around STDTONE / CHROMA / COLOR3D only (HYPER_TONE and FS3D stay RGB) and is kept as an **[ESTIMATE] / experimental look-match** (the 2026-11-28 choice that restored rose/skin hue vs two camera JPEGs). Residual colour shifts versus camera JPEGs or emulation LUTs are more likely to come from upstream mismatches (CCD-to-density scale, `Setup12_10` toe/clip, stock model) than from look-table polarity. | `DRIVER_AND_UI.md` §1, §3; earlier CMY diagnosis in `/workspace/frontier-compare/REPORT_red.md` (not in this repo) |
| V24 | STDTONE blend toward identity | `stdtone_strength=0.75` (default) | **estimate placeholder** (user decision 2026-11-28, not a Fujifilm value; two frames only). After an exposure-matched strength sweep (Frontier D-key / `brightness_offset` so each frame's median L* matches the same-frame camera JPEG), 0.75 was the best match to the contrasty T1101248 Sony JPEG at about +0.83 stop (D −2.5 clicks). The flatter PS522328 Panasonic JPEG prefers a lower strength (0.25–0.5) once its ~+2.1 stop lift is applied; 0.75 clips highlights on that frame. Full official curve (1.0) is steeper still. | exposure-matched sweep in `/workspace/frontier-compare/REPORT_expmatch.md` (not in this repo) |
| V25 | Tone Adjust / 覆い焼き (`manualHypertone`) 7 presets applied as HYPER_TONE | `tone_adjust='standard'` (default, no-op); also `all_hard` `(+50,+50)`, `all_soft` `(−50,−50)`, `highlight_hard` `(+50,0)`, `highlight_soft` `(−50,0)`, `shadow_hard` `(0,+50)`, `shadow_soft` `(0,−50)` | official levels and engine, with labelled estimates | [CODE] `ConvPrmCond` maps UI index 0..6 to those (hilightLev, shadowLev) pairs; `ImgLayerAccess` writes `/LI/.../manualHypertone/{hilight,shadow}Lev`. [CODE] `FdiaHyperTone` / `FUN_100502b0` / `FUN_10050684` / `FUN_10059550`: `L = (40R+48G+40B)/128`, `T[i] = clamp(round(−base[i]·k), ±819)` with `kS = shadowLev/50` (i<512), `kH = hilightLev/50` (i≥512), monotone outward from 512, T clamped ±1024, `out = clamp(in + T[L']/4, 0, 1023)` on R/G/B; shipped IIR α = 50/128 and 64/128, Lutw = `[12, 8, 0, …]`. **[ESTIMATE]** hops: (a) that `SetFdiaManualHyperTone` feeds those exact `kH`/`kS` slots, (b) base table source `NegaRefParam.dat` +0x7490, (c) full-res vs downscaled HYPER_TONE buffer. `standard` (0, 0) does not load the file. Non-standard presets need `NegaRefParam.dat` (`SPEKTRAFILM_NEGAREFPARAM`, or gitignored `data/scanners/frontier_vm/NegaRefParam.dat`). This is a separate control from the log-domain `hyper_tone` surrogate (FRT-16). |
| V26 | `DENSITY` auto-exposure stage, then `12TO10 = clamp(x, 0, 1023)` | `auto_exposure=False` (default, output bit-identical); `ae_correction=0.0` | official formula, mean-centering only; mapping onto the simulation is estimated | **[CODE]** FdiaSetup `V2_5_1_09` (`FUN_10037bac`, `FUN_1003aba0`, `CToneProfile`): `y = clamp(x + (512 − density_code), 0, 4095)` on R, G, B, `density_code = f34 + 38 + round(512·0.0079·C) = f34 + 38 + round(4.0448·C)`, pivot `P = 512`, bias `38` (so with `C = 0` the frame's luminance mean is pulled to `474`), `C` clamped to `[−100, +100]`. **[CODE]** the auto-setup path installs `12TO10` as the plain clamp `y = clamp(x, 0, 1023)` (`FUN_1005545c`), not `Setup12_10.dat`'s 256..2302 window; polarity is increasing-lightness RGB (no CMY invert). Order: `DENSITY → DCMY → CONTRAST → 12TO10 → HYPER_TONE → MONOTONE → STDTONE → CHROMA → COLOR3D → FS3D`. **[ESTIMATE]** (a) `f34` is the mean of the int16 luminance plane `work+0x7A210`; its channel mixer is not proven, we use HYPER_TONE's `(40R+48G+40B)/128`; (b) code ↔ density: `code = anchor + (d − d_mid)/density_per_code`, with **two** anchors. Pre-`DENSITY` uses `PRE_AE_ANCHOR = 2048` (mid-12-bit) so underexposed shadows keep headroom above 0; this pre-AE anchor is an **[ESTIMATE]** (the `dsp25.cbf` log table covers ~4 D; `Setup12_10.dat` uses a 256..2302 window; the raw ADC black point is unproven). Anchoring `d_mid` at 512 *before* `DENSITY` left only 0.50 D of room at `dpc = 1/1024` and lifted a clipped black floor into a flat grey plateau. Post-`DENSITY` / `12TO10` still use the **[CODE]** pivot `AE_PIVOT = 512` (an 18 % grey is ~503 on our PD neutral axis). `density_per_code = 0.0067 D` (the DCMY estimate, V10; the `dsp25.cbf` log table would give 1/1024 D if its input were linear transmittance, unproven for this bus); (c) the runtime `12TO10` really is the clamp table (Execute() not single-stepped); (d) rounding mode and whether `f34` is rounded to an integer; (e) `f34` is a whole-image statistic of what the render stage receives, tiled rendering would differ. **Not implemented**: the 52-feature `NegaAeParam.dat` extractor and two-bank prototype model that produce `C` (at its feature means it would emit `C ≈ +9.3`, i.e. a midtone near `438`); `C` is exposed as `ae_correction` for manual use only. Also not implemented: `CONTRAST` auto-`k` (identity here, the existing `contrast` preset is unchanged) and `UNDER_OVER`. | `AUTO_EXPOSURE.md` §3–§8 in the VM findings (not in this repo) |

Use in the simulation:

* `scanner.frontier.input_matrix`: `auto` (default) = V1 for `frontier_sp500`, none for `frontier_sp3000` (no SP3000 data); also `sp500_mean_3units` (V3), `fuji_generic_nega` (V4), `none` (previous behaviour, spectral capture crosstalk only). The `INSTRUMENT_DENSITY` tap, the stock reference and the roll setup are all in the matrixed space.
* The gradation divides by the stock's own gamma measured in the same space, so the V5 gains cancel in the rendered output; only the matrix's off-diagonal terms change the colours. The gains still show in the `INSTRUMENT_DENSITY` tap.
* `scanner.frontier.output_lut = "fs3d_pd2srgb"` (off by default, sRGB output only) applies V12 via V13 after the normal sRGB encoding.
* `frontier_vm.key_clicks_to_offsets(c, m, y, d)` turns Frontier key clicks into `density_offset` / `brightness_offset` using V9–V11 (sign convention: C+ more cyan, D+ darker; estimate). This path is unchanged.
* `scanner.frontier.stdtone` / `color3d` (off by default) apply V14 STDTONE set A and COLOR3D set A in the 10-bit PD domain after HYPER_TONE and before the PD→sRGB LUT, using the same V13 mapping into PD as the output LUT. Requires ColorData.dat (V22). Stage order is V15.
* `scanner.frontier.look_domain` (default `rgb`, V23) is the verified increasing-lightness polarity of the 10-bit bus. Optional `cmy` is an [ESTIMATE] invert around STDTONE / CHROMA / COLOR3D only; HYPER_TONE and the output LUT are not inverted.
* `scanner.frontier.stdtone_strength` (default 0.75, V24) blends STDTONE toward identity when `stdtone` is on.
* `scanner.frontier.tone_adjust` (default `standard`, V25) applies the 7 Tone Adjust (`manualHypertone`) presets as HYPER_TONE before the look tables. `standard` is a no-op; other presets need NegaRefParam.dat. This is not the log-domain `hyper_tone` surrogate.
* `scanner.frontier.chroma` (default 0) applies V16. `s = 0` is a no-op.
* `scanner.frontier.dcmy_keys` (default (0,0,0)) applies V17–V18 before contrast. `frontier_vm.key_clicks_to_dcmy_keys` uses V19 (estimate). Density-per-code and polarity are V10 and V20 (estimates). The existing `density_offset` path is not replaced.
* `scanner.frontier.auto_exposure` (default `False`, V26) enables the Frontier `DENSITY` auto-exposure before DCMY / contrast and the `12TO10` clamp `[0, 1023]` before HYPER_TONE; `ae_correction` (default 0, clamped to `[-100, 100]`) is the model correction `C`. Off = bit-identical output. With the camera's own `auto_exposure` on, the film frame is already normalised near mid-grey, so `DENSITY` with `C = 0` mostly re-centres by a few tens of codes; it matters most for frames whose exposure is not already normalised upstream.
* The `community_spd` LED capture preset is not changed.
* The `frontier_sp500_portra_gray_ramp16` regression baseline was regenerated because the SP500 default now includes V1 (max change 1.5e-3).

## Unknowns → lab tickets

| Unknown | Ticket |
|---------|--------|
| Scanner tone/OECF from step wedge | FRT-13 |
| Effective channel spectral sensitivity | FRT-14 |
| LED peak/FWHM validation | FRT-15 |
| Sharpening and Hyper Tone kernels | FRT-16 |
| Auto setup behaviour on a known roll | FRT-17 |
