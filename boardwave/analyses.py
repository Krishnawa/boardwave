"""The list of analyses with their inputs. The app builds its forms from this, and so does the command line."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import (antenna, checks, dip, emission, export, filters, fullwave, integrity, live, power, powertree, report, signal, thermal, tline,
               transient, tryfix)
from .board import RAIL
from .netpath import end_pads
from .parts import detect


@dataclass
class Field:
    key: str
    label: str
    kind: str               # net, pad, anypad, layer, number, choice, text, component, place
    default: object = None
    unit: str = ""
    choices: list = field(default_factory=list)
    of: str = ""            # for pads: the net field they belong to
    tip: str = ""


@dataclass
class Analysis:
    key: str
    name: str
    group: str
    fields: list
    run: Callable           # (board, values, context) -> Result
    about: str = ""
    slow: bool = False
    needs_board: bool = True


@dataclass
class Context:
    folder: Path
    say: Callable = lambda line: None


def parse_loads(text):
    """'U2.8=1.0, U2.7=0.5' -> {'U2.8': 1.0, 'U2.7': 0.5}"""
    out = {}
    for part in re.split(r"[,;\s]+", text.strip()):
        if not part:
            continue
        if "=" not in part:
            raise ValueError(f"Write it as NAME=NUMBER, for example U2.8=0.5. Could not read '{part}'")
        k, v = part.split("=", 1)
        try:
            out[k] = float(v)
        except ValueError:
            raise ValueError(f"'{v}' is not a number") from None
    return out


def parse_places(text):
    """'12.5,30 14,31' -> [(12.5, -30.0), (14.0, -31.0)]. Typed as KiCad shows them, returned with y up."""
    nums = re.findall(r"-?\d+(?:\.\d+)?", text)
    if len(nums) % 2:
        raise ValueError(f"Write places as x,y pairs in mm, for example 12.5,30. Could not read '{text}'")
    return [(float(x), -float(y)) for x, y in zip(nums[::2], nums[1::2])]


def num(key, label, default, unit="", tip=""):
    return Field(key, label, "number", default, unit, tip=tip)


NET = Field("net", "Net", "net", tip="Click a track in the 2D view to pick its net")
ENDS = [Field("start", "From pad", "pad", of="net"), Field("end", "To pad", "pad", of="net")]
RISE = num("rise", "Rise time", 0.5, "ns", "10 to 90 %, from the driver datasheet")
SWING = num("swing", "Signal swing", 3.3, "V")
TERM = [num("zs", "Driver impedance", 50, "Ω"), num("zl", "Load impedance", 50, "Ω", "Use 1e6 for a high-impedance input")]


def _dc(b, v, c):
    loads = parse_loads(v["loads"])
    ret = parse_loads(v["ret_loads"]) if v["ret_loads"].strip() else None
    return power.dc_drop(b, v["net"], v["start"], loads, v["volts"], v["ground"] if ret else None,
                         v["ret_source"] or None, ret, v["temp"])


def _pad_xy(b, name):
    p = b.find_pad(name)
    return p.x, p.y


def _pdn(b, v, c):
    caps = power.find_capacitors(b, v["net"], v["ground"])
    off = {r.strip() for r in v["skip"].split(",") if r.strip()}
    for q in caps:
        q["on"] = q["ref"] not in off
    for ref, val in re.findall(r"(\w+)=([\w.µ]+)", v["change"]):
        for q in caps:
            if q["ref"] == ref:
                q["C"] = power.parse_value(val) or q["C"]
    return power.pdn(b, v["net"], v["ground"], _pad_xy(b, v["end"]), _pad_xy(b, v["start"]), caps,
                     v["volts"], v["ripple"] / 100, v["step"])


def _full(b, v, c):
    nets = [(v["net"], v["start"], v["end"])]
    if v["net2"]:
        nets.append((v["net2"], *end_pads(b, v["net2"])))
    return fullwave.run_board(b, nets, c.folder, c.say, fmax=v["fmax"] * 1e9, f_show=v["fshow"] * 1e9,
                              margin=v["margin"], near_height=v["height"])


def _ant(b, v, c):
    kw = dict(er=v["er"], h=v["h"], tand=v["tand"])
    if v["mode"] == "Sizes only":
        a = antenna.design(v["kind"], v["f0"] * 1e9, **kw)
        from .result import Result
        return Result(f"{a.kind} antenna", [(k, f"{x:.2f} mm") for k, x in a.dims.items()],
                      warnings=[a.note, "These are textbook sizes. Run the simulation before you order boards."],
                      data={"antenna": a})
    return antenna.tune(v["kind"], v["f0"] * 1e9, c.folder, c.say, rounds=3 if v["mode"] == "Simulate and tune" else 1, **kw)[1]


FEED = [Field("inputs", "Power comes in at", "text", "", tip="PAD=VOLTS, for example J1.1=5. Replace each ? with the voltage"),
        Field("loads", "Chip currents", "text", "", tip="CHIP=AMPS, for example U2=0.5, or U2.8=0.5 for one of its supplies. Adds to the currents in Part data. Replace each ?")]


ALL = [
    Analysis("missing", "Missing data", "Whole board", FEED,
             lambda b, v, c: integrity.missing_data(b, c.folder, v["inputs"], v["loads"], c.say),
             "What the board file doesn't say yet, how much it matters, where to find it and where to enter it. Start here."),
    Analysis("report", "Power and signal report", "Whole board",
             [*FEED, num("target", "Target, single tracks", 50, "Ω"), num("pair", "Target, pairs", 90, "Ω", "Between the two lines, for pairs whose name points to no standard"),
              num("limit", "Allowed drop", 3, "%"), num("ripple", "Allowed dip", 5, "%"), num("share", "Current step", 50, "%", "How much of its current a chip switches at once"),
              num("rise", "Rise time", 0.5, "ns", "10 to 90 %, of the fastest signals"), num("chips", "Chips to check for dips", 4, "", "Those with the most current come first")],
             lambda b, v, c: report.report(b, c.folder, v["inputs"], v["loads"], v["target"], v["pair"], v["limit"], v["ripple"], v["share"] / 100, v["rise"] * 1e-9, int(v["chips"]), c.say),
             "Runs all the checks of this group at once and lists the worst problems first. Save results stores it as a page to print or send.", slow=True),
    Analysis("allimpedance", "Impedance of every track", "Whole board",
             [num("target", "Target, single tracks", 50, "Ω", "0 leaves them out"), num("pair", "Target, pairs", 90, "Ω", "Between the two lines. 90 for USB, 100 for Ethernet, HDMI and LVDS, 85 for PCIe. 0 leaves them out"),
              Field("own", "Targets of your own", "text", "", tip="NET=OHMS, for example CLK=60, ETH_*=100. Wins over the two above"),
              num("tol", "Tolerance", 10, "%"), num("shortest", "Leave out nets under", 5, "mm")],
             lambda b, v, c: integrity.board_impedance(b, c.folder, v["target"], v["pair"], v["own"], v["tol"], v["shortest"], say=c.say),
             "Colours every signal track by how far it is from its target impedance, and lists the worst nets first.", slow=True),
    Analysis("pairs", "Differential pairs", "Whole board",
             [Field("net", "Pair", "net", "", choices=["all"], tip="Either net of a pair. Pairs are found by their names: _P and _N, + and -, DP and DN"),
              num("target", "Target", 90, "Ω", "Between the two lines. 90 for USB, 100 for Ethernet, HDMI and LVDS, 85 for PCIe"), num("tol", "Tolerance", 10, "%"),
              num("skew", "Allowed skew", 20, "ps", "How much later one line may arrive. Take it from the interface's standard"),
              num("rate", "Data rate", 0.48, "Gbit/s", "0.48 is USB 2.0. The loss is given at half of this")],
             lambda b, v, c: integrity.differential(b, c.folder, v["net"], v["target"], v["tol"], v["skew"], v["rate"], say=c.say),
             "Impedance, length difference, skew and loss of each pair, and where the difference is made.", slow=True),
    Analysis("interfaces", "Interface check", "Whole board",
             [Field("net", "Net", "net", "", choices=["all"]), Field("standard", "Standard", "choice", "by name", choices=["by name", *checks.STANDARDS], tip="by name reads it from the net or class name"),
              Field("own", "Standards by net", "text", "", tip="NET=STANDARD, for example USB_D*=usb2, CAM_*=mipi_dphy. Wins over the names")],
             lambda b, v, c: checks.interfaces(b, c.folder, v["net"], v["standard"], v["own"], say=c.say),
             "USB, PCIe, DDR, HDMI, Ethernet, LVDS and MIPI against the limits of their standard, through series parts from chip to chip.", slow=True),
    Analysis("returns", "Return path check", "Whole board",
             [Field("net", "Net", "net", "", choices=["all"]), RISE, num("reach", "Ground via within", 0, "mm", "0 works it out from the rise time")],
             lambda b, v, c: checks.return_path(b, v["net"], v["reach"], v["rise"] * 1e-9),
             "Finds signals that cross a gap in their plane, or change layers without a ground via nearby."),
    Analysis("vias", "Vias and their stubs", "Whole board", [Field("net", "Net", "net", "", choices=["all"]), RISE],
             lambda b, v, c: checks.via_check(b, v["net"], v["rise"] * 1e-9),
             "The unused end of every signal via, the frequency it swallows, and the nearest ground via."),
    Analysis("tree", "Power tree", "Whole board", FEED,
             lambda b, v, c: integrity.power_tree(b, c.folder, v["inputs"], v["loads"], c.say),
             "Who feeds whom, from the input through the regulators to each chip, with the current and the losses."),
    Analysis("rails", "Voltage drop on all supplies", "Whole board",
             [*FEED, num("limit", "Allowed drop", 3, "%"), num("temp", "Copper temperature", 25, "°C")],
             lambda b, v, c: integrity.all_rails(b, c.folder, v["inputs"], v["loads"], v["limit"], v["temp"], c.say),
             "The voltage every chip really gets, through beads, fuses and coils, and the vias that carry too much.", slow=True),
    Analysis("chip", "Supply impedance at a chip", "Whole board",
             [Field("component", "Chip", "component"), Field("rail", "Supply", "net", "", choices=["auto"]), *FEED,
              num("ripple", "Allowed ripple", 5, "%"), num("step", "Current step", 0.5, "A", "How much more the chip suddenly draws"),
              num("rout", "Regulator resistance", 0, "mΩ", "0 uses the part data, or a typical 2 mΩ"), num("lout", "Regulator inductance", 0, "nH", "0 uses the part data, or a typical 20 nH")],
             lambda b, v, c: integrity.chip_supply(b, c.folder, v["component"], v["rail"], v["inputs"], v["loads"], v["ripple"], v["step"], v["rout"], v["lout"], c.say),
             "Which capacitors help this chip most, where its supply is weak, and what to add. Works without copper planes too.", slow=True),
    Analysis("tryfix", "Try a fix", "Whole board",
             [Field("changes", "Changes", "text", "", tip=tryfix.HELP),
              Field("compare", "Compare", "choice", "Supply at a chip", choices=["Supply at a chip", "Signal on a net"]),
              Field("component", "Chip", "component"), Field("rail", "Supply", "net", "", choices=["auto"]), *FEED, num("step", "Current step", 0.5, "A", "How much more the chip suddenly draws"),
              num("ripple", "Allowed dip", 5, "%"), Field("net", "Net", "net"), RISE],
             lambda b, v, c: tryfix.try_fix(b, c.folder, v["changes"], v["compare"], v["component"], v["rail"], v["net"], v["inputs"], v["loads"], v["step"], v["ripple"], v["rise"] * 1e-9, c.say),
             "Move, add or remove a capacitor, add a via or change a track width on a copy of the board, and see before and after.", slow=True),
    Analysis("impedance", "Trace impedance", "Signals",
             [Field("layer", "Layer", "layer"), num("width", "Trace width", 0.2, "mm"),
              num("target", "Wanted impedance", 50, "Ω"), num("fmax", "Up to", 6, "GHz"),
              num("gap", "Gap to ground beside it", 0, "mm", "0 when there is no copper pour next to the trace")],
             lambda b, v, c: tline.impedance_report(b, v["layer"], v["width"], v["fmax"] * 1e9, v["target"], v["gap"] or None),
             "Impedance and loss over frequency for a trace width, with its electric field."),
    Analysis("live", "Live trace impedance", "Signals",
             [NET, *ENDS, num("target", "Wanted impedance", 50, "Ω"),
              num("width", "Try width", 0, "mm", "Trace width. Starts at the one on the board"), num("gap", "Try gap", 0, "mm", "Gap to the ground copper beside the trace"),
              num("height", "Try height", 0, "mm", "Height above the reference plane")],
             lambda b, v, c: live.live_impedance(b, v["net"], v["start"], v["end"], v["width"], v["gap"], v["height"], v["target"]),
             "A real trace coloured by its impedance, with its electric field. Move the sliders to try other sizes."),
    Analysis("delay", "Wave propagation and delay", "Signals", [NET, *ENDS, RISE, SWING, *TERM],
             lambda b, v, c: signal.propagation(b, v["net"], v["start"], v["end"], v["rise"] * 1e-9, v["swing"], v["zs"], v["zl"]),
             "An edge travelling along the net, with reflections."),
    Analysis("tdr", "TDR impedance", "Signals",
             [NET, *ENDS, num("rise", "Step edge", 35, "ps", "Shorter edges resolve smaller features"),
              num("zref", "Instrument impedance", 50, "Ω"), num("zl", "Load impedance", 50, "Ω")],
             lambda b, v, c: signal.tdr(b, v["net"], v["start"], v["end"], v["rise"] * 1e-12, v["zref"], v["zl"]),
             "Impedance at each point along the net, plus S-parameters."),
    Analysis("reflect", "Reflections (openEMS)", "Signals",
             [NET, *ENDS, num("zs", "Driver impedance", 50, "Ω"), num("zl", "Load impedance", 1e6, "Ω", "1e6 is an input pin, 50 a matched end"),
              num("fmax", "Highest frequency", 6, "GHz"), num("margin", "Board around the net", 4, "mm")],
             lambda b, v, c: live.reflections(b, v["net"], v["start"], v["end"], c.folder, c.say, v["zs"], v["zl"], v["fmax"] * 1e9, v["margin"]),
             "Watch the wave run along a trace and bounce back, and see where and why it does.", slow=True),
    Analysis("eye", "Eye diagram", "Signals",
             [NET, *ENDS, num("rate", "Data rate", 0.48, "Gbit/s"), num("rise", "Rise time", 0.5, "ns", "10 to 90 %. Must be shorter than a bit"), num("swing", "Signal swing", 0.4, "V", "Per line, before the driver's resistance"),
              num("zs", "Driver impedance", 45, "Ω", "Per line"), num("zl", "Receiver resistance", 45, "Ω", "Per line. 1e6 for an input without termination"), num("pf", "Receiver capacitance", 1.5, "pF", "Per line")],
             lambda b, v, c: transient.eye(b, c.folder, v["net"], v["start"], v["end"], v["rate"] * 1e9, v["rise"] * 1e-9, v["swing"], v["zs"], v["zl"], v["pf"], c.say),
             "Whether the bits can still be read where they arrive. A net with a partner is worked out as a pair, over its whole way.", slow=True),
    Analysis("termination", "Termination helper", "Signals",
             [NET, *ENDS, num("rdrv", "Driver impedance", 25, "Ω", "Output resistance, from the datasheet or an IBIS file"), RISE, SWING, num("zl", "Receiver resistance", 1e6, "Ω"), num("pf", "Receiver capacitance", 5, "pF"),
              Field("ibis", "IBIS file", "text", "", tip="Path of the chip's .ibs file. Add ::MODEL for one output, for example /home/me/mcu.ibs::PIO_8MA. Wins over the values above")],
             lambda b, v, c: transient.termination(b, v["net"], v["start"], v["end"], v["rdrv"], v["rise"] * 1e-9, v["swing"], v["zl"], v["pf"], v["ibis"]),
             "Suggests a resistor for a net that rings, and shows the signal before and after."),
    Analysis("export", "Export to SPICE and Touchstone", "Signals",
             [Field("net", "Net", "net"), *ENDS, Field("more", "More nets", "text", "", tip="Other nets to export too, with commas between them. They run between their two farthest pads"), num("fmax", "Up to", 10, "GHz")],
             lambda b, v, c: export.export(b, c.folder, ", ".join([v["net"], *filter(None, [v["more"].strip(" ,")])]), v["start"], v["end"], v["fmax"] * 1e9, c.say),
             "Files of real nets for ngspice, LTspice, Xyce and RF programs. Press Save results to store them.", slow=True),
    Analysis("crosstalk", "Crosstalk map", "Signals",
             [Field("aggressor", "Aggressor", "net", "", choices=["any"]), Field("victim", "Victim", "net", "", choices=["any"]), RISE, SWING],
             lambda b, v, c: signal.crosstalk(b, v["aggressor"] or None, v["victim"] or None, v["rise"] * 1e-9, v["swing"]),
             "Coupling between parallel tracks. Leave both nets on 'any' to check the whole board."),
    Analysis("dc", "DC drop and current density", "Power",
             [Field("net", "Supply net", "net"), Field("start", "Source pad", "pad", of="net"),
              Field("loads", "Loads", "text", "", tip="PAD=AMPS, for example U2.8=0.5, U2.7=0.5"),
              num("volts", "Supply voltage", 3.3, "V"), num("temp", "Copper temperature", 25, "°C"),
              Field("ground", "Return net", "net"), Field("ret_source", "Return source pad", "pad", of="ground"),
              Field("ret_loads", "Return loads", "text", "", tip="Leave empty to skip the return path")],
             _dc, "Voltage and current density on every copper layer, with the resistance of the path."),
    Analysis("pdn", "Supply impedance and capacitors", "Power",
             [Field("net", "Supply net", "net"), Field("ground", "Ground net", "net"),
              Field("start", "Regulator pad", "pad", of="net"), Field("end", "Load pad", "pad", of="net"),
              num("volts", "Supply voltage", 3.3, "V"), num("ripple", "Allowed ripple", 5, "%"),
              num("step", "Load step", 1, "A"), Field("skip", "Leave out", "text", "", tip="Capacitors to remove, for example C3, C6"),
              Field("change", "Change values", "text", "", tip="For example C1=1uF, C4=22uF")],
             _pdn, "Impedance the load sees, with every capacitor on the board and the planes."),
    Analysis("dip", "Supply dip over time", "Power",
             [Field("component", "Chip", "component"), Field("rail", "Supply", "net", "", choices=["auto"]), *FEED,
              num("step", "Current step", 0.5, "A", "How much more the chip suddenly draws"), num("rise", "Within", 10, "ns"), num("limit", "Allowed dip", 5, "%"),
              num("rout", "Regulator resistance", 0, "mΩ", "0 uses the part data, or a typical 2 mΩ"), num("lout", "Regulator inductance", 0, "nH", "0 uses the part data, or a typical 20 nH"),
              num("die", "Chip's own capacitance", 0, "nF", "From the datasheet, if it is given")],
             lambda b, v, c: dip.supply_dip(b, c.folder, v["component"], v["rail"], v["inputs"], v["loads"], v["step"], v["rise"] * 1e-9, v["limit"], v["rout"], v["lout"], v["die"], c.say),
             "How far a chip's supply falls when it suddenly draws current, and which capacitor helps when.", slow=True),
    Analysis("boardfilter", "Filter on the board", "Power",
             [Field("start", "Power comes in at", "anypad"), Field("ret1", "Its return pad", "anypad", "", choices=["auto"]),
              Field("end", "Power is used at", "anypad"), Field("ret2", "Its return pad", "anypad", "", choices=["auto"]),
              num("rs", "Source impedance", 50, "Ω", "50 is the usual test value. A real supply is lower"), num("rl", "Load impedance", 50, "Ω"),
              Field("change", "Try values", "text", "", tip="For example C1=1uF LF1.Lcm=1000 LF1.K=0.996")],
             lambda b, v, c: filters.board_filter(b, v["start"], v["end"], v["ret1"] or None, v["ret2"] or None, v["rs"], v["rl"], values=v["change"]),
             "Attenuation of the real filter between two pads: its parts, tracks and vias. A choke gets a common mode graph as well."),
    Analysis("filter", "Filter calculator", "Power",
             [Field("kind", "Type", "choice", "CLC", choices=["C", "LC", "CLC"]), num("C", "Capacitance", 100, "nF"),
              num("L", "Inductance", 1, "µH"), num("esr", "Capacitor ESR", 20, "mΩ"), num("esl", "Capacitor ESL", 0.6, "nH"),
              num("dcr", "Inductor resistance", 0.1, "Ω"), num("cpar", "Inductor stray capacitance", 2, "pF"),
              num("rs", "Source impedance", 50, "Ω"), num("rl", "Load impedance", 50, "Ω")],
             lambda b, v, c: power.filter_response(v["kind"], v["C"] * 1e-9, v["L"] * 1e-6, v["esr"] * 1e-3, v["esl"] * 1e-9,
                                                   v["dcr"], v["cpar"] * 1e-12, v["rs"], v["rl"]),
             "Attenuation of a filter with real part parasitics.", needs_board=False),
    Analysis("bounce", "Ground bounce", "Power",
             [Field("component", "Chip", "component"), Field("ground", "Ground net", "net"),
              num("outputs", "Outputs switching together", 8), num("load", "Load per output", 15, "pF"),
              num("volts", "Supply voltage", 3.3, "V"), num("ron", "Output resistance", 25, "Ω"),
              num("rise", "Edge time", 1, "ns"), num("lpkg", "Package inductance per pin", 3, "nH"),
              Field("extra", "Try more vias at", "place", "", tip="Places as x,y in mm. Press the pick button and click the board to add one")],
             lambda b, v, c: power.ground_bounce(b, v["component"], v["ground"], int(v["outputs"]), v["load"] * 1e-12, v["volts"],
                                                 v["ron"], v["rise"] * 1e-9, v["lpkg"] * 1e-9,
                                                 parse_places(v["extra"])),
             "How far the chip's ground lifts when many outputs switch low together. Try an extra via to see it improve."),
    Analysis("thermal", "Heat and temperature", "Power",
             [num("ambient", "Air temperature", 25, "°C"), Field("air", "Cooling", "choice", "Still air", choices=list(thermal.AIR)),
              Field("heat", "Heat by hand", "text", "", tip="PART=WATTS, for example U1=0.5, Q1=1.2. Wins over the part data")],
             lambda b, v, c: thermal.thermal(b, v["ambient"], v["air"], parse_loads(v["heat"])),
             "How heat spreads from the parts through the copper, and how hot each part gets. Uses the part data."),
    Analysis("nearfield", "Near field and emissions", "Fields",
             [NET, *ENDS, num("clock", "Clock frequency", 50, "MHz"), num("rise", "Rise time", 1, "ns"), SWING,
              num("zs", "Driver impedance", 50, "Ω"), num("zl", "Load impedance", 1e6, "Ω"),
              num("height", "Height above board", 1, "mm"), num("freq", "Frequency to show", 0, "MHz", "0 picks the one closest to the limit")],
             lambda b, v, c: emission.near_field(b, v["net"], v["start"], v["end"], v["freq"] * 1e6 or None, v["clock"] * 1e6,
                                                 v["rise"] * 1e-9, v["swing"], v["zs"], v["zl"], v["height"]),
             "E-field and H-field above a clock net, and its radiated estimate against CISPR 32."),
    Analysis("fullwave", "Full wave (openEMS)", "Fields",
             [NET, *ENDS, Field("net2", "Second net", "net", "", choices=["none"], tip="Adds crosstalk ports"),
              num("fmax", "Highest frequency", 6, "GHz"), num("fshow", "Field maps at", 3, "GHz"),
              num("height", "Near-field height", 1, "mm"), num("margin", "Board around the net", 5, "mm")],
             _full, "Maxwell's equations on the area around the net. The wave shows live while it runs.", slow=True),
    Analysis("antenna", "Antenna design (openEMS)", "Fields",
             [Field("kind", "Type", "choice", "Patch", choices=list(antenna.KINDS)), num("f0", "Frequency", 2.45, "GHz"),
              num("er", "Board εr", 4.3), num("h", "Board thickness", 1.6, "mm"), num("tand", "Loss tangent", 0.02),
              Field("mode", "Do", "choice", "Simulate and tune", choices=["Sizes only", "Simulate once", "Simulate and tune"])],
             _ant, "Sizes, match, gain and pattern, then a KiCad footprint.", slow=True, needs_board=False),
]
BY_KEY = {a.key: a for a in ALL}


def defaults(a: Analysis, board):
    """Sensible starting values taken from the board."""
    out = {}
    sig = board.signal_nets() if board else []
    gnd = board.guess_ground() if board else ""
    supply = ""
    if board:
        rails = [n for n in board.nets if n != gnd and RAIL.search(n)]
        rails = [n for n in rails if n in board.plane_nets] or rails or [n for n in board.plane_nets if n != gnd]
        supply = max(rails, key=lambda n: len(board.pads_of(n)), default="")
    for f in a.fields:
        v = f.default
        if board and f.kind == "net" and v is None:
            v = gnd if f.key == "ground" else supply if a.group == "Power" else next(
                (n for n in sig if len(board.pads_of(n)) >= 2), "")
        elif board and f.kind == "layer":
            v = board.copper[0].name
        elif board and f.kind == "component":
            on = [c for c in board.components if any(p.net == gnd for p in c.pads)]
            v = max(on, key=lambda c: len(c.pads)).ref if on else ""
        out[f.key] = v
    if board:
        if any(f.key == "inputs" for f in a.fields):
            try:
                out["inputs"], out["loads"] = powertree.suggest(board)
            except ValueError:
                pass                        # wrong part data: running the tool says what is wrong
        if a.key in ("chip", "dip", "tryfix"):
            chips = [c for c in board.components if detect(c)[0] == "IC" and any(RAIL.search(n) for n in c.nets)]
            out["component"] = max(chips, key=lambda c: len(c.pads)).ref if chips else out["component"]
        if a.key == "tryfix":
            out["changes"] = tryfix.example(board, out["component"])
        if a.key == "boardfilter":
            out["start"], out["end"] = filters.default_ends(board)
        for f in a.fields:
            if f.kind == "pad" and out.get(f.of):
                try:
                    out[f.key] = pad_default(board, a, f, out[f.of])
                except ValueError:
                    out[f.key] = ""
        if a.key == "dc" and out.get("net"):
            load = pad_default(board, a, Field("end", "", "pad"), out["net"])
            out["loads"] = f"{load}=0.5" if load and load != out["start"] else ""
    return {k: "" if v is None else v for k, v in out.items()}


def pad_default(board, a, f, net):
    pads = board.pads_of(net)
    if not pads:
        return ""
    if a.key == "termination" and len(pads) > 1:
        return transient.driver_first(board, net)[0 if f.key == "start" else 1]
    if a.group == "Power":
        # the usual sources: a connector for an input rail, else the inductor or the regulator
        first = ("J", "P") if re.search("vin|vbus|vbat", net, re.I) else ("L", "U")
        rank = lambda p: next((i for i, r in enumerate(first) if p.ref.startswith(r)), 9)
        big = sorted(pads, key=lambda p: (rank(p), -p.shape.area, p.name))
        if f.key == "end":
            chips = [p for p in pads if p.ref.startswith(("U", "IC"))]
            far = max(chips or pads, key=lambda p: (p.x - big[0].x) ** 2 + (p.y - big[0].y) ** 2)
            return far.name
        return big[0].name
    return end_pads(board, net)[0 if f.key == "start" else 1]
