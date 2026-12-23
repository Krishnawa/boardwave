from pathlib import Path

import numpy as np
import pytest

from boardwave.analyses import parse_places
from boardwave.board import load_board
from boardwave.live import live_impedance, pulse_echo, reflection_points
from boardwave.netpath import drive, net_path

DEMO = Path(__file__).parent.parent / "examples/demo_board.kicad_pcb"


@pytest.fixture(scope="module")
def board():
    return load_board(DEMO)


def test_sliders_move_impedance_the_right_way(board):
    now = live_impedance(board, "RF_50R").data
    assert now["z0"] == pytest.approx(47.6, abs=0.5)
    w, _, h, _ = now["drawn"]
    assert live_impedance(board, "RF_50R", width=w * 1.5).data["z0"] < now["z0"] - 5
    assert live_impedance(board, "RF_50R", height=h * 1.5).data["z0"] > now["z0"] + 5
    assert live_impedance(board, "RF_50R", gap=0.1).data["z0"] < now["z0"] - 1
    fit = now["fit"]
    assert live_impedance(board, "RF_50R", width=fit).data["z0"] == pytest.approx(50, abs=0.3)


def test_changing_the_height_keeps_the_board(board):
    z = [c.z0 for c in board.copper]
    b = board.with_height("F.Cu", 0.4)
    assert b.copper[0].z0 - b.copper[1].z1 == pytest.approx(0.4) and [c.z0 for c in board.copper] == z


def test_reflections_name_place_and_reason(board):
    p = net_path(board, "SLOT_NET", step=0.25)
    q = reflection_points(p, 50, 1e6)
    assert q[0][0] == pytest.approx(p.length) and q[0][3] > 0.99 and "open" in q[0][4]
    assert any("gap in reference plane" in r[4] for r in q)
    f = np.linspace(15e6, 6e9, 401)
    v, i = drive(p, f, 50, 1e6)
    z = v[0] / i[0]
    d, e = pulse_echo(f, (z - 50) / (z + 50), p.delay, p.length)
    assert d[np.argmax(e)] == pytest.approx(p.length, abs=2) and e.max() > 0.7


def test_places_are_typed_as_kicad_shows_them():
    assert parse_places("12.5,30 14, 31") == [(12.5, -30.0), (14.0, -31.0)]
    with pytest.raises(ValueError):
        parse_places("12.5")
