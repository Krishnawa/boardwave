"""Finds the copper path between two pads and turns it into a chain of line sections."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import LineString, Point, Polygon

from .board import Board
from .tline import RLGC, line_params
from .vias import barrel, stub_admittance


@dataclass
class Section1D:
    kind: str               # "line" or "via"
    length: float           # mm
    layer: str
    width: float
    points: list            # [(x, y, z), (x, y, z)]
    line: RLGC | None = None
    L: float = 0.0          # via lumped values
    C: float = 0.0
    height: float = 0.0     # distance to the nearest reference plane, mm
    note: str = ""
    under_plane: bool = False   # the nearest reference is above this section, so it is hidden from the top
    around: tuple = ()      # (below, above, coplanar gap, planes that end close by) used for the line values
    pad: str = ""           # the pad this piece lies in, when that is wider than the track
    barrel: object = None   # for a via: its vias.Barrel, with the unused ends

    @property
    def label(self):
        if self.kind == "via":
            return "via"
        if self.pad:
            return f"pad {self.pad}" + (" over a ground cut" if self.note.startswith("ground cut") else f" ({self.note})" if self.note else "")
        return self.note or f"{self.width:g} mm on {self.layer}"


@dataclass
class NetPath:
    net: str
    start: str
    end: str
    sections: list
    warnings: list = field(default_factory=list)

    @property
    def length(self):
        return sum(s.length for s in self.sections)

    @property
    def delay(self):
        """Seconds, at the 1 GHz stackup values."""
        return sum(math.sqrt(s.line.L[0, 0] * s.line.C[0, 0]) * s.length * 1e-3 if s.line
                   else math.sqrt(s.L * s.C) for s in self.sections)

    @property
    def positions(self):
        return np.concatenate([[0.0], np.cumsum([s.length for s in self.sections])])


def _shortest(board: Board, net, a, b):
    tracks = [t for t in board.tracks if t.net == net]
    pts = {(round(x, 4), round(y, 4), t.layer) for t in tracks for x, y in (t.points[0], t.points[-1])}
    vias = [v for v in board.vias if v.net == net]
    pts |= {(round(v.x, 4), round(v.y, 4), l) for v in vias for l in v.layers}
    pads = board.pads_of(net)
    edges = defaultdict(list)

    def link(u, v, cost, what):
        edges[u].append((v, cost, what, False)); edges[v].append((u, cost, what, True))

    for t in tracks:
        line = t.line
        on = [(line.project(Point(p[:2])), p) for p in pts
              if p[2] == t.layer and line.distance(Point(p[:2])) < t.width / 2]
        on.sort()
        for (d0, p), (d1, q) in zip(on, on[1:]):
            if p != q:
                link(p, q, d1 - d0, ("track", t, d0, d1))
    for i, v in enumerate(vias):
        hub = [p for p in pts if p[2] in v.layers and math.dist(p[:2], (v.x, v.y)) < v.size / 2]
        for l in v.layers:
            for p in hub:
                if p[2] == l:
                    link(("via", i, l), p, 1e-6, None)
        for l0, l1 in zip(v.layers, v.layers[1:]):
            link(("via", i, l0), ("via", i, l1), board.layer(l0).z0 - board.layer(l1).z0, ("via", v, l0, l1))
    for p in pads:
        grown = p.shape.buffer(0.01)
        for l in p.layers:
            link(("pad", p.name), ("pad", p.name, l), 1e-6, None)
            for q in pts:
                if q[2] == l and grown.contains(Point(q[:2])):
                    link(("pad", p.name, l), q, 1e-6, None)
            for i, v in enumerate(vias):
                if l in v.layers and grown.contains(Point(v.x, v.y)):
                    link(("pad", p.name, l), ("via", i, l), 1e-6, None)
    src, dst = ("pad", a), ("pad", b)
    dist, prev, heap, n = {src: 0.0}, {}, [(0.0, 0, src)], 0
    while heap:
        d, _, u = heapq.heappop(heap)
        if u == dst:
            break
        if d > dist[u]:
            continue
        for v, c, what, rev in edges[u]:
            if d + c < dist.get(v, math.inf) - 1e-12:
                dist[v], prev[v] = d + c, (u, what, rev)
                n += 1
                heapq.heappush(heap, (d + c, n, v))
    if dst not in prev:
        raise ValueError(f"No track path from {a} to {b} on net {net}. "
                         "Nets that connect only through a copper zone cannot be used here.")
    steps, u = [], dst
    while u != src:
        u, what, rev = prev[u]
        if what:
            steps.append((what, rev))
    return steps[::-1]


def end_pads(board: Board, net):
    """The two pads of a net that are furthest apart."""
    pads = board.pads_of(net)
    if len(pads) < 2:
        raise ValueError(f"Net {net} needs at least two pads")
    best = max(((math.dist((p.x, p.y), (q.x, q.y)), p.name, q.name)
                for i, p in enumerate(pads) for q in pads[i + 1:]), key=lambda t: t[0])
    return sorted(best[1:], key=lambda n: board.find_pad(n).x)


def local_environment(board: Board, net, layer, x, y):
    """(below, above, coplanar gap) seen by a track at one point, rounded so solves can be reused."""
    below, above = board.reference(x, y, layer)
    q = lambda r: (round(r[0], 4), r[1]) if r else None
    h = min([r[0] for r in (below, above) if r] or [1.0])
    zones = [z[2] for z in board.zones if z[1] == layer and z[0] != net and z[0] in board.plane_nets]
    d = min((z.distance(Point(x, y)) for z in zones), default=math.inf)
    return q(below), q(above), d if d < 4 * h + 1 else None


def _across(shape, m, u, reach):
    """[(from, to)] of a shape on a line through m, square to the direction u. Left of u is negative."""
    n = np.array([u[1], -u[0]])
    cut = shape.intersection(LineString([m - n * reach, m + n * reach]))
    out = []
    for g in getattr(cut, "geoms", [cut]):
        if g.length > 1e-6:
            a, b = sorted(float((np.array(q) - m) @ n) for q in (g.coords[0], g.coords[-1]))
            out.append((a, b))
    return sorted(out)


def _coarse(d):
    """Distances rounded in steps that grow with them, so that similar places share one solve."""
    d = max(d, 0.0)
    return round(round(d * 50) / 50, 4) if d < 0.4 else float(f"{1.15 ** round(math.log(d, 1.15)):.3g}")


def planes_around(board: Board, layer, m, u, width):
    """(below, above, partial) for copper of this width centred on m and running along u.

    below and above are the nearest planes that reach well past both edges. partial holds the
    nearer planes that stop close by, such as the edges of a cut under a pad."""
    i = board.layer_index[layer]
    c = board.copper[i]
    found, partial = [], []
    for others, height in ((board.copper[i + 1:], lambda o: c.z0 - o.z1), (board.copper[:i][::-1], lambda o: o.z0 - c.z1)):
        solid, first, ends = None, None, []
        for o in others:
            h, plane = height(o), board.zone_copper[o.name]
            n = np.array([u[1], -u[0]]) * (width / 2 + 2 * h)
            if shapely.covers(plane, LineString([m - n, m + n])):
                solid = (round(h, 4), o.name)
                break
            mine = []
            for a, b in _across(plane, m, u, width / 2 + 3 * h + 1):
                far = width / 2 + 3 * h
                side = lambda v: math.copysign(width / 2 + _coarse(abs(v) - width / 2), v) if abs(v) > width / 2 else round(v * 20) / 20
                a, b = -math.inf if a < -far else round(side(a), 4), math.inf if b > far else round(side(b), 4)
                if b > a:
                    mine.append((o.name, a, b))
                if a <= 0 <= b and first is None:
                    first = ((round(h, 4), o.name), len(ends))
            ends += mine
        if solid is None and first:             # nothing solid behind it: take the plane under the middle as whole
            solid, ends = first[0], ends[:first[1]]
        found.append(solid)
        partial += ends
    return found[0], found[1], tuple(partial)


def _copper_at(pads, m, u, width):
    """(width, offset of its middle, pad) of the net's copper across the path at m."""
    lo, hi, name = -width / 2, width / 2, ""
    for p in pads:
        for a, b in _across(p.shape, m, u, 20.0):
            if a <= 1e-6 and b >= -1e-6 and (a < lo - 0.01 or b > hi + 0.01):
                lo, hi, name = min(lo, a), max(hi, b), p.name
    w = hi - lo
    return (round(round(w * 50) / 50, 4), (lo + hi) / 2, name) if name else (width, 0.0, "")


