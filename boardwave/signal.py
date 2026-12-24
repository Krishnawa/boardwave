"""Delay, moving waves, TDR and crosstalk on routed nets."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from shapely import STRtree

from .board import Board
from .netpath import drive, net_path
from .result import LineMap, Plot, Result, eng
from .tline import C0, section_at, solve


def _edge(t, rise):
    """0 to 1 raised-cosine edge whose 10 to 90 % time is `rise`."""
    full = rise / 0.5903
    x = np.clip(t / full, 0, 1)
    return (1 - np.cos(np.pi * x)) / 2


def _step(rise, span, n=4096):
    """A long pulse on a periodic window: (t, waveform, frequencies). Use the first half only."""
    t = np.arange(n) * 2 * span / n
    s = _edge(t - span * 0.03, rise) - _edge(t - span * 1.03, rise)
    return t, s, np.fft.rfftfreq(n, t[1])


def _to_time(s, h, n=4096):
    return np.fft.irfft(np.fft.rfft(s) * h, n)


def _path_segments(path):
    seg = np.array([[p[:2] for p in s.points] for s in path.sections])
    z = np.array([np.mean([p[2] for p in s.points]) for s in path.sections])
    return seg, z, np.array([s.width for s in path.sections])


def propagation(board: Board, net, start=None, end=None, rise=0.5e-9, swing=3.3,
                zs=50.0, zl=50.0, frames=80) -> Result:
    """An edge travelling along a net, as a movie on the board and as waveforms."""
    path = net_path(board, net, start, end)
    td = path.delay
    span = max(5 * td + 4 * rise, 8 * rise)
    t, s, f = _step(rise, span)
    v, _ = drive(path, f, zs, zl)
    wave = np.array([_to_time(s, h) for h in v]) * swing
    half = len(t) // 2
    t0 = span * 0.03
    t, wave = t[:half] - t0, wave[:, :half]
    stop = min(half - 1, np.searchsorted(t, 2.5 * td + 2 * rise))
    pick = np.linspace(np.searchsorted(t, 0), stop, frames).astype(int)
    mid = (wave[:-1] + wave[1:]) / 2
    seg, z, w = _path_segments(path)
    x = path.positions
    final = wave[0, stop]
    level = 0.5 * wave[-1, stop]
    cross = lambda y: float(t[int(np.argmax(y >= level))])
    measured = cross(wave[-1]) - cross(wave[0]) if level > 0 else math.nan
    delays = np.array([math.sqrt(q.line.L[0, 0] * q.line.C[0, 0]) * q.length * 1e-3 if q.line
                       else math.sqrt(q.L * q.C) for q in path.sections])
    cum = np.cumsum(delays) * 1e12
    crit = rise / 6 / (td / (path.length * 1e-3)) * 1e3
    return Result(
        "Wave propagation and delay",
        summary=[("Path", f"{path.start} to {path.end}"), ("Length", f"{path.length:.1f} mm"),
                 ("Delay", f"{td * 1e12:.0f} ps"), ("Average speed", f"{path.length * 1e-3 / td / C0:.2f} × light"),
                 ("Settled level", f"{final:.2f} V"),
                 ("Overshoot at load", f"{max(wave[-1].max() - final, 0) / swing * 100:.1f} %"),
                 ("Needs termination above", f"{crit:.0f} mm at this edge")],
        plots=[Plot("Voltage at both ends", "Time (ns)", "Voltage (V)",
                    [("source end", t[:stop] * 1e9, wave[0, :stop]), ("load end", t[:stop] * 1e9, wave[-1, :stop])]),
               Plot("Voltage along the net", "Distance (mm)", "Voltage (V)",
                    [(f"{t[k] * 1e12:.0f} ps", x, wave[:, k]) for k in pick[4::max(1, len(pick) // 6)]])],
        maps=[LineMap(f"Voltage on {net}", "V", seg, z, mid[:, pick].T, w, times=t[pick],
                      vmin=float(min(mid.min(), 0)), vmax=float(mid.max())),
              LineMap(f"Arrival time on {net}", "ps", seg, z, cum, w, cmap="viridis")],
        warnings=path.warnings, data={"delay": td, "length": path.length, "t": t, "wave": wave, "x": x,
                                      "measured_delay": measured})


def tdr(board: Board, net, start=None, end=None, rise=35e-12, zref=50.0, zl=50.0, fmax=6e9) -> Result:
    """What a time domain reflectometer with this edge would show on the net."""
    path = net_path(board, net, start, end, step=0.25)
    td = path.delay
    span = max(4 * td + 6 * rise, 10 * rise)
    n = 4096 if span / rise < 200 else 16384
    t, s, f = _step(rise, span, n)
    v, _ = drive(path, f, zref, zl)
    refl = 2 * _to_time(s, v[0], n) - s
    half = n // 2
    t0 = span * 0.03 + rise / 0.5903 / 2
    t, rho = t[:half] - t0, refl[:half]
    z = zref * (1 + rho) / np.maximum(1 - rho, 1e-3)
    stop = np.searchsorted(t, 2.6 * td + rise)
    first = np.searchsorted(t, rise * 1.2)
    last = max(np.searchsorted(t, 2 * td - rise * 1.2), first + 1)
    body = z[first:last]
    seg, zz, w = _path_segments(path)
    z0 = np.array([q.line.z0 if q.line else math.sqrt(q.L / q.C) for q in path.sections])
    dt = np.array([math.sqrt(q.line.L[0, 0] * q.line.C[0, 0]) * q.length * 1e-3 if q.line
                   else math.sqrt(q.L * q.C) for q in path.sections])
    edges = np.concatenate([[0], np.cumsum(dt)])
    step_t = np.repeat(edges, 2)[1:-1] * 2e9
    freq = np.geomspace(1e6, fmax, 600)
    vf, cf = drive(path, freq, zref, zl)
    zin = vf[0] / cf[0]
    s11 = (zin - zref) / (zin + zref)
    s21 = 2 * vf[-1] * math.sqrt(zref / zl) if zl > 0 else vf[-1]
    db = lambda a: 20 * np.log10(np.maximum(abs(a), 1e-6))
    lines = [q for q in path.sections if q.line]
    groups = []
    pos = 0.0
    for q, zq in zip(path.sections, z0):
        label, last = q.label, groups[-1] if groups else None
        if last and last[0] == label and (abs(last[3] - zq) < 0.5 or q.pad):     # one row per pad, with its average
            last[3] = (last[3] * last[2] + zq * q.length) / (last[2] + q.length)
            last[2] += q.length
        else:
            groups.append([label, pos, q.length, zq])
        pos += q.length
    if path.length < 3 * rise / 2 * path.length / td:
        path.warnings.insert(0, "This net is short for the chosen edge, so the TDR curve blurs it. "
                                "Read the section table, or use a faster edge.")
    return Result(
        "Impedance along the net (TDR)",
        summary=[("Path", f"{path.start} to {path.end}"), ("Length", f"{path.length:.1f} mm"),
                 ("Delay one way", f"{td * 1e12:.0f} ps"),
                 ("Highest reading", f"{body.max():.1f} Ω"), ("Lowest reading", f"{body.min():.1f} Ω"),
                 ("Smallest feature this edge resolves", f"{rise / 2 * path.length / td:.1f} mm")],
        table=(["Section", "Starts at (mm)", "Length (mm)", "Impedance (Ω)"],
               [[g[0], f"{g[1]:.1f}", f"{g[2]:.2f}", f"{g[3]:.1f}"] for g in groups]),
        plots=[Plot("TDR impedance", "Round-trip time (ns)", "Impedance (Ω)",
                    [("TDR reading", t[:stop] * 1e9, np.clip(z[:stop], 0, 4 * zref)),
                     ("Geometry", step_t, np.repeat(z0, 2))], hlines=[(f"{zref:g} Ω", zref)]),
               Plot("S-parameters", "Frequency (Hz)", "dB", [("S11", freq, db(s11)), ("S21", freq, db(s21))], logx=True),
               Plot("Input impedance over frequency", "Frequency (Hz)", "|Z| (Ω)", [("Zin", freq, abs(zin))], logx=True)],
        maps=[LineMap(f"Impedance of {net}", "Ω", seg, zz, z0, w,
                      vmin=float(min(z0.min(), zref) - 2), vmax=float(max(z0.max(), zref) + 2))],
        warnings=path.warnings, data={"t": t, "z": z, "z0": z0, "sections": groups, "f": freq, "s11": s11, "s21": s21,
                                      "zin": zin, "lines": len(lines)})


# ---- crosstalk ---------------------------------------------------------

def _pair_params(board, layer, wv, wa, offset, below, above):
    edge = (wv + wa) / 2
    gap = float(f"{max(offset - edge, 0.03):.2g}") if offset - edge < 0.1 else round((offset - edge) * 20) / 20
    offset = round(edge + gap, 4)       # rounded so that similar pairs share one solve
    p = solve(section_at(board, layer, round(wv, 4), below, above, None, ((offset, round(wa, 4)),)))
    cm, lm = -p.C[0, 1] / p.C[0, 0], p.L[0, 1] / p.L[0, 0]
    return p, (cm + lm) / 4, (cm - lm) / 2


def _coupled_waveforms(p, length, rise, swing, zt):
    """Two coupled lines, all four ends terminated in zt, line 1 driven to `swing` on the line."""
    td = math.sqrt(p.L[0, 0] * p.C[0, 0]) * length * 1e-3
    span = max(6 * td + 4 * rise, 10 * rise)
    t, s, f = _step(rise, span)
    r, l, g, c = p.at(f)
    jw = 2j * np.pi * np.maximum(f, 1.0)[:, None, None]
    zm, ym = r + jw * l, g + jw * c
    lam, tv = np.linalg.eig(zm @ ym)
    gam = np.sqrt(lam)
    gam = np.where(gam.real < 0, -gam, gam)
    ti = np.linalg.solve(zm, tv * gam[:, None, :])      # I = Z^-1 T gamma (forward - backward)
    e = np.exp(-gam * length * 1e-3)[:, None, :]
    a = np.concatenate([np.concatenate([tv + zt * ti, (tv - zt * ti) * e], 2),
                        np.concatenate([(tv - zt * ti) * e, tv + zt * ti], 2)], 1)
    b = np.zeros((len(f), 4, 1), complex)
    b[:, 0] = 1.0
    ab = np.linalg.solve(a, b)[..., 0]
    fwd, bwd = ab[:, :2], ab[:, 2:]
    near = np.einsum("fij,fj->fi", tv, fwd + bwd * e[:, 0])
    far = np.einsum("fij,fj->fi", tv, fwd * e[:, 0] + bwd)
    half = len(t) // 2
    out = [2 * swing * _to_time(s, h)[:half] for h in (near[:, 0], far[:, 0], near[:, 1], far[:, 1])]
    return t[:half] - span * 0.03, out


def crosstalk(board: Board, aggressor=None, victim=None, rise=0.5e-9, swing=3.3, step=0.5, reach=5.0) -> Result:
    """Coupling between parallel tracks. With no nets given, every signal net is checked."""
    nets = set(board.signal_nets())
    tracks = [t for t in board.tracks if t.net in nets and len(t.points) >= 2]
    tree = STRtree([t.line for t in tracks])
    seg, zz, val, wid = [], [], [], []
    pairs = defaultdict(lambda: {"len": 0.0, "gap": math.inf, "kb": 0.0, "kf": 0.0, "td": 0.0, "p": None})
    crossings, open_ground = 0, 0.0
    for t in tracks:
        if victim and t.net != victim:
            continue
        n = max(1, math.ceil(t.length / step))
        layer = board.layer(t.layer)
        for i in range(n):
            a, b = (t.line.interpolate(k / n, normalized=True) for k in (i, i + 1))
            m = t.line.interpolate((i + 0.5) / n, normalized=True)
            below, above = ((round(r[0], 4), r[1]) if r else None for r in board.reference(m.x, m.y, t.layer))
            ref = [r[0] for r in (below, above) if r]
            if not ref:
                below, ref = (5.0, "none"), [5.0]
            h = min(ref)
            total, bare = [0.0, 0.0], below == (5.0, "none")
            open_ground += bare * t.length / n
            seen = {}
            for j in tree.query(m.buffer(reach * h + t.width + 0.5)):
                o = tracks[j]
                if o.net == t.net or o.layer != t.layer or (aggressor and o.net != aggressor):
                    continue
                k = o.line.project(m)
                if k <= 1e-6 or k >= o.length - 1e-6:
                    continue
                d = o.line.distance(m)
                gap = d - (t.width + o.width) / 2
                if gap <= 0.02 or gap > reach * h:
                    continue
                q0, q1 = o.line.interpolate(max(k - 0.05, 0)), o.line.interpolate(min(k + 0.05, o.length))
                dirs = [np.array([b.x - a.x, b.y - a.y]), np.array([q1.x - q0.x, q1.y - q0.y])]
                cos = abs(dirs[0] @ dirs[1]) / (np.linalg.norm(dirs[0]) * np.linalg.norm(dirs[1]))
                if cos < 0.9:
                    crossings += 1
                    continue
                if o.net not in seen or d < seen[o.net][0]:
                    side = dirs[0][0] * (q0.y - m.y) - dirs[0][1] * (q0.x - m.x) > 0
                    seen[o.net] = (d, gap, o.width, int(side))
            for net, (d, gap, w, side) in seen.items():
                p, kb, kf = _pair_params(board, t.layer, t.width, w, d, below, above)
                total[side] = max(total[side], kb)      # the nearest track shields the ones behind it
                ds = t.length / n
                r = pairs[(net, t.net)]
                if kb > r["kb"]:
                    r["kb"], r["p"] = kb, p
                r["len"] += ds
                r["gap"] = min(r["gap"], gap)
                dt = math.sqrt(p.L[0, 0] * p.C[0, 0]) * ds * 1e-3
                r["td"] += dt
                r["kf"] += kf * dt
            seg.append([(a.x, a.y), (b.x, b.y)]); zz.append(layer.z1); val.append(sum(total) * 100); wid.append(t.width)
    if not seg:
        raise ValueError("No tracks to check. Pick a net that has routed tracks.")
    rows = []
    ramp = rise / 0.8
    for (agg, vic), r in pairs.items():
        near = r["kb"] * min(1.0, 2 * r["td"] / ramp) * swing
        far = float(np.clip(r["kf"] / ramp * swing, -swing / 2, swing / 2))
        rows.append((agg, vic, r["len"], r["gap"], near, far, r))
    rows.sort(key=lambda r: -max(r[4], abs(r[5])))
    val = np.array(val)
    res = Result(
        "Crosstalk",
        table=(["Aggressor", "Victim", "Parallel (mm)", "Closest gap (mm)", "Near end (mV)", "Far end (mV)"],
               [[a, v, f"{l:.1f}", f"{g:.2f}", f"{n * 1e3:.0f}", f"{x * 1e3:.0f}"] for a, v, l, g, n, x, _ in rows[:40]]),
        maps=[LineMap("Crosstalk coupling", "% of aggressor swing", np.array(seg), np.array(zz), val, np.array(wid),
                      cmap="inferno", vmin=0.0, vmax=float(max(val.max(), 1.0)))],
        warnings=["Only tracks running side by side on the same layer are counted. "
                  "Coupling between layers needs a full wave run."])
    if open_ground > 1:
        res.warnings.append(f"{open_ground:.0f} mm of the checked tracks have no plane under them. "
                            "Noise there is a rough estimate, because the return path is unknown.")
    if not rows:
        res.summary = [("Result", "No parallel tracks close enough to couple")]
        return res
    a, v, l, g, n, x, r = rows[0]
    zt = r["p"].z0
    t, (vn, vf, xn, xf) = _coupled_waveforms(r["p"], l, rise, swing, zt)
    stop = np.searchsorted(t, 3 * r["td"] + 3 * rise)
    ns = t[:stop] * 1e9
    peak = lambda y: y[np.argmax(abs(y))]
    res.summary = [("Worst pair", f"{a} into {v}"), ("Parallel length", f"{l:.1f} mm"), ("Closest gap", f"{g:.2f} mm"),
                   ("Near-end noise", f"{peak(xn) * 1e3:.0f} mV"), ("Far-end noise", f"{peak(xf) * 1e3:.0f} mV"),
                   ("Share of swing", f"{max(abs(xn).max(), abs(xf).max()) / swing * 100:.1f} %")]
    res.plots = [Plot(f"Noise on {v}", "Time (ns)", "Noise (mV)",
                      [("near end", ns, xn[:stop] * 1e3), ("far end", ns, xf[:stop] * 1e3)]),
                 Plot(f"Signal on {a}", "Time (ns)", "Voltage (V)",
                      [("source end", ns, vn[:stop]), ("load end", ns, vf[:stop])])]
    res.data = {"near": n, "far": x, "near_wave": xn, "far_wave": xf, "t": t,
                "pairs": rows}
    return res

