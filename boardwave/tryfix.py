"""Tries a change on a copy of the board and shows the result before and after. The user's own file is only read."""
from __future__ import annotations

import copy
import math
import re
from collections import Counter
from pathlib import Path

import numpy as np
import shapely
import shapely.affinity
import shapely.ops
from shapely.geometry import LineString, Point

from .board import Board, load_board
from .checks import AT, return_path, via_check
from .dip import supply_dip
from .integrity import BY
from .kicadfile import _apply, _head, _properties, _quote, _unquote, blocks
from .netpath import net_path
from .power import parse_value
from .powertree import grounds
from .result import PathMap, Plot, Result, eng
from .signal import tdr

#            size: (pad width, pad height, distance between the pad centres), mm
SIZES = {"0201": (0.3, 0.3, 0.6), "0402": (0.55, 0.6, 0.96), "0603": (0.8, 0.95, 1.55), "0805": (1.0, 1.45, 1.9), "1206": (1.15, 1.8, 2.95), "1210": (1.15, 2.7, 2.95)}
METRIC = {"0201": "0603", "0402": "1005", "0603": "1608", "0805": "2012", "1206": "3216", "1210": "3225"}
HELP = ("Write changes like these, with ; between them: move C5 62,38 | add 100nF 0402 64,35 +3V3 | C3=1uF | remove C6 | via GND 40,22 | width CLK 0.3")
_N = r"(-?\d+(?:\.\d+)?)"


def parse(text):
    """[(what, values...)] of the typed changes."""
    out = []
    for line in filter(None, (q.strip() for q in re.split(r"[;\n]", text))):
        for kind, pattern in (("move", rf"move\s+(\S+)\s+(?:to\s+)?{_N}\s*,\s*{_N}(?:\s+{_N}\s*°?)?"), ("add", rf"add\s+(\S+)\s+(\d{{4}})\s+(?:at\s+)?{_N}\s*,\s*{_N}(?:\s+(\S+))?"),
                              ("via", rf"(?:add\s+)?via\s+(\S+)\s+(?:at\s+)?{_N}\s*,\s*{_N}"), ("remove", r"remove\s+(\S+)"),
                              ("width", rf"width\s+(\S+)\s+{_N}(?:\s*mm)?"), ("value", r"(\w+)\s*=\s*([\w.µ]+)")):
            m = re.fullmatch(pattern, line, re.I)
            if m:
                out.append((kind, *(float(g) if g and i in {"move": (1, 2, 3), "add": (2, 3), "via": (1, 2), "width": (1,)}.get(kind, ()) else g for i, g in enumerate(m.groups()))))
                break
        else:
            raise ValueError(f"Could not read '{line}'. {HELP}")
    if not out:
        raise ValueError("Type at least one change. " + HELP)
    return out


def example(board, chip):
    """A change to start from: the capacitor nearest to the chip on its supply, moved halfway to it."""
    c = next((c for c in board.components if c.ref == chip), None)
    caps = [q for q in board.components if c and q.ref.upper().startswith("C") and len(q.pads) == 2 and len(set(q.nets) & set(c.nets)) == 2]
    if not caps:
        return ""
    q = min(caps, key=lambda q: math.dist((q.x, q.y), (c.x, c.y)))
    return f"move {q.ref} {(q.x + c.x) / 2:.1f},{-(q.y + c.y) / 2:.1f}"