def _breaks(board, t, pads, d0, d1):
    """Distances along a track where a pad or a plane begins or ends."""
    line = t.line
    edges = [p.shape.boundary for p in pads] + [board.zone_edges[o.name] for o in board.copper if o.name != t.layer]
    out = [d0]
    for e in edges:
        hit = line.intersection(e)
        out += [line.project(Point(q)) for q in shapely.get_coordinates(hit)]
    out = sorted(d for d in out if d0 <= d < d1 - 0.03)
    keep = [d0]
    for d in out:
        if d > keep[-1] + 0.03:
            keep.append(d)
    return [*keep, d1]


def net_path(board: Board, net, start=None, end=None, step=0.5, shapes=True) -> NetPath:
    """The path in short pieces. shapes=False keeps whole tracks and leaves out pads and small ground cuts."""
    if start is None or end is None:
        start, end = end_pads(board, net)
    out, warns = [], []
    for (what, rev) in _shortest(board, net, start, end):
        if what[0] == "via":
            _, v, l0, l1 = what
            if rev:
                l0, l1 = l1, l0
            za, zb = board.layer(l0).z0, board.layer(l1).z0
            if out and out[-1].kind == "via" and out[-1].points[1][:2] == (v.x, v.y):
                s = out[-1]
                l0 = s.layer
                s.points[1] = (v.x, v.y, zb); s.length += abs(za - zb)
            else:
                s = Section1D("via", abs(za - zb), l0, v.size, [(v.x, v.y, za), (v.x, v.y, zb)])
                out.append(s)
            s.barrel = barrel(board, v, l0, l1)
            s.L, s.C = s.barrel.L, s.barrel.C
            s.height = s.length
            continue
        _, t, d0, d1 = what
        pads = [p for p in board.pads_of(net) if t.layer in p.layers and p.shape.distance(t.line) < 1e-6] if shapes else []
        marks = _breaks(board, t, pads, d0, d1) if shapes else [d0, d1]
        ds = [d0]
        for a, b in zip(marks, marks[1:]):
            m = t.line.interpolate((a + b) / 2)
            fine = min(step, 0.2) if any(p.shape.distance(m) < 1e-6 for p in pads) else step
            ds += list(np.linspace(a, b, max(1, math.ceil((b - a) / fine - 1e-9)) + 1)[1:])
        ds = np.array(ds)
        if rev:
            ds = ds[::-1]
        z = board.layer(t.layer)
        z = (z.z0 + z.z1) / 2
        for v, w in zip(ds, ds[1:]):
            p, q, m = (t.line.interpolate(k) for k in (v, w, (v + w) / 2))
            below, above, near = local_environment(board, net, t.layer, m.x, m.y)
            width, pad, partial, note = t.width, "", (), ""
            if shapes:
                at, u = np.array([m.x, m.y]), np.array([q.x - p.x, q.y - p.y]) / max(math.dist((p.x, p.y), (q.x, q.y)), 1e-9)
                width, shift, pad = _copper_at(pads, at, u, t.width)
                solid = planes_around(board, t.layer, at + shift * np.array([u[1], -u[0]]), u, width)
                over = [r[1] for r in (below, above) if r]
                below, above, partial = solid
            else:
                over = [r[1] for r in (below, above) if r]
            gap = round(max(near - width / 2, 0.05) * 20) / 20 if near else None
            if not below and not above:
                below = (5.0, "none")
                note = "gap in reference plane" if partial else "no reference plane"
            else:
                i = board.layer_index[t.layer]
                adj = [board.copper[j].name for j in (i - 1, i + 1) if 0 <= j < len(board.copper)]
                planes = [a for a in adj if board.zone_copper[a].area > 0.25 * board.outline.area]
                if planes and not any(o in planes for o in over):
                    note = "gap in reference plane"
            if note == "gap in reference plane" and (cut := _cut_under(board, t.layer, pads, m)):
                note = f"ground cut under {cut}"
            params = line_params(board, t.layer, width, below, above, gap, partial)
            out.append(Section1D("line", abs(w - v), t.layer, width, [(p.x, p.y, z), (q.x, q.y, z)],
                                 params, height=_return_height(board, t.layer, below, above, partial), note=note,
                                 under_plane=bool(above) and (not below or above[0] < below[0]), around=(below, above, gap, partial), pad=pad))
    for note in {s.note for s in out if s.note and not s.note.startswith("ground cut")}:
        length = sum(s.length for s in out if s.note == note)
        p = next(s for s in out if s.note == note).points[0]
        warns.append(f"{net}: {note} for {length:.1f} mm near ({p[0]:.1f}, {-p[1]:.1f}) mm.")
    return NetPath(net, start, end, out, warns)


