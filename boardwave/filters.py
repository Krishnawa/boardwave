"""Filter response of the parts and copper that are really on the board.

Starts at the pad where power comes in, follows nets through series parts to the pad where it is
used, and solves the whole circuit: every capacitor on the way, the inductance of the tracks
between the parts, and common mode chokes as two coupled windings.
"""
from __future__ import annotations

import difflib
import math
import re
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from .board import Board
from .netpath import net_path
from .parts import TYPE_NAMES, detect, estimate, number, value_of
from .power import PACKAGES, mount_inductance
from .result import PathMap, Plot, Result, eng

SERIES = ("R", "L", "FB", "FUSE", "D", "SW")
CHASSIS = re.compile(r"chassis|earth|shield|(^|[/_-])pe$", re.I)
GND = re.compile(r"gnd|ground|vss|return|\brtn\b", re.I)


@dataclass
class Part:
    ref: str
    kind: str
    pads: list              # [(pad, pad)] one pair per winding
    comp: object
    model: dict


# ---- S-parameter files ----------------------------------------------------

def read_touchstone(path, ports=4):
    """(frequencies, S [nf, ports, ports], reference ohms) from a .sNp file."""
    scale, fmt, z0, nums = 1e9, "MA", 50.0, []
    for line in Path(path).read_text(errors="replace").splitlines():
        line = line.split("!")[0].strip()
        if line.startswith("#"):
            w = line[1:].upper().split()
            scale = next((v for k, v in (("GHZ", 1e9), ("MHZ", 1e6), ("KHZ", 1e3), ("HZ", 1.0)) if k in w), 1e9)
            fmt = next((k for k in ("MA", "DB", "RI") if k in w), "MA")
            z0 = float(w[w.index("R") + 1]) if "R" in w else 50.0
        elif line and not line.startswith("["):
            nums += [float(v) for v in line.split()]
    size = 1 + 2 * ports * ports
    if not nums or len(nums) % size:
        raise ValueError(f"{Path(path).name} is not a complete {ports}-port S-parameter file")
    a = np.array(nums).reshape(-1, size)
    x, y = a[:, 1::2], a[:, 2::2]
    s = x + 1j * y if fmt == "RI" else (10 ** (x / 20) if fmt == "DB" else x) * np.exp(1j * np.radians(y))
    return a[:, 0] * scale, s.reshape(-1, ports, ports), z0


def choke_from_file(path, f):
    """(admittance [nf, 4, 4] at f, the port joined to port 1). Ports keep the order of the file."""
    fs, s, z0 = read_touchstone(path)
    one = np.eye(4)
    y = np.linalg.solve(one + s, one - s) / z0
    out = np.empty((len(f), 4, 4), complex)
    for i in range(4):
        for j in range(4):
            out[:, i, j] = np.interp(f, fs, y[:, i, j].real) + 1j * np.interp(f, fs, y[:, i, j].imag)
    return out, 1 + int(np.argmax(abs(s[0, 0, 1:]))), (fs[0], fs[-1])


# ---- reading the parts ----------------------------------------------------

def with_values(board: Board, text):
    """A copy of the board with typed values, such as 'L1=10uH C7.ESR=0.02 LF1.Lcm=1000'."""
    new = {}
    for item in re.split(r"[,;\s]+", (text or "").strip()):
        if not item:
            continue
        m = re.fullmatch(r"([^.=]+)(?:\.(?:BW_)?(\w+))?=(.+)", item)
        if not m:
            raise ValueError(f"Write values as L1=10uH or LF1.Lcm=1000. Could not read '{item}'")
        board.component(m[1])
        new.setdefault(m[1], {})["BW_" + (m[2] or "Value")] = m[3]
    return replace(board, components=[replace(c, props={**c.props, **new[c.ref]}) if c.ref in new else c for c in board.components]) if new else board


