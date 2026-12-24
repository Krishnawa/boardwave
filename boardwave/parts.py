"""What each part on the board is, the KiCad fields that describe it, and the heat it makes.

TYPES is the one list of field names. The app's table, the thermal and filter tools and
docs/kicad-fields.md are all made from it.
"""
from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class PartField:
    name: str
    label: str
    unit: str = ""
    example: str = ""
    need: str = ""          # "heat", "filter" or "power": the result that cannot be worked out without it


def _f(name, label, unit="", example="", need=""):
    return PartField("BW_" + name, label, unit, example, need)


COMMON = [
    _f("Type", "What the part is. Always wins over BoardWave's own guess", "", "CMC"),
    _f("Value", "Resistance, capacitance or inductance, when KiCad's Value field holds a part number", "", "15uH"),
    _f("Power", "Heat the part makes. When this is filled in, the other heat fields are not needed", "W", "0.5"),
    _f("RthJA", "Thermal resistance, junction to air", "°C/W", "62"),
    _f("RthJC", "Thermal resistance, junction to case or pad", "°C/W", "1.5"),
    _f("TjMax", "Highest allowed junction temperature", "°C", "150"),
]
_I = lambda need="heat": _f("Current", "Current through the part", "A", "1.2", need)
_REG = [_f("InNet", "Net it takes power from, when BoardWave picks the wrong one", "", "VIN"),
        _f("OutNet", "Net it feeds, when BoardWave picks the wrong one", "", "+3V3"),
        _f("MaxCurrent", "Highest output current it is made for", "A", "1"),
        _f("OutR", "Output resistance, for the supply impedance", "mΩ", "5"),
        _f("OutL", "Output inductance, for the supply impedance", "nH", "20")]

TYPES = {
    "R": ("Resistor", [_I(), _f("Voltage", "Voltage across it, instead of the current", "V", "5", "heat"),
                       _f("PowerRating", "Rated power", "W", "0.1")]),
    "C": ("Capacitor", [_f("ESR", "Series resistance", "Ω", "0.01"), _f("ESL", "Series inductance", "nH", "0.5"),
                        _f("RippleCurrent", "Ripple current", "A", "0.8"), _f("VoltageRating", "Rated voltage", "V", "25"),
                        _f("Dielectric", "Ceramic type. X5R and X7R lose capacitance with voltage", "", "X7R")]),
    "L": ("Inductor", [_I(), _f("DCR", "Winding resistance", "Ω", "0.05", "heat"),
                       _f("SatCurrent", "Saturation current", "A", "3"), _f("Cpar", "Stray capacitance", "pF", "5")]),
    "FB": ("Ferrite bead", [_I(), _f("DCR", "Winding resistance", "Ω", "0.1", "heat"),
                            _f("Z100M", "Impedance at 100 MHz", "Ω", "600", "filter"),
                            _f("SatCurrent", "Rated current", "A", "1")]),
    "CMC": ("Common mode choke", [_f("Lcm", "Common mode inductance of each winding", "µH", "1000", "filter"),
                                  _f("Lleak", "Leakage inductance, through both windings in series", "µH", "8", "filter"),
                                  _f("K", "Coupling factor, instead of the leakage", "0 to 1", "0.996", "filter"),
                                  _f("Windings", "Which pads each winding joins, when BoardWave can't tell", "", "1-4 2-3"),
                                  _f("DCR", "Resistance of each winding", "Ω", "0.04"),
                                  _f("Cpar", "Stray capacitance of each winding", "pF", "10"), _I(),
                                  _f("SParam", "The maker's 4-port S-parameter file, instead of the values above", "", "choke.s4p")]),
    "D": ("Diode", [_I(), _f("Vf", "Forward voltage", "V", "0.45", "heat")]),
    "LED": ("LED", [_I(), _f("Vf", "Forward voltage", "V", "2.1", "heat")]),
    "BJT": ("Bipolar transistor", [_I(), _f("VceSat", "Saturation voltage", "V", "0.2", "heat")]),
    "MOSFET": ("MOSFET", [_I(), _f("RdsOn", "On-resistance", "mΩ", "28", "heat"), _f("Duty", "Share of the time it is on", "0 to 1", "0.5"),
                          _f("Vds", "Voltage it switches", "V", "12"), _f("FreqSw", "Switching frequency", "kHz", "100"),
                          _f("RiseTime", "Turn-on time", "ns", "20"), _f("FallTime", "Turn-off time", "ns", "15")]),
    "LDO": ("Linear regulator", [_f("Vin", "Input voltage", "V", "5", "heat"), _f("Vout", "Output voltage", "V", "3.3", "heat"), _I(), *_REG]),
    "DCDC": ("Switching regulator", [_f("Vout", "Output voltage", "V", "3.3", "heat"), _I(),
                                     _f("Efficiency", "Efficiency", "%", "90", "heat"), *_REG]),
    "IC": ("Processor or logic IC", [_f("Vdd", "Supply voltage", "V", "3.3", "heat"), _I(),
                                     _f("RailCurrents", "Current from each supply, for a chip with several", "A", "+3V3=0.5 +1V8=0.2"),
                                     _f("RiseTime", "Output rise time", "ns", "1"), _f("DriverZ", "Output impedance", "Ω", "25")]),
    "OPTO": ("Optocoupler", [_I(), _f("Vf", "Forward voltage of the LED", "V", "1.2", "heat")]),
    "XTAL": ("Crystal or oscillator", [_f("Freq", "Frequency", "MHz", "25"), _f("RiseTime", "Output rise time", "ns", "2")]),
    "CONN": ("Connector", [_f("Supply", "Supply that enters the board here, and its voltage", "V", "VIN=12", "power"), _I(), _f("ContactR", "Contact resistance", "mΩ", "20", "heat")]),
    "FUSE": ("Fuse", [_I(), _f("ContactR", "Cold resistance", "mΩ", "50", "heat")]),
    "SW": ("Switch or relay contact", [_I(), _f("ContactR", "Contact resistance", "mΩ", "50", "heat")]),
    "XFMR": ("Transformer", [_I(), _f("DCR", "Winding resistance", "Ω", "0.2", "heat")]),
    "BAT": ("Battery", [_f("Supply", "Supply the battery feeds, and its voltage", "V", "VBAT=3.7", "power"), _I(), _f("ESR", "Internal resistance", "Ω", "0.1", "heat")]),
    "NONE": ("Mechanical or no heat", []),
}
TYPE_NAMES = {k: v[0] for k, v in TYPES.items()}
FIELD = {f.name: f for f in [*COMMON, *(f for _, fs in TYPES.values() for f in fs)]}


