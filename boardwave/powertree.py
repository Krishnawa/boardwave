"""Works out how power runs through the board: where it enters, which part makes which supply, and what each chip draws.

Everything comes from the pads, the net names and the part data. What can't be known is listed in Tree.missing
instead of being guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .board import RAIL, Board
from .kisi import ASSUMED, GUESSED, quoted
from .parts import number, rail_volts, review, value_of

GROUND = re.compile(r"(^|[/_\-])([adps]?gnd|ground|vss)", re.I)
SMALL_R = 0.2           # ohm: resistors up to this carry a supply on, as a link or a current shunt
PASS = ("FB", "L", "FUSE", "R")


@dataclass
class Element:
    """One step of the tree: an input, a regulator, or a part that passes a supply on."""
    ref: str
    kind: str               # input, ldo, buck, boost, pass
    src: str                # net it takes power from, "" for an input
    dst: str                # net it feeds
    out_ref: str            # part whose pads feed dst
    in_ref: str             # part whose pads take the current from src
    r: float = 0.0          # ohm, for pass
    eff: float | None = None
    imax: float | None = None
    zout: float | None = None   # ohm
    lout: float | None = None   # H
    pad: str = ""           # the pad typed in, for an input
    guess: list = field(default_factory=list)


@dataclass
class Tree:
    volts: dict             # {net: voltage or None}
    elements: list
    loads: list             # (ref, net, amps)
    missing: list           # (what, where, how to give it)
    notes: list

    def feeding(self, net):
        return next((e for e in self.elements if e.dst == net), None)

    def rails(self):
        """Fed nets, each after the one it is made from."""
        out, left = [], list(self.elements)
        while left:
            ready = [e for e in left if e.kind == "input" or e.src in out]
            if not ready:
                break
            for e in ready:
                left.remove(e)
                if e.dst not in out:
                    out.append(e.dst)
        return out

    def path(self, net):
        """The elements from the last regulator or input to this net, first one first."""
        out = []
        while (e := self.feeding(net)) and e not in out:
            out.insert(0, e)
            if e.kind != "pass":
                break
            net = e.src
        return out


def parse_marks(text):
    """'J1.1=5, U2=?' -> {'J1.1': 5.0, 'U2': None}"""
    out = {}
    for part in re.split(r"[,;\s]+", text.strip()):
        if not part:
            continue
        k, eq, v = part.rpartition("=")
        if not eq or not k:
            raise ValueError(f"Write it as NAME=NUMBER, for example U2=0.5. Could not read '{part}'")
        if v == "?":
            out[k] = None
            continue
        try:
            out[k] = float(v)
        except ValueError:
            raise ValueError(f"'{v}' is not a number") from None
        if out[k] < 0:
            raise ValueError(f"{k} can't be negative")
    return out


def _pads(board, name):
    """The pads a typed name means: U2.8 is one pad, U2 is the whole part."""
    pads = [p for p in board.pads if p.name == name] or [p for p in board.pads if p.ref == name]
    if not pads:
        raise ValueError(f"There is no part or pad called {name} on this board")
    return pads


def grounds(board):
    return {n for n in board.nets if GROUND.search(n)} | {board.guess_ground() or ""}


def build(board: Board, inputs="", loads="", own=None) -> Tree:
    """inputs: 'J1.1=5', loads: 'U2=0.5'. Both add to and win over the part data."""
    rows = {r.component.ref: r for r in review(board, own)}
    gnd = grounds(board)
    volts, elements, missing, notes = {}, [], [], []
    v_of = lambda n: volts.get(n) if volts.get(n) is not None else rail_volts(n)
    supply_name = lambda n: n and n not in gnd and (bool(RAIL.search(n)) or rail_volts(n) is not None)
    supply = lambda n: n and n not in gnd and (n in volts or supply_name(n))
    fed = set()

    def feed(e, v=None):
        elements.append(e); fed.add(e.dst)
        if v is not None or e.dst not in volts:
            volts[e.dst] = v if v is not None else v_of(e.dst)

    def typed(name, v, ref=None):
        pads = [p for p in _pads(board, name) if p.net and p.net not in gnd]
        pads = [p for p in pads if supply(p.net)] or pads
        if not pads:
            raise ValueError(f"{name} is not on a supply")
        p = pads[0]
        if p.net not in fed:
            feed(Element(p.ref, "input", "", p.net, p.ref, p.ref, pad=p.name), v)

    # 1. where power comes in, as typed or as given in the part data
    for name, v in parse_marks(inputs).items():
        typed(name, v)
    for r in rows.values():
        for net, v in re.findall(r"(\S+?)=(\d+(?:\.\d+)?)", r.given.get("BW_Supply", "")):
            p = next((p for p in r.component.pads if p.net == net or p.net.split("/")[-1] == net), None)
            if p is None:
                raise ValueError(f"BW_Supply of {r.component.ref} names {net}, but the part has no pad on that net")
            if p.net not in fed:
                feed(Element(p.ref, "input", "", p.net, p.ref, p.ref, pad=p.name), float(v))

    # 2. regulators
    coils = [r.component for r in rows.values() if r.kind == "L" and len(r.component.nets) == 2]
    switch = set()
    for r in rows.values():
        if r.kind not in ("LDO", "DCDC"):
            continue
        c = r.component
        nets = [n for n in c.nets if n not in gnd]
        through = {}                                # nets reached through the inductor: {net: inductor}
        for q in coils:
            for a, b in (q.nets, q.nets[::-1]):
                if a in nets and b not in gnd and not supply(a) and r.kind == "DCDC":
                    through.setdefault(b, q); switch.add(a)
        named = lambda key: next((n for n in [*nets, *through] if r.given.get(key) and n.split("/")[-1] == r.given[key].split("/")[-1]), None)
        vout = _f(r.get("BW_Vout"))
        pool = [n for n in [*through, *nets] if n not in switch and supply(n)]
        out = named("BW_OutNet")
        if not out and vout:
            out = next((n for n in pool if v_of(n) and abs(v_of(n) - vout) < 0.03 * vout), None)
        if not out and vout and len(through) == 1 and "BW_Vout" in r.given:
            out = next(iter(through))
        if not out:
            missing.append((f"Which supply {c.ref} makes", c.ref, "Part data: Output voltage, or BW_OutNet"))
            continue
        area = lambda n: sum(p.shape.area for p in c.pads if p.net == n)
        src = named("BW_InNet") or max((n for n in pool if n != out), key=lambda n: (v_of(n) or 0, n in nets, area(n)), default=None)
        if not src:
            missing.append((f"Where {c.ref} takes its power from", c.ref, "Part data: BW_InNet"))
            continue
        if out in fed:
            notes.append(f"{c.ref} also feeds {out}. Only the first source of a supply is used.")
            continue
        v_in = v_of(src) or _f(r.given.get("BW_Vin"))
        volts.setdefault(src, v_in)
        if volts[src] is None:
            volts[src] = v_in
        kind = "ldo" if r.kind == "LDO" else "boost" if v_in and v_in < (vout or v_of(out) or 0) else "buck"
        guess = [k for k in ("BW_Vout", "BW_Efficiency") if k in r.guess and not (k == "BW_Vout" and rail_volts(out))]
        q = through.get(out) if out not in nets else None
        feed(Element(c.ref, kind, src, out, q.ref if q else c.ref, through[src].ref if src in through and src not in nets else c.ref,
                     eff=(_f(r.get("BW_Efficiency")) or 0) / 100 or None if r.kind == "DCDC" else None, imax=number(c, "BW_MaxCurrent"),
                     zout=_scaled(c, "BW_OutR", 1e-3), lout=_scaled(c, "BW_OutL", 1e-9), guess=guess), vout or v_of(out))

    # 3. parts that pass a supply on
    links = []
    for r in rows.values():
        c = r.component
        if r.kind not in PASS or len(c.nets) != 2 or set(c.nets) & (gnd | switch) or any(e.out_ref == c.ref and e.kind != "input" for e in elements):
            continue
        ohm = value_of(c, "R")[0] if r.kind == "R" else _f(r.get("BW_DCR")) if r.kind in ("FB", "L") else (_f(r.get("BW_ContactR")) or 0) * 1e-3
        if r.kind == "R" and (ohm is None or ohm > SMALL_R):
            continue
        links.append((c, ohm))

    def spread():
        again = True
        while again:
            again = False
            for c, ohm in links:
                a, b = c.nets
                if (a in fed) == (b in fed):
                    continue
                a, b = (a, b) if a in fed else (b, a)
                if ohm is None:
                    missing.append((f"DC resistance of {c.ref}", c.ref, "Part data: Winding resistance"))
                feed(Element(c.ref, "pass", a, b, c.ref, c.ref, r=ohm or 0.0), volts.get(a))
                again = True

    spread()

    # 4. what the chips draw
    drawn, asked = [], parse_marks(loads)
    done = set()
    for name, amps in asked.items():
        pads = _pads(board, name)
        nets = list(dict.fromkeys(p.net for p in pads if p.net in fed or supply(p.net)))
        if len(nets) != 1 and amps is not None:
            raise ValueError(f"{name} is not on a supply" if not nets else f"{name} is on {', '.join(nets)}. Name the pad instead, for example {pads[0].name}=0.1")
        done.add(pads[0].ref)
        if amps is None:
            missing.append((f"Current of {name}", pads[0].ref, "Type it under Chip currents, or in Part data"))
        elif amps > 0:
            drawn.append((pads[0].ref, nets[0], amps))
    makers = {e.ref for e in elements if e.kind != "input"}
    for ref, r in rows.items():
        if ref in done or ref in makers or r.kind in ("LDO", "DCDC"):
            continue
        several = re.findall(r"(\S+?)=(\d*\.?\d+)", r.given.get("BW_RailCurrents", ""))
        for net, amps in several:
            full = next((n for n in r.component.nets if net in (n, n.split("/")[-1])), None)
            if not full:
                raise ValueError(f"BW_RailCurrents of {ref} names {net}, but the part has no pad on that net")
            drawn.append((ref, full, float(amps)))
        if several or r.kind != "IC":
            continue
        nets = [n for n in r.component.nets if n in fed or supply(n)]
        if not nets:
            continue
        amps = _f(r.given.get("BW_Current"))
        if amps is None:
            missing.append((f"Current of {ref}", ref, "Part data: Current through the part"))
            continue
        vdd = _f(r.get("BW_Vdd"))
        fit = [n for n in nets if v_of(n) and vdd and abs(v_of(n) - vdd) < 0.03 * vdd] or nets
        if len(fit) > 1:
            missing.append((f"How {ref} shares its current between {', '.join(fit)}", ref, "Part data: BW_RailCurrents"))
            continue
        if amps > 0:
            drawn.append((ref, fit[0], amps))

    # 5. supplies in use that nothing feeds yet: a connector or battery on the net, or behind a fuse or bead
    needed = [e.src for e in elements if e.src] + [n for _, n, _ in drawn]
    needed += [n for r in rows.values() if r.kind == "IC" for n in r.component.nets if supply(n)]
    entry = {}
    for r in rows.values():
        if r.kind in ("CONN", "BAT"):
            for p in r.component.pads:
                if p.net:
                    entry.setdefault(p.net, p)
    for net in dict.fromkeys(needed):
        if net in fed:
            continue
        seen, queue = {net}, [net]
        while queue and queue[0] not in entry:
            n = queue.pop(0)
            for c, _ in links:
                if n in c.nets:
                    o = next(m for m in c.nets if m != n)
                    if o not in seen and o not in fed:
                        seen.add(o); queue.append(o)
        if queue:
            p = entry[queue[0]]
            v = v_of(p.net) or volts.get(net)
            feed(Element(p.ref, "input", "", p.net, p.ref, p.ref, pad=p.name), v)
            spread()
        else:
            missing.append((f"What feeds {net}", "", "Type the pad and its voltage under Power comes in at"))
    # a coil or bead that leads nowhere useful, such as back to a switching node
    used = {n for _, n, _ in drawn}
    while dead := [e for e in elements if e.kind == "pass" and e.dst not in used and not supply_name(e.dst) and not any(q.src == e.dst for q in elements)]:
        for e in dead:
            elements.remove(e); fed.discard(e.dst); volts.pop(e.dst, None)
            missing = [m for m in missing if m[0] != f"DC resistance of {e.ref}"]
    for net in dict.fromkeys(n for _, n, _ in drawn if n not in fed):
        notes.append(f"{', '.join(dict.fromkeys(r for r, n, _ in drawn if n == net))} on {net} is left out, because nothing feeds {net} yet. "
                     "Type a pad on it and its voltage under Power comes in at.")
    drawn = [d for d in drawn if d[1] in fed]
    for e in elements:
        if e.kind == "input" and volts.get(e.dst) is None:
            missing.append((f"Voltage of {e.dst}", e.ref, f"Type {e.pad}=VOLTS under Power comes in at"))
    return Tree(volts, elements, drawn, list(dict.fromkeys(missing)), notes)


def _f(text):
    try:
        return float(str(text).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _scaled(c, name, k):
    v = number(c, name)
    return None if v is None else v * k


def suggest(board, own=None):
    """Starting text for the two inputs: ('J1.1=5', 'U2=?')."""
    t = build(board, own=own)
    into = ", ".join(f"{e.pad}={t.volts[e.dst]:g}" if t.volts.get(e.dst) else f"{e.pad}=?" for e in t.elements if e.kind == "input")
    chips = [ref for what, ref, _ in t.missing if what.startswith("Current of")]
    gnd, ask = grounds(board), []
    for ref in chips:                               # one entry per supply when a chip has several
        first = {}
        for p in board.pads:
            if p.ref == ref and p.net not in gnd and (p.net in t.volts or RAIL.search(p.net)):
                first.setdefault(p.net, p.name)
        ask += [ref] if len(first) < 2 else first.values()
    return into, ", ".join(f"{a}=?" for a in ask[:12])


def fields(board, tree: Tree, own=None):
    """The tree and the capacitor data as the fields KiSI reads."""
    regs, loads, out = {}, {}, []
    name = lambda n: quoted(n) + (f"@{tree.volts[n]:g}V" if tree.volts.get(n) else "")
    for i, e in enumerate(tree.elements):
        if e.kind == "input":
            text = f"{name(e.dst)} input"
        else:
            text = f"{name(e.src)} > {name(e.dst)} {e.kind}"
            if e.kind == "pass":
                text += f" r={e.r:g}"
            if e.eff:
                text += f" {e.eff * 100:g}%"
            if e.imax:
                text += f" imax={e.imax:g}A"
            if e.zout is not None:
                text += f" zout={e.zout:g}"
            if e.lout is not None:
                text += f" lout={e.lout:g}"
            if e.out_ref != e.ref:
                text += f" out={e.out_ref}"
            if e.in_ref != e.ref:
                text += f" in={e.in_ref}"
        regs.setdefault(e.ref, []).append((text, e))
    add = lambda ref, key, value, source: out.append({"ref": ref, "name": key, "value": value, "source": source})
    for ref, items in regs.items():
        many = len(items) > 1
        add(ref, "PI_REG", "; ".join(t + (f" id={ref}-{k}" if many else "") for k, (t, _) in enumerate(items)),
            GUESSED if any(e.guess for _, e in items) else ASSUMED)
    for ref, net, amps in tree.loads:
        loads.setdefault(ref, {}).setdefault(net, 0.0)
        loads[ref][net] += amps
    for ref, nets in loads.items():
        add(ref, "PI_LOAD", ", ".join(f"{quoted(n)}={a:g}A" for n, a in nets.items()), ASSUMED)
    for r in review(board, own):
        c, bits = r.component, []
        if r.kind == "C":
            for key, k, unit in (("BW_ESR", "esr", 1), ("BW_ESL", "esl", 1e-9), ("BW_VoltageRating", "rated", 1)):
                v = number(c, key)
                if v is not None:
                    bits.append(f"{k}={v * unit:g}" + ("V" if k == "rated" else ""))
            bits += [r.given["BW_Dielectric"].strip()] if r.given.get("BW_Dielectric") else []
            if bits:
                add(c.ref, "PI_CAP", " ".join(bits), ASSUMED)
        elif r.kind in ("FB", "L"):
            dcr, z, sat, value = number(c, "BW_DCR"), number(c, "BW_Z100M"), number(c, "BW_SatCurrent"), value_of(c, "L")[0]
            if r.kind == "FB" and z:
                bits.append(f"z100={z:g}")
            if r.kind == "L" and value:
                bits.append(f"l={value:g}")
            if bits:
                bits += [f"rdc={dcr:g}"] if dcr is not None else []
                bits += [f"{'irated' if r.kind == 'FB' else 'isat'}={sat:g}A"] if sat else []
                add(c.ref, "PI_SERIES", " ".join(bits), ASSUMED)
    return out
