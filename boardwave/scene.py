"""The 3D board and result overlays as PyVista meshes, plus export to Blender and FreeCAD."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pyvista as pv
import shapely
from shapely.geometry import Point
from shapely.ops import unary_union

from .draw import cmap_of, layer_color, norm_of, _quads
from .result import FieldMovie, LineMap, MapLayer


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


def overlay_mesh(m, frame=0):
    """(mesh, scalars name, colour limits). Update mesh[name] to animate."""
    if isinstance(m, LineMap):
        quads, keep = _quads(m, 0.25)
        n = len(quads)
        z = np.repeat(m.z[keep], 4) + 0.06
        mesh = pv.PolyData(np.c_[quads.reshape(-1, 2), z], np.c_[np.full(n, 4), np.arange(4 * n).reshape(n, 4)].ravel())
        mesh = mesh.extrude((0, 0, 0.08), capping=True)
        vals = m.values if m.values.ndim == 2 else m.values[None]
        mesh.cell_data["v"] = _spread(vals[min(frame, len(vals) - 1)][keep], n, mesh)
        return mesh
    data = m.frames[frame] if isinstance(m, FieldMovie) else m.values
    gx, gy = np.meshgrid(m.x, m.y)
    mesh = pv.StructuredGrid(gx, gy, np.full_like(gx, m.z + 0.03, dtype=float))
    mesh.point_data["v"] = data.ravel(order="F")
    if isinstance(m, MapLayer) and np.isnan(data).any():
        mesh = mesh.threshold(value=-1e30, scalars="v", all_scalars=True) if np.isfinite(data).any() else mesh
    return mesh


def _spread(vals, n, mesh):
    """Values per cell of the extruded quads, matched by position."""
    from scipy.spatial import cKDTree
    src = mesh.points[:4 * n, :2].reshape(n, 4, 2).mean(1)
    return vals[cKDTree(src).query(mesh.cell_centers().points[:, :2])[1]]


def add_scene(pl, board, layers=None, parts=True, antenna=None):
    if antenna is not None:
        x0, y0, x1, y1 = antenna.board
        pl.add_mesh(pv.Box((x0, x1, y0, y1, 0, antenna.h)), color="#1c5b3a", opacity=0.45, name="Board")
        for i, (ps, z, col) in enumerate(((antenna.top, antenna.h, "#c8553d"), (antenna.bottom, -0.035, "#4a7fc1"))):
            for j, p in enumerate(ps):
                pl.add_mesh(slab(p, z, z + 0.035), color=col, name=f"cu{i}{j}")
        return
    for name, mesh, color, alpha in board_meshes(board, layers):
        if mesh.n_points:
            pl.add_mesh(mesh, color=color, opacity=alpha, name=name, smooth_shading=False, specular=0.3)
    if parts:
        c = component_meshes(board)
        if c is not None:
            pl.add_mesh(c, color="#2b2d31", name="Parts", specular=0.2)


def add_overlay(pl, m, frame=0, theme="dark", ink="#efefef", top=None):
    """Adds the result to the 3D view and returns step(frame), or None for still maps."""
    mesh = overlay_mesh(m, frame)
    norm = norm_of(m)
    movie = isinstance(m, FieldMovie)
    if movie and top is not None:   # the wave runs inside the board; draw it just above so it can be seen
        mesh.points[:, 2] = top + 0.3
    vals = m.frames if movie else (m.values if getattr(m, "values").ndim == 2 and isinstance(m, LineMap) else None)
    clim = (norm.vmin, norm.vmax)
    if movie:                       # signed log scale is applied to the data so 2D and 3D match
        scale = lambda a: np.asarray(norm(a), float) * 2 - 1
        mesh.point_data["v"] = scale(m.frames[frame]).ravel(order="F")
        clim = (-1, 1)
    bar = None if movie else {"title": "", "color": ink, "vertical": True, "height": 0.5, "position_x": 0.9,
                              "position_y": 0.25, "title_font_size": 13, "label_font_size": 12, "fmt": "%.3g", "n_labels": 4}
    pl.add_mesh(mesh, scalars="v", cmap=cmap_of(m.cmap, theme), clim=clim, name="result", nan_opacity=0,
                opacity=0.88 if not isinstance(m, LineMap) else 1.0, show_scalar_bar=not movie, scalar_bar_args=bar,
                lighting=False)
    if bar:                         # VTK centres a bar's own title over it, which cuts long units off at the edge
        unit = pl.add_text(m.unit, position=(0.985, 0.775), viewport=True, font_size=9, color=ink, name="unit")
        unit.prop.justification_horizontal = "right"
    if vals is None or getattr(m, "times", None) is None:
        return None
    if movie:
        def step(k):
            mesh.point_data["v"] = scale(m.frames[k]).ravel(order="F")
        return step
    keep = _quads(m, 0.25)[1]
    n = int(keep.sum())

    def step(k):
        mesh.cell_data["v"] = _spread(vals[k][keep], n, mesh)
    return step


def camera(pl, bounds):
    x0, y0, x1, y1 = bounds
    c, s = ((x0 + x1) / 2, (y0 + y1) / 2, 0), max(x1 - x0, (y1 - y0) * 1.3)
    pl.camera_position = [(c[0] + 0.12 * s, c[1] - 0.95 * s, 1.08 * s), c, (0, 0, 1)]


# ---- export ------------------------------------------------------------

BLENDER_SCRIPT = '''"""Opens a BoardWave export in Blender: blender --python open_in_blender.py
Add  -- render.png  at the end to render a still image instead."""
import json, math, os, sys
import bpy

here = os.path.dirname(os.path.abspath(__file__))
bpy.ops.wm.read_factory_settings(use_empty=True)
info = json.load(open(os.path.join(here, "scene.json")))


def ply(path):
    try:
        bpy.ops.wm.ply_import(filepath=path)
    except AttributeError:
        bpy.ops.import_mesh.ply(filepath=path)
    return bpy.context.selected_objects[0]


for part in info["parts"]:
    o = ply(os.path.join(here, part["file"]))
    o.name = part["name"]
    m = bpy.data.materials.new(part["name"])
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    if part.get("field"):
        n = m.node_tree.nodes.new("ShaderNodeVertexColor")
        n.layer_name = o.data.color_attributes[0].name
        m.node_tree.links.new(n.outputs["Color"], b.inputs["Base Color"])
        e = b.inputs.get("Emission Color") or b.inputs.get("Emission")
        m.node_tree.links.new(n.outputs["Color"], e)
        b.inputs["Emission Strength"].default_value = 0.6
    else:
        r, g, bl = (c / 255 for c in part["color"])
        b.inputs["Base Color"].default_value = (r ** 2.2, g ** 2.2, bl ** 2.2, 1)
        b.inputs["Metallic"].default_value = part.get("metal", 0.0)
        b.inputs["Roughness"].default_value = 0.35
        b.inputs["Alpha"].default_value = part.get("alpha", 1.0)
        m.blend_method = "BLEND" if part.get("alpha", 1.0) < 1 else "OPAQUE"
    o.data.materials.clear()
    o.data.materials.append(m)

cx, cy, size = info["center"][0], info["center"][1], info["size"]
bpy.ops.object.camera_add(location=(cx + 0.35 * size, cy - 1.15 * size, 1.0 * size))
cam = bpy.context.object
target = bpy.data.objects.new("Target", None)
target.location = (cx, cy, 0)
bpy.context.scene.collection.objects.link(target)
c = cam.constraints.new("TRACK_TO")
c.target = target
cam.data.clip_end = 100 * size
cam.data.lens = 45
bpy.context.scene.camera = cam
bpy.ops.object.light_add(type="AREA", location=(cx - size, cy - 0.5 * size, 1.6 * size))
key = bpy.context.object
key.data.energy = 70 * size ** 2
key.data.size = size
key.constraints.new("TRACK_TO").target = target
w = bpy.data.worlds.new("World")
bpy.context.scene.world = w
w.use_nodes = True
w.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.055, 0.065, 1)
s = bpy.context.scene
s.render.engine = "CYCLES"
s.cycles.samples = 48
s.cycles.use_denoising = False
s.render.resolution_x, s.render.resolution_y = 1280, 760
if "--" in sys.argv:
    s.render.filepath = os.path.abspath(sys.argv[sys.argv.index("--") + 1])
    bpy.ops.render.render(write_still=True)
    sys.exit()
'''


def export_blender(board, folder, overlay=None, frame=0):
    """PLY parts, a scene description and a script that assembles them in Blender."""
    import json
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    parts = []
    rgb = lambda c: [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    meshes = board_meshes(board)
    comp = component_meshes(board)
    if comp is not None:
        meshes.append(("Parts", comp, "#2b2d31", 1.0))
    for name, mesh, color, alpha in meshes:
        if not mesh.n_points:
            continue
        fn = name.replace(".", "_") + ".ply"
        mesh.extract_surface(algorithm="dataset_surface").triangulate().save(folder / fn)
        parts.append({"name": name, "file": fn, "color": rgb(color), "alpha": alpha if name == "Board" else 1.0,
                      "metal": 0.0 if name in ("Board", "Parts") else 0.8})
    if overlay is not None:
        mesh = overlay_mesh(overlay, frame).extract_surface(algorithm="dataset_surface").triangulate()
        if "v" in mesh.cell_data:
            mesh = mesh.separate_cells().extract_surface(algorithm="dataset_surface").cell_data_to_point_data()
        c = cmap_of(overlay.cmap)(norm_of(overlay)(np.asarray(mesh.point_data["v"], float)))
        mesh.point_data["RGB"] = (np.asarray(c)[:, :3] * 255).astype(np.uint8)
        mesh.save(folder / "field.ply", texture="RGB")
        parts.append({"name": "Field", "file": "field.ply", "field": True})
    x0, y0, x1, y1 = board.outline.bounds
    (folder / "scene.json").write_text(json.dumps({"parts": parts, "center": [(x0 + x1) / 2, (y0 + y1) / 2],
                                                   "size": max(x1 - x0, y1 - y0)}))
    (folder / "open_in_blender.py").write_text(BLENDER_SCRIPT)
    return folder / "open_in_blender.py"


def export_step(board, path):
    """STEP file for FreeCAD, written by KiCad itself."""
    if not shutil.which("kicad-cli"):
        raise RuntimeError("KiCad 7 or newer is needed to write STEP files (kicad-cli was not found)")
    p = subprocess.run(["kicad-cli", "pcb", "export", "step", "--force", "--subst-models", "-o", str(path), board.path],
                       capture_output=True, text=True)
    if not Path(path).exists():
        raise RuntimeError("KiCad could not write the STEP file:\n" + (p.stderr or p.stdout)[-400:])
    return Path(path)
