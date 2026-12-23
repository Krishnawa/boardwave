"""Near field above the board and a first look at radiated emissions.

Currents and voltages come from the line model. Each short piece of track is a
current element with its image in the reference plane, so this is quick and
covers the whole net. It leaves out plane edges, slots and cables.
"""
from __future__ import annotations

import math

import numpy as np

from .board import Board
from .netpath import drive, net_path
from .result import MapLayer, Plot, Result, eng
from .tline import C0, EPS0, MU0


def trapezoid_harmonics(f0, rise, duty=0.5, fmax=2e9):
    """Harmonic number and peak amplitude of a 1 V trapezoidal clock."""
    n = np.arange(1, int(fmax / f0) + 1)
    tr = rise / 0.8
    return n * f0, 2 * duty * abs(np.sinc(n * duty)) * abs(np.sinc(n * f0 * tr))


def cispr32_class_b(f):
    """Quasi-peak limit at 3 m in dBuV/m up to 1 GHz, average limit above."""
    f = np.asarray(f, float)
    return np.select([f < 30e6, f < 230e6, f <= 1e9, f <= 3e9], [np.nan, 40.0, 47.0, 50.0], 54.0)


def _elements(path, i_nodes, from_top=False):
    """Centres (m), vectors (m) and currents of all elements, images included.

    from_top leaves out sections that sit behind a plane when seen from above the board."""
    mids, vecs, cur = [], [], []
    for k, s in enumerate(path.sections):
        if from_top and (s.under_plane or s.kind == "via"):
            continue
        a, b = (np.array(p) * 1e-3 for p in s.points)
        i = (i_nodes[k] + i_nodes[k + 1]) / 2
        mids.append((a + b) / 2); vecs.append(b - a); cur.append(i)
        if s.kind == "line":
            drop = np.array([0, 0, (-2 if s.under_plane else 2) * s.height * 1e-3])
            mids.append((a + b) / 2 - drop); vecs.append(b - a); cur.append(-i)
    # the current enters and leaves through the end parts, down to the plane and its image
    for node, sec, sign in ((0, path.sections[0], 1), (-1, path.sections[-1], -1)):
        if from_top and sec.under_plane:
            continue
        p = np.array(sec.points[0 if node == 0 else 1]) * 1e-3
        h = (-1 if sec.under_plane else 1) * sec.height * 1e-3
        mids.append(p - [0, 0, h]); vecs.append(np.array([0, 0, 2 * h * sign])); cur.append(i_nodes[node])
    return np.array(mids), np.array(vecs), np.array(cur)


def far_field(mids, vecs, cur, f, r=3.0, n_theta=19, n_phi=24):
    """Largest |E| (peak V/m) over a sphere of radius r in free space."""
    k = 2 * np.pi * f / C0
    th, ph = np.meshgrid(np.linspace(0, np.pi, n_theta), np.linspace(0, 2 * np.pi, n_phi, endpoint=False))
    u = np.stack([np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph), np.cos(th)], -1).reshape(-1, 3)
    m = mids - mids.mean(0)
    n = np.exp(1j * k * u @ m.T) @ (cur[:, None] * vecs)
    n -= (n * u).sum(-1, keepdims=True) * u
    return 2e-7 * np.pi * f * np.linalg.norm(n, axis=-1).max() / r


