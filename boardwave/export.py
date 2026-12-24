"""Nets as files for other simulators: Touchstone and SPICE. Pairs come from KiSI, single nets from BoardWave's own line model."""
from __future__ import annotations

import math
import re
from itertools import groupby

import numpy as np

from .board import Board
from .integrity import BY, find_pairs
from .kisi import ASSUMED, Project
from .netpath import net_path
from .result import LineMap, Plot, Result, eng
from .signal import _path_segments
from .tline import z_gamma
from .transient import pair_line, read_touchstone, single_line

LOSS_AT = 1e9           # Hz, where the SPICE line has exactly the loss of the real one


def s_params(abcd, f, z0=50.0):
    """[nf, 2, 2] from ABCD matrices of a passive line."""
    m = abcd(f)
    a, b, c, d = m[:, 0, 0], m[:, 0, 1] / z0, m[:, 1, 0] * z0, m[:, 1, 1]
    q = a + b + c + d
    s21 = 2 / q
    return np.stack([np.stack([(a + b - c - d) / q, s21], -1), np.stack([s21, (-a + b - c + d) / q], -1)], -2)


def touchstone(f, s, z0, notes):
    out = [f"! {n}" for n in notes] + [f"# HZ S RI R {z0:g}"]
    for k, m in zip(f, s):
        out.append(" ".join([f"{k:.6e}", *(f"{v:.8e}" for q in (m[0, 0], m[1, 0], m[0, 1], m[1, 1]) for v in (q.real, q.imag))]))
    return "\n".join(out) + "\n"


def _name(net):
    return re.sub(r"[^A-Za-z0-9]+", "_", net).strip("_") or "net"


def spice_line(path, title):
    """A subcircuit with one lossy line per piece of track and a small ladder per via."""
    name = _name(path.net)
    body, models, node, k = [], {}, "in", 0
    same = lambda s: (s.layer, s.width, *(round(float(v[0, 0]) * 1e13) for v in (s.line.L * 1e-3, s.line.C))) if s.line else id(s)
    groups = groupby(path.sections, key=same)
    pieces = [list(g) for _, g in groups]
    for i, g in enumerate(pieces):
        s, to = g[0], "out" if i == len(pieces) - 1 else f"n{i + 1}"
        if s.line:
            if same(s) not in models:
                z, gamma = (v[0] for v in z_gamma(s.line, LOSS_AT))
                r, l, _, c = (m[0, 0, 0] for m in s.line.at(LOSS_AT))
                models[same(s)] = (f"{name}_line{len(models) + 1}", 2 * abs(z) * gamma.real, l, c, abs(z))
            m = models[same(s)]
            body.append(f"O{i + 1} {node} 0 {to} 0 {m[0]}_{i + 1}")
            body.append(f".model {m[0]}_{i + 1} LTRA(R={m[1]:.6g} L={m[2]:.6g} C={m[3]:.6g} G=0 LEN={sum(q.length for q in g) * 1e-3:.6g})   ; {m[4]:.1f} ohm on {s.layer}")
        else:
            b = s.barrel
            body.append(f"* via at {s.points[0][0]:.2f}, {-s.points[0][1]:.2f} mm")
            for mm, at in ((b.before, node), (b.after, to)) if b else ():
                if mm > 0.02:
                    k += 1
                    body.append(f"TS{k} {at} 0 e{k} 0 Z0={b.zc:.4g} TD={mm * 1e-3 / b.speed:.4g}   ; unused end, {mm:.2f} mm")
                    body.append(f"RS{k} e{k} 0 1e9")
            body += [f"C{i + 1}a {node} 0 {s.C / 2:.6g}", f"L{i + 1} {node} {to} {s.L:.6g}", f"C{i + 1}b {to} 0 {s.C / 2:.6g}"]
        node = to
    return "\n".join([f"* {title}", f"* {path.start} (in) to {path.end} (out), {path.length:.2f} mm, {path.delay * 1e12:.0f} ps",
                      f"* Lines have the right loss at {LOSS_AT / 1e9:g} GHz. The .s2p file beside this one has it at every frequency.",
                      f".subckt {name} in out", *body, f".ends {name}", ""]), name


def bench(name, rise, swing, r_drv, pf, delay):
    full = rise / 0.8                                                       # 0 to 100 % of a straight ramp with this 10 to 90 % time
    stop = max(20 * delay, 10 * rise)
    return "\n".join([f"* A driver, the net {name} and a receiver. Run it with: ngspice {name}-bench.cir   (or open it in LTspice)", f".include {name}.lib",
                      f"Vdrv src 0 PULSE(0 {swing:g} 0.1n {full:.4g} {full:.4g} {stop:.4g} {2 * stop:.4g})", f"Rdrv src a {r_drv:g}", f"X1 a b {name}",
                      f"Crec b 0 {pf:g}p", "Rrec b 0 1meg", f".tran {rise / 50:.3g} {stop:.4g} 0 {rise / 20:.3g}", ".end", ""])


