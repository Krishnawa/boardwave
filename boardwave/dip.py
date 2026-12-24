"""How far a supply falls when a chip suddenly draws current. The capacitors, their paths to the chip and the regulator
are one linear circuit, solved exactly from step to step. The same circuit is written out for SPICE."""
from __future__ import annotations

import math

import numpy as np

from .board import Board
from .integrity import BY, chip_supply
from .parts import detect, number, parse_quantity
from .power import dc_solve, find_capacitors
from .powertree import grounds
from .result import PathMap, Plot, Result, eng


def solve(branches, amps, rise, die=0.0, until=None, points=700):
    """branches: [(name, R, L, C or None, start)] from the chip's supply pin to ground. A branch without C is the regulator.

    All voltages count from the resting supply. Returns (t, chip voltage, {name: current into the chip}).
    """
    from scipy.linalg import expm
    r = np.array([b[1] for b in branches], float)
    ind = np.array([max(b[2], 1e-12) for b in branches], float)
    caps = [k for k, b in enumerate(branches) if b[3]]
    c = np.array([branches[k][3] for k in caps], float)
    n, m = len(branches), len(caps)
    size = n + m + (1 if die else 0)
    a, b0, b1 = np.zeros((size, size)), np.zeros(size), np.zeros(size)      # x' = a x + b0 I(t) + b1 I'(t)
    vc = np.zeros((n, size))                                                # capacitor voltage behind each branch
    for j, k in enumerate(caps):
        vc[k, n + j] = 1.0
        a[n + j, k] = -1.0 / c[j]                                           # the current into the chip empties it
    current = np.zeros((n, size)); current[:, :n] = np.eye(n)
    push = (vc - r[:, None] * current) / ind[:, None]
    if die:
        v_row, v_i, v_d = np.zeros(size), 0.0, 0.0
        v_row[-1] = 1.0
        a[-1, :n], b0[-1] = 1.0 / die, -1.0 / die
    else:                                                                   # the pin has no capacitance: the branch currents always add up to I
        g = float((1 / ind).sum())
        v_row, v_i, v_d = push.sum(0) / g, 0.0, -1.0 / g
    a[:n] = push - np.outer(1 / ind, v_row)
    b1[:n] = -v_d / ind
    until = until or 1e-4
    ramp = np.linspace(0, rise, 60)
    after = rise + np.geomspace(rise / 60, until, points)
    t = np.r_[ramp, after]
    big = np.zeros((size + 2, size + 2))
    big[:size, :size], big[:size, size], big[:size, size + 1] = a, b0, b1
    big[size, size + 1] = 1.0                                               # I' feeds I
    x, out, amp = np.zeros(size), [np.zeros(size)], [0.0]
    for t0, t1 in zip(t, t[1:]):
        slope = amps / rise if t1 <= rise * (1 + 1e-9) else 0.0
        e = expm(big * (t1 - t0))
        x = e[:size, :size] @ x + e[:size, size] * amp[-1] + e[:size, size + 1] * slope
        out.append(x); amp.append(amp[-1] + slope * (t1 - t0))
    x, amp = np.array(out), np.array(amp)
    d = np.where(t < rise * (1 - 1e-9), amps / rise, 0.0)
    v = x @ v_row + v_i * amp + v_d * d
    return t, v, {b[0]: x[:, k] for k, b in enumerate(branches)}


def spice_deck(branches, volts, amps, rise, die, title):
    """The same circuit for ngspice, LTspice or Xyce."""
    out = [f"* {title}", "* written by BoardWave. Run it with: ngspice FILE", f"Vreg reg 0 {volts:g}"]
    for k, (name, r, ind, c, _) in enumerate(branches):
        tag = name.replace(" ", "_").split("_(")[0]
        a = f"n{k}"
        out.append(f"* {name}")
        out.append(f"R{k}_{tag} chip {a}a {max(r, 1e-6):.6g}")
        out.append(f"L{k}_{tag} {a}a {a + 'b' if c else 'reg'} {max(ind, 1e-12):.6g}")
        if c:
            out.append(f"C{k}_{tag} {a}b 0 {c:.6g} IC={volts:g}")
    if die:
        out.append(f"Cdie chip 0 {die:.6g} IC={volts:g}")
    out += [f"* the chip draws {amps:g} A more within {rise * 1e9:g} ns", f"Istep chip 0 PWL(0 0 10n 0 {10e-9 + rise:.6g} {amps:g} 1 {amps:g})",
            f".tran {min(rise / 20, 1e-9):.3g} 100u 0 {min(rise / 20, 2e-8):.3g}", ".control", "run", "meas tran lowest MIN v(chip)", "plot v(chip)", ".endc", ".end", ""]
    return "\n".join(out)


