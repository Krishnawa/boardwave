import shutil
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import box

from boardwave import kicadfile, parts
from boardwave.board import Board, Component, CopperLayer, Dielectric, Pad, load_board
from boardwave.thermal import K_CU, K_FR4, solve_board, thermal

DEMO = Path(__file__).parent.parent / "examples/demo_board.kicad_pcb"


def part(ref, value="", footprint="", nets=("a", "b"), **props):
    pads = [Pad(n, ref, str(i + 1), i, 0, ("F.Cu",), box(i, 0, i + .5, .5)) for i, n in enumerate(nets)]
    return Component(ref, value, footprint, 0, 0, "F.Cu", pads, 0.0, {"BW_" + k: v for k, v in props.items()})


@pytest.mark.parametrize("c,kind,sure", [
    (part("R1", "10k"), "R", True), (part("L1", "10uH"), "L", True),
    (part("L2", "", "", "abcd"), "CMC", False), (part("L3", "", "Inductor_SMD:L_CommonMode_Wurth", "abcd"), "CMC", True),
    (part("LF3", "x", "", "abcd"), "CMC", False), (part("Q1", "AO3400A", "SOT-23", "gds"), "MOSFET", True),
    (part("Q2", "MMBT3904", "SOT-23", "bce"), "BJT", True), (part("U1", "AMS1117-3.3", "", "abc"), "LDO", True),
    (part("U2", "STM32F4", "", "abcdef"), "IC", True), (part("U3", "x", "", "ab", Type="CMC"), "CMC", True),
    (part("J1", "AO3400 test header"), "CONN", True)])
def test_detect(c, kind, sure):
    assert parts.detect(c, {})[:2] == (kind, sure)


def test_own_prefix_and_bw_type_order():
    own = {"LF": "CMC"}
    assert parts.detect(part("LF3", nets="ab"), own)[:2] == ("CMC", True)
    assert parts.detect(part("LF3", Type="Inductor"), own)[0] == "L"


@pytest.mark.parametrize("text,kind,want", [("4u7", "C", 4.7e-6), ("49.9R", "R", 49.9), ("4k7", "R", 4700), ("1M", "R", 1e6), ("10m", "R", 0.01),
                                            ("15uH", "L", 15e-6), ("DNP", "R", None), ("AO3400", "R", None)])
def test_values(text, kind, want):
    got = parts.parse_quantity(text, kind)
    assert got is None if want is None else got == pytest.approx(want)


def test_value_code_in_a_part_number_is_a_guess():
    assert parts.value_of(part("L1", "SDCL1V3015-150M-R"), "L") == (pytest.approx(15e-6), True)


def watts(c):
    return parts.heat(parts.Row(c, parts.detect(c, {})[0], True, "", {k: v for k, v in c.props.items()}, {}))


def test_heat():
    assert watts(part("R1", "10", Current="0.1"))[0] == pytest.approx(0.1)
    assert watts(part("R1", "100", Voltage="5"))[0] == pytest.approx(0.25)
    assert watts(part("Q1", "MOSFET", Current="2", RdsOn="28"))[0] == pytest.approx(0.112)
    assert watts(part("U1", "LDO", Vin="5", Vout="3.3", Current="0.5"))[0] == pytest.approx(0.85)
    assert watts(part("U1", "buck", Vout="5", Current="2", Efficiency="90"))[0] == pytest.approx(10 / 9)
    assert watts(part("U1", "LDO", Vin="5", Power="0.3"))[0] == pytest.approx(0.3)
    assert watts(part("Q1", "MOSFET"))[1] == ["BW_Current", "BW_RdsOn"]


def plate(w, h, zones=()):
    cu = [CopperLayer("F.Cu", 0.035, 1.565), CopperLayer("B.Cu", 0.035, 0.0)]
    return Board("", cu, [Dielectric("d", 0.035, 1.565, 4.4, 0.02)], {}, [], [], [], [], list(zones), box(0, 0, w, h))