def export(board: Board, folder, nets, start=None, end=None, fmax=10e9, say=None) -> Result:
    """Touchstone and SPICE files of one or more nets. nets: names with commas between them."""
    say = say or (lambda line: None)
    if fmax < 1e8:
        raise ValueError("The highest frequency must be at least 0.1 GHz")
    known = {p.net for p in board.pads if p.net}
    names = [nets] if nets in known else [n.strip() for n in re.split(r"[,;]", nets) if n.strip()]
    if not names:
        raise ValueError("Type at least one net")
    missing = [n for n in names if n not in known]
    if missing:
        raise ValueError(f"There is no net called {', '.join(missing)} on this board")
    pairs = {n: (a, b) for a, b in find_pairs(board) for n in (a, b)}
    res, done, rows, loss, back = Result("Export for other simulators"), set(), [], [], []
    failed = []
    for i, net in enumerate(names):
        if net in done:
            continue
        say(f"KISI Net {i + 1} of {len(names)}")
        tag = _name(net)
        try:
            if net in pairs:
                a, b = pairs[net]
                done |= {a, b}
                files, text = _pair(board, folder, a, b, say)
                f, s, ref = read_touchstone(text)
                use = f <= fmax
                z = pair_line(f, s, ref)(f[use])
                sp = s_params(lambda _: z, f[use], 2 * ref)
                res.files |= {f"{_name(a)}/{k}": v for k, v in files.items()}
                label, what, f = f"{a} + {b}", f"{len(files)} files in {_name(a)}/", f[use]
                about = f"{2 * ref:g} Ω, pair"
            else:
                done.add(net)
                one = len(names) == 1
                path = net_path(board, net, (start or None) if one else None, (end or None) if one else None)
                f = np.linspace(fmax / 1000, fmax, 1000)
                abcd = single_line(path)
                sp = s_params(abcd, f)
                title = f"{net}, written by BoardWave"
                lib, sub = spice_line(path, title)
                res.files |= {f"{tag}.s2p": touchstone(f, sp, 50, [title, f"Port 1 is {path.start}, port 2 is {path.end}"]),
                              f"{tag}.lib": lib, f"{tag}-bench.cir": bench(sub, 0.5e-9, 3.3, 25, 5, path.delay)}
                label, what, about = net, f"{tag}.s2p, {tag}.lib, {tag}-bench.cir", f"50 Ω, {path.start} to {path.end}"
                res.warnings += path.warnings
                seg, zz, w = _path_segments(path)
                res.maps.append(LineMap(f"Impedance of {net}", "Ω", seg, zz, np.array([q.line.z0 if q.line else math.sqrt(q.L / q.C) for q in path.sections]), w))
        except (ValueError, RuntimeError) as e:
            if str(e) == "Stopped" or len(names) == 1:
                raise
            failed.append(f"{net}: {e}")
            continue
        db = lambda v: 20 * np.log10(np.maximum(abs(v), 1e-6))
        loss.append((label, f / 1e9, db(sp[:, 1, 0]))); back.append((label, f / 1e9, db(sp[:, 0, 0])))
        at = min(1e9, fmax)
        rows.append([label, about, f"{float(np.interp(at, f, db(sp[:, 1, 0]))):.2f}", f"{float(np.interp(at, f, db(sp[:, 0, 0]))):.1f}", what])
    if not rows:
        raise ValueError("None of these nets could be exported. " + "; ".join(failed[:3]))
    size = sum(len(v) for v in res.files.values())
    res.summary = [("Nets", str(len(rows))), ("Files", f"{len(res.files)}, {eng(size, 'B')}"), ("To store them", "press Save results")]
    res.table = (["Net", "Ports", "Passes at 1 GHz (dB)", "Comes back at 1 GHz (dB)", "Files"], rows)
    res.plots = [Plot("What passes through (S21)", "Frequency (GHz)", "dB", loss), Plot("What comes back (S11)", "Frequency (GHz)", "dB", back)]
    res.warnings += failed
    if any(n in pairs for n in done):
        res.warnings.append("Pairs come with test circuits for ngspice, Xyce and LTspice, a KiCad schematic and a README. " + BY)
    if not all(n in pairs for n in done):
        res.warnings.append("The test circuit of a single net uses a 25 Ω driver at 3.3 V with a 0.5 ns edge and a 5 pF receiver. Change these values in the -bench.cir file. "
                            "It covers the way between two pads and leaves out branches of the net.")
    res.data = {"files": res.files}
    return res


def _pair(board, folder, net, mate, say):
    with Project(board, folder, say=say) as k:
        have = any(net in (r["net"], r.get("partner")) for r in k.ask("crosstalk", "--all", "--formula", "--variant", "default")["rows"])
    classes = {} if have else {"BoardWave pair": {"nets": [net, mate], "target_ohm": 100, "diff": True, "source": ASSUMED}}
    with Project(board, folder, classes, say=say) as k:
        to = k.folder / "out"
        try:
            k.ask("export", "--lane", net, "--variant", "default", "--out", to)
        except RuntimeError as e:
            if "lane" not in str(e):
                raise
            k.ask("export", "--lane", mate, "--variant", "default", "--out", to)
        files = {p.name: p.read_text() for p in sorted(to.iterdir())}
    text = next((v for n, v in files.items() if n.endswith(".s4p")), None)
    if not text:
        raise RuntimeError(f"KiSI could not follow {net} and {mate} as a pair from one part to another")
    return files, text
