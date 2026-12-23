"""DC drop and current density, supply impedance with capacitors, filters, ground bounce."""
from __future__ import annotations

import math
import re

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import shapely
from scipy.sparse.csgraph import connected_components

from .board import Board
from .parts import detect, number, value_of
from .result import MapLayer, PathMap, Plot, Result, eng
from .tline import EPS0, MU0, RHO_CU

PLATING = 0.025             # mm, via barrel wall


# ---- DC ----------------------------------------------------------------

def _raster(geom, x, y, sub=4):
    """Copper coverage of each cell, and of the half-cell pairs between neighbours along x and y."""
    h = x[1] - x[0]
    off = ((np.arange(sub) + 0.5) / sub - 0.5) * h
    shapely.prepare(geom)
    gx, gy = np.meshgrid((x[:, None] + off).ravel(), (y[:, None] + off).ravel())
    fine = shapely.contains_xy(geom, gx, gy).reshape(len(y), sub, len(x), sub).astype(float)
    half = sub // 2
    right, left = fine[..., half:].mean((1, 3)), fine[..., :half].mean((1, 3))
    up, down = fine[:, half:].mean((1, 3)), fine[:, :half].mean((1, 3))
    return fine.mean((1, 3)), (right[:, :-1] + left[:, 1:]) / 2, (up[:-1] + down[1:]) / 2


