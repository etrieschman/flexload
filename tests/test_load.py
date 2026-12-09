from __future__ import annotations

from dataclasses import replace

import numpy as np
import polars as pl

from flexload.load import Belief, LoadType, best_response, c_sigma, fixed_point, named_types, planner, welfare
from flexload.metrics import respond, settle, summary, table
from flexload.system import Dispatch, Market, Normal, Scenario, named_ordcs


def posted(lam, mu, delta) -> Dispatch:
    """A dispatch with posted prices and empty pools, so the bill is λᵀd − μᵀσ."""
    T = lam.shape[0]
    z = np.zeros(T)
    return Dispatch(d=delta, sigma=z, g=np.zeros((1, T)), r=np.zeros((1, T)), s=z, lam=lam, mu=mu, nu=np.zeros((1, T)), C_ordc=z,
                    C_energy=z, C_res=z, C_inv=0.0, d_bid=delta, d_firm=delta, curtailable=False)


def small_scenario(T, delta):
    return Scenario(delta, np.full(T, 100.0), np.array([1.0]), np.zeros(1), np.zeros(1), np.ones((1, T)), np.ones(1), np.zeros(1, dtype=int),
                    names=("one",), renewable=np.zeros(1, dtype=bool), error_fit=Normal(0.0, 1.0), trip=np.zeros(1), error=np.zeros((T, 12)))


def test_best_response_first_order_condition_elastic():
    T, psi = 4, 100.0
    delta, lam = np.full(T, 50.0), np.array([10.0, 20.0, 30.0, 40.0])
    theta = LoadType(psi, 0.0, 0.5, np.zeros((0, T)), 0.0)
    b = posted(lam, np.zeros(T), delta)
    d, sigma = best_response(theta, small_scenario(T, delta), Belief(b, False), b)
    assert np.allclose(d, delta * (1 - lam / (2 * psi)), atol=1e-4)  # max −(ψ/δ)(d−δ)² − λd → d = δ(1 − λ/2ψ)
    assert np.allclose(sigma, 0.0)


def test_best_response_conserves_energy_over_the_period():
    T, psi = 4, 100.0
    delta, lam = np.full(T, 50.0), np.array([10.0, 20.0, 30.0, 40.0])
    theta = LoadType(psi, 0.0, 0.5, np.ones((1, T)), 0.0)
    b = posted(lam, np.zeros(T), delta)
    d, _ = best_response(theta, small_scenario(T, delta), Belief(b, False), b)
    assert np.isclose(d.sum(), delta.sum(), atol=1e-4)
    assert np.allclose(d, delta * (1 - (lam - lam.mean()) / (2 * psi)), atol=1e-4)


def test_tolerance_binds():
    T = 4
    delta, lam = np.full(T, 50.0), np.array([0.0, 0.0, 0.0, 1000.0])
    theta = LoadType(1.0, 0.0, 0.1, np.zeros((0, T)), 0.0)
    b = posted(lam, np.zeros(T), delta)
    d, _ = best_response(theta, small_scenario(T, delta), Belief(b, False), b)
    assert np.isclose(d[3], 45.0, atol=1e-4)


def test_strike_serves_below_and_cuts_above():
    """A load with a strike and no penalty consumes δ where the price is below
    χ and cuts to its tolerance where it is above."""
    T = 4
    delta, lam = np.full(T, 50.0), np.array([20.0, 900.0, 1100.0, 4000.0])
    theta = LoadType(0.0, 1000.0, 0.1, np.zeros((0, T)), 0.0)
    b = posted(lam, np.zeros(T), delta)
    d, _ = best_response(theta, small_scenario(T, delta), Belief(b, False), b)
    assert np.allclose(d, [50.0, 50.0, 45.0, 45.0], atol=1e-4)


def test_firm_level_is_the_contract_not_the_workload():
    delta = np.array([40.0, 50.0])
    levels = [named_types(2, w)["curtailable"].d_firm(delta) for w in ("training", "inference")]
    assert np.allclose(levels[0], levels[1]) and np.allclose(levels[0], 0.9 * 40.0)


def test_reserve_offer_where_price_beats_cost():
    T = 4
    delta = np.full(T, 50.0)
    theta = LoadType(50.0, 0.0, 0.2, np.zeros((0, T)), 0.0, 0.05, sells_reserve=True)
    assert np.allclose(c_sigma(theta, delta), 1.0)  # 2 · .05 · 50 · .2, a rate in $/MWh
    mu = np.array([0.0, 0.5, 2.0, 5.0])
    b = posted(np.zeros(T), mu, delta)
    d, sigma = best_response(theta, small_scenario(T, delta), Belief(b, False), b)
    assert np.allclose(sigma[:2], 0.0, atol=1e-6)  # the offer does not clear there
    assert sigma[3] > sigma[2] > 0.0
    assert np.all(d - sigma >= (1 - theta.beta) * delta - 1e-6)