def test_all_heat_leaves_through_the_air():
    x, y, t, _ = solve_board(plate(60, 40), [("F.Cu", [box(10, 10, 14, 14)], 1.5)], ambient=25, h=10)
    area = (x[1] - x[0]) * (y[1] - y[0]) * 1e-6
    out = sum(10 * area * np.nansum(v[-1] - 25) for v in t.values())
    assert out == pytest.approx(1.5, rel=1e-6)


def test_even_heating_matches_hand_calculation():
    b = plate(50, 50, [("G", "F.Cu", box(0, 0, 50, 50))])
    *_, t, _ = solve_board(b, [("F.Cu", [box(0, 0, 50, 50)], 1.0)], h=10)
    assert np.nanmean([v[-1] for v in t.values()]) - 25 == pytest.approx(1 / (10 * 2 * 0.05 ** 2), rel=0.01)


def test_strip_matches_the_fin_formula():
    length, wide = 100.0, 4.0
    b = plate(length, wide, [("G", l, box(0, 0, length, wide)) for l in ("F.Cu", "B.Cu")])
    x, _, t, _ = solve_board(b, [(l, [box(0, 0, 0.5, wide)], 0.1) for l in ("F.Cu", "B.Cu")], h=10, max_cells=3000)
    kt = 2 * K_CU * 35e-6 + K_FR4 * 1.53e-3
    m = np.sqrt(2 * 10 / kt)
    want = 0.2 / (kt * wide * 1e-3 * m * np.tanh(m * 0.1)) * np.cosh(m * (0.1 - x * 1e-3)) / np.cosh(m * 0.1)
    got = t["F.Cu"][-1].mean(0) - 25
    assert got[10] == pytest.approx(want[10], rel=0.03) and got[-5] == pytest.approx(want[-5], rel=0.03)


def test_resistor_over_its_rating_warns():
    b = load_board(DEMO)
    b.component("R1").props["BW_Current"] = "0.05"
    r = thermal(b, own={})
    assert any("R1" in w and "usual rating" in w for w in r.warnings)
    with pytest.raises(ValueError, match="no part called"):
        thermal(b, extra={"U99": 1})


@pytest.mark.parametrize("save", ["board", "schematic"])
def test_fields_are_written_and_backed_up(tmp_path, save):
    f = tmp_path / "demo.kicad_pcb"
    shutil.copy(DEMO, f)
    if save == "schematic":
        f.with_suffix(".kicad_sch").write_text('(kicad_sch (version 20250114)\n\t(symbol (lib_id "Device:R") (at 1 2 0)\n'
                                               '\t\t(property "Reference" "R1" (at 1 2 0) (effects (font (size 1.27 1.27))))\n'
                                               '\t\t(property "Value" "50 \\"x\\"" (at 1 2 0) (effects (font (size 1.27 1.27))))\n'
                                               '\t\t(instances (project "demo" (path "/1" (reference "R1") (unit 1))))\n\t)\n)\n')
    write = kicadfile.save_to_board if save == "board" else kicadfile.save_to_schematic
    target = f if save == "board" else f.with_suffix(".kicad_sch")
    before = target.read_text()
    n, gone, backup = write(f, {"R1": {"BW_Current": '0.1 "a"', "BW_Type": "R"}, "R99": {"BW_Type": "R"}})
    assert (n, gone) == (1, ["R99"]) and (backup / target.name).read_text() == before
    text = target.read_text()
    assert text.count('"BW_Current" "0.1 \\"a\\""') == 1
    write(f, {"R1": {"BW_Current": "0.2"}})
    assert '"BW_Current" "0.2"' in target.read_text() and target.read_text().count("BW_Current") == 1
    if save == "board":
        assert load_board(f).component("R1").props["BW_Current"] == "0.2"
    (tmp_path / "~demo.kicad_pro.lck").touch()
    with pytest.raises(RuntimeError, match="open"):
        write(f, {"R1": {"BW_Current": "0.3"}})
