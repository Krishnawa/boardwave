"""How the heat of the parts spreads through the copper, and how hot everything gets.

Every copper layer is a sheet of cells. Heat runs sideways through copper and FR-4, up and down
through the FR-4 and the via barrels, and leaves both faces to the air.
"""
from __future__ import annotations

import math

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla
import shapely

from .board import Board
from .parts import TYPE_NAMES, heat, over_rating, review
from .power import PLATING
from .result import MapLayer, Plot, Result, eng

K_CU, K_FR4, K_FR4_Z = 390.0, 0.8, 0.3      # W/(m K): copper, FR-4 along the board, FR-4 through it
CV_CU, CV_FR4 = 3.45e6, 2.1e6               # J/(m3 K)
AIR = {"Still air": 10.0, "Gentle fan": 25.0, "Strong fan": 50.0}   # W/(m2 K), radiation included


def solve_board(board: Board, sources, ambient=25.0, h=10.0, frames=40, max_cells=9000):
    """sources: [(layer name, [polygons], watts)]. Returns x, y, {layer: [frames, iy, ix]}, times. The last frame is the settled state."""
    x0, y0, x1, y1 = board.outline.bounds
    cell = max(math.sqrt((x1 - x0) * (y1 - y0) / max_cells), 0.2)
    nx, ny = max(2, math.ceil((x1 - x0) / cell)), max(2, math.ceil((y1 - y0) / cell))
    x, y = x0 + (np.arange(nx) + 0.5) * (x1 - x0) / nx, y0 + (np.arange(ny) + 0.5) * (y1 - y0) / ny
    dx, dy = (x1 - x0) / nx * 1e-3, (y1 - y0) / ny * 1e-3
    gx, gy = np.meshgrid(x, y)
    on = shapely.contains_xy(board.outline, gx, gy)
    ids = np.full(on.shape, -1); ids[on] = np.arange(on.sum())
    n, nl = int(on.sum()), len(board.copper)
    area = dx * dy
    sub = (np.arange(3) + 0.5) / 3 - 0.5
    fx, fy = np.meshgrid((x[:, None] + sub * dx * 1e3).ravel(), (y[:, None] + sub * dy * 1e3).ravel())
    rows, cols, vals = [], [], []
    cap = np.zeros(n * nl)
    diag = np.zeros(n * nl)

    def link(i, j, g):
        rows.extend([i, j, i, j]); cols.extend([i, j, j, i]); vals.extend([g, g, -g, -g])

    gaps = [upper.z0 - lower.z1 for upper, lower in zip(board.copper, board.copper[1:])]
    for k, c in enumerate(board.copper):
        g = shapely.unary_union([board.net_copper(net, c.name) for net in {*board.nets, ""}])
        shapely.prepare(g)
        cover = shapely.contains_xy(g, fx, fy).reshape(ny, 3, nx, 3).mean((1, 3)) if not g.is_empty else np.zeros(on.shape)
        fr4 = ((gaps[k - 1] if k else 0) + (gaps[k] if k < nl - 1 else 0)) / 2 * 1e-3
        cu = c.thickness * 1e-3
        sheet = K_CU * cu * cover + K_FR4 * fr4                    # W/K per square
        cap[k * n:(k + 1) * n] = ((CV_CU * cu * cover + CV_FR4 * fr4) * area)[on]
        for a, b, sa, sb, ratio in ((ids[:, :-1], ids[:, 1:], sheet[:, :-1], sheet[:, 1:], dy / dx),
                                    (ids[:-1], ids[1:], sheet[:-1], sheet[1:], dx / dy)):
            ok = (a >= 0) & (b >= 0)
            link(a[ok] + k * n, b[ok] + k * n, (2 * sa * sb / (sa + sb))[ok] * ratio)
        if k < nl - 1:
            every = np.arange(n)
            link(every + k * n, every + (k + 1) * n, np.full(n, K_FR4_Z * area / (gaps[k] * 1e-3)))
    cell_of = lambda px, py: ids[min(max(int((py - y0) / (y1 - y0) * ny), 0), ny - 1), min(max(int((px - x0) / (x1 - x0) * nx), 0), nx - 1)]
    barrels = [(v.x, v.y, v.drill, v.layers) for v in board.vias] + [(p.x, p.y, p.drill, p.layers) for p in board.pads if p.drill and len(p.layers) > 1]
    at, amount = [], []
    for vx, vy, drill, lays in barrels:
        q = cell_of(vx, vy)
        if q < 0:
            continue
        a, b = board.layer_index[lays[0]], board.layer_index[lays[-1]]
        for k in range(a, b):
            at.append((q + k * n, q + (k + 1) * n)); amount.append(K_CU * math.pi * (drill + PLATING) * PLATING * 1e-6 / (gaps[k] * 1e-3))
    if at:
        at = np.array(at)
        link(at[:, 0], at[:, 1], np.array(amount))
    diag[:n] += h * area                                             # top face
    diag[(nl - 1) * n:] += h * area                                  # bottom face
    heat_in = np.zeros(n * nl)
    for name, shapes, watts in sources:
        k = board.layer_index[name]
        share = np.zeros(on.shape)
        for s in shapes:
            sel = shapely.contains_xy(s, gx, gy) & on
            if sel.any():
                share[sel] += s.area / sel.sum()
            elif cell_of(s.centroid.x, s.centroid.y) >= 0:
                share[ids == cell_of(s.centroid.x, s.centroid.y)] += s.area
        if share.sum() <= 0:                                          # pads hang over the edge
            share[np.unravel_index(np.argmin(np.where(on, np.hypot(gx - shapes[0].centroid.x, gy - shapes[0].centroid.y), np.inf)), on.shape)] = 1
        heat_in[k * n:(k + 1) * n] += watts * (share / share.sum())[on]
    kmat = sp.csr_matrix((np.concatenate(vals), (np.concatenate(rows), np.concatenate(cols))), (n * nl, n * nl)) + sp.diags(diag)
    settled = spla.spsolve(kmat.tocsc(), heat_in)
    tau = cap.sum() / diag.sum()
    steps = max(frames - 1, 1)
    dt = 4 * tau / steps
    lu = spla.splu((kmat + sp.diags(cap / dt)).tocsc())
    t, hist = np.zeros(n * nl), [np.zeros(n * nl)]
    for _ in range(steps - 1):
        t = lu.solve(heat_in + cap / dt * t)
        hist.append(t)
    hist.append(settled)
    hist = np.array(hist)
    out = {}
    for k, c in enumerate(board.copper):
        v = np.full((len(hist), *on.shape), np.nan)
        v[:, on] = ambient + hist[:, k * n:(k + 1) * n]
        out[c.name] = v
    return x, y, out, np.arange(len(hist)) * dt


