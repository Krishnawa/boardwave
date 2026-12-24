"""Builds a BoardWave export in Blender.

    blender --python open_in_blender.py

makes one scene for each look, with keyframes for the field and the camera. The object "BoardWave time" holds
two numbers: "step" is the step of the simulation, "show" fades the result in and out. The last frame leads
back into the first one, so the animation can play as a loop.

After --  it also takes:  --save file.blend   --video Style=file.mp4   --still Style=file.png   --at 0.5   --size 1920x1080
"""
import json
import math
import os
import re
import sys

import bpy
import numpy as np
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
if not os.path.exists(os.path.join(HERE, "scene.json")) and getattr(bpy.context, "space_data", None) and getattr(bpy.context.space_data, "text", None):
    HERE = os.path.dirname(bpy.path.abspath(bpy.context.space_data.text.filepath))      # started from the Text Editor
FPS = 30
UNIT = 0.1                      # one Blender unit is 10 mm
FADE = 24                       # frames in which the result appears, and leaves again before the loop starts over


def say(text):
    print("BOARDWAVE " + text, flush=True)


# ---- small helpers ---------------------------------------------------------

def linear(hexa):
    c = [int(hexa[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c] + [1.0]


def srgb(c):
    return [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in c[:3]] + [1.0]


def curves(owner):
    """Animation curves, in the old and the new (5.0) way Blender stores them."""
    act = owner.animation_data.action
    if hasattr(act, "fcurves"):
        return list(act.fcurves)
    return [c for lay in act.layers for strip in lay.strips for bag in strip.channelbags for c in bag.fcurves]


def interpolate(owner, kind):
    for c in curves(owner):
        for k in c.keyframe_points:
            k.interpolation = kind


def setv(node, names, value):
    """Sets the first input that exists. Names differ between versions."""
    for n in names:
        if n in node.inputs:
            node.inputs[n].default_value = value
            return


def noise(n, scale, detail=2.0, stretch=None):
    """Fine unevenness. The scale counts bumps per Blender unit, which is 10 mm."""
    g, t = n.new("ShaderNodeNewGeometry"), n.new("ShaderNodeTexNoise")
    at = g.outputs["Position"]
    if stretch:
        m = n.new("ShaderNodeVectorMath", operation="MULTIPLY")
        m.inputs[1].default_value = stretch
        n.link(at, m.inputs[0]); at = m.outputs[0]
    n.link(at, t.inputs["Vector"])
    setv(t, ["Scale"], scale); setv(t, ["Detail"], detail)
    return t.outputs[0]


def bump(n, shader, height, strength, distance=0.002):
    b = n.new("ShaderNodeBump")
    setv(b, ["Strength"], strength); setv(b, ["Distance"], distance)
    n.link(height, b.inputs["Height"])
    n.link(b.outputs[0], shader.inputs["Normal"])


class Nodes:
    """Short way to write shader maths."""

    def __init__(self, tree):
        self.t = tree

    def new(self, kind, **kw):
        n = self.t.nodes.new(kind)
        for k, v in kw.items():
            setattr(n, k, v)
        return n

    def link(self, a, b):
        self.t.links.new(a, b)

    def math(self, op, a, b=None, c=None, clamp=False):
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            if v is None:
                continue
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            else:
                self.link(v, n.inputs[i])
        return n.outputs[0]

    def xy(self, x, y):
        n = self.new("ShaderNodeCombineXYZ")
        for i, v in enumerate((x, y)):
            if isinstance(v, (int, float)):
                n.inputs[i].default_value = v
            else:
                self.link(v, n.inputs[i])
        return n.outputs[0]

    def image(self, img, vector):
        n = self.new("ShaderNodeTexImage", image=img, interpolation="Linear", extension="EXTEND")
        self.link(vector, n.inputs[0])
        s = self.new("ShaderNodeSeparateColor")
        self.link(n.outputs[0], s.inputs[0])
        return s.outputs[0]

    def ramp(self, value, stops):
        n = self.new("ShaderNodeValToRGB")
        e = n.color_ramp.elements
        while len(e) > 1:
            e.remove(e[-1])
        e[0].position, e[0].color = stops[0]
        for p, c in stops[1:]:
            e.new(p).color = c
        self.link(value, n.inputs[0])
        return n.outputs[0]


def material(name, blend=False):
    m = bpy.data.materials.new(name)
    if hasattr(m, "use_nodes") and not m.node_tree:
        m.use_nodes = True
    m.node_tree.nodes.clear()
    if blend and hasattr(m, "surface_render_method"):
        m.surface_render_method = "BLENDED"
    if hasattr(m, "use_transparency_overlap"):
        m.use_transparency_overlap = True
    return m, Nodes(m.node_tree)


def output(n, shader):
    o = n.new("ShaderNodeOutputMaterial")
    n.link(shader, o.inputs["Surface"])


def principled(name, colour, metal=0.0, rough=0.4, alpha=1.0, glow=None, strength=0.0, coat=0.0):
    m, n = material(name, alpha < 1)
    b = n.new("ShaderNodeBsdfPrincipled")
    setv(b, ["Base Color"], colour); setv(b, ["Metallic"], metal); setv(b, ["Roughness"], rough); setv(b, ["Alpha"], alpha)
    setv(b, ["Coat Weight", "Clearcoat"], coat)
    if glow:
        setv(b, ["Emission Color", "Emission"], glow); setv(b, ["Emission Strength"], strength)
    output(n, b.outputs[0])
    return m


def surface(name, colour, metal=0.0, rough=0.4, grain=0.0, scale=60.0, dents=0.0, dent_scale=8.0, coat=0.0):
    """A real surface: its roughness varies a little (grain) and it is not perfectly flat (dents)."""
    m, n = material(name)
    b = n.new("ShaderNodeBsdfPrincipled")
    setv(b, ["Base Color"], colour); setv(b, ["Metallic"], metal); setv(b, ["Coat Weight", "Clearcoat"], coat)
    n.link(n.math("MULTIPLY_ADD", noise(n, scale), 2 * grain, rough - grain, clamp=True), b.inputs["Roughness"])
    if dents:
        bump(n, b, noise(n, dent_scale), dents)
    output(n, b.outputs[0])
    return m


def solder_mask(name, colour, thin=1.0):
    """Lacquer: it tints the copper and laminate below it and has a gloss of its own."""
    m, n = material(name, True)
    c = np.array(colour[:3])
    deep = c.max() - c.min() < 0.3 * c.max()        # black and white masks hide what is below, coloured ones do not
    tint = (np.maximum(c, 1e-4) / max(c.max(), 1e-4)) ** 0.6 * 0.6
    clear, b, mix = n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeBsdfPrincipled"), n.new("ShaderNodeMixShader")
    clear.inputs[0].default_value = (*tint, 1)
    setv(b, ["Base Color"], colour); setv(b, ["Coat Weight", "Clearcoat"], 0.35); setv(b, ["Coat Roughness", "Clearcoat Roughness"], 0.16)
    n.link(n.math("MULTIPLY_ADD", noise(n, 40), 0.1, 0.27), b.inputs["Roughness"])
    bump(n, b, noise(n, 9), 0.12)
    mix.inputs[0].default_value = (0.93 if deep else 0.5) * thin
    n.link(clear.outputs[0], mix.inputs[1]); n.link(b.outputs[0], mix.inputs[2])
    output(n, mix.outputs[0])
    return m


def laminate(name, colour, alpha=1.0):
    """FR-4: resin with a faint weave of glass fibre."""
    m, n = material(name, alpha < 1)
    b, g, at, up = n.new("ShaderNodeBsdfPrincipled"), n.new("ShaderNodeNewGeometry"), n.new("ShaderNodeSeparateXYZ"), n.new("ShaderNodeSeparateXYZ")
    n.link(g.outputs["Position"], at.inputs[0])
    wave = lambda v: n.math("SINE", n.math("MULTIPLY", v, 2 * math.pi / 0.06))          # threads 0.6 mm apart
    weave = n.math("MULTIPLY_ADD", n.math("MULTIPLY", wave(at.outputs[0]), wave(at.outputs[1])), 0.5, 0.5)
    n.link(g.outputs["Normal"], up.inputs[0])
    dark = n.math("MULTIPLY_ADD", n.math("GREATER_THAN", n.math("ABSOLUTE", up.outputs[2]), 0.5), 0.35 * alpha - 1.0, 1.0)     # sawn edges are paler than the faces
    n.link(n.ramp(n.math("MULTIPLY", dark, n.math("MULTIPLY_ADD", weave, 0.08, 0.92)), [(0.0, (0, 0, 0, 1)), (1.0, colour)]), b.inputs["Base Color"])
    setv(b, ["Roughness"], 0.6); setv(b, ["Alpha"], alpha)
    output(n, b.outputs[0])
    return m


def emission(name, colour, strength=1.0):
    m, n = material(name)
    e = n.new("ShaderNodeEmission")
    e.inputs[0].default_value = colour; e.inputs[1].default_value = strength
    output(n, e.outputs[0])
    return m


def glow_edge(name, body, rim, strength):
    """Dark part whose edges catch blue light."""
    m, n = material(name)
    b = n.new("ShaderNodeBsdfPrincipled")
    setv(b, ["Base Color"], body); setv(b, ["Roughness"], 0.25); setv(b, ["Metallic"], 0.3)
    w = n.new("ShaderNodeLayerWeight")
    w.inputs[0].default_value = 0.35
    setv(b, ["Emission Color", "Emission"], rim)
    n.link(n.math("MULTIPLY", n.math("POWER", w.outputs["Facing"], 2.0), strength), b.inputs["Emission Strength"])
    output(n, b.outputs[0])
    return m


def picture(name, a):
    h, w = a.shape
    img = bpy.data.images.new(name, w, h, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    px = np.ones((h, w, 4), np.float32)
    px[..., 0] = px[..., 1] = px[..., 2] = a
    img.pixels.foreach_set(px.ravel())
    img.update()
    img.pack()
    return img


def mesh(name, verts, faces, uv=None, smooth=False):
    me = bpy.data.meshes.new(name)
    me.from_pydata(np.asarray(verts, float).tolist(), [], [[int(q) for q in f] for f in faces])
    if uv is not None:
        lay = me.uv_layers.new(name="UVMap")
        idx = np.empty(len(me.loops), np.int32)
        me.loops.foreach_get("vertex_index", idx)
        lay.data.foreach_set("uv", np.asarray(uv, np.float32)[idx].ravel())
    if smooth:
        me.polygons.foreach_set("use_smooth", np.ones(len(me.polygons), bool))
    me.validate(); me.update()
    return me


# ---- one look --------------------------------------------------------------

# Futuristic colours. Blue is always the low end, orange the high end.
COLD = [(0.0, (0.012, 0.014, 0.03, 1)), (0.3, (0.0, 0.035, 0.35, 1)), (0.65, (0.0, 0.14, 1.0, 1)), (1.0, (0.02, 0.5, 1.0, 1))]       # from zero down to the lowest value
HOT = [(0.0, (0.012, 0.014, 0.03, 1)), (0.3, (0.33, 0.012, 0.02, 1)), (0.65, (1.0, 0.05, 0.015, 1)), (1.0, (1.0, 0.33, 0.02, 1))]     # from zero up to the highest value
CLIMB = [(0.0, (0.0, 0.12, 0.85, 1)), (0.25, (0.05, 0.05, 0.8, 1)), (0.5, (0.33, 0.03, 0.5, 1)), (0.75, (1.0, 0.04, 0.09, 1)), (1.0, (1.0, 0.36, 0.02, 1))]      # values without a zero in between


class Look:
    def __init__(self, style, info, data, board_objects):
        self.real = style == "Realistic"
        self.style, self.info, self.data = style, info, data
        self.f = info.get("field")
        self.s = bpy.data.scenes.new(style)
        self.total = int(info["seconds"] * FPS)
        self.s.frame_start, self.s.frame_end = 1, self.total
        self.s.render.fps = FPS
        self.root = self.put(bpy.data.objects.new("Board " + style, None))
        x0, y0, x1, y1 = info["bounds"]
        self.size = max(x1 - x0, y1 - y0) * UNIT
        self.root.scale = (UNIT,) * 3
        self.root.location = (-(x0 + x1) / 2 * UNIT, -(y0 + y1) / 2 * UNIT, 0)
        self.time = self.put(bpy.data.objects.new("BoardWave time", None))
        self.time.hide_render = True
        self.last = max(self.f["frames"] - 1, 1) if self.f else 1
        self.time["step"], self.time["show"] = 0.0, 1.0
        self.travel = bool(self.f) and self.f["kind"] == "slice"
        self.end = self.total - FADE - min(FADE, self.total // 12)       # the last step stays for a moment, then fades
        if self.travel:                             # the cut goes along the trace and comes back
            for fr in self.stops(6):
                self.key(self.time, '["step"]', self.step_at(fr), fr)
        else:
            for fr, v in ((1 + FADE // 2, 0.0), (self.end, float(self.last)), (self.total, float(self.last)), (self.total + 1, 0.0)):
                self.key(self.time, '["step"]', v, fr)
        interpolate(self.time, "LINEAR")
        if not self.travel:
            for fr, v in ((1, 0.0), (1 + FADE, 1.0), (self.total + 1 - FADE, 1.0), (self.total + 1, 0.0)):
                self.key(self.time, '["show"]', v, fr)
        self.board(board_objects)
        self.camera(); self.light()
        if self.f:
            getattr(self, self.f["kind"])()
        self.captions()
        self.render_settings()

    def put(self, o, parent=None):
        self.s.collection.objects.link(o)
        if parent:
            o.parent = parent
        return o

    def key(self, owner, path, value, frame):
        if path.startswith("["):
            owner[path[2:-2]] = value
        else:
            setattr(owner, path, value)
        owner.keyframe_insert(path, frame=frame)

    def stops(self, every):
        """Evenly spread frames from the first one to the one after the last, which looks the same."""
        return np.linspace(1, self.total + 1, max(8, round(self.total / every)) + 1)

    def step_at(self, frame):
        if self.travel:
            return self.last * (1 - math.cos(2 * math.pi * (frame - 1) / self.total)) / 2
        first = 1 + FADE // 2
        return self.last * min(max((frame - first) / (self.end - first), 0.0), 1.0)

    def drive(self, owner, path, expression="step"):
        d = owner.driver_add(path).driver
        for name in ("step", "show"):
            if name in expression:
                v = d.variables.new()
                v.name = name
                v.targets[0].id = self.time
                v.targets[0].data_path = f'["{name}"]'
        d.expression = expression

    def clock(self, n, name="step"):
        v = n.new("ShaderNodeValue", label=name)
        self.drive(v.outputs[0], "default_value", name)
        return v.outputs[0]

    def loop(self, *owners):
        """Repeats the camera move for ever, without a jerk where it starts over."""
        for o in owners:
            interpolate(o, "BEZIER")
            for c in curves(o):
                c.modifiers.new("CYCLES")
                for k in c.keyframe_points:
                    k.handle_left_type = k.handle_right_type = "AUTO"
                c.update()

    # ---- the board ---------------------------------------------------------
    def board(self, objects):
        f, real = self.info["finish"], self.real
        inside = self.f and (self.f["kind"] == "slice" or self.f.get("inside"))
        thin = 0.6 if inside else 1.0
        if real:
            mask, pads = linear(f["mask"]), linear(f["pads"])
            plated = dict(metal=1.0, rough=0.24, grain=0.05) if f["gold"] else dict(metal=1.0, rough=0.2, grain=0.07, dents=0.5, dent_scale=14)
            self.mats = {"PCB": laminate("FR-4", mask if inside else linear("#a8955c"), 0.45 if inside else 1.0),
                         "soldermask": solder_mask("Solder mask", mask, thin),
                         "copper": surface("Copper", linear("#f0b48c"), 0.55, 0.32, 0.08), "via": surface("Via", pads, **plated),
                         "pad": surface("Pad finish", pads, **plated), "silkscreen": surface("Silkscreen", linear(f["silk"]), rough=0.75, grain=0.1),
                         "solder": surface("Solder", linear("#d5d8dc"), 1.0, 0.17, 0.06, dents=0.35, dent_scale=20),
                         "board": principled("Board", mask, rough=0.3, alpha=0.9 * thin, coat=0.35)}
        else:
            dim = (0.03, 0.1, 0.17, 1)                 # greyish, so the blue of a low value stands out
            self.mats = {"PCB": principled("Dark board", (0.002, 0.004, 0.012, 1), rough=0.25, alpha=0.5 if inside else 1.0),
                         "soldermask": principled("Dark mask", (0.001, 0.003, 0.012, 1), rough=0.35, alpha=0.55 * thin),
                         "copper": principled("Glowing copper", (0.0, 0.02, 0.06, 1), 0.5, 0.4, glow=dim, strength=0.55),
                         "via": principled("Glowing via", (0.0, 0.03, 0.08, 1), 0.5, 0.4, glow=(0.07, 0.24, 0.36, 1), strength=0.9),
                         "pad": principled("Glowing pad", (0.0, 0.03, 0.08, 1), 0.5, 0.4, glow=(0.07, 0.24, 0.36, 1), strength=0.8),
                         "silkscreen": principled("Dim silkscreen", (0.01, 0.02, 0.05, 1), glow=(0.05, 0.25, 0.6, 1), strength=0.25)}
            self.mats["board"], self.mats["solder"] = self.mats["PCB"], self.mats["pad"]
            self.edge = glow_edge("Part", (0.004, 0.008, 0.02, 1), (0.05, 0.45, 1.0, 1), 1.6)
        for src, role in objects:
            o = src.copy()                          # the shapes are shared, only the materials differ
            self.put(o, self.root)
            o.matrix_parent_inverse.identity()
            for slot in o.material_slots:
                was = slot.material
                slot.link = "OBJECT"
                if role in self.mats:
                    slot.material = self.mats[role]
                else:
                    slot.material = real_part(was) if real else self.edge

    # ---- the result ----------------------------------------------------------
    def level(self, n, uv, cols, rows, w, h, name="field_atlas"):
        """0..1 value at the present step, blended between the nearest steps of the simulation."""
        img = bpy.data.images.get(name) or picture(name, self.data[name])
        u, v = uv
        u = n.math("MULTIPLY_ADD", u, (w - 1) / w, 0.5 / w)
        v = n.math("MULTIPLY_ADD", v, (h - 1) / h, 0.5 / h)
        if self.f["frames"] < 2:
            return n.image(img, n.xy(u, v))
        t = self.clock(n)
        k = n.math("FLOOR", t)

        def tile(k):
            c = n.math("FLOORED_MODULO", k, cols)
            r = n.math("FLOOR", n.math("DIVIDE", n.math("ADD", k, 0.001), cols))
            return n.image(img, n.xy(n.math("DIVIDE", n.math("ADD", c, u), cols), n.math("DIVIDE", n.math("ADD", r, v), rows)))
        p, top = n.math("SUBTRACT", t, k), self.f["frames"] - 1
        near = lambda j: tile(n.math("MAXIMUM", n.math("MINIMUM", n.math("ADD", k, j), top), 0))
        # a smooth curve through four steps: with a straight blend of two, a slow wave would pulse
        poly = lambda c3, c2, c1, c0: n.math("MULTIPLY_ADD", n.math("MULTIPLY_ADD", n.math("MULTIPLY_ADD", p, c3, c2), p, c1), p, c0)
        total = 0.0
        for j, c in ((-1, (-0.5, 1.0, -0.5, 0.0)), (0, (1.5, -2.5, 0.0, 1.0)), (1, (-1.5, 2.0, 0.5, 0.0)), (2, (0.5, -0.5, 0.0, 0.0))):
            total = n.math("MULTIPLY_ADD", near(j), poly(*c), total)
        return total

    def uv(self, n):
        c, s = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ")
        n.link(c.outputs["UV"], s.inputs[0])
        return s.outputs[0], s.outputs[1]

    def field_shader(self, m, n, level, alpha, solid=False, fade=True):
        if fade and not self.travel:
            show = self.clock(n, "show")
            alpha = show if alpha is None else n.math("MULTIPLY", alpha, show)
        signed = self.f["signed"]
        much = n.math("MULTIPLY", n.math("ABSOLUTE", n.math("SUBTRACT", level, 0.5)), 2.0) if signed else level
        if self.real:
            stops = [(i / 16, srgb(c)) for i, c in enumerate(self.f["ramp"])]
            if signed:
                stops = [(i / 8, srgb(c)) for i, c in enumerate(((.45, .8, 1), (.2, .6, 1), (.08, .45, 1), (.05, .35, .9), (.4, .4, .45), (.95, .25, .08), (1, .3, .08), (1, .45, .15), (1, .8, .45)))]
            colour, power = n.ramp(level, stops), n.math("MULTIPLY_ADD", much, 1.2, 0.9)
        else:
            zero = self.f["zero"]
            if zero is None:
                stops = CLIMB
            else:                                   # both sides are equally bright at their ends, and zero is dark
                stops = [(zero * (1 - p), c) for p, c in COLD[:0:-1]] + [(zero + (1 - zero) * p, c) for p, c in HOT]
                side = n.math("SUBTRACT", level, zero)
                much = n.math("MAXIMUM", n.math("DIVIDE", side, 1 - zero), n.math("DIVIDE", side, -zero), clamp=True)
            colour, power = n.ramp(level, stops), n.math("MULTIPLY_ADD", n.math("POWER", much, 1.5), 0.6 if self.f["kind"] == "poster" else 1.5, 0.9)
        e = n.new("ShaderNodeEmission")
        n.link(colour, e.inputs[0]); n.link(power, e.inputs[1])
        if solid and alpha is None:
            return output(n, e.outputs[0])
        seen = n.math("MULTIPLY", much, 1.7, clamp=True) if signed else n.math("MULTIPLY_ADD", much, 1.3, 0.25, clamp=True)
        if solid:
            seen = alpha
        elif alpha is not None:
            seen = n.math("MULTIPLY", seen, alpha)
        clear, mix = n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
        n.link(seen, mix.inputs[0]); n.link(clear.outputs[0], mix.inputs[1]); n.link(e.outputs[0], mix.inputs[2])
        output(n, mix.outputs[0])

    def grid(self):
        f = self.f
        nx, ny = f["nx"], f["ny"]
        gx, gy = np.meshgrid(np.linspace(*f["x"], nx), np.linspace(*f["y"], ny))
        verts = np.c_[gx.ravel(), gy.ravel(), np.full(gx.size, f["z"])]
        i = (np.arange(ny - 1)[:, None] * nx + np.arange(nx - 1)).ravel()
        uv = np.c_[np.tile(np.linspace(0, 1, nx), ny), np.repeat(np.linspace(0, 1, ny), nx)]
        me = mesh("Field", verts, np.c_[i, i + 1, i + 1 + nx, i + nx], uv, True)
        o = self.put(bpy.data.objects.new("Field", me), self.root)
        m, n = material("Field " + self.style, True)
        u, v = self.uv(n)
        lev = self.level(n, (u, v), f["cols"], f["rows"], nx, ny)
        mask = n.image(bpy.data.images.get("field_mask") or picture("field_mask", self.data["field_mask"]), n.xy(u, v))
        mask = n.math("MULTIPLY", n.math("SUBTRACT", mask, 0.5), 2.0, clamp=True)
        if f["frames"] < 2:                         # a steady result: its peaks light up first, then the rest
            edge = n.math("SUBTRACT", 1.0, n.math("MULTIPLY", self.clock(n), 1.15))
            mask = n.math("MULTIPLY", mask, n.math("MULTIPLY", n.math("SUBTRACT", lev, edge), 8.0, clamp=True))
        self.field_shader(m, n, lev, mask)
        me.materials.append(m)
        if "field_lift" in self.data:
            amp = (0.012 if self.real else 0.035) * self.size / UNIT
            o.shape_key_add(name="Flat", from_mix=False)
            for k, h in enumerate(self.data["field_lift"]):
                key = o.shape_key_add(name=f"Step {k}", from_mix=False)
                co = verts.copy()
                q = h.ravel()
                co[:, 2] += np.maximum((q + 0.35 * abs(q)) * amp * 0.75, -0.2)      # never down into the copper
                key.data.foreach_set("co", co.astype(np.float32).ravel())
                key.slider_min = -1
                d = f"abs(step - {k})"              # the same smooth curve as in the colours
                self.drive(key, "value", f"show * ((1.5 * {d} - 2.5) * {d} * {d} + 1 if {d} < 1 else ((2.5 - 0.5 * {d}) * {d} - 4) * {d} + 2 if {d} < 2 else 0)")
        self.focus([f["x"][0], f["y"][0]], [f["x"][1], f["y"][1]])

    def tubes(self):
        f, d = self.f, self.data
        pts, rad = d["field_points"].astype(float), d["field_radius"].astype(float)
        n_el, sides = len(pts), 10
        a, b = pts[:, 0], pts[:, 1]
        z = (b - a) / np.linalg.norm(b - a, axis=1)[:, None]
        up = np.where(abs(z[:, 2:3]) > 0.9, [[1.0, 0, 0]], [[0, 0, 1.0]])
        side = np.cross(z, up); side /= np.linalg.norm(side, axis=1)[:, None]
        rise = np.cross(side, z)
        if f["flat"]:
            rise = rise * 0.35
        t = np.linspace(0, 2 * math.pi, sides, endpoint=False)
        ring = (side[:, None] * np.cos(t)[None, :, None] + rise[:, None] * np.sin(t)[None, :, None]) * rad[:, None, None]
        over = z * rad[:, None] * 0.3               # neighbours overlap a little so bends have no gap
        verts = np.concatenate([a[:, None] - over[:, None] + ring, b[:, None] + over[:, None] + ring], 1).reshape(-1, 3)
        base = np.arange(n_el)[:, None] * 2 * sides
        s = np.arange(sides); q = (s + 1) % sides
        faces = [tuple(r) for r in np.stack([base + s, base + q, base + q + sides, base + s + sides], -1).reshape(-1, 4)]
        faces += [tuple(r) for r in (base + s[::-1])] + [tuple(r) for r in (base + s + sides)]
        uv = np.c_[np.repeat((np.arange(n_el) + 0.5) / n_el, 2 * sides), np.zeros(2 * sides * n_el)]
        me = mesh("Path", verts, faces, uv)
        self.put(bpy.data.objects.new("Path", me), self.root)
        m, n = material("Path " + self.style, True)
        u, _ = self.uv(n)
        img = bpy.data.images.get("field_values") or picture("field_values", d["field_values"])
        step = self.clock(n)
        alpha = None
        if f["frames"] < 2:                         # a steady result is drawn from one end to the other
            lev = n.image(img, n.xy(u, 0.5))
            alpha = n.math("MULTIPLY", n.math("SUBTRACT", n.math("MULTIPLY", step, 1.02), u), 60.0, clamp=True)
        else:
            lev = n.image(img, n.xy(u, n.math("DIVIDE", n.math("ADD", step, 0.5), f["frames"])))
        self.field_shader(m, n, lev, alpha, solid=True)
        me.materials.append(m)
        ink = emission("Marks " + self.style, (0.9, 0.95, 1, 1), 1.0)
        top = max(float(pts[..., 2].max()), self.info["top"]) + 3
        for x, y, text in f["marks"][:10]:
            o = self.text(text, 0.014 * self.size / UNIT, ink, self.root, (x, y, top), "CENTER")
            c = o.constraints.new("COPY_ROTATION")
            c.target = self.cam
        self.focus(pts[..., :2].reshape(-1, 2).min(0), pts[..., :2].reshape(-1, 2).max(0))

    def slice(self):
        f, d = self.f, self.data
        a0, a1, b0, b1 = f["size"]
        me = mesh("Cut", [(a0, 0, b0), (a1, 0, b0), (a1, 0, b1), (a0, 0, b1)], [(0, 1, 2, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)])
        o = self.put(bpy.data.objects.new("Cut through the field", me), self.root)
        h, w = d["field_atlas"].shape
        m, n = material("Cut " + self.style, True)
        lev = self.level(n, self.uv(n), f["cols"], f["rows"], w // f["cols"], h // f["rows"])
        self.field_shader(m, n, lev, None)
        me.materials.append(m)
        turn = np.unwrap(np.arctan2(d["field_across"][:, 1], d["field_across"][:, 0]))
        steps, c = np.arange(len(turn)), d["field_centre"]
        frames = self.stops(6)
        at = np.array([self.step_at(fr) for fr in frames])
        for fr, x, y, q in zip(frames, np.interp(at, steps, c[:, 0]), np.interp(at, steps, c[:, 1]), np.interp(at, steps, turn)):
            self.key(o, "location", (x, y, 0), fr); self.key(o, "rotation_euler", (0, 0, q), fr)
        interpolate(o, "LINEAR")
        self.ride(c, a1 - a0)

    def ride(self, centre, wide):
        """The camera follows the cut along the trace, looking at it from ahead and to the side."""
        x0, y0, x1, y1 = self.info["bounds"]
        way = centre[-1] - centre[0]
        a = math.atan2(way[1], way[0]) + math.radians(-38)
        d, e = 5.2 * wide * UNIT, math.radians(24)
        for o in (self.cam, self.target):
            o.animation_data_clear()
        z = self.info["top"] * UNIT
        few = np.unique(np.linspace(0, len(centre) - 1, 6).astype(int))        # rounds off the corners of the trace
        for fr in self.stops(20):
            s = self.step_at(fr)
            p = [(np.interp(s, few, centre[few, i]) - mid) * UNIT for i, mid in enumerate(((x0 + x1) / 2, (y0 + y1) / 2))]
            self.key(self.target, "location", (p[0], p[1], z - 0.05 * d), fr)
            self.key(self.cam, "location", (p[0] + d * math.cos(e) * math.cos(a), p[1] + d * math.cos(e) * math.sin(a), z + d * math.sin(e)), fr)
        self.loop(self.cam, self.target)

    def poster(self):
        f = self.f
        x0, y0, x1, y1 = self.info["bounds"]
        w = 0.6 * (x1 - x0)
        h = w / f["aspect"]
        cx, cy, z = (x0 + x1) / 2, (y0 + y1) / 2, self.info["top"] + 0.06 * w
        q = lambda a, b, dy=0.0: (cx + (a - 0.5) * w, cy + dy, z + b * h)
        me = mesh("Cross-section", [q(0, 0), q(1, 0), q(1, 1), q(0, 1)], [(0, 1, 2, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)])
        self.put(bpy.data.objects.new("Cross-section", me), self.root)
        hh, ww = self.data["field_atlas"].shape
        m, n = material("Cross-section " + self.style, True)
        lev = self.level(n, self.uv(n), 1, 1, ww, hh)
        edge = n.math("SUBTRACT", 1.0, n.math("MULTIPLY", self.clock(n), 1.15))
        self.field_shader(m, n, lev, n.math("MULTIPLY", n.math("SUBTRACT", lev, edge), 8.0, clamp=True))
        me.materials.append(m)
        cu = principled("Trace cut", linear("#d08050"), 1.0, 0.3, glow=linear("#d08050"), strength=0.4)
        for a, b, c, e in f["metal"]:
            me = mesh("Trace", [q(a, c, -0.1), q(b, c, -0.1), q(b, e, -0.1), q(a, e, -0.1)], [(0, 1, 2, 3)])
            me.materials.append(cu)
            self.put(bpy.data.objects.new("Trace", me), self.root)

    # ---- camera, light, words -------------------------------------------------
    def camera(self):
        cam = bpy.data.cameras.new("Camera " + self.style)
        cam.lens, cam.clip_start, cam.clip_end = 50, 0.05, 100 * self.size
        self.cam = self.put(bpy.data.objects.new("Camera " + self.style, cam))
        self.target = self.put(bpy.data.objects.new("Camera target", None))
        c = self.cam.constraints.new("TRACK_TO")
        c.target, c.track_axis, c.up_axis = self.target, "TRACK_NEGATIVE_Z", "UP_Y"
        self.s.camera = self.cam
        x0, y0, x1, y1 = self.info["bounds"]
        self.orbit((0, 0), ((x1 - x0) / 2 * UNIT, (y1 - y0) / 2 * UNIT))

    def focus(self, lo, hi):
        """Lets the camera come close to the part of the board where something happens."""
        x0, y0, x1, y1 = self.info["bounds"]
        c = ((lo[0] + hi[0] - x0 - x1) / 2 * UNIT, (lo[1] + hi[1] - y0 - y1) / 2 * UNIT)
        least = 0.2 * max(x1 - x0, y1 - y0)
        half = [max((h - l) / 2 * 1.05, least) * UNIT for l, h in zip(lo, hi)]
        self.orbit(c, half)

    def aim(self, centre, half, az, el, tall):
        """(camera, target) that keep a box of the board in the free middle of the picture, clear of the captions."""
        a, e = math.radians(az), math.radians(el)
        back = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
        right = np.array([-math.sin(a), math.cos(a), 0.0])
        up = np.cross(back, right)
        pts = np.array([(centre[0] + i * half[0], centre[1] + j * half[1], z) for i in (-1, 1) for j in (-1, 1) for z in (0, tall)])
        at, d = np.array([*centre, 0.0]), 6 * max(half)
        tx = 18.0 / self.cam.data.lens
        ty = tx * 9 / 16
        (u0, u1), (v0, v1) = (-0.86, 0.86), (-0.66, 0.68)
        for _ in range(40):
            q = pts - at
            deep = d - q @ back
            u, v = q @ right / deep / tx, q @ up / deep / ty
            at = at + right * ((u.max() + u.min()) / 2 - (u0 + u1) / 2) * d * tx * 0.8 + up * ((v.max() + v.min()) / 2 - (v0 + v1) / 2) * d * ty * 0.8
            d *= max(np.ptp(u) / (u1 - u0), np.ptp(v) / (v1 - v0)) ** 0.8
        return at + back * d, at

    def orbit(self, centre, half):
        x0, y0, x1, y1 = self.info["bounds"]
        whole = ((x1 - x0) / 2 * UNIT, (y1 - y0) / 2 * UNIT)
        full = half[0] > 0.9 * whole[0] and half[1] > 0.9 * whole[1]
        tall = 0.1 * max(whole)
        low = 54 if (self.info.get("field") or {}).get("kind") == "grid" else 38      # maps are seen from higher up, so tall parts hide less
        for o in (self.cam, self.target):
            o.animation_data_clear()
        # start wide, swing round slowly while closing in on the result, and end where it started
        centre, half, whole = (np.array(q, float) for q in (centre, half, whole))
        for fr in self.stops(20):
            p = (1 - math.cos(2 * math.pi * (fr - 1) / self.total)) / 2
            q = min(p * 1.5, 1.0)
            q = q * q * (3 - 2 * q)
            cam, target = self.aim(centre * q, whole + (half - whole) * q, -112 + (34 if full else 40) * p, 42 + (low - 42) * q, tall)
            self.key(self.target, "location", target, fr); self.key(self.cam, "location", cam, fr)
        self.loop(self.cam, self.target)

    def light(self):
        z = self.size
        w = bpy.data.worlds.new("World " + self.style)
        self.s.world = w
        if not w.node_tree:
            w.use_nodes = True
        bg = next((q for q in w.node_tree.nodes if q.type == "BACKGROUND"), None)
        bg.inputs[0].default_value = (0.002, 0.004, 0.012, 1)
        if self.real:                               # a photo studio: dark low down, a bright ceiling that shows up in metal and gloss
            n = Nodes(w.node_tree)
            at, part = n.new("ShaderNodeTexCoord"), n.new("ShaderNodeSeparateXYZ")
            n.link(at.outputs["Generated"], part.inputs[0])
            n.link(n.ramp(n.math("MULTIPLY_ADD", part.outputs[2], 0.5, 0.5), [(0.0, (0.02, 0.021, 0.024, 1)), (0.52, (0.05, 0.053, 0.06, 1)), (0.72, (0.2, 0.21, 0.23, 1)), (1.0, (0.6, 0.62, 0.66, 1))]), bg.inputs[0])
        # key light from the left, a cool one from the right and one behind whose reflection slides over the lacquer
        lamps = [((-1.1, -0.5, 1.5), (1.3, 1.3), 30, (1, 0.95, 0.88)), ((1.4, -0.1, 0.9), (0.7, 1.2), 11, (0.82, 0.91, 1)), ((0.75, 1.35, 1.25), (0.9, 0.5), 11, (1, 1, 1))] if self.real \
            else [((-0.8, 1.2, 1.1), (1.2, 1.2), 9, (0.2, 0.5, 1)), ((1.2, -0.6, 0.8), (0.8, 0.8), 4, (0.4, 0.3, 1))]
        for at, wide, watts, colour in lamps:
            L = bpy.data.lights.new("Softbox" if self.real else "Light", "AREA")
            L.shape = "RECTANGLE"
            L.energy, L.size, L.size_y, L.color = watts * z * z, wide[0] * z, wide[1] * z, colour
            L.specular_factor = 0.7 if self.real else 0.15
            o = self.put(bpy.data.objects.new(L.name, L))
            o.location = [q * z for q in at]
            o.rotation_euler = (-o.location).to_track_quat("-Z", "Y").to_euler()
        r = 14 * z
        floor = mesh("Floor", [(-r, -r, 0), (r, -r, 0), (r, r, 0), (-r, r, 0)], [(0, 1, 2, 3)])
        floor.materials.append(surface("Studio table", (0.05, 0.053, 0.06, 1), rough=0.5, grain=0.02, scale=6) if self.real else principled("Floor", (0.001, 0.002, 0.006, 1), rough=0.22))
        o = self.put(bpy.data.objects.new("Floor", floor))
        o.location.z = -(self.info["top"] * 1.0 + 1.5) * UNIT

    def text(self, body, size, mat, parent, at, align="LEFT"):
        t = bpy.data.curves.new("Text", "FONT")
        t.body, t.size, t.align_x = body, size, align
        t.materials.append(mat)
        o = self.put(bpy.data.objects.new("Text " + body[:20], t), parent)
        o.location = at
        for k in ("visible_shadow", "visible_diffuse", "visible_glossy"):
            if hasattr(o, k):
                setattr(o, k, False)
        return o

    def flat(self, name, verts, faces, mat, uv=None):
        me = mesh(name, verts, faces, uv)
        me.materials.append(mat)
        o = self.put(bpy.data.objects.new(name, me), self.cam)
        for k in ("visible_shadow", "visible_diffuse", "visible_glossy"):
            if hasattr(o, k):
                setattr(o, k, False)
        return o

    def captions(self):
        f, info = self.f, self.info
        ink, soft = emission("Ink", (0.92, 0.95, 1, 1)), emission("Soft ink", (0.42, 0.48, 0.56, 1))
        left, top = -0.335, 0.172
        if not f:
            return
        self.text(info["tool"] or f["title"], 0.0185, ink, self.cam, (left, top - 0.012, -1))
        self.text(f["title"], 0.0115, soft, self.cam, (left, top - 0.031, -1))
        names = f["labels"]
        if f["frames"] > 1 and any(names):
            every = max(1, math.ceil(len(names) / 45))
            fading = self.fading("Step ink " + self.style, (0.92, 0.95, 1, 1))
            shown = np.array([min(int(self.step_at(fr) + 0.001), len(names) - 1) // every for fr in range(1, self.total + 1)])
            for k in np.unique(shown):
                o = self.text(names[k * every], 0.0165, fading, self.cam, (left, top - 0.056, -1))
                on = shown == k
                turns = [0, *(np.flatnonzero(on[1:] != on[:-1]) + 1)]
                for path in ("hide_render", "hide_viewport"):
                    for i in turns:
                        self.key(o, path, not on[i], int(i) + 1)
                interpolate(o, "CONSTANT")
        dur = f.get("duration")
        clock = {"sweep": "Frequency sweep, not real time", "steady": "Steady result, shown building up", "travel": "The cut moves along the trace and back",
                 "time": "Every step comes from the simulation"}[f["clock"]]
        if dur:
            run = (self.end - 1 - FADE // 2) / FPS
            clock = f"{dur * 1e9:.2g} ns of real time, slowed down {run / dur / 1e9:.2g} billion times"
        self.text(clock, 0.0095, soft, self.cam, (left, -0.186, -1))
        self.bar(ink, soft, left)
        if info.get("plot"):
            self.plot(info["plot"], ink, soft)

    def fading(self, name, colour):
        """Ink that comes and goes with the result."""
        m, n = material(name, True)
        e, clear, mix = n.new("ShaderNodeEmission"), n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
        e.inputs[0].default_value = colour
        n.link(self.clock(n, "show"), mix.inputs[0]); n.link(clear.outputs[0], mix.inputs[1]); n.link(e.outputs[0], mix.inputs[2])
        output(n, mix.outputs[0])
        return m

    def bar(self, ink, soft, x):
        """Colour scale."""
        f = self.f
        y, h, w = -0.165, 0.075, 0.007
        m, n = material("Scale " + self.style)
        _, v = self.uv(n)
        self.field_shader(m, n, v, None, solid=True, fade=False)
        self.flat("Scale", [(x, y, -1), (x + w, y, -1), (x + w, y + h, -1), (x, y + h, -1)], [(0, 1, 2, 3)], m, [(0, 0), (1, 0), (1, 1), (0, 1)])
        digits = 3 if f["lo"] <= 0 or f["hi"] / f["lo"] > 1.05 else 6
        name = lambda v: "0" if abs(v) <= 0.005 * abs(f["hi"]) else f"{v:.{digits}g}" if 0.01 <= abs(v) < 1e4 else f"{v:.1e}"
        self.text(f"{name(f['hi'])} {f['unit']}", 0.009, soft, self.cam, (x + 0.011, y + h - 0.007, -1))
        self.text(name(f["lo"]), 0.009, soft, self.cam, (x + 0.011, y, -1))
        half = 0.5 if f["zero"] is None else f["zero"]
        self.text("0" if f["zero"] is not None else name(f["mid"]), 0.009, soft, self.cam, (x + 0.011, y + half * h - 0.0035, -1))

    def plot(self, p, ink, soft):
        """The curve draws itself in step with the picture on the board."""
        w, h, x, y = 0.24, 0.092, 0.092, -0.166
        z = -0.995
        m, n = material("Panel " + self.style, True)
        e, c, mix = n.new("ShaderNodeEmission"), n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
        e.inputs[0].default_value = (0.008, 0.010, 0.014, 1) if self.real else (0.001, 0.004, 0.014, 1)
        mix.inputs[0].default_value = 0.78
        n.link(c.outputs[0], mix.inputs[1]); n.link(e.outputs[0], mix.inputs[2]); output(n, mix.outputs[0])
        self.flat("Panel", [(x - 0.03, y - 0.022, -1.002), (x + w + 0.01, y - 0.022, -1.002), (x + w + 0.01, y + h + 0.022, -1.002), (x - 0.03, y + h + 0.022, -1.002)], [(0, 1, 2, 3)], m)
        grid = emission("Grid", (0.07, 0.085, 0.105, 1))
        line = lambda a, b, t, mat, zz=z - 0.003: self.flat("Line", [(a[0], a[1] - t, zz), (b[0] + t * 0, b[1] - t, zz), (b[0], b[1] + t, zz), (a[0], a[1] + t, zz)], [(0, 1, 2, 3)], mat)
        self.text(p["title"], 0.0098, ink, self.cam, (x - 0.024, y + h + 0.009, z))
        self.text(p["xlabel"], 0.0072, soft, self.cam, (x + w, y - 0.0185, z), "RIGHT")
        self.text(p["ylabel"], 0.0072, soft, self.cam, (x + w, y + h + 0.0105, z), "RIGHT")
        for q, t in p["yticks"]:
            line((x, y + q * h), (x + w, y + q * h), 0.00018, grid)
            self.text(t, 0.0068, soft, self.cam, (x - 0.003, y + q * h - 0.0022, z), "RIGHT")
        for q, t in p["xticks"]:
            self.text(t, 0.0068, soft, self.cam, (x + q * w, y - 0.0085, z), "CENTER")
        for text, q in p["lines"]:
            if 0 <= q <= 1:
                line((x, y + q * h), (x + w, y + q * h), 0.0003, soft)
                self.text(text, 0.0065, soft, self.cam, (x + 0.003, y + q * h + 0.002, z))
        shades = [(0.05, 0.42, 1, 1), (1, 0.28, 0.05, 1), (0.0, 0.75, 0.5, 1), (0.9, 0.55, 0.02, 1)]
        for i, s in enumerate(p["series"]):
            px, py = np.array(s["x"]) * w + x, np.clip(np.array(s["y"]), 0, 1) * h + y
            d = np.gradient(np.c_[px, py], axis=0)
            d /= np.maximum(np.linalg.norm(d, axis=1), 1e-12)[:, None]
            off = np.c_[-d[:, 1], d[:, 0]] * (0.0009 if i == 0 else 0.0006)
            k = len(px)
            zz = z + 0.0003 * (len(p["series"]) - i)
            verts = np.r_[np.c_[px + off[:, 0], py + off[:, 1], np.full(k, zz)], np.c_[px - off[:, 0], py - off[:, 1], np.full(k, zz)]]
            j = np.arange(k - 1)
            red = np.array(s["over"], float) if s["over"] else np.zeros(k)
            m, n = material(f"Curve {i} {self.style}", True)
            u, v = self.uv(n)
            e, clear, mix = n.new("ShaderNodeEmission"), n.new("ShaderNodeBsdfTransparent"), n.new("ShaderNodeMixShader")
            n.link(n.ramp(v, [(0.0, shades[i]), (0.49, shades[i]), (0.51, (1, 0.02, 0.01, 1)), (1.0, (1, 0.02, 0.01, 1))]), e.inputs[0])
            e.inputs[1].default_value = 1.6
            shown = n.math("GREATER_THAN", n.math("ADD", self.clock(n), 0.001), n.math("MULTIPLY", u, self.last))
            n.link(n.math("MULTIPLY", shown, self.clock(n, "show")), mix.inputs[0]); n.link(clear.outputs[0], mix.inputs[1]); n.link(e.outputs[0], mix.inputs[2]); output(n, mix.outputs[0])
            at = np.array(s["at"]) / self.last
            self.flat("Curve " + s["label"], verts, np.c_[j, j + 1, j + 1 + k, j + k], m, np.r_[np.c_[at, red], np.c_[at, red]])
            if len(p["series"]) > 1:
                self.text(s["label"], 0.0068, emission("Label", shades[i]), self.cam, (x + 0.004, y + h - 0.007 - 0.0085 * i, z + 0.001))

    def render_settings(self):
        r = self.s.render
        for name in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            try:
                r.engine = name
                break
            except TypeError:
                pass
        for k, v in (("taa_render_samples", 24), ("use_raytracing", True), ("use_shadows", True)):
            if hasattr(self.s.eevee, k):
                setattr(self.s.eevee, k, v)
        r.resolution_x, r.resolution_y = 1920, 1080
        try:
            self.s.view_settings.view_transform = "Standard"       # keeps the colours equal to the scale beside them
        except TypeError:
            pass
        if not self.real:
            glare(self.s)


def real_part(m):
    """KiCad gives parts flat colours. Grey and gold ones are metal, dark ones are moulded plastic."""
    if m is None:
        return None
    name = "Real " + m.name
    if name in bpy.data.materials:
        return bpy.data.materials[name]
    b = next((n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None) if m.node_tree else None
    c = list(b.inputs["Base Color"].default_value) if b else [0.2, 0.2, 0.2, 1]
    hi, lo = max(c[:3]), min(c[:3])
    grey = hi - lo < 0.08 and 0.3 < hi < 0.88
    gold = c[0] > 0.45 and c[1] > 0.3 and c[2] < 0.45 * c[0] and c[0] > c[1]
    given = float(b.inputs["Metallic"].default_value) if b else 0
    metal = 1.0 if grey or gold or (given > 0.5 and hi > 0.2) else 0.0
    if gold:
        return surface(name, linear("#ecc878"), 1.0, 0.22, 0.05)
    if metal:                                       # tinned legs and end caps
        return surface(name, linear("#cfd2d6"), 1.0, 0.26, 0.07, dents=0.15, dent_scale=20)
    if hi < 0.05:                                   # black epoxy, slightly matt and grainy
        return surface(name, (0.012, 0.012, 0.013, 1), 0.0, 0.5, 0.08, dents=0.35, dent_scale=90)
    return surface(name, c, 0.0, 0.42, 0.08, dents=0.12, dent_scale=60)


def glare(scene):
    """Soft glow around bright things. The compositor changed in 5.0."""
    try:
        if hasattr(scene, "compositing_node_group"):
            tree = bpy.data.node_groups.new("Glow", "CompositorNodeTree")
            tree.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
            scene.compositing_node_group = tree
            out = tree.nodes.new("NodeGroupOutput")
        else:
            scene.use_nodes = True
            tree = scene.node_tree
            tree.nodes.clear()
            out = tree.nodes.new("CompositorNodeComposite")
        src, g = tree.nodes.new("CompositorNodeRLayers"), tree.nodes.new("CompositorNodeGlare")
        src.scene = scene
        if "Type" in g.inputs:
            g.inputs["Type"].default_value = "Bloom"
        else:
            g.glare_type = "BLOOM" if "BLOOM" in g.bl_rna.properties["glare_type"].enum_items else "FOG_GLOW"
        setv(g, ["Threshold"], 1.0); setv(g, ["Strength"], 0.55); setv(g, ["Size"], 0.45)
        tree.links.new(src.outputs["Image"], g.inputs["Image"]); tree.links.new(g.outputs["Image"], out.inputs[0])
    except (AttributeError, KeyError, TypeError, RuntimeError) as e:
        say(f"The glow was left out ({e})")


# ---- building ---------------------------------------------------------------

ROLES = re.compile(r"_(copper|pad|via|silkscreen|soldermask|PCB)(\.\d+)?$")


def sink(o, depth):
    """Moves the origin of a see-through sheet far down, not the sheet. Blender paints see-through things in the order
    of their origins, so the sheet comes first and never covers the field above it."""
    m = o.matrix_world.copy()
    o.data.transform(Matrix.Translation(m.to_3x3().inverted() @ Vector((0, 0, depth))))
    o.matrix_world = Matrix.Translation((0, 0, -depth)) @ m


def load_board(info, data):
    """[(object, role)] outside any scene. Coordinates in mm, as in BoardWave."""
    out = []
    if info["glb"]:
        before = set(bpy.data.objects)
        window = bpy.context.window or (bpy.context.window_manager.windows[0] if bpy.context.window_manager.windows else None)
        kw = {"window": window} if window else {}
        with bpy.context.temp_override(**kw):
            bpy.ops.import_scene.gltf(filepath=os.path.join(HERE, info["glb"]))
        bpy.context.view_layer.update()
        new = [o for o in bpy.data.objects if o not in before]
        for o in new:
            if o.type != "MESH":
                continue
            m = o.matrix_world.copy()
            o.parent = None
            for i in range(3):                      # metres to mm, and from KiCad's height to BoardWave's
                for j in range(4):
                    m[i][j] *= 1000
            m[2][3] += info["glb_z"]
            o.matrix_world = m
            role = ROLES.search(o.data.name) or ROLES.search(o.name)
            role = role[1] if role else "part"
            if role in ("soldermask", "PCB"):
                sink(o, 2000 if role == "PCB" else 1000)
            out.append((o, role))
        rest = [o for o in new if o.type != "MESH"]
        for o in new:
            for c in list(o.users_collection):
                c.objects.unlink(o)
        for o in rest:
            bpy.data.objects.remove(o)
    shades = {}
    for k, q in enumerate(info["meshes"]):
        me = mesh(q["name"], data[f"v{k}"], data[f"f{k}"], smooth=q["role"] == "solder")
        key = (q["color"], q["metal"])
        if key not in shades:
            shades[key] = principled(f"Colour {q['color']}", linear(q["color"]), q["metal"], 0.3 if q["metal"] else 0.45)
        me.materials.append(shades[key])
        o = bpy.data.objects.new(q["name"], me)
        if q["role"] == "board":
            sink(o, 1000)
        out.append((o, q["role"]))
    return out


def build():
    info = json.load(open(os.path.join(HERE, "scene.json"), encoding="utf-8"))
    need = tuple(info["min_blender"])
    if bpy.app.version < need:
        have = ".".join(map(str, bpy.app.version[:2]))
        text = f"This export needs Blender {need[0]}.{need[1]} or newer. You have {have}. Please update Blender from blender.org or your app store."
        say(text)
        if not bpy.app.background:
            bpy.context.window_manager.popup_menu(lambda s, c: s.layout.label(text=text), title="BoardWave", icon="ERROR")
        return None
    z = np.load(os.path.join(HERE, "data.npz"))
    data = {k: z[k] for k in z.files}
    old = list(bpy.data.scenes)
    for o in list(bpy.data.objects):                # the default cube, light and camera
        bpy.data.objects.remove(o)
    say("Building the board")
    objects = load_board(info, data)
    looks = []
    for style in info["styles"]:
        say(f"Building the {style.lower()} scene")
        looks.append(Look(style, info, data, objects))
    for o, _ in objects:
        bpy.data.objects.remove(o)
    for w in bpy.context.window_manager.windows:
        w.scene = looks[0].s
    if bpy.app.background and bpy.context.window:
        bpy.context.window.scene = looks[0].s
    for s in old:
        if len(bpy.data.scenes) > 1:
            bpy.data.scenes.remove(s)
    for look in looks:
        look.s.frame_set(1)
    return looks


def show():
    """Look through the camera with the materials on."""
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == "VIEW_3D":
                a.spaces[0].region_3d.view_perspective = "CAMERA"
                a.spaces[0].shading.type = "RENDERED"
                a.spaces[0].overlay.show_overlays = False


def options():
    args, out = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else [], {"video": [], "still": []}
    for k, v in zip(args[::2], args[1::2]):
        if k in ("--video", "--still"):
            out[k[2:]].append(v.split("=", 1))
        else:
            out[k[2:]] = v
    return out


def render(opt):
    size = [int(v) for v in opt.get("size", "1920x1080").split("x")]
    for kind in ("still", "video"):
        for style, path in opt[kind]:
            s = bpy.data.scenes[style]
            for w in bpy.context.window_manager.windows:
                w.scene = s                         # Blender only moves the time of the scene it shows
            s.render.resolution_x, s.render.resolution_y = size
            s.render.filepath = os.path.abspath(path)
            im = s.render.image_settings
            if kind == "still":
                im.file_format = "PNG"
                s.frame_set(int(1 + float(opt.get("at", 0.5)) * (s.frame_end - 1)))
                bpy.ops.render.render(write_still=True, scene=style)
                continue
            if hasattr(im, "media_type"):
                im.media_type = "VIDEO"
            im.file_format = "FFMPEG"
            s.render.ffmpeg.format, s.render.ffmpeg.codec = "MPEG4", "H264"
            s.render.ffmpeg.constant_rate_factor = "HIGH"
            s.render.use_file_extension = False

            def tick(sc, *_):
                if sc.frame_current % 10 == 0:
                    say(f"{style} video: frame {sc.frame_current} of {sc.frame_end}")
            bpy.app.handlers.render_write.append(tick)
            bpy.ops.render.render(animation=True, scene=style)
            bpy.app.handlers.render_write.remove(tick)


def main():
    opt = options()
    if not build():
        if bpy.app.background:
            sys.exit(3)
        return
    if "save" in opt:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(opt["save"]), compress=True)
        say("Saved " + opt["save"])
    render(opt)
    if not bpy.app.background:
        show()


if bpy.app.background:
    main()
else:
    bpy.app.timers.register(main, first_interval=0.3)           # wait until Blender has its window