def fields_for(kind):
    return TYPES[kind][1] + COMMON[1:]


# ---- settings -----------------------------------------------------------

def settings_file():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "boardwave" / "settings.json"


def load_settings():
    try:
        return json.loads(settings_file().read_text())
    except (OSError, ValueError):
        return {}


def save_settings(**new):
    f = settings_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({**load_settings(), **new}, indent=1))


# ---- which type ---------------------------------------------------------

PREFIX = {"R": "R", "RN": "R", "RV": "R", "RS": "R", "C": "C", "CP": "C", "L": "L", "FB": "FB", "CMC": "CMC", "D": "D", "ZD": "D", "TVS": "D",
          "LED": "LED", "Q": "MOSFET", "M": "MOSFET", "U": "IC", "IC": "IC", "Y": "XTAL", "X": "XTAL", "J": "CONN", "P": "CONN",
          "CN": "CONN", "CON": "CONN", "F": "FUSE", "SW": "SW", "S": "SW", "K": "SW", "T": "XFMR", "TR": "XFMR", "BT": "BAT", "BAT": "BAT",
          "H": "NONE", "MH": "NONE", "TP": "NONE", "FID": "NONE", "G": "NONE", "NT": "NONE", "JP": "NONE", "AE": "NONE", "ANT": "NONE",
          "LOGO": "NONE", "KIBUZZARD-": "NONE", "MOUSE-BITE-": "NONE"}
WORDS = [("CMC", r"common.?mode|\bcmc\b|choke_cm|cm_choke|l_commonmode"), ("OPTO", r"opto.?(coupler|isolator)|\b(el|pc|ltv|tlp)8?1[78]"),
         ("FB", r"ferrite"), ("LED", r"\bled[_ :]|led_smd|\bled\b|ws28\d\d|sk68\d\d"),
         ("MOSFET", r"mosfet|\b[np]mos\b|\b(ao\d{4}|irf|irl|si\d{4}|bss\d|2n700|dm[npg]\d|csd\d|fd[nsm]\d|ntr\d|sqj|buk\d)"),
         ("BJT", r"bipolar|\b[np][np][np] transistor|\b(2n[23]9|2n2222|mmbt|bc[85]\d\d|bcx|s[s]?[89]0[15]\d|pmbt)"),
         ("LDO", r"\bldo\b|linear.?(voltage.?)?regulator|low.?dropout|\b(ams1117|l[dm]1117|ncp1117|ap2112|ap7\d{3}|mcp17\d\d|xc62\d\d|tlv7\d|tps7\d|lp29\d|lp59|ht73|me62|rt90|78[lm]?\d\d|lm317|spx3819)"),
         ("DCDC", r"\bbuck\b|\bboost\b|step.?(down|up)|switching.?regulator|dc.?dc|\b(lm25[79]\d|lm267\d|mp\d{4}|mt3608|ap63\d|xl\d{4}|tps5\d|tps6[1-3]|sy8\d{3})"),
         ("XFMR", r"transformer"), ("XTAL", r"crystal|oscillator"), ("FUSE", r"\bfuse|polyfuse")]