def parts_on(board: Board, net):
    return {c["ref"]: c for g in grounds(board) for c in find_capacitors(board, net, g)}


def capacitors(board: Board, res: Result, net):
    """[(ref, ohm, H to the chip, F at this voltage, 0)] of the capacitors on the chip's own supply, from a result of chip_supply."""
    parts = parts_on(board, net)
    out = []
    for q in res.data["kisi"]["capacitors_most_effective"]:
        known = parts.get(q["ref"])
        if not known:
            continue                                                        # sits behind a bead or coil
        ind = q["l_total_nh"] * 1e-9
        left = 1 / ((2 * math.pi * q["srf_mhz"] * 1e6) ** 2 * ind)          # KiSI gives the resonance with the capacitance that is left at this voltage
        out.append((q["ref"], known["ESR"], ind, min(left, known["C"]), 0.0))
    return out


def feed(board: Board, tree, net, chip):
    """(ohm, H) from the regulator or input to the chip: copper, beads, coils and fuses on the way."""
    kind = {c.ref: c for c in board.components}
    ohm, ind, to = 0.0, 0.0, chip
    for e in reversed(tree.path(net)):
        here = e.dst
        a = [p for p in board.pads if p.net == here and (p.name == e.pad if e.pad else p.ref == e.out_ref)]
        b = [p for p in board.pads if p.net == here and p.ref == to]
        if a and b:
            try:
                at = dc_solve(board, here, {p.name: 0.0 for p in a}, {p.name: 1.0 / len(b) for p in b}, max_cells=30_000)[4]
                ohm += max(-min(at[p.name] for p in b if p.name in at), 0.0)
            except (ValueError, KeyError):
                pass
            far = min(math.dist((p.x, p.y), (q.x, q.y)) for p in a for q in b)
            ind += (0.05e-9 if here in board.plane_nets else 0.4e-9) * far
        if e.kind == "pass":
            ohm += e.r
            c = kind.get(e.ref)
            if c is not None and detect(c)[0] == "FB":
                ind += (number(c, "BW_Z100M") or parse_quantity(c.value, "R") or 100.0) / (2 * math.pi * 1e8)
            elif c is not None and detect(c)[0] == "L":
                ind += parse_quantity(c.value, "L") or 1e-6
        to = e.in_ref
    return ohm, ind


