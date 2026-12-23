import numpy as np
import pytest
from shapely.geometry import box

from boardwave.board import Board, Component, CopperLayer, Dielectric, Pad, Via
from boardwave.filters import board_filter, default_ends, read_touchstone, windings
from boardwave.power import filter_response

GROUND = [("GND", "B.Cu", box(-5, -5, 60, 20))]


def make(parts, zones=GROUND):
    """parts: (ref, value, footprint, {pad: (net, x, y)}, fields)"""
    comps, pads, vias = [], [], []
    for ref, value, fp, where, props in parts:
        ps = [Pad(n, ref, k, x, y, ("F.Cu",), box(x - .3, y - .3, x + .3, y + .3)) for k, (n, x, y) in where.items()]
        vias += [Via("GND", p.x, p.y, 0.6, 0.3, ("F.Cu", "B.Cu")) for p in ps if p.net == "GND"]
        pads += ps
        comps.append(Component(ref, value, fp, ps[0].x, ps[0].y, "F.Cu", ps, 0.0, {"BW_" + k: v for k, v in props.items()}))
    cu = [CopperLayer("F.Cu", 0.035, 1.565), CopperLayer("B.Cu", 0.035, 0.0)]
    return Board("", cu, [Dielectric("d", 0.035, 1.565, 4.4, 0.02)], {}, [], vias, pads, comps, list(zones), box(-5, -5, 60, 20))


def lc():
    return make([("J1", "Input", "", {"1": ("VIN", 0, 0), "2": ("GND", 0, 3)}, {}),
                 ("L1", "10uH", "", {"1": ("VIN", 1, 0), "2": ("VCC", 4, 0)}, {"DCR": "0.1", "Cpar": "2"}),
                 ("C1", "100nF", "C_0603_1608Metric", {"1": ("VCC", 5, 0), "2": ("GND", 5, 3)}, {"ESR": "0.02", "ESL": "0.6"}),
                 ("U1", "MCU", "", {"1": ("VCC", 6, 0), "2": ("GND", 6, 3), "3": ("X", 7, 0)}, {})])


def test_lc_filter_matches_the_hand_calculation():
    b = lc()
    f = np.geomspace(1e4, 1e9, 300)
    want = filter_response("LC", 100e-9, 10e-6, 0.02, 0.6e-9, 0.1, 2e-12, 50, 50, f).data
    got = board_filter(b, "J1.1", "U1.1", own={}).data
    low = f < 2e6                       # below the frequencies where the board's own inductance matters
    assert np.allclose(got["dm"][low], want["loss"][low], atol=0.6)
    assert np.allclose(got["ideal"][f < 1e7], want["ideal"][f < 1e7], atol=0.3)
    assert got["dm"][f > 1e8].max() < want["loss"][f > 1e8].max()          # mounting makes it worse, never better


def test_default_ends_and_typed_values():
    b = lc()
    assert default_ends(b) == ("J1.1", "U1.1")
    a = board_filter(b, "J1.1", "U1.1", own={}).data["dm"][100]
    assert board_filter(b, "J1.1", "U1.1", own={}, values="C1=1uF").data["dm"][100] > a + 10
    assert b.component("C1").props.get("BW_Value") is None


def choke(props):
    nets = {"1": ("VIN", 3, 0), "2": ("GND_IN", 3, 3), "3": ("GND", 6, 3), "4": ("VCC", 6, 0)}
    return make([("J1", "Input", "", {"1": ("VIN", 2.8, 0), "2": ("GND_IN", 2.8, 3)}, {}),
                 ("LF1", "choke", "", nets, {"Type": "CMC", "DCR": "0.01", "Cpar": "0.001", **props}),
                 ("U1", "MCU", "", {"1": ("VCC", 6.2, 0), "2": ("GND", 6.2, 3), "3": ("X", 7, 0)}, {})])


def test_choke_windings_follow_the_nets():
    pairs, sure = windings(choke({}).component("LF1"))
    assert [(a.net, b.net) for a, b in pairs] == [("VIN", "VCC"), ("GND_IN", "GND")] and sure
    pairs, _ = windings(choke({"Windings": "1-2 3-4"}).component("LF1"))
    assert [(a.number, b.number) for a, b in pairs] == [("1", "2"), ("3", "4")]


@pytest.mark.parametrize("given", [{"Lleak": "8"}, {"K": "0.996"}])
def test_choke_common_and_differential(given):
    d = board_filter(choke({"Lcm": "1000", **given}), "J1.1", "U1.1", own={}, fmax=1e7).data
    w = 2 * np.pi * d["f"]
    series = lambda ind, r: 20 * np.log10(abs(1 + 1j * w * ind / r))
    assert np.allclose(d["dm"], series(8e-6, 100), atol=0.1)                # only the leakage is left
    assert np.allclose(d["cm"], series(1e-3 * 1.996 / 2, 50), atol=0.1)


def test_choke_without_leakage_asks():
    with pytest.raises(ValueError, match="BW_Lleak.*BW_K"):
        board_filter(choke({"Lcm": "1000"}), "J1.1", "U1.1", own={})
    with pytest.raises(ValueError, match="BW_Lcm"):
        board_filter(choke({}), "J1.1", "U1.1", own={})


def test_choke_from_a_makers_file(tmp_path):
    f = np.geomspace(1e3, 1e9, 200)
    w = 2j * np.pi * f
    zs, zm = 0.01 + w * 1e-3, w * 1e-3 * 0.996
    one = np.eye(4)
    rows = []
    for k in range(len(f)):
        inc = np.array([[1, -1, 0, 0], [0, 0, 1, -1]])              # ports 1-2 and 3-4 are the windings
        y = inc.T @ np.linalg.inv([[zs[k], zm[k]], [zm[k], zs[k]]]) @ inc
        s = (one - 50 * y) @ np.linalg.inv(one + 50 * y)
        rows.append(f"{f[k] / 1e6} " + "\n".join(" ".join(f"{v.real:.12g} {v.imag:.12g}" for v in r) for r in s))
    file = tmp_path / "choke.s4p"
    file.write_text("! test part\n# MHz S RI R 50\n" + "\n".join(rows))
    assert read_touchstone(file)[1].shape == (200, 4, 4)
    a = board_filter(choke({"SParam": str(file)}), "J1.1", "U1.1", own={}, fmax=1e7).data
    b = board_filter(choke({"Lcm": "1000", "K": "0.996"}), "J1.1", "U1.1", own={}, fmax=1e7).data
    assert np.allclose(a["dm"], b["dm"], atol=0.3) and np.allclose(a["cm"], b["cm"], atol=0.5)


def test_stops_at_chips():
    b = make([("J1", "", "", {"1": ("A", 0, 0), "2": ("GND", 0, 3)}, {}), ("U1", "x", "", {"1": ("B", 4, 0), "2": ("GND", 4, 3)}, {})])
    with pytest.raises(ValueError, match="No series parts"):
        board_filter(b, "J1.1", "U1.1", own={})