def windings(c, own=None):
    """The two pad pairs of a common mode choke, and whether that is certain."""
    pads = list({p.number: p for p in c.pads if p.net}.values())[:4]
    if len(pads) < 4:
        raise ValueError(f"{c.ref} is a common mode choke, but only {len(pads)} of its 4 pads are connected")
    by = {p.number: p for p in pads}
    given = re.findall(r"(\w+)\s*-\s*(\w+)", str(c.props.get("BW_Windings", "")))
    if len(given) == 2 and all(q in by for g in given for q in g):
        return [(by[a], by[b]) for a, b in given], True
    a, rest = pads[0], pads[1:]
    clean = lambda n: re.sub(r"[_/.-]|in|out|filt\w*|_?f$", "", n.lower())
    like = lambda p, q: (bool(GND.search(p.net)) == bool(GND.search(q.net))) * 0.6 + difflib.SequenceMatcher(None, clean(p.net), clean(q.net)).ratio()
    options = []
    for b in rest:
        c1, d = (p for p in rest if p is not b)
        if a.net != b.net and c1.net != d.net:
            options.append((like(a, b) + like(c1, d), [(a, b), (c1, d)]))
    if not options:
        raise ValueError(f"{c.ref} is a common mode choke, but its pads are shorted together by their nets")
    options.sort(key=lambda o: -o[0])
    return options[0][1], len(options) == 1 or options[0][0] > options[1][0] + 0.25


def bead_ohms(c):
    z = number(c, "BW_Z100M")
    if z is None:
        m = re.search(r"(\d+(?:\.\d+)?)\s*([kK]?)\s*(?:R|Ω|ohms?)?\s*@\s*100\s*M", c.value, re.I)
        z = float(m[1]) * (1e3 if m[2] else 1) if m else None
    return z


def model(board, c, kind, f):
    """Numbers for one part. Raises ValueError that names the field when one is missing."""
    guess = estimate(c, kind)
    num = lambda name, default=None: number(c, "BW_" + name, float(guess["BW_" + name]) if "BW_" + name in guess else default)
    name = f"{c.ref} ({TYPE_NAMES[kind].lower()})"
    if kind in ("R", "L", "C"):
        v, guessed = value_of(c, kind)
        if v is None:
            raise ValueError(f"{name} has no readable value. Its KiCad value is '{c.value}'. Fill in BW_Value, for example "
                             + {"R": "10", "L": "15uH", "C": "100nF"}[kind])
        out = {"value": v, "guessed": guessed}
        if kind == "C":
            size = next((s for s in PACKAGES if s in c.footprint), None)
            out |= {"esr": num("ESR", 0.02), "esl": num("ESL", PACKAGES.get(size, (1e-9,))[0] * 1e9) * 1e-9}
        elif kind == "L":
            # small power inductors resonate with a few pF of winding capacitance
            out |= {"dcr": num("DCR", 0.02), "cpar": num("Cpar", 5) * 1e-12}
        return out
    if kind == "FB":
        z = bead_ohms(c)
        if z is None:
            raise ValueError(f"{name} needs BW_Z100M, its impedance at 100 MHz in ohms")
        return {"value": z, "dcr": num("DCR", 0.1)}
    if kind == "FUSE" or kind == "SW":
        return {"value": num("ContactR", 50) * 1e-3}
    if kind == "D":
        return {"value": 0.1}
    if kind == "CMC":
        file = str(c.props.get("BW_SParam", "")).strip()
        if file:
            path = Path(file).expanduser()
            path = path if path.is_absolute() else Path(board.path).parent / path
            if not path.exists():
                raise ValueError(f"{name}: the S-parameter file {path} was not found")
            y, mate, span = choke_from_file(path, f)
            return {"y": y, "mate": mate, "span": span, "file": path.name}
        lcm, leak, k = num("Lcm"), num("Lleak"), num("K")
        if lcm is None:
            raise ValueError(f"{name} needs BW_Lcm, the common mode inductance in µH, and either BW_Lleak or BW_K")
        if leak is None and k is None:
            raise ValueError(f"{name} needs BW_Lleak, the leakage inductance in µH, or BW_K, the coupling factor. "
                             "The datasheet gives one of them. BoardWave does not guess it, because the differential graph depends on it.")
        k = 1 - leak / (2 * lcm) if leak is not None else k
        if not 0 <= k <= 1:
            raise ValueError(f"{name}: the leakage can't be more than twice the common mode inductance, and K must be between 0 and 1")
        return {"value": lcm * 1e-6, "k": min(k, 0.999999), "dcr": num("DCR", 0.02), "cpar": num("Cpar", 10) * 1e-12}
    raise ValueError(f"{name} can't be part of a filter")


