"""Whole-board signal and power integrity. KiSI does the sums, BoardWave gathers its inputs and draws the answers.

The voltage and current maps are BoardWave's own, because KiSI's command line gives numbers only.
"""
from __future__ import annotations

import fnmatch
import math
import re
from pathlib import Path

import numpy as np

from . import powertree
from .board import Board
from .kisi import ASSUMED, Project
from .netpath import _shortest
from .power import _limit_current_density, dc_solve
from .result import LineMap, MapLayer, PathMap, Plot, Result, eng

BY = "Worked out by KiSI, a separate open-source checker (GPL-3.0)."


# ---- targets --------------------------------------------------------------

ENDS = [("_P", "_N"), ("DP", "DN"), ("DP", "DM"), ("D+", "D-"), ("+", "-"), ("P", "N")]


def find_pairs(board: Board):
    """[(P net, N net)] of the differential pairs, by their names."""
    names, taken, out = {n.upper(): n for n in board.signal_nets()}, set(), []
    for p, n in ENDS:
        for up, net in sorted(names.items()):
            if not up.endswith(p) or net in taken:
                continue
            if p == "P" and not re.search(r"\dP$", up):            # LOOP and LOON are not a pair
                continue
            other = names.get(up[:-len(p)] + n)
            if other and other not in taken:
                taken |= {net, other}
                out.append((net, other))
    return out


def parse_targets(text):
    """'CLK=60, USB_*=90' -> [('CLK', 60.0), ('USB_*', 90.0)]"""
    out = []
    for part in re.split(r"[,;\s]+", text.strip()):
        if not part:
            continue
        k, eq, v = part.rpartition("=")
        try:
            out.append((k, float(v)))
        except ValueError:
            raise ValueError(f"'{part}' should look like NET=OHMS, for example CLK=60") from None
        if not eq or not k or not 10 <= out[-1][1] <= 200:
            raise ValueError(f"'{part}' should look like NET=OHMS, with 10 to 200 Ω")
    return out


def classes_for(board, nets, pairs, target, pair_target, own, set_already=()):
    """KiSI net classes that give every net its target. own wins over the project's own classes (set_already), and those over the two general targets."""
    group, matched = {}, set()
    paired = {n for p in pairs for n in p}
    for net in nets:
        ohm = pair_target if net in paired else target
        for pattern, v in own:
            if fnmatch.fnmatchcase(net, pattern) or fnmatch.fnmatchcase(net.split("/")[-1], pattern):
                ohm = v
                matched.add(pattern)
        if ohm > 0 and (net not in set_already or any(fnmatch.fnmatchcase(net, p) or fnmatch.fnmatchcase(net.split("/")[-1], p) for p, _ in own)):
            group.setdefault((ohm, net in paired), []).append(net)
    lost = [p for p, _ in own if p not in matched]
    if lost:
        raise ValueError(f"No signal net is called {', '.join(lost)}")
    return {f"BoardWave {'pair' if d else 'single'} {ohm:g}": {"nets": sorted(ns), "target_ohm": ohm, "diff": d, "source": ASSUMED}
            for (ohm, d), ns in group.items()}


# ---- impedance along the tracks -------------------------------------------

def _pieces(board, net, start, end):
    """The path as straight pieces: [(layer, width, p, q, length)]."""
    out = []
    for what, rev in _shortest(board, net, start, end):
        if what[0] != "track":
            continue
        _, t, d0, d1 = what
        cuts = [d0, *[d for q in t.points[1:-1] if d0 < (d := t.line.project(_pt(q))) < d1], d1]
        if rev:
            cuts = cuts[::-1]
        ps = [t.line.interpolate(d) for d in cuts]
        out += [(t.layer, t.width, (a.x, a.y), (b.x, b.y), abs(v - u)) for a, b, u, v in zip(ps, ps[1:], cuts, cuts[1:]) if u != v]
    return out


def _pt(q):
    from shapely.geometry import Point
    return Point(q)


def _runs(items, layer, length):
    """Neighbouring items on one layer, grouped."""
    out = []
    for i in items:
        if out and layer(out[-1][-1]) == layer(i):
            out[-1].append(i)
        else:
            out.append([i])
    return [(g, sum(map(length, g))) for g in out]


def place(board, net, answer):
    """KiSI's impedance sections put on the tracks: [(layer, width, p, q, length, ohm)]."""
    pieces = _pieces(board, net, answer["path"]["start"], answer["path"]["end"])
    segs = [s for s in answer["segments"] if s["len_mm"] > 0 and s["z_ohm_per_line"]]
    if not pieces or not segs:
        return []
    a, b = _runs(pieces, lambda p: p[0], lambda p: p[4]), _runs(segs, lambda s: s["layer"], lambda s: s["len_mm"])
    if [g[0][0] for g, _ in a] != [g[0]["layer"] for g, _ in b]:
        a, b = [(pieces, sum(p[4] for p in pieces))], [(segs, sum(s["len_mm"] for s in segs))]
    out = []
    for (ps, lp), (ss, ls) in zip(a, b):                    # KiSI leaves out the ends that lie inside a pad
        ends = np.cumsum([s["len_mm"] for s in ss]) * lp / ls
        at = 0.0
        for layer, width, p, q, n in ps:
            cuts = [at, *[e for e in ends if at + 1e-6 < e < at + n - 1e-6], at + n]
            for u, v in zip(cuts, cuts[1:]):
                k = min(int(np.searchsorted(ends, (u + v) / 2)), len(ss) - 1)
                s = lambda d: tuple(p[i] + (q[i] - p[i]) * (d - at) / n for i in (0, 1))
                out.append((layer, width, s(u), s(v), v - u, ss[k]["z_ohm_per_line"]))
            at += n
    return out


