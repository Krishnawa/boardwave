"""What a signal looks like where it arrives: the eye diagram, and the ringing before and after a termination."""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np

from .board import Board
from .integrity import BY, find_pairs
from .kisi import ASSUMED, Project
from .netpath import end_pads, net_path, section_matrices
from .parts import detect, value_of
from .result import LineMap, Plot, Result, eng
from .signal import _edge, _path_segments

E24 = np.array([10, 11, 12, 13, 15, 16, 18, 20, 22, 24, 27, 30, 33, 36, 39, 43, 47, 51, 56, 62, 68, 75, 82, 91])
SPU = 64                # points per bit


def prbs7(n=127):
    """The usual 127-bit test pattern, x^7 + x^6 + 1."""
    s, out = 0x7F, []
    for _ in range(n):
        b = ((s >> 6) ^ (s >> 5)) & 1
        s = ((s << 1) | b) & 0x7F
        out.append(b)
    return np.array(out)


# ---- the way from the driver to the receiver as an ABCD matrix over frequency ---------

def single_line(path):
    """f -> [nf, 2, 2] of a routed net."""
    def abcd(f):
        m = np.tile(np.eye(2, dtype=complex), (len(f), 1, 1))
        for s in section_matrices(path, f):
            m = m @ s
        return m
    return abcd


def read_touchstone(text):
    """(frequencies, [nf, n, n] matrix, reference ohm) of a Touchstone file with real and imaginary parts."""
    unit, ref, rows = 1e9, 50.0, []
    for line in text.splitlines():
        line = line.split("!")[0].strip()
        if line.startswith("#"):
            q = line[1:].split()
            unit = {"HZ": 1.0, "KHZ": 1e3, "MHZ": 1e6, "GHZ": 1e9}[q[0].upper()]
            if q[2].upper() != "RI":
                raise ValueError("Only Touchstone files with real and imaginary parts are read")
            ref = float(q[4])
        elif line:
            rows += [float(v) for v in line.split()]
    n = next(n for n in (4, 2, 1) if len(rows) % (1 + 2 * n * n) == 0 and np.all(np.diff(rows[::1 + 2 * n * n]) > 0))
    a = np.array(rows).reshape(-1, 1 + 2 * n * n)
    s = (a[:, 1::2] + 1j * a[:, 2::2]).reshape(-1, n, n)
    return a[:, 0] * unit, s.transpose(0, 2, 1) if n == 2 else s, ref


def pair_line(freq, s, ref):
    """f -> [nf, 2, 2] of the differential mode of a pair: ports P in, N in, P out, N out."""
    from scipy.interpolate import CubicSpline
    m = np.array([[1, -1, 0, 0], [0, 0, 1, -1]]) / math.sqrt(2)
    sdd = m @ s @ m.T
    dc = 2 * sdd[0].real - sdd[1].real                              # the lowest point is not at 0 Hz
    spline = CubicSpline(np.r_[0.0, freq], np.concatenate([dc[None], sdd]))
    z = 2 * ref

    def abcd(f):
        q = spline(np.minimum(f, freq[-1]))
        a, b, c, d = q[:, 0, 0], q[:, 0, 1], q[:, 1, 0], q[:, 1, 1]
        out = np.stack([np.stack([(1 + a) * (1 - d) + b * c, z * ((1 + a) * (1 + d) - b * c)], -1),
                        np.stack([((1 - a) * (1 - d) - b * c) / z, (1 - a) * (1 + d) + b * c], -1)], -2) / (2 * c)[:, None, None]
        out[f > freq[-1]] = np.array([[1e6, 0], [0, 1e6]])          # nothing is known up there, so nothing passes
        return out
    return abcd


def voltage(abcd, f, zs, zl):
    """Load voltage for a 1 V source behind zs. zs, zl: ohm, one value or one per frequency."""
    m = abcd(np.maximum(f, 1.0))
    yl = 1 / np.broadcast_to(np.asarray(zl, complex), f.shape)
    return 1 / (m[:, 0, 0] + m[:, 0, 1] * yl + zs * (m[:, 1, 0] + m[:, 1, 1] * yl))