def _cut_under(board, layer, pads, m):
    """The pad above a small hole in a neighbouring plane that lies under the point m."""
    i = board.layer_index[layer]
    for j in (i + 1, i - 1):
        if 0 <= j < len(board.copper):
            for poly in getattr(board.zone_copper[board.copper[j].name], "geoms", [board.zone_copper[board.copper[j].name]]):
                for ring in poly.interiors:
                    hole = Polygon(ring)
                    if hole.covers(m):
                        return next((p.name for p in pads if p.shape.intersects(hole) and hole.area < 6 * p.shape.area), "")
    return ""


def _return_height(board, layer, below, above, partial):
    """How far the return current is from the track: the nearest plane, or the edge of one that stops close by."""
    c = board.layer(layer)
    out = [r[0] for r in (below, above) if r]
    for name, a, b in partial:
        o = board.layer(name)
        side = 0.0 if a <= 0 <= b else min(abs(a), abs(b))
        out.append(math.hypot(max(c.z0 - o.z1, o.z0 - c.z1), side))
    return min(out)


def section_matrices(path: NetPath, f):
    """ABCD matrix of every section, [ns, nf, 2, 2]."""
    from .tline import z_gamma
    f = np.maximum(np.atleast_1d(f), 1.0)
    jw = 2j * np.pi * f
    cache, out = {}, np.zeros((len(path.sections), len(f), 2, 2), complex)
    for i, s in enumerate(path.sections):
        if s.kind == "via":
            zs, y = jw * s.L, jw * s.C / 2
            a = 1 + zs * y
            m = np.stack([np.stack([a, zs], -1), np.stack([y * (2 + zs * y), a], -1)], -2)
            if s.barrel and s.barrel.after > 0.02:              # V, I = m (V, I): a stub adds a branch to ground
                m[..., :, 0] += m[..., :, 1] * stub_admittance(s.barrel, s.barrel.after, f)[:, None]
            if s.barrel and s.barrel.before > 0.02:
                m[..., 1, :] += m[..., 0, :] * stub_admittance(s.barrel, s.barrel.before, f)[:, None]
            out[i] = m
            continue
        key = id(s.line)
        if key not in cache:
            cache[key] = z_gamma(s.line, f)
        z, g = cache[key]
        gl = g * s.length * 1e-3
        ch, sh = np.cosh(gl), np.sinh(gl)
        out[i] = np.stack([np.stack([ch, z * sh], -1), np.stack([sh / z, ch], -1)], -2)
    return out


def drive(path: NetPath, f, zs=50.0, zl=50.0):
    """Voltage and current at every section boundary for a 1 V source, [ns + 1, nf]."""
    f = np.atleast_1d(f)
    zl = np.broadcast_to(np.asarray(zl, complex), f.shape)
    m = section_matrices(path, f)
    vi = np.zeros((len(m) + 1, len(f), 2), complex)
    vi[-1, :, 0], vi[-1, :, 1] = 1.0, 1.0 / zl
    for i in range(len(m) - 1, -1, -1):
        vi[i] = np.einsum("fab,fb->fa", m[i], vi[i + 1])
    scale = 1.0 / (vi[0, :, 0] + zs * vi[0, :, 1])
    vi *= scale[None, :, None]
    return vi[..., 0], vi[..., 1]