def _judge(placed, target, tol, k=1.0):
    """(share of the length outside the tolerance, the value furthest from the target on at least 1 mm)."""
    total = sum(p[4] for p in placed)
    ohm = {}
    for p in placed:
        ohm[round(p[5] * k, 2)] = ohm.get(round(p[5] * k, 2), 0.0) + p[4]
    off = sum(n for z, n in ohm.items() if abs(z - target) > tol / 100 * target)
    long = [z for z, n in ohm.items() if n >= min(1.0, total / 2)] or list(ohm)
    return off / total, max(long, key=lambda z: abs(z - target))


def _deviation_map(board, rows, tol, title):
    """rows: [(placed, target, factor)]."""
    seg, z, val, wid = [], [], [], []
    for placed, target, k in rows:
        for layer, width, p, q, _, ohm in placed:
            seg.append((p, q)); wid.append(width); val.append((ohm * k / target - 1) * 100)
            z.append(board.layer(layer).z1 if layer == board.copper[0].name else board.layer(layer).z0)
    top = max(3 * tol, 15.0)
    return LineMap(title, "% from target", np.array(seg, float), np.array(z), np.clip(val, -top, top), np.array(wid), cmap="bluered", vmin=-top, vmax=top)


def _measure(board, folder, say, nets, pairs, target, pair_target, own, seconds):
    """Runs KiSI on the given nets. Returns ({net: answer}, share solved by the field solver)."""
    project = Path(board.path)
    already = set()
    if any(project.with_suffix(q).is_file() for q in (".kicad_pro", ".kisi.json")):
        with Project(board, folder, say=say) as k:          # net classes such as 90Z_Diff carry a target already
            for r in k.ask("crosstalk", "--all", "--formula")["rows"]:
                already |= {r["net"], r.get("partner")}
    chosen = classes_for(board, nets, pairs, target, pair_target, own, already)
    if not chosen and not already & set(nets):
        raise ValueError("Give at least one target above 0 Ω")
    with Project(board, folder, chosen, say=say) as k:
        say(f"KISI Solving the cross-sections of the tracks. The first run on a board can take up to {seconds / 60:g} minutes")
        head = k.ask("overview", "--field-time", seconds)    # solves and stores the cross-sections of all nets at once
        skip = {p[1] for p in pairs}
        jobs = [(n, "net", n, "--field-time", 0) for n in nets if n not in skip]
        return k.ask_each(jobs), head


def _targeted(nets):
    return [n for n, a in nets.items() if isinstance(a, dict) and a.get("target") and a.get("path") and a.get("segments")]


def board_impedance(board: Board, folder, target=50.0, pair_target=90.0, own="", tol=10.0, shortest=5.0, seconds=240, say=None, skip=()) -> Result:
    say = say or (lambda line: None)
    pairs = find_pairs(board)
    long = [n for n in board.signal_nets() if n not in skip and board.net_length[n] >= shortest and len(board.pads_of(n)) >= 2]
    if not long:
        raise ValueError(f"No signal net has {shortest:g} mm of track or more")
    pairs = [p for p in pairs if p[0] in long and p[1] in long]
    answers, head = _measure(board, folder, say, long, pairs, target, pair_target, parse_targets(own), seconds)
    table, drawn, failed, coarse = [], [], [], 0
    other = dict(pairs)
    for net in long:
        a = answers.get(net)
        if a is None:
            continue
        if net not in _targeted({net: a}):
            if isinstance(a, Exception) or a.get("target"):
                failed.append(net)
            continue
        diff = bool(a["target"]["diff"] and a.get("differential"))
        want, k = a["target"]["ohm"], 2.0 if diff else 1.0
        try:
            placed = place(board, net, a)
            mate = _mirror(board, net, other.get(net), a) if diff else []
        except ValueError:
            placed = []
        if not placed:
            failed.append(net)
            continue
        off, worst = _judge(placed, want, tol, k)
        coarse += a["field_solver"]["target_length_coverage_pct"] < 1
        drawn.append((placed + mate, want, k))
        length = sum(p[4] for p in placed)
        name = f"{net} + {other[net]}" if diff and net in other else net
        table.append((off, off * length, [name, f"{want:g}", f"{a['impedance']['mean']:.1f}", f"{worst:.1f}", f"{(worst / want - 1) * 100:+.0f} %",
                                          f"{length:.1f}", f"{off * 100:.0f} %", "Check" if off >= 0.05 or abs(a["impedance"]["mean"] - want) > tol / 100 * want else "OK"]))
    if not table:
        raise RuntimeError("None of the nets could be followed from pad to pad along tracks")
    table.sort(key=lambda t: -t[1])
    bad = [t for t in table if t[2][-1] != "OK"]
    total = sum(float(t[2][5]) for t in table)
    res = Result("Whole-board impedance check")
    res.summary = [("Nets checked", f"{len(table)}, {total:.0f} mm of track"), ("Outside the tolerance", f"{len(bad)} nets"),
                   ("Track length outside", f"{sum(t[1] for t in table) / total * 100:.0f} %"),
                   ("Tolerance", f"±{tol:g} %"), ("Differential pairs found", f"{len(pairs)}")]
    res.table = (["Net", "Target (Ω)", "Mean (Ω)", "Worst (Ω)", "Worst off by", "Length (mm)", "Length outside", "Verdict"], [t[2] for t in table])
    res.maps = [_deviation_map(board, drawn, tol, "Distance from the target impedance")]
    every = [(p[5] * k / want - 1, p[4]) for placed, want, k in drawn for p in placed]
    edges = np.arange(-42.5, 45, 5)
    share = np.histogram(np.clip([100 * e for e, _ in every], -42, 42), edges, weights=[n for _, n in every])[0] / sum(n for _, n in every) * 100
    res.plots = [Plot("How far the tracks are from their target", "Distance from the target (%)", "Share of the track length (%)",
                      [("all checked tracks", (edges[1:] + edges[:-1]) / 2, share)])]
    if bad:
        res.warnings.append(f"{len(bad)} nets are more than {tol:g} % off on part of their length, worst first in the table. "
                            "Red tracks are too high: widen them or bring the plane closer. Blue tracks are too low. "
                            "This matters for fast signals. Slow ones, such as buttons and LEDs, can stay as they are.")
    if failed:
        res.warnings.append(f"Left out, because no track joins two of their pads: {', '.join(failed[:10])}{' and more' if len(failed) > 10 else ''}.")
    if head["field_solver"]["target_length_coverage_pct"] < 99:
        res.warnings.append(f"The exact solver covered {head['field_solver']['target_length_coverage_pct']:.0f} % of the length in its time limit. "
                            "The rest uses formulas, which can be 5 to 15 % off. Run it again to go on from where it stopped.")
    res.warnings.append("Branches off the path between a net's two end pads are not coloured. " + BY)
    res.data = {"answers": answers, "rows": [t[2] for t in table], "failed": failed}
    return res


