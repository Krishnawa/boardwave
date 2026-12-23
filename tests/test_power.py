import numpy as np
import pytest
from shapely.geometry import box, Polygon
from boardwave.board import Board, CopperLayer, Dielectric, Pad, Track, Via
from boardwave.power import dc_drop, filter_response, parse_value, pdn, z_cap
from boardwave.tline import RHO_CU, EPS0


def make(tracks=(), pads=(), zones=(), vias=()):
    cu = [CopperLayer("F.Cu", 0.035, 0.235), CopperLayer("B.Cu", 0.035, 0.0)]
    return Board("", cu, [Dielectric("d", 0.035, 0.235, 4.4, 0.02)], {"top": (0, 3), "bottom": (0, 3)},
                 list(tracks), list(vias), list(pads), [], list(zones), box(-5, -30, 60, 30))


@pytest.mark.parametrize("end", [(50.0, 0.0), (35.0, 35.0)])
def test_track_resistance(end):
    n = np.hypot(*end)
    pads = [Pad("V", "J", "1", 0, 0, ("F.Cu",), box(-.1, -.1, .1, .1)),
            Pad("V", "U", "1", *end, ("F.Cu",), box(end[0] - .1, end[1] - .1, end[0] + .1, end[1] + .1))]
    b = make([Track("V", "F.Cu", 1.0, [(0, 0), end])], pads)
    r = dc_drop(b, "V", "J.1", {"U.1": 1.0}, temp=20)
    # exact strip value plus the squeeze into two 0.2 mm pads
    strip = RHO_CU * n * 1e-3 / (1e-3 * 35e-6)
    squeeze = 2 * RHO_CU / 35e-6 / np.pi * np.log(1.0 / 0.2)
    assert r.data["resistance"] == pytest.approx(strip + squeeze, rel=0.05)
    assert r.data["loss"] == pytest.approx(r.data["drop"], rel=0.02)       # P = V I at 1 A


def test_values():
    assert parse_value("4u7") == pytest.approx(4.7e-6)
    assert parse_value("100nF") == pytest.approx(1e-7)
    assert parse_value("0.1uF 16V") == pytest.approx(1e-7)
    assert parse_value("DNP") is None


def test_plane_pair_low_frequency_is_a_capacitor():
    b = make(zones=[("V", "F.Cu", box(0, 0, 50, 20)), ("G", "B.Cu", box(0, 0, 50, 20))])
    r = pdn(b, "V", "G", (45, 10), (5, 10), caps=[], vrm_r=1e6, fmin=1e5, fmax=1e8, points=30)
    c = EPS0 * 4.4 * 50e-3 * 20e-3 / 0.2e-3
    assert r.data["Cplane"] == pytest.approx(c, rel=1e-6)
    assert abs(r.data["z"][0]) == pytest.approx(1 / (2 * np.pi * 1e5 * c), rel=0.01)


def test_plane_pair_first_resonance():
    b = make(zones=[("V", "F.Cu", box(0, 0, 50, 20)), ("G", "B.Cu", box(0, 0, 50, 20))])
    f0 = 299792458 / (2 * 50e-3 * np.sqrt(4.4))
    r = pdn(b, "V", "G", (49.5, 10), (0.5, 10), caps=[], vrm_r=1e6, fmin=0.8 * f0, fmax=1.2 * f0, points=81)
    peak = r.data["f"][np.argmax(abs(r.data["z"]))]
    assert peak == pytest.approx(f0, rel=0.02)


def test_filter_matches_hand_calculation():
    f = np.array([1e6])
    r = filter_response("C", C=1e-7, esr=0.02, esl=0.0, f=f)
    z = 0.02 + 1 / (2j * np.pi * 1e6 * 1e-7)
    assert r.data["loss"][0] == pytest.approx(-20 * np.log10(abs(z / (z + 25))), rel=1e-6)
