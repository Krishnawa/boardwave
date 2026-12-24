"""The 3D board and result overlays as PyVista meshes, plus export to Blender and FreeCAD."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pyvista as pv
import shapely
from shapely.geometry import Point
from shapely.ops import unary_union

from .draw import _quads, cmap_of, layer_color, norm_of
from .result import FieldMovie, LineMap, MapLayer, PathMap, SliceMap, frame_count


def slab(geom, z0, z1):
    """Extruded polygon with holes."""
    geom = geom.simplify(0.01)
    tris = shapely.constrained_delaunay_triangles(geom)
    pts = np.array([np.asarray(t.exterior.coords)[:3, :2] for t in tris.geoms])
    if not len(pts):
        return pv.PolyData()
    n = len(pts)
    flat = pts.reshape(-1, 2)
    bottom, top = np.c_[flat, np.full(3 * n, z0)], np.c_[flat, np.full(3 * n, z1)]
    verts, faces, count = [bottom, top], [], 6 * n
    idx = np.arange(3 * n).reshape(n, 3)
    faces += [np.c_[np.full(n, 3), idx[:, ::-1]], np.c_[np.full(n, 3), idx + 3 * n]]
    for p in getattr(geom, "geoms", [geom]):
        for ring in (p.exterior, *p.interiors):
            c = np.asarray(ring.coords)[:, :2]
            m = len(c) - 1
            verts += [np.c_[c[:-1], np.full(m, z0)], np.c_[c[1:], np.full(m, z0)],
                      np.c_[c[1:], np.full(m, z1)], np.c_[c[:-1], np.full(m, z1)]]
            a = count + np.arange(m)
            faces += [np.c_[np.full(m, 3), a, a + m, a + 2 * m], np.c_[np.full(m, 3), a, a + 2 * m, a + 3 * m]]
            count += 4 * m
    return pv.PolyData(np.concatenate(verts), np.concatenate(faces).ravel())


def board_meshes(board, layers=None):
    """[(name, mesh, colour, opacity)]"""
    layers = [c.name for c in board.copper] if layers is None else layers
    key = (*layers, *((c.z0, c.z1) for c in board.copper))      # building takes half a minute on a dense board
    built = board.__dict__.setdefault("_meshes", {})
    if key not in built:
        built[key] = _board_meshes(board, layers)
    return list(built[key])


def _board_meshes(board, layers):
    holes = [Point(v.x, v.y).buffer(v.drill / 2, 6) for v in board.vias]
    holes += [Point(p.x, p.y).buffer(p.drill / 2, 8) for p in board.pads if p.drill]
    drill = unary_union(holes) if holes else None
    body = board.outline.difference(drill) if drill else board.outline
    out = [("Board", slab(body, board.copper[-1].z1, board.copper[0].z0), "#1c5b3a", 0.55)]
    for c in board.copper:
        if c.name not in layers:
            continue
        g = unary_union([board.net_copper(n, c.name) for n in {*board.nets, ""}])
        if g.is_empty:
            continue
        g = g.difference(drill) if drill else g
        plane = board.zone_copper[c.name].area > 0.25 * board.outline.area
        out.append((c.name, slab(g, c.z0, c.z1), layer_color(board, c.name), 0.25 if plane else 1.0))
    if len(layers) > 1:
        tubes = [pv.Tube(pointa=(v.x, v.y, board.layer(v.layers[-1]).z0), pointb=(v.x, v.y, board.layer(v.layers[0]).z1),
                         radius=v.drill / 2, n_sides=10) for v in board.vias]
        if tubes:
            out.append(("Vias", pv.merge(tubes), "#d8b26a", 1.0))
    return out


def component_meshes(board):
    """Plain blocks sized from the pads: enough to recognise the board."""
    boxes = []
    for c in board.components:
        if not c.pads:
            continue
        x0, y0, x1, y1 = shapely.total_bounds([p.shape for p in c.pads])
        h = float(np.clip(0.35 * min(x1 - x0, y1 - y0), 0.35, 3.0))
        s = 0.12 * min(x1 - x0, y1 - y0)
        top = c.layer == "F.Cu"
        z = (board.thickness + 0.02, board.thickness + h) if top else (-h, -0.02)
        boxes.append(pv.Box((x0 + s, x1 - s, y0 + s, y1 - s, *z)))
    return pv.merge(boxes) if boxes else None


def map_frames(m):
    """The values of every step, first axis = step."""
    if isinstance(m, FieldMovie):
        return m.frames
    still = 2 if isinstance(m, MapLayer) else 1
    return m.values if m.values.ndim > still else m.values[None]


def slice_grid(m, frame):
    """The cut through the trace, standing upright on the board."""
    s = m.sections[m.which[frame]]
    traces = [c for c in s.conductors if c[4] > 0]
    c0 = np.mean([(c[0] + c[1]) / 2 for c in traces])
    w = max(c[1] for c in traces) - min(c[0] for c in traces)
    h = max(0.8, 2 * w)
    zt = np.mean([c[2] for c in traces])
    ix = (s.x > c0 - w / 2 - 2 * h) & (s.x < c0 + w / 2 + 2 * h)
    iz = (s.z > zt - 1.5 * h) & (s.z < zt + 1.5 * h)
    x, z = np.meshgrid(s.x[ix] - c0, s.z[iz])
    p, u = m.centre[frame], m.across[frame]
    return pv.StructuredGrid(p[0] + u[0] * x, p[1] + u[1] * x, z), s.values[np.ix_(iz, ix)]


def overlay_mesh(m, frame=0, step=False):
    """Mesh with the values of one step in "v". step=True returns (mesh, set(values of a step)) to animate it."""
    if isinstance(m, SliceMap):
        mesh, v = slice_grid(m, frame)
        mesh.point_data["v"] = np.maximum(v, 1e-3).ravel(order="F")
        return mesh
    frames = map_frames(m)
    if isinstance(m, (LineMap, PathMap)):
        if isinstance(m, LineMap):
            quads, keep = _quads(m, 0.25)
            n = len(quads)
            z = np.repeat(m.z[keep], 4) + 0.06
            mesh = pv.PolyData(np.c_[quads.reshape(-1, 2), z], np.c_[np.full(n, 4), np.arange(4 * n).reshape(n, 4)].ravel())
            mesh = mesh.extrude((0, 0, 0.08), capping=True)
            src = mesh.points[:4 * n, :2].reshape(n, 4, 2).mean(1)
            from scipy.spatial import cKDTree
            cell = np.flatnonzero(keep)[cKDTree(src).query(mesh.cell_centers().points[:, :2])[1]]
        else:
            tubes = [pv.Tube(pointa=a, pointb=b, radius=float(max(r, 0.06)), n_sides=12).triangulate() if not np.allclose(a, b)
                     else pv.Sphere(radius=float(max(r, 0.06)), center=a) for (a, b), r in zip(m.points, m.radius)]
            cell = np.repeat(np.arange(len(tubes)), [q.n_cells for q in tubes])
            counts = np.cumsum([0] + [q.n_points for q in tubes])
            mesh = pv.PolyData(np.concatenate([q.points for q in tubes]),
                               np.concatenate([(q.faces.reshape(-1, 4) + [0, c, c, c]).ravel() for q, c in zip(tubes, counts)]))
        put = lambda v: mesh.cell_data.set_array(np.asarray(v, float)[cell], "v")
        put(frames[frame])
        return (mesh, put) if step else mesh
    gx, gy = np.meshgrid(m.x, m.y)
    mesh = pv.StructuredGrid(gx, gy, np.full_like(gx, m.z + 0.03, dtype=float))
    order = np.arange(gx.size).reshape(gx.shape).ravel(order="F")
    data = frames[frame].ravel()[order]
    mesh.point_data["v"] = data
    if isinstance(m, MapLayer) and np.isnan(data).any() and np.isfinite(data).any():
        mesh.point_data["at"] = order
        mesh = mesh.threshold(value=-1e30, scalars="v", all_scalars=True)
        order = np.asarray(mesh.point_data["at"])
    put = lambda v: mesh.point_data.set_array(np.asarray(v, float).ravel()[order], "v")
    return (mesh, put) if step else mesh


def add_scene(pl, board, layers=None, parts=True, antenna=None, cache=None):
    if antenna is not None:
        x0, y0, x1, y1 = antenna.board
        pl.add_mesh(pv.Box((x0, x1, y0, y1, 0, antenna.h)), color="#1c5b3a", opacity=0.45, name="Board")
        for i, (ps, z, col) in enumerate(((antenna.top, antenna.h, "#c8553d"), (antenna.bottom, -0.035, "#4a7fc1"))):
            for j, p in enumerate(ps):
                pl.add_mesh(slab(p, z, z + 0.035), color=col, name=f"cu{i}{j}")
        return
    cache = {} if cache is None else cache
    key = ("meshes", tuple(layers or ()))
    if key not in cache:
        cache[key] = board_meshes(board, layers)
    for name, mesh, color, alpha in cache[key]:
        if mesh.n_points:
            pl.add_mesh(mesh, color=color, opacity=alpha, name=name, smooth_shading=False, specular=0.3)
    if parts:
        c = component_meshes(board)
        if c is not None:
            pl.add_mesh(c, color="#2b2d31", name="Parts", specular=0.2)


def add_overlay(pl, m, frame=0, theme="dark", ink="#efefef", top=None):
    """Adds the result to the 3D view and returns step(frame), or None for still maps."""
    norm, movie, cut = norm_of(m), isinstance(m, FieldMovie), isinstance(m, SliceMap)
    clim, scale = (norm.vmin, norm.vmax), (lambda a: a)
    if cut:
        mesh = overlay_mesh(m, frame)
        for i in np.linspace(0, len(m.which) - 1, 14).astype(int):          # faint cuts show the field along the whole trace
            pl.add_mesh(overlay_mesh(m, i), scalars="v", cmap=cmap_of(m.cmap, theme), clim=clim, log_scale=True, name=f"cut{i}",
                        opacity=[0, 0, 0.12, 0.3, 0.5], show_scalar_bar=False, lighting=False)
    else:
        mesh, put = overlay_mesh(m, frame, step=True)
        frames = map_frames(m)
    if movie:                       # the wave runs inside the board; draw it just above so it can be seen
        if top is not None:
            mesh.points[:, 2] = top + 0.3
        scale = lambda a: np.asarray(norm(a), float) * 2 - 1       # signed log scale on the data, so 2D and 3D match
        clim = (-1, 1)
        put(scale(frames[frame]))
    bar = None if movie else {"title": "", "color": ink, "vertical": True, "height": 0.5, "position_x": 0.9,
                              "position_y": 0.25, "title_font_size": 13, "label_font_size": 12, "fmt": "%.3g", "n_labels": 4}
    solid = isinstance(m, (LineMap, PathMap))
    pl.add_mesh(mesh, scalars="v", cmap=cmap_of(m.cmap, theme), clim=clim, name="result", nan_opacity=0,
                opacity=1.0 if solid or cut else 0.88, show_scalar_bar=not movie, scalar_bar_args=bar,
                lighting=False, log_scale=cut or bool(getattr(m, "log", False)))
    if bar:                         # VTK centres a bar's own title over it, which cuts long units off at the edge
        unit = pl.add_text(m.unit, position=(0.985, 0.775), viewport=True, font_size=9, color=ink, name="unit")
        unit.prop.justification_horizontal = "right"
    marks = getattr(m, "marks", [])
    if marks:
        z = float(m.points[..., 2].max()) + 0.8
        pl.add_point_labels(np.array([(x, y, z) for x, y, _ in marks]), [q[2] for q in marks], name="marks", font_size=12,
                            text_color=ink, shape_color="#26282b", shape_opacity=0.7, show_points=False, always_visible=True)
    if frame_count(m) < 2:
        return None
    if cut:
        def move(k):
            new = overlay_mesh(m, k)
            mesh.copy_from(new)
        return move
    return lambda k: put(scale(frames[k]))


def fit_camera(pl, bounds, top=1.6, direction=(0.0, -0.66, 0.75), up=(0, 0, 1)):
    """Looks at the middle of the board from as close as the whole board still fits, whatever the window's shape."""
    x0, y0, x1, y1 = bounds
    c = np.array([(x0 + x1) / 2, (y0 + y1) / 2, top / 2])
    back = np.array(direction, float) / np.linalg.norm(direction)
    right = np.cross(up, back)
    right = right / np.linalg.norm(right) if np.linalg.norm(right) > 1e-6 else np.array([1.0, 0, 0])
    over = np.cross(back, right)
    pts = np.array([(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (min(0, top), max(top, 0) + 0.02 * max(x1 - x0, y1 - y0))]) - c
    w, h = pl.window_size
    ty = np.tan(np.radians(pl.camera.view_angle) / 2) * 0.94
    tx = ty * max(w, 1) / max(h, 1)
    near = pts @ back
    dist = max(np.max(near + abs(pts @ right) / tx), np.max(near + abs(pts @ over) / ty), 1e-3)
    pl.camera_position = [tuple(c + back * dist), tuple(c), tuple(over)]
    pl.renderer.ResetCameraClippingRange()


def camera(pl, bounds):
    fit_camera(pl, bounds)


def cut_centre(m, k):
    """Middle of the field cut at step k. Its height changes when the trace changes layer."""
    return np.array([*m.centre[k], slice_grid(m, k)[0].points[:, 2].mean()])


def cut_camera(pl, m, k, top=1.6):
    """Close to the field cut of a SliceMap, looking at it from ahead and to the side."""
    grid, _ = slice_grid(m, k)
    wide = np.hypot(*(np.ptp(grid.points[:, i]) for i in (0, 1)))
    u = m.across[k]
    ahead = np.array([u[1], -u[0]])
    ahead = ahead * (1 if ahead[1] < 0 or ahead[1] == 0 and ahead[0] > 0 else -1)      # from the front of the board
    c = cut_centre(m, k)
    side = u if u[1] < 0 else -u
    back = np.array([*(ahead * 0.72 + side * 0.45), 0.5]); back /= np.linalg.norm(back)
    pl.camera_position = [tuple(c + back * 3.2 * wide), tuple(c), (0, 0, 1)]
    pl.renderer.ResetCameraClippingRange()


def shift_camera(pl, by):
    pos, focal, up = pl.camera_position
    d = tuple(float(v) for v in by)
    pl.camera_position = [tuple(a + b for a, b in zip(q, d)) for q in (pos, focal)] + [up]
    pl.renderer.ResetCameraClippingRange()


def turn_camera(pl, centre, dx, dy):
    """Rotates the view about a fixed point. dx and dy are in degrees."""
    pos, focal, up = (np.array(q, float) for q in pl.camera_position)
    centre = np.array(centre, float)

    def spin(v, axis, deg):
        a = np.radians(deg)
        return v * np.cos(a) + np.cross(axis, v) * np.sin(a) + axis * (axis @ v) * (1 - np.cos(a))
    view = (focal - pos) / np.linalg.norm(focal - pos)
    right = np.cross(view, up); right /= np.linalg.norm(right)
    vertical = np.array([0, 0, 1.0]) * (1 if up[2] >= 0 else -1)
    for axis, deg in ((vertical, -dx), (right, -dy)):
        pos, focal = centre + spin(pos - centre, axis, deg), centre + spin(focal - centre, axis, deg)
        up, right = spin(up, axis, deg), spin(right, axis, deg)
    pl.camera_position = [tuple(pos), tuple(focal), tuple(up)]
    pl.renderer.ResetCameraClippingRange()


def board_point(pl, px, py, z):
    """Where a click (pixels from the lower left) meets the board surface, in board coordinates."""
    r = pl.renderer
    ends = []
    for depth in (0.0, 1.0):
        r.SetDisplayPoint(px, py, depth); r.DisplayToWorld()
        q = np.array(r.GetWorldPoint())
        ends.append(q[:3] / q[3])
    a, b = ends
    if abs(b[2] - a[2]) < 1e-9:
        return None
    p = a + (b - a) * (z - a[2]) / (b[2] - a[2])
    return float(p[0]), float(p[1])


# ---- export ------------------------------------------------------------

def export_step(board, path):
    """STEP file for FreeCAD, written by KiCad itself."""
    from . import kicadfile
    with kicadfile.board_copy(board.file or board.path, Path(board.path).parent) as (copy, folders):
        out = copy.with_suffix(".step")
        _, log = kicadfile.run_cli("pcb", "export", "step", "--force", "--subst-models", "-o", out, copy, folders=folders)
        if not out.exists():
            raise RuntimeError("KiCad could not write the STEP file:\n" + log[-400:])
        shutil.copy(out, path)
    return Path(path)
