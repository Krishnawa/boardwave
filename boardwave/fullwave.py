"""Full wave run of a region of the board: one or two nets with ports at their end pads."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

from .board import Board
from .fdtd import Model, estimate, launch, movie_files, read_frame, read_plane, simple_polys
from .netpath import net_path
from .result import FieldMovie, MapLayer, Plot, Result, eng


def _heights(board):
    """z of each copper sheet with copper thickness taken out, and the dielectric blocks."""
    z, sheets, blocks = 0.0, {}, []
    dies = sorted(board.dielectrics, key=lambda d: d.z0)
    for lower, upper in zip(reversed(board.copper), list(reversed(board.copper))[1:]):
        sheets[lower.name] = z
        for d in dies:
            if lower.z1 - 1e-6 <= d.z0 < upper.z0:
                blocks.append((z, z + d.z1 - d.z0, d.er, d.tand))
                z += d.z1 - d.z0
        sheets[upper.name] = z
    return {k: round(v, 6) for k, v in sheets.items()}, [(round(a, 6), round(b, 6), *r) for a, b, *r in blocks]


def _pad_lines(board, paths):
    """Grid lines (x, y) at the edges of the pads beside each path and of the small ground cuts around them.
    Without these a pad is as wide as the nearest trace cells make it, and a cut of a millimetre can vanish."""
    out = [], []

    def edges(shape, d, metal):
        x0, y0, x1, y1 = shape.bounds
        for axis, a, b in ((out[0], x0, x1), (out[1], y0, y1)):
            for e, side in ((a, -metal), (b, metal)):       # one third of the edge cell on the copper, as for traces
                axis += [(e - side * d / 3, d), (e + side * 2 * d / 3, d)]
    for path in paths:
        for layer in {s.layer for s in path.sections if s.kind == "line"}:
            route = unary_union([LineString([p[:2] for p in s.points]) for s in path.sections if s.kind == "line" and s.layer == layer])
            pads = [p for p in board.pads if layer in p.layers and p.shape.distance(route) < (0.5 if p.net != path.net else 0.01)]
            for p in pads:
                x0, y0, x1, y1 = p.shape.bounds
                edges(p.shape, min(max(min(x1 - x0, y1 - y0) / 8, 0.05), 0.15), 1)
            i = board.layer_index[layer]
            for o in board.copper[max(i - 1, 0):i + 2]:
                if o.name == layer:
                    continue
                for poly in getattr(board.zone_copper[o.name], "geoms", [board.zone_copper[o.name]]):
                    for hole in map(Polygon, poly.interiors):
                        if hole.area < 30 and hole.distance(route) < 0.3:
                            x0, y0, x1, y1 = hole.bounds
                            edges(hole, min(max(min(x1 - x0, y1 - y0) / 12, 0.05), 0.15), -1)
    return out


def board_model(board: Board, nets, fmax=6e9, f_show=None, margin=5.0, near_height=1.0, r_port=50.0,
                end_db=35.0, detail=4, r_load=None) -> Model:
    """nets: [net] or [(net, start pad, end pad)]. The first net is driven at its start pad."""
    paths = []
    for n in nets:
        n = (n,) if isinstance(n, str) else tuple(n)
        paths.append(net_path(board, *n, step=1e9, shapes=False))
    zs, blocks = _heights(board)
    pts = np.array([p[:2] for path in paths for s in path.sections for p in s.points])
    ox0, oy0, ox1, oy1 = board.outline.bounds
    raw = [pts[:, 0].min() - margin, pts[:, 0].max() + margin, pts[:, 1].min() - margin, pts[:, 1].max() + margin]
    crop = [max(raw[0], ox0), min(raw[1], ox1), max(raw[2], oy0), min(raw[3], oy1)]
    air = 6.0
    region = [crop[0] - air * (raw[0] < ox0), crop[1] + air * (raw[1] > ox1),
              crop[2] - air * (raw[2] < oy0), crop[3] + air * (raw[3] > oy1)]
    top = max(zs.values())
    region += [-air, top + max(air, near_height + 4)]
    grow = [crop[0] - 15 * (raw[0] > ox0), crop[1] + 15 * (raw[1] < ox1),       # copper runs on into the absorber
            crop[2] - 15 * (raw[2] > oy0), crop[3] + 15 * (raw[3] < oy1)]
    window = board.outline.intersection(box(grow[0], grow[2], grow[1], grow[3]))
    grow = [max(grow[0], ox0), min(grow[1], ox1), max(grow[2], oy0), min(grow[3], oy1)]
    sheets = []
    for c in board.copper:
        polys = []
        for net in {*board.nets, ""}:
            g = board.net_copper(net, c.name)
            if not g.is_empty:
                polys += simple_polys(g.intersection(window))
        if polys:
            sheets.append({"z": zs[c.name], "polys": polys, "thickness": c.thickness})
    vias = [(v.x, v.y, zs[v.layers[-1]], zs[v.layers[0]]) for v in board.vias
            if crop[0] < v.x < crop[1] and crop[2] < v.y < crop[3]]
    vias += [(p.x, p.y, zs[p.layers[-1]], zs[p.layers[0]]) for p in board.pads
             if p.drill and len(p.layers) > 1 and crop[0] < p.x < crop[1] and crop[2] < p.y < crop[3]]
    fx, fy, fz = [], [], []
    for path in paths:
        for s in path.sections:
            if s.kind == "via":
                fx.append((s.points[0][0], s.width / 2)); fy.append((s.points[0][1], s.width / 2))
                continue
            (xa, ya, _), (xb, yb, _) = s.points
            d = s.width / detail
            if abs(ya - yb) < 1e-3 or abs(xa - xb) < 1e-3:
                axis, c = (fy, ya) if abs(ya - yb) < 1e-3 else (fx, xa)
                e = s.width / 2
                # one third of the edge cell inside the copper: the crossing edge must not count as metal,
                # or the line gains capacitance without losing inductance and the wave runs slow
                axis += [(c - e - 2 * d / 3, d), (c - e + d / 3, d), (c + e - d / 3, d), (c + e + 2 * d / 3, d), (c, d)]
            else:
                for axis, a, b in ((fx, xa, xb), (fy, ya, yb)):
                    axis += [(v, d) for v in np.linspace(a, b, max(2, int(abs(b - a) / (2 * d))))]
    for axis, lines in zip((fx, fy), _pad_lines(board, paths)):
        axis += lines
    ports = []
    for k, path in enumerate(paths):
        for end, s in ((0, path.sections[0]), (1, path.sections[-1])):
            x, y, _ = s.points[0 if end == 0 else 1]
            i = board.layer_index[s.layer]
            pad = path.start if end == 0 else path.end
            below, above = board.reference(s.points[1 - end][0], s.points[1 - end][1], s.layer)
            if not board.find_pad(pad).drill:           # the ground may be cut away under this pad
                here = board.reference(x, y, s.layer)
                below, above = here if any(here) else (below, above)
            ref = min([r for r in (below, above) if r], key=lambda r: r[0], default=None)
            if not ref:
                raise ValueError(f"No ground plane next to the end of {path.net}, so a port cannot be placed")
            dx, dy = abs(s.points[0][0] - s.points[1][0]), abs(s.points[0][1] - s.points[1][1])
            w = s.width / 2 - s.width / detail / 3
            half = (0, w) if dx >= dy else (w, 0)
            fx.append((x, s.width / 2)); fy.append((y, s.width / 2))
            ports.append({"start": [x - half[0], y - half[1], zs[ref[1]]], "stop": [x + half[0], y + half[1], zs[s.layer]],
                          "R": r_load if r_load and end else r_port, "excite": k == 0 and end == 0, "label": f"{path.net} {pad}"})
    used = {s.layer for p in paths for s in p.sections}
    for z0, z1, *_ in blocks:
        thin = any(abs(zs[l] - z) < 1e-6 for l in used for z in (z0, z1)) and z1 - z0 < 0.6
        n = 3 if thin else 2
        fz += [(z, (z1 - z0) / n) for z in np.linspace(z0, z1, n + 1)]
    first = paths[0].sections[0]
    zt = zs[first.layer]
    under = next(b for b in blocks if abs(b[1] - zt) < 1e-6) if zt > 0 else blocks[0]
    step = (under[1] - under[0]) / 3
    near = top + near_height
    fz += [(near, 0.5), (zt + step, step)]
    return Model("board", fmax, sheets, [(*grow, *b) for b in blocks], vias, ports, region,
                 {"x": fx, "y": fy, "z": fz}, f_show or fmax / 2, end_db,
                 movie_z=under[1] - step if zt > 0 else step, near_z=near, current_z=zt + step if zt > 0 else zt - step,
                 dump_box=crop, max_time=12 * max(p.delay for p in paths) + 6 / fmax, info={"nets": [p.net for p in paths], "near_height": near_height,
                                      "z_offset": board.thickness - top,
                                      "delay": paths[0].delay})


def run_board(board, nets, folder, on_line=None, **kw) -> Result:
    m = board_model(board, nets, **kw)
    m.save(folder)
    launch(folder, on_line)
    return load_board_result(folder)


def _movie(folder, m, unit="V/m", keep=90):
    files = movie_files(folder)
    d = np.load(Path(folder, "result.npz")) if Path(folder, "result.npz").exists() else None
    frames = []
    for fn in files:
        x, y, v = read_frame(fn)
        frames.append(v[..., 2])
    if not frames:
        return None
    a = np.array(frames, np.float32)
    level = abs(a).reshape(len(a), -1).max(1)
    last = np.max(np.flatnonzero(level > 0.02 * level.max())) + 1
    pick = np.unique(np.linspace(0, last - 1, keep).astype(int))
    t_end = d["t"][-1] if d is not None else 1e-9
    times = np.arange(len(a)) * t_end / max(len(a) - 1, 1)
    return FieldMovie("Electric field moving through the board (openEMS)", unit, x, y,
                      m.movie_z + m.info.get("z_offset", 0.0), a[pick], times[pick])


def load_board_result(folder) -> Result:
    m = Model.load(folder)
    d = np.load(Path(folder, "result.npz"))
    f = d["f"]
    db = lambda a: 20 * np.log10(np.maximum(abs(a), 1e-6))
    names = [p["label"] for p in m.ports]
    series = [(f"S{i + 1}1 ({n})", f / 1e9, db(d[f"s{i + 1}"])) for i, n in enumerate(names)]
    k = int(np.argmin(abs(f - m.f_show)))
    s21 = d["s2"]
    phase = np.unwrap(np.angle(s21))
    band = (f > 0.2 * m.fmax) & (f < 0.8 * m.fmax)
    delay = -np.polyfit(f[band], phase[band], 1)[0] / (2 * np.pi)
    lab = eng(f[k], "Hz")
    summary = [("Driven port", names[0]), ("Reflection S11", f"{db(d['s1'])[k]:.1f} dB at {lab}"),
               ("Transmission S21", f"{db(s21)[k]:.2f} dB at {lab}"), ("Delay from S21", f"{delay * 1e12:.0f} ps")]
    if len(names) >= 4:
        summary += [("Near-end crosstalk", f"{db(d['s3']).max():.1f} dB worst"),
                    ("Far-end crosstalk", f"{db(d['s4']).max():.1f} dB worst")]
    ok = f > 0
    plots = [Plot("S-parameters (openEMS)", "Frequency (GHz)", "dB", series),
             Plot("Input impedance (openEMS)", "Frequency (GHz)", "|Z| (Ω)", [("Zin", f[ok] / 1e9, abs(d["zin"][ok]))]),
             Plot("Voltage at each port", "Time (ns)", "Voltage (V)",
                  [(n, d["t"] * 1e9, d[f"ut{i + 1}"]) for i, n in enumerate(names)])]
    maps = []
    mov = _movie(folder, m)
    if mov is not None:
        maps.append(mov)
    zo = m.info.get("z_offset", 0.0)
    scale = 1 / float(d["u_inc"])
    for name, title, unit, z in (("curH", "Surface current", "A/m", m.current_z), ("nearE", "Near E-field", "V/m", m.near_z),
                                 ("nearH", "Near H-field", "A/m", m.near_z)):
        x, y, v = read_plane(folder, name)
        v = v[:2] if name == "curH" else v
        mag = np.sqrt((abs(v) ** 2).sum(0)) * scale
        where = "" if name == "curH" else f", {m.info['near_height']:g} mm above"
        maps.append(MapLayer(f"{title} at {lab}{where} (openEMS)", f"{unit} for 1 V wave", x, y, mag, z + zo,
                             "inferno" if "H" in name else "viridis", vmin=0, vmax=float(np.percentile(mag, 99.8))))
    return Result("Full wave simulation (openEMS)", summary, plots=plots, maps=maps,
                  data={"f": f, "s": [d[f"s{i + 1}"] for i in range(len(names))], "delay": delay, "t": d["t"]})


__all__ = ["board_model", "run_board", "load_board_result", "estimate"]