def dc_solve(board: Board, net, sources, sinks, cell=None, temp=25.0, max_cells=250_000):
    """Sheet model of one net. sources: {pad: volts}. sinks: {pad: amps drawn}."""
    rho = RHO_CU * (1 + 0.00393 * (temp - 20))
    copper = {c.name: board.net_copper(net, c.name) for c in board.copper}
    copper = {k: g for k, g in copper.items() if not g.is_empty}
    if not copper:
        raise ValueError(f"Net {net} has no copper")
    x0, y0, x1, y1 = shapely.unary_union(list(copper.values())).bounds
    widths = [t.width for t in board.tracks if t.net == net]
    if cell is None:
        cell = min(widths + [0.5]) / 4
        cell = max(cell, math.sqrt((x1 - x0) * (y1 - y0) * len(copper) / max_cells), 0.02)
    x = np.arange(x0 + cell / 2, x1 + cell, cell)
    y = np.arange(y0 + cell / 2, y1 + cell, cell)
    nid, n, frac, link = {}, 0, {}, {}
    rows, cols, vals = [], [], []
    for name, g in copper.items():
        fr, ex, ey = _raster(g, x, y)
        ids = np.full(fr.shape, -1)
        on = fr > 0
        ids[on] = np.arange(n, n + on.sum())
        n += on.sum()
        nid[name], frac[name], link[name] = ids, fr, (ey, ex)
        sheet = board.layer(name).thickness * 1e-3 / rho
        for ax in (0, 1):
            a = ids[:, :-1] if ax else ids[:-1]
            b = ids[:, 1:] if ax else ids[1:]
            cover = link[name][ax]
            ok = (a >= 0) & (b >= 0) & (cover > 0)
            gg = sheet * cover[ok]
            i, j = a[ok], b[ok]
            rows += [i, j, i, j]; cols += [i, j, j, i]; vals += [gg, gg, -gg, -gg]

    def cells(name, shape):
        gx, gy = np.meshgrid(x, y)
        sel = shapely.contains_xy(shape, gx, gy) & (nid[name] >= 0)
        if not sel.any():
            c = shape.centroid
            j, i = np.argmin(abs(y - c.y)), np.argmin(abs(x - c.x))
            sel[j, i] = nid[name][j, i] >= 0
        return nid[name][sel]

    def tie(l0, l1, shape, g):
        a, b = cells(l0, shape), cells(l1, shape)
        if not len(a) or not len(b):
            return
        m = min(len(a), len(b))
        i, j = a[np.linspace(0, len(a) - 1, m).astype(int)], b[np.linspace(0, len(b) - 1, m).astype(int)]
        gg = np.full(m, g / m)
        rows.extend([i, j, i, j]); cols.extend([i, j, j, i]); vals.extend([gg, gg, -gg, -gg])

    barrels = [(v.x, v.y, v.drill, v.layers) for v in board.vias if v.net == net]
    barrels += [(p.x, p.y, p.drill, p.layers) for p in board.pads_of(net) if p.drill and len(p.layers) > 1]
    from shapely.geometry import Point
    for vx, vy, drill, lays in barrels:
        lays = [l for l in lays if l in copper]
        for l0, l1 in zip(lays, lays[1:]):
            area = math.pi * (drill + PLATING) * PLATING * 1e-6
            dz = max(board.layer(l0).z0 - board.layer(l1).z1, 0.05) * 1e-3
            tie(l0, l1, Point(vx, vy).buffer(drill / 2 + PLATING), area / (rho * dz))
    k = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), (n, n))

    def pad_nodes(name):
        same = [p for p in board.pads if p.name == name]    # a tab often shares its pin's number
        if not same:
            board.find_pad(name)
        if same[0].net != net:
            raise ValueError(f"Pad {name} is on net {same[0].net or 'none'}, not {net}")
        return np.unique(np.concatenate([cells(l, p.shape) for p in same for l in p.layers if l in copper]))

    fixed_v = np.full(n, np.nan)
    for pad, volts in sources.items():
        fixed_v[pad_nodes(pad)] = volts
    inj = np.zeros(n)
    sink_nodes = {pad: pad_nodes(pad) for pad in sinks}
    _, lab = connected_components(k, directed=False)
    live = np.isin(lab, np.unique(lab[~np.isnan(fixed_v)]))
    for pad, amps in sinks.items():
        nodes = sink_nodes[pad][live[sink_nodes[pad]]]
        if not len(nodes):
            raise ValueError(f"{pad} is not connected by copper to any source on {net}")
        inj[nodes] -= amps / len(nodes)
    fixed = ~np.isnan(fixed_v)
    free = live & ~fixed
    v = np.where(fixed, fixed_v, np.nan)
    rhs = inj[free] - k[free][:, fixed] @ fixed_v[fixed]
    v[free] = spla.spsolve(k[free][:, free].tocsc(), rhs, permc_spec="COLAMD")
    vmaps, jmaps, loss = {}, {}, 0.0
    for name, ids in nid.items():
        vm = np.full(ids.shape, np.nan)
        vm[ids >= 0] = v[ids[ids >= 0]]
        t = board.layer(name).thickness
        sheet = t * 1e-3 / rho
        fr = frac[name]
        jx, jy = np.zeros_like(vm), np.zeros_like(vm)
        for ax, tgt in ((1, jx), (0, jy)):
            d = np.diff(vm, axis=ax)
            cur = np.nan_to_num(-d * sheet * link[name][ax])
            loss += np.nansum(np.nan_to_num(d) * -cur)
            if ax:
                tgt[:, :-1] += cur / 2; tgt[:, 1:] += cur / 2
            else:
                tgt[:-1] += cur / 2; tgt[1:] += cur / 2
        j = np.hypot(jx, jy) / (cell * t)            # A per mm2 of copper cross-section
        j[(fr < 0.5) | np.isnan(vm)] = np.nan
        vmaps[name], jmaps[name] = vm, j
    drops = {pad: float(np.nanmean(v[nodes])) for pad, nodes in sink_nodes.items()}
    return x, y, vmaps, jmaps, drops, loss


def _limit_current_density(j):
    return float(np.nanpercentile(j, 99.5)) if np.isfinite(j).any() else 1.0