def supply_dip(board: Board, folder, chip, net="", inputs="", loads="", step=0.5, rise=10e-9, limit=5.0, r_out=0.0, l_out=0.0, die=0.0, say=None) -> Result:
    """Voltage at a chip over time after its current jumps up by `step` amps within `rise` seconds."""
    if rise <= 0 or step <= 0 or limit <= 0 or die < 0:
        raise ValueError("Current step, its duration and the allowed dip must be above 0")
    base = chip_supply(board, folder, chip, net, inputs, loads, limit, step, r_out, l_out, say)
    net, volts = base.data["net"], base.data["volts"]
    tree = base.data["tree"]
    caps = capacitors(board, base, net)
    maker = next(iter(tree.path(net)), None)
    typical = not (r_out or l_out or (maker and (maker.zout is not None or maker.lout is not None)))
    zout = r_out * 1e-3 or (maker.zout if maker and maker.zout is not None else 2e-3)
    lout = l_out * 1e-9 or (maker.lout if maker and maker.lout is not None else 20e-9)
    dc, path = feed(board, tree, net, chip)
    branches = [*caps, ("regulator", zout + dc, lout + path, None, 0.0)]
    t, v, amps = solve(branches, step, rise, die * 1e-9)
    end = float(step * (zout + dc))
    low = int(np.argmin(v))
    allowed = volts * limit / 100
    late = np.flatnonzero(abs(v + end) > max(0.1 * abs(v[low]), 1e-4))
    first = np.flatnonzero(v < -allowed)
    res = Result(f"Supply dip at {chip}")
    dip = -float(v[low])
    res.summary = [("Chip and supply", f"{chip} on {net}, {volts:g} V"), ("Lowest point", f"{dip * 1e3:.1f} mV below, {volts - dip:.3f} V"), ("Reached after", eng(max(float(t[low]), 1e-12), "s")),
                   ("Allowed dip", f"{allowed * 1e3:.0f} mV"), ("Verdict", "OK" if dip <= allowed else "Too deep"), ("Settles after", eng(float(t[min(late[-1] + 1, len(t) - 1)]), "s") if len(late) else "at once"),
                   ("Stays lower by", f"{end * 1e3:.1f} mV")]
    show = lambda a, b: (t >= a) & (t <= b)
    near, mid = show(0, max(20 * rise, 1e-7)), show(0, t[-1])
    peak = {k: float(np.max(a)) for k, a in amps.items()}
    who = sorted(amps, key=lambda k: -peak[k])
    value = {c.ref: c.value for c in board.components}
    rows = [[b[0], value.get(b[0], ""), eng(b[3], "F") if b[3] else "", f"{b[1] * 1e3:.1f}", f"{b[2] * 1e9:.2f}", f"{peak[b[0]]:.2f}", eng(float(t[int(np.argmax(amps[b[0]]))]), "s")]
            for b in sorted(branches, key=lambda b: -peak[b[0]])]
    res.table = (["Part", "Value", "At this voltage", "Resistance (mΩ)", "Inductance to the chip (nH)", "Most current (A)", "At"], rows)
    res.plots = [Plot("Supply voltage, first moment", "Time (ns)", "Voltage (V)", [("at the chip", t[near] * 1e9, volts + v[near])], hlines=[("allowed", volts - allowed)]),
                 Plot("Supply voltage until it settles", "Time (µs)", "Voltage (V)", [("at the chip", np.maximum(t[mid] * 1e6, rise * 1e6 / 10), volts + v[mid])], logx=True, hlines=[("allowed", volts - allowed)]),
                 Plot("Who delivers the current", "Time (µs)", "Current (A)", [(k, np.maximum(t[mid] * 1e6, rise * 1e6 / 10), amps[k][mid]) for k in who[:7]], logx=True)]
    lines = [k for k in who if k != "regulator"]
    if base.maps and lines:
        m = base.maps[0]
        keep = [k for k, mk in enumerate(m.marks[1:]) if mk[2] in amps]
        order = [m.marks[1 + k][2] for k in keep]
        steps = np.unique(np.linspace(0, len(t) - 1, 60).astype(int))
        val = np.array([[max(amps[r][k], 0.0) for r in order] for k in steps])
        res.maps = [PathMap("Current from each capacitor", "A", m.points[keep], val, np.full(len(order), 0.25), [f"t = {eng(float(t[k]), 's')}" if t[k] else "t = 0 s" for k in steps],
                            "inferno", 0.0, float(val.max()) or 1.0, [m.marks[0], *(m.marks[1 + k] for k in keep)])]
    if len(first):
        when = float(t[low])
        res.warnings.append("The dip comes in the first moment, before the capacitors can react. " + ("Bring small capacitors closer to the pins, use smaller packages or more vias." if when < 5 * rise else
                            "It comes after the small capacitors ran low. Add larger capacitors, or use a regulator with a lower output impedance."))
    hidden = len(parts_on(board, net)) - len(caps)
    if hidden > 0:
        res.warnings.append(f"{hidden} more capacitor{'s' if hidden > 1 else ''} on this supply help{'' if hidden > 1 else 's'} this chip least and {'are' if hidden > 1 else 'is'} left out.")
    if typical:
        res.warnings.append("The regulator is a typical one (2 mΩ and 20 nH). Type yours from its datasheet for the late part of the curve.")
    if not die:
        res.warnings.append("The chip's own capacitance is left out, so the first few nanoseconds look worse than they are. Type it if the datasheet gives it.")
    res.warnings.append("Capacitance is what is left at this voltage. The regulator is modelled as a resistor and an inductor, without its control loop. " + BY)
    res.files = {"supply-dip.cir": spice_deck(branches, volts, step, rise, die * 1e-9, f"Supply dip at {chip} on {net}")}
    res.data = {"t": t, "v": v, "dip": dip, "allowed": allowed, "amps": amps, "branches": branches, "volts": volts, "net": net, "base": base, "end": end}
    return res
