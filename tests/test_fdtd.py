"""One short openEMS run, checked against the line model. Skipped when openEMS is not installed."""
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("openEMS")
from shapely.geometry import Polygon, box

from boardwave.antenna import antenna_model, design, footprint
from boardwave.board import load_board, parse_sexpr
from boardwave.fdtd import mesh_axis, simple_polys
from boardwave.fullwave import run_board
from boardwave.netpath import net_path


def test_line_delay_matches_theory(tmp_path):
    b = load_board(Path(__file__).parent.parent / "examples/demo_board.kicad_pcb")
    r = run_board(b, ["RF_50R"], tmp_path)
    assert r.data["delay"] == pytest.approx(net_path(b, "RF_50R").delay, rel=0.03)
    f, s = r.data["f"], r.data["s"]
    k = np.argmin(abs(f - 3e9))
    assert 20 * np.log10(abs(s[1][k])) == pytest.approx(-0.65, abs=0.25)
    assert r.maps[0].frames.max() > 0


def test_holes_survive_the_split():
    g = box(0, 0, 10, 10).difference(box(2, 2, 3, 3)).difference(box(6, 6, 8, 8))
    parts = [Polygon(p) for p in simple_polys(g, 0.0)]
    assert sum(p.area for p in parts) == pytest.approx(g.area, rel=1e-6)


def test_mesh_grows_smoothly():
    x = mesh_axis([(5, 0.1), (5.2, 0.1)], 0, 20, 1.0)
    d = np.diff(x)
    assert x[0] == 0 and x[-1] == 20 and d.min() > 0.05
    assert max(d[1:] / d[:-1]) < 2.1 and max(d[:-1] / d[1:]) < 2.1


@pytest.mark.parametrize("kind", ["Patch", "Inverted F", "Dipole"])
def test_antenna_files(kind):
    a = design(kind, 2.45e9)
    assert antenna_model(a).ports
    fp = parse_sexpr(footprint(a))
    assert fp[0] == "footprint" and any(n[0] == "fp_poly" for n in fp if isinstance(n, list))


def test_command_line_accepts_a_relative_output_folder(tmp_path, monkeypatch):
    from pathlib import Path
    from boardwave import cli, fullwave
    board = Path(__file__).parents[1] / "examples/demo_board.kicad_pcb"
    seen = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(fullwave, "run_board", lambda b, n, folder, *a, **k: seen.append(folder) or 1 / 0)
    try:
        cli.main([str(board), "--run", "fullwave", "--out", "results"])
    except ZeroDivisionError:
        pass
    assert seen[0] == tmp_path / "results" / "openems"      # openEMS changes folder, so it must be absolute
