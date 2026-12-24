"""The calculators against exact formulas, openEMS results and hand calculations."""
import math
from pathlib import Path

import numpy as np
import pytest
from matplotlib.figure import Figure
from scipy.special import ellipk

from boardwave import calculators as K, sketch
from boardwave.board import load_board
from boardwave.tline import C0

DEMO = Path(__file__).parents[1] / "examples/demo_board.kicad_pcb"


def values(key, **kw):
    return {**K.defaults(K.BY_KEY[key]), **kw}


def number(key, **kw):
    return K.BY_KEY[key].value(values(key, **kw))


def ratio(k):
    """K(k') / K(k)"""
    return ellipk(1 - k * k) / ellipk(k * k)


@pytest.mark.parametrize("calc", K.ALL, ids=lambda c: c.key)
def test_every_calculator_answers_and_draws(calc):
    v = K.defaults(calc)
    a = K.run(calc, v)
    assert a.graphs and a.notes and a.headline
    s = K.draw(calc, v)
    shown = {d.key: d for d in s.dims}
    for f in K.visible(calc, v):
        if f.kind == "len" and not (calc.key == "delay" and f.key == "t") and not (calc.key == "padcut" and f.key == "t") and not (f.zero and not v[f.key]):
            assert shown[f.key].value == pytest.approx(v[f.key], rel=2e-3), f"{f.label} has no dimension"
    for unit in ("mm", "mil"):
        sketch.draw_2d(Figure(figsize=(9, 6)), s, a.headline, unit)
        for g in a.graphs:
            sketch.graph(Figure().add_subplot(), sketch.in_unit(g, unit))


@pytest.mark.parametrize("key, goal", [("microstrip", 50), ("microstrip", 75), ("stripline", 50), ("coplanar", 50), ("pair", 90), ("via", 50), ("padcut", 50),
                                       ("delay", 400), ("knee", 100), ("crosstalk", 100), ("current", 20), ("antenna", 5.8)])
def test_auto_reaches_the_target(key, goal):
    calc = K.BY_KEY[key]
    v, found, _ = K.auto(calc, values(key, target=float(goal), **{calc.solve[0]: None}))
    assert calc.solve[0] in found and calc.value(v) == pytest.approx(goal, rel=0.01)


def test_auto_fills_typical_values_and_says_when_it_cannot():
    calc = K.BY_KEY["microstrip"]
    v, found, text = K.auto(calc, values("microstrip", w=None, er=None, h=None))
    assert set(found) == {"w", "er", "h"} and v["er"] == 4.3 and calc.value(v) == pytest.approx(50, rel=0.01) and "Typical" in text
    v, found, _ = K.auto(calc, values("microstrip", h=None, w=0.5))
    assert v["w"] == 0.5 and set(found) == {"h"} and calc.value(v) == pytest.approx(50, rel=0.01)
    with pytest.raises(ValueError, match="closest"):
        K.auto(calc, values("microstrip", w=None, h=0.03, target=150.0))
    with pytest.raises(ValueError, match="press Auto"):
        K.run(calc, values("microstrip", w=None))
    assert next(d for d in K.draw(calc, values("microstrip", w=None)).dims if d.key == "w").text().endswith("?")


def test_coupled_stripline_against_cohn():
    w, gap, b = 0.2, 0.15, 0.6
    v = values("pair", where="Inner layer", w=w, gap=gap, t=0.002, h=b / 2 - 0.001, h2=b / 2 - 0.001, er=4.0)
    q = math.pi / 2 / b
    ko = math.tanh(q * w) / math.tanh(q * (w + gap))
    assert K._zdiff(v) == pytest.approx(2 * 30 * math.pi / 2 * ratio(ko), rel=0.03)


def test_coplanar_without_a_plane_against_the_exact_formula():
    v = values("coplanar", under="No", w=0.3, gap=0.2, h=5.0, t=0.002, mask="No")
    k = 0.3 / 0.7
    assert K._z(K._cpw_xs)(v) == pytest.approx(30 * math.pi / math.sqrt((4.3 + 1) / 2) * ratio(k), rel=0.03)