def return_pad(board: Board, pad):
    """The pad where the current of `pad` goes back: ground on the same part."""
    p = board.find_pad(pad)
    others = [q for q in board.pads if q.ref == p.ref and q.net and q.net != p.net]
    main = board.guess_ground()
    rank = lambda q: (not GND.search(q.net), q.net != main, math.dist((p.x, p.y), (q.x, q.y)))
    best = min(others, key=rank, default=None)
    if best is not None and GND.search(best.net):
        return best.name
    near = min((q for q in board.pads if q.net == main), key=lambda q: math.dist((p.x, p.y), (q.x, q.y)), default=None)
    if near is None:
        raise ValueError(f"No ground pad was found near {pad}. Pick the return pad yourself.")
    return near.name


# ---- the circuit ----------------------------------------------------------

def _flood(start, links, skip=None):
    seen, todo = set(start), list(start)
    while todo:
        n = todo.pop()
        for ref, a, b in links:
            if ref != skip and n in (a, b):
                for q in (a, b):
                    if q not in seen:
                        seen.add(q); todo.append(q)
    return seen


def find_parts(board: Board, start, end, returns, f, own=None):
    """(parts, nets, warnings): everything electrically between the two pads."""
    kinds = {c.ref: detect(c, own)[0] for c in board.components}
    grounds = set(returns) | {n for n in board.nets if CHASSIS.search(n)}
    links, pairs, warns = [], {}, []
    for c in board.components:
        k = kinds[c.ref]
        if k == "CMC":
            nets = {p.net for p in c.pads if p.net}
            if len(nets) < 3:
                continue
            pairs[c.ref], sure = windings(c)
            links += [(c.ref, a.net, b.net) for a, b in pairs[c.ref]]
            if not sure:
                warns.append(f"{c.ref}: the windings are taken as pads " + " and ".join(f"{a.number}-{b.number}" for a, b in pairs[c.ref])
                             + ". If that is wrong, fill in BW_Windings, for example 1-4 2-3.")
        elif k in SERIES + ("C",):
            own_pads = list({p.net: p for p in c.pads if p.net}.values())
            if len(own_pads) == 2:
                pairs[c.ref] = [tuple(own_pads)]
                if k != "C" and not (grounds & {p.net for p in own_pads}):
                    links.append((c.ref, own_pads[0].net, own_pads[1].net))
    ns, ne = board.find_pad(start).net, board.find_pad(end).net
    nets = _flood({ns}, links)
    if ne not in nets:
        raise ValueError(f"No series parts lead from {start} ({ns}) to {end} ({ne}). BoardWave follows resistors, inductors, beads, "
                         "fuses, diodes, switches and common mode chokes. It stops at chips and transistors.")
    allnets = nets | grounds
    parts = []
    for ref, pp in pairs.items():
        c, k = board.component(ref), kinds[ref]
        touched = {p.net for pair in pp for p in pair}
        if not touched <= allnets or not touched & nets:
            continue
        if k == "D" and touched & grounds:         # a clamp to ground does nothing until it conducts
            continue
        on_way = any((a in _flood({ns}, links, ref) and b in _flood({ne}, links, ref)) or
                     (b in _flood({ns}, links, ref) and a in _flood({ne}, links, ref)) for a, b in ((p.net, q.net) for p, q in pp)) and k != "C"
        try:
            parts.append(Part(ref, k, pp, c, model(board, c, k, f)))
        except ValueError as e:
            if on_way:
                raise
            warns.append(f"Left out: {e}")
            continue
        if k == "D" and on_way:
            warns.append(f"{ref} is in the path and is taken as conducting.")
    return parts, nets, warns


def _tracks(board, net, pads):
    """[(pad, pad, henries, ohms, points)] joining the pads of one net along its tracks."""
    out, left = [], list(pads[1:])
    inside = [pads[0]]
    while left:
        a, b = min(((p, q) for p in inside for q in left), key=lambda t: math.dist((t[0].x, t[0].y), (t[1].x, t[1].y)))
        left.remove(b); inside.append(b)
        try:
            path = net_path(board, net, a.name, b.name)
            ind = sum(s.line.L[0, 0] * s.length * 1e-3 if s.line else s.L for s in path.sections)
            res = sum(s.line.Rdc[0, 0] * s.length * 1e-3 if s.line else 1e-3 for s in path.sections)
            pts = [(s.points[0], s.points[1], s.width / 2) for s in path.sections]
        except ValueError:                          # joined by a copper area
            d = math.dist((a.x, a.y), (b.x, b.y))
            ind, res = 0.4e-9 * max(d, 0.2), 1e-3
            z = board.layer(a.layers[0]).z1
            pts = [((a.x, a.y, z), (b.x, b.y, z), 0.3)]
        out.append((a, b, max(ind, 1e-11), max(res, 1e-5), pts))
    return out


