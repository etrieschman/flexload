from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from flexload.system import HOURS_PER_YEAR, C_inv, Expectation, Market, Normal, ORDC, Points, margin, named_ordcs, rent, steps, tighten


def b0(market, small, d_firm=None):
    return market.clear(small, small.delta, np.zeros(small.T), np.zeros(small.T), d_firm)


def test_balance_and_capacity(market, small):
    dp = b0(market, small)
    assert np.allclose(dp.g.sum(axis=0), small.d_sys, atol=1e-6)
    assert np.all(dp.g + dp.r <= small.capacity + 1e-6)


def test_energy_price_is_a_marginal_cost(market, small):
    dp = b0(market, small)
    assert np.all(dp.lam >= -1e-6)
    for t in range(small.T):
        assert np.any(np.isclose(dp.lam[t], small.cost_gen, atol=1e-4)) or dp.lam[t] > small.cost_gen.max()


def test_requirement_covers_the_largest_unit(n1, small):
    dp = b0(n1, small)
    u_unit, r_unit = small.units @ dp.g, small.units @ dp.r
    R = dp.r.sum(axis=0)
    for t in range(small.T):
        assert np.all(R[t] - r_unit[:, t] >= u_unit[:, t] - 1e-6)
    assert np.all(dp.mu >= -1e-6)


def test_free_reserve_fills_the_curve(small):
    # a 10 MW contingency at 100, then 10 MW more at 0.4 × 100 = 40
    curve = ORDC(10.0, np.zeros(3), Points(np.array([0.0, 10.0]), np.array([0.6, 0.4])), Expectation(100.0))
    edges, prices = steps(curve, 5000.0)
    assert np.allclose(edges, [0.0, 10.0]) and np.allclose(prices, [100.0, 40.0])
    market = Market(curve, C_inv_year=0.0)
    dp = b0(market, small)
    # reserve is free (no reserve cost, slack capacity): the LP fills the curve until the price is zero
    assert np.allclose(dp.mu, 0.0, atol=1e-6)
    assert np.allclose(dp.C_ordc, 0.0, atol=1e-6)


def test_C_sys_is_generation_cost_when_reserve_free(n1, small):
    dp = b0(n1, small)
    assert np.isclose(float(n1.C_sys(small, dp.g, dp.r, dp.sigma, np.zeros(dp.d.shape), dp.s, dp.C_ordc).value), float((small.cost_gen[:, None] * dp.g).sum()), rtol=1e-6)


def test_pools_on_the_dispatch(market, small):
    dp = b0(market, small)
    assert np.allclose(dp.C_res, dp.mu * (dp.r.sum(axis=0) + dp.sigma))
    assert np.isclose(dp.C_inv, market.C_inv_year * small.T / HOURS_PER_YEAR)


def test_clear_needs_C_inv(small):
    with pytest.raises(ValueError):
        b0(Market(named_ordcs(small)["n-1"]), small)


def test_firm_level_is_respected(n1, small):
    d_firm = 0.5 * small.delta
    dp = b0(n1, small, d_firm)
    assert dp.curtailable
    assert np.all(dp.d >= dp.d_firm - 1e-6) and np.all(dp.d <= small.delta + 1e-6)
    assert np.allclose(dp.d, small.delta)  # no scarcity here, so nothing is curtailed


def test_load_offer_clears_when_cheap(n1, small):
    sigma = np.full(small.T, 5.0)
    dp = n1.clear(small, small.delta, sigma, np.zeros(small.T))
    assert np.all(dp.sigma <= sigma + 1e-6)


def test_other_load_sheds_at_voll_when_short(n1, small):
    tight = replace(small, d_other=small.d_other + np.array([0.0, 0.0, 200.0, 0.0]))
    dp = b0(n1, tight)
    assert dp.s[2] > 0.0 and np.allclose(dp.s[[0, 1, 3]], 0.0, atol=1e-6)
    assert np.isclose(dp.lam[2], 5000.0, rtol=1e-6)
    assert np.isclose(float(n1.C_sys(tight, dp.g, dp.r, dp.sigma, np.zeros(dp.d.shape), dp.s, dp.C_ordc).value), float((tight.cost_gen[:, None] * dp.g).sum()) + 5000.0 * dp.s.sum(), rtol=1e-6)
    assert np.isclose(dp.C_energy[2], dp.lam[2] * (dp.d[2] + tight.d_other[2] - dp.s[2]))  # the energy layer bills load served, not load shed


def test_C_inv_is_annual_cost_less_rents(n1, small):
    annual = C_inv(n1, [small] * 3, cache=False)
    dp = b0(n1, small)
    profit = float(np.sum((dp.lam - small.cost_gen[:, None]) * dp.g + (dp.mu - small.cost_res[:, None]) * dp.r))
    cost = float(np.sum(small.cost_inv * small.nameplate))
    assert np.isclose(annual, max(cost - 3 * profit * HOURS_PER_YEAR / (3 * small.T), 0.0))


