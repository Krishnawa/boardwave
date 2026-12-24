"""Reads a .kicad_pcb file (KiCad 6 to 10) without needing KiCad installed.

All lengths are millimetres. KiCad's y axis points down; here y points up, so
every y read from the file is negated. z = 0 is the bottom face of the bottom
copper layer and grows towards the top layer.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property

import shapely
from shapely import STRtree, affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union

RAIL = re.compile(r"(^|/)(\+|vcc|vdd|vbus|vin\b|vbat|vsys|v\d)|\+\d|\d+v\d*$", re.I)
_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)')


def parse_sexpr(text: str) -> list:
    stack, cur = [], []
    for m in _TOKEN.finditer(text):
        quoted, paren, atom = m.groups()
        if paren == "(":
            stack.append(cur)
            cur = []
        elif paren == ")":
            if not stack:
                raise ValueError("Unbalanced parentheses in board file")
            done, cur = cur, stack.pop()
            cur.append(done)
        elif atom is not None:
            cur.append(atom)
        else:
            cur.append(re.sub(r"\\(.)", r"\1", quoted).replace("{slash}", "/"))
    if stack or not cur:
        raise ValueError("Board file is truncated or empty")
    return cur[0]


def _all(node, key):
    return [n for n in node if isinstance(n, list) and n and n[0] == key]


def _get(node, key):
    return next((n for n in node if isinstance(n, list) and n and n[0] == key), None)


def _val(node, key, default=None):
    n = _get(node, key)
    return n[1] if n and len(n) > 1 else default


def _num(node, key, default=0.0):
    v = _val(node, key)
    return default if v is None else float(v)


def _xy(node, key):
    n = _get(node, key)
    return (float(n[1]), -float(n[2])) if n else None


def arc_points(a, m, b, tol=0.01):
    """Points along the circular arc a -> m -> b."""
    ax, ay, bx, by, cx, cy = *a, *m, *b
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [a, b]
    s = lambda x, y: x * x + y * y
    ux = (s(ax, ay) * (by - cy) + s(bx, by) * (cy - ay) + s(cx, cy) * (ay - by)) / d
    uy = (s(ax, ay) * (cx - bx) + s(bx, by) * (ax - cx) + s(cx, cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    t0, tm, t1 = (math.atan2(p[1] - uy, p[0] - ux) for p in (a, m, b))
    sweep = (t1 - t0) % (2 * math.pi)
    if (tm - t0) % (2 * math.pi) > sweep:
        sweep -= 2 * math.pi
    step = 2 * math.acos(max(0.0, 1 - tol / max(r, tol * 2)))
    n = max(2, math.ceil(abs(sweep) / max(step, 0.02)))
    pts = [(ux + r * math.cos(t0 + sweep * i / n), uy + r * math.sin(t0 + sweep * i / n))
           for i in range(n + 1)]
    pts[0], pts[-1] = a, b
    return pts


@dataclass
class Track:
    net: str
    layer: str
    width: float
    points: list            # two points for a segment, more for an arc

    @cached_property
    def line(self):
        return LineString(self.points)

    @property
    def length(self):
        return self.line.length


@dataclass
class Via:
    net: str
    x: float
    y: float
    size: float
    drill: float
    layers: tuple           # copper layers the barrel connects


@dataclass
class Pad:
    net: str
    ref: str
    number: str
    x: float
    y: float
    layers: tuple
    shape: object           # shapely polygon in board coordinates
    drill: float = 0.0

    @property
    def name(self):
        return f"{self.ref}.{self.number}"


@dataclass
class Component:
    ref: str
    value: str
    footprint: str
    x: float
    y: float
    layer: str
    pads: list
    rotation: float = 0.0
    props: dict = field(default_factory=dict)    # every KiCad field, the BW_ ones included
    about: str = ""                              # footprint description and tags

    @property
    def nets(self):
        return list(dict.fromkeys(p.net for p in self.pads if p.net))


@dataclass
class CopperLayer:
    name: str
    thickness: float
    z0: float

    @property
    def z1(self):
        return self.z0 + self.thickness


@dataclass
class Dielectric:
    name: str
    z0: float
    z1: float
    er: float
    tand: float


@dataclass
class Board:
    path: str
    copper: list            # CopperLayer, top first
    dielectrics: list       # Dielectric between copper layers, top first
    mask: dict              # {"top": (thickness, er), "bottom": ...}
    tracks: list
    vias: list
    pads: list
    components: list
    zones: list             # (net, layer, polygon)
    outline: object
    notes: list = field(default_factory=list)
    finish: dict = field(default_factory=dict)   # {"mask": colour, "silk": colour, "pads": finish}, as named in KiCad
    file: str = ""          # where the board was read from, when that is a copy made by the KiCad button
    stackup_edited: bool = False    # changed in the Stackup window, so it differs from the file

    # ---- lookups -------------------------------------------------------
    @cached_property
    def layer_index(self):
        return {c.name: i for i, c in enumerate(self.copper)}

    def layer(self, name) -> CopperLayer:
        return self.copper[self.layer_index[name]]

    @cached_property
    def nets(self):
        names = {o.net for o in (*self.tracks, *self.vias, *self.pads)} | {z[0] for z in self.zones}
        return sorted(n for n in names if n)

    @cached_property
    def net_length(self):
        out = defaultdict(float)
        for t in self.tracks:
            out[t.net] += t.length
        return dict(out)

    @cached_property
    def plane_nets(self):
        """Nets poured over a real share of the board. Teardrops are zones too, and do not count."""
        area = defaultdict(float)
        for net, _, poly in self.zones:
            area[net] += poly.area
        return {n for n, a in area.items() if a > 0.04 * self.outline.area}

    def signal_nets(self):
        """Routed nets that are neither planes nor supply rails, longest first."""
        return sorted((n for n in self.net_length if n and n not in self.plane_nets and not RAIL.search(n)),
                      key=lambda n: -self.net_length[n])

    def pads_of(self, net):
        return [p for p in self.pads if p.net == net]

    def find_pad(self, name) -> Pad:
        for p in self.pads:
            if p.name == name:
                return p
        raise KeyError(f"No pad called {name} on this board")

    def component(self, ref):
        for c in self.components:
            if c.ref == ref:
                return c
        raise ValueError(f"No component called {ref}")

    def with_height(self, layer, height):
        """A copy whose dielectric between `layer` and the plane it refers to has another thickness."""
        i = self.layer_index[layer]
        below = i + 1 < len(self.copper)
        lo, hi = (self.copper[i + 1], self.copper[i]) if below else (self.copper[i], self.copper[i - 1])
        grow = height / (hi.z0 - lo.z1)
        move = height - (hi.z0 - lo.z1)
        z = lambda v: v if v <= lo.z1 + 1e-9 else lo.z1 + (v - lo.z1) * grow if v <= hi.z0 + 1e-9 else v + move
        r = lambda v: round(z(v), 6)
        out = replace(self, copper=[replace(c, z0=r(c.z0)) for c in self.copper],
                      dielectrics=[replace(d, z0=r(d.z0), z1=r(d.z1)) for d in self.dielectrics])
        for k in ("zone_copper", "zone_edges", "layer_index", "nets", "plane_nets", "net_length"):    # these do not depend on heights
            out.__dict__[k] = getattr(self, k)
        return out

    def guess_ground(self):
        named = [n for n in self.nets if re.search(r"gnd|ground|vss", n, re.I)]
        pads = defaultdict(int)
        for p in self.pads:
            pads[p.net] += 1
        pool = named or list(self.plane_nets)
        return max(pool, key=lambda n: pads[n]) if pool else None

    # ---- geometry ------------------------------------------------------
    def net_copper(self, net, layer):
        """Union of all copper of one net on one layer."""
        parts = [t.line.buffer(t.width / 2) for t in self.tracks if t.net == net and t.layer == layer]
        parts += [Point(v.x, v.y).buffer(v.size / 2) for v in self.vias
                  if v.net == net and layer in v.layers]
        parts += [p.shape for p in self.pads if p.net == net and layer in p.layers]
        parts += [z[2] for z in self.zones if z[0] == net and z[1] == layer]
        return unary_union(parts) if parts else Polygon()

    @cached_property
    def zone_copper(self):
        """Per layer union of zone fills, used as candidate reference planes."""
        out = {}
        for c in self.copper:
            polys = [z[2] for z in self.zones if z[1] == c.name]
            merged = unary_union(polys) if polys else Polygon()
            # clearance holes around vias and pins do not break a return path worth modelling. A cut under a pad does
            barrels = [Point(v.x, v.y).buffer(v.size / 2 + 0.6) for v in self.vias if c.name in v.layers]
            barrels += [p.shape.buffer(0.6) for p in self.pads if p.drill and c.name in p.layers]
            tree = STRtree(barrels)

            def clearance(ring):
                hole = Polygon(ring)
                if hole.area > 2.0:
                    return False
                near = [barrels[i] for i in tree.query(hole)]
                return bool(near) and hole.difference(unary_union(near)).area < 0.02 * hole.area
            parts = getattr(merged, "geoms", [merged])
            out[c.name] = unary_union([Polygon(p.exterior, [r for r in p.interiors if not clearance(r)])
                                       for p in parts if not p.is_empty])
            shapely.prepare(out[c.name])
        return out

    @cached_property
    def zone_edges(self):
        return {k: v.boundary for k, v in self.zone_copper.items()}

    def reference(self, x, y, layer, own_net=None):
        """Nearest plane below and above a point: ((height, layer) or None, same)."""
        i = self.layer_index[layer]
        c = self.copper[i]
        below = above = None
        for o in self.copper[i + 1:]:
            if shapely.contains_xy(self.zone_copper[o.name], x, y):
                below = (c.z0 - o.z1, o.name)
                break
        for o in reversed(self.copper[:i]):
            if shapely.contains_xy(self.zone_copper[o.name], x, y):
                above = (o.z0 - c.z1, o.name)
                break
        return below, above

    @property
    def thickness(self):
        return self.copper[0].z1


# ---- loading -----------------------------------------------------------

def _pad_shape(pad, x, y, angle):
    size = _get(pad, "size")
    w, h = float(size[1]), float(size[2])
    kind = pad[3]
    if kind == "circle":
        s = Point(0, 0).buffer(w / 2)
    elif kind == "oval":
        r = min(w, h) / 2
        s = LineString([(-(w / 2 - r), -(h / 2 - r)), (w / 2 - r, h / 2 - r)]).buffer(r) \
            if w != h else Point(0, 0).buffer(r)
    elif kind == "roundrect":
        r = _num(pad, "roundrect_rratio", 0.25) * min(w, h)
        s = box(-w / 2 + r, -h / 2 + r, w / 2 - r, h / 2 - r).buffer(r) if r > 0 else box(-w / 2, -h / 2, w / 2, h / 2)
    elif kind == "custom":
        opts = _get(pad, "options") or []
        s = box(-w / 2, -h / 2, w / 2, h / 2) if _val(opts, "anchor") == "rect" else Point(0, 0).buffer(w / 2)
        for g in _all(_get(pad, "primitives") or [], "gr_poly"):
            poly = Polygon(_points(_get(g, "pts"))).buffer(_num(g, "width") / 2)
            s = s.union(poly.buffer(0))
    else:
        s = box(-w / 2, -h / 2, w / 2, h / 2)
    off = _xy(_get(pad, "drill") or [], "offset")
    if off:
        s = affinity.translate(s, *off)
    return affinity.translate(affinity.rotate(s, angle, origin=(0, 0)), x, y)


def _points(pts):
    out = []
    for p in pts[1:]:
        if p[0] == "xy":
            out.append((float(p[1]), -float(p[2])))
        elif p[0] == "arc":
            out += arc_points(_xy(p, "start"), _xy(p, "mid"), _xy(p, "end"))
    return out


def _expand(layers, copper):
    out = []
    for l in layers:
        if l == "*.Cu":
            out += copper
        elif l == "F&B.Cu":
            out += [copper[0], copper[-1]]
        elif l in copper:
            out.append(l)
    return tuple(dict.fromkeys(out))


def _stackup(tree, copper_names, notes):
    thickness = _num(_get(tree, "general") or [], "thickness", 1.6)
    stack = _get(_get(tree, "setup") or [], "stackup")
    cu, die, mask = [], [], {"top": (0.0, 3.3), "bottom": (0.0, 3.3)}
    if stack:
        gap = []
        for lay in _all(stack, "layer"):
            name, kind = lay[1], (_val(lay, "type") or "").lower()
            if name in copper_names:
                if cu:
                    die.append(gap)
                gap = []
                cu.append((name, _num(lay, "thickness", 0.035)))
            elif "mask" in kind:
                side = "top" if name.startswith("F") else "bottom"
                mask[side] = (_num(lay, "thickness", 0.01), _num(lay, "epsilon_r", 3.3))
            elif name.startswith("dielectric"):
                sub = [[]]
                for item in lay[2:]:
                    if item == "addsublayer":
                        sub.append([])
                    elif isinstance(item, list):
                        sub[-1].append(item)
                for s in sub:
                    gap.append((_num(s, "thickness", 0.0), _num(s, "epsilon_r", 4.5),
                                _num(s, "loss_tangent", 0.02)))
        if [c[0] for c in cu] != copper_names or any(sum(g[0] for g in d) <= 0 for d in die):
            notes.append("Stackup in the file is incomplete, so default FR-4 values are used.")
            stack = None
    else:
        notes.append("No stackup in the file: assuming FR-4, er 4.5, loss tangent 0.02, 35 um copper. "
                     "Set it in KiCad under Board Setup > Physical Stackup.")
    if not stack:
        n = len(copper_names)
        cu = [(c, 0.035) for c in copper_names]
        d = (thickness - 0.035 * n) / max(n - 1, 1)
        die = [[(d, 4.5, 0.02)] for _ in range(n - 1)]
        mask = {"top": (0.01, 3.3), "bottom": (0.01, 3.3)}
    z = sum(c[1] for c in cu) + sum(g[0] for d in die for g in d)
    copper, diel = [], []
    for i, (name, t) in enumerate(cu):
        z -= t
        copper.append(CopperLayer(name, t, round(max(z, 0.0), 6)))
        for k, (h, er, td) in enumerate(die[i] if i < len(die) else []):
            diel.append(Dielectric(f"d{i + 1}.{k + 1}", round(z - h, 6), round(z, 6), er, td))
            z -= h
    return copper, diel, mask


def load_board(path) -> Board:
    with open(path, encoding="utf-8") as f:
        tree = parse_sexpr(f.read())
    if not tree or tree[0] != "kicad_pcb":
        raise ValueError("This is not a .kicad_pcb file")
    notes = []
    rows = [l for l in _get(tree, "layers")[1:] if isinstance(l, list) and l[1].endswith(".Cu")]
    inner = sorted((l[1] for l in rows if l[1].startswith("In")), key=lambda n: int(re.sub(r"\D", "", n)))
    names = ["F.Cu", *inner, "B.Cu"]
    copper, diel, mask = _stackup(tree, names, notes)

    numbered = {n[1]: n[2] for n in _all(tree, "net") if len(n) > 2}

    def net_of(node):
        n = _get(node, "net")
        if not n or len(n) < 2:
            return ""
        if len(n) > 2:
            return n[2]
        return numbered.get(n[1], "" if n[1] == "0" else n[1])

    tracks = []
    for t in _all(tree, "segment") + _all(tree, "arc"):
        a, b, m = _xy(t, "start"), _xy(t, "end"), _xy(t, "mid")
        if a == b:
            continue
        tracks.append(Track(net_of(t), _val(t, "layer"), _num(t, "width"),
                            arc_points(a, m, b) if m else [a, b]))
    vias = []
    for v in _all(tree, "via"):
        ends = [l for l in _get(v, "layers")[1:] if l in names]
        i, j = sorted((names.index(ends[0]), names.index(ends[-1])))
        x, y = _xy(v, "at")
        vias.append(Via(net_of(v), x, y, _num(v, "size"), _num(v, "drill", _num(v, "size") / 2),
                        tuple(names[i:j + 1])))

    pads, comps = [], []
    for fp in _all(tree, "footprint") + _all(tree, "module"):
        at = _get(fp, "at")
        fx, fy, rot = float(at[1]), -float(at[2]), float(at[3]) if len(at) > 3 else 0.0
        props = {p[1]: p[2] for p in _all(fp, "property") if len(p) > 2}
        for t in _all(fp, "fp_text"):
            props.setdefault({"reference": "Reference", "value": "Value"}.get(t[1], t[1]), t[2])
        ref = props.get("Reference", "?")
        own = []
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        for p in _all(fp, "pad"):
            pa = _get(p, "at")
            px, py = float(pa[1]), -float(pa[2])
            ang = float(pa[3]) if len(pa) > 3 else 0.0
            x, y = fx + px * c - py * s, fy + px * s + py * c
            lays = _expand(_get(p, "layers")[1:], names)
            if not lays or p[2] == "np_thru_hole":
                continue
            drill = next((float(d) for d in (_get(p, "drill") or [])[1:]
                          if isinstance(d, str) and d != "oval"), 0.0)
            own.append(Pad(net_of(p), ref, p[1], x, y, lays, _pad_shape(p, x, y, ang), drill))
        pads += own
        comps.append(Component(ref, props.get("Value", ""), fp[1], fx, fy, _val(fp, "layer"), own, rot, props,
                               " ".join(str(_val(fp, k) or "") for k in ("descr", "tags"))))

    zones, unfilled = [], []
    for z in _all(tree, "zone"):
        if _get(z, "keepout"):
            continue
        net = _val(z, "net_name") or net_of(z)
        filled = _all(z, "filled_polygon")
        if not filled:
            unfilled.append(net)
        for fpoly in filled:
            poly = Polygon(_points(_get(fpoly, "pts"))).buffer(0)
            if not poly.is_empty:
                zones.append((net, _val(fpoly, "layer") or _val(z, "layer"), poly))
    if unfilled:
        notes.append("These zones are not filled: " + ", ".join(sorted(set(unfilled)))
                     + ". Open the board in KiCad, press B, save, and load it again.")

    return Board(str(path), copper, diel, mask, tracks, vias, pads, comps, zones,
                 _outline(tree, tracks, pads, zones, notes), notes, _finish(tree))


def _finish(tree):
    """Colours and pad finish from Board Setup > Physical Stackup."""
    stack = _get(_get(tree, "setup") or [], "stackup") or []
    out = {"mask": "Green", "silk": "White", "pads": _val(stack, "copper_finish") or "None"}
    for lay in _all(stack, "layer"):
        kind = {"F.Mask": "mask", "F.SilkS": "silk"}.get(lay[1])
        if kind and _val(lay, "color"):
            out[kind] = _val(lay, "color")
    return out


def _outline(tree, tracks, pads, zones, notes):
    lines, closed = [], []
    for g in tree:
        if not isinstance(g, list) or not str(g[0]).startswith("gr_") or _val(g, "layer") != "Edge.Cuts":
            continue
        if g[0] == "gr_line":
            lines.append(LineString([_xy(g, "start"), _xy(g, "end")]))
        elif g[0] == "gr_arc" and _get(g, "mid"):
            lines.append(LineString(arc_points(_xy(g, "start"), _xy(g, "mid"), _xy(g, "end"))))
        elif g[0] == "gr_rect":
            (x0, y0), (x1, y1) = _xy(g, "start"), _xy(g, "end")
            closed.append(box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
        elif g[0] == "gr_circle":
            c, e = _xy(g, "center"), _xy(g, "end")
            closed.append(Point(c).buffer(math.dist(c, e)))
        elif g[0] == "gr_poly":
            closed.append(Polygon(_points(_get(g, "pts"))))
    if lines:
        merged = unary_union([shapely.set_precision(l, 1e-3) for l in lines])
        closed += list(polygonize(merged))
        if not closed:                      # hand-drawn edges often miss each other by a hair
            for gap in (0.15, 0.6):
                band = merged.buffer(gap)
                closed = [Polygon(r).buffer(gap) for p in getattr(band, "geoms", [band]) for r in p.interiors]
                if closed:
                    notes.append(f"The board edge has a gap of up to {2 * gap:g} mm. It was closed for the simulation.")
                    break
    if closed:
        closed.sort(key=lambda p: -p.area)
        out = closed[0]
        for p in closed[1:]:            # inside: a cut-out. Outside: another board in the same file.
            out = out.difference(p) if out.buffer(1e-3).contains(p) else out.union(p)
        return out
    notes.append("No closed board edge found, so the board is taken as the area around its copper.")
    geo = [t.line for t in tracks] + [p.shape for p in pads] + [z[2] for z in zones]
    if not geo:
        raise ValueError("The board has no edge and no copper")
    return box(*shapely.total_bounds(geo)).buffer(1.0, join_style="mitre")