def dc_drop(board: Board, net, source, loads, volts=3.3, ret=None, ret_source=None, ret_loads=None,
            temp=25.0) -> Result:
    """loads: {pad: amps}. The return net is solved too when its pads are given."""
    if not loads or sum(loads.values()) <= 0:
        raise ValueError("Give at least one load pad and its current")
    x, y, vm, jm, at, loss = dc_solve(board, net, {source: volts}, loads, temp=temp)
    total = sum(loads.values())
    worst = min(at, key=at.get)
    drop = volts - at[worst]
    res = Result("DC voltage drop and current density")
    rows = [[p, f"{loads[p]:g}", f"{at[p]:.4f}", f"{(volts - at[p]) * 1e3:.1f}"] for p in at]
    peak = {l: _limit_current_density(j) for l, j in jm.items()}
    hot = max(peak, key=peak.get)
    raw = max(float(np.nanmax(j)) for j in jm.values() if np.isfinite(j).any())
    res.summary = [("Lowest load voltage", f"{at[worst]:.4f} V at {worst}"), ("Drop on supply net", f"{drop * 1e3:.1f} mV"),
                   ("Supply path resistance", f"{drop / total * 1e3:.2f} mΩ"),
                   ("Power lost in supply copper", eng(loss, "W")),
                   ("Busiest layer", f"{hot}, {peak[hot]:.0f} A/mm²")]
    order = sorted(vm, key=lambda l: -np.isfinite(vm[l]).sum())
    for l in order:
        res.maps.append(MapLayer(f"Voltage on {net}, {l}", "V", x, y, vm[l], board.layer(l).z1, "viridis",
                                 vmin=at[worst], vmax=volts))
    for l in order:
        res.maps.append(MapLayer(f"Current density on {net}, {l}", "A/mm²", x, y, jm[l], board.layer(l).z1, "inferno",
                                 vmin=0, vmax=peak[l]))
    res.data = {"drop": drop, "resistance": drop / total, "loss": loss, "at": at, "peak_j": raw}
    if ret and ret_source and ret_loads:
        gx, gy, gv, gj, gat, gl = dc_solve(board, ret, {ret_source: 0.0}, {p: -a for p, a in ret_loads.items()}, temp=temp)
        rise = max(gat.values())
        res.summary += [("Rise on return net", f"{rise * 1e3:.1f} mV"),
                        ("Total drop at the load", f"{(drop + rise) * 1e3:.1f} mV ({(drop + rise) / volts * 100:.2f} %)")]
        res.maps += [MapLayer(f"Voltage on {ret}, {l}", "V", gx, gy, gv[l], board.layer(l).z1, "viridis", vmin=0, vmax=rise)
                     for l in gv]
        res.data["return_rise"] = rise
    res.table = (["Load pad", "Current (A)", "Voltage (V)", "Drop (mV)"], rows)
    if peak[hot] > 35:
        res.warnings.append(f"Current density on {hot} is above 35 A/mm², a common limit for outer layers. "
                            "Check heating, or widen the narrow copper.")
    return res


# ---- capacitors --------------------------------------------------------

#              ESL (H), ESR floor (ohm)
PACKAGES = {"0201": (0.25e-9, 0.02), "0402": (0.35e-9, 0.015), "0603": (0.5e-9, 0.01), "0805": (0.6e-9, 0.006),
            "1206": (0.9e-9, 0.005), "1210": (0.9e-9, 0.004)}


