"""Finds the copper path between two pads and turns it into a chain of line sections."""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point

from .board import Board
from .tline import MU0, RLGC, line_params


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
    around: tuple = ()      # (below, above, coplanar gap) used for the line values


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


def via_lc(length, drill, pad, antipad, er):
    """Barrel inductance and capacitance to the planes (Johnson and Graham), H and F."""
    length = max(length, 1e-3)
    ind = 0.2e-9 * length * max(math.log(4 * length / drill) + 1, 0.3)
    cap = 0.0555e-12 * er * length * pad / max(antipad - pad, 0.05)
    return ind, cap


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


def net_path(board: Board, net, start=None, end=None, step=0.5) -> NetPath:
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
                s.points[1] = (v.x, v.y, zb); s.length += abs(za - zb)
            else:
                s = Section1D("via", abs(za - zb), l0, v.size, [(v.x, v.y, za), (v.x, v.y, zb)])
                out.append(s)
            er = np.mean([d.er for d in board.dielectrics]) if board.dielectrics else 4.5
            s.L, s.C = via_lc(s.length, v.drill, v.size, v.size + 0.5, er)
            s.height = s.length
            continue
        _, t, d0, d1 = what
        n = max(1, math.ceil((d1 - d0) / step - 1e-9))
        ds = np.linspace(d0, d1, n + 1)
        if rev:
            ds = ds[::-1]
        z = board.layer(t.layer)
        z = (z.z0 + z.z1) / 2
        for u, w in zip(ds, ds[1:]):
            p, q, m = (t.line.interpolate(k) for k in (u, w, (u + w) / 2))
            below, above, near = local_environment(board, net, t.layer, m.x, m.y)
            gap = round(max(near - t.width / 2, 0.05) * 20) / 20 if near else None
            note = ""
            if not below and not above:
                below = (5.0, "none")
                note = "no reference plane"
            else:
                i = board.layer_index[t.layer]
                adj = [board.copper[j].name for j in (i - 1, i + 1) if 0 <= j < len(board.copper)]
                planes = [a for a in adj if board.zone_copper[a].area > 0.25 * board.outline.area]
                if planes and not any(r and r[1] in planes for r in (below, above)):
                    note = "gap in reference plane"
            params = line_params(board, t.layer, t.width, below, above, gap)
            out.append(Section1D("line", abs(w - u), t.layer, t.width, [(p.x, p.y, z), (q.x, q.y, z)],
                                 params, height=min(r[0] for r in (below, above) if r), note=note,
                                 under_plane=bool(above) and (not below or above[0] < below[0]), around=(below, above, gap)))
    for note in {s.note for s in out if s.note}:
        length = sum(s.length for s in out if s.note == note)
        p = next(s for s in out if s.note == note).points[0]
        warns.append(f"{net}: {note} for {length:.1f} mm near ({p[0]:.1f}, {-p[1]:.1f}) mm.")
    return NetPath(net, start, end, out, warns)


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
            out[i] = np.stack([np.stack([a, zs], -1), np.stack([y * (2 + zs * y), a], -1)], -2)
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
