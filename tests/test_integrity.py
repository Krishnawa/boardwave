"""The Whole board tools on a hand-made board with known sizes, and against BoardWave's own solvers."""
from pathlib import Path

import pytest

from boardwave import integrity, kisi, powertree
from boardwave.board import load_board
from boardwave.tline import line_params
from make_pair_board import board_text

DEMO = Path(__file__).parent.parent / "examples" / "demo_board.kicad_pcb"
FEED = {"inputs": "J1.1=5", "loads": "U2=1, U3=0.1"}
needs_kisi = pytest.mark.skipif(not kisi.available(), reason="KiSI is not installed")


@pytest.fixture
def pair(tmp_path):
    path = tmp_path / "pair.kicad_pcb"
    path.write_text(board_text())
    return load_board(path)


def _rows(res):
    return {r[0].strip(): r for r in res.table[1]}


def test_pairs_are_found_by_name(pair):
    assert [set(p) for p in integrity.find_pairs(pair)] == [{"USB_DP", "USB_DN"}]


def test_tree_follows_regulator_coil_and_bead(pair):
    t = powertree.build(pair, **FEED)
    assert [e.ref for e in t.path("+3V3A")] == ["U1", "FB1"]
    assert t.volts["VBUS"] == 5 and t.volts["+3V3A"] == pytest.approx(3.3)
    assert {(r, n, a) for r, n, a in t.loads} == {("U2", "+3V3", 1.0), ("U3", "+3V3A", 0.1)}


def test_unknown_currents_are_reported_not_guessed(pair):
    t = powertree.build(pair, "J1.1=5", "U2=?, U3=0.1")
    assert any(ref == "U2" for _, ref, _ in t.missing)
    assert [r for r, _, _ in t.loads] == ["U3"]


@pytest.mark.parametrize("text", ["U2", "U2=x", "U2=-1"])
def test_bad_marks_are_refused(text):
    with pytest.raises(ValueError):
        powertree.parse_marks(text)


@needs_kisi
def test_power_tree_adds_up(pair, tmp_path):
    out = integrity.power_tree(pair, tmp_path, **FEED).data["kisi"]["balance"]
    assert out["loads_w"] == pytest.approx(3.3 * 1.1, rel=0.01)
    assert out["input_w"] == pytest.approx(out["loads_w"] + out["losses_w"], rel=0.02)


@needs_kisi
def test_chip_behind_a_bead_sees_the_bead_and_the_track(pair, tmp_path):
    drop = {k: float(r[4]) for k, r in _rows(integrity.all_rails(pair, tmp_path, **FEED)).items()}
    assert drop["U3"] > drop["U2"] > 0


@needs_kisi
def test_pair_impedance_and_the_detour(pair, tmp_path):
    res = integrity.differential(pair, tmp_path, target=100, seconds=20)
    row = res.table[1][0]
    assert float(row[1]) == pytest.approx(100, rel=0.05)
    assert abs(float(row[4])) == pytest.approx(2.0, abs=0.05)          # mm, as drawn
    assert abs(float(row[5])) == pytest.approx(2.0 * 5.9, rel=0.15)    # ps at about 5.9 ps/mm on FR4


@needs_kisi
def test_pair_is_flagged_when_its_mean_is_off(pair, tmp_path):
    verdict = lambda target: integrity.differential(pair, tmp_path, target=target, seconds=20).table[1][0][-1]
    assert verdict(90) == "Check impedance" and verdict(100) == "OK"


@needs_kisi
def test_impedance_of_all_tracks_agrees_with_boardwave(tmp_path):
    board = load_board(DEMO)
    mean = {k: float(r[2]) for k, r in _rows(integrity.board_impedance(board, tmp_path, seconds=20)).items()}
    for net in ("RF_50R", "DATA1"):
        track = max((t for t in board.tracks if t.net == net), key=lambda t: t.length)
        mid = track.line.interpolate(0.5, normalized=True)
        own = line_params(board, track.layer, track.width, *board.reference(mid.x, mid.y, track.layer)).z0
        assert mean[net] == pytest.approx(own, rel=0.05)


@needs_kisi
def test_slashes_in_net_names_reach_kisi(tmp_path):
    path = tmp_path / "slash.kicad_pcb"
    path.write_text(board_text().replace("USB_DP", "/io/USB{slash}1_P").replace("USB_DN", "/io/USB{slash}1_N"))
    res = integrity.differential(load_board(path), tmp_path, seconds=5)
    assert "/io/USB/1_P" in res.table[1][0][0]


@needs_kisi
def test_missing_data_lists_the_supply_first(pair, tmp_path):
    rows = integrity.missing_data(pair, tmp_path).table[1]
    assert rows[0][0] == "First" and any("J1" in r[2] for r in rows)