def parse_value(text):
    """'4u7', '100nF', '0.1uF' -> farads (None when it is not a capacitance)."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*([pnuµm])(\d*)\s*F?", text or "", re.I)
    if not m:
        return None
    num = m[1] + ("." + m[3] if m[3] and "." not in m[1] else "")
    return float(num) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}[m[2].lower()]


def mount_inductance(board: Board, pad):
    """From a pad to the plane of its own net: track to the nearest via, and the via."""
    if pad.drill:
        return 0.0
    near = min((math.dist((pad.x, pad.y), (v.x, v.y)) for v in board.vias if v.net == pad.net), default=0.0)
    plane = next((board.layer(z[1]) for z in board.zones if z[0] == pad.net), None)
    depth = max(abs(board.layer(pad.layers[0]).z0 - plane.z1) if plane else 0.2, 0.1)
    return 0.4e-9 * near + 0.2e-9 * depth * max(math.log(4 * depth / 0.3) + 1, 0.3)


def find_capacitors(board: Board, supply, ground):
    """Capacitors placed between two nets, with typical parasitics filled in."""
    out = []
    for c in board.components:
        if not {supply, ground} <= {p.net for p in c.pads} or detect(c)[0] != "C":
            continue
        value = value_of(c, "C")[0]
        if not value:
            continue
        size = next((s for s in PACKAGES if s in c.footprint), "0603")
        esl, esr = PACKAGES[size]
        mount = sum(mount_inductance(board, next(p for p in c.pads if p.net == net)) for net in (supply, ground))
        out.append({"ref": c.ref, "C": value, "ESR": number(c, "BW_ESR", max(esr, 0.02 * (1e-7 / value) ** 0.5)),
                    "ESL": number(c, "BW_ESL", esl * 1e9) * 1e-9, "Lmount": mount, "x": c.x, "y": c.y, "size": size, "on": True,
                    "pads": [next(p for p in c.pads if p.net == net) for net in (supply, ground)]})
    return out


def z_cap(c, f):
    w = 2j * np.pi * np.asarray(f, float)
    return c["ESR"] + w * (c["ESL"] + c.get("Lmount", 0.0)) + 1 / (w * c["C"])


def plane_pair(board: Board, supply, ground):
    """Largest facing area of the two nets: (polygon, spacing mm, er, layer height) or None."""
    best = None
    for a in (z for z in board.zones if z[0] == supply):
        for b in (z for z in board.zones if z[0] == ground):
            la, lb = board.layer(a[1]), board.layer(b[1])
            if la.name == lb.name or abs(board.layer_index[la.name] - board.layer_index[lb.name]) != 1:
                continue
            area = a[2].intersection(b[2])
            d = max(la.z0 - lb.z1, lb.z0 - la.z1)
            if best is None or area.area / d > best[0].area / best[1]:
                mid = (la.z0 + lb.z0) / 2
                er = min(board.dielectrics, key=lambda q: abs((q.z0 + q.z1) / 2 - mid))
                best = (area, d, er, max(la.z1, lb.z1))
    return best


def pdn(board: Board, supply, ground, load_at, vrm_at, caps=None, volts=3.3, ripple=0.05, step_amps=1.0,
        vrm_r=0.01, vrm_l=10e-9, fmin=1e4, fmax=1e9, points=140, cell=None) -> Result:
    """Supply impedance seen at the load, with the plane pair as a 2D grid."""
    caps = find_capacitors(board, supply, ground) if caps is None else caps
    active = [c for c in caps if c.get("on", True)]
    pair = plane_pair(board, supply, ground)
    if not pair:
        raise ValueError(f"{supply} and {ground} have no facing copper zones on neighbouring layers")
    area, d, diel, z = pair
    x0, y0, x1, y1 = area.bounds
    cell = cell or max(1.0, math.sqrt(area.area / 2500))
    x, y = np.arange(x0 + cell / 2, x1, cell), np.arange(y0 + cell / 2, y1, cell)
    gx, gy = np.meshgrid(x, y)
    on = shapely.contains_xy(area, gx, gy)
    ids = np.full(on.shape, -1); ids[on] = np.arange(on.sum())
    n = int(on.sum())
    pts = np.c_[gx[on], gy[on]]
    node = lambda p: int(np.argmin(np.hypot(pts[:, 0] - p[0], pts[:, 1] - p[1])))
    ii, jj = [], []
    for a, b in ((ids[:, :-1], ids[:, 1:]), (ids[:-1], ids[1:])):
        ok = (a >= 0) & (b >= 0)
        ii.append(a[ok]); jj.append(b[ok])
    i, j = np.concatenate(ii), np.concatenate(jj)
    lap = sp.csr_matrix((np.concatenate([np.ones(len(i)), np.ones(len(i)), -np.ones(len(i)), -np.ones(len(i))]),
                         (np.concatenate([i, j, i, j]), np.concatenate([i, j, j, i]))), (n, n), dtype=complex)
    c_cell = EPS0 * diel.er * (cell * 1e-3) ** 2 / (d * 1e-3)
    f = np.geomspace(fmin, fmax, points)
    load, vrm = node(load_at), node(vrm_at)
    where = [node((c["x"], c["y"])) for c in active]
    t = board.copper[0].thickness * 1e-3

    def field(fr, with_caps=True):
        w = 2 * np.pi * fr
        rs = max(RHO_CU / t, math.sqrt(math.pi * fr * MU0 * RHO_CU))
        ys = 1 / (2 * rs + 1j * w * MU0 * d * 1e-3)
        diag = np.full(n, 1j * w * c_cell * (1 - 1j * diel.tand), complex)
        diag[vrm] += 1 / (vrm_r + 1j * w * vrm_l)
        if with_caps:
            for q, c in zip(where, active):
                diag[q] += 1 / z_cap(c, fr)
        rhs = np.zeros(n, complex); rhs[load] = 1.0
        return spla.spsolve((lap * ys + sp.diags(diag)).tocsc(), rhs)

    zf = np.array([field(q)[load] for q in f])
    bare = np.array([field(q, False)[load] for q in f])
    target = volts * ripple / step_amps
    bad = f[abs(zf) > target]
    fk = f[int(np.argmax(abs(zf) * (f > 1e6) * (f < fmax * 0.999)))]
    peaks = [k for k in range(1, points - 1) if abs(zf[k]) > abs(zf[k - 1]) and abs(zf[k]) > abs(zf[k + 1])]
    show = f[max(peaks, key=lambda k: abs(zf[k]))] if peaks else fk
    pick = np.unique(np.linspace(0, points - 1, 60).astype(int))
    solved = [field(f[k]) for k in pick]
    v = np.full((len(pick), *on.shape), np.nan)
    v[:, on] = np.abs(solved)
    names = [f"{eng(f[k], 'Hz')}" for k in pick]
    ztop = [abs(zf[k]) for k in pick]
    loops = _cap_loops(board, active, where, solved, f[pick], pts, z, load, vrm, vrm_r, vrm_l, names)
    noise = MapLayer("Plane noise for 1 A", "V", x, y, v, z, "inferno", log=True, vmin=max(min(ztop) / 3, max(ztop) / 1e4), vmax=max(ztop), labels=names)
    res = Result(
        "Supply impedance and capacitors",
        summary=[("Target impedance", f"{target * 1e3:.0f} mΩ"),
                 ("Meets target up to", eng(bad[0], "Hz") if len(bad) else f"{eng(fmax, 'Hz')} (whole range)"),
                 ("Plane capacitance", eng(c_cell * n, "F")), ("Capacitors used", f"{len(active)}"),
                 ("Main resonance", f"{eng(show, 'Hz')}, {abs(field(show)[load]) * 1e3:.0f} mΩ")],
        table=(["Part", "Value", "ESR (mΩ)", "ESL + mounting (nH)", "Self-resonance"],
               [[c["ref"], eng(c["C"], "F"), f"{c['ESR'] * 1e3:.0f}", f"{(c['ESL'] + c['Lmount']) * 1e9:.2f}",
                 eng(1 / (2 * np.pi * math.sqrt((c["ESL"] + c["Lmount"]) * c["C"])), "Hz")] for c in active]),
        plots=[Plot("Supply impedance at the load", "Frequency (Hz)", "|Z| (Ω)",
                    [("with capacitors", f, abs(zf)), ("without capacitors", f, abs(bare))],
                    logx=True, logy=True, hlines=[("target", target)]),
               Plot("Each capacitor on its own", "Frequency (Hz)", "|Z| (Ω)",
                    [(f"{c['ref']} {eng(c['C'], 'F')}", f, abs(z_cap(c, f))) for c in active[:8]], logx=True, logy=True)],
        maps=[loops, noise],
        warnings=["Ceramic capacitors lose capacitance with DC bias. Enter the value at your supply voltage."],
        data={"f": f, "z": zf, "bare": bare, "target": target, "caps": caps, "Cplane": c_cell * n,
              "cursor": {q.title: (0, f[pick]) for q in (loops, noise)}})
    if len(bad):
        res.warnings.insert(0, f"Impedance is above the target from {eng(bad[0], 'Hz')}.")
    return res


def _cap_loops(board, active, where, solved, freqs, pts, z, load, vrm, vrm_r, vrm_l, names):
    """Which part carries the load's current at each frequency: capacitor, vias, and the way across the plane."""
    points, values, radius, marks = [], [], [], []
    px, py = pts[load]
    top = board.thickness
    for q, c in zip(where, active):
        amps = np.array([abs(v[q] / z_cap(c, fr)) for v, fr in zip(solved, freqs)])
        a, b = c.get("pads") or (None, None)
        if a is None:
            continue
        up = a.layers[0] == board.copper[0].name
        zc = top + 0.4 if up else -0.4
        ends = []
        for p in (a, b):
            v = min((v for v in board.vias if v.net == p.net), key=lambda v: math.dist((p.x, p.y), (v.x, v.y)), default=p)
            ends.append(v)
            points += [((p.x, p.y, zc), (v.x, v.y, zc)), ((v.x, v.y, zc), (v.x, v.y, z))]
            radius += [0.18, 0.18]
        points += [((a.x, a.y, zc), (b.x, b.y, zc)), ((ends[0].x, ends[0].y, z), (px, py, z + 0.1))]
        radius += [0.35, 0.12]
        values += [amps] * 6
    amps = np.array([abs(v[vrm] / (vrm_r + 2j * np.pi * fr * vrm_l)) for v, fr in zip(solved, freqs)])
    vx, vy = pts[vrm]
    points += [((vx, vy, top + 0.6), (vx, vy, z)), ((vx, vy, z), (px, py, z + 0.1)), ((px, py, z), (px, py, top + 0.6))]
    radius += [0.35, 0.15, 0.35]
    values += [amps, amps, np.ones(len(freqs))]
    marks += [(px, py, "load"), (vx, vy, "regulator")]
    return PathMap("Current through each capacitor", "A for 1 A at the load", np.array(points, float), np.array(values).T, np.array(radius),
                   names, "inferno", 0.0, 1.0, marks)