class _Edit:
    """The board file as text, with the changes collected in it."""

    def __init__(self, board: Board, supply=""):
        self.board, self.supply, self.notes, self.spots, self.done = board, supply, [], [], []
        with open(board.file or board.path, encoding="utf-8", newline="") as f:
            self.text = f.read()
        self.end = self.text.rstrip().rfind(")")
        self.edits, self.new = [], []
        self.raw = {}
        for m in re.finditer(r'\(net\s+(?:(\d+)\s+)?"((?:[^"\\]|\\.)*)"\s*\)', self.text):
            name = _unquote(m[2]).replace("{slash}", "/")
            if name not in self.raw or m[1] and not self.raw[name][0]:
                self.raw[name] = (m[1], m[2])
        self.parts = {}
        for a, b in blocks(self.text):
            if _head(self.text, a) in ("footprint", "module"):
                props = _properties(self.text, a, b)
                old = re.search(r'\(fp_text\s+reference\s+"?((?:[^"\\\s]|\\.)*)', self.text[a:b])
                if "Reference" in props or old:
                    self.parts[_unquote(self.text[props["Reference"][2] + 1:props["Reference"][3] - 1] if "Reference" in props else old[1])] = (a, b, props)
        self.via_size = Counter((v.size, v.drill) for v in board.vias).most_common(1)[0][0] if board.vias else (0.6, 0.3)
        names = [c.name for c in board.copper]
        self.outer = names[0], names[-1]
        self.gnd = max(grounds(board) or [""], key=lambda n: len(board.pads_of(n)))

    def net(self, name, short=False):
        """The net in both of KiCad's ways to write it: (net 5 "GND") and (net "GND"). Tracks of older files hold only the number."""
        num, raw = self.raw[name]
        return f"(net {num})" if num and short else f'(net {num} "{raw}")' if num else f'(net "{raw}")'

    def known(self, name):
        if name not in self.raw:
            raise ValueError(f"There is no net called {name} on this board")

    def part(self, ref):
        if ref not in self.parts:
            raise ValueError(f"There is no part called {ref} on this board")
        return self.parts[ref]

    # ---- the changes

    def move(self, ref, x, y, turn=None):
        a, b, _ = self.part(ref)
        c = self.board.component(ref)
        if len(c.pads) > 2 or any(p.drill for p in c.pads):
            raise ValueError(f"{ref} can't be moved here: only parts with two surface pads can, such as capacitors and resistors")
        p, q = next((p, q) for p, q in blocks(self.text, a, b) if _head(self.text, p) == "at")
        old = [float(v) for v in re.findall(_N, self.text[p:q])]
        rot = old[2] if len(old) > 2 else 0.0
        turned = (turn if turn is not None else rot) - rot
        self.edits.append((p, q, f"(at {x:g} {y:g}" + (f" {rot + turned:g})" if rot + turned else ")")))
        if turned:                                                  # KiCad stores the pads' own angle including the part's
            for i, j in blocks(self.text, a, b):
                if _head(self.text, i) == "pad":
                    r, s = next((r, s) for r, s in blocks(self.text, i, j) if _head(self.text, r) == "at")
                    v = [float(v) for v in re.findall(_N, self.text[r:s])]
                    self.edits.append((r, s, f"(at {v[0]:g} {v[1]:g} {(v[2] if len(v) > 2 else 0) + turned:g})"))
        k, sn = math.cos(math.radians(turned)), math.sin(math.radians(turned))
        pads = []
        for d in c.pads:
            dx, dy = d.x - c.x, d.y - c.y
            nx, ny = x + dx * k - dy * sn, -y + dx * sn + dy * k
            shape = shapely.affinity.translate(shapely.affinity.rotate(d.shape, turned, origin=(d.x, d.y)), nx - d.x, ny - d.y)
            pads.append((d.net, nx, ny, d.layers[0], shape))
        self.connect(ref, pads)
        self.done.append(f"{ref} moved from {AT(c.x, c.y)} to ({x:g}, {y:g})")

    def add(self, value, size, x, y, net=None):
        if size not in SIZES:
            raise ValueError(f"The size {size} is not known. Use one of {', '.join(SIZES)}")
        if not parse_value(value):
            raise ValueError(f"Could not read the capacitor value {value}. Write it like 100nF or 4.7uF")
        net = net or self.supply
        if not net:
            raise ValueError(f"Say which supply the new capacitor is on, for example: add {value} {size} {x:g},{y:g} +3V3")
        self.known(net)
        if not self.gnd:
            raise ValueError("This board has no ground net, so there is nothing to connect the new capacitor to")
        ref = next(f"C{k}" for k in range(901, 1000) if f"C{k}" not in self.parts and f"C{k}" not in [s[2] for s in self.spots])
        w, h, pitch = SIZES[size]
        pads, text = [], []
        for num, dx, n in (("1", -pitch / 2, net), ("2", pitch / 2, self.gnd)):
            text.append(f'(pad "{num}" smd rect (at {dx:g} 0) (size {w} {h}) (layers "{self.outer[0]}" "F.Paste" "F.Mask") {self.net(n)})')
            pads.append((n, x + dx, -y, self.outer[0], shapely.box(x + dx - w / 2, -y - h / 2, x + dx + w / 2, -y + h / 2)))
        label = lambda name, word, y, on: (f'(property "{name}" {_quote(word)} (at 0 {y}) (layer "{on}"))' if '(property "Reference"' in self.text else
                                           f'(fp_text {name.lower()} {_quote(word)} (at 0 {y}) (layer "{on}") (effects (font (size 1 1) (thickness 0.15))))')      # KiCad 7 and older
        self.new.append(f'(footprint "Capacitor_SMD:C_{size}_{METRIC[size]}Metric" (layer "{self.outer[0]}") (at {x:g} {y:g}) (attr smd) '
                        + " ".join([label("Reference", ref, -1.5, "F.SilkS"), label("Value", value, 1.5, "F.Fab"), *text]) + ")")
        self.connect(ref, pads)
        self.done.append(f"{ref} added: {value} {size} on {net} at ({x:g}, {y:g})")

    def via(self, net, x, y):
        self.known(net)
        self.put_via(net, x, -y)
        self.spots.append((x, -y, f"via {net}"))
        self.done.append(f"via on {net} at ({x:g}, {y:g})")
        hit = self.blocked(net, Point(x, -y).buffer(self.via_size[0] / 2), None)
        if hit:
            self.notes.append(f"The new via at ({x:g}, {y:g}) touches copper of {hit}. Pick another place on the real board.")

    def remove(self, ref):
        a, b, _ = self.part(ref)
        self.edits.append((a, b, ""))
        self.done.append(f"{ref} removed")

    def width(self, net, mm):
        self.known(net)
        if mm <= 0:
            raise ValueError("The track width must be above 0")
        num, raw = self.raw[net]
        mine = re.compile(rf'\(net\s+(?:{num or "x"}\s*\)|(?:\d+\s+)?"{re.escape(raw)}")')
        n = 0
        for a, b in blocks(self.text):
            if _head(self.text, a) in ("segment", "arc") and mine.search(self.text, a, b):
                m = re.compile(r"\(width\s+[\d.]+\s*\)").search(self.text, a, b)
                self.edits.append((m.start(), m.end(), f"(width {mm:g})")); n += 1
        if not n:
            raise ValueError(f"{net} has no tracks")
        self.done.append(f"{net}: {n} track pieces now {mm:g} mm wide")

    def value(self, ref, value):
        a, b, props = self.part(ref)
        if not parse_value(value):
            raise ValueError(f"Could not read the value {value}. Write it like 100nF or 4.7uF")
        if "Value" in props:
            p, q = props["Value"][2:]
        else:
            m = re.compile(r'\(fp_text\s+value\s+("(?:[^"\\]|\\.)*"|\S+)').search(self.text, a, b)
            p, q = m.start(1), m.end(1)
        was = _unquote(self.text[p:q].strip('"'))
        self.edits.append((p, q, _quote(value)))
        for name in ("BW_Capacitance", "BW_C"):
            if name in props:
                self.edits.append((*props[name][2:], _quote(value)))
        self.done.append(f"{ref} from {was} to {value}")

    # ---- connecting what was put somewhere new

    def put_via(self, net, x, y):
        size, drill = self.via_size
        self.new.append(f'(via (at {x:.4f} {-y:.4f}) (size {size:g}) (drill {drill:g}) (layers "{self.outer[0]}" "{self.outer[1]}") {self.net(net, True)})')

    def put_track(self, net, layer, a, b, w):
        self.new.append(f'(segment (start {a[0]:.4f} {-a[1]:.4f}) (end {b[0]:.4f} {-b[1]:.4f}) (width {w:g}) (layer "{layer}") {self.net(net, True)})')

    def blocked(self, net, shape, layer):
        """The first other net whose pads, tracks or vias a shape would touch."""
        near = shape.buffer(0.1)
        for p in self.board.pads:
            if p.net != net and (layer is None or layer in p.layers) and p.shape.intersects(near):
                return p.net or p.name
        for t in self.board.tracks:
            if t.net != net and (layer is None or t.layer == layer) and t.line.distance(shape) < t.width / 2 + 0.1:
                return t.net
        for v in self.board.vias:
            if v.net != net and Point(v.x, v.y).distance(shape) < v.size / 2 + 0.1:
                return v.net
        return ""

    def connect(self, ref, pads):
        """Joins each pad to its net: with a via to a plane, else with a straight track to the nearest copper."""
        mid = np.mean([(p[1], p[2]) for p in pads], 0)
        self.spots.append((float(mid[0]), float(mid[1]), ref))
        for net, x, y, layer, shape in pads:
            if not net:
                continue
            here = Point(x, y)
            same = [z for z in self.board.zones if z[0] == net and z[1] == layer and z[2].contains(here)]
            on = [t for t in self.board.tracks if t.net == net and t.layer == layer and t.line.distance(here) < t.width / 2]
            if same or on:
                continue
            x0, y0, x1, y1 = shape.bounds
            r, best = self.via_size[0] / 2, None
            out = np.array([x, y]) - mid
            out = out / (np.hypot(*out) or 1)
            for ang in (0, 90, -90, 45, -45, 135, -135, 180):       # outward first
                k, s = math.cos(math.radians(ang)), math.sin(math.radians(ang))
                d = np.array([out[0] * k - out[1] * s, out[0] * s + out[1] * k])
                reach = abs(d[0]) * (x1 - x0) / 2 + abs(d[1]) * (y1 - y0) / 2 + r + 0.1
                at = (x + d[0] * reach, y + d[1] * reach)
                hits_plane = any(z[0] == net and z[1] != layer and z[2].contains(Point(at)) for z in self.board.zones)
                own = any(q is not shape and Point(at).buffer(r + 0.1).intersects(q) for *_, q in pads)
                if hits_plane and not own:
                    free = not self.blocked(net, Point(at).buffer(r), None)
                    if best is None or free and not best[1]:
                        best = (at, free)
                    if free:
                        break
            if best:
                self.put_via(net, *best[0])
                self.put_track(net, layer, (x, y), best[0], min(x1 - x0, y1 - y0, 0.4))
                if not best[1]:
                    self.notes.append(f"There is no free room for a via at the {net} pad of {ref}. It was placed on top of other copper to see the effect.")
                continue
            goals = [t.line for t in self.board.tracks if t.net == net and t.layer == layer] + [p.shape for p in self.board.pads if p.net == net and layer in p.layers and p.ref != ref] \
                + [Point(v.x, v.y) for v in self.board.vias if v.net == net] + [z[2] for z in self.board.zones if z[0] == net and z[1] == layer]
            if not goals:
                raise ValueError(f"The {net} pad of {ref} can't be connected at this place: {net} has no copper on {layer} and no plane below it")
            q = min((shapely.ops.nearest_points(here, g)[1] for g in goals), key=here.distance)
            w = min(x1 - x0, y1 - y0, 0.5)
            self.put_track(net, layer, (x, y), (q.x, q.y), w)
            hit = self.blocked(net, LineString([(x, y), (q.x, q.y)]).buffer(w / 2), layer)
            self.notes.append(f"The {net} pad of {ref} was joined with a straight track of {here.distance(q):.1f} mm to the nearest {net} copper."
                              + (f" It crosses {hit}, so the real board needs another way." if hit else ""))

    def finish(self):
        return _apply(self.text, [*self.edits, (self.end, self.end, "\n" + "\n".join(self.new) + "\n")])


