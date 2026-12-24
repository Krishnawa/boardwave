"""Pads and small ground cuts in the quick tools and in the openEMS grid."""
import numpy as np
import pytest

from boardwave.board import load_board
from boardwave.fdtd import mesh
from boardwave.fullwave import board_model
from boardwave.live import _verdict, live_impedance, reflection_points
from boardwave.netpath import net_path
from boardwave.signal import tdr
from make_pad_board import board_text


@pytest.fixture
def make(tmp_path):
    def build(cut=0.0, core=1.06):
        path = tmp_path / f"pad{cut}-{core}.kicad_pcb"
        path.write_text(board_text(cut, core))
        return load_board(path)
    return build


# the ohms are from openEMS runs of the same pad and cut with a fine grid
@pytest.mark.parametrize("cut,core,ohm", [(0, 1.06, 40), (1.3, 1.06, 51), (2, 1.06, 62), (1.3, 0.2, 47)])
def test_tdr_agrees_with_openems_at_a_pad(make, cut, core, ohm):
    r = tdr(make(cut, core), "SIG")
    near = (r.data["t"] > 0.1e-9) & (r.data["t"] < 0.26e-9)
    z = r.data["z"][near]
    assert z[np.argmax(abs(z - 49.8))] == pytest.approx(ohm, abs=2)
    assert any("C1.1" in s[0] for s in r.data["sections"])


def test_a_cut_is_named_but_is_no_fault(make):
    r = tdr(make(1.3), "SIG")
    assert not r.warnings
    assert "pad C1.1 over a ground cut" in [s[0] for s in r.data["sections"]]


def test_clearance_holes_around_vias_stay_closed(make):
    b = make(1.3)
    assert len(b.zone_copper["In1.Cu"].interiors) == 1          # the cut, not the 14 vias
    assert not b.zone_copper["In2.Cu"].interiors


def test_width_slider_leaves_the_pad_alone(make):
    r = live_impedance(make(), "SIG", width=0.2)
    assert r.data["drawn"][0] == 0.33 and r.data["z0"] > 60
    assert r.data["z"].min() == pytest.approx(27, abs=1)


def test_a_pad_counts_once_with_what_it_sends_back(make):
    q = reflection_points(net_path(make(), "SIG", step=0.25), 50, 50, fmax=6e9)
    assert len(q) == 1 and q[0][0] == pytest.approx(15, abs=0.01) and "pad C1.1" in q[0][4]
    assert q[0][3] == pytest.approx(-0.14, abs=0.02)            # |S11| of openEMS at 6 GHz


def test_openems_grid_follows_the_pad_and_the_cut(make):
    b = make(1.3)
    x, y, _ = mesh(board_model(b, ["SIG"]))
    for axis, middle, half in ((x, 18, 0.475), (y, -10, 0.45)):
        inside = axis[abs(axis - middle) < half * 1.3]
        assert np.diff(inside).max() < 0.25
        for edge in (half, half * 1.3):
            assert abs(axis - middle - edge).min() < 0.06


def test_well_matched_is_only_said_when_openems_agrees():
    d = np.linspace(0, 40, 400)
    dip = -0.12 * np.exp(-(d - 15) ** 2)
    quiet = 0.01 * np.sin(d)
    assert "well matched" in _verdict([], d, quiet, quiet, 30)[1]
    strongest, why, warn = _verdict([], d, dip, quiet, 30)
    assert "12 %" in strongest and "matched" not in why and warn
    assert _verdict([(15, 0, 0, -0.02, "pad")], d, dip, quiet, 30)[2]