def test_far_apart_pair_is_two_single_tracks():
    one = number("microstrip", w=0.2)
    assert number("pair", w=0.2, gap=4.0) == pytest.approx(2 * one, rel=0.01)


def test_ground_cut_against_openems():
    assert number("padcut", cut=0.9 * 1.3) == pytest.approx(51, abs=3)
    assert number("padcut", cut=0.9 * 2) == pytest.approx(62, abs=3)
    assert number("padcut", cut=0.9 * 1.6, h2=0.2) == pytest.approx(44, abs=1)          # openEMS: 50. The page says so


def test_termination():
    v = values("termination", cl=0.0, rise=0.05)
    t, y = K._wave(v, None)
    assert K._over(t, y)[0] == pytest.approx((2 * 50 / 65 - 1) * 100, abs=2)           # the first wave doubles at the open end
    assert K._over(*K._wave(v, 35.0))[0] < 1
    got, _, _ = K.auto(K.BY_KEY["termination"], {**v, "R": None})
    assert got["R"] == 35
    got, _, _ = K.auto(K.BY_KEY["termination"], {**v, "R": None, "how": "At the receiver"})
    assert got["R"] == 50


def test_delay_and_knee():
    assert K._rate(values("delay", where="Inner layer")) == pytest.approx(math.sqrt(4.3) / C0 * 1e-3, rel=0.01)
    assert number("knee", rise=1.0) == 350 and number("knee", rise=5.0) == 70
    g = K.run(K.BY_KEY["knee"], values("knee")).graphs[0]
    f, a = g.series[0][1:]
    assert a[0] == pytest.approx(2 * 3.3 / math.pi, rel=0.01) and f[1] == pytest.approx(75e6)           # only odd harmonics at 50 %


def test_current_against_ipc_2221():
    area = (1 / (0.048 * 10 ** 0.44)) ** (1 / 0.725)            # square mils for 1 A and 10 °C
    v, _, _ = K.auto(K.BY_KEY["current"], values("current", amps=1.0, w=None))
    assert v["w"] == pytest.approx(area / (0.035 / 0.0254) * 0.0254, rel=0.01)


def test_capacitor_peaks():
    v = values("capacitors", mount=1.0, plane=0.0, target=None,
               caps=[{"C": 1e-6, "size": "0603", "n": 1, "ESR": 0.005, "ESL": 0.5e-9}, {"C": 1e-8, "size": "0402", "n": 1, "ESR": 0.02, "ESL": 0.35e-9}])
    peaks = K.peaks_of(K.F_CAP, K._rail(v, K._caps(v), K.F_CAP))
    want = 1 / (2 * math.pi * math.sqrt((1.5e-9 + 1.35e-9) * 1e-8 * 1e-6 / 1.01e-6))
    assert min(abs(f / want - 1) for f, _ in peaks) < 0.05
    v = values("capacitors")
    got, found, _ = K.auto(K.BY_KEY["capacitors"], v)
    f = np.geomspace(1e4, 50e6, 500)
    assert (K._rail(got, K._caps(got), f) <= 0.1 * 1.01).all() and sum(r["n"] for r in found["caps"]) < 20


def test_crosstalk_falls_with_distance():
    n = [number("crosstalk", gap=g) for g in (0.1, 0.2, 0.4, 0.8)]
    assert n == sorted(n, reverse=True) and n[0] > 5 * n[-1]


def test_patch_against_openems():
    """openEMS gave 2.438 GHz, 67 MHz below -10 dB and 43 % for this patch."""
    a = K.run(K.BY_KEY["antenna"], values("antenna", size=29.14))
    f, s = a.graphs[0].series[0][1:]
    band = np.ptp(f[s < -10])
    assert band == pytest.approx(67e6, rel=0.25)
    eff = float(dict(a.summary)["Estimated efficiency"].split()[0])
    assert eff == pytest.approx(43, abs=12)


def test_layers_come_from_the_board():
    b = load_board(DEMO)
    v = K.defaults(K.BY_KEY["microstrip"], b)
    assert v["h"] == pytest.approx(b.copper[0].z0 - b.copper[1].z1, abs=1e-3) and v["er"] == b.dielectrics[0].er
    for c in K.ALL:
        K.run(c, K.defaults(c, b))
