"""One run over every power and signal check, with the worst problems first, as a table and as a page to keep or print."""
from __future__ import annotations

import base64
import html
import io
import math
import re
import time
from collections import Counter
from pathlib import Path

import numpy as np

from . import checks, integrity
from .board import Board
from .dip import supply_dip
from .result import Result

SERIOUS, LOOK, NOTE = 0, 1, 2
WORDS = ["Serious", "Look at it", "Note"]
ORDER = ["Supply dip", "Voltage drop on all supplies", "Power tree", "Interface check", "Missing data", "Return path check", "Vias and their stubs", "Impedance of every track"]
CLOCK = re.compile(r"CLK|CLOCK|(^|[/_])CK([/_\d]|$)", re.I)       # these matter even when no standard is known
MOST = 12               # problems of one kind that are listed one by one


def _many(n, what):
    return f"{n} {what}{'' if str(n) == '1' else 's'}"


def _middle(board, net):
    t = max((t for t in board.tracks if t.net == net), key=lambda t: t.length, default=None)
    if t is None:
        return None
    p = t.line.interpolate(0.5, normalized=True)
    return p.x, p.y


def _spot(board, ref):
    c = next((c for c in board.components if c.ref == ref), None)
    return (c.x, c.y) if c else None


def _missing(board, r):
    return [(NOTE, i, what, on, where, "Missing data", None) for i, (level, what, on, _, where) in enumerate(r.data["rows"]) if level == 0]


def _tracks(board, r, checked):
    """Impedance rows of nets that no interface check has covered."""
    out = []
    for net, want, mean, worst, by, length, outside, word in r.data["rows"]:
        if word == "OK" or set(net.split(" + ")) & checked:
            continue
        out.append((NOTE, -abs(float(mean) / float(want) - 1), f"{mean} Ω instead of {want} Ω, {worst} Ω at worst", net,
                    "Wider if it is too high, narrower if too low. Only matters if this signal is fast", "Impedance of every track", _middle(board, net.split(" + ")[0])))
    return out


def _links(board, r):
    out, tips = [], {"impedance": "adjust the track width or the gap", "skew": "lengthen the shorter line near the place where the difference is made", "via stub": "use a layer further down, or drill the unused end out",
                     "loss": "make it shorter or wider", "reflections": "avoid sudden changes of width, vias and connector pads without a matched size", "eye height": "see the Eye diagram tool", "eye width": "see the Eye diagram tool", "delay": "make it shorter"}
    for q in r.data["rows"]:
        if q["status"] == "green":
            continue
        why = [checks.CRITERIA.get(c["key"], c["key"]) for c in q["criteria"] if c["status"] in ("red", "yellow")]
        worst = [checks.CRITERIA.get(c["key"], c["key"]) for c in q["criteria"] if c["status"] == "red"] or why
        advice = "; ".join(dict.fromkeys(tips.get(w, "") for w in worst[:2] if tips.get(w)))
        eye = q["metrics"]["eye_h"]
        out.append((SERIOUS if q["status"] == "red" else LOOK, eye if eye is not None else 1.0, f"{q['name'].split(' (')[0]}: {', '.join(why) or 'near a limit'}", q["lane"],
                    advice[:1].upper() + advice[1:], "Interface check", _middle(board, q["nets"][0])))
    return out


def _returns(board, r, fast):
    out = []
    for i, w in zip(r.data["issues"], r.data["words"]):
        size = i["mm"] if math.isfinite(i["mm"]) else 99.0
        level = LOOK if i["net"] in fast else NOTE
        out.append((level, -size + {"gap": 0, "change": 50, "via": 100}[i["kind"]], w[1] + (f", {w[4]}" if w[4] else ""), i["net"], w[5], "Return path check", (i["x"], i["y"])))
    return out


def _vias(board, r, fast):
    return [(LOOK if net in fast else NOTE, f, f"Unused via end of {mm:.2f} mm, resonates at {f / 1e9:.1f} GHz", net, "Move the signal to a layer further down, or drill the end out", "Vias and their stubs", (x, y))
            for net, x, y, mm, f in r.data["bad"]]


