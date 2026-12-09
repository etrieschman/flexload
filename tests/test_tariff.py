"""The bill on numbers you can check by hand. A ``Dispatch`` is built directly
from prices and pools; the clearing is not involved."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from flexload.system import Dispatch
from flexload.tariff import bill, peak_hour

T = 4
d = np.array([10.0, 20.0, 30.0, 20.0])
d_other = np.array([85.0, 80.0, 75.0, 80.0])  # peak of d + d_other at hour 2
sigma = np.array([0.0, 2.0, 3.0, 0.0])
lam = np.array([20.0, 50.0, 200.0, 50.0])
mu = np.array([0.0, 5.0, 40.0, 5.0])
C_res = np.array([0.0, 500.0, 4000.0, 500.0])
C_inv = 10_000.0
peak = peak_hour(d + d_other)  # hour 2
z = np.zeros(T)
dispatch = Dispatch(d=d, sigma=sigma, g=np.zeros((1, T)), r=np.zeros((1, T)), s=z, lam=lam, mu=mu, nu=np.zeros((1, T)), C_ordc=z,
                    C_energy=lam * (d + d_other), C_res=C_res, C_inv=C_inv, d_bid=d, d_firm=d, curtailable=False)


def values(charges) -> dict[str, float]:
    return {k: float(v.value) for k, v in charges.items()}


def test_energy_settles_at_lambda():
    assert np.isclose(values(bill(d, sigma, dispatch, d_other, dispatch, peak))["energy"], lam @ d)


def test_the_pools_are_split_by_consumption():
    own = values(bill(d, sigma, dispatch, d_other, dispatch, peak))
    others = values(bill(d_other, z, dispatch, d, dispatch, peak))
    assert np.isclose(own["reserve"] + others["reserve"], C_res.sum())
    assert np.isclose(own["investment"] + others["investment"], C_inv)
    assert np.isclose(own["investment"], C_inv * d[2] / (d[2] + d_other[2]))  # all of it on the peak hour


def test_the_investment_pool_comes_from_b0():
    b0 = replace(dispatch, lam=2 * lam, mu=2 * mu, C_res=2 * C_res, C_inv=2 * C_inv)
    at_bid, ex_ante = values(bill(d, sigma, dispatch, d_other, dispatch, peak)), values(bill(d, sigma, dispatch, d_other, b0, peak))
    assert np.isclose(ex_ante["investment"], 2 * at_bid["investment"])
    assert np.isclose(ex_ante["reserve"], at_bid["reserve"])  # the reserve pool is the bid's
    assert np.isclose(ex_ante["energy"], at_bid["energy"]) and np.isclose(ex_ante["credit"], at_bid["credit"])  # prices are the bid's


def test_reserve_payment_is_a_credit():
    assert np.isclose(values(bill(d, sigma, dispatch, d_other, dispatch, peak))["credit"], -(mu @ sigma))


def test_posted_rate_is_linear_in_d_and_exact_at_d_hat():
    x = d + np.array([1.0, -2.0, 3.0, -2.0])
    at_rate = values(bill(x, sigma, dispatch, d_other, dispatch, peak, d_hat=d))
    rate_res, rate_inv = C_res / (d + d_other), C_inv / (d[2] + d_other[2])
    assert np.isclose(at_rate["reserve"], rate_res @ x) and np.isclose(at_rate["investment"], rate_inv * x[2])
    assert np.isclose(values(bill(d, sigma, dispatch, d_other, dispatch, peak))["reserve"], rate_res @ d)


def test_knowing_the_share_uses_the_true_slope_and_is_exact_at_d_hat():
    """Posted rate: the average rate C/(x̂ + x°). Knows its share: the tangent of
    C x/(x + x°) at x̂, slope C x°/(x̂ + x°)². Both give the exact charge at x = x̂."""
    exact = values(bill(d, sigma, dispatch, d_other, dispatch, peak))["reserve"]
    assert np.isclose(values(bill(d, sigma, dispatch, d_other, dispatch, peak, d_hat=d, knows_share=True))["reserve"], exact)
    x = d + 1.0
    posted = values(bill(x, sigma, dispatch, d_other, dispatch, peak, d_hat=d))["reserve"] - exact
    knowing = values(bill(x, sigma, dispatch, d_other, dispatch, peak, d_hat=d, knows_share=True))["reserve"] - exact
    assert np.isclose(posted, np.sum(C_res / (d + d_other)))
    assert np.isclose(knowing, np.sum(C_res * d_other / (d + d_other) ** 2))
    assert knowing < posted  # the true marginal charge is smaller by the factor x°/(x + x°)