def prefix_of(ref):
    return re.sub(r"\d.*", "", ref).upper()


def detect(c, own=None):
    """(type, sure, reason). own: the user's prefix table, {"LF": "CMC"}."""
    said = c.props.get("BW_Type", "").strip()
    if said:
        for k, name in TYPE_NAMES.items():
            if said.upper() == k or said.lower() == name.lower():
                return k, True, "BW_Type"
    pre = prefix_of(c.ref)
    own = load_settings().get("prefixes", {}) if own is None else own
    if pre in own and own[pre] in TYPES:
        return own[pre], True, f"your prefix {pre}"
    if len(c.pads) < 2 or pre == "" or not c.nets:
        return "NONE", True, "no connections"
    text = " ".join([c.value, c.footprint, c.about, c.props.get("Description", ""), c.props.get("ki_description", "")]).lower()
    by_word = next(((k, m[0]) for k, w in WORDS if (m := re.search(w, text))), None)
    base = PREFIX.get(pre)
    if by_word and by_word[0] == "CMC":
        return "CMC", len(c.nets) == 4, f"'{by_word[1]}' in its name"
    if len(c.pads) == 4 and len(c.nets) == 4 and (pre in ("LF", "FL", "CM", "CH", "EMI") or base == "L"):
        return "CMC", False, "four pads on four nets"
    allowed = {"MOSFET": ("MOSFET", "BJT"), "IC": ("LDO", "DCDC", "OPTO", "IC", "MOSFET"), "D": ("LED",), "L": ("FB",), None: tuple(TYPES)}
    if by_word and by_word[0] in allowed.get(base, ()):
        return by_word[0], True, f"'{by_word[1].strip()}' in its name"
    if base == "MOSFET":
        return "MOSFET", False, f"prefix {pre}, could also be bipolar"
    if base:
        return base, True, f"prefix {pre}"
    return "IC" if len(c.pads) > 3 else "NONE", False, "not recognised"


# ---- values -------------------------------------------------------------

_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0, "r": 1.0, "k": 1e3, "M": 1e6, "meg": 1e6}


def parse_quantity(text, kind):
    """Ohms, farads or henries from a KiCad value such as 4u7, 49.9R, 22K, 15uH. None when it is something else."""
    text = (text or "").strip().replace(",", ".").replace("Ω", "R").replace("Ω", "R")
    scale, unit = {"R": ("[rRkKmM]|[mM]eg", "(?:ohms?)?"), "C": ("[pnuµμm]", "[fF]?"), "L": ("[pnuµμm]", "[hH]")}[kind]
    m = re.match(rf"(\d+(?:\.\d+)?)\s*({scale})?(\d*)\s*{unit}(?![A-Za-z0-9-])", text) if kind != "L" else (
        re.match(rf"(\d+(?:\.\d+)?)\s*({scale})?(\d*)\s*{unit}(?![A-Za-z0-9-])", text)
        or re.match(r"(\d+(?:\.\d+)?)\s*([nuµμ])(\d*)(?![A-Za-z0-9-])", text))
    if not m or (kind == "C" and not m[2]):
        return None
    number = m[1] + ("." + m[3] if m[3] and "." not in m[1] else "")
    s = m[2] or ""
    s = s.lower() if s not in ("M", "m") else s
    return float(number) * _MULT[s]


def value_of(c, kind=None):
    """(value in SI units, guessed) from BW_Value, then Value, then a code inside a part number."""
    kind = {"FB": "L"}.get(kind or detect(c)[0], kind or detect(c)[0])
    if kind not in ("R", "C", "L"):
        return None, False
    for text in (c.props.get("BW_Value"), c.value):
        v = parse_quantity(text, kind)
        if v is not None:
            return v, False
    m = re.search(r"[-_ ](\d\d)(\d)[KMNJ]\b", c.value)          # 150M in a part number: 15 with no zeros, in µH
    if kind == "L" and m:
        return int(m[1]) * 10 ** int(m[2]) * 1e-6, True
    return None, False


