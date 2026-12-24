"""2D cross-section field solver and transmission line maths.

The cross-section is solved with finite volumes on a graded grid. Capacitance
comes from the charge on each conductor, inductance from the same solve with
all dielectrics removed, conductor loss from the surface current density.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

from .board import Board
from .result import Plot, Result, Section, eng

EPS0 = 8.8541878128e-12
MU0 = 4e-7 * np.pi
C0 = 299792458.0
RHO_CU = 1.72e-8
F_REF = 1e9                 # frequency at which stackup er and loss tangent are quoted


@dataclass(frozen=True)
class XSection:
    """Conductors are (x0, x1, z0, z1); traces are separate, grounds share 0 V. Units mm."""
    traces: tuple
    grounds: tuple
    dielectrics: tuple      # (z0, z1, er, tand)
    zmin: float             # floor and ceiling of the domain, both at 0 V
    zmax: float
    xspan: float            # half width


@dataclass
class RLGC:
    """Matrices per metre at 1 GHz reference, with rules to move in frequency."""
    C: np.ndarray
    C0: np.ndarray
    L: np.ndarray
    G_over_w: np.ndarray    # effective loss: G = w * this
    Rdc: np.ndarray
    Rs_factor: np.ndarray   # Rac = Rs(f) * this
    dispersion: tuple | None = None   # (u = w/h, er, h) when a plain microstrip

    def at(self, f):
        """R, L, G, C matrices at the frequencies f, each [nf, n, n]."""
        f = np.atleast_1d(np.asarray(f, float))
        w = 2 * np.pi * np.maximum(f, 1.0)
        rs = np.sqrt(np.pi * np.maximum(f, 1.0) * MU0 * RHO_CU)
        rac = rs[:, None, None] * self.Rs_factor
        r = np.sqrt(np.diag(np.diag(self.Rdc)) ** 2 + rac ** 2) * np.where(rac < 0, -1, 1)
        l = self.L + rac / w[:, None, None]
        # causal wideband Debye (Djordjevic-Sarkar): keeps C and G consistent
        with np.errstate(divide="ignore", invalid="ignore"):
            slope = np.where(self.C != 0, self.G_over_w / self.C, 0.0)
        scale = 1 - slope * (2 / np.pi) * np.log(np.maximum(f, 1e3) / F_REF)[:, None, None]
        c = self.C * scale
        if self.dispersion:
            c = c * _kj_dispersion(f, *self.dispersion, self.C[0, 0] / self.C0[0, 0])[:, None, None]
        g = w[:, None, None] * self.G_over_w
        return r, l, g, c

    @property
    def z0(self):
        return float(np.sqrt(self.L[0, 0] / self.C[0, 0]))

    @property
    def er_eff(self):
        return float(self.C[0, 0] / self.C0[0, 0])


def _kj_dispersion(f, u, er, h, e0):
    """Kirschning and Jansen 1982, returned as the ratio er_eff(f) / er_eff(0)."""
    fn = np.asarray(f) * 1e-9 * h
    p1 = 0.27488 + (0.6315 + 0.525 / (1 + 0.0157 * fn) ** 20) * u - 0.065683 * np.exp(-8.7513 * u)
    p2 = 0.33622 * (1 - np.exp(-0.03442 * er))
    p3 = 0.0363 * np.exp(-4.6 * u) * (1 - np.exp(-(fn / 38.7) ** 4.97))
    p4 = 1 + 2.751 * (1 - np.exp(-(er / 15.916) ** 8))
    p = p1 * p2 * ((0.1844 + p3 * p4) * fn) ** 1.5763
    return (er - (er - e0) / (1 + p)) / e0


def _graded(points, lo, hi, fine, growth=1.22, coarse=None):
    """Grid lines that hit every point, fine near them and growing away from them."""
    pts = sorted({round(p, 7) for p in points if lo <= p <= hi} | {lo, hi})
    keep = set(pts) - {lo, hi} or {lo}
    coarse = coarse or (hi - lo) / 20
    out = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        span = b - a
        left, right = [0.0], [0.0]
        dl = min(fine, span / 3) if a in keep else coarse
        dr = min(fine, span / 3) if b in keep else coarse
        while left[-1] + right[-1] < span:
            if dl <= dr:
                left.append(left[-1] + dl); dl = min(dl * growth, coarse)
            else:
                right.append(right[-1] + dr); dr = min(dr * growth, coarse)
        total = left[-1] + right[-1]
        seg = np.unique(np.round(np.concatenate([np.array(left), total - np.array(right)]), 12))
        out += list(a + seg[1:] * span / total)
    return np.array(out)


def _system(xs: XSection, x, z, er_cells):
    """Finite volume conductance matrix with unit eps0 (values are er)."""
    nx, nz = len(x), len(z)
    dx, dz = np.diff(x), np.diff(z)
    hx = np.zeros((nz, nx - 1)); hz = np.zeros((nz - 1, nx))
    hx[:-1] += er_cells * dz[:, None] / 2; hx[1:] += er_cells * dz[:, None] / 2
    hz[:, :-1] += er_cells * dx / 2; hz[:, 1:] += er_cells * dx / 2
    hx /= dx; hz /= dz[:, None]
    idx = np.arange(nx * nz).reshape(nz, nx)
    i = np.concatenate([idx[:, :-1].ravel(), idx[:-1].ravel()])
    j = np.concatenate([idx[:, 1:].ravel(), idx[1:].ravel()])
    g = np.concatenate([hx.ravel(), hz.ravel()])
    n = nx * nz
    k = sp.coo_matrix((np.concatenate([g, g, -g, -g]),
                       (np.concatenate([i, j, i, j]), np.concatenate([i, j, j, i]))), (n, n))
    return k.tocsr()


@lru_cache(maxsize=4096)
def solve(xs: XSection, keep_field=False):
    traces = xs.traces
    dims = [min(t[1] - t[0], t[3] - t[2]) for t in traces]
    fine = min(min(dims) / 4, 0.02)
    xp = [v for c in (*traces, *xs.grounds) for v in c[:2]]
    zp = [v for c in (*traces, *xs.grounds) for v in c[2:]] + [v for d in xs.dielectrics for v in d[:2]]
    centre = np.mean([(t[0] + t[1]) / 2 for t in traces])
    x = _graded(xp, centre - xs.xspan, centre + xs.xspan, fine)
    z = _graded(zp, xs.zmin, xs.zmax, fine)
    nx, nz = len(x), len(z)
    zc = (z[:-1] + z[1:]) / 2
    er = np.ones((nz - 1, nx - 1)); loss = np.zeros_like(er)
    for z0, z1, e, td in xs.dielectrics:
        rows = (zc > z0) & (zc < z1)
        er[rows], loss[rows] = e, e * td
    owner = np.full((nz, nx), -1)
    owner[0], owner[-1], owner[:, 0], owner[:, -1] = 0, 0, 0, 0
    tol = 1e-7
    for n, (x0, x1, z0, z1) in [*((0, g) for g in xs.grounds), *((i + 1, t) for i, t in enumerate(traces))]:
        sel = np.ix_((z >= z0 - tol) & (z <= z1 + tol), (x >= x0 - tol) & (x <= x1 + tol))
        owner[sel] = n
    flat = owner.ravel()
    free, fixed = np.flatnonzero(flat < 0), np.flatnonzero(flat >= 0)
    m = len(traces)
    unit = np.stack([(flat[fixed] == i + 1).astype(float) for i in range(m)], 1)

    def potentials(eps):
        k = _system(xs, x, z, eps)
        lu = spla.splu(k[free][:, free].tocsc())
        v = np.zeros((nx * nz, m))
        v[fixed] = unit
        v[free] = lu.solve(-(k[free][:, fixed] @ unit))
        return k, v

    k, v = potentials(er)
    cap = EPS0 * (v.T @ (k @ v))
    gw = EPS0 * (v.T @ (_system(xs, x, z, loss) @ v))
    k0, v0 = potentials(np.ones_like(er))
    q0 = k0 @ v0
    cap0 = EPS0 * (v0.T @ q0)
    ind = MU0 * EPS0 * np.linalg.inv(cap0)

    # current density on conductor surfaces is proportional to the air-filled charge density
    w = np.zeros((nz, nx))
    dx, dz = np.diff(x), np.diff(z)
    wx = np.zeros(nx); wx[:-1] += dx / 2; wx[1:] += dx / 2
    wz = np.zeros(nz); wz[:-1] += dz / 2; wz[1:] += dz / 2
    solid = owner >= 0
    pad = np.pad(solid, 1, constant_values=True)
    horiz = solid & ~(pad[2:, 1:-1] & pad[:-2, 1:-1])
    vert = solid & ~(pad[1:-1, 2:] & pad[1:-1, :-2])
    w = (horiz * wx + vert * wz[:, None]).ravel()
    surf = w > 0
    qs = q0[surf] @ np.linalg.inv(v0.T @ q0)       # charge pattern for 1 A in each trace
    rs_factor = (qs / w[surf][:, None]).T @ qs * 1e3
    area = np.array([(t[1] - t[0]) * (t[3] - t[2]) for t in traces]) * 1e-6
    out = RLGC(cap, cap0, ind, gw, np.diag(RHO_CU / area), rs_factor)
    if not keep_field:
        return out
    return out, x, z, v.T.reshape(m, nz, nx)


# ---- cross-sections taken from a board ---------------------------------

def section_at(board: Board, layer, width, below, above, gap=None, neighbours=(), mask=True, partial=()) -> XSection:
    """Cut through a track. neighbours: (centre offset, width). gap: to coplanar ground.
    partial: (layer, x0, x1) of planes that end near the track, nearer than the solid ones."""
    c = board.layer(layer)
    t0, t1 = c.z0, c.z1
    h = min([r[0] for r in (below, above) if r] or [board.thickness])
    traces = [(-width / 2, width / 2, t0, t1)] + [(o - w / 2, o + w / 2, t0, t1) for o, w in neighbours]
    left, right = min(t[0] for t in traces), max(t[1] for t in traces)
    far = max(12 * h, 6 * (right - left), 2.0)
    grounds = []
    if gap is not None:
        grounds = [(left - gap - far, left - gap, t0, t1), (right + gap, right + gap + far, t0, t1)]
    for name, x0, x1 in partial:
        p = board.layer(name)
        grounds.append((max(x0, left - 2 * far), min(x1, right + 2 * far), p.z0, p.z1))
    zmin = t0 - below[0] if below else t0 - far
    zmax = t1 + above[0] if above else t1 + far
    die = [(d.z0, d.z1, d.er, d.tand) for d in board.dielectrics]
    # resin fills the copper layer itself on inner layers, using the softer neighbour
    for i, cu in enumerate(board.copper[1:-1], 1):
        near = [d for d in board.dielectrics if abs(d.z0 - cu.z1) < 1e-6 or abs(d.z1 - cu.z0) < 1e-6]
        if near:
            d = min(near, key=lambda d: d.er)
            die.append((cu.z0, cu.z1, d.er, d.tand))
    if mask:
        for side, base in (("top", board.copper[0].z0), ("bottom", board.copper[-1].z1)):
            tm, er = board.mask[side]
            if tm > 0:
                cu = board.copper[0 if side == "top" else -1]
                z = (base, cu.z1 + tm) if side == "top" else (cu.z0 - tm, base)
                die.append((*z, er, 0.025))
    die = [(max(a, zmin), min(b, zmax), e, t) for a, b, e, t in die if min(b, zmax) - max(a, zmin) > 1e-6]
    r = lambda v: tuple(round(q, 6) for q in v)
    cx = (left + right) / 2
    return XSection(tuple(map(r, traces)), tuple(map(r, grounds)), tuple(map(r, die)),
                    round(zmin, 6), round(zmax, 6), round((right - left) / 2 + far + abs(cx) * 0, 6))


def line_params(board: Board, layer, width, below, above, gap=None, partial=()) -> RLGC:
    width = round(width, 4)
    p = solve(section_at(board, layer, width, below, above, gap, partial=partial))
    plain = bool(below) != bool(above) and gap is None and not partial and board.layer_index[layer] in (0, len(board.copper) - 1)
    if plain:
        h = (below or above)[0]
        c = board.layer(layer)
        touching = [d.er for d in board.dielectrics if abs(d.z1 - c.z0) < 1e-5 or abs(d.z0 - c.z1) < 1e-5]
        if touching:
            p = with_dispersion(p, width, h, touching[0])
    return p


def with_dispersion(p: RLGC, width, h, er) -> RLGC:
    """A plain microstrip slows down a little as the frequency rises."""
    return replace(p, dispersion=(width / h, er, h)) if er > p.er_eff else p


def z_gamma(p: RLGC, f):
    """Characteristic impedance and propagation constant of a single line."""
    r, l, g, c = (m[:, 0, 0] for m in p.at(f))
    jw = 2j * np.pi * np.maximum(np.atleast_1d(f), 1.0)
    zs, yp = r + jw * l, g + jw * c
    return np.sqrt(zs / yp), np.sqrt(zs * yp)


def field_section(board, layer, width, below, above, gap=None, partial=(), neighbours=(), volts=None) -> Section:
    return field_of(section_at(board, layer, width, below, above, gap, neighbours, partial=partial), volts)


def field_of(xs: XSection, volts=None) -> Section:
    _, x, z, v = solve(xs, keep_field=True)
    volts = volts or [1.0] + [0.0] * (len(xs.traces) - 1)
    phi = np.tensordot(volts, v, 1)
    ez, ex = np.gradient(-phi, z * 1e-3, x * 1e-3)
    names = [(*g, 0) for g in xs.grounds] + [(*t, i + 1) for i, t in enumerate(xs.traces)]
    return Section("Electric field around the trace", "V/m for 1 V", x, z, np.hypot(ex, ez), ex, ez,
                   names, [d[:3] for d in xs.dielectrics])


def impedance_report(board: Board, layer, width, fmax=6e9, target=50.0, gap=None, at=None) -> Result:
    """Impedance, loss and field for one trace width on one layer."""
    if at is None:
        i = board.layer_index[layer]
        c = board.copper[i]
        plane = lambda o: board.zone_copper[o.name].area > 0.25 * board.outline.area
        lower = next((o for o in board.copper[i + 1:] if plane(o)), None)
        upper = next((o for o in reversed(board.copper[:i]) if plane(o)), None)
        below = (round(c.z0 - lower.z1, 6), lower.name) if lower else None
        above = (round(upper.z0 - c.z1, 6), upper.name) if upper else None
    else:
        below, above = board.reference(*at, layer)
    if not below and not above and gap is None:
        raise ValueError(f"No reference plane found above or below {layer}. "
                         "Impedance needs a filled copper zone on a neighbouring layer.")
    p = line_params(board, layer, width, below, above, gap)
    f = np.geomspace(1e6, fmax, 200)
    z, g = z_gamma(p, f)
    widths = np.unique(np.round(np.geomspace(max(0.06, min(width / 3, 0.1)), max(width * 3, 0.6), 15), 4))
    zw = np.array([line_params(board, layer, w, below, above, gap).z0 for w in widths])
    best = float(np.interp(target, zw[::-1], widths[::-1])) if zw.min() < target < zw.max() else None
    i1 = np.argmin(abs(f - 1e9))
    refs = " and ".join(r[1] for r in (below, above) if r) or "coplanar ground"
    td = np.sqrt(p.L[0, 0] * p.C[0, 0])
    return Result(
        "Impedance over frequency",
        summary=[("Impedance (lossless)", f"{p.z0:.1f} Ω"), ("Impedance at 1 GHz", f"{abs(z[i1]):.1f} Ω"),
                 ("Reference plane", refs), ("Effective εr", f"{p.er_eff:.2f}"),
                 ("Delay", f"{td * 1e9:.2f} ps/mm"),
                 ("Loss at 1 GHz", f"{g[i1].real * 8.686 / 100:.3f} dB/cm"),
                 (f"Width for {target:g} Ω", f"{best:.3f} mm" if best else "outside the range tried")],
        plots=[Plot("Impedance over frequency", "Frequency (Hz)", "Impedance (Ω)",
                    [("|Z0|", f, abs(z))], logx=True, hlines=[(f"target {target:g} Ω", target)]),
               Plot("Loss over frequency", "Frequency (Hz)", "Loss (dB/cm)",
                    [("total", f, g.real * 8.686 / 100)], logx=True),
               Plot("Impedance against width", "Width (mm)", "Impedance (Ω)", [("Z0", widths, zw)],
                    hlines=[(f"target {target:g} Ω", target)])],
        maps=[field_section(board, layer, width, below, above, gap)],
        data={"z0": p.z0, "er_eff": p.er_eff, "width_for_target": best, "f": f, "z": z})