def _mirror(board, net, mate, a):
    """The second line of a pair, coloured with the same impedance at the same share of its length."""
    if not mate:
        return []
    ref = lambda pad: pad.rpartition(".")[0]
    ends = [next((p.name for p in board.pads_of(mate) if p.ref == ref(a["path"][k])), None) for k in ("start", "end")]
    if None in ends or ends[0] == ends[1]:
        return []
    try:
        return place(board, mate, {**a, "path": {"start": ends[0], "end": ends[1]}})
    except ValueError:
        return []


# ---- differential pairs ----------------------------------------------------

def _at(points, ghz):
    """dB at one frequency, from KiSI's list of points."""
    x, y = [p["ghz"] for p in points], [p["db"] for p in points]
    return float(np.interp(ghz, [0, *x], [0, *y]))


def differential(board: Board, folder, net="", target=90.0, tol=10.0, skew=20.0, rate=0.48, seconds=240, say=None) -> Result:
    """net: either net of one pair, or empty for all of them."""
    say = say or (lambda line: None)
    pairs = [p for p in find_pairs(board) if all(len(board.pads_of(n)) >= 2 for n in p)]
    if net:
        pairs = [p for p in pairs if net in p]
        if not pairs:
            raise ValueError(f"{net} has no partner. A pair needs names that end in _P and _N, + and -, or DP and DN")
    if not pairs:
        raise ValueError("No differential pairs found. Their names must end in _P and _N, + and -, or DP and DN")
    answers, _ = _measure(board, folder, say, [n for p in pairs for n in p], pairs, 0, target, [], seconds)
    table, drawn, failed, good = [], [], [], []
    for p, n in pairs:
        a = answers.get(p)
        m = a.get("mixed_mode") if isinstance(a, dict) else None
        try:
            placed = place(board, p, a) if m else []
        except ValueError:
            placed = []
        if not placed:
            failed.append(f"{p} + {n}")
            continue
        want = a["target"]["ohm"]
        off, worst = _judge(placed, want, tol, 2.0)
        late, mm = m["skew_ps"], m["length_mm"][_line(m, p)] - m["length_mm"][_line(m, n)]
        late = late if m["p"] == p else -late
        why = [w for w, yes in (("impedance", off >= 0.05 or abs(a["impedance"]["mean"] - want) > tol / 100 * want), ("skew", abs(late) > skew)) if yes]
        drawn.append((placed + _mirror(board, p, n, a), want, 2.0))
        good.append((p, n, a, m, want, placed))
        table.append((abs(late) / max(skew, 1e-9) + off, [f"{p} + {n}", f"{a['impedance']['mean']:.1f}", f"{worst:.1f}", f"{off * 100:.0f} %",
                      f"{mm:+.2f}", f"{late:+.1f}", f"{m['coupled_share'] * 100:.0f} %", f"{_at(m['sdd21_db'], rate / 2):.2f}", "Check " + " and ".join(why) if why else "OK"]))
    if not table:
        raise RuntimeError(f"KiSI could not follow {', '.join(failed[:5])} as a pair from one part to another")
    order = sorted(range(len(table)), key=lambda i: -table[i][0])
    p, n, a, m, want, placed = good[order[0]]
    res = Result("Differential pairs")
    first = table[order[0]][1]
    res.summary = [("Pairs checked", str(len(table))), ("Need a look", str(sum(t[1][-1] != "OK" for t in table))),
                   ("Shown in the plots", f"{p} + {n}"), ("Impedance", f"{first[1]} Ω mean, target {want:g} Ω"),
                   ("Length difference", f"{abs(float(first[4])):.2f} mm, {p if float(first[4]) > 0 else n} is longer" if abs(float(first[4])) >= 0.005 else "none"),
                   ("Skew", f"{abs(float(first[5])):.1f} ps, limit {skew:g} ps"), (f"Loss at {rate / 2:g} GHz", f"{-float(first[7]):.2f} dB")]
    res.table = (["Pair", "Mean (Ω)", "Worst (Ω)", "Length outside", "Longer by (mm)", "Later by (ps)", "Side by side", f"Loss at {rate / 2:g} GHz (dB)", "Verdict"],
                 [table[i][1] for i in order])
    res.maps = [_deviation_map(board, drawn, tol, "Distance of the pairs from their target")]
    x = np.repeat(np.cumsum([0, *[q[4] for q in placed]]), 2)[1:-1]
    f = [q["ghz"] for q in m["sdd21_db"]]
    res.plots = [Plot(f"Impedance along {p} + {n}", "Distance from the start (mm)", "Differential impedance (Ω)",
                      [("between the two lines", x, np.repeat([q[5] * 2 for q in placed], 2))], hlines=[("target", want)]),
                 Plot("Signal that arrives, and signal turned into noise", "Frequency (GHz)", "dB",
                      [("arrives (Sdd21)", f, [q["db"] for q in m["sdd21_db"]]), ("turned into common noise (Scd21)", [q["ghz"] for q in m["scd21_db"]], [q["db"] for q in m["scd21_db"]])])]
    if m.get("where_p_and_n_differ"):
        w = max(m["where_p_and_n_differ"], key=lambda w: abs(w["p_minus_n_ps"]))
        res.warnings.append(f"Most of the length difference in {p} + {n} is made near ({w['at'][0]:.1f}, {w['at'][1]:.1f}) mm. Even it out close to that place.")
    if failed:
        res.warnings.append(f"Could not be followed as a pair: {', '.join(failed[:8])}{' and more' if len(failed) > 8 else ''}.")
    res.warnings.append("A plus under 'Longer by' means the first net is the longer one. The skew limit is yours to set: take it from the interface's standard. " + BY)
    res.data = {"pairs": {(q[0], q[1]): q[3] for q in good}, "rows": [t[1] for t in table]}
    return res


