"""Signal vias: the barrel, the unused end below or above it (the stub), and the nearest ground via."""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from .board import Board
from .powertree import grounds

NEAR = 5.0              # times the barrel length: ground vias further away than this do not help


@dataclass
class Barrel:
    L: float            # H, of the used part
    C: float            # F, of the used part
    before: float       # mm of unused barrel on the side the signal enters
    after: float        # mm of unused barrel on the side it leaves
    zc: float           # ohm, the barrel as a short line
    speed: float        # m/s along the barrel
    ground: float       # mm to the nearest ground via, inf when there is none


def ground_vias(board: Board):
    """[n, 2] places where ground reaches through the board."""
    if "_ground_vias" not in board.__dict__:
        g = grounds(board)
        pts = [(v.x, v.y) for v in board.vias if v.net in g] + [(p.x, p.y) for p in board.pads if p.drill and p.net in g]
        board.__dict__["_ground_vias"] = np.array(pts, float).reshape(-1, 2)
    return board.__dict__["_ground_vias"]


def via_lc(length, drill, pad, antipad, er):
    """Barrel inductance and capacitance to the planes (Johnson and Graham), H and F. No ground via nearby."""
    length = max(length, 1e-3)
    ind = 0.2e-9 * length * max(math.log(4 * length / drill) + 1, 0.3)
    cap = 0.0555e-12 * er * length * pad / max(antipad - pad, 0.05)
    return ind, cap


def _loop(h, r, dist):
    """Inductance in H of a barrel of h mm and radius r mm with ground vias at the given distances in mm."""
    alone = via_lc(h, 2 * r, 1.0, 2.0, 1.0)[0]
    near = np.sort(dist)[:6]
    near = near[near < NEAR * max(h, 0.2)]
    if not len(near):
        return alone
    s = max(float(np.exp(np.mean(np.log(near)))), 1.5 * r)
    return min(alone, 0.2e-9 * h * (1 + 1 / len(near)) * math.log(s / r))


def barrel(board: Board, via, l0, l1) -> Barrel:
    """The via as a signal sees it that enters on layer l0 and leaves on l1."""
    a, b = board.layer(l0), board.layer(l1)
    h = max(abs(a.z0 - b.z0), 1e-3)
    er = float(np.mean([d.er for d in board.dielectrics])) if board.dielectrics else 4.5
    g = ground_vias(board)
    dist = np.hypot(g[:, 0] - via.x, g[:, 1] - via.y) if len(g) else np.array([])
    dist = dist[dist > via.drill / 2]
    ind = _loop(h, via.drill / 2, dist)
    cap = via_lc(h, via.drill, via.size, via.size + 0.5, er)[1]         # with 0.25 mm of clearance around the via pad
    top, bottom = board.layer(via.layers[0]).z0, board.layer(via.layers[-1]).z0
    hi, lo = max(a.z0, b.z0), min(a.z0, b.z0)
    up, down = top - hi, lo - bottom
    before, after = (up, down) if a.z0 >= b.z0 else (down, up)
    return Barrel(ind, cap, max(before, 0.0), max(after, 0.0), math.sqrt(ind / cap), h * 1e-3 / math.sqrt(ind * cap),
                  float(dist.min()) if len(dist) else math.inf)


def stub_admittance(b, mm, f):
    """An unused end is an open line: it shorts the signal where it is a quarter wave long."""
    x = 2 * np.pi * np.asarray(f, float) * mm * 1e-3 / b.speed
    return 1j * np.tan(x * (1 - 0.01j)) / b.zc


def resonance(b, mm):
    return b.speed / (4 * mm * 1e-3) if mm > 1e-3 else math.inf


def connected_layers(board: Board, nets):
    """[(via, [layers that a track or pad of its net joins, top first])] for every via on these nets."""
    from collections import defaultdict
    from shapely.geometry import Point
    nets = set(nets)
    tracks, pads, out = defaultdict(list), defaultdict(list), []
    for t in board.tracks:
        if t.net in nets:
            tracks[t.net].append(t)
    for p in board.pads:
        if p.net in nets:
            pads[p.net].append(p)
    for v in board.vias:
        if v.net not in nets:
            continue
        here = Point(v.x, v.y)
        on = {t.layer for t in tracks[v.net] if t.layer in v.layers and here.distance(t.line) < v.size / 2}
        for p in pads[v.net]:
            if p.shape.distance(here) < v.size / 2:
                on |= set(p.layers) & set(v.layers)
        on |= {z[1] for z in board.zones if z[0] == v.net and z[1] in v.layers and z[2].distance(here) < v.size / 2}
        out.append((v, sorted(on, key=board.layer_index.get)))
    return out