class Circuit:
    def __init__(self, board, parts, nets, ends, f):
        self.f, self.w = f, 2j * np.pi * f
        self.parts, self.tracks = parts, []
        used = {}
        for q in [p for part in parts for pair in part.pads for p in pair] + ends:
            used.setdefault(q.net, {})[q.name] = q
        self.node, n = {}, 0
        for net, pads in used.items():
            if net in board.plane_nets:             # a plane joins its pads; getting down to it is counted per part
                self.node |= {p: n for p in pads}
                n += 1
                continue
            for p in pads:
                self.node[p] = n; n += 1
            self.tracks += _tracks(board, net, list(pads.values()))
        self.n = n
        self.mount = {q.name: mount_inductance(board, q) if q.net in board.plane_nets else 0.0
                      for part in parts for pair in part.pads for q in pair}

    def matrix(self, ideal=False):
        f, w = self.f, self.w
        y = np.zeros((len(f), self.n, self.n), complex)

        def two(a, b, adm):
            if a != b:
                y[:, a, a] += adm; y[:, b, b] += adm; y[:, a, b] -= adm; y[:, b, a] -= adm
        for a, b, ind, res, _ in self.tracks:
            two(self.node[a.name], self.node[b.name], 1 / (1e-6 + 0j * w) if ideal else 1 / (res + w * ind))
        for part in self.parts:
            m = part.model
            if part.kind == "CMC":
                (a, b), (c, d) = part.pads
                a, b, c, d = (self.node[q.name] for q in (a, b, c, d))
                if "y" in m:
                    order = [0, 0, 0, 0]            # file ports: 1 and its mate are winding one
                    rest = [k for k in (1, 2, 3) if k != m["mate"]]
                    order[0], order[m["mate"]], order[rest[0]], order[rest[1]] = a, b, c, d
                    for i, p in enumerate(order):
                        for j, q in enumerate(order):
                            y[:, p, q] += m["y"][:, i, j]
                    continue
                r = 1e-6 if ideal else m["dcr"]
                zs, zm = r + w * m["value"], w * m["value"] * m["k"]
                det = zs * zs - zm * zm
                for (p1, p2), (q1, q2), adm in (((a, b), (a, b), zs / det), ((c, d), (c, d), zs / det),
                                                ((a, b), (c, d), -zm / det), ((c, d), (a, b), -zm / det)):
                    y[:, p1, q1] += adm; y[:, p2, q2] += adm; y[:, p1, q2] -= adm; y[:, p2, q1] -= adm
                if not ideal:
                    two(a, b, w * m["cpar"]); two(c, d, w * m["cpar"])
                continue
            p, q = part.pads[0]
            lm = 0 if ideal else self.mount[p.name] + self.mount[q.name]
            v = m["value"]
            if part.kind == "C":
                z = 1 / (w * v) + (0 if ideal else m["esr"] + w * (m["esl"] + lm))
            elif part.kind == "L":
                z = w * v if ideal else 1 / (1 / (m["dcr"] + w * v) + w * m["cpar"])
            elif part.kind == "FB":
                x = 1.81 * v / 1e8 * f * 1j         # inductive at low frequency, resistive above: |Z| is v at 100 MHz
                z = m["dcr"] + 1 / (1 / np.where(abs(x) > 1e-12, x, 1e-12) + 1 / (1.2 * v))
            else:
                z = max(v, 1e-4) + w * (0 if ideal else 1e-9)
            two(self.node[p.name], self.node[q.name], 1 / z)
        return y

    def solve(self, source, load, ref, rs, rl, ideal=False):
        """Voltages for 1 V behind rs. source and load are (node, node) for a loop, or ([nodes], None) for common mode."""
        y = self.matrix(ideal)
        rhs = np.zeros((len(self.f), self.n), complex)
        y[:, range(self.n), range(self.n)] += 1e-9
        for (a, b), r, amps in ((source, rs, 1 / rs), (load, rl, 0)):
            if b is None:                           # both wires together against the chassis
                for q in a:
                    y[:, q, q] += 1 / (r * len(a)); rhs[:, q] += amps / len(a)
            else:
                y[:, a, a] += 1 / r; y[:, b, b] += 1 / r; y[:, a, b] -= 1 / r; y[:, b, a] -= 1 / r
                rhs[:, a] += amps; rhs[:, b] -= amps
        if ref is not None:
            y[:, ref, :] = 0; y[:, :, ref] = 0; y[:, ref, ref] = 1; rhs[:, ref] = 0
        return np.linalg.solve(y, rhs[..., None])[..., 0]


