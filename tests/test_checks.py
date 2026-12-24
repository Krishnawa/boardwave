"""Vias, return paths, interfaces, eye, termination, supply dip, export, trying a fix, and the report."""
import math
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
from make_pair_board import board_text

from boardwave import checks, dip, export, report, transient, tryfix
from boardwave.board import Via, load_board
from boardwave.kisi import available
from boardwave.netpath import net_path
from boardwave.vias import barrel, resonance, stub_admittance

DEMO = str(Path(__file__).parent.parent / "examples" / "demo_board.kicad_pcb")
kisi = pytest.mark.skipif(not available(), reason="KiSI is not installed")
spice = pytest.mark.skipif(not shutil.which("ngspice"), reason="ngspice is not installed")
FEED = {"inputs": "J1.1=5", "loads": "U2=1, U3=0.1"}


@pytest.fixture(scope="module")
def demo():
    return load_board(DEMO)


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    f = tmp_path_factory.mktemp("pair") / "pair.kicad_pcb"
    f.write_text(board_text())
    return load_board(f)


def ngspice(folder, deck, probe):
    """Runs a circuit and returns (time, voltage)."""
    deck = re.sub(r"\.control.*?\.endc\n", "", deck, flags=re.S)
    (folder / "t.cir").write_text(deck.replace(".end\n", f".control\nrun\nwrdata out.txt {probe}\n.endc\n.end\n"))
    subprocess.run(["ngspice", "-b", "t.cir"], cwd=folder, capture_output=True, timeout=120, check=False)
    return np.loadtxt(folder / "out.txt").T


# ---- vias -------------------------------------------------------------------

def test_a_stub_shorts_the_line_at_a_quarter_wave(demo):
    v = Via("CLK", 30.0, -22.0, 0.6, 0.3, tuple(c.name for c in demo.copper))
    b = barrel(demo, v, demo.copper[0].name, demo.copper[1].name)
    assert b.before == 0 and b.after == pytest.approx(demo.copper[1].z0 - demo.copper[-1].z0)
    f = resonance(b, b.after)
    assert 10e9 < f < 60e9
    y = abs(stub_admittance(b, b.after, np.array([f / 10, f, f * 1.9])))
    assert y[1] > 50 * y[0] and y[1] > 50 * y[2]


def test_a_ground_via_nearby_lowers_the_inductance(demo):
    names = tuple(c.name for c in demo.copper)
    v = next(v for v in demo.vias if v.net == "CLK")
    ends = names[0], names[-1]
    alone = barrel(demo, v, *ends).L
    other = load_board(DEMO)
    other.vias += [Via("GND", v.x + dx, v.y + dy, 0.6, 0.3, names) for dx, dy in ((0.9, 0), (-0.9, 0), (0, 0.9), (0, -0.9))]
    assert barrel(other, v, *ends).L < 0.65 * alone


def test_return_path_finds_the_slot_and_the_lonely_vias(demo):
    got = [(i["kind"], i["net"]) for i in checks.return_path(demo).data["issues"]]
    assert got == [("gap", "SLOT_NET"), ("via", "CLK"), ("via", "CLK")]
    gap = checks.return_path(demo, "SLOT_NET").data["issues"][0]
    assert gap["mm"] == pytest.approx(3.0, abs=0.3) and gap["x"] == pytest.approx(31.4, abs=0.5)
    assert not checks.return_path(demo, "RF_50R").data["issues"]


# ---- interfaces -----------------------------------------------------------------

@kisi
def test_interface_by_name_and_as_chosen(pair, demo, tmp_path):
    r = checks.interfaces(pair, tmp_path)
    assert r.table[1][0][-1] == "Pass" and "USB 2.0" in r.table[1][0][2]
    r = checks.interfaces(pair, tmp_path, "USB_DP", "HDMI 2.0")
    assert r.table[1][0][-1].startswith("Look at it") and "skew" in r.table[1][0][-1]
    with pytest.raises(ValueError, match="No net name"):
        checks.interfaces(demo, tmp_path)
    with pytest.raises(ValueError, match="NET=STANDARD"):
        checks.interfaces(pair, tmp_path, own="USB_DP=usb9")


# ---- eye ------------------------------------------------------------------------

def test_the_test_pattern_holds_every_run_of_seven_bits():
    b = transient.prbs7()
    assert len({tuple(np.roll(b, -k)[:7]) for k in range(127)}) == 127


def test_eye_is_open_when_matched_and_closes_with_a_slow_input(demo, tmp_path):
    k = dict(rate=1e9, rise=0.2e-9, swing=1.0, zs=50, zl=50)
    good = transient.eye(demo, tmp_path, "RF_50R", pf=0.5, **k).data
    bad = transient.eye(demo, tmp_path, "RF_50R", pf=60, **k).data
    assert good["share"] > 0.9 and good["width"] > 0.95 and good["level"] == pytest.approx(0.5, rel=0.05)
    assert bad["share"] < 0.4
    with pytest.raises(ValueError, match="longer than a bit"):
        transient.eye(demo, tmp_path, "RF_50R", rate=5e9, rise=0.5e-9)


