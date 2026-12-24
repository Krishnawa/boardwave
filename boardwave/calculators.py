"""The calculators: small questions that need no board. Each one gives numbers, graphs and a dimensioned drawing.

Lengths are kept in mm. Fields left empty are None, and auto() finds them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Callable

import numpy as np

from .antenna import design
from .netpath import via_lc
from .power import PACKAGES, PLATING, z_cap
from .result import Plot, eng
from .signal import _coupled_waveforms, _step, _to_time
from .sketch import MIL, Dim, Sketch, both, box, cyl, plate, ribbon
from .tline import C0, MU0, RHO_CU, XSection, field_of, solve, z_gamma, with_dispersion

FMAX = 6e9


@dataclass
class Field:
    key: str
    label: str
    default: object = None
    unit: str = ""
    kind: str = "num"       # num, len (mm or mils), choice, caps
    lo: float = 0.0         # ends of the slider, also the limits when Auto searches
    hi: float = 0.0
    choices: tuple = ()
    tip: str = ""
    when: Callable = lambda v: True         # hidden when this is false
    zero: bool = False      # 0 is allowed


@dataclass
class Graph(Plot):
    marks: list = field(default_factory=list)       # (x, y, text): the present value and special points
    vlines: list = field(default_factory=list)      # (label, x)
    stems: bool = False     # the first series is separate lines from the bottom, not a curve
    lead: bool = False      # the first series is the result, the others are its parts


@dataclass
class Answer:
    headline: str           # the one number people came for
    summary: list
    graphs: list
    notes: list = field(default_factory=list)       # what it means, in plain words
    warnings: list = field(default_factory=list)
    table: tuple | None = None
    xsection: XSection | None = None                # for the picture of the electric field


@dataclass
class Calculator:
    key: str
    name: str
    group: str
    about: str
    fields: list
    answer: Callable        # values -> Answer
    sketch: Callable        # values -> Sketch
    target: Field | None = None                     # optional, what Auto aims for
    value: Callable | None = None                   # values -> the number that the target is compared with
    solve: tuple = ()       # the fields Auto may search, the first one when nothing is empty
    fill: Callable | None = None                    # (values, empty keys) -> {key: value}, for answers with their own formula
    board: Callable | None = None                   # board -> {key: value}: layers taken from the open board

    @property
    def inputs(self):
        return [*self.fields, *([self.target] if self.target else [])]


def defaults(calc, board=None):
    out = {f.key: ([dict(r) for r in f.default] if f.kind == "caps" else f.default) for f in calc.inputs}
    if board is not None and calc.board:
        out.update(calc.board(board))
    return out


def visible(calc, v):
    return [f for f in calc.inputs if f.when(v)]


def empty(calc, v):
    """Fields that still need a value. The target may stay empty."""
    return [f.key for f in visible(calc, v) if v.get(f.key) is None and f is not calc.target]


def check(calc, v):
    for f in visible(calc, v):
        x = v.get(f.key)
        if f.kind in ("num", "len") and x is not None and (not math.isfinite(x) or x < 0 or x == 0 and not f.zero):
            raise ValueError(f"{f.label} must be above 0")


def auto(calc, v, base=None, again=()):
    """Finds what is empty. again: fields an earlier Auto found, which may change. Returns (values, {found key: value}, text)."""
    base = base or defaults(calc)
    check(calc, v)
    v = dict(v)
    blank = empty(calc, v)
    open_ = blank + [k for k in again if k not in blank]
    goal = v.get(calc.target.key) if calc.target else None
    found, said = {}, []
    names = {f.key: f for f in calc.inputs}
    if calc.fill:
        for f in blank:
            if v[f] is None and f != "R":
                v[f] = found[f] = base[f]
        got, text = calc.fill(v, open_)
        v.update(got); found.update(got); said.append(text)
        return v, found, " ".join(filter(None, said))
    key = None
    if goal is not None and calc.solve:
        shown = {f.key for f in visible(calc, v)}
        order = [k for k in calc.solve if k in shown]
        key = next((k for k in order if k in open_), order[0])
    for k in blank:
        if k != key:
            v[k] = found[k] = base[k]
    if found:
        said.append("Typical values are used for " + ", ".join(names[k].label.lower() for k in found) + ".")
    if key:
        v[key] = found[key] = _search(calc, v, names[key], goal)
        said.insert(0, f"{names[key].label} found for {_plain(calc.target)} {goal:g} {calc.target.unit}.")
    elif not found:
        said.append(f"Nothing is empty. Clear a field, or type a {_plain(calc.target)}, and press Auto." if calc.target
                    else "Nothing is empty. Clear a field and press Auto.")
    return v, found, " ".join(said)


def _plain(f):
    return f.label.replace(" (optional)", "").lower()


def _search(calc, v, f, goal):
    """The value of field f that brings the result to the goal. Works on a ratio scale, as all these sizes do."""
    def at(x):
        try:
            return calc.value({**v, f.key: float(x)}) - goal
        except ValueError:
            return math.nan
    grid = np.geomspace(f.lo, f.hi, 13)
    err = np.array([at(x) for x in grid])
    ok = np.isfinite(err)
    cross = [i for i in range(len(grid) - 1) if ok[i] and ok[i + 1] and err[i] * err[i + 1] <= 0]
    if not ok.any():
        raise ValueError(f"No {f.label.lower()} works with the other values as they are. Change another value and press Auto again.")
    if not cross:
        k = int(np.nanargmin(np.where(ok, abs(err), np.nan)))
        unit = calc.target.unit
        x = both(grid[k]) if f.kind == "len" else f"{grid[k]:.3g} {f.unit}"
        raise ValueError(f"No {f.label.lower()} gives {goal:g} {unit} with the other values as they are. "
                         f"The closest is {err[k] + goal:.3g} {unit}, at {x}. Change another value and press Auto again.")
    a, b = grid[cross[0]], grid[cross[0] + 1]
    ea = err[cross[0]]
    for _ in range(40):
        m = math.sqrt(a * b)
        em = at(m)
        if em * ea <= 0:
            b = m
        else:
            a, ea = m, em
        if b / a < 1.0005:
            break
    return float(f"{math.sqrt(a * b):.4g}")


# ---- text --------------------------------------------------------------

def ohm(z):
    return f"{z:.1f} Ω" if z >= 1 else f"{z * 1e3:.3g} mΩ"


def _compare(z, goal):
    if goal is None:
        return []
    off = (z / goal - 1) * 100
    if abs(off) < 0.05:
        return [("Against the target", "on target")]
    return [("Against the target", f"{off:+.1f} %".replace("-", "−") + (", good" if abs(off) <= 5 else ", acceptable for most boards" if abs(off) <= 10 else ", too far off"))]


def _hline(goal, unit):
    return [] if goal is None else [(f"target {goal:g} {unit}", goal)]


def _around(f, x, n=17, wide=3.0):
    """Sizes to sweep, with the present one among them."""
    return np.unique(np.r_[np.geomspace(max(f.lo, x / wide), min(f.hi, x * wide), n) if f.lo < x * wide and x / wide < f.hi else [], x])


def _sweep(calc_value, v, key, xs):
    return np.array([calc_value({**v, key: float(x)}) for x in xs])


# ---- fields shared by the track calculators ----------------------------

def length(key, label, default, lo, hi, tip="", **kw):
    return Field(key, label, default, "mm", "len", lo, hi, tip=tip, **kw)


def num(key, label, default, unit, lo, hi, tip="", **kw):
    return Field(key, label, default, unit, "num", lo, hi, tip=tip, **kw)


W_ = length("w", "Track width", 0.3, 0.05, 10)
T_ = length("t", "Copper thickness", 0.035, 0.009, 0.21, "35 µm is 1 oz copper")
H_ = length("h", "Height to the plane", 0.2, 0.03, 5, "Insulation between the track and the ground plane")
ER_ = num("er", "Board material εr", 4.3, "", 2, 12, "About 4.3 for FR-4. Your board maker's sheet has the real value")
TD_ = num("tand", "Loss tangent", 0.02, "", 0.0005, 0.05, "About 0.02 for FR-4", zero=True)
MASK = Field("mask", "Solder mask", "Yes", kind="choice", choices=("Yes", "No"), tip="A 0.02 mm layer on top of the track. It lowers the impedance a little")
Z_ = num("target", "Target impedance (optional)", 50.0, "Ω", 10, 150)
MASK_T, MASK_ER = 0.02, 3.3


def _outer_board(b):
    d, c = b.dielectrics[0], b.copper[0]
    return {"h": round(c.z0 - b.copper[1].z1, 4) if len(b.copper) > 1 else 1.5, "t": c.thickness, "er": d.er, "tand": d.tand}


def _inner_board(b):
    if len(b.copper) < 3:
        return {}
    a, c, e = b.copper[:3]
    d = [q for q in b.dielectrics if q.z0 >= e.z1 - 1e-6]
    er = float(np.mean([q.er for q in d]))
    return {"h": round(c.z0 - e.z1, 4), "h2": round(a.z0 - c.z1, 4), "t": c.thickness, "er": round(er, 3), "tand": d[0].tand}


def _outer(v, widths=None, gap=None, plane=True):
    """Tracks on an outer layer. widths: (x0, x1) of each one."""
    w, h, t = v["w"], v["h"], v["t"]
    tr = widths or [(-w / 2, w / 2)]
    x0, x1 = tr[0][0], tr[-1][1]
    far = max(12 * h, 6 * (x1 - x0), 2.0) if plane else max(40 * (gap or 0.2), 12 * h, 6 * (x1 - x0))
    g = [(x0 - gap - far, x0 - gap, h, h + t), (x1 + gap, x1 + gap + far, h, h + t)] if gap else []
    die = [(0.0, h, v["er"], v["tand"])]
    if v.get("mask") == "Yes":
        die.append((h, h + t + MASK_T, MASK_ER, 0.025))
    return _xs([(a, b, h, h + t) for a, b in tr], g, die, 0.0 if plane else -far, h + t + far, (x1 - x0) / 2 + far + (gap or 0))


def _inner(v, widths=None):
    w, h, t, h2 = v["w"], v["h"], v["t"], v["h2"]
    tr = widths or [(-w / 2, w / 2)]
    x0, x1 = tr[0][0], tr[-1][1]
    top = h + t + h2
    return _xs([(a, b, h, h + t) for a, b in tr], [], [(0.0, top, v["er"], v["tand"])], 0.0, top, (x1 - x0) / 2 + max(6 * top, 2 * (x1 - x0)))


def _xs(traces, grounds, die, zmin, zmax, span):
    r = lambda q: tuple(round(float(a), 6) for a in q)
    return XSection(tuple(map(r, traces)), tuple(map(r, grounds)), tuple(map(r, die)), round(zmin, 6), round(zmax, 6), round(span, 6))


def _loss(p, f):
    """dB/cm of a single line."""
    return z_gamma(p, f)[1].real * 8.686 / 100


def _single(xs_of, v, title, about, disperse=False):
    """Everything the three single-track calculators share."""
    xs = xs_of(v)
    p = solve(xs)
    if disperse:
        p = with_dispersion(p, v["w"], v["h"], v["er"])
    goal = v.get("target")
    f = np.geomspace(1e6, FMAX, 160)
    ws = _around(W_, v["w"])
    zw = np.array([solve(xs_of({**v, "w": float(w)})).z0 for w in ws])
    td = math.sqrt(p.L[0, 0] * p.C[0, 0])
    loss = _loss(p, f)
    zf = abs(z_gamma(p, f)[0])
    return Answer(
        f"Impedance {p.z0:.1f} Ω",
        [("Impedance", f"{p.z0:.1f} Ω"), *_compare(p.z0, goal), ("Track width", both(v["w"])), ("Effective εr", f"{p.er_eff:.2f}"),
         ("Delay", f"{td * 1e9:.2f} ps/mm"), ("Loss at 1 GHz", f"{float(_loss(p, 1e9)[0]):.3f} dB/cm"),
         ("DC resistance", f"{p.Rdc[0, 0] * 10:.3g} mΩ/cm")],
        [Graph("Impedance against width", "Track width (mm)", "Impedance (Ω)", [("impedance", ws, zw)], hlines=_hline(goal, "Ω"),
               marks=[(v["w"], p.z0, f"{p.z0:.1f} Ω")]),
         Graph("Loss against frequency", "Frequency (Hz)", "Loss (dB/cm)", [("loss", f, loss)], logx=True),
         Graph("Impedance against frequency", "Frequency (Hz)", "Impedance (Ω)", [("impedance", f, zf)], logx=True, hlines=_hline(goal, "Ω"))],
        about, xsection=xs)


def _z(xs_of):
    return lambda v: solve(xs_of(v)).z0


# ---- drawings of tracks ------------------------------------------------

def _slab(s, v, x, y, planes=("bottom",), top=None, name="Ground plane"):
    """Board, plane and names. Returns (drawn copper thickness, half depth)."""
    h, t = v["h"], v["t"]
    c = max(t, 0.012 * 2 * x)               # thin copper is drawn a little thicker so that it can be seen
    s.solids.append(box(-x, x, -y, y, 0, top or h, "board"))
    if "bottom" in planes:
        s.solids.append(box(-x, x, -y, y, -c, 0, "ground"))
        s.labels.append(((-x * 0.72, -y, -c), name, "front", (0, -1)))
    if "top" in planes:
        s.solids.append(box(-x, x, -y, y, top, top + c, "ground", ghost=True))
        s.labels.append(((-x * 0.72, -y, top + c), name, "front", (0, 1)))
    if c > t * 1.01:
        s.scale.append("copper is drawn thicker than it is")
    return c


def _tracks(v, xs, kind, gap=None, second="signal"):
    """The usual picture: tracks along y, seen as a cut in front."""
    h, t = v["h"], v["t"]
    a, b = xs[0][0], xs[-1][1]
    x = max((b - a) * 0.85, (b - a) / 2 + 2.6 * h, (b - a) / 2 + 2.6 * (gap or 0), 0.3)
    y = x * 0.8
    s = Sketch()
    top = h + t + v["h2"] if kind == "inner" else None
    plane = v.get("under", "Yes") == "Yes"
    c = _slab(s, v, x, y, ("bottom", "top") if top else ("bottom",) if plane else (), top)
    for i, (p, q) in enumerate(xs):
        s.solids.append(box(p, q, -y, y, h, h + c, "signal" if i == 0 else second))
    if gap:
        s.solids += [box(-x, a - gap, -y, y, h, h + c, "ground"), box(b + gap, x, -y, y, h, h + c, "ground")]
        s.labels += [((k * (b - a + 2 * gap + 2 * x) / 4, 0, h + c), "Ground", "top", (0, 0)) for k in (-1, 1)]
    return s, x, y, c, top


def _common_dims(s, v, x, y, c, top, xw, beside=False, side=1):
    """Width, height and thickness, on the front face."""
    h, u = v["h"], 0.16 * x
    zt = h + c
    lift = top + c if top else zt
    s.dims.append(Dim((xw[0], -y, zt), (xw[1], -y, zt), (0, 0, lift - zt + (2.3 if beside else 1.6) * u), "Track width", v["w"], "w", push=-1 if beside else 0))
    s.dims.append(Dim((side * x, -y, 0), (side * x, -y, h), (side * u, 0, 0), "Height", v["h"], "h"))
    s.dims.append(Dim((-side * x * (0.999), -y, h), (-side * x * 0.999, -y, h + c), (-side * u, 0, 0), "Copper", v["t"], "t", reach=(xw[0], -y, h + c)))
    s.labels.append(((side * 0.55 * x, -y, h * 0.5), f"εr {v['er']:g}", "front", (0, 0)))
    if not beside:
        s.labels.append(((0, 0, zt), "Track", "top", (0, 0)))
    elif len([q for q in s.solids if q.mat == "signal"]) == 1 and not any(q.mat == "second" for q in s.solids):
        s.labels.append(((0, 0, zt), "Track", "top", (0, 0)))
    if top:
        s.dims.append(Dim((side * x, -y, h + c), (side * x, -y, top), (side * u, 0, 0), "Height above", v["h2"], "h2"))


def _draw_micro(v):
    q = [(-v["w"] / 2, v["w"] / 2)]
    s, x, y, c, top = _tracks(v, q, "outer")
    _common_dims(s, v, x, y, c, top, q[0])
    return s


def _draw_strip(v):
    q = [(-v["w"] / 2, v["w"] / 2)]
    s, x, y, c, top = _tracks(v, q, "inner")
    _common_dims(s, v, x, y, c, top, q[0])
    return s


def _draw_cpw(v):
    q = [(-v["w"] / 2, v["w"] / 2)]
    s, x, y, c, top = _tracks(v, q, "outer", v["gap"])
    _common_dims(s, v, x, y, c, top, q[0], True)
    s.dims.append(Dim((v["w"] / 2, -y, v["h"] + c), (v["w"] / 2 + v["gap"], -y, v["h"] + c), (0, 0, 2.3 * 0.16 * x), "Gap", v["gap"], "gap", push=1))
    return s


# ---- 1 to 4: impedance -------------------------------------------------

NOTE_W = "A wider track has a lower impedance. More height to the plane raises it."


def _micro(v):
    return _single(_outer, v, "Microstrip", [NOTE_W, "The impedance hardly changes with frequency. The loss does, so long tracks lose the fast part of the signal."], True)


def _strip(v):
    return _single(_inner, v, "Stripline", [NOTE_W, "A track between two planes radiates very little, because the planes close it in."])


def _cpw_xs(v):
    return _outer(v, None, v["gap"], v["under"] == "Yes")


def _cpw(v):
    a = _single(_cpw_xs, v, "Coplanar", [NOTE_W, "Ground closer beside the track lowers the impedance and keeps the field near the track.",
                                         "Join the ground beside the track to the plane with vias every few mm." if v["under"] == "Yes" else
                                         "There is no plane underneath, so the ground beside the track carries all the return current."])
    gap = next(f for f in BY_KEY["coplanar"].fields if f.key == "gap")
    gs = _around(gap, v["gap"], 13)
    a.graphs.insert(1, Graph("Impedance against gap", "Gap (mm)", "Impedance (Ω)", [("impedance", gs, _sweep(_z(_cpw_xs), v, "gap", gs))],
                             hlines=_hline(v.get("target"), "Ω"), marks=[(v["gap"], solve(a.xsection).z0, f"{solve(a.xsection).z0:.1f} Ω")]))
    return a


def _pair_x(v):
    g, w = v["gap"], v["w"]
    return [(-g / 2 - w, -g / 2), (g / 2, g / 2 + w)]


def _pair_xs(v):
    return (_inner if v["where"] == "Inner layer" else _outer)(v, _pair_x(v))


def _odd_even(p):
    l, m, c, k = p.L[0, 0], p.L[0, 1], p.C[0, 0], p.C[0, 1]         # k is negative
    return math.sqrt((l - m) / (c - k)), math.sqrt((l + m) / (c + k)), math.sqrt((l - m) * (c - k))


def _zdiff(v):
    return 2 * _odd_even(solve(_pair_xs(v)))[0]


def _diff(v):
    xs = _pair_xs(v)
    p = solve(xs)
    zo, ze, td = _odd_even(p)
    goal = v.get("target")
    fs = {f.key: f for f in BY_KEY["pair"].fields}
    gs, ws = _around(fs["gap"], v["gap"], 15, 4), _around(W_, v["w"], 13)
    f = np.geomspace(1e6, FMAX, 120)
    r, l, g, c = p.at(f)
    jw = 2j * np.pi * f
    z, y = (r[:, 0, 0] - r[:, 0, 1]) + jw * (l[:, 0, 0] - l[:, 0, 1]), (g[:, 0, 0] - g[:, 0, 1]) + jw * (c[:, 0, 0] - c[:, 0, 1])
    alone = 2 * solve(_pair_xs({**v, "gap": 12 * max(v["h"], v["w"])})).z0
    now = [(v["gap"], 2 * zo, f"{2 * zo:.1f} Ω")]
    return Answer(
        f"Differential impedance {2 * zo:.1f} Ω",
        [("Differential impedance", f"{2 * zo:.1f} Ω"), *_compare(2 * zo, goal), ("Each track to ground, both driven", f"{zo:.1f} Ω"),
         ("Common mode impedance", f"{ze / 2:.1f} Ω"), ("Two far apart tracks would give", f"{alone:.1f} Ω"),
         ("Track width", both(v["w"])), ("Gap", both(v["gap"])), ("Delay", f"{td * 1e9:.2f} ps/mm")],
        [Graph("Differential impedance against gap", "Gap between the tracks (mm)", "Differential impedance (Ω)", [("differential", gs, _sweep(_zdiff, v, "gap", gs))],
               hlines=_hline(goal, "Ω"), marks=now),
         Graph("Differential impedance against width", "Track width (mm)", "Differential impedance (Ω)", [("differential", ws, _sweep(_zdiff, v, "w", ws))],
               hlines=_hline(goal, "Ω"), marks=[(v["w"], 2 * zo, now[0][2])]),
         Graph("Loss against frequency", "Frequency (Hz)", "Loss (dB/cm)", [("differential", f, np.sqrt(z * y).real * 8.686 / 100)], logx=True)],
        ["Tracks that are closer together couple more, and the differential impedance falls.",
         "USB uses 90 Ω. Ethernet, HDMI and LVDS use 100 Ω."], xsection=xs)


def _draw_pair(v):
    q = _pair_x(v)
    s, x, y, c, top = _tracks(v, q, "inner" if v["where"] == "Inner layer" else "outer", second="second")
    _common_dims(s, v, x, y, c, top, q[0], True)
    z = v["h"] + c
    s.dims.append(Dim((q[0][1], -y, z), (q[1][0], -y, z), (0, 0, (top + c - z if top else 0) + 2.3 * 0.16 * x), "Gap", v["gap"], "gap", push=1))
    s.labels += [((np.mean(q[0]), 0, z), "+", "top", (0, 0)), ((np.mean(q[1]), 0, z), "−", "top", (0, 0))]
    return s


# ---- 5: delay ----------------------------------------------------------

@lru_cache(maxsize=256)
def _speed(where, w, h, t, er, h2):
    """Seconds per mm."""
    v = {"w": w, "h": h, "t": t, "er": er, "tand": 0.02, "h2": h2, "mask": "Yes"}
    p = solve((_inner if where == "Inner layer" else _outer)(v))
    return math.sqrt(p.L[0, 0] * p.C[0, 0]) * 1e-3


def _rate(v, where=None):
    return _speed(where or v["where"], v["w"], v["h"], v["t"], v["er"], v["h2"] or v["h"])


def _delay(v):
    k, n, goal = _rate(v), v["len"], v.get("target")
    td = k * n
    crit = v["rise"] * 1e-9 / 6 / k
    x = np.linspace(0, max(1.6 * n, 1.3 * crit), 40)
    lines = [(q, x, x * _rate(v, q) * 1e12) for q in ("Outer layer", "Inner layer")]
    return Answer(
        f"Delay {td * 1e12:.0f} ps",
        [("Delay", f"{td * 1e12:.1f} ps"), *_compare(td * 1e12, goal), ("Track length", both(n)), ("Delay per mm", f"{k * 1e12:.2f} ps"),
         ("Delay per inch", f"{k * 25.4e12:.0f} ps"), ("Speed", f"{1e-3 / k / C0 * 100:.0f} % of light"),
         ("Longest track without termination", both(crit))],
        [Graph("Delay against length", "Track length (mm)", "Delay (ps)", lines, hlines=_hline(goal, "ps"),
               vlines=[("termination needed beyond", crit)], marks=[(n, td * 1e12, f"{td * 1e12:.0f} ps")])],
        ["Inner layers are slower, because the board material is on all sides of the track.",
         f"This track is {'longer' if n > crit else 'shorter'} than the {crit:.0f} mm limit for a {v['rise']:g} ns edge, so "
         + ("reflections will show. Add a termination resistor." if n > crit else "it needs no termination."),
         "The limit is where the travel time passes one sixth of the rise time, a common rule of thumb."])


def _draw_delay(v):
    s = Sketch(front=False)
    w, h, c = 6.0, 5.0, 1.2                 # a clear picture: the length is what matters here
    y, x = 50.0, 14.0
    inner = v["where"] == "Inner layer"
    top = 2 * h if inner else h
    s.solids += [box(-x, x, -y - 8, y + 8, 0, top, "board"), box(-x, x, -y - 8, y + 8, -c, 0, "ground"),
                 box(-w / 2, w / 2, -y, y, h, h + c, "signal")]
    s.solids += [cyl(0, -y, 4.4, h, h + c, "signal"), cyl(0, y, 4.4, h, h + c, "signal")]
    s.dims += [Dim((0, -y, top + c), (0, y, top + c), (x + 5, 0, 0), "Track length", v["len"], "len"),
               Dim((-w / 2, -0.45 * y, top + c), (w / 2, -0.45 * y, top + c), (0, 0, 7), "Track width", v["w"], "w", views=("3d",)),
               Dim((-w / 2, 0.1 * y, top + c), (w / 2, 0.1 * y, top + c), (0, 0, 0), "Track width", v["w"], "w", views=("top",)),
               Dim((x, -y - 8, 0), (x, -y - 8, h), (5, 0, 0), "Height", v["h"], "h", views=("3d",))]
    s.labels += [((0, -y, top + c), "Driver", "both", (0, -1)), ((0, y, top + c), "Receiver", "both", (0, -1)),
                 ((-x * .62, 0, top), f"Signal travels {_rate(v) * v['len'] * 1e12:.0f} ps", "top", (0, 0))]
    s.arrows.append(((-x * .75, -y * .5, top + c), (-x * .75, y * .5, top + c)))
    s.scale = ["the length and the width are not to the same scale"]
    return s


# ---- 6: vias -----------------------------------------------------------

def _via_z(v):
    if v["pad"] >= v["anti"] - 0.05 or v["drill"] >= v["pad"]:
        return math.nan
    l, c = via_lc(v["len"], v["drill"], v["pad"], v["anti"], v["er"])
    return math.sqrt(l / c)


def _via_seen(v, f, z0=50.0):
    """Impedance seen into the via when the track behind it is a good z0 line."""
    l, c = via_lc(v["len"], v["drill"], v["pad"], v["anti"], v["er"])
    z, td, w = math.sqrt(l / c), math.sqrt(l * c), 2 * np.pi * f
    end = np.full(len(f), 1 / z0, complex)
    if v["stub"]:
        ls, cs = via_lc(v["stub"], v["drill"], v["pad"], v["anti"], v["er"])
        end = end + 1j * np.tan(w * math.sqrt(ls * cs)) / math.sqrt(ls / cs)
    y, t = 1 / z, 1j * np.tan(w * td)
    return 1 / (y * (end + y * t) / (y + end * t))


def _via(v):
    if v["drill"] >= v["pad"]:
        raise ValueError("The pad must be wider than the hole")
    if v["pad"] >= v["anti"] - 0.05:
        raise ValueError("The hole in the planes must be at least 0.05 mm wider than the pad")
    l, c = via_lc(v["len"], v["drill"], v["pad"], v["anti"], v["er"])
    z, goal = math.sqrt(l / c), v.get("target")
    f = np.geomspace(1e7, 2e10, 500)
    seen = _via_seen(v, f)
    s11 = 20 * np.log10(np.maximum(abs((seen - 50) / (seen + 50)), 1e-4))
    fs = {q.key: q for q in BY_KEY["via"].fields}
    an = np.unique(np.r_[np.linspace(v["pad"] + 0.1, max(3 * v["pad"], v["anti"] * 1.3), 24), v["anti"]])
    r = RHO_CU * v["len"] * 1e-3 / (math.pi * v["drill"] * PLATING * 1e-6)
    at3 = float(abs(_via_seen(v, np.array([3e9]))[0]))
    out = Answer(
        f"Via impedance {z:.1f} Ω",
        [("Via impedance", f"{z:.1f} Ω"), *_compare(z, goal), ("Inductance", eng(l, "H")), ("Capacitance", eng(c, "F")), ("Delay", f"{math.sqrt(l * c) * 1e12:.1f} ps"),
         ("Seen in a 50 Ω track at 3 GHz", f"{at3:.1f} Ω"), ("DC resistance", ohm(r)), ("Hole", both(v["drill"]))],
        [Graph("Impedance against frequency", "Frequency (Hz)", "|Z| seen in a 50 Ω track (Ω)", [("with this via", f, np.minimum(abs(seen), 500))], logx=True,
               hlines=[("50 Ω track", 50.0)]),
         Graph("Reflection against frequency", "Frequency (Hz)", "S11 (dB)", [("S11", f, s11)], logx=True, hlines=[("good below −20 dB", -20)]),
         Graph("Via impedance against plane hole", "Hole in the planes (mm)", "Impedance (Ω)", [("via", an, _sweep(_via_z, v, "anti", an))], hlines=_hline(goal, "Ω"),
               marks=[(v["anti"], z, f"{z:.1f} Ω")])],
        ["A bigger hole in the planes means less capacitance, so the impedance goes up.",
         "Put a ground via close to every signal via, so that the return current can change layers too.",
         "This is a simple formula. Below about 5 GHz it is close enough to choose sizes."])
    if v["stub"]:
        ls, cs = via_lc(v["stub"], v["drill"], v["pad"], v["anti"], v["er"])
        f0 = 1 / (4 * math.sqrt(ls * cs))
        out.summary.append(("Unused end resonates at", eng(f0, "Hz")))
        out.notes.insert(1, f"The unused end of the via blocks signals near {eng(f0, 'Hz')}. Keep it short, or have it drilled out.")
    return out


def _draw_via(v):
    s = Sketch(cut_note="Cut through the middle of the via")
    total = v["len"] + v["stub"]
    r, p, a = v["drill"] / 2, v["pad"] / 2, v["anti"] / 2
    x = max(2.4 * a, 0.55 * total)
    c = max(0.018 * 2 * x, 0.035)
    tw = min(p, 0.35)
    s.solids.append(box(-x, x, -x, x, 0, total, "board", holes=[(0, 0, r)]))
    for z in (total * 0.3, total * 0.7):
        s.solids.append(box(-x, x, -x, x, z - c / 2, z + c / 2, "ground", holes=[(0, 0, a)]))
    s.solids += [cyl(0, 0, p, total, total + c, "signal", r * 0.75), cyl(0, 0, p, -c, 0, "signal", r * 0.75),
                 cyl(0, 0, r, 0, total, "signal", r * 0.75), box(0.8 * p, x, -tw / 2, tw / 2, total, total + c, "signal")]
    if v["stub"]:
        s.solids.append(box(-x, -p * 0.8, -tw / 2, tw / 2, v["stub"] - c / 2, v["stub"] + c / 2, "signal"))
        s.solids.append(cyl(0, 0, p, v["stub"] - c / 2, v["stub"] + c / 2, "signal", r))
    else:
        s.solids.append(box(-x, -0.8 * p, -tw / 2, tw / 2, -c, 0, "signal"))
    u, z = 0.2 * x, total + c
    s.dims += [Dim((-r, 0, z), (r, 0, z), (0, 0, 1.0 * u), "Hole", v["drill"], "drill", push=1),
               Dim((-p, 0, z), (p, 0, z), (0, 0, 2.2 * u), "Pad", v["pad"], "pad", push=1),
               Dim((-a, 0, z), (a, 0, z), (0, 0, 3.4 * u), "Hole in the planes", v["anti"], "anti", push=1),
               Dim((x, 0, v["stub"]), (x, 0, total), (u, 0, 0), "Used length", v["len"], "len")]
    if v["stub"]:
        s.dims.append(Dim((x, 0, 0), (x, 0, v["stub"]), (u, 0, 0), "Unused end", v["stub"], "stub"))
    s.labels += [((-x * .8, 0, total * .7), "Ground plane", "front", (0, 0)), ((x * .8, 0, total), "Track", "front", (0, -1))]
    s.half = True
    return s


# ---- 7: pad with a ground cut ------------------------------------------

def _cut_xs(v):
    w, h, h2, t, cut = v["w"], v["h"], v["h2"], v["t"], v["cut"]
    far = max(12 * (h + h2), 3 * w, 2 * cut)
    z1, z2 = h2, h2 + t
    z3 = z2 + h
    x = max(w, cut) / 2 + far
    g = [(-x, x, z1, z2)] if cut < 1e-3 else [(-x, -cut / 2, z1, z2), (cut / 2, x, z1, z2)]
    die = [(0.0, z3, v["er"], 0.02)]
    return _xs([(-w / 2, w / 2, z3, z3 + t)], g, die, 0.0, z3 + t + max(12 * h, 3 * w), x)


def _cut(v):
    xs, goal = _cut_xs(v), v.get("target")
    p = solve(xs)
    z = p.z0
    none = solve(_cut_xs({**v, "cut": 0.0})).z0
    cs = np.unique(np.r_[np.linspace(0, max(3 * v["w"], 1.2 * v["cut"]), 19), v["cut"]])
    zc = np.array([solve(_cut_xs({**v, "cut": float(q)})).z0 for q in cs])
    best = float(zc.max())
    a = Answer(
        f"Pad impedance {z:.1f} Ω",
        [("Pad impedance", f"{z:.1f} Ω"), *_compare(z, goal), ("Without a cut", f"{none:.1f} Ω"), ("Cut width", both(v["cut"])),
         ("Cut compared with the pad", f"{v['cut'] / v['w']:.2f} times"), ("Pad width", both(v["w"]))],
        [Graph("Impedance against cut size", "Width of the ground cut (mm)", "Impedance (Ω)", [("pad", cs, zc)], hlines=_hline(goal, "Ω"),
               vlines=[("pad width", v["w"])], marks=[(v["cut"], z, f"{z:.1f} Ω")])],
        ["A pad is wider than its track, so its impedance is lower. A hole in the ground under it brings the impedance back up.",
         "The next ground plane below still counts. The closer it is, the bigger the cut must be.",
         "Cut the ground under signal pads only. Ground pads need the plane.",
         "This treats the pad as long. Without a cut, a real short pad looks milder: openEMS showed 40 Ω for a pad that is 27 Ω here.",
         "With a cut and the next plane about 1 mm lower, the two agreed within 2 Ω. With that plane only 0.2 mm lower, openEMS was about 6 Ω higher than this, so a slightly smaller cut is enough."],
        xsection=xs)
    if goal is not None and best < goal * 0.95:
        a.warnings.append(f"Even a very wide cut reaches only about {best:.0f} Ω, because the lower plane is close or the pad is wide.")
    return a


def _draw_cut(v):
    s = Sketch()
    w, h, h2, cut, ln = v["w"], v["h"], v["h2"], v["cut"], v["pl"]
    k = cut / w
    x = max(w, cut) / 2 + max(1.0 * w, 1.2 * h)
    y = max(ln, ln * k) / 2 + 0.7 * ln
    c = max(v["t"], 0.012 * 2 * x)
    z1 = h2; z2 = z1 + c; z3 = z2 + h
    s.solids += [box(-x, x, -y, y, 0, z3, "board"), box(-x, x, -y, y, -c, 0, "ground"),
                 box(-x, x, -y, y, z1, z2, "ground", holes=[(-cut / 2, cut / 2, -ln * k / 2, ln * k / 2)] if cut > 1e-3 else []),
                 box(-w / 2, w / 2, -ln / 2, ln / 2, z3, z3 + c, "signal"),
                 box(-0.17 * w, 0.17 * w, -y, -ln / 2, z3, z3 + c, "signal"), box(-0.17 * w, 0.17 * w, ln / 2, y, z3, z3 + c, "signal")]
    u = 0.16 * x
    zt = z3 + c
    s.dims += [Dim((-w / 2, 0, zt), (w / 2, 0, zt), (0, 0, 1.3 * u), "Pad width", w, "w"),
               Dim((-w / 2, -ln / 2, zt), (-w / 2, ln / 2, zt), (-1.2 * u, 0, 0), "Pad length", ln, "pl", views=("3d", "top")),
               Dim((x, 0, z2), (x, 0, z3), (u, 0, 0), "Height", h, "h"),
               Dim((x, 0, 0), (x, 0, z1), (u, 0, 0), "To the next plane", h2, "h2")]
    if cut > 1e-3:
        s.dims += [Dim((-cut / 2, 0, z1), (cut / 2, 0, z1), (0, 0, -z1 - c - 1.3 * u), "Ground cut", cut, "cut", views=("front",)),
                   Dim((-cut / 2, -ln * k / 2, z2), (cut / 2, -ln * k / 2, z2), (0, -(y - ln * k / 2) - 0.3 * ln, 0), "Ground cut", cut, "cut", views=("3d", "top"))]
    s.labels += [((-x * .8, 0, z1), "Ground", "front", (0, -1)), ((x * .5, -y, -c), "Next ground plane", "3d", (0, -1))]
    s.labels.append(((-x * .72, 0, 0), "Next ground plane", "front only", (0, 1)))
    s.see = True
    s.cut_note = "Cut through the middle of the pad"
    return s


# ---- 8: reflection and termination ---------------------------------------

def _wave(v, r, n=8192):
    """Voltage at the receiver, with termination resistor r or None."""
    z0, td = v["z0"], v["len"] * v["rate"] * 1e-12
    rise = v["rise"] * 1e-9
    series, par = v["how"] == "At the driver", v["how"] != "At the driver"
    rs = v["rd"] + (r if r is not None and series else 0.0)
    trip = abs((rs - z0) / (rs + z0))
    rounds = min(40.0, math.log(1e-3) / math.log(min(max(trip, 1e-3), 0.97)) + 2)
    slow = 5 * z0 * v["cl"] * 1e-12
    span = max(2 * td * rounds + 4 * rise + slow, 10 * rise)
    t, s, f = _step(rise, span, n)
    w = 2 * np.pi * f
    y = 1j * w * v["cl"] * 1e-12 + 1e-7
    if r is not None and par:
        y = y + 1 / max(r, 1e-3)
    cos, sin = np.cos(w * td), 1j * np.sin(w * td)
    h = 1 / (cos + z0 * sin * y + rs * (sin / z0 + cos * y))
    half = n // 2
    return t[:half] - span * 0.03, _to_time(s, h, n)[:half] * v["swing"]


def _over(t, y):
    """(overshoot %, settling time) against the final level."""
    end = y[int(len(y) * 0.95)]
    out = np.flatnonzero(abs(y - end) > 0.05 * abs(end))
    return max(y.max() / end - 1, 0) * 100, float(t[out[-1]]) if len(out) else 0.0


def _best_r(v):
    return max(v["z0"] - v["rd"], 0.0) if v["how"] == "At the driver" else v["z0"]


def _term(v):
    t, bare = _wave(v, None)
    t2, y = _wave(v, v["R"])
    (o1, s1), (o2, s2) = _over(t, bare), _over(t2, y)
    best = _best_r(v)
    td = v["len"] * v["rate"] * 1e-3
    stop = max(min(max(s1, s2) * 1.25, t[-1] * 0.9), 4 * v["rise"] * 1e-9)
    g = lambda r: (r - v["z0"]) / (r + v["z0"]) * 100
    load = g(v["R"]) if v["how"] != "At the driver" else 100.0
    src = g(v["rd"] + (v["R"] if v["how"] == "At the driver" else 0))
    rs = np.unique(np.r_[np.linspace(0 if v["how"] == "At the driver" else v["z0"] * 0.4, v["z0"] * 2, 21), v["R"]])
    ov = np.array([_over(*_wave(v, float(r), 4096))[0] for r in rs])
    a, b = t < stop, t2 < stop
    out = Answer(
        f"Overshoot {o1:.0f} % → {o2:.0f} %",
        [("Overshoot without the resistor", f"{o1:.0f} %"), ("Overshoot with it", f"{o2:.0f} %"), ("Resistor now", f"{v['R']:g} Ω"), ("Best resistor by formula", f"{best:.0f} Ω"),
         ("Reflected at the receiver", f"{load:+.0f} %"), ("Reflected at the driver", f"{src:+.0f} %"),
         ("One way delay", f"{td * 1e3:.0f} ps"), ("Settled without the resistor", eng(s1, "s")), ("Settled with it", eng(s2, "s"))],
        [Graph("Voltage at the receiver", "Time (ns)", "Voltage (V)", [("without the resistor", t[a] * 1e9, bare[a]), (f"with {v['R']:g} Ω", t2[b] * 1e9, y[b])],
               hlines=[(f"{v['swing']:g} V", v["swing"])]),
         Graph("Overshoot against resistor", "Resistor (Ω)", "Overshoot (%)", [("overshoot", rs, ov)], vlines=[("formula", best)], marks=[(v["R"], o2, f"{o2:.0f} %")])],
        ["When the wave meets a different impedance, part of it turns back. That is the ringing in the graph.",
         "At the driver: resistor = track impedance − driver impedance. It uses no steady current." if v["how"] == "At the driver" else
         "At the receiver: resistor = track impedance. It works for several receivers, but draws current all the time.",
         "Place the resistor right beside the " + ("driver." if v["how"] == "At the driver" else "last receiver.")])
    if v["how"] != "At the driver":
        out.summary.append(("Level that arrives", f"{y[int(len(y) * .95)]:.2f} V of {v['swing']:g} V"))
        out.summary.append(("Steady current while high", f"{v['swing'] / (v['rd'] + v['R']) * 1e3:.0f} mA"))
    return out


def _fill_term(v, blank):
    if "R" not in blank and v["R"] is not None and blank:
        return {}, "Typical values are used."
    r = round(_best_r(v), 1)
    if r <= 0:
        return {"R": 0.0}, "The driver's own impedance already covers the track, so no resistor is needed."
    return {"R": r}, f"Resistor found for a {v['z0']:g} Ω track."


def _draw_term(v):
    s = Sketch(front=False)
    y, x, h, c = 50.0, 16.0, 4.0, 1.0
    s.solids += [box(-x, x, -y - 22, y + 22, 0, h, "board"), box(-x, x, -y - 22, y + 22, -c, 0, "ground"),
                 box(-1.5, 1.5, -y, y, h, h + c, "signal"),
                 box(-9, 9, -y - 18, -y, h + c, h + 7, "chip"), box(-9, 9, y, y + 18, h + c, h + 7, "chip")]
    near = v["how"] == "At the driver"
    ry = -y + 14 if near else y - 14
    if near:
        s.solids += [box(-2.6, 2.6, ry - 5, ry + 5, h + c, h + 4, "part"), box(-2.7, 2.7, ry - 6, ry - 4, h + c * .9, h + 4.2, "solder"), box(-2.7, 2.7, ry + 4, ry + 6, h + c * .9, h + 4.2, "solder")]
        at = (0, ry, h + 4.2)
    else:
        s.solids += [box(1.5, 12, ry - 1.2, ry + 1.2, h, h + c, "ground"), box(3, 11, ry - 2.6, ry + 2.6, h + c, h + 4, "part"),
                     box(2, 4, ry - 2.7, ry + 2.7, h + c * .9, h + 4.2, "solder"), box(10, 12, ry - 2.7, ry + 2.7, h + c * .9, h + 4.2, "solder"),
                     cyl(13.6, ry, 1.6, 0, h + c, "ground", 0.7)]
        at = (7, ry, h + 4.2)
    s.dims.append(Dim((0, -y, h + 7), (0, y, h + 7), (x + 5, 0, 0), "Track length", v["len"], "len"))
    q = lambda k, u="Ω": "?" if v.get("_blank") and k in v["_blank"] else f"{v[k]:g} {u}"
    s.labels += [((0, -y - 9, h + 7), f"Driver {q('rd')}", "both", (0, 0)), ((0, y + 9, h + 7), "Receiver", "both", (0, 0)),
                 (at, f"Resistor {q('R')}", "both", (1, 0) if not near else (0, -1)), ((0, 4, h + c), f"Track {q('z0')}", "both", (0, -1))]
    s.scale = ["parts are drawn larger than they are"]
    return s


# ---- 9: knee frequency -------------------------------------------------

def _knee_of(v):
    return 350.0 / v["rise"]


def _knee(v):
    knee, clock, tr = _knee_of(v) * 1e6, v["clock"] * 1e6, v["rise"] * 1e-9
    d = v["duty"] / 100
    period = 1 / clock
    if tr / 0.8 > min(d, 1 - d) * period:
        raise ValueError(f"A {v['rise']:g} ns edge does not fit in a {v['clock']:g} MHz clock. Use a shorter rise time or a lower clock")
    n = np.arange(1, int(min(max(8 * knee / clock, 12), 1500)) + 1)
    ramp = tr / 0.8
    amp = 2 * v["swing"] * d * abs(np.sinc(n * d) * np.sinc(n * ramp / period))
    amp = np.where(amp < 1e-9 * v["swing"], np.nan, amp)
    f = n * clock
    env = 2 * v["swing"] * d * np.minimum(1, 1 / (np.pi * n * d)) * np.minimum(1, 1 / (np.pi * f * ramp))
    floor = np.nanmax(amp) * 1e-4
    keep = np.nan_to_num(amp) > floor
    inside = int(np.sum(keep & (f <= knee)))
    size = C0 / knee / math.sqrt(4.3) / 10 * 1e3
    return Answer(
        f"Knee frequency {eng(knee, 'Hz')}",
        [("Knee frequency", eng(knee, "Hz")), ("Rise time", f"{v['rise']:g} ns"), ("Clock", f"{v['clock']:g} MHz"), ("Harmonics up to the knee", f"{inside}"),
         ("Wavelength at the knee, on FR-4", both(C0 / knee / math.sqrt(4.3) * 1e3)), ("Tracks that act as antennas start near", both(size))],
        [Graph("Harmonics of the clock", "Frequency (Hz)", "Voltage (V)", [("harmonics", f[keep], amp[keep]), ("highest they can be", f, env)], logx=True, logy=True,
               vlines=[(f"knee {eng(knee, 'Hz')}", knee)], stems=True)],
        ["The edge sets the knee, not the clock. The clock only sets how far apart the harmonics are.",
         "Harmonics fade gently before the knee and quickly after it. It is a guide, not a wall.",
         "Double the rise time, and the knee halves. That is why slower edges are quieter.",
         "Knee = 0.35 ÷ rise time (10 to 90 %). Some books use 0.5, which gives a higher number."])


def _draw_knee(v):
    s = Sketch(top=False, grid=False)
    period, d = 1e3 / v["clock"], v["duty"] / 100
    ramp = v["rise"] / 0.8
    k = 100 / (1.45 * period)
    drawn = min(max(ramp * k, 5.0), 0.8 * min(d, 1 - d) * period * k)
    if abs(drawn - ramp * k) > 1e-6:
        s.scale.append("the edges are drawn slower than they are")
    P, D, A = period * k, d * period * k, 34.0
    x = -50.0
    pts = [(x, 0), (x + 8, 0)]
    a = x + 8
    pts += [(a + drawn, A), (a + D, A), (a + D + drawn, 0), (a + P, 0), (a + P + drawn, A), (max(50.0, a + P + drawn + 5), A)]
    end = pts[-1][0]
    s.solids += [box(x - 3, end + 3, -7, 7, -2.0, -1.2, "board"), ribbon(pts, -5, 5, 1.3, "signal")]
    lo, hi = 0.1, 0.9
    s.dims += [Dim((a + lo * drawn, -5, lo * A), (a + hi * drawn, -5, hi * A), (0, 0, 0), "Rise time", v["rise"], "rise", unit="ns", along="x", at=A + 9),
               Dim((a + drawn / 2, -5, 0), (a + P + drawn / 2, -5, 0), (0, 0, -11), "Period", period, "clock", unit="ns"),
               Dim((x, -5, 0), (x, -5, A), (-7, 0, 0), "Swing", v["swing"], "swing", unit="V")]
    s.labels += [((a + hi * drawn, -5, hi * A), "90 %", "front", (-1, 0)), ((a + lo * drawn, -5, lo * A), "10 %", "front", (1, 0)),
                 ((a + D * .55 + drawn, -5, A * .5), f"Knee {_knee_of(v):.4g} MHz", "both", (0, 0))]
    s.front_name = "The signal over time"
    s.axes = False
    return s


# ---- 10: crosstalk -----------------------------------------------------

def _talk_xs(v):
    g, w = v["gap"], v["w"]
    return (_inner if v["where"] == "Inner layer" else _outer)(v, [(-g / 2 - w, -g / 2), (g / 2, g / 2 + w)])


def _noise_waves(v):
    p = solve(_talk_xs(v))
    t, (vn, vf, xn, xf) = _coupled_waveforms(p, v["len"], v["rise"] * 1e-9, v["swing"], p.z0)
    return p, t, xn * 1e3, xf * 1e3, vf


def _peak(y):
    return float(y[np.argmax(abs(y))])


def _noise(v):
    _, _, near, far, _ = _noise_waves(v)
    return max(abs(_peak(near)), abs(_peak(far)))


def _talk(v):
    p, t, near, far, vf = _noise_waves(v)
    goal = v.get("target")
    a, b = _peak(near), _peak(far)
    worst = max(abs(a), abs(b))
    td = math.sqrt(p.L[0, 0] * p.C[0, 0]) * v["len"] * 1e-3
    stop = np.searchsorted(t, 3 * td + 3 * v["rise"] * 1e-9)
    f = next(q for q in BY_KEY["crosstalk"].fields if q.key == "gap")
    gs = _around(f, v["gap"], 15, 4)
    rows = [_noise_waves({**v, "gap": float(g)}) for g in gs]
    share = worst / v["swing"] / 10
    return Answer(
        f"Noise {worst:.0f} mV",
        [("Largest noise", f"{worst:.0f} mV"), ("Share of the swing", f"{share:.1f} %"), *([("Against the limit", "below it" if worst <= goal * 1.005 else "above it")] if goal else []),
         ("Near the driver", f"{a:.0f} mV"), ("At the far end", f"{b:.0f} mV"), ("Gap", both(v["gap"])), ("Middle to middle", both(v["gap"] + v["w"])),
         ("Track impedance", f"{p.z0:.1f} Ω")],
        [Graph("Noise against gap", "Gap between the tracks (mm)", "Noise (mV)", [("near end", gs, np.array([abs(_peak(r[2])) for r in rows])),
                                                                                    ("far end", gs, np.array([abs(_peak(r[3])) for r in rows]))],
               hlines=_hline(goal, "mV"), marks=[(v["gap"], worst, f"{worst:.0f} mV")]),
         Graph("Noise over time", "Time (ns)", "Noise (mV)", [("near end", t[:stop] * 1e9, near[:stop]), ("far end", t[:stop] * 1e9, far[:stop])])],
        ["More gap, a closer plane, a shorter parallel run or a slower edge all reduce the noise.",
         "3 track widths from middle to middle is a common first choice. "
         + ("This pair has that." if v["gap"] + v["w"] >= 3 * v["w"] - 1e-9 else f"Here that means a gap of {both(2 * v['w'])}."),
         "Both tracks are taken as well terminated. Without termination the noise can double."], xsection=_talk_xs(v))


def _draw_talk(v):
    g, w = v["gap"], v["w"]
    q = [(-g / 2 - w, -g / 2), (g / 2, g / 2 + w)]
    s, x, y, c, top = _tracks(v, q, "inner" if v["where"] == "Inner layer" else "outer", second="second")
    _common_dims(s, v, x, y, c, top, q[0], True)
    z = v["h"] + c
    zz = top + c if top else z
    s.dims += [Dim((-g / 2, -y, z), (g / 2, -y, z), (0, 0, zz - z + 2.3 * 0.16 * x), "Gap", g, "gap", push=1),
               Dim((x, -y, zz), (x, y, zz), (0.2 * x, 0, 0), "Parallel length", v["len"], "len", views=("3d", "top"))]
    s.labels += [((np.mean(q[0]), y * .3, z), "Noisy track", "top", (0, -1)), ((np.mean(q[1]), y * .3, z), "Quiet track", "top", (0, 1))]
    s.scale.append("the parallel length is drawn shorter than it is")
    return s


# ---- 11: capacitors ----------------------------------------------------

#           length, width, height of the body, mm
BODY = {"0201": (0.6, 0.3, 0.3), "0402": (1.0, 0.5, 0.5), "0603": (1.6, 0.8, 0.8), "0805": (2.0, 1.25, 1.25), "1206": (3.2, 1.6, 1.6), "1210": (3.2, 2.5, 2.5)}
CHOICES = [(10e-9, "0402"), (100e-9, "0402"), (1e-6, "0402"), (1e-6, "0603"), (10e-6, "0805"), (47e-6, "1210")]


def typical(c, size):
    """(ESR, ESL) of an ordinary ceramic part, as the supply impedance tool assumes them."""
    esl, esr = PACKAGES[size]
    return max(esr, 0.02 * (1e-7 / c) ** 0.5), esl


def _caps(v):
    out = []
    for r in v["caps"]:
        c = r["C"]
        if not c or not r["n"]:
            continue
        esr, esl = typical(c, r["size"])
        out.append({"C": c, "size": r["size"], "n": int(r["n"]), "ESR": r.get("ESR") or esr, "ESL": r.get("ESL") or esl, "Lmount": v["mount"] * 1e-9,
                    "name": f"{r['n']} × {eng(c, 'F')} {r['size']}"})
    return out


def _rail(v, caps, f):
    w = 2j * np.pi * f
    y = 1 / (0.01 + w * 10e-9) + w * v["plane"] * 1e-9 / (1 + w * v["plane"] * 1e-9 * 0.003)
    for c in caps:
        y = y + c["n"] / z_cap(c, f)
    return abs(1 / y)


def peaks_of(f, z):
    """[(frequency, impedance)] of the anti-resonance peaks: higher than both sides by at least 15 %."""
    out = []
    for k in range(1, len(z) - 1):
        if z[k] > z[k - 1] and z[k] >= z[k + 1]:
            left = z[:k].min() if not out else z[np.searchsorted(f, out[-1][0]):k].min()
            after = z[k:]
            higher = np.flatnonzero(after > z[k])
            right = after[:higher[0]].min() if len(higher) else after.min()
            if z[k] > 1.15 * left and z[k] > 1.15 * right:
                out.append((float(f[k]), float(z[k])))
    return out


F_CAP = np.geomspace(1e4, 1e9, 1201)


def _bank(v):
    caps = _caps(v)
    if not caps:
        raise ValueError("Add at least one capacitor with a value, for example 100nF")
    f = F_CAP
    z = _rail(v, caps, f)
    goal = v.get("target")
    top = v["fmax"] * 1e6
    peaks = peaks_of(f, z)
    see = (f > 1e5) & (f <= max(top, 2e6))
    low = f[see][np.argmin(z[see])]
    rows = []
    for c in caps:
        f0 = 1 / (2 * np.pi * math.sqrt(c["C"] * (c["ESL"] + c["Lmount"])))
        rows.append([c["name"], eng(f0, "Hz"), f"{c['ESR'] / c['n'] * 1e3:.3g}", f"{c['ESR'] * 1e3:.3g}", f"{(c['ESL'] + c['Lmount']) * 1e9:.2f}"])
    summary = [("Lowest impedance", f"{ohm(z[see].min())} at {eng(low, 'Hz')}"), ("Capacitors", str(sum(c["n"] for c in caps))),
               ("Total capacitance", eng(sum(c["n"] * c["C"] for c in caps), "F")), ("Anti-resonance peaks", str(len(peaks)))]
    head = f"Lowest {ohm(z[see].min())} at {eng(low, 'Hz')}"
    warn = []
    if goal is not None:
        g = goal * 1e-3
        bad = f[(z > g) & (f <= top)]
        head = f"Meets {goal:g} mΩ" if not len(bad) else f"Above {goal:g} mΩ from {eng(bad[0], 'Hz')}"
        summary.insert(0, ("Target up to " + eng(top, "Hz"), "met" if not len(bad) else f"not met from {eng(bad[0], 'Hz')}"))
    over = [q for q in peaks if goal is not None and q[1] > goal * 1e-3 and q[0] <= top]
    if over:
        warn.append("Peaks above the target: " + ", ".join(f"{ohm(q[1])} at {eng(q[0], 'Hz')}" for q in over)
                    + ". A value between the two neighbours, or more of the same value, lowers a peak.")
    each = [(c["name"], f, abs(z_cap(c, f)) / c["n"]) for c in caps[:7]]
    lim = [(f"target {goal:g} mΩ", goal * 1e-3)] if goal is not None else []
    marks = [(q[0], q[1], f"peak {ohm(q[1])}") for q in sorted(peaks, key=lambda q: -q[1])[:5]]
    return Answer(head, summary,
                  [Graph("Impedance against frequency", "Frequency (Hz)", "|Z| (Ω)", [("all together", f, z), *each], logx=True, logy=True, hlines=lim, marks=marks, lead=True)],
                  ["Each capacitor is a V: it works best at its lowest point. Above that it behaves like a coil.",
                   "Between two Vs the parts can fight each other and make a peak. That is anti-resonance.",
                   "The curve includes a supply of 10 mΩ and 10 nH. Values fall with DC voltage, so enter the value at your supply voltage."],
                  warn, (["Capacitors", "Lowest point", "There (mΩ)", "ESR each (mΩ)", "ESL + mounting (nH)"], rows))


def _fill_caps(v, blank):
    goal = v.get("target")
    rows = [dict(r) for r in v["caps"]]
    changed = 0
    for r in rows:
        if r["C"] and r["size"] in PACKAGES:
            esr, esl = typical(r["C"], r["size"])
            for k, x in (("ESR", esr), ("ESL", esl)):
                if not r.get(k):
                    r[k] = float(f"{x:.3g}"); changed += 1
            if not r["n"]:
                r["n"] = 1; changed += 1
    rows = [r for r in rows if r["C"]]
    if goal is None:
        return {"caps": rows}, "Typical ESR and ESL are filled in. Type a target impedance and press Auto to get a set of capacitors." if changed else \
            "Type a target impedance and press Auto to get a set of capacitors."
    f = np.geomspace(1e4, v["fmax"] * 1e6, 240)
    start = sum(r["n"] for r in rows)
    ratio = lambda q: _rail(v, _caps({**v, "caps": q}), f) / (goal * 1e-3)
    score = lambda r: float(np.sum(np.maximum(np.log(np.maximum(r, 1e-9) / 0.97), 0) ** 2))
    now = score(ratio(rows))
    while now > 0 and sum(r["n"] for r in rows) < start + 60:
        best = None
        for c, size in CHOICES:
            for more in (1, 3):
                q = [dict(r) for r in rows]
                same = next((r for r in q if r["size"] == size and abs(r["C"] / c - 1) < 1e-6), None)
                if same:
                    same["n"] += more
                else:
                    esr, esl = typical(c, size)
                    q.append({"C": c, "size": size, "n": more, "ESR": float(f"{esr:.3g}"), "ESL": esl})
                got = score(ratio(q))
                gain = (now - got) / more ** 0.8
                if best is None or gain > best[0]:
                    best = (gain, got, q)
        if best[0] <= 1e-6 * now:
            break
        now, rows = best[1], best[2]
    r = ratio(rows)
    text = f"{sum(q['n'] for q in rows)} capacitors in all."
    if r.max() > 1.0:
        k = int(np.argmax(r > 1.0))
        text = f"{text} The target is still passed from {eng(f[k], 'Hz')}. The inductance of the mounting limits it there: use shorter tracks, more vias or a closer plane pair."
    else:
        text += f" They meet {goal:g} mΩ up to {v['fmax']:g} MHz."
    return {"caps": sorted(rows, key=lambda q: -q["C"])}, text


def _draw_caps(v):
    s = Sketch(swap=False)
    caps = _caps(v)
    parts = [c for c in caps for _ in range(min(c["n"], 3))][:9] or [{"C": 1e-7, "size": "0402", "name": "?", "n": 1}]
    step = max(BODY[c["size"]][1] for c in parts) + 1.0
    x = step * len(parts) / 2 + 0.6
    long = max(BODY[c["size"]][0] for c in parts)
    y = long / 2 + 1.5
    h, c_ = 0.5, 0.05
    s.solids += [box(-x, x, -y, y, 0, h, "board"), box(-x, x, -y, y, 0.18, 0.22, "ground"), box(-x, x, -y, y, 0.30, 0.34, "second")]
    seen = {}
    for i, c in enumerate(parts):
        l, w, hh = BODY[c["size"]]
        cx = -x + 0.6 + step * (i + 0.5)
        e = 0.22 * l
        s.solids += [box(cx - w / 2, cx + w / 2, -l / 2 + e, l / 2 - e, h + c_, h + c_ + hh, "cap"),
                     box(cx - w / 2, cx + w / 2, -l / 2, -l / 2 + e, h + c_, h + c_ + hh, "solder"),
                     box(cx - w / 2, cx + w / 2, l / 2 - e, l / 2, h + c_, h + c_ + hh, "solder")]
        for k in (-1, 1):
            s.solids += [box(cx - w / 2 - .05, cx + w / 2 + .05, *sorted((k * (l / 2 - e), k * (l / 2 + 0.75))), h, h + c_, "signal"),
                         cyl(cx, k * (l / 2 + 0.5), 0.15, 0.18, h + c_ * 1.2, "hole")]
        if c["name"] not in seen:
            seen[c["name"]] = i
            s.labels.append(((cx, 0, h + c_ + hh), c["name"].replace(" × ", "× "), "3d", (0, 1)))
            s.labels.append(((cx, -l / 2 - 0.75, h + c_), c["name"].split(" ")[2] + " " + c["name"].split(" ")[3] if c["name"] != "?" else "?", "top", (0, -1)))
    big = max(range(len(parts)), key=lambda i: BODY[parts[i]["size"]][0])
    l, w, hh = BODY[parts[big]["size"]]
    cx = -x + 0.6 + step * (big + 0.5)
    z = h + c_ + hh
    s.dims += [Dim((cx, -l / 2, z), (cx, l / 2, z), (-x - cx - 1.6, 0, 0), "Body length", l, "", views=("3d", "top")),
               Dim((cx - w / 2, 0, z), (cx + w / 2, 0, z), (0, 0, 0.7), "Body width", w, "", views=("front",)),
               Dim((x, 0, h + c_), (x, 0, z), (0.4, 0, 0), "Body height", hh, "", views=("front",), reach=(cx + w / 2, 0, z))]
    s.labels += [((-x * .62, -y, 0.2), "Ground plane", "front", (0, -1)), ((x * .62, -y, 0.32), "Supply plane", "front", (0, -1))]
    s.cut_note = "Cut through the middle of the capacitors"
    if sum(c["n"] for c in caps) > len(parts):
        s.scale.append(f"{len(parts)} of {sum(c['n'] for c in caps)} capacitors are drawn")
    return s


# ---- 12: track current -------------------------------------------------

def _heat(v, amps=None, w=None):
    """Temperature rise from IPC-2221, in °C."""
    k = 0.024 if v["where"] == "Inner layer" else 0.048
    area = (v["w"] if w is None else w) / MIL * v["t"] / MIL
    return (np.asarray(amps if amps is not None else v["amps"], float) / (k * area ** 0.725)) ** (1 / 0.44)


def _limit(v, rise):
    k = 0.024 if v["where"] == "Inner layer" else 0.048
    return k * rise ** 0.44 * (v["w"] / MIL * v["t"] / MIL) ** 0.725


def _current(v):
    dt, goal = float(_heat(v)), v.get("target")
    r25 = RHO_CU * v["len"] * 1e-3 / (v["w"] * v["t"] * 1e-6)
    hot = min(dt, 300)
    r = r25 * (1 + 0.0039 * (v["ambient"] + hot - 20))
    top = max(_limit(v, 60), v["amps"] * 1.2)
    i = np.linspace(0, top, 80)
    cool = v["w"] * max((dt / 20) ** (0.44 / 0.725), 1) * 1.5            # wide enough to show where it gets cool
    ws = np.unique(np.r_[np.geomspace(v["w"] / 4, max(4 * v["w"], cool), 60), v["w"]])
    curves = [(q, i, _heat({**v, "where": q}, i)) for q in ("Outer layer", "Inner layer")]
    cap = lambda y: np.where(y <= 120, y, np.nan)
    a = Answer(
        f"Gets {dt:.0f} °C warmer" if dt < 300 else "Far too hot",
        [("Temperature rise", f"{dt:.1f} °C" if dt < 300 else "above 300 °C"), *([("Against the limit", "below it" if dt <= goal * 1.005 else "above it")] if goal else []),
         ("Track temperature", f"{v['ambient'] + dt:.0f} °C" if dt < 300 else "above 300 °C"), ("Current for 10 °C rise", f"{_limit(v, 10):.2f} A"), ("Current for 20 °C rise", f"{_limit(v, 20):.2f} A"),
         ("Resistance when warm", ohm(r)), ("Voltage drop", f"{v['amps'] * r * 1e3:.1f} mV"), ("Heat in the track", eng(v["amps"] ** 2 * r, "W")),
         ("Current density", f"{v['amps'] / (v['w'] * v['t']):.1f} A/mm²"), ("Track width", both(v["w"]))],
        [Graph("Temperature rise against current", "Current (A)", "Temperature rise (°C)", [(n, x, cap(y)) for n, x, y in curves], hlines=_hline(goal, "°C"),
               marks=[(v["amps"], min(dt, 120), f"{dt:.0f} °C")] if dt <= 120 else []),
         Graph("Temperature rise against width", "Track width (mm)", "Temperature rise (°C)", [(v["where"], ws, cap(_heat(v, w=ws)))], hlines=_hline(goal, "°C"),
               marks=[(v["w"], dt, f"{dt:.0f} °C")] if dt <= 120 else [])],
        ["A wider or thicker track has less resistance, so it stays cooler.",
         "Inner tracks get rid of heat less easily, so this rule gives them half the current.",
         "This is the IPC-2221 rule. It is careful: planes nearby make a real track cooler."])
    if v["w"] / MIL > 400 or v["amps"] > 35:
        a.warnings.append("The rule was made for tracks up to 10 mm wide and 35 A. This is outside it.")
    if dt > 60:
        a.warnings.append("Above 60 °C of rise is too hot for most boards. Use a wider track, thicker copper or more layers.")
    return a


def _draw_current(v):
    s = Sketch()
    w = v["w"]
    x = max(1.5 * w, 0.5)
    y = x * 1.0
    dt = float(_heat(v))
    inner = v["where"] == "Inner layer"
    h = 0.45 * x
    c = max(v["t"], 0.03 * x)
    s.solids += [box(-x, x, -y, y, 0, 2 * h if inner else h, "board"), box(-w / 2, w / 2, -y, y, h, h + c, "heat", heat=min(dt / 60, 1.0))]
    top = 2 * h if inner else h + c
    u = 0.16 * x
    s.dims += [Dim((-w / 2, -y, h + c), (w / 2, -y, h + c), (0, 0, top - h - c + 1.4 * u), "Track width", w, "w"),
               Dim((x, -y, h), (x, -y, h + c), (u, 0, 0), "Copper", v["t"], "t", reach=(w / 2, -y, h + c)),
               Dim((-x, -y, top), (-x, y, top), (-u, 0, 0), "Track length", v["len"], "len", views=("3d", "top"))]
    s.arrows.append(((0, -y * .6, top + 0.02 * x), (0, y * .6, top + 0.02 * x)))
    s.labels += [((w * .5, 0.15 * y, top), f"{v['amps']:g} A", "top+3d", (0, 1)), ((0, -y, h), "inside the board" if inner else "on the surface", "front", (0, -1))]
    s.scale.append("the length is not to scale")
    if c > v["t"] * 1.01:
        s.scale.append("copper is drawn thicker than it is")
    return s


# ---- 13: antennas ------------------------------------------------------

MAIN = {"Patch": "Patch length", "Inverted F": "Arm length", "Dipole": "Total length"}


@lru_cache(maxsize=512)
def _design(kind, f0, er, h, tand):
    return design(kind, f0, er, h, tand)


def _tuned_to(v):
    """Frequency (GHz) at which the design has the wanted length."""
    kind, want = v["kind"], v["size"]
    size = lambda f: _design(kind, float(f), v["er"], v["h"], v["tand"]).dims[MAIN[kind]]
    a, b = 0.3e9, 30e9
    if want > size(a) or want < size(b):
        raise ValueError(f"{MAIN[kind]} of {both(want)} is outside 0.3 to 30 GHz")
    for _ in range(26):
        m = math.sqrt(a * b)
        a, b = (m, b) if size(m) > want else (a, m)
    return math.sqrt(a * b) / 1e9


def _antenna(v):
    f0 = _tuned_to(v) * 1e9
    a = _design(v["kind"], f0, v["er"], v["h"], v["tand"])
    f = np.linspace(0.75 * f0, 1.25 * f0, 501)
    x = f / f0
    lam = C0 / f0 * 1e3
    if v["kind"] == "Patch":
        w, l = a.dims["Patch width"], a.dims["Patch length"]
        bw = 3.77 * (v["er"] - 1) / v["er"] ** 2 * w / l * v["h"] / lam          # Jackson, SWR below 2, no loss
        q_rad = 1 / (math.sqrt(2) * bw)
        skin = math.sqrt(RHO_CU / (math.pi * f0 * MU0)) * 1e3
        q = 1 / (1 / q_rad + v["tand"] + skin / v["h"])
        z = 50 / (1 + 1j * q * (x - 1 / x))
        eff = q / q_rad
    elif v["kind"] == "Dipole":
        arm, r = a.dims["Total length"] / 2, a.dims["Arm width"] / 4
        z = 73 * x ** 2.3 - 1j * 120 * (math.log(arm / r) - 1) / np.tan(np.pi / 2 * x)
        eff = None
    else:
        z = 50 / (1 + 1j * Q_IFA * (x - 1 / x))
        eff = None
    s11 = 20 * np.log10(np.maximum(abs((z - v["zf"]) / (z + v["zf"])), 1e-3))
    k = int(np.argmin(s11))
    ok = f[s11 < -10]
    goal = v.get("target")
    others = [(n, both(q)) for n, q in a.dims.items() if n != MAIN[v["kind"]]]
    out = Answer(
        f"Tuned to {f0 / 1e9:.3f} GHz",
        [("Tuned to", f"{f0 / 1e9:.3f} GHz"), *_compare(f0 / 1e9, goal), (MAIN[v["kind"]], both(v["size"])), *others,
         ("Estimated best match", f"{s11[k]:.0f} dB"), ("Estimated band below −10 dB", f"{eng(ok[0], 'Hz')} to {eng(ok[-1], 'Hz')}" if len(ok) else "none"),
         ("Wavelength in air", both(lam)), *([("Estimated efficiency", f"{eff * 100:.0f} %")] if eff else [])],
        [Graph("Match against frequency", "Frequency (Hz)", "S11 (dB)", [("reflected", f, s11)], hlines=[("good below −10 dB", -10)],
               vlines=[("target", goal * 1e9)] if goal and f[0] < goal * 1e9 < f[-1] else [], marks=[(f[k], s11[k], eng(f[k], "Hz", 4))]),
         Graph("Impedance against frequency", "Frequency (Hz)", "|Z| (Ω)", [("antenna", f, abs(z))], hlines=[(f"feed line {v['zf']:g} Ω", v["zf"])])],
        ["A longer antenna works at a lower frequency.",
         a.note, "These are textbook sizes, and the match is an estimate. Run Antenna design (openEMS) before you order boards."])
    shift = {"Dipole": "about 10 % lower", "Inverted F": "about 10 % higher"}.get(v["kind"])
    if shift:
        out.warnings.append(f"openEMS found this type tuned {shift} than the textbook size says, at 2.45 GHz on 1.6 mm FR-4. Antenna design (openEMS) corrects the length for you.")
    return out


Q_IFA = 6.5             # from the bandwidth that openEMS gives for this design at 2.45 GHz


def _draw_antenna(v):
    a = _design(v["kind"], _tuned_to(v) * 1e9, v["er"], v["h"], v["tand"])
    s = Sketch(front=False, swap=False)
    x0, y0, x1, y1 = a.board
    h, size = a.h, max(x1 - x0, y1 - y0)
    c = max(0.035, 0.006 * size)
    s.solids.append(box(x0, x1, y0, y1, 0, h, "board"))
    for ps, z, m in ((a.top, h, "signal"), (a.bottom, -c, "ground")):
        for p in ps:
            for q in getattr(p, "geoms", [p]):
                s.solids.append(plate(q, z, z + c, m))
    d, u, z = a.dims, 0.07 * size, h + c
    if v["kind"] == "Patch":
        w, l = d["Patch width"], d["Patch length"]
        s.dims += [Dim((-w / 2, l, z), (w / 2, l, z), (0, 1.5 * u, 0), "Patch width", w, ""), Dim((w / 2, 0, z), (w / 2, l, z), (1.5 * u, 0, 0), "Patch length", l, "size"),
                   Dim((-w / 2, 0, z), (-w / 2, d["Inset depth"], z), (-1.5 * u, 0, 0), "Inset", d["Inset depth"], ""),
                   Dim((-d["Feed width"] / 2, y0, z), (d["Feed width"] / 2, y0, z), (0, -1.0 * u, 0), "Feed width", d["Feed width"], "")]
    elif v["kind"] == "Dipole":
        l, w = d["Total length"], d["Arm width"]
        s.dims += [Dim((-l / 2, w / 2, z), (l / 2, w / 2, z), (0, 0.75 * abs(y1), 0), "Total length", l, "size"), Dim((-l / 2, -w / 2, z), (-d["Feed gap"] / 2, -w / 2, z), (0, -0.55 * abs(y1), 0), "Arm", d["Arm length"], ""),
                   Dim((l / 2, -w / 2, z), (l / 2, w / 2, z), (1.4 * u, 0, 0), "Arm width", w, "")]
        s.labels.append(((0, 0, z), "Feed", "both", (0, -1)))
    else:
        g = a.board
        xa = g[0] + 2
        top = d["Height above ground"] + d["Track width"]
        s.dims += [Dim((xa, top, z), (xa + d["Arm length"], top, z), (0, 1.6 * u, 0), "Arm length", d["Arm length"], "size"),
                   Dim((xa + d["Arm length"], 0, z), (xa + d["Arm length"], d["Height above ground"], z), (max(g[2] - xa - d["Arm length"], 0) + u, 0, 0), "Height above ground", d["Height above ground"], ""),
                   Dim((xa + .5, 0, z), (xa + d["Short to feed"] + .5, 0, z), (0, -1.4 * u, 0), "Short to feed", d["Short to feed"], "")]
        s.labels.append((((g[0] + g[2]) / 2, g[1] / 2, z), "Ground plane", "both", (0, 0)))
    s.dims.append(Dim((x1, y0, 0), (x1, y0, h), (u, 0, 0), "Board", h, "h", views=("3d",)))
    if c > 0.04:
        s.scale.append("copper is drawn thicker than it is")
    return s


# ---- the list ----------------------------------------------------------

H2 = length("h2", "Height to the upper plane", 0.2, 0.03, 5)
WHERE = Field("where", "Track is on", "Outer layer", kind="choice", choices=("Outer layer", "Inner layer"))
inner = lambda v: v.get("where") == "Inner layer"
outer = lambda v: not inner(v)
H2_IN = length("h2", "Height to the upper plane", 0.2, 0.03, 5, when=inner)
MASK_OUT = Field("mask", "Solder mask", "Yes", kind="choice", choices=("Yes", "No"), tip=MASK.tip, when=outer)


def _pick(*keys):
    """Board values for a calculator that has only some of the layer fields."""
    return lambda b: {k: q for k, q in _outer_board(b).items() if k in keys}


def _cut_board(b):
    if len(b.copper) < 3:
        return _pick("h", "t", "er")(b)
    return {**_pick("h", "t", "er")(b), "h2": round(b.copper[1].z0 - b.copper[2].z1, 4)}


ALL = [
    Calculator("microstrip", "Track on an outer layer (microstrip)", "Impedance", "The impedance of a track on the top or bottom of the board, with a ground plane under it.",
               [W_, H_, T_, ER_, TD_, MASK], _micro, _draw_micro, Z_, _z(_outer), ("w", "h"), board=_outer_board),
    Calculator("stripline", "Track on an inner layer (stripline)", "Impedance", "The impedance of a track inside the board, between two ground planes.",
               [length("w", "Track width", 0.15, 0.05, 10), length("h", "Height to the lower plane", 0.2, 0.03, 5), H2, T_, ER_, TD_], _strip, _draw_strip, Z_, _z(_inner), ("w", "h", "h2"), board=_inner_board),
    Calculator("coplanar", "Track with ground beside it (coplanar)", "Impedance", "The impedance of a track with ground copper on both sides, as used for antennas and radio.",
               [W_, length("gap", "Gap to the ground beside it", 0.2, 0.05, 5), H_, Field("under", "Plane underneath", "Yes", kind="choice", choices=("Yes", "No")), T_, ER_, TD_, MASK],
               _cpw, _draw_cpw, Z_, _z(_cpw_xs), ("w", "gap", "h"), board=_outer_board),
    Calculator("pair", "Differential pair", "Impedance", "Two tracks that carry opposite signals, as in USB and Ethernet.",
               [WHERE, length("w", "Track width", 0.2, 0.05, 5), length("gap", "Gap between the tracks", 0.2, 0.05, 5), H_, H2_IN, T_, ER_, TD_, MASK_OUT],
               _diff, _draw_pair, num("target", "Target impedance (optional)", 100.0, "Ω", 40, 200), _zdiff, ("w", "gap", "h"), board=_outer_board),
    Calculator("via", "Via", "Impedance", "What a signal sees when it goes through a via to another layer.",
               [length("drill", "Hole", 0.3, 0.1, 1.5), length("pad", "Pad", 0.6, 0.2, 3), length("anti", "Hole in the planes", 0.9, 0.3, 5, "The clearance around the via in each plane, also called the antipad"),
                length("len", "Used length", 1.5, 0.1, 6, "From the layer the signal comes from to the layer it goes to"),
                length("stub", "Unused end", 0.0, 0.1, 5, "The part of the via beyond the layer the signal leaves on", zero=True), ER_],
               _via, _draw_via, Z_, _via_z, ("anti", "pad", "drill"), board=lambda b: {"er": b.dielectrics[0].er, "len": round(b.thickness, 3)}),
    Calculator("padcut", "Pad with a ground cut", "Impedance", "How big a hole to cut in the ground under a pad, so that the pad matches its track.",
               [length("w", "Pad width", 0.9, 0.1, 6, "Across the track"), length("pl", "Pad length", 0.95, 0.1, 10, "Along the track. For the drawing only"),
                length("cut", "Width of the ground cut", 1.17, 0.05, 12, zero=True), H_, length("h2", "From there to the next plane", 1.06, 0.03, 5), T_, ER_],
               _cut, _draw_cut, Z_, lambda v: solve(_cut_xs(v)).z0, ("cut",), board=_cut_board),
    Calculator("delay", "Delay", "Signals", "How long a signal takes to travel along a track, and when the track is long enough to need termination.",
               [length("len", "Track length", 50.0, 1, 1000), WHERE, length("w", "Track width", 0.3, 0.05, 10), H_, H2_IN, T_, ER_, num("rise", "Rise time", 1.0, "ns", 0.05, 20, "10 to 90 %, from the driver datasheet")],
               _delay, _draw_delay, num("target", "Target delay (optional)", None, "ps", 10, 5000), lambda v: _rate(v) * v["len"] * 1e12, ("len",), board=_pick("h", "t", "er")),
    Calculator("termination", "Reflection and termination", "Signals", "The ringing on a track, and the resistor that stops it.",
               [num("rd", "Driver impedance", 15.0, "Ω", 1, 150, "From the chip's datasheet or IBIS file"), num("z0", "Track impedance", 50.0, "Ω", 20, 150),
                length("len", "Track length", 100.0, 1, 1000), num("rate", "Delay per mm", 6.0, "ps", 3.3, 10, "About 6 on an outer layer and 7 on an inner layer of FR-4"),
                num("rise", "Rise time", 0.5, "ns", 0.05, 20), num("swing", "Signal swing", 3.3, "V", 0.2, 12), num("cl", "Receiver capacitance", 3.0, "pF", 0.1, 50, zero=True),
                Field("how", "Resistor is", "At the driver", kind="choice", choices=("At the driver", "At the receiver")),
                num("R", "Resistor", 35.0, "Ω", 1, 300, "Leave it empty and press Auto to get the matching value", zero=True)],
               _term, _draw_term, fill=_fill_term),
    Calculator("knee", "Knee frequency", "Signals", "How high in frequency a signal reaches. The edge decides, not the clock.",
               [num("rise", "Rise time", 1.0, "ns", 0.05, 50, "10 to 90 %"), num("clock", "Clock frequency", 25.0, "MHz", 0.1, 1000), num("duty", "Time high", 50.0, "%", 5, 95), num("swing", "Signal swing", 3.3, "V", 0.2, 12)],
               _knee, _draw_knee, num("target", "Target knee (optional)", None, "MHz", 5, 5000), _knee_of, ("rise",)),
    Calculator("crosstalk", "Crosstalk", "Signals", "The noise that one track puts on the track beside it.",
               [WHERE, length("w", "Track width", 0.2, 0.05, 5), length("gap", "Gap between the tracks", 0.2, 0.05, 10), length("len", "Parallel length", 50.0, 1, 500), H_, H2_IN, T_, ER_, TD_, MASK_OUT,
                num("rise", "Rise time", 0.5, "ns", 0.05, 20), num("swing", "Signal swing", 3.3, "V", 0.2, 12)],
               _talk, _draw_talk, num("target", "Highest noise (optional)", None, "mV", 5, 1000), _noise, ("gap", "h", "len"), board=_outer_board),
    Calculator("capacitors", "Capacitors", "Power", "Several capacitors on one supply: each one's V, all of them together, and the peaks between them.",
               [Field("caps", "Capacitors", [{"C": 10e-6, "size": "0805", "n": 1, "ESR": None, "ESL": None}, {"C": 1e-7, "size": "0402", "n": 4, "ESR": None, "ESL": None}], kind="caps"),
                num("mount", "Mounting inductance", 0.8, "nH", 0.1, 5, "Tracks and vias of one capacitor. Short and wide is about 0.5"),
                num("plane", "Plane capacitance", 1.0, "nF", 0.05, 50, "Between the supply plane and the ground plane", zero=True), num("fmax", "Needed up to", 50.0, "MHz", 1, 500)],
               _bank, _draw_caps, num("target", "Target impedance (optional)", 100.0, "mΩ", 1, 2000, "Allowed ripple ÷ load step, for example 0.165 V ÷ 1 A = 165 mΩ"), fill=_fill_caps),
    Calculator("current", "Track current", "Power", "How wide a track must be for its current, and how warm it gets.",
               [num("amps", "Current", 2.0, "A", 0.05, 40), length("w", "Track width", 1.0, 0.05, 20), length("t", "Copper thickness", 0.035, 0.009, 0.21, "35 µm is 1 oz copper"), WHERE, length("len", "Track length", 50.0, 1, 1000),
                num("ambient", "Air around it", 25.0, "°C", 1, 85, zero=True)],
               _current, _draw_current, num("target", "Highest rise (optional)", 10.0, "°C", 1, 60), lambda v: float(_heat(v)), ("w", "t"), board=lambda b: {"t": b.copper[0].thickness}),
    Calculator("antenna", "Simple antennas", "Fields", "Sizes of a printed antenna for your frequency, and how well it is matched around it.",
               [Field("kind", "Type", "Patch", kind="choice", choices=tuple(MAIN)), length("size", "Length that tunes it", 29.13, 2, 450, "Patch length, arm length or total length, as marked in the drawing"),
                length("h", "Board thickness", 1.6, 0.2, 6), ER_, TD_, num("zf", "Feed line", 50.0, "Ω", 25, 100)],
               _antenna, _draw_antenna, num("target", "Target frequency (optional)", 2.45, "GHz", 0.3, 30), _tuned_to, ("size",),
               board=lambda b: {"h": round(b.thickness, 3), "er": b.dielectrics[0].er, "tand": b.dielectrics[0].tand}),
]
BY_KEY = {c.key: c for c in ALL}


def draw(calc, v, base=None):
    """The drawing for v. Empty fields are drawn at their usual size and marked with ?."""
    base = base or defaults(calc)
    blank = empty(calc, v)
    full = {**v, **{k: base[k] for k in blank}, "_blank": blank}
    s = calc.sketch(full)
    for d in s.dims:
        d.open = d.key in blank and bool(d.key)
    return s


def run(calc, v):
    check(calc, v)
    blank = empty(calc, v)
    if blank:
        names = {f.key: f.label for f in calc.inputs}
        raise ValueError(f"Fill in {', '.join(names[k].lower() for k in blank)}, or press Auto")
    return calc.answer(v)


def field_view(a: Answer):
    """The electric field for an answer that has a cross-section, else None."""
    return field_of(a.xsection) if a.xsection else None
