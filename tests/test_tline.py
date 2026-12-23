import numpy as np
import pytest
from scipy.special import ellipk
from boardwave.tline import XSection, solve, C0


def hammerstad(u, er):
    a = 1 + np.log((u**4 + (u / 52)**2) / (u**4 + 0.432)) / 49 + np.log(1 + (u / 18.1)**3) / 18.7
    b = 0.564 * ((er - 0.9) / (er + 3))**0.053
    ee = (er + 1) / 2 + (er - 1) / 2 * (1 + 10 / u)**(-a * b)
    fu = 6 + (2 * np.pi - 6) * np.exp(-(30.666 / u)**0.7528)
    return 59.96 * np.log(fu / u + np.sqrt(1 + (2 / u)**2)) / np.sqrt(ee), ee


@pytest.mark.parametrize("u", [0.5, 1.0, 2.0, 4.0])
def test_microstrip_against_hammerstad(u):
    h, t, er = 1.0, 0.002, 4.5
    w = u * h
    xs = XSection(((-w / 2, w / 2, h, h + t),), (), ((0, h, er, 0.02),), 0.0, 15.0, 15.0)
    p = solve(xs)
    z, ee = hammerstad(u, er)
    assert p.z0 == pytest.approx(z, rel=0.015)
    assert p.er_eff == pytest.approx(ee, rel=0.015)


def test_stripline_against_exact():
    b, w, er, t = 1.0, 0.6, 4.2, 0.002
    xs = XSection(((-w / 2, w / 2, b / 2 - t / 2, b / 2 + t / 2),), (), ((0, b, er, 0.02),), 0.0, b, 8.0)
    k = 1 / np.cosh(np.pi * w / 2 / b)
    exact = 30 * np.pi / np.sqrt(er) * ellipk(k**2) / ellipk(1 - k**2)
    p = solve(xs)
    assert p.z0 == pytest.approx(exact, rel=0.015)
    assert p.er_eff == pytest.approx(er, rel=1e-3)
    # all field in the dielectric, so the loss tangent must come back unchanged
    assert p.G_over_w[0, 0] / p.C[0, 0] == pytest.approx(0.02, rel=1e-3)


def test_wide_line_conductor_loss_is_parallel_plate():
    w, h, t = 40.0, 0.2, 0.05
    xs = XSection(((-w / 2, w / 2, h, h + t),), (), (), 0.0, 6.0, 40.0)
    assert solve(xs).Rs_factor[0, 0] == pytest.approx(2 / (w * 1e-3), rel=0.12)