def near_field(board: Board, net, start=None, end=None, freq=None, clock=50e6, rise=1e-9, swing=3.3, zs=50.0,
               zl=1e6, height=1.0, cell=0.5, margin=8.0) -> Result:
    path = net_path(board, net, start, end)
    fh, amp = trapezoid_harmonics(clock, rise)
    keep = (amp > 1e-6 * amp.max())
    fh, amp = fh[keep], amp[keep]
    v, i = drive(path, fh, zs, zl)
    v, i = v * amp * swing, i * amp * swing
    e3 = np.array([far_field(*_elements(path, i[:, k]), fh[k]) for k in range(len(fh))])
    db = 20 * np.log10(np.maximum(e3 / math.sqrt(2), 1e-12) / 1e-6)     # rms, dBuV/m
    lim = cispr32_class_b(fh)
    margin_db = np.nanmin(lim - db)
    k = int(np.nanargmin(lim - db)) if freq is None else int(np.argmin(abs(fh - freq)))
    mids, vecs, cur = _elements(path, i[:, k], from_top=True)
    xy = np.array([p[:2] for s in path.sections for p in s.points])
    x = np.arange(xy[:, 0].min() - margin, xy[:, 0].max() + margin, cell)
    y = np.arange(xy[:, 1].min() - margin, xy[:, 1].max() + margin, cell)
    ztop = board.thickness + height
    gx, gy = np.meshgrid(x, y)
    pts = np.stack([gx, gy, np.full_like(gx, ztop)], -1).reshape(-1, 3) * 1e-3
    h = np.zeros((len(pts), 3), complex)
    for m, d, c in zip(mids, vecs, cur):
        r = pts - m
        h += c * np.cross(d, r) / (4 * np.pi * np.linalg.norm(r, axis=1)[:, None] ** 3)
    e = np.zeros((len(pts), 3), complex)
    for n, s in enumerate(path.sections):
        if not s.line or s.under_plane:
            continue
        q = s.line.C0[0, 0] * (v[n, k] + v[n + 1, k]) / 2 * s.length * 1e-3
        c = np.mean(s.points, 0) * 1e-3
        for sign, dz in ((1, 0), (-1, 2 * s.height * 1e-3)):
            r = pts - (c - [0, 0, dz])
            e += sign * q * r / (4 * np.pi * EPS0 * np.linalg.norm(r, axis=1)[:, None] ** 3)
    hm, em = (np.linalg.norm(q, axis=1).reshape(gx.shape) for q in (h, e))
    turn = np.exp(2j * np.pi * np.arange(24) / 24)             # one cycle of the wave
    cycle = lambda q: np.array([np.linalg.norm((q * a).real, axis=1).reshape(gx.shape) for a in turn])
    when = [f"{k * 15}° of the cycle" for k in range(24)]
    if not len(mids):
        path.warnings.append(f"{net} runs entirely behind a plane, so the top side shows no direct field.")
    label = eng(fh[k], "Hz")
    return Result(
        "Near field and emissions",
        summary=[("Net", net), ("Shown frequency", label), ("Scan height", f"{height:g} mm above the board"),
                 ("Peak H-field", eng(hm.max(), "A/m")), ("Peak E-field", eng(em.max(), "V/m")),
                 ("Closest to limit", f"{margin_db:.0f} dB at {eng(fh[int(np.nanargmin(lim - db))], 'Hz')}")],
        plots=[Plot("Radiated estimate at 3 m from this net", "Frequency (MHz)", "Field (dBµV/m)",
                    [("this net", fh / 1e6, np.maximum(db, -20)), ("CISPR 32 class B", fh / 1e6, lim)], logx=True)],
        maps=[MapLayer(f"H-field at {label}, {height:g} mm above", "A/m", x, y, hm, ztop, "inferno"),
              MapLayer(f"E-field at {label}, {height:g} mm above", "V/m", x, y, em, ztop, "viridis"),
              MapLayer(f"H-field over one cycle at {label}", "A/m", x, y, cycle(h), ztop, "inferno", vmin=0, vmax=float(hm.max()) or 1.0, labels=when),
              MapLayer(f"E-field over one cycle at {label}", "V/m", x, y, cycle(e), ztop, "viridis", vmin=0, vmax=float(em.max()) or 1.0, labels=when)],
        warnings=["Counts only this net and its return in a solid plane. Cables usually radiate more than tracks, "
                  "so passing here does not mean the product will pass a lab test."] + path.warnings,
        data={"h": hm, "e": em, "f": fh, "dbuv": db, "margin": margin_db})