# ---- filters -----------------------------------------------------------

def filter_response(kind="C", C=100e-9, L=1e-6, esr=0.02, esl=0.6e-9, dcr=0.1, cpar=2e-12, rs=50.0, rl=50.0,
                    f=None) -> Result:
    """Insertion loss of a shunt C, L-C or C-L-C (pi) filter with real part parasitics."""
    f = np.geomspace(1e4, 3e9, 500) if f is None else np.asarray(f, float)
    w = 2j * np.pi * f
    zc = lambda e: esr * (e > 0) + w * esl * (e > 0) + 1 / (w * C)
    zl = lambda e: 1 / (1 / (dcr * (e > 0) + w * L) + w * cpar * (e > 0))
    one, zero = np.ones_like(w), np.zeros_like(w)
    mat = lambda a, b, c, d: np.moveaxis(np.array([[a, b], [c, d]]), -1, 0)

    def loss(e):
        shunt, series = mat(one, zero, 1 / zc(e), one), mat(one, zl(e), zero, one)
        chain = {"C": [shunt], "LC": [series, shunt], "CLC": [shunt, series, shunt]}[kind]
        m = chain[0]
        for q in chain[1:]:
            m = m @ q
        a, b, c, d = m[:, 0, 0], m[:, 0, 1], m[:, 1, 0], m[:, 1, 1]
        return -20 * np.log10(abs((rs + rl) / (a * rl + b + c * rs * rl + d * rs)))

    real, ideal = loss(1), loss(0)
    best = int(np.argmax(real))
    over = f[real > 20]
    parts = {"C": "shunt capacitor", "LC": "series inductor and shunt capacitor", "CLC": "pi filter"}[kind]
    return Result(
        "Filter response",
        summary=[("Filter", parts), ("Best attenuation", f"{real[best]:.0f} dB at {eng(f[best], 'Hz')}"),
                 ("Capacitor self-resonance", eng(1 / (2 * np.pi * math.sqrt(esl * C)), "Hz") if esl else "none"),
                 ("More than 20 dB", f"{eng(over[0], 'Hz')} to {eng(over[-1], 'Hz')}" if len(over) else "never")],
        plots=[Plot("Insertion loss", "Frequency (Hz)", "Attenuation (dB)",
                    [("with parasitics", f, real), ("ideal parts", f, np.minimum(ideal, 120))], logx=True)],
        data={"f": f, "loss": real, "ideal": ideal})