def _line(m, net):
    return "p" if m["p"] == net else "n"


# ---- power ------------------------------------------------------------------

def _tree(board, inputs, loads):
    t = powertree.build(board, inputs, loads)
    unknown = [e for e in t.elements if e.kind == "input" and not t.volts.get(e.dst)]
    if unknown:
        raise ValueError(f"Type the voltage where power comes in, for example {unknown[0].pad}=5 for {unknown[0].dst}")
    if not t.elements:
        raise ValueError("BoardWave could not tell where power comes in. Type the pad and its voltage, for example J1.1=5")
    if not t.loads and t.notes:
        raise ValueError(t.notes[-1])
    if not t.loads:
        raise ValueError("No chip has a current yet. Type it under Chip currents, for example U2=0.5, or fill in Part data")
    return t


def _ask_power(board, folder, tree, say, *args):
    say("KISI Working out the supplies")
    with Project(board, folder, fields=powertree.fields(board, tree), say=say) as k:
        out = k.ask("power", *args)
    if not out.get("balance"):
        raise RuntimeError("KiSI could not build the power tree. " + " ".join(out.get("warnings", [])[:2]))
    return out


def _tree_notes(tree):
    out = list(tree.notes)
    if tree.missing:
        names = [m[0] if m[0][:2].isupper() else m[0][0].lower() + m[0][1:] for m in tree.missing]
        out.append(f"Not known yet, so left out: {', '.join(names[:8])}{' and more' if len(names) > 8 else ''}. "
                   "Run Missing data to see where each one goes.")
    guessed = [e.ref for e in tree.elements if e.guess]
    if guessed:
        out.append(f"{', '.join(guessed)} uses a guessed output voltage or efficiency. Check it in Part data.")
    return out


KIND = {"input": "Input", "ldo": "Linear regulator", "buck": "Step-down regulator", "boost": "Step-up regulator", "pass": "Passes it on"}