def _supplies(board, r, limit):
    out = []
    for chip, rail, amps, volts, drop, share, _, word in r.table[1]:
        if word != "OK":
            out.append((SERIOUS, -float(share), f"Gets {float(volts):.3f} V, {float(share):.1f} % too low", f"{chip} on {rail}", "Wider or shorter copper, more vias, or a second layer", "Voltage drop on all supplies", _spot(board, chip)))
    amps = {e["id"]: e.get("i_out") or 0.0 for e in r.data["kisi"]["balance"]["elements"]}
    for e in r.data["tree"].elements:
        if e.imax and amps.get(e.ref, 0.0) > e.imax:
            out.append((SERIOUS, -99.0, f"Delivers {amps[e.ref]:.2g} A, above its limit of {e.imax:g} A", e.ref, "Use a larger part, or less current", "Power tree", _spot(board, e.ref)))
    hot = next((v for k, v in r.summary if k.startswith("Vias above")), "0")
    if hot not in ("0", ""):
        out.append((LOOK, 0.0, f"{hot} via{'s carry' if hot != '1' else ' carries'} more than the usual limit", "supplies", "Add vias beside them", "Voltage drop on all supplies", None))
    return out


def _chip(board, r, chip, limit):
    d = r.data
    if d["dip"] <= d["allowed"]:
        return []
    late = float(d["t"][int(np.argmin(d["v"]))]) > 1e-7
    shown = min(d["dip"], d["volts"])
    text = f"Supply dips {shown * 1e3:.0f} mV, {d['allowed'] * 1e3:.0f} mV allowed" if d["dip"] < d["volts"] else "No capacitor close enough to hold the supply up"
    return [(SERIOUS if d["dip"] > 2 * d["allowed"] else LOOK, -d["dip"] / d["allowed"], text, f"{chip} on {d['net']}",
             "Add larger capacitors" if late else "Put small capacitors closer to its pins, with more or shorter vias", "Supply dip", _spot(board, chip))]