def test_welfare_ordering_B0_R_B1(n1, small):
    for name in ("mover", "controllable", "inflexible", "curtailable"):
        theta = named_types(small.T)[name]
        d1, s1 = planner(theta, n1, small)
        b1 = n1.clear(small, d1, s1, c_sigma(theta, small.delta), theta.d_firm(small.delta))
        dispatch, b0, _, _ = respond(theta, n1, small)
        S_hat_B1, S_hat_R, S_hat_B0 = (welfare(theta, n1, small, x) for x in (b1, dispatch, b0))
        assert S_hat_B1 >= S_hat_R - 1e-4, name
        assert S_hat_B1 >= S_hat_B0 - 1e-4, name


def test_fixed_point_converges_within_one_merit_order_step(n1, small):
    theta = named_types(small.T)["mover"]
    b0 = n1.clear(small, small.delta, np.zeros(small.T), c_sigma(theta, small.delta))
    dispatch, _, history = fixed_point(theta, n1, small, b0)
    assert history[-1] < 1e-3
    assert np.isclose(dispatch.d_bid.sum(), small.delta.sum(), atol=1e-3)


def test_fixed_point_cycles_when_the_band_straddles_a_step(n1, small):
    """Hour 3 at 80 + 20 MW: the mover's band [16, 24] crosses the 100 MW base
    unit, λ flips between 20 and 50, and the map has no fixed point."""
    straddling = replace(small, d_other=small.d_other + np.array([0.0, 0.0, 0.0, 10.0]))
    theta = named_types(small.T)["mover"]
    b0 = n1.clear(straddling, straddling.delta, np.zeros(straddling.T), c_sigma(theta, straddling.delta))
    _, _, history = fixed_point(theta, n1, straddling, b0, max_iter=30)
    assert history[-1] > 1e-3


def test_the_split_collects_the_pools(n1, small):
    """At settlement the load and everyone else together pay the reserve pool of the dispatch at the bid and the investment pool of the dispatch at (δ, 0)."""
    dispatch, b0, _, _ = respond(named_types(small.T)["mover"], n1, small)
    own, others = settle(small, dispatch, b0), settle(small, dispatch, b0, own=False)
    assert np.isclose(own["reserve"] + others["reserve"], dispatch.C_res.sum())
    assert np.isclose(own["investment"] + others["investment"], b0.C_inv)


def test_summary_row(n1, small):
    for name in ("mover", "curtailable"):
        theta = named_types(small.T)[name]
        row = summary(theta, n1, small)
        assert row["efficiency"] >= -1e-4
        assert len(row["shed_draws"]) == 200 and min(row["shed_draws"]) >= 0.0 and row["worst_2"] >= 0.0
        assert row["S_realized"] <= row["S_hat_R"] + float(np.sum(n1.clear(small, small.delta, np.zeros(small.T), np.zeros(small.T)).C_ordc)) + 1e-6  # the ORDC's cost out, shed at c^shed in
        assert row["worst_1"] <= row["worst_2"] and row["S_worst_2"] <= row["S_worst_1"]
        assert np.isclose(row["S_worst_1"] - row["S_worst_2"], n1.c_shed * (row["worst_2"] - row["worst_1"]))
        assert row["iterations"] is None and np.isclose(row["bill_b0_total"] - row["bill_total"], 0.0, atol=1e6)


def test_table(small):
    market = Market(named_ordcs(small)["ercot"], C_inv_year=520_000.0)
    types = {k: v for k, v in named_types(small.T).items() if k in ("mover", "controllable")}
    t = table(types, [market], [small])
    assert t.shape[0] == 2 and (t["efficiency"] >= -1e-4).all()


def test_curtailable_load_bids_at_least_its_firm_level(n1, small):
    """The contract keeps 0.9 min δ firm; training tolerates a 50% cut, so the
    floor binds. The planner does at least as well as the load's response."""
    tight = replace(small, d_other=small.d_other + np.array([0.0, 0.0, 60.0, 0.0]))
    theta = named_types(tight.T)["curtailable"]
    d_firm = theta.d_firm(tight.delta)
    d1, s1 = planner(theta, n1, tight)
    dispatch, _, _, _ = respond(theta, n1, tight)
    assert np.all(d1 >= d_firm - 1e-6) and np.all(dispatch.d_bid >= d_firm - 1e-6)
    planned = n1.clear(tight, d1, s1, c_sigma(theta, tight.delta), d_firm)
    assert welfare(theta, n1, tight, planned) >= welfare(theta, n1, tight, dispatch) - 1e-4


def test_a_zero_investment_pool_bills_nothing(small):
    """Where the fleet's rent pays its cost the investment pool is zero, and
    the bill has nothing on that layer."""
    market = Market(named_ordcs(small)["ercot"], C_inv_year=0.0)
    dispatch, b0, _, _ = respond(named_types(small.T)["mover"], market, small)
    assert settle(small, dispatch, b0)["investment"] == 0.0
    assert settle(small, dispatch, b0, own=False)["investment"] == 0.0


def test_tex_escapes_latex_characters(tmp_path):
    from flexload.metrics import tex

    path = tmp_path / "t.tex"
    tex(pl.DataFrame({"rent [M$]": [1.5], "loses [%]": [2.0], "a_b": ["x&y"]}), path, digits={"rent [M$]": 3, "*": 1})
    out = path.read_text()
    assert r"rent & loses & a\_b \\" in out and r"[M\$] & [\%] &  \\" in out and r"x\&y" in out
    assert "1.500 & 2.0 & x" in out