def changed(board: Board, folder, text, supply=""):
    """(the changed board, the edit with its notes)."""
    e = _Edit(board, supply)
    for kind, *values in parse(text):
        getattr(e, kind)(*values)
    file = Path(folder) / "try" / "changed.kicad_pcb"
    file.parent.mkdir(parents=True, exist_ok=True)
    new = e.finish()
    file.write_text(new, encoding="utf-8")
    b = load_board(file)
    b.path, b.file = board.path, str(file)
    if board.stackup_edited:
        b.copper, b.dielectrics, b.stackup_edited = copy.deepcopy(board.copper), copy.deepcopy(board.dielectrics), True
    e.new_text = new
    return b, e


def _row(what, a, b, show, better=-1, close=0.01):
    """One line of the table. better: -1 when a lower number is better, 1 when a higher one is, 0 when neither."""
    if a is None or b is None or not better:
        word = ""
    elif abs(a - b) <= close * max(abs(a), abs(b), 1e-15):
        word = "same"
    else:
        word = "better" if (b - a) * better > 0 else "worse"
    return [what, show(a) if a is not None else "none", show(b) if b is not None else "none", word]


def try_fix(board: Board, folder, changes, compare="Supply at a chip", chip="", rail="", net="", inputs="", loads="", step=0.5, ripple=5.0, rise=0.5e-9, say=None) -> Result:
    say = say or (lambda line: None)
    supply = compare.startswith("Supply")
    if not supply and not net:
        raise ValueError("Pick the net to compare")
    res = Result("Try a fix")
    if supply:
        say("KISI The board as it is")
        old = supply_dip(board, folder, chip, rail, inputs, loads, step, 10e-9, ripple)
        rail = old.data["net"]
    new_board, e = changed(board, folder, changes, rail if supply else "")
    if supply:
        if chip not in [c.ref for c in new_board.components]:
            raise ValueError(f"{chip} is not on the changed board")
        say("KISI The board with the change")
        new = supply_dip(new_board, folder, chip, rail, inputs, loads, step, 10e-9, ripple)
        a, b = old.data, new.data
        az, bz = a["base"].data, b["base"].data
        width = lambda q: sum(math.log10(y / max(x, 1.0)) for x, y in q["kisi"]["above_target_hz"])
        top = lambda q, lo, hi: float(q["z"][(q["f"] >= lo) & (q["f"] <= hi)].max())
        rows = [_row("Deepest dip", a["dip"], b["dip"], lambda v: f"{v * 1e3:.1f} mV")]
        rows += [_row(f"Highest impedance, {n}", top(az, lo, hi), top(bz, lo, hi), lambda v: eng(v, "Ω"))
                 for n, lo, hi in (("up to 1 MHz", 0, 1e6), ("1 to 10 MHz", 1e6, 1e7), ("10 to 100 MHz", 1e7, 1.001e8))]
        rows.append(_row("Range above the target", width(az), width(bz), lambda v: f"{v:.1f} decades" if v else "nowhere"))
        la, lb = ({q["ref"]: q["l_total_nh"] for q in z["kisi"]["capacitors_most_effective"]} for z in (az, bz))
        for r in [r for r in dict.fromkeys([*lb, *la]) if abs(la.get(r, 0) - lb.get(r, 0)) > 0.05 * max(la.get(r, 0), lb.get(r, 0))][:6]:
            rows.append(_row(f"{r}, inductance to {chip}", la.get(r), lb.get(r), lambda v: f"{v:.2f} nH"))
        good = b["dip"] <= b["allowed"]
        res.summary = [("Chip and supply", f"{chip} on {rail}"), ("Deepest dip", f"{a['dip'] * 1e3:.1f} mV before, {b['dip'] * 1e3:.1f} mV after"),
                       ("Verdict", verdict(rows[0], 100 * (1 - b["dip"] / a["dip"]))), ("Allowed dip", f"{b['allowed'] * 1e3:.0f} mV, " + ("kept" if good else "still too deep"))]
        near = lambda q: q["t"] <= 2e-7
        res.plots = [Plot(f"Supply impedance at {chip}", "Frequency (Hz)", "|Z| (Ω)", [("before", az["f"], az["z"]), ("after", bz["f"], bz["z"])], logx=True, logy=True, hlines=[("target", bz["target"])]),
                     Plot("Supply voltage, first moment", "Time (ns)", "Voltage (V)", [(n, q["t"][near(q)] * 1e9, q["volts"] + q["v"][near(q)]) for n, q in (("before", a), ("after", b))], hlines=[("allowed", b["volts"] - b["allowed"])]),
                     Plot("Supply voltage until it settles", "Time (µs)", "Voltage (V)", [(n, np.maximum(q["t"] * 1e6, 1e-3), q["volts"] + q["v"]) for n, q in (("before", a), ("after", b))], logx=True)]
        tail = [w for w in new.warnings if "regulator is a typical" in w] + [f"The current step is {step:g} A within 10 ns. " + BY]
        maps = new.data["base"].maps
        res.data = {"before": old, "after": new}
    else:
        path = net_path(board, net)
        got = []
        for b in (board, new_board):
            say("Working out the net before and after")
            t = tdr(b, net, path.start, path.end, rise=rise)
            issues = return_path(b, net, rise=rise).data["issues"]
            try:
                stubs = len(via_check(b, net, rise).data["bad"])
            except ValueError:
                stubs = 0                                           # no via that joins two layers
            q = net_path(b, net, path.start, path.end)
            z = np.array([s.line.z0 if s.line else 0.0 for s in q.sections])
            lines = np.array([s.line is not None for s in q.sections])
            weight = np.array([s.length for s in q.sections])[lines]
            got.append({"tdr": t, "issues": len(issues), "stubs": stubs, "z": float(np.average(z[lines], weights=weight)), "spread": float(z[lines].max() - z[lines].min()),
                        "via": sum(s.L for s in q.sections if not s.line), "delay": q.delay, "back": float(np.max(abs(t.data["s11"][t.data["f"] <= max(0.35 / rise, 2e6)])))})
        a, b = got
        rows = [_row("Return path problems", a["issues"], b["issues"], str), _row("Vias with a long stub", a["stubs"], b["stubs"], str),
                _row("Reflected at the start, worst up to the edge's highest frequency", a["back"], b["back"], lambda v: f"{v * 100:.1f} %"),
                _row("Average impedance", a["z"], b["z"], lambda v: f"{v:.1f} Ω", 0), _row("Highest minus lowest impedance", a["spread"], b["spread"], lambda v: f"{v:.1f} Ω"),
                _row("Inductance of its vias", a["via"] * 1e9, b["via"] * 1e9, lambda v: f"{v:.2f} nH"), _row("Delay", a["delay"] * 1e12, b["delay"] * 1e12, lambda v: f"{v:.1f} ps", 0)]
        words = Counter(r[3] for r in rows if r[3])
        res.summary = [("Net", f"{net}, {path.start} to {path.end}"), ("Verdict", "No difference" if not words["better"] + words["worse"] else "Better" if not words["worse"] else "Worse" if not words["better"] else "Better in some points, worse in others"),
                       ("Return path problems", f"{a['issues']} before, {b['issues']} after"), ("Reflected at the start", f"{a['back'] * 100:.1f} % before, {b['back'] * 100:.1f} % after")]
        ta, tb = a["tdr"].plots, b["tdr"].plots
        res.plots = [Plot("TDR impedance", "Round-trip time (ns)", "Impedance (Ω)", [("before", *ta[0].series[0][1:]), ("after", *tb[0].series[0][1:])], hlines=ta[0].hlines),
                     Plot("Reflected signal (S11)", "Frequency (Hz)", "dB", [("before", *ta[1].series[0][1:]), ("after", *tb[1].series[0][1:])], logx=True)]
        maps, tail = b["tdr"].maps, []
        res.data = {"before": a, "after": b}
    res.table = (["", "Before", "After", "Change"], rows)
    top = board.thickness
    if e.spots:
        pts = np.array([((x, y, top), (x, y, top + 1.5)) for x, y, _ in e.spots], float)
        maps = [*maps, PathMap("What was changed", "number", pts, np.arange(1.0, len(pts) + 1), np.full(len(pts), 0.35), cmap="viridis", vmin=0.0, vmax=len(pts) + 1.0, marks=list(e.spots))]
    res.maps = maps
    res.warnings = ["Changed: " + "; ".join(e.done) + ".", *e.notes, *tail,
                    "Your board file was not touched. Save results also stores a copy with the change, to open in KiCad. Fill the zones there again (press B) and run its design rule check."]
    res.files = {"with-the-change.kicad_pcb": e.new_text}
    res.data |= {"board": new_board, "rows": rows, "done": e.done}
    return res


def verdict(row, percent):
    return {"same": "No real difference", "better": f"Better, the dip is {percent:.0f} % smaller", "worse": f"Worse, the dip is {-percent:.0f} % deeper"}[row[3]]