def report(board: Board, folder, inputs="", loads="", target=50.0, pair_target=90.0, limit=3.0, ripple=5.0, share=0.5, rise=0.5e-9, chips=4, say=None) -> Result:
    """Runs all checks. share: the current step of each chip as a part of its current."""
    say = say or (lambda line: None)
    if not 0 < share <= 1:
        raise ValueError("The current step must be between 1 and 100 % of the chip's current")
    began = time.time()
    found, left, state = [], [], []
    got = {}

    def step(key, name, run):
        say(f"KISI {name}")
        try:
            got[key] = run()
        except (ValueError, RuntimeError) as e:
            if str(e) == "Stopped":
                raise
            if any(w in str(e) for w in ("No signal net has", "no via that joins")):
                state.append([name, "nothing left to check", "0", "0", "0"])
            else:
                left.append((name, str(e)))
            return None
        return got[key]

    def add(name, items, checked):
        found.extend(items)
        state.append([name, checked, str(sum(i[0] == SERIOUS for i in items)), str(sum(i[0] == LOOK for i in items)), str(sum(i[0] == NOTE for i in items))])

    if r := step("missing", "Missing data", lambda: integrity.missing_data(board, folder, inputs, loads, say)):
        add("Missing data", _missing(board, r), _many(len(r.data["rows"]), "item"))
    checked, fast = set(), {n for n in board.signal_nets() if CLOCK.search(n)}
    if r := step("links", "Interface check", lambda: checks.interfaces(board, folder, seconds=60, say=say)):
        for q in r.data["rows"]:
            checked |= set(q["nets"])
        mate = {m: n for a, b in integrity.find_pairs(board) for m, n in ((a, b), (b, a))}
        checked |= {mate[n] for n in checked if n in mate}
        fast |= checked
        add("Interface check", _links(board, r), _many(r.summary[0][1], "connection"))
    long = max(5.0, 25e9 * rise)                                               # mm: shorter tracks hardly reflect such an edge
    if r := step("tracks", "Impedance of every track", lambda: integrity.board_impedance(board, folder, target, pair_target, shortest=long, seconds=60, say=say, skip=checked)):
        n, _, rest = r.summary[0][1].partition(",")
        add("Impedance of every track", _tracks(board, r, checked), f"{_many(n, 'net')},{rest}")
    if r := step("returns", "Return path check", lambda: checks.return_path(board, rise=rise)):
        add("Return path check", _returns(board, r, fast), _many(r.summary[0][1], "net"))
    if r := step("vias", "Vias and their stubs", lambda: checks.via_check(board, rise=rise)):
        add("Vias and their stubs", _vias(board, r, fast), _many(r.summary[0][1], "via"))
    supplies = step("supplies", "Voltage drop on all supplies", lambda: integrity.all_rails(board, folder, inputs, loads, limit, say=say))
    if supplies:
        add("Voltage drop on all supplies", _supplies(board, supplies, limit), _many(len(supplies.table[1]), "chip"))
        kind = {c.ref: len(c.pads) for c in board.components}
        todo = [(ref, net, amps) for ref, net, amps in supplies.data["tree"].loads if ref in kind and amps > 0]
        todo = sorted(todo, key=lambda q: -q[2])
        items, n = [], 0
        for ref, net, amps in todo[:chips]:
            if d := step(f"dip {ref} {net}", f"Supply dip at {ref}", lambda: supply_dip(board, folder, ref, net, inputs, loads, amps * share, 10e-9, ripple, say=say)):
                items += _chip(board, d, ref, ripple); n += 1
        if n:
            add("Supply dip", items, f"{n} of {len(todo)} chips" if n < len(todo) else _many(n, "chip"))
    if not state:
        raise RuntimeError("None of the checks could run on this board. " + "; ".join(f"{n}: {w}" for n, w in left[:3]))
    found.sort(key=lambda q: (q[0], ORDER.index(q[5]), q[1]))
    shown, seen, more = [], Counter(), Counter()
    for q in found:
        seen[q[0], q[5]] += 1
        if seen[q[0], q[5]] <= MOST:
            shown.append(q)
        else:
            more[q[0], q[5]] += 1
    n = Counter(q[0] for q in found)
    res = Result("Power and signal report")
    res.summary = [("Serious", str(n[SERIOUS])), ("Look at it", str(n[LOOK])), ("Notes", str(n[NOTE])), ("Checks that ran", f"{len(state)} of {len(state) + len(left)}"), ("Took", f"{time.time() - began:.0f} s")]
    header = ["", "How bad", "Where", "Problem", "What helps", "Found by"]
    rows = [[str(k + 1), WORDS[q[0]], q[3] + (f" at {checks.AT(*q[6])}" if q[6] else ""), q[2], q[4], q[5]] for k, q in enumerate(shown)]
    res.table = (header, rows) if rows else None
    spots = [(q[6][0], q[6][1], float(q[0]), str(k + 1)) for k, q in enumerate(shown) if q[6]]
    if spots:
        res.maps = [checks._spots("Where the problems are", "0 = serious, 1 = look, 2 = note", board, spots)]
    for (level, tool), k in more.items():
        res.warnings.append(f"{k} more of the kind '{WORDS[level].lower()}' from {tool} are left out here. Run that tool to see them all.")
    for name, why in left:
        res.warnings.append(f"{name} did not run: {why.rstrip('.')}.")
    if not found:
        res.warnings.append("No problem was found. That covers the checks that ran, with the values you gave.")
    res.warnings.append(f"The impedance check covers nets with at least {long:.0f} mm of track, because shorter ones hardly reflect an edge of {rise * 1e9:g} ns. Nets with a known standard are in the Interface check instead.")
    res.warnings.append(f"Notes are places that only matter when the signal there is fast. The current step of each chip is {share * 100:g} % of its current. "
                        "This is an early check, not a compliance test. " + integrity.BY)
    res.files = {"report.html": page(board, res, state, left)}
    res.data = {"found": found, "state": state, "left": left, "results": got}
    return res