def test_rent_is_on_available_capacity_not_nameplate(n1, small):
    """A wind column at half its nameplate: its rent is λ on what it produced, not on nameplate,
    and it holds no reserve."""
    windy = replace(
        small,
        capacity=np.vstack([small.capacity, 0.5 * np.full(small.T, 40.0)]),
        nameplate=np.append(small.nameplate, 40.0),
        cost_gen=np.append(small.cost_gen, 0.0),
        cost_res=np.append(small.cost_res, 0.0),
        cost_inv=np.append(small.cost_inv, 100_000.0),
        unit=np.append(small.unit, 3),
        names=(*small.names, "wind"),
        renewable=np.append(small.renewable, True),
    )
    dp = b0(replace(n1, ordc=named_ordcs(windy)["n-1"]), windy)  # the construct's units are the fleet's
    assert np.allclose(dp.r[3], 0.0, atol=1e-6)
    wind_rent = float(np.sum(dp.lam * dp.g[3]))
    assert np.isclose(float(np.sum(dp.nu[3] * windy.capacity[3])), wind_rent, rtol=1e-6)
    assert wind_rent < float(np.sum(dp.lam * windy.nameplate[3]))
    assert np.isclose(rent(windy, dp), float(np.sum((dp.lam - windy.cost_gen[:, None]) * dp.g)), rtol=1e-6)


def test_ordc_contingency_is_the_largest_thermal_unit(small):
    windy = replace(
        small,
        capacity=np.vstack([small.capacity, np.full(small.T, 300.0)]),
        nameplate=np.append(small.nameplate, 900.0),
        cost_gen=np.append(small.cost_gen, 0.0),
        cost_res=np.append(small.cost_res, 0.0),
        cost_inv=np.append(small.cost_inv, 100_000.0),
        unit=np.append(small.unit, 3),
        names=(*small.names, "wind"),
        renewable=np.append(small.renewable, True),
    )
    assert np.isclose(named_ordcs(windy)["ercot"].min_contingency, 200.0)  # twice the 100 MW unit, not the 900 MW wind farm


def test_tighten_sets_the_annual_tightest_hour(small):
    slack = replace(small, d_other=0.5 * small.d_other)
    out = tighten([small, slack], 0.10)
    assert np.isclose(min(margin(s) for s in out), 0.10)
    assert np.isclose(out[0].delta.sum() / out[0].d_sys.sum(), small.delta.sum() / small.d_sys.sum())  # α unchanged


def test_pjm_curve_is_two_steps(small):
    edges, prices = steps(named_ordcs(small)["pjm"], 5000.0)
    assert np.allclose(edges, [0.0, 100.0 * 190.0 / 1600.0])  # the contingency, then 190 MW over 1,600 of the 100 MW unit
    assert np.allclose(prices, [850.0, 300.0])


def test_ercot_prices_the_contingency_at_the_top_price(small):
    edges, prices = steps(named_ordcs(small)["ercot"], 5000.0)
    top = 5000.0 - small.cost_gen.max()  # VOLL less the highest fuel cost
    assert edges[0] == 0.0 and prices[0] == top  # the top price up to R̲
    assert np.all(np.diff(edges) > 0) and np.all(np.diff(prices) < 0)
    assert 0.5 * top < prices[1] < 0.75 * top  # a mean shifted up half a standard deviation is exceeded 69% of the time


def test_a_normal_error_can_differ_by_hour(small):
    """A 10 MW contingency, then a normal error. With (T,) vectors each hour
    has its own steps: equal hours give the one curve's dispatch, and an hour
    with three times the error holds more reserve."""
    priced = replace(small, cost_res=np.full(3, 30.0))  # reserve at $30, so the LP stops partway down the curve
    T, v = small.T, 10.0
    wide = v * np.array([1.0, 1.0, 3.0, 1.0])

    def clear(error):
        curve = ORDC(10.0, np.zeros(3), error, Expectation(100.0))
        return steps(curve, 5000.0)[0], b0(Market(curve, C_inv_year=0.0), priced)

    (e_one, one), (e_same, same), (e_wide, hourly) = clear(Normal(0.5 * v, v)), clear(Normal(np.full(T, 0.5 * v), np.full(T, v))), clear(Normal(0.5 * wide, wide))
    assert e_same.shape == (e_one.size, T) and np.array_equal(e_same, np.tile(e_one[:, None], T))
    assert np.allclose(same.r.sum(axis=0), one.r.sum(axis=0), atol=1e-6) and np.allclose(same.mu, one.mu, atol=1e-6)
    assert np.allclose(e_wide[:, 2], 3.0 * e_one) and np.allclose(e_wide[:, 0], e_one)
    R_one, R_hourly = one.r.sum(axis=0), hourly.r.sum(axis=0)
    assert np.allclose(R_hourly[[0, 1, 3]], R_one[[0, 1, 3]], atol=1e-6)
    assert np.isclose(R_hourly[2] - 10.0, 3.0 * (R_one[2] - 10.0), atol=1e-6)  # the reserve above the contingency scales with the error


def test_pjm_runs_short_of_reserve_before_it_sheds_load(small):
    """Spare capacity of 60 MW against a 100 MW unit. The hard requirement
    sheds load to free reserve; PJM's curve runs short at $850."""
    tight = replace(small, d_other=np.full(small.T, 180.0))  # d_sys = 200 of 260 MW
    hard = b0(Market(named_ordcs(tight)["n-1"], C_inv_year=0.0), tight)
    curve = b0(Market(named_ordcs(tight)["pjm"], C_inv_year=0.0), tight)
    assert np.all(hard.s > 1.0) and np.all(hard.mu > 850.0)
    assert np.allclose(curve.s, 0.0, atol=1e-6)
    assert np.allclose(curve.mu, 850.0, atol=1e-4)
    assert np.all(curve.C_ordc > 0.0)