# ---- ground bounce -----------------------------------------------------

def _bounce(l_total, outputs, load_c, volts, r_on, rise):
    """Chip ground and output voltage while `outputs` drivers pull low together."""
    ct, tr = outputs * load_c, rise / 0.8
    n = 6000
    t = np.linspace(0, max(8 * tr, 10 * r_on * load_c), n)
    dt = t[1]
    v, i = volts, 0.0
    vb, vl = np.zeros(n), np.zeros(n)
    vl[0] = v
    for k in range(1, n):
        g = max((1 - math.cos(math.pi * min(t[k] / tr, 1.0))) / 2, 1e-6) * outputs / r_on
        # implicit step: v' = -i/C, L i' = v - i/g
        i_new = (i + dt / l_total * v) / (1 + dt / (l_total * g) + dt * dt / (l_total * ct))
        vb[k] = l_total * (i_new - i) / dt
        v -= dt * i_new / ct
        i = i_new
        vl[k] = v
    return t, vb, vl


def _ground_paths(board, pads, ground, extra, l_package):
    """For each ground pad: (pad, inductance outside the package, [(via, share of its current)])."""
    plane = next((board.layer(z[1]) for z in board.zones if z[0] == ground), None)
    vias = [(v.x, v.y, v.drill) for v in board.vias if v.net == ground] + [(x, y, 0.3) for x, y in extra]
    out = []
    for p in pads:
        depth = max(abs(board.layer(p.layers[0]).z0 - plane.z1), 0.1) if plane else board.thickness
        barrel = lambda drill: 0.2e-9 * depth * max(math.log(4 * depth / drill) + 1, 0.3)
        if p.drill:                             # the pin itself goes down to the plane
            out.append((p, barrel(p.drill), [((p.x, p.y, p.drill), 1.0)], 0.0))
            continue
        if not vias:
            raise ValueError(f"No ground vias on {ground}")
        d = [(math.dist((p.x, p.y), v[:2]), v) for v in vias]
        least = min(d)[0]
        ways = [(1 / (0.4e-9 * q + barrel(v[2])), v) for q, v in d if q <= max(least, 2.0)]
        total = sum(w for w, _ in ways)
        out.append((p, 1 / total, [(v, w / total) for w, v in ways], least))
    return out, plane