def power_tree(board: Board, folder, inputs="", loads="", say=None) -> Result:
    say = say or (lambda line: None)
    tree = _tree(board, inputs, loads)
    out = _ask_power(board, folder, tree, say)
    bal = out["balance"]
    el = {e["id"]: e for e in bal["elements"]}
    top = board.thickness + 1.2
    rows, pts, watts, marks, seen = [], [], [], [], set()

    def spot(ref, net):
        q = [p for p in board.pads if p.ref == ref and p.net == net] or [p for p in board.pads if p.ref == ref]
        return float(np.mean([p.x for p in q])), float(np.mean([p.y for p in q]))

    def wire(a, b, w):
        pts.append(((*a, top), (*b, top))); watts.append(w)

    def mark(ref, net, text):
        if ref not in seen:
            seen.add(ref); marks.append((*spot(ref, net), text))

    def walk(net, deep):
        v, src = tree.volts[net] or 0, tree.feeding(net)
        a = spot(src.out_ref, net)
        for ref, n, amps in tree.loads:
            if n == net:
                rows.append(["    " * deep + ref, "Chip", net, f"{v:g}", f"{amps:.3g}", f"{v * amps:.3g}", "", ""])
                wire(a, spot(ref, net), v * amps); mark(ref, net, f"{ref} {eng(v * amps, 'W')}")
        for e in tree.elements:
            if e.src == net:
                step(e, deep)
                wire(a, spot(e.in_ref, net), v * el.get(e.ref, {}).get("i_in", 0))

    def step(e, deep):
        q = el.get(e.ref, {})
        v = tree.volts[e.dst] or 0
        full = f"{q['i_out'] / e.imax * 100:.0f} %" if e.imax and q else ""
        rows.append(["    " * deep + e.ref, KIND[e.kind], e.dst, f"{v:g}", f"{q.get('i_out', 0):.3g}", f"{v * q.get('i_out', 0):.3g}",
                     f"{q.get('loss_w', 0):.3g}" if e.kind != "input" else "", full])
        mark(e.ref, e.dst, f"{e.ref} {v:g} V")
        walk(e.dst, deep + 1)

    for e in tree.elements:
        if e.kind == "input":
            step(e, 0)
    over = [e for e in tree.elements if e.imax and el.get(e.ref, {}).get("i_out", 0) > e.imax]
    copper = out["losses"]["copper_rails_w"] + out["losses"]["copper_ground_w"]
    taken = bal["input_w"]
    res = Result("Power tree")
    res.summary = [("Power taken in", eng(taken, "W")), ("Used by the chips", eng(bal["loads_w"], "W")), ("Lost in regulators and parts", eng(bal["losses_w"], "W")),
                   ("Lost in the copper", eng(copper, "W")), ("Efficiency", f"{bal['loads_w'] / taken * 100:.0f} %" if taken else "?"),
                   ("Supplies", str(len(tree.rails())))]
    res.table = (["Part", "What it does", "Supply", "Volts", "Amps", "Watts", "Lost (W)", "Of its limit"], rows)
    if pts:
        watts = np.array(watts, float)
        res.maps = [PathMap("Power from the input to each chip", "W", np.array(pts, float), watts, 0.15 + 0.45 * np.sqrt(watts / max(watts.max(), 1e-12)),
                            vmin=0.0, vmax=float(watts.max()) or 1.0, marks=marks)]
    res.warnings = [f"{e.ref} delivers {el[e.ref]['i_out']:.2g} A, above its limit of {e.imax:g} A." for e in over] + _tree_notes(tree)
    res.warnings.append("The lines show who feeds whom, not where the copper runs. " + BY)
    res.data = {"kisi": out, "tree": tree}
    return res


def _merge(board, solved, pick, cells=90000):
    """Several nets' maps on one grid per layer. Keeps the largest value where a coarse cell covers several fine ones."""
    x0, y0, x1, y1 = board.outline.bounds
    cell = max(math.sqrt((x1 - x0) * (y1 - y0) / cells), 0.05)
    x, y = np.arange(x0 + cell / 2, x1, cell), np.arange(y0 + cell / 2, y1, cell)
    out = {}
    for q in solved:
        for name, v in pick(q).items():
            full = out.setdefault(name, np.full((len(y), len(x)), np.nan))
            iy, ix = np.nonzero(np.isfinite(v))
            ky, kx = ((q["y"][iy] - y0) / cell).astype(int), ((q["x"][ix] - x0) / cell).astype(int)
            ok = (ky >= 0) & (ky < len(y)) & (kx >= 0) & (kx < len(x))
            new = np.full(full.shape, -np.inf)
            np.maximum.at(new, (ky[ok], kx[ok]), v[iy[ok], ix[ok]])
            step = q["x"][1] - q["x"][0] if len(q["x"]) > 1 else cell
            if step > cell:                                 # the net's own cells are larger than the picture's
                jx, jy = np.round((x - q["x"][0]) / step).astype(int), np.round((y - q["y"][0]) / step).astype(int)
                inside = np.ix_((jy >= 0) & (jy < v.shape[0]), (jx >= 0) & (jx < v.shape[1]))
                got = np.full(full.shape, np.nan)
                got[inside] = v[np.ix_(jy[(jy >= 0) & (jy < v.shape[0])], jx[(jx >= 0) & (jx < v.shape[1])])]
                new = np.fmax(new, got)
            full[:] = np.fmax(full, np.where(np.isfinite(new), new, np.nan))
    return x, y, out