def test_the_eye_is_the_same_as_the_worst_of_the_step_answers(demo):
    """A slow bit rate leaves nothing over from the bit before, so the eye is the settled step."""
    path = net_path(demo, "RF_50R")
    e = transient.eye_of(transient.single_line(path), 20e6, 0.5e-9, 1.0, 50, lambda f: transient.load(f, 50, 1))
    assert e["share"] == pytest.approx(1.0, abs=0.01)


@kisi
def test_eye_of_a_pair(pair, tmp_path):
    e = transient.eye(pair, tmp_path, "USB_DN")
    assert e.data["share"] > 0.9 and "USB_DP" in e.summary[0][1]


# ---- termination -------------------------------------------------------------------

def test_series_resistor_stops_the_ringing(demo):
    r = transient.termination(demo, "CLK", "R9.1", "R10.1", rise=0.5e-9)
    c = r.data["cases"]
    assert c["without"]["over"] > 0.2 and c[""]["over"] < 0.05 and c["series"]["over"] < 0.05
    assert abs(r.data["series"] + 25 - r.data["z0"]) < 5
    assert "Keep R9" in r.summary[0][1]
    assert c["end"]["level"] < 0.6 * c["series"]["level"]


def test_standard_resistor_values():
    assert [transient.nearest(v) for v in (25.7, 9.6, 98, 101, 49.2, 330)] == [27, 10, 100, 100, 51, 330]


IBS = """[IBIS Ver] 3.2
[Component] X
[Model] OUT8
Model_type Output
C_comp 4.0pF 3.0pF 5.0pF
[Voltage Range] 3.3V 3.0V 3.6V
[Pulldown]
| V  I(typ) I(min) I(max)
-3.3 -110mA NA NA
0.0 0.0mA NA NA
1.65 55.0mA NA NA
3.3 80mA NA NA
[Pullup]
-3.3 110mA NA NA
0.0 0.0mA NA NA
1.65 -55.0mA NA NA
3.3 -80mA NA NA
[Ramp]
dV/dt_r 1.2/0.6n NA NA
dV/dt_f 1.2/0.9n NA NA
R_load = 50
[Model] IN1
Model_type Input
C_comp 3.0pF NA NA
[End]
"""


def test_ibis_driver(demo, tmp_path):
    f = tmp_path / "x.ibs"
    f.write_text(IBS)
    q = transient.read_ibis(IBS)
    assert q["r"] == pytest.approx(30, rel=0.01) and q["volts"] == 3.3 and q["pf"] == pytest.approx(4)
    assert q["rise"] == pytest.approx(0.8e-9)
    assert transient.termination(demo, "CLK", ibis=f"{f}::OUT8").data["drive"][0] == pytest.approx(30, rel=0.01)
    with pytest.raises(ValueError, match="OUT8"):
        transient.termination(demo, "CLK", ibis=f"{f}::NOPE")


# ---- supply dip ----------------------------------------------------------------------

def test_dip_of_one_resistor_and_coil():
    """Without capacitors the regulator's coil and resistor give V = L dI/dt + R I exactly."""
    t, v, i = dip.solve([("regulator", 0.1, 10e-9, None, 0.0)], 1.0, 100e-9)
    k = np.searchsorted(t, 50e-9)
    assert v[k] == pytest.approx(-(10e-9 / 100e-9 + 0.1 * t[k] / 100e-9), rel=1e-6)
    assert v[-1] == pytest.approx(-0.1, rel=1e-6) and i["regulator"][-1] == pytest.approx(1.0)


@spice
@pytest.mark.parametrize("die", [0.0, 50e-9])
def test_dip_against_ngspice(die, tmp_path):
    parts = [("C1", 0.006, 3.6e-9, 8e-6, 0.0), ("C2", 0.02, 1.2e-9, 90e-9, 0.0), ("regulator", 0.01, 25e-9, None, 0.0)]
    t, v, _ = dip.solve(parts, 0.5, 10e-9, die)
    ts, vs = ngspice(tmp_path, dip.spice_deck(parts, 3.3, 0.5, 10e-9, die, "test"), "v(chip)")
    at = np.array([5e-9, 20e-9, 60e-9, 200e-9, 1e-6, 5e-6, 50e-6])
    assert np.allclose(np.interp(at, t, v), np.interp(at + 10e-9, ts, vs) - 3.3, atol=0.0015)


@kisi
def test_supply_dip_on_a_board(pair, tmp_path):
    r = dip.supply_dip(pair, tmp_path, "U2", **FEED)
    assert r.data["net"] == "+3V3" and 0.05 < r.data["dip"] < 0.2
    assert dip.supply_dip(pair, tmp_path, "U2", die=100, **FEED).data["dip"] < r.data["dip"]
    assert ".tran" in r.files["supply-dip.cir"]


# ---- export ----------------------------------------------------------------------------

