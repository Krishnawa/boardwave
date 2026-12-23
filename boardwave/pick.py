"""What is under a click on the board."""
from __future__ import annotations

from dataclasses import dataclass

import shapely
from shapely.geometry import Point, box

REACH = 0.8         # mm around the click


@dataclass
class Hit:
    pad: object = None          # the pad itself
    net: str = ""               # of the pad, track or via, else of the copper pour
    part: object = None         # component whose pads surround the click


def at(board, x, y, side="F.Cu", layers=None):
    """side is the outer layer that faces the viewer. layers limits the search to the copper that is shown."""
    p = Point(x, y)
    seen = lambda on: not layers or any(q in layers for q in on)
    far = lambda on: 0.0 if side in on else 0.3         # what faces the viewer wins over what lies behind it
    best = min(((q.shape.distance(p) + far(q.layers), q.shape.area, i) for i, q in enumerate(board.pads) if seen(q.layers)), default=None)
    pad = board.pads[best[2]] if best and best[0] <= REACH * 0.4 + far(board.pads[best[2]].layers) else None
    out = Hit(pad, pad.net if pad else "")
    if not out.net:
        lines = [(max(t.line.distance(p) - t.width / 2, 0) + far((t.layer,)), t.net) for t in board.tracks if t.net and seen((t.layer,))]
        lines += [(max(p.distance(Point(v.x, v.y)) - v.size / 2, 0) + far(v.layers) * 0.5, v.net) for v in board.vias if v.net and seen(v.layers)]
        d, net = min(lines, default=(9.0, ""))
        if d <= REACH:
            out.net = net
        else:
            pours = [(far((z[1],)), z[0]) for z in board.zones if z[0] and seen((z[1],)) and z[2].contains(p)]
            out.net = min(pours, default=(0, ""))[1]
    around = []
    for c in board.components:
        if c.pads:
            b = box(*shapely.total_bounds([q.shape for q in c.pads]))
            if b.buffer(0.3).contains(p):
                around.append((c.layer != side, b.area, c.ref, c))
    out.part = min(around, key=lambda q: q[:3])[3] if around else None
    return out