def board_filter(board: Board, start, end, start_return=None, end_return=None, rs=50.0, rl=50.0, fmin=1e4, fmax=1e9,
                 values="", own=None, points=300) -> Result:
    board = with_values(board, values)
    start_return, end_return = start_return or return_pad(board, start), end_return or return_pad(board, end)
    f = np.geomspace(fmin, fmax, points)
    ends = [board.find_pad(q) for q in (start, start_return, end, end_return)]
    if ends[0].net == ends[2].net:
        raise ValueError(f"{start} and {end} are both on {ends[0].net}, so there is no filter between them")
    parts, nets, warns = find_parts(board, start, end, (ends[1].net, ends[3].net), f, own)
    # whatever the return passes through belongs to the circuit too
    cir = Circuit(board, parts, nets, ends, f)
    s, sr, e, er = (cir.node[q.name] for q in ends)
    if sr != er and ends[1].net != ends[3].net:
        links = [(p.ref, a.net, b.net) for p in parts for a, b in p.pads if p.kind != "C"]
        if ends[3].net not in _flood({ends[1].net}, links):
            raise ValueError(f"The two return pads are on {ends[1].net} and {ends[3].net}, and nothing joins these nets")
    direct = rl / (rs + rl)
    db = lambda v, d: -20 * np.log10(np.maximum(abs(v) / d, 1e-9))
    v = cir.solve((s, sr), (e, er), er, rs, rl)
    vi = cir.solve((s, sr), (e, er), er, rs, rl, ideal=True)
    dm, ideal = db(v[:, e], direct), db(vi[:, e], direct)
    series = [("on this board", f, dm), ("ideal parts, no track inductance", f, np.minimum(ideal, 140))]
    choke = [p for p in parts if p.kind == "CMC" and {q.net for pair in p.pads for q in pair} & {ends[1].net, ends[3].net}]
    head = "Differential mode attenuation" if choke else "Attenuation"
    plots = [Plot(head, "Frequency (Hz)", "Attenuation (dB)", series, logx=True)]
    cm = None
    if choke:
        chassis = next((cir.node[q.name] for p in parts for pair in p.pads for q in pair if CHASSIS.search(q.net)), None)
        r = 25.0                                    # two 50 ohm lines side by side, as in an EMC lab
        vc = cir.solve(([s, sr], None), ([e, er], None), chassis, r, r)
        cm = db((vc[:, e] + vc[:, er]) / 2, 0.5)
        plots.append(Plot("Common mode attenuation", "Frequency (Hz)", "Attenuation (dB)", [("on this board", f, cm)], logx=True))
    best = int(np.argmax(dm))
    over = f[dm > 20]
    gain = int(np.argmin(dm))
    summary = [("Path", f"{start} to {end}"), ("Parts found", ", ".join(p.ref for p in parts)),
               ("Best attenuation", f"{dm[best]:.0f} dB at {eng(f[best], 'Hz')}"),
               ("More than 20 dB", f"{eng(over[0], 'Hz')} to {eng(over[-1], 'Hz')}" if len(over) else "never"),
               ("At 150 kHz and 30 MHz", f"{np.interp(150e3, f, dm):.0f} dB and {np.interp(30e6, f, dm):.0f} dB")]
    if cm is not None:
        summary.append(("Common mode at 150 kHz and 30 MHz", f"{np.interp(150e3, f, cm):.0f} dB and {np.interp(30e6, f, cm):.0f} dB"))
    if dm[gain] < -3:
        warns.insert(0, f"The filter makes noise {-dm[gain]:.0f} dB stronger near {eng(f[gain], 'Hz')}, where its inductance and capacitance "
                        "resonate. A capacitor with more series resistance, or a resistor in series with one, calms this.")
    rows = []
    for p in sorted(parts, key=lambda p: (p.kind == "C", p.ref)):
        m = p.model
        unit = {"C": "F", "L": "H", "CMC": "H"}.get(p.kind, "Ω")
        if "file" in m:
            rows.append([p.ref, TYPE_NAMES[p.kind], m["file"], "from the maker's file"])
            if m["span"][0] > fmin * 1.01 or m["span"][1] < fmax * 0.99:
                warns.append(f"{m['file']} covers {eng(m['span'][0], 'Hz')} to {eng(m['span'][1], 'Hz')}. Outside that range its end values are used.")
            continue
        extra = []
        if p.kind == "C":
            extra = [f"ESR {eng(m['esr'], 'Ω')}", f"ESL {eng(m['esl'], 'H')}",
                     f"mounting {eng(sum(cir.mount[q.name] for q in p.pads[0]), 'H')}"]
        elif p.kind in ("L", "CMC"):
            extra = [f"DCR {eng(m['dcr'], 'Ω')}", f"stray {eng(m['cpar'], 'F')}"]
            if p.kind == "CMC":
                extra.insert(0, f"K {m['k']:.4g}, leakage {eng(2 * m['value'] * (1 - m['k']), 'H')}")
        rows.append([p.ref, TYPE_NAMES[p.kind], eng(m["value"], unit), ", ".join(extra) or "-"])
        if m.get("guessed"):
            warns.append(f"{p.ref} is taken as {eng(m['value'], unit)}, read from its part number {p.comp.value}. Put the real value in BW_Value if that is wrong.")
    lt = sum(t[2] for t in cir.tracks)
    warns.append("Loss in the core of inductors and chokes is not included, so real parts damp a little more above 1 MHz. "
                 "Noise that jumps over the filter through the air is not included either.")
    pick = np.unique(np.linspace(0, points - 1, 60).astype(int))
    level = np.maximum(20 * np.log10(np.maximum(abs(v - v[:, [er]]), 1e-9) / direct), -100)
    pts, vals, rad = [], [], []
    for a, b, _, _, seg in cir.tracks:
        n = [cir.node[a.name], cir.node[b.name]]
        for i, (p, q, r) in enumerate(seg):
            t = (i + 0.5) / len(seg)
            pts.append((p, q)); rad.append(max(r, 0.1)); vals.append(level[pick, n[0]] * (1 - t) + level[pick, n[1]] * t)
    for p in parts:
        for a, b in p.pads:
            z = [board.layer(q.layers[0]) for q in (a, b)]
            z = [l.z1 + 0.25 if board.layer_index[l.name] == 0 else l.z0 - 0.25 for l in z]
            ps = np.linspace([a.x, a.y, z[0]], [b.x, b.y, z[1]], 7)
            for i in range(6):
                t = (i + 0.5) / 6
                pts.append((ps[i], ps[i + 1])); rad.append(0.25)
                vals.append(level[pick, cir.node[a.name]] * (1 - t) + level[pick, cir.node[b.name]] * t)
    marks = [(ends[0].x, ends[0].y, f"in: {start}"), (ends[2].x, ends[2].y, f"out: {end}")]
    m = PathMap("Noise left along the filter", "dB", np.array(pts, float), np.array(vals).T, np.array(rad), [eng(q, "Hz") for q in f[pick]],
                "plasma", -80, 0, marks)
    return Result("Filter response on the board", summary, (["Part", "Type", "Value", "Used with"], rows), plots, [m], warns,
                  {"f": f, "dm": dm, "cm": cm, "ideal": ideal, "parts": parts, "tracks": lt, "cursor": {m.title: (0, f[pick])}})