def all_rails(board: Board, folder, inputs="", loads="", limit=3.0, temp=25.0, say=None) -> Result:
    say = say or (lambda line: None)
    tree = _tree(board, inputs, loads)
    out = _ask_power(board, folder, tree, say)
    el = {e["id"]: e for e in out["balance"]["elements"]}
    solved, rows, at_pads, skipped, worst = [], [], {}, [], []
    rails = tree.rails()
    for i, net in enumerate(rails):
        say(f"KISI Voltage drop on {net}, {i + 1} of {len(rails)}")
        src = tree.feeding(net)
        draw = [(ref, a) for ref, n, a in tree.loads if n == net]
        draw += [(e.in_ref, el[e.ref]["i_in"]) for e in tree.elements if e.src == net and el.get(e.ref, {}).get("i_in")]
        head = tree.volts[net]
        nominal = tree.volts[tree.path(net)[0].dst]
        if src.kind == "pass":                              # starts from what the supply before it has left at this part
            head = at_pads.get((src.in_ref, src.src), tree.volts[src.src]) - src.r * el.get(src.ref, {}).get("i_out", 0)
        sinks = {}
        for ref, amps in draw:
            names = {p.name for p in board.pads if p.ref == ref and p.net == net}
            for n in names:
                sinks[n] = sinks.get(n, 0.0) + amps / len(names)
        feet = {src.pad} if src.pad else {p.name for p in board.pads if p.ref == src.out_ref and p.net == net}
        sinks = {k: v for k, v in sinks.items() if k not in feet and v > 0}
        if not sinks:
            continue
        try:
            x, y, vm, jm, at, loss = dc_solve(board, net, {p: head for p in feet}, sinks, temp=temp, max_cells=80_000)
        except ValueError as e:
            skipped.append(f"{net} ({e})")
            continue
        solved.append({"net": net, "x": x, "y": y, "v": {k: (nominal - v) * 1e3 for k, v in vm.items()}, "j": jm})
        for ref, _ in draw:
            at_pads[ref, net] = min(v for p, v in at.items() if p.rpartition(".")[0] == ref) if any(p.rpartition(".")[0] == ref for p in at) else head
        for ref, amps in ((r, a) for r, n, a in tree.loads if n == net):
            v = at_pads[ref, net]
            drop = (nominal - v) * 1e3
            share = drop / nominal / 10
            path = " > ".join(dict.fromkeys([e.ref for e in tree.path(net)] + [ref]))
            worst.append((share, ref, net, drop))
            rows.append([ref, net, f"{amps:.3g}", f"{v:.4f}", f"{drop:.1f}", f"{share:.2f}", path, "OK" if share <= limit else "Too low"])
    if not solved:
        raise RuntimeError("No supply could be followed from its source to a chip. " + "; ".join(skipped[:3]))
    rows.sort(key=lambda r: -float(r[5]))
    vias = [(v, r["rail"]) for r in out["rails"] for v in (r.get("vias") or {}).get("highest_current", []) if v.get("capacity_a")]
    hot = [(v, r) for v, r in vias if v["over_capacity"] and not v["plated_hole"]]
    ground = next((r for r in out["rails"] if r.get("ground_return")), None)
    res = Result("Voltage drop on all supplies")
    if worst:
        share, ref, net, drop = max(worst)
        res.summary = [("Largest drop", f"{drop:.1f} mV ({share:.2f} %) at {ref} on {net}"), ("Limit", f"{limit:g} %"),
                       ("Chips below it", str(sum(s > limit for s, *_ in worst)))]
    res.summary += [("Supplies solved", f"{len(solved)} of {len(rails)}")]
    if ground:
        res.summary.append(("Ground rises by up to", f"{ground['max_offset_mv']:.1f} mV"))
    res.summary.append(("Vias above their estimated limit", str(sum((r.get("vias") or {}).get("over_capacity", 0) for r in out["rails"]))))
    res.table = (["Chip", "Supply", "Amps", "Volts at the chip", "Drop (mV)", "Drop (%)", "Path", "Verdict"], rows)
    x, y, drops = _merge(board, solved, lambda q: q["v"])
    top = max(float(np.nanmax(v)) for v in drops.values())
    order = [c.name for c in board.copper if c.name in drops]
    for name in order:
        res.maps.append(MapLayer(f"Voltage drop, {name}", "mV below the source", x, y, drops[name], board.layer(name).z1, "inferno", vmin=0.0, vmax=top or 1.0))
    x, y, amps = _merge(board, solved, lambda q: q["j"])
    for name in order:
        res.maps.append(MapLayer(f"Current density, {name}", "A/mm²", x, y, amps[name], board.layer(name).z1, "inferno", vmin=0.0, vmax=max(_limit_current_density(amps[name]), 1e-3)))
    if vias:
        pts = [((v["at"][0], -v["at"][1], board.layer(v["to"]).z0), (v["at"][0], -v["at"][1], board.layer(v["from"]).z1)) for v, _ in vias]
        full = np.array([v["current_per_capacity"] * 100 for v, _ in vias])
        res.maps.append(PathMap("Busiest vias", "% of the estimated limit", np.array(pts, float), full, np.array([v["drill_mm"] / 2 + 0.15 for v, _ in vias]),
                                vmin=0.0, vmax=max(100.0, float(full.max()))))
    for v, rail in sorted(hot, key=lambda q: -q[0]["current_per_capacity"])[:6]:
        res.warnings.append(f"The via at ({v['at'][0]:.1f}, {v['at'][1]:.1f}) mm on {rail} carries {v['current_a']:.2g} A, about {v['current_per_capacity']:.1f} times "
                            "the estimate for a 10 °C rise. Add vias beside it.")
    if skipped:
        res.warnings.append("Not solved: " + "; ".join(skipped[:5]))
    res.warnings += _tree_notes(tree)
    res.warnings.append("The drop counts from the regulator or input that sets the voltage, through beads, fuses and coils on the way. The rise of the ground comes on top. "
                        "Currents, ground and vias are from KiSI (GPL-3.0). The maps are BoardWave's own.")
    res.data = {"kisi": out, "tree": tree, "at": at_pads, "rails": {q["net"]: float(max(np.nanmax(v) for v in q["v"].values() if np.isfinite(v).any())) for q in solved}}
    return res


