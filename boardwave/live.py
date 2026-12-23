"""Impedance of a routed trace while its width, gap and layer height are changed, and where a signal reflects on it."""
from __future__ import annotations

import math

import numpy as np

from .board import Board
from .netpath import drive, net_path
from .result import LineMap, PathMap, Plot, Result, SliceMap, eng
from .tline import field_section, line_params, z_gamma


def _moved(board, layer, ref, side):
    """The same reference plane, at the distance the board copy gives it."""
    if not ref or ref[1] not in board.layer_index:
        return ref
    a, b = board.layer(layer), board.layer(ref[1])
    return (round(a.z0 - b.z1, 4) if side == "below" else round(b.z0 - a.z1, 4)), ref[1]


def as_drawn(board: Board, net, start=None, end=None):
    """(width, gap or 0, height, layer) of the longest stretch: where the sliders start."""
    path = net_path(board, net, start, end)
    size = {}
    for s in path.sections:
        if s.line and s.note != "no reference plane":
            key = (s.width, s.around[2] or 0.0, round(s.height, 4), s.layer)
            size[key] = size.get(key, 0) + s.length
    if not size:
        raise ValueError(f"{net} has no plane next to it, so its impedance is not defined")
    return max(size, key=size.get)


def live_impedance(board: Board, net, start=None, end=None, width=0.0, gap=0.0, height=0.0, target=50.0, cuts=40) -> Result:
    """width, gap and height of 0 keep what is on the board. The board file is never changed."""
    path = net_path(board, net, start, end)
    w0, g0, h0, layer = as_drawn(board, net, start, end)
    changed = bool(width or gap or height)
    what = board.with_height(layer, height) if height and abs(height - h0) > 1e-6 else board
    done, cutdone, z, delay, cuts_of, cond = {}, {}, [], [], [], []
    for s in path.sections:
        if not s.line:
            z.append(math.sqrt(s.L / s.C)); delay.append(math.sqrt(s.L * s.C)); cuts_of.append(None); cond.append("via")
            continue
        below, above, near = s.around
        key = (s.layer, round(width or s.width, 4), _moved(what, s.layer, below, "below"), _moved(what, s.layer, above, "above"), gap or near)
        if key not in done:
            done[key] = line_params(what, *key)
        p = done[key]
        z.append(p.z0); delay.append(math.sqrt(p.L[0, 0] * p.C[0, 0]) * s.length * 1e-3); cuts_of.append(key); cond.append(s.note)
    z = np.array(z)
    seg = np.array([[p[:2] for p in s.points] for s in path.sections])
    zz = np.array([np.mean([p[2] for p in s.points]) for s in path.sections])
    wide = np.array([width or s.width if s.line else s.width for s in path.sections])
    x = path.positions
    lines = np.array([s.line is not None for s in path.sections])
    length = np.diff(x)
    mean = float((z[lines] * length[lines]).sum() / length[lines].sum())
    main = max(done, key=lambda k: sum(q for q, c in zip(length, cuts_of) if c == k))
    old = next(s.line for s in path.sections if s.line and (s.width, s.layer) == (w0, layer))
    p = done[main]
    f = np.geomspace(1e6, 6e9, 120)
    z_f = abs(z_gamma(p, f)[0])
    around = np.array([0.5, 0.65, 0.8, 1.0, 1.25, 1.6, 2.2])
    ws = np.unique(np.round(main[1] * around, 4))
    zw = np.array([line_params(what, main[0], w, *main[2:]).z0 for w in ws if w >= 0.05])
    ws = ws[ws >= 0.05]
    fit = float(np.interp(target, zw[::-1], ws[::-1])) if zw.min() < target < zw.max() else None
    # cuts through the field, spread along the trace
    steps = np.linspace(0, x[-1] * 0.9999, cuts)
    idx = np.minimum(np.searchsorted(x, steps, side="right") - 1, len(z) - 1)
    idx = [i for i in idx if cuts_of[i]]
    sections, which, centre, across, labels = [], [], [], [], []
    for n, i in zip(steps, idx):
        k = cuts_of[i]
        if k not in cutdone:
            cutdone[k] = len(sections)
            sections.append(field_section(what, *k))
        a, b = seg[i]
        d = (b - a) / max(np.linalg.norm(b - a), 1e-9)
        which.append(cutdone[k]); centre.append((a + b) / 2); across.append((-d[1], d[0]))
        labels.append(f"{x[i]:.1f} mm from {path.start}, {z[i]:.1f} Ω")
    off = abs(z[lines] - target) > 0.1 * target
    warn = list(path.warnings)
    if changed:
        warn.insert(0, "You are looking at a try-out. The board file is not changed. Make the change in KiCad when you like the result.")
    lo, hi = float(min(z[lines].min(), target)), float(max(z[lines].max(), target))
    res = Result(
        "Live trace impedance",
        summary=[("Impedance", f"{p.z0:.1f} Ω"), ("On the board now", f"{old.z0:.1f} Ω"),
                 ("Width", f"{main[1]:.3f} mm"), ("Gap to ground beside it", f"{main[4]:.2f} mm" if main[4] else "no copper close by"),
                 ("Height to the plane", f"{min(r[0] for r in main[2:4] if r):.3f} mm"),
                 ("Average along the trace", f"{mean:.1f} Ω"), (f"Width for {target:g} Ω", f"{fit:.3f} mm" if fit else "outside the range tried"),
                 ("More than 10 % off target", f"{length[lines][off].sum():.1f} of {length[lines].sum():.1f} mm"),
                 ("Delay", f"{sum(delay) * 1e12:.0f} ps")],
        plots=[Plot("Impedance along the trace", "Distance (mm)", "Impedance (Ω)",
                    [("impedance", np.repeat(x, 2)[1:-1], np.repeat(z, 2))], hlines=[(f"target {target:g} Ω", target)]),
               Plot("Impedance against width", "Width (mm)", "Impedance (Ω)", [("Z0", ws, zw)], hlines=[(f"target {target:g} Ω", target)]),
               Plot("Impedance over frequency", "Frequency (Hz)", "Impedance (Ω)", [("|Z0|", f, z_f)], logx=True)],
        maps=[LineMap(f"Impedance along {net}", "Ω", seg, zz, z, wide, cmap="viridis", vmin=lo - 1, vmax=hi + 1),
              SliceMap(f"Electric field around {net}", "V/m for 1 V", sections, np.array(which), np.array(centre), np.array(across), labels,
                       len(which) // 2)],
        warnings=warn, data={"z0": p.z0, "z": z, "x": x, "drawn": (w0, g0, h0, layer), "fit": fit})
    cut = res.maps[1]
    res.data["cursor"] = {cut.title: (0, np.array([x[i] + length[i] / 2 for i in idx]))}
    return res


# ---- reflections -----------------------------------------------------------

def _why(a, b, za, zb):
    """What changes between two neighbouring sections, in words."""
    if b.kind == "via" or a.kind == "via":
        return "via to another layer"
    if a.note != b.note:
        return b.note or f"end of the {a.note}"
    if abs(a.width - b.width) > 1e-4:
        return f"trace goes from {a.width:g} to {b.width:g} mm wide"
    if a.layer != b.layer:
        return f"moves from {a.layer} to {b.layer}"
    ga, gb = a.around[2] or 99, b.around[2] or 99
    if abs(ga - gb) > 1e-3:
        return "ground beside the trace gets " + ("closer" if gb < ga else "further away")
    return "distance to the plane changes"


def reflection_points(path, zs, zl, least=0.01):
    """[(distance mm, x, y, reflection, reason)] from the shape of the net, strongest first."""
    z = [s.line.z0 if s.line else math.sqrt(s.L / s.C) for s in path.sections]
    x = path.positions
    out = []
    secs = path.sections
    out.append((0.0, *secs[0].points[0][:2], (z[0] - zs) / (z[0] + zs), f"driver of {zs:g} Ω meets a {z[0]:.0f} Ω trace"))
    for i in range(1, len(secs)):
        g = (z[i] - z[i - 1]) / (z[i] + z[i - 1])
        out.append((x[i], *secs[i].points[0][:2], g, _why(secs[i - 1], secs[i], z[i - 1], z[i]) + f", {z[i - 1]:.0f} to {z[i]:.0f} Ω"))
    load = "open end" if zl > 1e4 else f"{zl:g} Ω load"
    out.append((x[-1], *secs[-1].points[1][:2], (zl - z[-1]) / (zl + z[-1]), f"{z[-1]:.0f} Ω trace meets the {load}"))
    return sorted((q for q in out if abs(q[3]) >= least), key=lambda q: -abs(q[3]))


def pulse_echo(f, s11, delay, length, points=500):
    """What a short pulse sent into the net gets back, against distance along the net."""
    top = f[-1]
    grid = np.linspace(0, top, 2 * len(f))
    s = np.interp(grid, f, s11.real) + 1j * np.interp(grid, f, s11.imag)
    s *= np.exp(-(grid / (0.45 * top)) ** 2)
    n = 16 * len(grid)
    dt = 1 / (2 * top) * (len(grid) - 1) * 2 / n
    h = np.fft.irfft(s, n)
    p = np.fft.irfft(np.exp(-(grid / (0.45 * top)) ** 2), n)
    t = np.arange(n) * dt
    d = t * length / (2 * delay)
    keep = d < 1.6 * length
    pick = np.unique(np.linspace(0, keep.sum() - 1, points).astype(int))
    return d[pick], h[pick] / p.max()


def reflections(board: Board, net, start, end, folder, say=None, zs=50.0, zl=1e6, fmax=6e9, margin=4.0) -> Result:
    from .fullwave import run_board
    path = net_path(board, net, start, end, step=0.25)
    causes = reflection_points(path, zs, zl)
    full = run_board(board, [(net, start, end)], folder, say, fmax=fmax, margin=margin, r_port=zs, r_load=zl)
    f, s11 = full.data["f"], full.data["s"][0]
    v, i = drive(path, f, zs, zl)
    zin = v[0] / i[0]
    line = (zin - zs) / (zin + zs)
    d, echo = pulse_echo(f, s11, path.delay, path.length)
    d2, model = pulse_echo(f, line, path.delay, path.length)
    movie = full.maps[0]
    movie.title = "Wave on the board, with its reflection"
    res = 0.53 / (0.45 * fmax) * path.length / path.delay / 2         # width of the pulse at half its height
    big = causes[0] if causes else None
    rows = [[f"{q[0]:.1f}", f"{q[1]:.1f}, {-q[2]:.1f}", f"{q[3] * 100:+.0f} %", q[4]] for q in causes[:20]]
    marks = [(q[1], q[2], f"{q[3] * 100:+.0f} %") for q in causes[:4]]
    size = np.zeros(len(path.sections))
    x = path.positions
    for q in causes:
        size = np.maximum(size, abs(q[3]) * 100 * np.exp(-((x[1:] + x[:-1]) / 2 - q[0]) ** 2 / (2 * 0.6 ** 2)))
    where = PathMap("Where the signal reflects", "% sent back", np.array([s.points for s in path.sections], float), size,
                    np.array([max(s.width / 2, 0.1) for s in path.sections]), cmap="inferno", vmin=0, vmax=max(float(size.max()), 1.0), marks=marks)
    k = int(np.argmin(abs(f - fmax / 2)))
    warn = [f"A pulse of this bandwidth can tell two reflections apart when they are more than about {res:.1f} mm from each other. "
            "The table lists them all, from the shape of the net."] + path.warnings
    return Result(
        "Reflections (openEMS)",
        summary=[("Path", f"{start} to {end}"), ("Strongest reflection", f"{abs(big[3]) * 100:.0f} % at {big[0]:.1f} mm" if big else "none above 1 %"),
                 ("Why", big[4] if big else "the net is well matched"),
                 ("Power sent back at " + eng(f[k], "Hz"), f"{abs(s11[k]) ** 2 * 100:.0f} %"), ("One way delay", f"{path.delay * 1e12:.0f} ps")],
        table=(["Distance (mm)", "Place x, y (mm)", "Reflected", "Why"], rows),
        plots=[Plot("Echo of a short pulse against distance", "Distance from the driver (mm)", "Reflected (%)",
                    [("openEMS", d, echo * 100), ("line model", d2, model * 100)]), *full.plots],
        maps=[movie, where, *full.maps[1:]], warnings=warn, data={**full.data, "causes": causes, "echo": (d, echo, model), "path": path})
