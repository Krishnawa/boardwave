import numpy as np
import pytest
from pathlib import Path
from boardwave.board import load_board, parse_sexpr
from boardwave.netpath import drive, net_path
from boardwave.signal import crosstalk, propagation, tdr
from boardwave.emission import far_field, near_field
from boardwave.tline import MU0, C0

DEMO = Path(__file__).parent.parent / "examples/demo_board.kicad_pcb"


@pytest.fixture(scope="module")
def board():
    return load_board(DEMO)


def test_import(board):
    assert [c.name for c in board.copper] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert board.thickness == pytest.approx(1.6, abs=0.03)
    assert board.outline.area == pytest.approx(80 * 50, rel=1e-3)
    assert board.net_length["RF_50R"] == pytest.approx(52.98, abs=0.01)
    assert not board.notes


def test_kicad10_style_net_names():
    t = parse_sexpr('(kicad_pcb (segment (start 1 2) (net "A \\"b\\"")))')
    assert t[1][2][1] == 'A "b"'


def test_tdr_reads_the_line_impedance(board):
    r = tdr(board, "RF_50R")
    z0 = r.data["z0"][len(r.data["z0"]) // 2]        # the trace, not the pad at its end
    mid = np.interp(0.3e-9, r.data["t"], r.data["z"])
    assert mid == pytest.approx(z0, rel=0.01)


def test_tdr_finds_plane_slot(board):
    r = tdr(board, "SLOT_NET")
    assert r.warnings and "gap in reference plane" in r.warnings[0]
    assert r.data["z"][: np.searchsorted(r.data["t"], 0.6e-9)].max() > 60


def test_delay_from_waveform_matches_line_theory(board):
    r = propagation(board, "RF_50R")
    assert r.data["measured_delay"] == pytest.approx(r.data["delay"], rel=0.02)


def test_power_is_conserved(board):
    p = net_path(board, "RF_50R")
    v, i = drive(p, np.array([1e9]), 50, 50)
    p_in, p_out = (0.5 * (v[k, 0] * np.conj(i[k, 0])).real for k in (0, -1))
    assert 0.8 * p_in < p_out < p_in


def test_crosstalk_waveform_matches_estimate(board):
    r = crosstalk(board, aggressor="DATA0", victim="DATA1")
    assert abs(r.data["near_wave"]).max() == pytest.approx(r.data["near"], rel=0.15)
    assert abs(r.data["far_wave"]).max() == pytest.approx(abs(r.data["far"]), rel=0.25)


def test_short_dipole_far_field():
    f, i, l = 300e6, 1.0, 1e-3
    e = far_field(np.zeros((1, 3)), np.array([[0, 0, l]]), np.array([i + 0j]), f)
    assert e == pytest.approx(60 * np.pi * i * l / (C0 / f) / 3.0, rel=0.01)


def test_near_h_field_of_long_line_over_plane(board):
    r = near_field(board, "RF_50R", zl=50.0, height=1.0, clock=10e6, freq=10e6)
    h = r.data["h"]
    from boardwave.netpath import drive as d
    from boardwave.emission import trapezoid_harmonics
    p = net_path(board, "RF_50R")
    fh, a = trapezoid_harmonics(10e6, 1e-9)
    amp = abs(d(p, fh[:1], 50, 50)[1][5, 0]) * a[0] * 3.3
    zc = 1.5825; ztop = board.thickness + 1.0
    up, dn = (ztop - zc) * 1e-3, (ztop - zc + 2 * 0.2) * 1e-3
    exact = amp / (2 * np.pi) * (1 / up - 1 / dn)
    row = h[:, h.shape[1] // 2].max()
    assert row == pytest.approx(exact, rel=0.08)