def default_ends(board: Board):
    """A sensible first guess: from a connector on a supply input to the busiest chip behind series parts."""
    kinds = {c.ref: detect(c)[0] for c in board.components}
    best = ("", "")
    links = [(c.ref, *c.nets) for c in board.components if kinds[c.ref] in ("L", "FB") and len(c.nets) == 2]
    links += [(c.ref, a.net, b.net) for c in board.components if kinds[c.ref] == "CMC" and len({p.net for p in c.pads if p.net}) > 2
              for a, b in windings(c)[0] if not GND.search(a.net)]
    for ref, a, b in links:
        pa, pb = ([p for p in board.pads_of(n) if p.ref != ref and kinds[p.ref] != "C"] for n in (a, b))
        if not pa or not pb:
            continue
        first = lambda ps, order: min(ps, key=lambda p: (next((i for i, k in enumerate(order) if kinds[p.ref] == k), 9), p.name)).name
        if any(kinds[p.ref] == "CONN" for p in pb) and not any(kinds[p.ref] == "CONN" for p in pa):
            pa, pb = pb, pa
        elif any(kinds[p.ref] == "DCDC" for p in pb):
            pa, pb = pb, pa
        best = first(pa, ("CONN", "DCDC", "FUSE")), first(pb, ("IC", "LDO", "MOSFET", "CONN"))
        break
    return best
