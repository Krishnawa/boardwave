from pathlib import Path

import numpy as np
import pytest

from boardwave.board import load_board
from boardwave.live import reflections
from boardwave.netpath import end_pads

DEMO = Path(__file__).parent.parent / "examples/demo_board.kicad_pcb"


def test_openems_sees_the_open_end_where_the_board_has_it(tmp_path):
    b = load_board(DEMO)
    r = reflections(b, "RF_50R", *end_pads(b, "RF_50R"), tmp_path, fmax=5e9)
    d, e, _ = r.data["echo"]
    assert d[np.argmax(e)] == pytest.approx(r.data["path"].length, rel=0.12)
    assert 0.6 < e.max() < 1.05