def test_touchstone_of_a_net(demo, tmp_path):
    r = export.export(demo, tmp_path, "RF_50R")
    f, s, ref = transient.read_touchstone(r.files["RF_50R.s2p"])
    assert ref == 50 and len(f) == 1000 and f[-1] == 10e9
    assert np.allclose(s[:, 0, 1], s[:, 1, 0]) and np.all(abs(s[:, 0, 0]) ** 2 + abs(s[:, 1, 0]) ** 2 <= 1.0001)
    assert 0.9 < abs(s[100, 1, 0]) < 1
    with pytest.raises(ValueError, match="no net called NOPE"):
        export.export(demo, tmp_path, "RF_50R, NOPE")


@spice
def test_exported_net_rings_the_same_in_ngspice(demo, tmp_path):
    r = export.export(demo, tmp_path, "CLK")
    (tmp_path / "CLK.lib").write_text(r.files["CLK.lib"])
    _, v = ngspice(tmp_path, r.files["CLK-bench.cir"], "v(b)")
    ours = transient.termination(demo, "CLK", "R9.1", "R10.1").data["cases"]["without"]["y"].max()
    assert v.max() == pytest.approx(ours, rel=0.03)


@kisi
def test_export_of_a_pair(pair, tmp_path):
    files = export.export(pair, tmp_path, "USB_DN").files
    assert any(k.endswith(".s4p") for k in files) and any(k.endswith("bench_ngspice.cir") for k in files)


# ---- try a fix -----------------------------------------------------------------------------

def test_reading_changes():
    got = tryfix.parse("move C5 62,38; add 100nF 0402 at 64, 35 +3V3\nC3=1uF; remove C6; via GND 40,22; width CLK 0.3 mm; move C1 to 1,2 90")
    assert got == [("move", "C5", 62.0, 38.0, None), ("add", "100nF", "0402", 64.0, 35.0, "+3V3"), ("value", "C3", "1uF"), ("remove", "C6"),
                   ("via", "GND", 40.0, 22.0), ("width", "CLK", 0.3), ("move", "C1", 1.0, 2.0, 90.0)]
    with pytest.raises(ValueError, match="Could not read 'make it good'"):
        tryfix.parse("make it good")


def test_a_changed_copy_of_the_board(demo, tmp_path):
    before = open(DEMO, "rb").read()
    b, _ = tryfix.changed(demo, tmp_path, "move C2 61,34.5 90; add 1uF 0402 66,28 +3V3; remove C6; C3=2.2uF; width CLK 0.4; via GND 30.9,22.9")
    assert open(DEMO, "rb").read() == before
    c = {q.ref: q for q in b.components}
    old = demo.component("C2")
    assert (c["C2"].x, c["C2"].y) == (61, -34.5) and "C6" not in c and c["C3"].value == "2.2uF" and "C901" in c
    p, q = c["C2"].pads
    assert math.dist((p.x, p.y), (q.x, q.y)) == pytest.approx(math.dist(*[(k.x, k.y) for k in old.pads])) and abs(p.x - q.x) < 1e-6
    x0, y0, x1, y1 = p.shape.bounds
    w = old.pads[0].shape.bounds
    assert (x1 - x0, y1 - y0) == pytest.approx((w[3] - w[1], w[2] - w[0]), abs=1e-3)        # the pads turned with it
    assert {t.width for t in b.tracks if t.net == "CLK"} == {0.4}
    for ref in ("C2", "C901"):                              # every pad reaches its plane through a via of its own
        for p in c[ref].pads:
            assert any(v.net == p.net and math.dist((v.x, v.y), (p.x, p.y)) < 1.8 for v in b.vias)


def test_a_ground_via_mends_the_return_path(demo, tmp_path):
    r = tryfix.try_fix(demo, tmp_path, "via GND 30.8,22.8; via GND 50.8,22.8", "Signal on a net", net="CLK")
    assert r.data["before"]["issues"] == 2 and r.data["after"]["issues"] == 0
    assert ("Verdict", "Better") in r.summary


@kisi
def test_moving_a_capacitor_closer_helps(pair, tmp_path):
    r = tryfix.try_fix(pair, tmp_path, "add 100nF 0402 47,18", chip="U2", **FEED)
    assert r.data["after"].data["dip"] < 0.8 * r.data["before"].data["dip"]
    r = tryfix.try_fix(pair, tmp_path, "remove C1", chip="U2", **FEED)
    assert r.table[1][0][-1] == "worse"
    for text, why in (("move U1 3,4", "two surface pads"), ("move C99 1,1", "no part"), ("add 10xx 0402 3,4", "value"), ("via FOO 1,2", "no net")):
        with pytest.raises(ValueError, match=why):
            tryfix.changed(pair, tmp_path, text, "+3V3")


# ---- report --------------------------------------------------------------------------------

@kisi
def test_report_puts_the_worst_first(pair, demo, tmp_path):
    r = report.report(pair, tmp_path, **FEED)
    assert r.table[1][0][1] == "Serious" and "U3" in r.table[1][0][2]           # its only capacitors sit behind the bead
    page = r.files["report.html"]
    assert page.startswith("<!DOCTYPE html>") and "Serious" in page and "http" not in re.sub(r"base64,[^\"]+", "", page)
    r = report.report(demo, tmp_path)                                          # without currents the power checks can't run
    level = [report.WORDS.index(q[1]) for q in r.table[1]]
    assert level == sorted(level) and any("did not run" in w for w in r.warnings)