def number(c, name, default=None):
    """A BW_ field as a number, in the unit the field list gives."""
    text = str(c.props.get(name, "")).strip().replace(",", ".")
    m = re.match(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", text)
    return float(m[0]) if m else default


def rail_volts(net):
    """'+3V3' -> 3.3, '+12V' -> 12, else None."""
    m = re.search(r"(?<![\w])\+?(\d+)V(\d+)\b", net, re.I) or re.search(r"(?<![\w.])\+?(\d+(?:\.\d+)?)V\b()", net, re.I)
    return float(f"{m[1]}.{m[2]}" if m[2] else m[1]) if m else None


# ---- estimates ----------------------------------------------------------

#           size: rated power W, junction to air, junction to pad (typical figures)
CHIP = {"01005": (0.03, 900, 200), "0201": (0.05, 700, 150), "0402": (0.0625, 450, 90), "0603": (0.1, 300, 60), "0805": (0.125, 220, 40),
        "1206": (0.25, 160, 30), "1210": (0.5, 120, 22), "1812": (0.75, 100, 18), "2010": (0.75, 90, 18), "2512": (1.0, 65, 14)}
#           name in the footprint: junction to air, junction to case
PACKAGE = [(r"sot-?223", 65, 12), (r"sot-?89", 100, 20), (r"sot-?23", 250, 75), (r"sot-?323|sc-?70", 350, 120), (r"to-?220", 62, 1.5),
           (r"to-?252|dpak", 60, 3), (r"to-?263|d2pak", 45, 1.5), (r"to-?247", 40, 0.7), (r"to-?92", 200, 80),
           (r"d_smc", 60, 12), (r"d_smb", 75, 18), (r"d_sma", 90, 25), (r"sod-?123", 200, 60), (r"sod-?[35]23", 350, 120),
           (r"do-?41", 65, 20), (r"do-?201", 40, 12), (r"soic-?8|so-?8|sop-?8", 110, 40), (r"soic|sop", 80, 25), (r"tssop|msop|vssop", 120, 35),
           (r"powerpak|pdfn|son-8", 50, 2), (r"qfn|dfn|son", 45, 8), (r"qfp", 55, 15), (r"bga", 35, 8), (r"dip", 85, 35), (r"wroom|module", 25, 8)]


def chip_size(footprint):
    m = re.search(r"_(01005|0201|0402|0603|0805|1206|1210|1812|2010|2512)(?=_|$)", footprint)
    return m[1] if m else None


def estimate(c, kind):
    """{field: text} that can be guessed from the package, the value and the net names. Never currents or RDS on."""
    out, size, fp = {}, chip_size(c.footprint), c.footprint.lower()
    if kind == "NONE":
        return out
    ja = jc = None
    if size:
        rated, ja, jc = CHIP[size]
        if kind == "R":
            out["BW_PowerRating"] = f"{rated:g}"
    elif kind == "R" and "axial" in fp:
        ja, jc = 180, 60
        out["BW_PowerRating"] = next((w for k, w in (("din0204", "0.125"), ("din0207", "0.25"), ("din0309", "0.5"), ("din0411", "1")) if k in fp), "0.25")
    else:
        ja, jc = next(((a, b) for k, a, b in PACKAGE if re.search(k, fp)), (None, None))
    if ja and kind not in ("C", "CONN", "XTAL"):
        out["BW_RthJA"], out["BW_RthJC"] = f"{ja:g}", f"{jc:g}"
    if kind not in ("C", "CONN", "XTAL"):
        out["BW_TjMax"] = {"R": "155", "L": "125", "FB": "125", "CMC": "125", "FUSE": "85", "LED": "110", "OPTO": "110", "IC": "125",
                           "LDO": "125", "DCDC": "125", "BAT": "60", "SW": "85", "XFMR": "130"}.get(kind, "150")
    text = f"{c.value} {c.footprint} {c.about}".lower()
    rails = [v for n in c.nets if (v := rail_volts(n))]
    if kind == "C":
        esl = {"0201": 0.25, "0402": 0.35, "0603": 0.5, "0805": 0.6, "1206": 0.9, "1210": 0.9}.get(size)
        value = value_of(c, "C")[0]
        lytic = "cp_" in fp or "elec" in fp
        if value:
            esr = max(0.5 * (22e-6 / value) ** 0.5, 0.02) if lytic else max(0.005, 0.02 * (1e-7 / value) ** 0.5)
            out["BW_ESR"] = f"{esr:.2g}"
        out["BW_ESL"] = f"{esl or (5 if lytic else 2):g}"
    elif kind == "D":
        zener = re.search(r"tvs|zener|\bsm[abc]\d*[jf]\d|p6ke|bzx|esd", text)
        if not zener:                       # a clamp carries no steady current, so its forward voltage says nothing
            out["BW_Vf"] = "0.45" if re.search(r"schottky|\bss\d\d|\bsk\d\d|bat\d|mbr|1n58", text) else "0.9"
    elif kind == "LED":
        out["BW_Vf"] = "3.1" if re.search(r"blue|white|green|ws28", text) else "2"
    elif kind == "OPTO":
        out["BW_Vf"] = "1.2"
    elif kind == "BJT":
        out["BW_VceSat"] = "0.2"
    elif kind == "LDO":
        m = re.search(r"-(\d)\.?(\d)\b|-(\d+)(?:\.0)?v?\b", c.value)
        vout = (float(f"{m[1]}.{m[2]}") if m[1] else float(m[3])) if m else min(rails, default=None)
        if vout:
            out["BW_Vout"] = f"{vout:g}"
        if rails and (not vout or max(rails) > vout):
            out["BW_Vin"] = f"{max(rails):g}"
    elif kind == "DCDC":
        out["BW_Efficiency"] = "88"
        if rails:
            out["BW_Vout"] = f"{min(rails):g}"
    elif kind == "IC" and rails:
        out["BW_Vdd"] = f"{min(rails):g}"
    elif kind == "XTAL":
        m = re.search(r"(\d+(?:\.\d+)?)\s*(m|k)hz", text)
        if m:
            out["BW_Freq"] = f"{float(m[1]) * (1 if m[2] == 'm' else 1e-3):g}"
    known = {f.name for f in fields_for(kind)}
    return {k: v for k, v in out.items() if k in known}


@dataclass
class Row:
    """One part in the table: what it is, what KiCad says and what BoardWave guesses."""
    component: object
    kind: str
    sure: bool
    why: str
    given: dict             # from KiCad, or typed in the app
    guess: dict             # estimates for fields that are still empty

    def get(self, name):
        return self.given.get(name) or self.guess.get(name, "")

    def missing(self):
        """Fields the heat calculation needs and nobody has filled in."""
        return heat(self)[1]


def review(board, own=None):
    out = []
    for c in board.components:
        kind, sure, why = detect(c, own)
        given = {k: v for k, v in c.props.items() if k.startswith("BW_") and str(v).strip()}
        guess = {k: v for k, v in estimate(c, kind).items() if k not in given}
        out.append(Row(c, kind, sure, why, given, guess))
    return out


# ---- heat ---------------------------------------------------------------

def heat(row):
    """(watts or None, [missing fields], how it was worked out)."""
    def v(name):
        text = str(row.get("BW_" + name)).replace(",", ".")
        try:
            return float(text)
        except ValueError:
            return None
    if v("Power") is not None:
        return v("Power"), [], "BW_Power"
    k, i = row.kind, v("Current")
    need = lambda *names: ["BW_" + n for n in names if v(n) is None]

    def with_(names, fn, how):
        gone = need(*names)
        return (None, gone, "") if gone else (fn(), [], how)
    if k == "R":
        r = value_of(row.component, "R")[0]
        if r is None:
            return None, ["BW_Value"], ""
        if i is not None:
            return i * i * r, [], "I²R"
        if v("Voltage") is not None and r > 0:
            return v("Voltage") ** 2 / r, [], "V²/R"
        return None, ["BW_Current"], ""
    if k == "C":
        a = v("RippleCurrent")
        return (a * a * v("ESR"), [], "ripple² × ESR") if a and v("ESR") is not None else (0.0, [], "no ripple given")
    if k in ("L", "FB", "XFMR"):
        return with_(("Current", "DCR"), lambda: i * i * v("DCR"), "I² × DCR")
    if k == "CMC":
        return with_(("Current", "DCR"), lambda: 2 * i * i * v("DCR"), "I² × DCR in both windings")
    if k in ("D", "LED", "OPTO"):
        return with_(("Current", "Vf"), lambda: i * v("Vf"), "I × Vf")
    if k == "BJT":
        return with_(("Current", "VceSat"), lambda: i * v("VceSat"), "I × VceSat")
    if k == "MOSFET":
        def mos():
            p = i * i * v("RdsOn") * 1e-3 * (1.0 if v("Duty") is None else v("Duty"))
            if v("Vds") and v("FreqSw"):
                p += 0.5 * v("Vds") * i * ((v("RiseTime") or 20) + (v("FallTime") or 20)) * 1e-9 * v("FreqSw") * 1e3
            return p
        return with_(("Current", "RdsOn"), mos, "I² × RDS on" + (" + switching" if v("Vds") and v("FreqSw") else ""))
    if k == "LDO":
        return with_(("Vin", "Vout", "Current"), lambda: max(v("Vin") - v("Vout"), 0) * i, "(Vin − Vout) × I")
    if k == "DCDC":
        return with_(("Vout", "Current", "Efficiency"), lambda: v("Vout") * i * (100 / min(max(v("Efficiency"), 1), 100) - 1), "output power × (1/efficiency − 1)")
    if k == "IC":
        return with_(("Vdd", "Current"), lambda: v("Vdd") * i, "Vdd × I")
    if k in ("CONN", "FUSE", "SW"):
        return with_(("Current", "ContactR"), lambda: i * i * v("ContactR") * 1e-3, "I² × resistance")
    if k == "BAT":
        return with_(("Current", "ESR"), lambda: i * i * v("ESR"), "I² × resistance")
    return 0.0, [], "no heat"


def over_rating(row, watts):
    rated = row.get("BW_PowerRating")
    if row.kind != "R" or not watts or not rated or not math.isfinite(watts):
        return None
    return watts / float(rated) if float(rated) > 0 else None


# ---- the page in the repository -------------------------------------------

def fields_page():
    head = """# KiCad fields BoardWave reads

Add these fields to a symbol in KiCad (**Edit Symbol Fields**, or **Tools > Bulk Edit Symbol Fields** for many at once), then run **Tools > Update PCB from Schematic** with *Update footprint fields* ticked. BoardWave reads them from the board file. You can also press **Part data** in BoardWave, which fills in most of this for you.

- Type only the number, always in the unit shown. `28`, not `28 mΩ`.
- Resistance, capacitance and inductance come from KiCad's normal **Value** field.
- If you know how much heat a part makes, fill in `BW_Power` and skip its other heat fields.
- **Needed for** says which result can't be worked out without the field. Everything else is optional.

This page is made from `boardwave/parts.py`. Change the names there, then run `python tools/fields_page.py`.

## Fields for any part

| Field | Meaning | Unit | Example |
|---|---|---|---|
"""
    rows = [f"| `{f.name}` | {f.label} | {f.unit} | `{f.example}` |" for f in COMMON]
    out = head + "\n".join(rows) + "\n\n## Fields by type\n"
    use = {"heat": "heat", "filter": "filter graph", "power": "power tree", "": ""}
    for k, (name, fs) in TYPES.items():
        if not fs:
            continue
        note = {"R": "\nOne of `BW_Current` and `BW_Voltage` is enough.\n",
                "CMC": "\nThe filter graph needs `BW_Lcm` with either `BW_Lleak` or `BW_K`, or an S-parameter file on its own. "
                       "BoardWave works out the leakage from K and the other way round: leakage = 2 × Lcm × (1 − K).\n"}.get(k, "")
        out += f"\n### {name} (`BW_Type` = `{k}`)\n{note}\n| Field | Meaning | Unit | Example | Needed for |\n|---|---|---|---|---|\n"
        out += "\n".join(f"| `{f.name}` | {f.label} | {f.unit} | `{f.example}` | {use[f.need]} |" for f in fs) + "\n"
    own = ", ".join(f"`{k}`" for k in TYPES)
    return out + f"""
## How BoardWave knows what a part is

1. `BW_Type` on the part. It takes one of {own}.
2. Your own designator prefixes, set under **Part data > My prefixes**. For example `LF` = common mode choke. They apply to every board.
3. Words in the value, footprint and description, such as *common mode* or *AMS1117*.
4. The pads: an `L` part with four pads on four nets is taken as a common mode choke.
5. The designator: `R`, `C`, `L`, `FB`, `D`, `LED`, `Q`, `U`, `J`, `F`, `Y` and so on.

When it isn't sure, the Part data table marks the type so you can correct it.
"""
