"""Whole-board signal checks: vias with their unused ends, return paths, and interfaces against their standard."""
from __future__ import annotations

import fnmatch
import math
import re
from collections import defaultdict

import numpy as np
import shapely

from .board import Board
from .integrity import BY, find_pairs, place
from .kisi import ASSUMED, Project
from .powertree import grounds
from .result import LineMap, PathMap, Result, eng
from .vias import NEAR, barrel, connected_layers, ground_vias, resonance

AT = lambda x, y: f"({x:.1f}, {-y:.1f})"       # as KiCad shows it, y down


def _nets(board, net):
    nets = [net] if net else board.signal_nets()
    if not nets:
        raise ValueError("This board has no routed signal nets")
    return nets


def _spots(title, unit, board, spots, vmax=2.0):
    """Places as short posts on the board: [(x, y, value, text)]."""
    top = board.thickness
    return PathMap(title, unit, np.array([((x, y, top), (x, y, top + 1.2)) for x, y, *_ in spots], float).reshape(-1, 2, 3),
                   np.array([s[2] for s in spots], float), np.full(len(spots), 0.45), cmap="autumn", vmin=0.0, vmax=vmax,
                   marks=[(x, y, text) for x, y, _, text in spots[:25]])


# ---- vias --------------------------------------------------------------

def via_check(board: Board, net="", rise=0.5e-9) -> Result:
    """Every signal via: its unused end, its size as a line, and how close the next ground via is."""
    if rise <= 0:
        raise ValueError("Rise time must be above 0")
    knee = 0.35 / rise
    rows, spots, unused, layers = [], [], 0, connected_layers(board, _nets(board, net))
    for v, on in layers:
        if len(on) < 2:
            unused += 1
            continue
        b = barrel(board, v, on[0], on[-1])
        stub = max(b.before, b.after)
        f = resonance(b, stub)
        length = abs(board.layer(on[0]).z0 - board.layer(on[-1]).z0)
        long = f < 3 * knee
        rows.append((0 if long else 1, f, b, v, [v.net, AT(v.x, v.y), f"{on[0]} to {on[-1]}", f"{length:.2f}", f"{stub:.2f}" if stub > 0.02 else "none",
                     eng(f, "Hz") if math.isfinite(f) else "", f"{b.L * 1e9:.2f}", f"{b.zc:.0f}", f"{b.ground:.1f}" if math.isfinite(b.ground) else "none",
                     "Stub too long" if long else "OK"]))
        if long:
            spots.append((v.x, v.y, f / knee, v.net.split("/")[-1]))
    if not rows:
        raise ValueError(f"{'This net has' if net else 'The signal nets have'} no via that joins two layers")
    rows.sort(key=lambda r: (r[0], r[1]))
    bad = [r for r in rows if r[0] == 0]
    res = Result("Vias and their stubs")
    res.summary = [("Signal vias checked", str(len(rows))), ("Stub too long for this edge", str(len(bad))),
                   ("Highest frequency in the edge", eng(knee, "Hz")),
                   ("Lowest stub resonance", eng(rows[0][1], "Hz") if math.isfinite(rows[0][1]) else "no stubs")]
    res.table = (["Net", "At (mm)", "Used between", "Used (mm)", "Unused end (mm)", "Resonates at", "Inductance (nH)", "Impedance (Ω)", "Ground via at (mm)", "Verdict"],
                 [r[4] for r in rows[:400]])
    fr = np.array([min(r[1], 1e12) for r in rows])
    pts = np.array([((r[3].x, r[3].y, board.layer(r[3].layers[-1]).z0), (r[3].x, r[3].y, board.layer(r[3].layers[0]).z1 + 0.5)) for r in rows], float)
    res.maps = [PathMap("Unused via ends", "mm", pts, np.array([max(r[2].before, r[2].after) for r in rows]), np.array([r[3].size / 2 for r in rows]),
                        vmin=0.0, vmax=max(board.thickness, 0.1), marks=[(x, y, t) for x, y, _, t in spots[:20]])]
    if bad:
        res.warnings.append("An unused via end acts like a side branch that swallows the signal at its resonance. Move the signal to a layer further down, "
                            "use a shorter via, or have the unused end drilled out (back-drilling).")
    if unused:
        res.warnings.append(f"{unused} via{'s do' if unused > 1 else ' does'} not join two layers, so {'they are' if unused > 1 else 'it is'} left out.")
    res.warnings.append("A stub is marked when it resonates below three times the highest frequency in the edge (0.35 / rise time). "
                        "TDR, delay and the other line tools now include these stubs and the ground vias nearby.")
    res.data = {"rows": rows, "resonance": fr, "bad": [(r[3].net, r[3].x, r[3].y, max(r[2].before, r[2].after), r[1]) for r in bad]}
    return res


