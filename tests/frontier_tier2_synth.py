"""Synthetic stand-ins for the proprietary Frontier parameter files (tests only).

They have the exact byte layout FdiaSetup reads ([CODE] offsets) but made-up
numbers, so the Tier 2 auto-setup stages can be tested without the Fujifilm
files. Nothing here is Fujifilm data.
"""
import os
import struct
from pathlib import Path

import numpy as np

from spektrafilm.model import frontier_ae_model as aem
from spektrafilm.model import frontier_auto_setup as fas
from spektrafilm.model import frontier_auto_wb as awb
from spektrafilm.model.frontier_hypertone import NEGAREF_SIZE



def synth_contrast_table():
    i = np.arange(256)
    t = np.where(i <= 153, 1333, np.where(i >= 204, 1000, np.rint(1333 - (i - 153) * 333 / 51)))
    return t.astype(np.int16)


def synth_negaref_bytes(contrast=None, bin_weight=None, spatial=None) -> bytes:
    b = bytearray(NEGAREF_SIZE)
    t = synth_contrast_table() if contrast is None else np.asarray(contrast, dtype=np.int16)
    b[fas.NEGAREF_CONTRAST_K:fas.NEGAREF_CONTRAST_K + 512] = t.astype("<i2").tobytes()
    bw = np.minimum(np.arange(1024) + 1, 160) if bin_weight is None else bin_weight
    b[fas.NEGAREF_AE_BIN_WEIGHT:fas.NEGAREF_AE_BIN_WEIGHT + 2048] = np.asarray(bw, dtype="<i2").tobytes()
    sp = np.full(100, 100) if spatial is None else spatial
    b[fas.NEGAREF_AE_SPATIAL_WEIGHT:fas.NEGAREF_AE_SPATIAL_WEIGHT + 200] = np.asarray(sp, dtype="<i2").tobytes()
    return bytes(b)


def synth_negaawb_bytes(u_const=-20.0, v_const=30.0, u_extra=None) -> bytes:
    """25 features / 5 hidden / 6 prototypes / 6 regressors. Every regressor is
    ``u = u_const * pool[0]`` (+ optional extra (idx, w) terms), likewise v."""
    n1, n2, n3, n4 = 25, 5, 6, 6
    out = bytearray(struct.pack("<4i", n1, n2, n3, n4))
    extra = list(u_extra or [])
    cnt_u = 1 + len(extra)
    for _ in range(n4):
        out += struct.pack("<2i", cnt_u, 1)
    for _ in range(n4):
        idx = [0] + [i for i, _ in extra]
        out += struct.pack("<35i", *(idx + [0] * (35 - len(idx))))
    for _ in range(n4):
        out += struct.pack("<35i", *([0] * 35))
    feat_idx = list(range(1, 11)) + list(range(82, 95)) + [169, 170]
    for i in feat_idx:
        out += struct.pack("<ii", i, 0) + struct.pack("<dd", 0.0, 1.0)
    rng = np.random.default_rng(0)
    for _ in range(n2):
        out += struct.pack(f"<{n1}d", *rng.normal(0, 0.1, n1))
    for p in range(n3):
        out += struct.pack(f"<{n2}d", *([float(p)] * n2))
    for _ in range(n4):
        w = [u_const] + [w for _, w in extra]
        out += struct.pack("<35d", *(w + [0.0] * (35 - len(w))))
    for _ in range(n4):
        out += struct.pack("<35d", *([v_const] + [0.0] * 34))
    assert len(out) == awb.NEGAAWB_SIZE, len(out)
    return bytes(out)


def synth_negaae_bytes(bias0=(9.0,) * 5, bias1=(-40.0, -50.0, -45.0), w0=None, w1=None,
                       centres0=None, centres1=None, bound=4.0) -> bytes:
    b = bytearray(aem.NEGAAE_SIZE)
    b[0:12] = b"V01R00074\0\0\0"
    specs = ((aem.BANK_BASES[0], 5, 6, bias0, w0, centres0), (aem.BANK_BASES[1], 3, 4, bias1, w1, centres1))
    for base, npr, nh, bias, w, cen in specs:
        struct.pack_into("<3i", b, base, 52, npr, nh)
        struct.pack_into("<52i", b, base + 0x0C, *range(52))
        struct.pack_into("<52d", b, base + 0x1A0, *([0.0] * 52))
        struct.pack_into("<52d", b, base + 0x4C0, *([100.0] * 52))
        for f in range(52):
            for h in range(nh):
                struct.pack_into("<d", b, base + 0x7E0 + f * 0x50 + h * 8, 0.01 * ((f + h) % 3 - 1))
        cen = np.zeros((npr, nh)) if cen is None else np.asarray(cen)
        for p in range(npr):
            for h in range(nh):
                struct.pack_into("<d", b, base + 0x2720 + p * 0x38 + h * 8, float(cen[p, h]))
        w = np.zeros((npr, 52)) if w is None else np.asarray(w)
        for p in range(npr):
            for f in range(52):
                struct.pack_into("<d", b, base + 0x2950 + p * 8 + f * 0x38, float(w[p, f]))
        struct.pack_into(f"<{npr}d", b, base + 0x3F30, *bias)
    for m in range(2):
        off = aem.CLIP_BASE + m * aem.CLIP_STRIDE
        struct.pack_into("<100i", b, off, *([1] * 52 + [0] * 48))
        struct.pack_into("<100d", b, off + 400, *([bound] * 52 + [0.0] * 48))
    return bytes(b)


def write(tmp_path, name, data) -> str:
    p = Path(tmp_path) / name
    p.write_bytes(data)
    return str(p)


def vm_file(env):
    """Real Fujifilm file named by ``env`` (integration tests skip when unset)."""
    p = os.environ.get(env)
    return p if p and Path(p).is_file() else None