CSS = """:root{color-scheme:light dark;--bg:#fff;--ink:#1c2126;--soft:#5b6670;--line:#dfe4e8;--card:#f5f7f9;--bad:#c0392b;--look:#b26a00;--note:#4a6fa5}
@media(prefers-color-scheme:dark){:root{--bg:#14181c;--ink:#e8ecef;--soft:#9aa6b0;--line:#2c343b;--card:#1c2227;--bad:#ff7b6b;--look:#f0b152;--note:#8fb4e8}}
@media print{:root{color-scheme:light;--bg:#fff;--ink:#000;--soft:#444;--line:#ccc;--card:#fff;--bad:#a02018;--look:#8a5200;--note:#335}}
body{background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,sans-serif;margin:0 auto;padding:32px 20px;max-width:1080px}
h1{font-size:26px;margin:0}h2{font-size:18px;margin:34px 0 10px}p{color:var(--soft);margin:4px 0}
.n{display:flex;gap:12px;flex-wrap:wrap;margin:20px 0}.n div{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 18px;min-width:110px}
.n b{display:block;font-size:26px}.w{overflow-x:auto}table{border-collapse:collapse;width:100%}td,th{text-align:left;padding:7px 10px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--soft);font-weight:600}tr{break-inside:avoid}.s0{color:var(--bad);font-weight:600}.s1{color:var(--look);font-weight:600}.s2{color:var(--note)}
.light,.dark{max-width:100%;border:1px solid var(--line);border-radius:8px}.dark{display:none}
@media screen and (prefers-color-scheme:dark){.light{display:none}.dark{display:block}}li{margin:4px 0;color:var(--soft)}"""


def _picture(board, m, theme):
    from matplotlib.figure import Figure
    from .draw import board_base, overlay
    fig = Figure((9.6, 6.0), layout="constrained")
    ax = fig.add_subplot()
    board_base(ax, board, theme=theme, alpha=0.35)
    overlay(ax, m, theme, 0)
    out = io.BytesIO()
    fig.savefig(out, dpi=130, format="png")
    return base64.b64encode(out.getvalue()).decode()


def page(board, res, state, left):
    """The report as one self-contained page. It follows the reader's light or dark setting and prints in light."""
    e = html.escape
    name = Path(board.path).stem if board.path else "Board"
    level = {w: k for k, w in enumerate(WORDS)}
    out = [f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(name)}: power and signal report</title><style>{CSS}</style></head><body>',
           f"<h1>{e(name)}: power and signal report</h1><p>Made by BoardWave on {time.strftime('%d %B %Y, %H:%M')}. {len(board.copper)} copper layers, {len(board.components)} parts.</p>",
           '<div class="n">' + "".join(f'<div><b class="s{k}">{e(v)}</b>{e(w)}</div>' for k, (w, v) in enumerate(res.summary[:3])) + "</div>"]
    if res.maps:
        out.append("<h2>Where the problems are</h2><p>The numbers are those of the list below.</p>"
                   + "".join(f'<img class="{t}" alt="Board with numbered problem places" src="data:image/png;base64,{_picture(board, res.maps[0], t)}">' for t in ("light", "dark")))
    out.append("<h2>Problems, worst first</h2>")
    if res.table:
        out.append('<div class="w"><table><tr>' + "".join(f"<th>{e(h)}</th>" for h in res.table[0]) + "</tr>")
        out += ["<tr>" + "".join(f'<td{f" class=s{level[c]}" if i == 1 else ""}>{e(c)}</td>' for i, c in enumerate(r)) + "</tr>" for r in res.table[1]]
        out.append("</table></div>")
    else:
        out.append("<p>None found.</p>")
    out.append('<h2>What was checked</h2><div class="w"><table><tr><th>Check</th><th>Covered</th><th>Serious</th><th>Look at it</th><th>Notes</th></tr>')
    out += ["<tr>" + "".join(f"<td>{e(c)}</td>" for c in r) + "</tr>" for r in state]
    out += [f"<tr><td>{e(n)}</td><td colspan=4>Did not run: {e(w)}</td></tr>" for n, w in left]
    out.append("</table></div><h2>Good to know</h2><ul>" + "".join(f"<li>{e(w)}</li>" for w in res.warnings if " did not run: " not in w) + "</ul></body></html>")
    return "".join(out)