# ---- return path ---------------------------------------------------------

def _planes(board):
    """{layer: [(net, prepared polygon)]} of the poured areas."""
    out = defaultdict(list)
    for net, layer, poly in board.zones:
        if net in board.plane_nets:
            grown = shapely.buffer(poly, 0)
            out[layer].append((net, grown))
    return out


def _net_at(planes, layer, x, y):
    """Which net is poured there, tolerating the clearance hole of a via."""
    from shapely.geometry import Point
    p = Point(x, y)
    best = min(((poly.distance(p), net) for net, poly in planes.get(layer, ())), default=(math.inf, ""))
    return best[1] if best[0] < 1.0 else ""


def _reference(board, x, y, layer):
    """(layer, height) of the nearest plane, or None."""
    return min((r for r in board.reference(x, y, layer) if r), default=None)


def return_path(board: Board, net="", reach=0.0, rise=0.5e-9, shortest=0.5) -> Result:
    """Where the current that comes back under a signal has to make a detour."""
    from shapely.geometry import Point
    if rise <= 0:
        raise ValueError("Rise time must be above 0")
    nets = _nets(board, net)
    reach = reach or 7.5e9 * rise                           # mm: a twentieth of the edge's length on the board
    planes = _planes(board)
    if not planes:
        raise ValueError("No copper plane was found. Fill the zones in KiCad (press B), save, and load the board again")
    names = [c.name for c in board.copper]
    near = {}
    for i, l in enumerate(names):
        near[l] = [names[j] for j in (i - 1, i + 1) if 0 <= j < len(names) and board.zone_copper[names[j]].area > 0.25 * board.outline.area]
    if not any(near.values()):
        raise ValueError("No layer beside the tracks is a plane, so every return path is open. Pour ground on the layer next to the signals")
    want, issues = set(nets), []
    seg, zz, val, wid = [], [], [], []
    for t in board.tracks:                                  # 1. tracks that leave their plane
        if t.net not in want:
            continue
        n = max(1, math.ceil(t.length / 0.25))
        q = shapely.line_interpolate_point(t.line, np.linspace(0, 1, n + 1), normalized=True)
        xy = shapely.get_coordinates(q)
        mid = (xy[1:] + xy[:-1]) / 2
        if near[t.layer]:
            under = np.any([shapely.contains_xy(board.zone_copper[l], mid[:, 0], mid[:, 1]) for l in near[t.layer]], 0)
        else:
            under = np.zeros(n, bool)
        z = board.layer(t.layer)
        seg += list(zip(xy[:-1].tolist(), xy[1:].tolist())); zz += [z.z1 if t.layer == names[0] else z.z0] * n; wid += [t.width] * n
        val += (~under).astype(float).tolist()
        k = 0
        while k < n:
            e = k
            while e < n and under[e] == under[k]:
                e += 1
            if not under[k]:
                issues.append({"kind": "gap", "net": t.net, "x": mid[(k + e - 1) // 2, 0], "y": mid[(k + e - 1) // 2, 1], "mm": (e - k) * t.length / n, "layer": t.layer, "bare": not near[t.layer]})
            k = e
    issues = _join(issues, shortest)
    gv = ground_vias(board)
    gnd = grounds(board)
    supply_vias = defaultdict(list)
    for v in board.vias:
        if v.net in board.plane_nets:
            supply_vias[v.net].append((v.x, v.y))
    caps = [c for c in board.components if len(c.nets) == 2 and c.ref.upper().startswith("C")]
    checked = 0
    for v, on in connected_layers(board, nets):             # 2. layer changes
        if len(on) < 2:
            continue
        checked += 1
        refs = [_reference(board, v.x, v.y, l) or _near_reference(board, v, l) for l in (on[0], on[-1])]
        if None in refs:
            continue                                        # the gap check has already named this place
        (_, a), (_, b) = refs
        if a == b:
            continue                                        # both layers use the two faces of one plane
        na, nb = _net_at(planes, a, v.x, v.y), _net_at(planes, b, v.x, v.y)
        if na == nb:
            pts = gv if na in gnd else np.array(supply_vias[na]).reshape(-1, 2)
            d = float(np.hypot(pts[:, 0] - v.x, pts[:, 1] - v.y).min()) if len(pts) else math.inf
            if d > reach:
                issues.append({"kind": "via", "net": v.net, "x": v.x, "y": v.y, "mm": d, "layer": f"{on[0]} to {on[-1]}", "planes": (na, nb)})
        else:
            d = min((math.dist((c.x, c.y), (v.x, v.y)) for c in caps if set(c.nets) == {na, nb}), default=math.inf)
            if d > reach:
                issues.append({"kind": "change", "net": v.net, "x": v.x, "y": v.y, "mm": d, "layer": f"{on[0]} to {on[-1]}", "planes": (na, nb)})
    rank = {"gap": 0, "change": 1, "via": 2}
    issues.sort(key=lambda i: (rank[i["kind"]], -(i["mm"] if math.isfinite(i["mm"]) else 1e3)))
    far = lambda d: f"{d:.1f} mm away" if math.isfinite(d) else "missing"

    def words(i):
        x = AT(i["x"], i["y"])
        if i["kind"] == "gap":
            return [i["net"], "No plane beside the track" if i["bare"] else "Crosses a gap in the plane", x, i["layer"], f"{i['mm']:.1f} mm long", "Route around the gap, or close it"
                    if not i["bare"] else "Pour ground on the next layer"]
        if i["kind"] == "via":
            return [i["net"], f"Changes layer, next {i['planes'][0]} via is {far(i['mm'])}", x, i["layer"], "", f"Add a {i['planes'][0]} via beside it"]
        return [i["net"], f"Changes from {i['planes'][0]} to {i['planes'][1]}, joining capacitor is {far(i['mm'])}", x, i["layer"], "", "Add a capacitor between the two planes beside it"]
    val = np.array(val)
    res = Result("Return path check")
    count = lambda k: sum(i["kind"] == k for i in issues)
    res.summary = [("Nets checked", str(len(nets))), ("Places without a plane beside the track", str(count("gap"))), ("Layer changes checked", str(checked)),
                   ("Without a ground via nearby", str(count("via"))), ("Between two different planes", str(count("change"))), ("Nearby means within", f"{reach:.1f} mm")]
    res.table = (["Net", "What", "At (mm)", "Layer", "Size", "What helps"], [words(i) for i in issues[:400]]) if issues else None
    if seg:
        res.maps.append(LineMap("Tracks without a plane beside them", "1 = no plane", np.array(seg, float), np.array(zz), val, np.array(wid), cmap="bluered", vmin=-1.0, vmax=1.0))
    if issues:
        color = {"gap": 0.0, "change": 1.0, "via": 2.0}
        res.maps.insert(0, _spots("Places to fix", "0 = gap, 1 = other plane, 2 = no via", board,
                                  [(i["x"], i["y"], color[i["kind"]], f"{k + 1} {i['net'].split('/')[-1]}") for k, i in enumerate(issues)]))
        res.warnings.append("The current of a fast signal returns in the plane right beside its track. Where that plane stops, the current makes a detour. "
                            "The detour radiates and couples into other signals.")
    else:
        res.warnings.append("Every checked track has a plane beside it, and every layer change has a way back for the current nearby.")
    res.warnings.append("Slow signals, such as buttons and LEDs, don't need this. Nearby is a twentieth of the length the edge takes up on the board, unless you type a distance.")
    res.data = {"issues": issues, "words": [words(i) for i in issues], "reach": reach}
    return res


def _near_reference(board, v, layer):
    """The plane beside a via when the via sits in a clearance hole of it."""
    r = v.size / 2 + 0.6
    return next((q for dx, dy in ((r, 0), (-r, 0), (0, r), (0, -r)) if (q := _reference(board, v.x + dx, v.y + dy, layer))), None)


def _join(issues, shortest):
    """Pieces of one gap on neighbouring track segments become one entry."""
    out = []
    for i in issues:
        j = next((o for o in out if o["net"] == i["net"] and o["layer"] == i["layer"] and math.dist((o["x"], o["y"]), (i["x"], i["y"])) < (o["mm"] + i["mm"]) / 2 + 0.3), None)
        if j is None:
            out.append(dict(i))
            continue
        k = i["mm"] / (i["mm"] + j["mm"])
        j["x"] += (i["x"] - j["x"]) * k; j["y"] += (i["y"] - j["y"]) * k; j["mm"] += i["mm"]
    return [o for o in out if o["mm"] >= shortest]


# ---- interfaces ------------------------------------------------------------

STANDARDS = {"USB 2.0": "usb2", "USB 3.2 Gen 1": "usb3g1", "USB 3.2 Gen 2": "usb3g2", "PCIe 1": "pcie1", "PCIe 2": "pcie2", "PCIe 3": "pcie3", "PCIe 4": "pcie4", "PCIe 5": "pcie5",
             "PCIe clock": "pcie_refclk", "HDMI 2.0": "hdmi20", "Gigabit Ethernet, cable side": "eth_mdi", "RGMII": "rgmii", "SGMII": "sgmii", "LVDS": "lvds", "MIPI D-PHY": "mipi_dphy",
             "DDR3 data": "ddr3_dq", "DDR3 address": "ddr3_ca", "DDR3 clock and strobe": "ddr3_clk", "DDR4 data": "ddr4_dq", "DDR4 address": "ddr4_ca", "DDR4 clock and strobe": "ddr4_clk",
             "DDR5 data": "ddr5_dq", "DDR5 clock and strobe": "ddr5_clk", "Other fast pair, 6.25 Gbit/s": "serdes", "Other pair, 100 Ω": "diff100", "Other single track, 50 Ω": "se50"}
CRITERIA = {"z": "impedance", "eye_h": "eye height", "eye_w": "eye width", "il": "loss", "rl": "reflections", "skew": "skew", "stub": "via stub", "t_flight": "delay"}


# net name -> standard, for boards whose net classes carry no impedance. The first match counts. (what the whole name holds, what the last part holds, pair, standard)
NAMES = [("PCI.?E.*(REF)?CLK|PCI.?E.*REFCLK", "", True, "pcie_refclk"), ("PCI.?E", "TX|RX|PE[TR]", True, "pcie3"), ("", "^SS(TX|RX)|USB3|SSTX|SSRX", True, "usb3g1"),
         ("", r"USB_?D|USB2|^D[PMN+-]$|_D[PM]$|USB.*[+-]$", True, "usb2"), ("HDMI|TMDS", "", True, "hdmi20"), ("", r"^(ETH|MDI|TRD|TP)_?\w*\d", True, "eth_mdi"), ("SGMII", "", True, "sgmii"),
         ("RGMII", "", False, "rgmii"), ("LVDS", "", True, "lvds"), ("MIPI|CSI|DSI", "", True, "mipi_dphy"),
         ("DDR5", "DQS|CK|CLK", True, "ddr5_clk"), ("DDR5", "DQ|^D[QM]|A\\d", False, "ddr5_dq"), ("DDR4", "DQS|CK|CLK", True, "ddr4_clk"), ("DDR4", "DQ|DM", False, "ddr4_dq"),
         ("DDR4", "", False, "ddr4_ca"), ("DDR3", "DQS|CK|CLK", True, "ddr3_clk"), ("DDR3", "DQ|DM", False, "ddr3_dq"), ("DDR3", "", False, "ddr3_ca")]


def _guess(net, pair):
    """The standard a net name points to, or None."""
    return next((std for whole, last, two, std in NAMES if two == pair and re.search(whole, net, re.I) and re.search(last, net.split("/")[-1], re.I)), None)


def _profiles(k):
    return k.ask("profiles")["profiles"]


def interfaces(board: Board, folder, net="", standard="by name", own="", seconds=150, say=None) -> Result:
    """Fast connections against the limits of their standard, from chip to chip through series parts."""
    say = say or (lambda line: None)
    pairs = find_pairs(board)
    mate = {**dict(pairs), **{b: a for a, b in pairs}}
    forced = []                                             # (pattern, standard) as typed
    if standard in STANDARDS:
        if not net:
            raise ValueError("Pick the net this standard belongs to. With all nets, leave the standard on 'by name', or type NET=STANDARD")
        forced += [(n, STANDARDS[standard]) for n in {net, mate.get(net, net)}]
    known = {v: v for v in STANDARDS.values()}
    for part in re.split(r"[,;\s]+", own.strip()):
        if part:
            k, eq, v = part.rpartition("=")
            if not eq or v.lower() not in known:
                raise ValueError(f"'{part}' should look like NET=STANDARD, with one of: {', '.join(known)}")
            forced.append((k, v.lower()))
    with Project(board, folder, say=say) as k:
        profiles = _profiles(k)
        by_id = {p["id"]: p for p in profiles}
        have = set()
        rows = k.ask("crosstalk", "--all", "--formula", "--variant", "default")["rows"]
        for r in rows:
            have |= {r["net"], r.get("partner")}
    classes = {}
    for n in board.signal_nets():
        hit = next((by_id[s] for pat, s in forced if fnmatch.fnmatchcase(n, pat) or fnmatch.fnmatchcase(n.split("/")[-1], pat)), None)
        hit = hit or (None if n in have else by_id.get(_guess(n, n in mate)))
        if hit:
            if hit["signal"] == "diff" and n not in mate:
                raise ValueError(f"{hit['name']} runs on two lines, but no partner of {n} was found by its name")
            c = classes.setdefault(f"BoardWave {hit['id']}", {"nets": [], "target_ohm": hit["z_ohm"], "diff": hit["signal"] == "diff", "profile": hit["id"], "source": ASSUMED})
            c["nets"].append(n)
    if not classes and not have:
        raise ValueError("No net name points to a known interface. Pick a net and its standard, or type for example USB_D*=usb2")
    say("KISI Checking the connections. The first run on a board can take a few minutes")
    with Project(board, folder, classes, say=say) as k:
        out = k.ask("check", "--all", "--max", 400, "--variant", "default", "--field-time", seconds)
        for r in out["rows"]:
            if "lane" not in r:                             # a net with a target that joins no two known parts
                r.update(lane=r["net"], nets=[r["net"]], diff=r["net"] in mate, **{"from": "", "to": ""})
        rows = [r for r in out["rows"] if not net or net in r["nets"] or mate.get(net) in r["nets"]]
        if not rows:
            raise ValueError(f"{net} is not part of a connection between two chips or connectors" if net else "No fast connection between two chips or connectors was found")
        for r in rows:
            r["name"] = by_id.get(r["profile"], {}).get("name", r["profile"])
    order = {"red": 0, "yellow": 1, "green": 2}
    rows.sort(key=lambda r: (order.get(r["status"], 1), r["metrics"]["eye_h"] if r["metrics"]["eye_h"] is not None else 2, r["lane"]))
    word = {"red": "Fail", "yellow": "Look at it", "green": "Pass"}
    f = lambda v, d=1: "" if v is None else f"{v:.{d}f}"
    table, seg, zz, val, wid = [], [], [], [], []
    tracks = defaultdict(list)
    for t in board.tracks:
        tracks[t.net].append(t)
    for r in rows:
        m = r["metrics"]
        why = [CRITERIA.get(c["key"], c["key"]) for c in r["criteria"] if c["status"] in ("red", "yellow")]
        table.append([r["lane"], f"{r['from']} to {r['to']}" if r["from"] else "one net", r["name"], f(m["z_mean"]), f(m["il_nyq_db"], 2), f(m["rl_db"]), f(m["skew_ps"]) if r["diff"] else "",
                      f"{m['eye_h'] * 100:.0f}" if m["eye_h"] is not None else "", word.get(r["status"], r["status"]) + (": " + ", ".join(why) if why else "")])
        for n in {q for a in r["nets"] for q in (a, mate.get(a)) if q and (r["diff"] or q == a)}:
            for t in tracks[n]:
                xy = [p[:2] for p in t.points]
                for a, b in zip(xy, xy[1:]):
                    seg.append((a, b)); zz.append(board.layer(t.layer).z1); val.append(2 - order.get(r["status"], 1)); wid.append(max(t.width, 0.2))
    n = {s: sum(r["status"] == s for r in rows) for s in order}
    res = Result("Interface check")
    res.summary = [("Connections checked", str(len(rows))), ("Pass", str(n["green"])), ("Look at it", str(n["yellow"])), ("Fail", str(n["red"])),
                   ("Standards found", ", ".join(sorted({r["name"].split(" (")[0] for r in rows})))]
    res.table = (["Connection", "From and to", "Standard", "Impedance (Ω)", "Loss at half the data rate (dB)", "Reflections (dB)", "Skew (ps)", "Eye height (%)", "Verdict"], table)
    if seg:
        res.maps = [LineMap("Interface check", "0 = pass, 1 = look, 2 = fail", np.array(seg, float), np.array(zz), np.array(val, float), np.array(wid), cmap="RdYlGn_r", vmin=0.0, vmax=2.0)]
    kept = sorted({r["lane"] for r in rows for pat, std in forced if r["profile"] != std and any(fnmatch.fnmatchcase(n, pat) or fnmatch.fnmatchcase(n.split("/")[-1], pat) for n in r["nets"])})
    if kept:
        res.warnings.append(f"{', '.join(kept[:5])} kept the standard from the .kisi.json file beside the board, not the one chosen here.")
    if any(r["metrics"]["eye_h"] is None for r in rows):
        res.warnings.append("Connections that end at a connector have no eye, because the other half of the link is not on this board.")
    if (out.get("variant") or {}).get("forks_all_fitted"):
        res.warnings.append("The board has places where two alternative parts are both fitted, so some signals see an extra branch. Mark the parts that are not fitted in KiCad.")
    res.warnings.append("This compares the board with the main limits of each standard, plus guide values. It is an early check, not a compliance test. "
                        "The type is taken from the net or class name, so check that it is right. " + BY)
    res.data = {"rows": rows, "kisi": out}
    return res
