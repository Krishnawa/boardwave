"""The pieces behind the window that work without a screen: picking, cameras, exports and the KiCad button."""
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import shapely

from boardwave import blender, live, pick, power, scene, signal, thermal
from boardwave.board import load_board
from boardwave.cli import open_requests
from boardwave.result import LineMap, frame_count

DEMO = Path(__file__).parents[1] / "examples/demo_board.kicad_pcb"


@pytest.fixture(scope="module")
def board():
    return load_board(DEMO)


def test_pick_pad_track_and_part(board):
    p = board.find_pad("R9.1")
    hit = pick.at(board, p.x, p.y)
    assert (hit.pad.name, hit.net) == ("R9.1", "CLK")
    t = max((t for t in board.tracks if t.net == "CLK"), key=lambda t: t.length)
    m = t.line.interpolate(0.5, normalized=True)
    assert pick.at(board, m.x, m.y + 0.3).net == "CLK" and pick.at(board, m.x, m.y).pad is None
    c = board.component("U2")
    x, y = np.mean([(q.x, q.y) for q in c.pads], axis=0)
    assert pick.at(board, x, y).part.ref == "U2"
    assert pick.at(board, -20, 20).net == "" and pick.at(board, -20, 20).part is None


class View:
    """Enough of a plotter to check the camera without a screen."""
    camera = SimpleNamespace(view_angle=30.0)
    renderer = SimpleNamespace(ResetCameraClippingRange=lambda: None)

    def __init__(self, size):
        self.window_size, self.camera_position = size, None

    def project(self, p):
        pos, focal, up = (np.array(v, float) for v in self.camera_position)
        f = (focal - pos) / np.linalg.norm(focal - pos)
        r = np.cross(f, up); r /= np.linalg.norm(r)
        d = np.array(p, float) - pos
        t = np.tan(np.radians(15.0)) * (d @ f)
        return d @ r / t * self.window_size[1] / self.window_size[0], d @ np.cross(r, f) / t


@pytest.mark.parametrize("size", [(900, 500), (400, 900)])
@pytest.mark.parametrize("bounds", [(0, 0, 80, 50), (105, -110.9, 144.5, -21.3)])
def test_any_board_is_centred_and_fits(size, bounds):
    v = View(size)
    scene.fit_camera(v, bounds)
    x0, y0, x1, y1 = bounds
    assert np.allclose(v.project(((x0 + x1) / 2, (y0 + y1) / 2, 0.8)), 0, atol=1e-9)
    seen = np.abs([v.project((x, y, 1.6)) for x in (x0, x1) for y in (y0, y1)])
    assert seen.max() <= 1.0 and seen.max() > 0.75
    centre = ((x0 + x1) / 2, (y0 + y1) / 2, 0.8)
    scene.turn_camera(v, centre, 70, 20)            # turning keeps the board's middle in the middle
    assert np.allclose(v.project(centre), 0, atol=1e-9)


@pytest.mark.parametrize("make", [
    lambda b: signal.propagation(b, "CLK", "R9.1", "R10.1"),
    lambda b: live.live_impedance(b, "CLK", "R9.1", "R10.1"),
    lambda b: thermal.thermal(b, extra={"U1": 0.5}),
    lambda b: power.ground_bounce(b, "U2", "GND"),
])
def test_blender_export_holds_the_result(board, tmp_path, monkeypatch, make):
    monkeypatch.setattr(blender.kicadfile, "kicad_cli", lambda: None)       # the way without KiCad
    res = make(board)
    m = res.maps[-1]
    script = blender.export(board, tmp_path, res, m)
    info = json.loads((tmp_path / "scene.json").read_text())
    data = np.load(tmp_path / "data.npz")
    assert script.name == "open_in_blender.py" and info["styles"] == ["Realistic", "Futuristic"] and info["seconds"] == blender.SECONDS
    assert info["glb"] is None and {q["role"] for q in info["meshes"]} >= {"board", "copper", "part", "solder"}
    assert any(k.startswith("field_") for k in data.files)
    assert all(np.isfinite(data[k]).all() for k in data.files if k.startswith("field_") and data[k].dtype.kind == "f")
    title, (plot, x) = next(iter(res.data["cursor"].items())) if "cursor" in res.data else (None, (0, []))
    if title == m.title:
        assert len(x) == frame_count(m) and plot < len(res.plots)


def test_colour_scale_knows_where_zero_is():
    line = lambda **kw: LineMap("t", "V", np.array([[[0, 0], [1, 0]], [[1, 0], [2, 0]]], float), np.zeros(2), np.array([0.0, 1.0]), np.ones(2), **kw)
    f = blender.field_data(line(vmin=-1, vmax=3), 1.6)[1]
    assert f["zero"] == pytest.approx(0.25) and f["mid"] == pytest.approx(1)
    assert blender.field_data(line(vmin=0, vmax=3), 1.6)[1]["zero"] is None
    assert blender.field_data(line(vmin=-80, vmax=0), 1.6)[1]["zero"] is None


def test_solder_joints_sit_on_their_pads(board):
    c = board.component("U1")
    v, t = blender.solder(c, board.thickness)
    assert t.max() < len(v) and np.isfinite(v).all()
    assert v[:, 2].min() >= board.thickness and v[:, 2].max() < board.thickness + 0.2
    a, b, d = (v[t[:, k]] for k in range(3))
    assert (np.cross(b - a, d - a)[:, 2] > -1e-9).all()        # every face looks up
    pads = shapely.union_all([p.shape for p in c.pads]).buffer(0.01)
    assert shapely.contains_xy(pads, v[:, 0], v[:, 1]).all()
    pin = blender.solder(board.component("J1"), board.thickness)[0]
    assert pin[:, 2].min() < 0 and pin[:, 2].max() > board.thickness       # a pin is soldered on both sides


def test_export_window_lists_what_is_written(board, monkeypatch):
    monkeypatch.setattr(blender, "find_blender", lambda: ["blender"])
    names = [n for n, _ in blender.contents(board, None, None, True, "both")]
    assert {"open_in_blender.py", "demo_board.blend", "demo_board-realistic.mp4", "demo_board-futuristic.mp4"} <= set(names)


def test_kicad_button_requests(tmp_path):
    """Only boards that the button itself saved are opened, whatever a request says."""
    good = tmp_path / "kicad/a/x.kicad_pcb"
    good.parent.mkdir(parents=True); good.write_text("(kicad_pcb)")
    other = tmp_path / "y.kicad_pcb"; other.write_text("(kicad_pcb)")
    q = tmp_path / "requests"; q.mkdir()
    (q / "1.json").write_text(json.dumps({"board": str(good), "original": "/p/x.kicad_pcb"}))
    (q / "2.json").write_text(json.dumps({"board": str(other)}))
    (q / "3.json").write_text("not json")
    seen = []
    open_requests(tmp_path, seen.append)
    assert seen == [[str(good), "--original", "/p/x.kicad_pcb"]] and not list(q.iterdir())