def chip_supply(board: Board, folder, chip, net="", inputs="", loads="", ripple=5.0, step=0.5, r_out=0.0, l_out=0.0, say=None) -> Result:
    """The supply impedance one chip sees, and which capacitors help it. r_out in mΩ and l_out in nH: 0 keeps the part data's value or KiSI's default."""
    say = say or (lambda line: None)
    tree = powertree.build(board, inputs, loads)
    c = board.component(chip)
    fed = [n for n in c.nets if n in tree.volts and n not in powertree.grounds(board) and not any(e.ref == chip and e.dst == n for e in tree.elements)]
    if net and net not in c.nets:
        raise ValueError(f"{chip} is not on {net}. Its supplies: {', '.join(fed) or 'none found'}")
    net = net or next((n for r, n, _ in tree.loads if r == chip), fed[0] if fed else "")
    volts = tree.volts.get(net)
    if not net or not volts:
        raise ValueError(f"BoardWave can't tell which supply {chip} uses, or its voltage. Pick the supply, and type where power comes in")
    if step <= 0 or ripple <= 0:
        raise ValueError("Allowed ripple and Current step must be above 0")
    target = volts * ripple / 100 / step
    if not any(r == chip and n == net for r, n, _ in tree.loads):
        tree.loads.append((chip, net, 2 * step))            # KiSI only looks at chips that draw something
    for e in tree.path(net)[:1]:
        e.zout = r_out * 1e-3 if r_out > 0 else e.zout
        e.lout = l_out * 1e-9 if l_out > 0 else e.lout
        maker = e
    fields = powertree.fields(board, tree)
    fields.append({"ref": chip, "name": "PI_TARGET", "value": f'"{net}"={target:.6g} fmax=100M', "source": ASSUMED})
    say(f"KISI Working out the supply impedance at {chip}")
    with Project(board, folder, fields=fields, say=say) as k:
        out = k.ask("power", "--pdn", net)
    per = (out.get("pdn") or {}).get("per_ic") or {}
    ic = next((i for i in per.get("ics", []) if i["ic"] == chip and i["net"] == net), None)
    if ic is None:
        raise RuntimeError(f"KiSI could not follow {net} from {chip}. " + " ".join((out.get("pdn") or {}).get("warnings", [])[:2]))
    scale = {"k": 1e3, "M": 1e6, "G": 1e9}
    curve = {float(f[:-1]) * scale[f[-1]]: z for f, z in ic["z_ohm"].items()}
    curve.update({a["hz"]: a["z_ohm"] for a in ic["anti_resonances"]})
    f = np.array(sorted(curve))
    over = ic["above_target_hz"]
    caps = {q["ref"]: q for q in ic["capacitors_most_effective"]}
    res = Result(f"Supply impedance at {chip}")
    res.summary = [("Chip and supply", f"{chip} on {net}, {volts:g} V"), ("Target impedance", eng(target, "Ω")),
                   ("Above the target", ", ".join(f"{eng(a, 'Hz')} to {eng(b, 'Hz')}" if b > 1.05 * a else f"around {eng(a, 'Hz')}" for a, b in over) or "nowhere up to 100 MHz"),
                   ("Capacitors on this supply", str(per["capacitors"])),
                   ("Most helpful", f"{ic['capacitors_most_effective'][0]['ref']}, {ic['capacitors_most_effective'][0]['l_total_nh']:.2f} nH" if caps else "none")]
    value = {q.ref: q.value for q in board.components}
    res.table = (["Capacitor", "Value", "Distance (mm)", "Inductance to the chip (nH)", "Works best at"],
                 [[r, value.get(r, ""), f"{q['dist_mm']:.1f}", f"{q['l_total_nh']:.2f}", f"{q['srf_mhz']:.3g} MHz"] for r, q in caps.items()])
    res.plots = [Plot(f"Supply impedance at {chip}", "Frequency (Hz)", "|Z| (Ω)", [("at the points KiSI reports", f, np.array([curve[q] for q in f]))],
                      logx=True, logy=True, hlines=[("target", target)])]
    if caps:
        here = [p for p in c.pads if p.net == net]
        x, y = float(np.mean([p.x for p in here])), float(np.mean([p.y for p in here]))
        z = board.thickness + 0.8
        spots = {r: next((p.x, p.y) for p in board.pads if p.ref == r) for r in caps}
        nh = np.array([q["l_total_nh"] for q in caps.values()])
        res.maps = [PathMap("Inductance from each capacitor to the chip", "nH (lower is better)", np.array([((*spots[r], z), (x, y, z)) for r in caps], float), nh,
                            np.full(len(caps), 0.2), cmap="viridis", vmin=0.0, vmax=float(nh.max()), marks=[(x, y, chip)] + [(*spots[r], r) for r in caps])]
    if over:
        useful = [r for r in ic["recommendations"] if r["count"] <= 10 and any(r["hz"][0] <= b and r["hz"][1] >= a for a, b in over)]
        for r in useful[:4]:
            res.warnings.append(f"Between {eng(r['hz'][0], 'Hz')} and {eng(r['hz'][1], 'Hz')}: {r['count']} × {r['value']} in {r['package']} within {r['within_mm']} mm of {chip} would help.")
    for a in ic["anti_resonances"]:
        if a["above_target"]:
            res.warnings.append(f"There is a peak of {eng(a['z_ohm'], 'Ω')} at {eng(a['hz'], 'Hz')}, {a['between']}.")
    rated = [q for q in per.get("warnings", []) if "rated voltage" in q]
    if rated:
        res.warnings.append("Some capacitors have no rated voltage, so the capacitance they lose at this voltage is estimated. Fill in Rated voltage under Part data.")
    if not per.get("regulators"):
        res.warnings.append("No regulator is known on this supply, so the low end of the curve shows the capacitors only.")
    elif tree.path(net) and maker.zout is None and maker.lout is None:
        res.warnings.append("The regulator's own impedance is a typical value (2 mΩ and 20 nH). Take yours from its datasheet.")
    res.warnings.append("Above roughly 100 MHz the chip's own package and die take over. " + BY)
    res.data = {"net": net, "volts": volts, "tree": tree, "capacitors": per["capacitors"], "kisi": ic, "target": target, "f": f, "z": np.array([curve[q] for q in f])}
    return res