def ground_bounce(board: Board, ref, ground=None, outputs=8, load_c=15e-12, volts=3.3, r_on=25.0, rise=1e-9,
                  l_package=3e-9, extra=()) -> Result:
    """Chip ground lifting when outputs switch low together. extra: [(x, y)] places to try another ground via."""
    ground = ground or board.guess_ground()
    comp = board.component(ref)
    pads = [p for p in comp.pads if p.net == ground]
    if not pads:
        raise ValueError(f"{ref} has no pad on {ground}")
    side = comp.layer
    paths, plane = _ground_paths(board, pads, ground, extra, l_package)
    parallel = lambda ps: 1 / sum(1 / (l_package + q[1]) for q in ps)
    lg = parallel(paths)
    run = lambda l, m=outputs: _bounce(l, m, load_c, volts, r_on, rise)
    t, vb, vl = run(lg)
    peak = float(vb.max())
    limit = 0.8
    counts = np.unique(np.round(np.linspace(1, max(outputs, 2) * 2, 8)).astype(int))
    peaks = [run(lg, int(m))[1].max() for m in counts]
    waves = [("chip ground", t * 1e9, vb), ("output pin", t * 1e9, vl)]
    summary = [("Peak bounce", f"{peak * 1e3:.0f} mV"), ("Ground path inductance", f"{lg * 1e9:.2f} nH"),
               ("Ground pins", f"{len(pads)}"), ("Outputs switching", f"{outputs}"),
               ("Margin to 0.8 V input low limit", f"{(limit - peak) * 1e3:.0f} mV")]
    if extra:
        old = parallel(_ground_paths(board, pads, ground, (), l_package)[0]) if any(v.net == ground for v in board.vias) else None
        if old:
            before = run(old)[1]
            waves.insert(1, ("chip ground without the added vias", t * 1e9, before))
            summary.insert(1, ("Before adding vias", f"{before.max() * 1e3:.0f} mV, so {(before.max() - peak) * 1e3:.0f} mV less now"))
    rows, points, share, radius = [], [], [], []
    top = side == board.copper[0].name
    zc = board.thickness + 0.12 if top else -0.12
    zp = (plane.z0 + plane.z1) / 2 if plane else 0.0
    for p, l_out, ways, near in paths:
        rows.append([p.name, f"{len(ways)}", f"{near:.1f}", f"{l_out * 1e9:.2f}"])
        rest = l_out / (l_out + l_package)      # part of the bounce that is left at the pad
        points.append(((comp.x, comp.y, zc + 0.5 * (1 if top else -1)), (p.x, p.y, zc))); share.append((1 + rest) / 2); radius.append(0.12)
        for (vx, vy, drill), w in ways:
            steps = np.linspace([p.x, p.y, zc], [vx, vy, zc], 5)
            ltr = 0.4e-9 * math.dist((p.x, p.y), (vx, vy))
            lv = l_out / w - ltr
            for k in range(4):
                points.append((steps[k], steps[k + 1])); radius.append(0.1 + 0.15 * w)
                share.append(rest * (1 - (k + 0.5) / 4 * ltr / (ltr + lv)))
            depth = np.linspace([vx, vy, zc], [vx, vy, zp], 5)
            for k in range(4):
                points.append((depth[k], depth[k + 1])); radius.append(max(drill / 2 + 0.05, 0.18))
                share.append(rest * lv / (ltr + lv) * (1 - (k + 0.5) / 4))
    stop = int(np.searchsorted(t, min(t[-1], t[int(np.argmax(vb))] * 5)))
    pick = np.linspace(0, stop - 1, 70).astype(int)
    m = PathMap("Ground path lifting", "V", np.array(points, float), np.outer(vb[pick], share), np.array(radius),
                [f"t = {t[k] * 1e9:.2f} ns" for k in pick], "inferno", min(0.0, float((vb[pick]).min())), peak,
                [(p.x, p.y, p.name) for p in pads[:8]] + [(x, y, "added via") for x, y in extra])
    worst = max(paths, key=lambda q: q[1])
    warn = ["Package inductance is an input (3 nH per pin by default). Take yours from the datasheet or IBIS file.",
            "Vias close to each other share some of their field, so a second via helps a little less than shown."]
    if not worst[0].drill and worst[3] > 1.0:
        warn.insert(0, f"{worst[0].name} is {worst[3]:.1f} mm from its nearest ground via. Moving a via next to it lowers the bounce most.")
    return Result(
        "Ground bounce", summary,
        table=(["Ground pad", "Vias used", "Distance to via (mm)", "Via and track (nH)"], rows),
        plots=[Plot("Chip ground against board ground", "Time (ns)", "Voltage (V)", waves, hlines=[("0.8 V limit", limit)]),
               Plot("Bounce against outputs switching together", "Outputs", "Peak bounce (mV)",
                    [("peak", counts, np.array(peaks) * 1e3)])],
        maps=[m], warnings=warn, data={"peak": peak, "L": lg, "t": t, "v": vb, "cursor": {m.title: (0, t[pick] * 1e9)}})
