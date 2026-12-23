"""Builds and runs openEMS models. Runs as its own process: python -m boardwave.fdtd <folder>.

A model is a plain JSON file, so a run can be inspected, repeated or moved to a faster machine.
Copper is modelled as thin lossy sheets, vias as vertical wires. Lengths are mm.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, Polygon, box
from shapely.ops import split

from .tline import C0, EPS0


@dataclass
class Model:
    name: str
    fmax: float
    sheets: list            # {"z", "polys": [[(x, y)...]], "thickness"}
    dielectrics: list       # (x0, x1, y0, y1, z0, z1, er, tand)
    vias: list              # (x, y, z0, z1)
    ports: list             # {"start", "stop", "R", "excite", "label"}
    region: list            # x0, x1, y0, y1, z0, z1 of the whole simulated box
    fixed: dict             # {"x": [(position, local cell size)], "y": ..., "z": ...}
    f_show: float
    end_db: float = 40.0
    movie_z: float | None = None
    near_z: float | None = None
    current_z: float | None = None
    far_field: bool = False
    fmin: float = 0.0
    dump_box: list | None = None      # x0, x1, y0, y1
    max_steps: int = 300_000
    max_time: float = 0.0             # seconds of simulated time, 0 for no limit
    pml: bool = True                  # absorbing layer added outside the region
    engine: str = "sse-compressed"
    info: dict = field(default_factory=dict)

    def save(self, folder):
        Path(folder).mkdir(parents=True, exist_ok=True)
        Path(folder, "model.json").write_text(json.dumps(asdict(self)))

    @classmethod
    def load(cls, folder):
        return cls(**json.loads(Path(folder, "model.json").read_text()))


def simple_polys(geom, overlap=2e-3):
    """Polygons without holes. Pieces overlap slightly so no seam is left in the copper."""
    out, todo = [], [geom]
    while todo:
        g = todo.pop()
        if g.is_empty:
            continue
        if g.geom_type != "Polygon":
            todo += [p for p in getattr(g, "geoms", []) if p.area > 1e-6]
            continue
        if not g.interiors:
            out.append([(round(x, 5), round(y, 5)) for x, y in g.simplify(2e-3).exterior.coords[:-1]])
            continue
        c = Polygon(g.interiors[len(g.interiors) // 2]).centroid
        x0, y0, x1, y1 = g.bounds
        out_l = g.intersection(box(x0 - 1, y0 - 1, c.x + overlap, y1 + 1))
        out_r = g.intersection(box(c.x - overlap, y0 - 1, x1 + 1, y1 + 1))
        todo += [out_l, out_r]
    return out


def mesh_axis(fixed, lo, hi, coarse, growth=0.35):
    """Grid lines through the fixed positions. Cell size grows by at most ~35 % per cell."""
    fixed = sorted((p, min(s, coarse)) for p, s in fixed if lo - 1e-9 <= p <= hi + 1e-9)
    fixed = [(lo, coarse)] + fixed + [(hi, coarse)]
    kept = []
    for p, s in fixed:
        if kept and p - kept[-1][0] < 0.7 * min(s, kept[-1][1]):
            if s < kept[-1][1]:
                kept[-1] = (kept[-1][0], s) if kept[-1][0] == lo else (p, s)
            continue
        kept.append((p, s))
    if kept[-1][0] != hi:
        kept[-1] = (hi, kept[-1][1])
    pos, size = np.array([k[0] for k in kept]), np.array([k[1] for k in kept])
    lines = [lo]
    for a, b in zip(pos, pos[1:]):
        s = np.linspace(a, b, 200)
        want = np.minimum((size[None] + growth * abs(s[:, None] - pos[None])).min(1), coarse)
        cum = np.concatenate([[0], np.cumsum((1 / want[1:] + 1 / want[:-1]) / 2 * np.diff(s))])
        n = max(1, math.ceil(cum[-1] - 0.05))
        lines += list(np.interp(np.linspace(0, cum[-1], n + 1)[1:], cum, s))
    return np.array(lines)


def mesh(model: Model):
    er = max([d[6] for d in model.dielectrics] + [1.0])
    coarse = C0 / model.fmax / math.sqrt(er) / 20 * 1e3
    air = C0 / model.fmax / 15 * 1e3
    r = model.region
    out = (mesh_axis(model.fixed["x"], r[0], r[1], coarse), mesh_axis(model.fixed["y"], r[2], r[3], coarse),
           mesh_axis(model.fixed["z"], r[4], r[5], air))
    if model.pml:
        k = np.arange(1, 9)
        out = tuple(np.concatenate([(a[0] - k * (a[1] - a[0]))[::-1], a, a[-1] + k * (a[-1] - a[-2])]) for a in out)
    return out


def estimate(model: Model, speed=150e6):
    """(cells, rough minutes) before a run."""
    x, y, z = mesh(model)
    cells = len(x) * len(y) * len(z)
    d = [np.diff(a).min() * 1e-3 for a in (x, y, z)]
    dt = 1 / (C0 * math.sqrt(sum(1 / q ** 2 for q in d)))
    if model.max_time:
        span = model.max_time * 0.6
    else:
        span = 30 / model.f_show if model.far_field else 10 / model.fmax
    return cells, cells * span / dt / speed / 60


def run(folder):
    from CSXCAD import ContinuousStructure
    from openEMS import openEMS

    m = Model.load(folder)
    folder = Path(folder).resolve()
    sim = folder / "sim"
    fdtd = openEMS(EndCriteria=10 ** (-m.end_db / 10), NrTS=m.max_steps)
    fdtd.SetOverSampling(6)
    fdtd.SetGaussExcite((m.fmax + m.fmin) / 2, (m.fmax - m.fmin) / 2)
    fdtd.SetBoundaryCond(["PML_8" if m.pml else "MUR"] * 6)
    if m.max_time:
        fdtd.SetMaxTime(m.max_time)
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    grid = csx.GetGrid()
    grid.SetDeltaUnit(1e-3)
    lines = mesh(m)
    for ax, l in zip("xyz", lines):
        grid.AddLine(ax, l)
    for i, (x0, x1, y0, y1, z0, z1, er, td) in enumerate(m.dielectrics):
        mat = csx.AddMaterial(f"d{i}", epsilon=er, kappa=2 * np.pi * m.f_show * EPS0 * er * td)
        mat.AddBox([x0, y0, z0], [x1, y1, z1], priority=1)
    for i, s in enumerate(m.sheets):
        cu = csx.AddConductingSheet(f"cu{i}", conductivity=5.8e7, thickness=s["thickness"] * 1e-3)
        for p in s["polys"]:
            cu.AddPolygon(np.array(p).T, "z", s["z"], priority=10)
    pec = csx.AddMetal("via")
    near = lambda l, v: float(l[np.argmin(abs(l - v))])
    for x, y, z0, z1 in m.vias:
        if not (m.region[0] < x < m.region[1] and m.region[2] < y < m.region[3]):
            continue
        x, y = near(lines[0], x), near(lines[1], y)
        pec.AddBox([x, y, z0], [x, y, z1], priority=20)
    ports = []
    for n, p in enumerate(m.ports, 1):
        a = [near(l, v) for l, v in zip(lines, p["start"])]
        b = [near(l, v) for l, v in zip(lines, p["stop"])]
        ports.append(fdtd.AddLumpedPort(n, p["R"], a, b, p.get("dir", "z"), 1.0 if p["excite"] else 0, priority=30))
    r = m.dump_box or m.region[:4]
    if m.movie_z is not None:
        z = near(lines[2], m.movie_z)
        d = csx.AddDump("Et", dump_type=0, file_type=0, dump_mode=1)
        d.AddBox([r[0], r[2], z], [r[1], r[3], z])
    for tag, z, kinds in (("near", m.near_z, "EH"), ("cur", m.current_z, "H")):
        if z is None:
            continue
        z = near(lines[2], z)
        for kind in kinds:
            d = csx.AddDump(f"{tag}{kind}", dump_type=10 if kind == "E" else 11, file_type=1, dump_mode=1,
                            frequency=[m.f_show])
            d.AddBox([r[0], r[2], z], [r[1], r[3], z])
    ff = fdtd.CreateNF2FFBox() if m.far_field else None
    csx.Write2XML(str(folder / "openems_model.xml"))
    print(f"BOARDWAVE cells {np.prod([len(l) for l in lines])}", flush=True)
    fdtd.Run(str(sim), cleanup=True, engine=m.engine)

    f = np.linspace(max(m.fmin, m.fmax / 400), m.fmax, 401)
    out = {"f": f}
    for p in ports:
        p.CalcPort(str(sim), f)
    act = next(i for i, p in enumerate(m.ports) if p["excite"])
    for i, p in enumerate(ports):
        ref = p.uf_ref if i == act else p.uf_tot
        k = math.sqrt(m.ports[act]["R"] / m.ports[i]["R"])
        out[f"s{i + 1}"] = ref / ports[act].uf_inc * k
        out[f"ut{i + 1}"] = p.u_data.ui_val[0]
    out["t"] = ports[act].u_data.ui_time[0]
    out["zin"] = ports[act].uf_tot / ports[act].if_tot
    src = ports[act]
    k = np.argmin(abs(f - m.f_show))
    if ff is not None:
        s11 = abs(src.uf_ref / src.uf_inc)
        lo, hi = m.fmin + 0.1 * (m.fmax - m.fmin), m.fmax - 0.1 * (m.fmax - m.fmin)
        band = (f > lo) & (f < hi)
        fres = float(f[band][np.argmin(s11[band])])
        th, ph = np.arange(-180, 181, 3.0), np.arange(0, 360, 5.0)
        c = [(r[0] + r[1]) / 2, (r[2] + r[3]) / 2, 0]
        res = ff.CalcNF2FF(str(sim), fres, th, ph, center=np.array(c) * 1e-3, outfile="ff.h5")
        kr = np.argmin(abs(f - fres))
        p_acc = float(np.real(0.5 * src.uf_tot[kr] * np.conj(src.if_tot[kr])))
        out.update(ff_theta=th, ff_phi=ph, ff_f=fres, ff_e=res.E_norm[0], ff_dmax=float(np.ravel(res.Dmax)[0]),
                   ff_eff=float(np.ravel(res.Prad)[0]) / p_acc)
    out["u_inc"] = np.interp(m.f_show, f, abs(src.uf_inc))
    np.savez(folder / "result.npz", **out)
    print("BOARDWAVE done", flush=True)


def launch(folder, on_line=None):
    """Run in a child process and stream its output. Returns the exit code."""
    p = subprocess.Popen([sys.executable, "-u", "-m", "boardwave.fdtd", str(folder)], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, cwd=str(Path(__file__).parent.parent))
    tail = []
    for line in p.stdout:
        tail = (tail + [line])[-15:]
        if on_line:
            on_line(line.rstrip())
    if p.wait():
        raise RuntimeError("openEMS stopped with an error:\n" + "".join(tail))


ENERGY = re.compile(r"\(-?\s*([\d.]+)\s*dB\)")


def read_plane(folder, name):
    """Frequency dump on one plane as (x mm, y mm, |field|)."""
    import h5py
    with h5py.File(Path(folder, "sim", f"{name}.h5")) as h:
        x, y = h["Mesh/x"][:], h["Mesh/y"][:]
        g = h["FieldData/FD"]
        v = np.array(g["f0_real"]) + 1j * np.array(g["f0_imag"]) if "f0_real" in g else np.array(g["f0"])
    v = np.squeeze(v)
    ax = [i for i, n in enumerate(v.shape) if n == 3][0]
    v = np.moveaxis(v, ax, 0)
    if v.shape[1:] != (len(y), len(x)):
        v = np.swapaxes(v, 1, 2)
    return x * 1e3, y * 1e3, v


def read_frame(path):
    import pyvista as pv
    g = pv.read(path)
    v = g.point_data[g.point_data.keys()[0]].reshape(len(g.y), len(g.x), 3)
    return np.array(g.x) * 1e3, np.array(g.y) * 1e3, v


def movie_files(folder):
    return sorted(Path(folder, "sim").glob("Et_*.vtr"))


if __name__ == "__main__":
    run(sys.argv[1])