def load(f, r, pf):
    """A receiver: r to ground beside its input capacitance."""
    return 1 / (1 / max(r, 1e-3) + 2j * np.pi * np.maximum(f, 1.0) * pf * 1e-12)


# ---- eye -------------------------------------------------------------------

def eye_of(abcd, rate, rise, swing, zs, zl_of):
    """Runs the test pattern through a line. Returns the folded traces and what they leave open."""
    bits = prbs7()
    ui = 1 / rate
    finer = min(max(1, math.ceil(12 * ui / (rise * SPU))), 64)       # at least 12 points on an edge, also when bits are long
    n = len(bits) * SPU * finer
    t = np.arange(n) * ui / (SPU * finer)
    v = np.repeat(bits, SPU * finer).astype(float)
    k = np.arange(int(np.ceil(rise / 0.5903 / t[1])) + 1) * t[1]
    kernel = np.diff(_edge(np.r_[k, k[-1] + t[1]], rise), prepend=0.0)
    f = np.fft.rfftfreq(n, t[1])
    spec = np.fft.rfft(v) * np.fft.rfft(kernel / kernel.sum(), n) * swing
    use = f <= 6 / rise
    h = np.zeros(len(f), complex)
    h[use] = voltage(abcd, f[use], zs, zl_of(f[use]))
    v, out, t = np.fft.irfft(spec, n)[::finer], np.fft.irfft(spec * h, n)[::finer], t[::finer]
    dc = float(h[0].real)
    n = len(out)
    ideal = np.repeat(bits, SPU).astype(float)
    lag = int(np.argmax(np.fft.irfft(np.fft.rfft(out - out.mean()) * np.conj(np.fft.rfft(ideal - ideal.mean())), n)))
    opening = np.zeros(SPU)
    at = (np.arange(len(bits)) * SPU + lag) % n                     # lag lines the middle of the bits up on average
    for p in range(SPU):
        s = out[(at + p) % n]
        opening[p] = s[bits == 1].min() - s[bits == 0].max()
    best = int(np.argmax(opening))
    if opening[best] > 0:                                           # sample in the middle of the opening, as a receiver does
        ok = opening > 0.5 * opening[best]
        if not ok.all():
            back = next(k for k in range(SPU) if not ok[(best - k) % SPU]) - 1
            best = (best - back + (_run(ok, best) - 1) // 2) % SPU
    wide = lambda level: _run(opening > level, best)
    centre = (lag + best) % n
    fold = np.array([out[(centre - SPU + k * SPU + np.arange(2 * SPU + 1)) % n] for k in range(len(bits))])
    level = abs(dc) * swing
    s = out[(at + best) % n]
    return {"t": np.arange(-SPU, SPU + 1) / SPU, "fold": fold, "height": max(float(opening[best]), 0.0), "level": level,
            "share": max(float(opening[best]), 0.0) / level if level else 0.0, "width": wide(0.0) / SPU,
            "one": float(s[bits == 1].min()), "zero": float(s[bits == 0].max()), "wave": out, "sent": v * dc, "time": t, "ui": ui, "delay": lag * t[1]}


def _run(ok, at):
    """How many neighbours around `at` are true, going round."""
    n = len(ok)
    if not ok[at]:
        return 0
    if ok.all():
        return n
    a = next(k for k in range(n) if not ok[(at + k) % n])
    b = next(k for k in range(n) if not ok[(at - k) % n])
    return a + b - 1


def _pair_file(board, folder, net, mate, target, say):
    """KiSI's four-port description of a pair: (touchstone text, answer)."""
    have = False
    with Project(board, folder, say=say) as k:
        have = any(net in (r["net"], r.get("partner")) for r in k.ask("crosstalk", "--all", "--formula", "--variant", "default")["rows"])
    classes = {} if have else {"BoardWave pair": {"nets": [net, mate], "target_ohm": target, "diff": True, "source": ASSUMED}}
    say("KISI Working out the pair")
    with Project(board, folder, classes, say=say) as k:
        out = k.ask("net", net, "--field-time", 60, "--s4p", k.folder / "pair.s4p")
        file = k.folder / "pair.s4p"
        if not file.is_file():
            raise RuntimeError(f"KiSI could not follow {net} and {mate} as a pair from one part to another")
        return file.read_text(), out


def eye(board: Board, folder, net, start=None, end=None, rate=0.48e9, rise=0.5e-9, swing=0.4, zs=45.0, zl=45.0, pf=1.5, say=None) -> Result:
    """The bits as the receiver sees them, laid on top of each other. A partner found by name makes it a pair."""
    say = say or (lambda line: None)
    if rate <= 0 or rise <= 0 or swing <= 0 or zl <= 0 or zs < 0 or pf < 0:
        raise ValueError("Data rate, rise time, swing and receiver resistance must be above 0")
    if rise > 1.5 / rate:
        raise ValueError(f"The edge takes longer than a bit. At this data rate a bit lasts {eng(1 / rate, 's')}, so use a shorter rise time")
    mate = next((b if net == a else a for a, b in find_pairs(board) if net in (a, b)), None)
    warnings, maps = [], []
    if mate:
        text, out = _pair_file(board, folder, net, mate, 2 * zl, say)
        abcd = pair_line(*read_touchstone(text))
        p = out["path"]
        name, k, way = f"{net} + {mate}", 2.0, f"{p['start']} to {p['end']}"
        length = p["length_mm"]
        warnings.append("Both lines of the pair are included, with their coupling. Driver, receiver and swing count per line, and the eye is the voltage between the lines. " + BY)
    else:
        path = net_path(board, net, start or None, end or None)
        abcd, name, k, way, length = single_line(path), net, 1.0, f"{path.start} to {path.end}", path.length
        warnings += path.warnings
        seg, z, w = _path_segments(path)
        z0 = np.array([s.line.z0 if s.line else math.sqrt(s.L / s.C) for s in path.sections])
        maps = [LineMap(f"Impedance of {net}", "Ω", seg, z, z0, w)]
    e = eye_of(abcd, rate, rise, swing * k, zs * k, lambda f: load(f, zl * k, pf / k))
    ideal = eye_of(lambda f: np.tile(np.eye(2, dtype=complex), (len(f), 1, 1)), rate, rise, swing * k, zs * k, lambda f: load(f, zl * k, pf / k))
    share, width = e["share"], e["width"]
    verdict = "Open" if share >= 0.65 and width >= 0.5 else "Small, look at it" if share >= 0.4 and width >= 0.5 else "Closed or nearly closed"
    ps = e["t"] * e["ui"] * 1e12
    x, y = np.tile(np.r_[ps, np.nan], len(e["fold"])), np.c_[e["fold"], np.full(len(e["fold"]), np.nan)].ravel()
    if mate:                                                        # a pair swings around zero
        y = y - e["level"] / 2
    res = Result("Eye diagram")
    res.summary = [("Signal", name), ("Way", f"{way}, {length:.1f} mm"), ("Verdict", verdict), ("Eye height", f"{e['height'] * 1e3:.0f} mV, {share * 100:.0f} % of the settled swing"),
                   ("Eye width", f"{width * 100:.0f} % of a bit, {width * e['ui'] * 1e12:.0f} ps"), ("One bit lasts", eng(e["ui"], "s")),
                   ("Without the board", f"{ideal['share'] * 100:.0f} % high, {ideal['width'] * 100:.0f} % wide")]
    m = 40 * SPU
    shift = int(round(e["delay"] / e["time"][1]))
    res.plots = [Plot("Eye at the receiver", "Time from the middle of the bit (ps)", "Voltage (V)", [("bits", x, y)], thin=True),
                 Plot("The first 40 bits", "Time (ns)", "Voltage (V)", [("sent", e["time"][:m] * 1e9, e["sent"][:m]), ("received", e["time"][:m] * 1e9, np.roll(e["wave"], -shift)[:m])])]
    res.maps = maps
    res.warnings = ([f"The eye is only {share * 100:.0f} % open. " + ("The receiver is not matched to the line: compare its resistance with the line's impedance, or try the Termination helper. " if not mate else "")
                     + "A shorter track, fewer via stubs and a matched end open it."] if share < 0.65 or width < 0.5 else []) + warnings
    res.warnings.append("Noise from neighbours, jitter of the clock and the chip's own equaliser are not included. An eye is called open from 65 % height and 50 % width, a common guide. "
                        "The limit for your receiver is in its datasheet.")
    res.data = e
    return res


# ---- termination -------------------------------------------------------------

def read_ibis(text, model=""):
    """Driver values of an IBIS file: {"model", "models", "r", "rise", "pf"}. Typical column."""
    num = lambda s: float(re.match(r"[-+]?\d*\.?\d+(?:e[-+]?\d+)?", s, re.I)[0]) * {"p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3}.get((re.sub(r"^[-+]?\d*\.?\d+(?:e[-+]?\d+)?", "", s, flags=re.I) or " ")[0].lower(), 1.0)
    models, cur, section = {}, None, ""
    for line in text.splitlines():
        line = line.split("|")[0].rstrip()
        m = re.match(r"\s*\[([^\]]+)\]\s*(.*)", line)
        if m:
            section = m[1].strip().lower().replace("_", " ")
            if section == "model":
                cur = models.setdefault(m[2].strip(), {"pulldown": [], "pullup": [], "type": ""})
            elif cur is not None and section == "voltage range" and m[2].split():
                cur["volts"] = num(m[2].split()[0])
            continue
        q = line.split()
        if cur is None or not q:
            continue
        try:
            if section in ("pulldown", "pullup") and len(q) >= 2:
                cur[section].append((num(q[0]), num(q[1])))
            elif section == "ramp" and q[0].lower() in ("dv/dt_r", "dv/dt_f"):
                v, t = "".join(q[1:2]).split("/")
                cur[q[0].lower()] = num(t) / 0.6 * 0.8                  # IBIS gives 20 to 80 %, BoardWave uses 10 to 90 %
            elif section == "model" and q[0].lower() == "model_type":
                cur["type"] = q[1]
            elif section == "model" and q[0].lower() == "c_comp":
                cur["pf"] = num(q[1]) * 1e12
        except (TypeError, ValueError, IndexError):
            continue
    drivers = [k for k, m in models.items() if m["pulldown"] and m["pullup"]]
    if not drivers:
        raise ValueError("This IBIS file has no output model with pull-up and pull-down curves")
    if model and model not in models:
        raise ValueError(f"The IBIS file has no model called {model}. Outputs in it: {', '.join(drivers[:12])}")
    m = models[model or drivers[0]]
    if not m["pulldown"] or not m["pullup"]:
        raise ValueError(f"{model} is not an output. Outputs in the file: {', '.join(drivers[:12])}")

    def slope(rows):
        v, i = np.array(sorted(rows)).T
        half = m.get("volts", 3.3) / 2                                  # where the output passes the middle, which the edge sees longest
        amps = float(np.interp(half, v, i))
        return abs(half / amps) if amps else 50.0
    r = (slope(m["pulldown"]) + slope(m["pullup"])) / 2
    rise = [m[k] for k in ("dv/dt_r", "dv/dt_f") if k in m]
    return {"model": model or drivers[0], "models": drivers, "r": r, "rise": min(rise) if rise else None, "pf": m.get("pf"), "volts": m.get("volts")}


def _step_response(abcd, delay, rise, zs, zl_of, extra=1.0):
    """(time, load voltage) after an edge of 1 V, long enough for the ringing to die down."""
    span = max(40 * delay, 25 * rise) * extra
    n = 1 << int(np.clip(math.ceil(math.log2(2 * span / (rise / 24))), 12, 16))
    t = np.arange(n) * 2 * span / n
    s = _edge(t - 0.02 * span, rise) - _edge(t - 1.02 * span, rise)
    f = np.fft.rfftfreq(n, t[1])
    use = f < 6 / rise
    h = np.zeros(len(f), complex)
    h[use] = voltage(abcd, f[use], zs, zl_of(f[use]))
    y = np.fft.irfft(np.fft.rfft(s) * h, n)
    half = n // 2
    return t[:half] - 0.02 * span, y[:half], float(h[0].real)


def _ringing(t, y, final):
    """(overshoot, dip after it, settling time) as shares of the final value."""
    up = max(float(y.max()) / final - 1, 0.0)
    k = int(np.argmax(y))
    back = max(1 - float(y[k:].min()) / final, 0.0) if k < len(y) - 1 else 0.0
    out = np.flatnonzero(abs(y - final) > 0.1 * final)
    return up, back, float(t[min(out[-1] + 1, len(t) - 1)]) if len(out) else 0.0


def nearest(ohm):
    """The closest resistor of the E24 series."""
    d = 10.0 ** math.floor(math.log10(ohm))
    q = np.r_[E24 * d / 10, E24 * d, 100 * d / 10 * 1.0]
    return float(q[np.argmin(abs(np.log(q / ohm)))])


def termination(board: Board, net, start=None, end=None, r_drv=25.0, rise=0.5e-9, swing=3.3, r_load=1e6, pf=5.0, ibis="") -> Result:
    """Ringing at the end of a net as it is, with a series resistor, and with a resistor at the end."""
    path_text, _, model = ibis.strip().partition("::")
    notes = []
    if path_text:
        file = Path(path_text).expanduser()
        if not file.is_file():
            raise ValueError(f"There is no IBIS file at {path_text}")
        q = read_ibis(file.read_text(errors="replace"), model.strip())
        r_drv, rise, swing = q["r"], q["rise"] or rise, q["volts"] or swing
        notes.append(f"Driver from the IBIS file, model {q['model']}: {r_drv:.0f} Ω, {rise * 1e9:.2g} ns, {swing:g} V. Pick another with FILE::MODEL. It has: {', '.join(q['models'][:8])}.")
    if rise <= 0 or r_drv <= 0 or r_load <= 0 or pf < 0:
        raise ValueError("Driver impedance, rise time and load must be above 0")
    if not start or not end:
        start, end = driver_first(board, net)
    path = net_path(board, net, start, end)
    abcd = single_line(path)
    lines = [s for s in path.sections if s.line]
    z0 = sum(s.line.z0 * s.length for s in lines) / sum(s.length for s in lines)
    part = next((c for c in board.components if c.ref == start.rsplit(".", 1)[0]), None)
    there = value_of(part, "R")[0] if part and len(part.nets) == 2 and detect(part)[0] == "R" else None
    source = r_drv + (there or 0.0)
    want = z0 - r_drv
    series = nearest(want) if want >= 5 else 0.0
    par = nearest(z0)
    rec = lambda r: lambda f: load(f, r, pf)
    both = r_load * par / (r_load + par)
    cases = [("as it is" + (f", with {part.ref} {there:g} Ω" if there is not None else ""), source, rec(r_load), "")]
    if there:
        cases.insert(0, (f"without {part.ref}", r_drv, rec(r_load), "without"))
    if series:
        cases.append((f"{series:g} Ω in series at the driver", r_drv + series, rec(r_load), "series"))
    cases.append((f"{par:g} Ω to ground at the end", source, rec(both), "end"))
    ac = 100e-12
    cases.append((f"{par:g} Ω and 100 pF to ground at the end", source, lambda f: 1 / (1 / load(f, r_load, pf) + 1 / (par + 1 / (2j * np.pi * np.maximum(f, 1.0) * ac))), "ac"))
    rows, plots, got = [], [], {}
    for label, zs, zl, kind in cases:
        t, y, dc = _step_response(abcd, path.delay, rise, zs, zl, 3.0 if kind == "ac" else 1.0)
        up, back, settle = _ringing(t, y, dc)
        got[kind] = {"t": t, "y": y * swing, "over": up, "back": back, "settle": settle, "level": dc * swing, "label": label}
        amps = swing / (source + par) if kind == "end" else 0.0
        rows.append([label, f"{up * 100:.0f} %", f"{back * 100:.0f} %", f"{settle * 1e9:.2f}", f"{dc * swing:.2f}", f"{amps * swing * 1e3:.0f} mW while high" if amps else "none"])
        plots.append((label, t, y * swing))
    stop = max(6 * path.delay + 4 * rise, 1.2 * min(max(got[k]["settle"] for k in ("", "without") if k in got), 30 * path.delay + 5 * rise))
    cut = lambda t, y: (t[(t > -rise * 0.2) & (t < stop)] * 1e9, y[(t > -rise * 0.2) & (t < stop)])
    now, best = got[""], got.get("series")
    before = got.get("without", now)
    crit = rise / 6 / (path.delay / path.length)
    res = Result("Termination helper")
    calm = now["over"] < 0.1 and now["back"] < 0.1
    advice = ((f"Keep {part.ref}, {there:g} Ω" if there and before["over"] >= 0.1 else "No resistor needed") if calm else f"{series:g} Ω in series, close to {start}" if series and best["over"] < now["over"] else f"{par:g} Ω at the end")
    res.summary = [("Suggested", advice), ("Path", f"{path.start} to {path.end}, {path.length:.1f} mm"), ("Line impedance", f"{z0:.0f} Ω"), ("Driver", f"{r_drv:.0f} Ω"),
                   ("Overshoot now", f"{now['over'] * 100:.0f} %")]
    if there:
        res.summary.append((f"Overshoot without {part.ref}", f"{before['over'] * 100:.0f} %"))
    if best:
        res.summary.append(("Overshoot with the series resistor", f"{best['over'] * 100:.0f} %"))
    res.summary.append(("Ringing starts to matter above", f"{crit:.0f} mm at this edge"))
    res.table = (["Option", "Overshoot", "Dips back by", "Settled after (ns)", "Final level (V)", "Extra power"], rows)
    pick = [p for p in plots if p[0] in {before["label"], best["label"] if best and not there else now["label"]}]
    res.plots = [Plot("Before and after", "Time (ns)", "Voltage at the receiver (V)", [(l, *cut(t, y)) for l, t, y in (pick if len(pick) > 1 else plots[:2])], hlines=[("driver voltage", swing)]),
                 Plot("All options", "Time (ns)", "Voltage at the receiver (V)", [(l, *cut(t, y)) for l, t, y in plots])]
    seg, z, w = _path_segments(path)
    res.maps = [LineMap(f"Impedance of {net}", "Ω", seg, z, np.array([s.line.z0 if s.line else math.sqrt(s.L / s.C) for s in path.sections]), w)]
    if there is not None:
        res.warnings.append(f"{part.ref} ({there:g} Ω) is already in series with this net and is counted in the row 'as it is'. The series option replaces its value.")
    if want < 5:
        res.warnings.append(f"The driver ({r_drv:.0f} Ω) is not lower than the line ({z0:.0f} Ω), so a series resistor would not help.")
    res.warnings += notes + path.warnings
    res.warnings.append(f"Series value = line impedance minus driver impedance: {z0:.0f} − {r_drv:.0f} Ω, rounded to a standard value. It works for one receiver at the end of the line. "
                        "With several receivers along the line, use a resistor at the end.")
    res.data = {"z0": z0, "series": series, "end": par, "cases": got, "path": path, "delay": path.delay, "drive": (r_drv, rise, swing, r_load, pf)}
    return res


def driver_first(board, net):
    """The two end pads, with the likely driver first: a resistor right behind a chip, else the chip with more pads."""
    a, b = end_pads(board, net)
    size = {c.ref: len(c.pads) for c in board.components}
    kind = {c.ref: detect(c)[0] for c in board.components}
    score = lambda p: (kind.get(p.rsplit(".", 1)[0]) in ("R", "IC"), size.get(p.rsplit(".", 1)[0], 0))
    return (a, b) if score(a) >= score(b) else (b, a)