def _clock(s):
    return f"{s:.0f} s" if s < 120 else f"{s / 60:.1f} min"


def thermal(board: Board, ambient=25.0, air="Still air", extra=None, own=None) -> Result:
    """Heat map from the parts' BW_ fields. extra: {reference: watts} overrides a part."""
    extra = dict(extra or {})
    h = AIR.get(air, air)
    rows = [r for r in review(board, own) if r.kind != "NONE" or r.component.ref in extra]
    unknown = set(extra) - {r.component.ref for r in rows}
    if unknown:
        raise ValueError(f"There is no part called {', '.join(sorted(unknown))} on this board")
    sources, hot, missing, guessed = [], [], [], []
    for r in rows:
        ref = r.component.ref
        watts, need, how = (extra[ref], [], "typed in") if ref in extra else heat(r)
        if watts is None:
            missing.append((ref, r.kind, need))
        elif watts > 0:
            hot.append((r, watts, how))
            sources.append((r.component.layer, [p.shape for p in r.component.pads], watts))
            if any(k in r.guess for k in ("BW_Vf", "BW_VceSat", "BW_Vin", "BW_Vout", "BW_Vdd", "BW_Efficiency", "BW_ESR")) and how not in ("typed in", "BW_Power", "I²R", "V²/R"):
                guessed.append(ref)
    if not sources:
        need = "; ".join(f"{ref} ({TYPE_NAMES[k].lower()}) needs {', '.join(n)}" for ref, k, n in missing[:6])
        raise ValueError("No part has enough data to work out its heat yet. Press Part data to fill it in, or write a heat "
                         f"in watts under 'Heat by hand', for example U1=0.5.\n\n{need}")
    x, y, maps, times = solve_board(board, sources, ambient, h)
    peak = max(float(np.nanmax(v[-1])) for v in maps.values())
    table, worst, warn = [], None, []
    for r, watts, how in hot:
        c = r.component
        final = maps[c.layer][-1]
        spots = [final[np.argmin(abs(y - p.y)), np.argmin(abs(x - p.x))] for p in c.pads]
        under = float(np.nanmax(spots)) if np.isfinite(spots).any() else peak
        jc = _float(r.get("BW_RthJC"))
        inside = under + watts * jc if jc is not None else None
        limit = _float(r.get("BW_TjMax"))
        table.append([c.ref, TYPE_NAMES[r.kind], eng(watts, "W"), f"{under:.0f}", f"{inside:.0f}" if inside else "?",
                      f"{limit:g}" if limit else "?", how])
        shown = inside if inside is not None else under
        if worst is None or shown > worst[1]:
            worst = (c.ref, shown)
        if limit and shown > limit:
            warn.append(f"{c.ref} reaches {shown:.0f} °C, above its limit of {limit:g} °C.")
        over = over_rating(r, watts)
        if over and over > 1:
            source = "its rating" if "BW_PowerRating" in r.given else "the usual rating for its size"
            warn.append(f"{c.ref} turns {eng(watts, 'W')} into heat, {over:.1f} times {source} of {r.get('BW_PowerRating')} W. "
                        "Use a bigger resistor or share the heat between several.")
    order = np.argsort([-float(t[4] if t[4] != "?" else t[3]) for t in table])
    table = [table[i] for i in order]
    if missing:
        warn.append(f"{len(missing)} parts are left out because their data is missing: {', '.join(m[0] for m in missing[:12])}"
                    f"{' and more' if len(missing) > 12 else ''}. Press Part data to fill them in.")
    if guessed:
        warn.append(f"The heat of {', '.join(guessed[:12])} uses guessed values. Check them under Part data.")
    warn.append("The board is taken as flat in open air. A closed case makes everything hotter, and heatsinks are not included.")
    total = sum(s[2] for s in sources)
    labels = ["switched on"] + [f"after {_clock(t)}" for t in times[1:-1]] + ["settled"]
    outer = [board.copper[0].name, *[c.name for c in board.copper[1:]]]
    z = {c.name: c.z1 if i == 0 else c.z0 for i, c in enumerate(board.copper)}
    curve = [(r.component.ref, times, maps[r.component.layer][:, np.argmin(abs(y - r.component.pads[0].y)), np.argmin(abs(x - r.component.pads[0].x))])
             for r, _, _ in sorted(hot, key=lambda q: -q[1])[:6]]
    return Result(
        "Heat and temperature",
        summary=[("Hottest part", f"{worst[0]}, about {worst[1]:.0f} °C inside"), ("Hottest spot on the board", f"{peak:.0f} °C"),
                 ("Total heat", eng(total, "W")), ("Air around the board", f"{ambient:g} °C, {str(air).lower()}"),
                 ("Time to settle", f"about {_clock(times[-1])}")],
        table=(["Part", "Type", "Heat", "Board under it (°C)", "Inside (°C)", "Limit (°C)", "Worked out from"], table),
        plots=[Plot("Warming up", "Time (min)", "Board temperature (°C)", [(n, t / 60, v) for n, t, v in curve]),
               Plot("Heat by part", "Part number in the table", "Heat (W)",
                    [("heat", np.arange(1, len(table) + 1), np.array([next(w for r, w, _ in hot if r.component.ref == t[0]) for t in table]))])],
        maps=[MapLayer(f"Temperature, {l}", "°C", x, y, maps[l], z[l], "inferno", vmin=ambient, vmax=peak, labels=labels) for l in outer],
        warnings=warn, data={"peak": peak, "total": total, "maps": maps, "times": times, "parts": {t[0]: t for t in table},
                             "sources": [(r.component.ref, w) for r, w, _ in hot],
                             "cursor": {f"Temperature, {l}": (0, np.asarray(times) / 60) for l in outer}})


def _float(s):
    try:
        return float(str(s).replace(",", "."))
    except ValueError:
        return None