# ---- what is missing ---------------------------------------------------------

LEVEL = {"high": 0, "medium": 1, "low": 2}
#        KiSI's gap: (what is missing, where to find it, where it goes)
GAPS = {
    "stackup-missing": ("The board file has no stackup", "Your board maker's stackup sheet", "KiCad: Board Setup > Physical Stackup, or the Stackup button"),
    "stackup-defaults": ("Board material still has KiCad's default values", "Your board maker's stackup sheet", "Stackup button, or KiCad: Board Setup > Physical Stackup"),
    "nets-without-target": ("Fast-looking nets without a wanted impedance", "Interface standard or chip datasheet", "Whole-board impedance: Targets of your own"),
    "classes-without-standard": ("Net classes that don't say which interface they carry", "Interface standard", "Nothing needed for the tools here"),
    "assembly-variant": ("The board has several assembly variants", "Your bill of materials", "KiCad: mark the parts that are not fitted"),
    "assembly-variant-forks": ("Alternative parts are all fitted at once", "Your bill of materials", "KiCad: mark the parts that are not fitted"),
    "channel-part-values": ("Parts in signal lines with a value that can't be read", "Bill of materials", "KiCad: Value field"),
    "regulator-efficiency": ("Efficiency of switching regulators", "Regulator datasheet, efficiency curve", "Part data: Efficiency"),
    "cap-ratings": ("Rated voltage of capacitors. X5R and X7R lose capacitance without it being visible", "Bill of materials", "Part data: Rated voltage"),
    "bead-ratings": ("Impedance of ferrite beads", "Bead datasheet, at 100 MHz", "Part data: Impedance at 100 MHz"),
    "cap-values": ("Capacitors with a value that can't be read", "Bill of materials", "KiCad: Value field, or Part data"),
    "thermal-data": ("Heat data of the hotter parts", "Chip datasheet, Thermal Information", "Part data: Thermal resistance"),
}
OURS = {"Current": "Chip datasheet, supply current", "Voltage": "Schematic, or the supply you connect", "What": "Schematic", "Which": "Regulator datasheet, or the schematic",
        "Where": "Schematic", "How": "Chip datasheet, supply current per pin", "DC": "Part datasheet"}


def _names(gap):
    return list(dict.fromkeys(str(i.get("ref") or i.get("net") or i.get("class") or i.get("between") or i.get("rail") or "") for i in gap["items"] if isinstance(i, dict)))


def missing_data(board: Board, folder, inputs="", loads="", say=None) -> Result:
    say = say or (lambda line: None)
    tree = powertree.build(board, inputs, loads)
    say("KISI Looking for gaps in the board's data")
    with Project(board, folder, fields=powertree.fields(board, tree), say=say) as k:
        gaps = k.ask("gaps")["gaps"]
    rows, where = [], []
    for what, ref, how in tree.missing:
        rows.append((0 if what.startswith(("Voltage", "What", "Which", "Where")) else 1, what, ref, OURS.get(what.split()[0], ""), how))
    for g in gaps:
        if g["id"] in GAPS:                                 # the power gaps are BoardWave's own, above
            text, find, put = GAPS[g["id"]]
            names = _names(g)
            rows.append((LEVEL.get(g["priority"], 1), text, ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else ""), find, put))
    if any("not filled" in n for n in board.notes):
        rows.append((0, "Copper zones are not filled", "", "", "KiCad: press B, then save"))
    rows.sort(key=lambda r: r[0])
    refs = {c.ref: c for c in board.components if c.pads}
    for level, _, names, _, _ in rows:
        for ref in names.split(", "):
            if ref in refs and ref not in [w[0] for w in where]:
                where.append((ref, level))
    count = [sum(r[0] == i for r in rows) for i in range(3)]
    res = Result("Missing data")
    res.summary = [("Needed first", str(count[0])), ("Makes results better", str(count[1])), ("Fine detail", str(count[2])),
                   ("Impedance tools", "ready" if not any("stackup" in r[1].lower() for r in rows) else "ready, with assumed board material"),
                   ("Power tools", "ready" if tree.loads and not any(r[0] == 0 for r in rows) else "need the items at the top of the list")]
    res.table = (["When", "What is missing", "On", "Where to find it", "Where to enter it"],
                 [[("First", "Better", "Detail")[r[0]], *r[1:]] for r in rows] or [["", "Nothing. Everything the tools ask for is there", "", "", ""]])
    if where:
        z = board.thickness
        spots = [(float(np.mean([p.x for p in refs[r].pads])), float(np.mean([p.y for p in refs[r].pads]))) for r, _ in where]
        res.maps = [PathMap("Parts with missing data", "0 = first, 2 = detail", np.array([((*s, z + 0.2), (*s, z + 1.4)) for s in spots]), np.array([float(q) for _, q in where]),
                            np.full(len(where), 0.5), cmap="autumn", vmin=0.0, vmax=2.0, marks=[(*s, r) for s, (r, _) in zip(spots, where)][:30])]
    res.warnings = [*tree.notes, "BoardWave guesses nothing here: tools leave out what they don't know, or say that a value is typical. The gap list is KiSI's (GPL-3.0), with BoardWave's own checks of the supplies."]
    res.data = {"rows": rows, "tree": tree, "gaps": gaps}
    return res
