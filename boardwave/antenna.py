"""Printed antenna design: starting dimensions, openEMS check, automatic tuning, KiCad footprint."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.integrate import quad
from scipy.special import j0
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from .fdtd import Model, launch, read_plane, simple_polys
from .fullwave import _movie
from .result import MapLayer, Plot, Result, eng
from .tline import C0, XSection, solve


@dataclass
class Antenna:
    kind: str
    f0: float
    er: float
    h: float                # substrate thickness, mm
    tand: float
    dims: dict              # named sizes in mm
    top: list               # shapely polygons
    bottom: list
    board: tuple            # x0, y0, x1, y1
    port: dict
    r_port: float
    edges: dict             # mesh hints {"x": [(pos, size)], "y": [...]}
    pads: list = field(default_factory=list)     # (number, x, y, w, h, layer)
    note: str = ""


@lru_cache(maxsize=256)
def strip_width(z0, er, h, t=0.035):
    lo, hi = 0.05 * h, 12 * h
    for _ in range(24):
        w = math.sqrt(lo * hi)
        p = solve(XSection(((-w / 2, w / 2, h, h + t),), (), ((0.0, h, er, 0.02),), 0.0, h * 14, w + 14 * h))
        lo, hi = (w, hi) if p.z0 > z0 else (lo, w)
    return round(w, 3)


def patch(f0, er=4.3, h=1.6, tand=0.02, scale=1.0, inset_scale=1.0) -> Antenna:
    lam = C0 / f0 * 1e3
    w = lam / 2 * math.sqrt(2 / (er + 1))
    ee = (er + 1) / 2 + (er - 1) / 2 / math.sqrt(1 + 12 * h / w)
    dl = 0.412 * h * (ee + 0.3) * (w / h + 0.264) / ((ee - 0.258) * (w / h + 0.8))
    l = (lam / 2 / math.sqrt(ee) - 2 * dl) * scale
    k = 2 * math.pi / lam
    g = lambda th, extra: (math.sin(k * w / 2 * math.cos(th)) / max(abs(math.cos(th)), 1e-9)) ** 2 * math.sin(th) ** 3 * extra
    g1 = quad(lambda th: g(th, 1), 0, math.pi)[0] / (120 * math.pi ** 2)
    g12 = quad(lambda th: g(th, j0(k * l * math.sin(th))), 0, math.pi)[0] / (120 * math.pi ** 2)
    r_edge = 1 / (2 * (g1 + g12))
    # dielectric and copper loss pull the edge resistance down on lossy laminates
    q_rad = math.pi * ee / (4 * (g1 + g12) * 120 * math.pi * (h / w) ) / 1 if h else 1
    r_edge *= (1 / q_rad) / (1 / q_rad + tand)
    inset = l / math.pi * math.acos(math.sqrt(min(50 / r_edge, 1))) * inset_scale
    wf = strip_width(50, er, h)
    gap = max(wf / 3, 0.5)
    feed = 12.0
    m = 6 * h + 6
    body = box(-w / 2, 0, w / 2, l).difference(box(-wf / 2 - gap, -1, wf / 2 + gap, inset))
    top = unary_union([body, box(-wf / 2, -feed, wf / 2, inset + 0.01)])
    b = (-w / 2 - m, -feed - 0.0, w / 2 + m, l + m)
    d = wf / 4
    ex = [(s * (wf / 2 + o), d) for s in (-1, 1) for o in (-d / 3, 2 * d / 3)] + [(0, d)]
    ex += [(s * (wf / 2 + gap + o), d) for s in (-1, 1) for o in (d / 3, -2 * d / 3)]
    ex += [(s * (w / 2 + o), d) for s in (-1, 1) for o in (-d / 3, 2 * d / 3)]
    ey = [(-feed, 1.0), (0 + d / 3, d), (0 - 2 * d / 3, d), (inset + d / 3, d), (inset - 2 * d / 3, d), (l - d / 3, d), (l + 2 * d / 3, d)]
    return Antenna("Patch", f0, er, h, tand,
                   {"Patch width": w, "Patch length": l, "Inset depth": inset, "Feed width": wf, "Inset gap": gap,
                    "Ground width": b[2] - b[0], "Ground length": b[3] - b[1]},
                   [top], [box(*b)], b,
                   {"start": [-wf / 2 + d / 3, -feed, 0], "stop": [wf / 2 - d / 3, -feed, h], "dir": "z"}, 50.0,
                   {"x": ex, "y": ey}, [("1", 0, -feed + wf / 2, wf, wf, "F.Cu")],
                   "Needs an unbroken ground plane on the other side of the board.")


def dipole(f0, er=4.3, h=1.6, tand=0.02, scale=1.0, **_) -> Antenna:
    lam = C0 / f0 * 1e3
    w, gap = 1.5, 1.0
    ee = 1 + (er - 1) * 0.12 * min(h / 1.6, 1) ** 0.5
    total = 0.47 * lam / math.sqrt(ee) * scale
    arm = (total - gap) / 2
    top = [box(-gap / 2 - arm, -w / 2, -gap / 2, w / 2), box(gap / 2, -w / 2, gap / 2 + arm, w / 2)]
    b = (-total / 2 - 4, -8.0, total / 2 + 4, 8.0)
    d = w / 3
    ex = [(s * v, 0.5) for s in (-1, 1) for v in (gap / 2, gap / 2 + arm)] + [(0, 0.5)]
    ey = [(s * (w / 2 + o), d) for s in (-1, 1) for o in (-d / 3, 2 * d / 3)] + [(0, d)]
    return Antenna("Dipole", f0, er, h, tand, {"Total length": total, "Arm length": arm, "Arm width": w, "Feed gap": gap},
                   top, [], b, {"start": [-gap / 2, 0, h], "stop": [gap / 2, 0, h], "dir": "x"}, 73.0,
                   {"x": ex, "y": ey}, [("1", -gap / 2 - w / 2, 0, w, w, "F.Cu"), ("2", gap / 2 + w / 2, 0, w, w, "F.Cu")],
                   "Balanced antenna: keep all copper away and feed it through a balun.")


def inverted_f(f0, er=4.3, h=1.6, tand=0.02, scale=1.0, ground=(40.0, 60.0), **_) -> Antenna:
    lam = C0 / f0 * 1e3
    w, height, gap = 1.0, 0.055 * lam, 0.5
    ee = 1 + (er - 1) * 0.25 * min(h / 1.6, 1) ** 0.5
    arm = (lam / 4 / math.sqrt(ee) - height) * scale + w
    tap = 0.032 * lam
    gw, gl = ground
    x0 = -gw / 2 + 2
    y1 = height + w
    metal = unary_union([box(x0, y1 - w, x0 + arm, y1), box(x0, -0.01, x0 + w, y1), box(x0 + tap, gap, x0 + tap + w, y1)])
    gnd = box(-gw / 2, -gl, gw / 2, 0)
    b = (-gw / 2, -gl, gw / 2, y1 + 1.5)
    d = 0.3
    ex = [(x0 + v, d) for v in (-0.2, 0.1, 0.5, 0.9, 1.2)] + [(x0 + tap + v, d) for v in (-0.2, 0.1, 0.5, 0.9, 1.2)]
    ex += [(x0 + arm - 0.1, d), (x0 + arm + 0.2, d), (gw / 2, 1.0)]
    ey = [(-gl, 2.0), (0, 0.25), (gap, 0.25), (y1 - w - 0.2, d), (y1 - w + 0.1, d), (y1 - 0.5, d), (y1 - 0.1, d), (y1 + 0.2, d)]
    return Antenna("Inverted F", f0, er, h, tand,
                   {"Arm length": arm, "Height above ground": height, "Track width": w, "Short to feed": tap,
                    "Ground width": gw, "Ground length": gl},
                   [unary_union([metal, gnd])], [gnd], b,
                   {"start": [x0 + tap + 0.1, 0, h], "stop": [x0 + tap + 0.9, gap, h], "dir": "y"}, 50.0, {"x": ex, "y": ey},
                   [("1", x0 + tap + w / 2, gap + w / 2, w, w, "F.Cu"), ("2", x0 + w / 2, w / 2, w, w, "F.Cu")],
                   "Keep every copper layer clear under the antenna. The ground plane size shifts the tuning.")


KINDS = {"Patch": patch, "Inverted F": inverted_f, "Dipole": dipole}


def design(kind, f0, er=4.3, h=1.6, tand=0.02, **kw) -> Antenna:
    if kind not in KINDS:
        raise ValueError(f"Unknown antenna {kind}. Choose from {', '.join(KINDS)}")
    if not (0.3e9 <= f0 <= 30e9):
        raise ValueError("Frequency must be between 0.3 and 30 GHz")
    return KINDS[kind](f0, er, h, tand, **kw)


def antenna_model(a: Antenna, end_db=35.0) -> Model:
    lam = C0 / a.f0 * 1e3
    air = lam / 4
    b = a.board
    region = [b[0] - air, b[2] + air, b[1] - air, b[3] + air, -air, a.h + air]
    sheets = [{"z": z, "polys": [q for p in ps for q in simple_polys(p)], "thickness": 0.035}
              for z, ps in ((a.h, a.top), (0.0, a.bottom)) if ps]
    hx = [(b[0], 2.0), (b[2], 2.0)]
    hy = [(b[1], 2.0), (b[3], 2.0)]
    n = 4
    vias = []
    if a.kind == "Inverted F":
        xs = np.linspace(b[0] + 1, b[2] - 1, 12)
        vias = [(x, y, 0.0, a.h) for x in xs for y in (-0.7, -20.0, b[1] + 0.7)]
    return Model(a.kind, 1.5 * a.f0, sheets, [(b[0], b[2], b[1], b[3], 0.0, a.h, a.er, a.tand)], vias,
                 [{**a.port, "R": a.r_port, "excite": True, "label": "feed"}], region,
                 {"x": a.edges["x"] + hx, "y": a.edges["y"] + hy,
                  "z": [(a.h * k / n, a.h / n) for k in range(n + 1)]}, a.f0, end_db,
                 movie_z=a.h if a.kind != "Patch" else a.h * 0.75, current_z=a.h + a.h / n, far_field=True,
                 fmin=0.5 * a.f0, dump_box=[b[0] - 5, b[2] + 5, b[1] - 5, b[3] + 5], max_time=60 / a.f0,
                 info={"antenna": a.kind, "dims": a.dims})


def simulate(a: Antenna, folder, on_line=None) -> Result:
    antenna_model(a).save(folder)
    launch(folder, on_line)
    return load_antenna_result(a, folder)


def tune(kind, f0, folder, on_line=None, rounds=3, tolerance=0.01, **kw):
    """Simulate, rescale the resonant length, and repeat until the match sits on the wanted frequency."""
    scale, history = 1.0, []
    for k in range(rounds):
        a = design(kind, f0, scale=scale, **kw)
        r = simulate(a, Path(folder, f"round{k + 1}"), on_line)
        got = r.data["f_res"]
        history.append((scale, got, r.data["s11_min"]))
        if on_line:
            on_line(f"BOARDWAVE round {k + 1}: best match at {got / 1e9:.3f} GHz")
        if abs(got / f0 - 1) <= tolerance or k == rounds - 1:
            break
        scale *= got / f0
    r.summary.insert(1, ("Tuning rounds", " → ".join(f"{h[1] / 1e9:.3f}" for h in history) + " GHz"))
    r.data["history"] = history
    return a, r


def load_antenna_result(a: Antenna, folder) -> Result:
    m = Model.load(folder)
    d = np.load(Path(folder, "result.npz"))
    f, s = d["f"], d["s1"]
    db = 20 * np.log10(np.maximum(abs(s), 1e-6))
    band = (f > 0.7 * a.f0) & (f < 1.35 * a.f0)
    k = np.flatnonzero(band)[np.argmin(db[band])]
    lo = hi = k
    while lo > 0 and db[lo - 1] < -10:
        lo -= 1
    while hi < len(f) - 1 and db[hi + 1] < -10:
        hi += 1
    dmax, eff = float(d["ff_dmax"]), min(float(d["ff_eff"]), 1.0)
    dbi = 10 * math.log10(dmax)
    gain = dbi + 10 * math.log10(max(eff, 1e-6))
    e = d["ff_e"] / d["ff_e"].max()
    cut = lambda deg: 20 * np.log10(np.maximum(e[:, int(np.argmin(abs(d["ff_phi"] - deg)))], 1e-3)) + gain
    th = d["ff_theta"]
    swr = (1 + abs(s)) / np.maximum(1 - abs(s), 1e-3)
    zo = 0.0
    maps = []
    mov = _movie(folder, m)
    if mov is not None:
        mov.title = f"Electric field on the {a.kind.lower()} antenna (openEMS)"
        maps.append(mov)
    x, y, v = read_plane(folder, "curH")
    mag = np.sqrt((abs(v[:2]) ** 2).sum(0)) / float(d["u_inc"])
    maps.append(MapLayer(f"Surface current at {eng(a.f0, 'Hz', 4)} (openEMS)", "A/m for 1 V wave", x, y, mag, m.current_z + zo,
                         "inferno", vmin=0, vmax=float(np.percentile(mag, 99.7))))
    res = Result(
        f"{a.kind} antenna",
        summary=[("Wanted frequency", eng(a.f0, "Hz", 4)), ("Best match", f"{db[k]:.1f} dB at {f[k] / 1e9:.3f} GHz"),
                 ("Bandwidth below -10 dB", f"{(f[hi] - f[lo]) / 1e6:.0f} MHz" if db[k] < -10 else "none"),
                 ("Gain", f"{gain:.1f} dBi"), ("Directivity", f"{dbi:.1f} dBi"), ("Efficiency", f"{eff * 100:.0f} %"),
                 *((n, f"{v:.2f} mm") for n, v in a.dims.items())],
        plots=[Plot("Antenna match", "Frequency (GHz)", "S11 (dB)", [("S11", f / 1e9, db)], hlines=[("-10 dB", -10.0)]),
               Plot("Feed impedance", "Frequency (GHz)", "Impedance (Ω)",
                    [("resistance", f / 1e9, d["zin"].real), ("reactance", f / 1e9, d["zin"].imag)]),
               Plot("Radiation pattern", "Angle from straight up (deg)", "Gain (dBi)",
                    [("cut along x", th, cut(0)), ("cut along y", th, cut(90))]),
               Plot("Standing wave ratio", "Frequency (GHz)", "SWR", [("SWR", f / 1e9, np.minimum(swr, 10))])],
        maps=maps, warnings=[a.note] if a.note else [],
        data={"f_res": float(f[k]), "s11_min": float(db[k]), "gain": gain, "eff": eff, "directivity": dbi,
              "ff": (th, d["ff_phi"], e), "antenna": a})
    return res


def footprint(a: Antenna) -> str:
    """KiCad footprint text. The antenna copper sits on F.Cu, the feed is pad 1."""
    name = f"BoardWave_{a.kind.replace(' ', '')}_{a.f0 / 1e9:.3f}GHz"
    out = [f'(footprint "{name}" (version 20221018) (generator boardwave)', '  (layer "F.Cu")',
           f'  (descr "{a.kind} antenna, {a.f0 / 1e9:.3f} GHz, er {a.er:g}, {a.h:g} mm substrate")',
           "  (attr smd exclude_from_bom)"]
    if len(a.pads) > 1 and a.kind == "Inverted F":
        out.append('  (net_tie_pad_groups "1, 2")')
    y_top = max(p.bounds[3] for p in a.top) + 1.5
    out += [f'  (fp_text reference "AE1" (at 0 {-y_top:.3f}) (layer "F.SilkS") (effects (font (size 1 1) (thickness 0.15))))',
            f'  (fp_text value "{name}" (at 0 {-y_top - 1.8:.3f}) (layer "F.Fab") (effects (font (size 1 1) (thickness 0.15))))']
    keep = box(-1e3, 0.0, 1e3, 1e3) if a.kind == "Inverted F" else None       # the board supplies the ground
    for p in a.top:
        for q in simple_polys(p.intersection(keep) if keep else p, 0.0):
            pts = " ".join(f"(xy {x:.4f} {-y:.4f})" for x, y in q)
            out.append(f'  (fp_poly (pts {pts}) (stroke (width 0) (type solid)) (fill solid) (layer "F.Cu"))')
    for n, x, y, w, h, l in a.pads:
        out.append(f'  (pad "{n}" smd rect (at {x:.4f} {-y:.4f}) (size {w:.4f} {h:.4f}) (layers "{l}"))')
    return "\n".join(out) + "\n)\n"
