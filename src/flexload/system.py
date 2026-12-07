"""The system: the exogenous state ω with the load's preferred profile δ
(``Scenario``), and the operator's dispatch 𝓜_ω (``Market``). Report §3,
"Timing and information" and "Market".

One operating window 𝒯 of T hours at one node, cut from RTS-GMLC. Generators
are offer blocks, one column per step of a unit's cost curve, so costs are
linear and the merit order is a step function. ``unit[j]`` says which physical
unit a column belongs to; the reserve row is written per unit.

Formulas are cvxpy expressions whether their inputs are numbers or variables.
Read a number with ``.value``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import cvxpy as cp
import numpy as np
import polars as pl
import rts_gmlc as rts
from scipy.stats import norm

HOURS_PER_YEAR = 8760
VOLL = 5000.0  # c^VOLL, the value of lost load, $/MWh
CONTINGENCY_MULTIPLE = 2.0  # ERCOT and PJM hold their top price up to this multiple of the largest thermal unit
PJM_PENALTY, PJM_SECOND_STEP = 850.0, 300.0  # PJM's two prices, $/MWh
PJM_EXTENDED = 190.0 / 1600.0  # PJM's second step as a share of the largest unit: 190 MW on a 1,600 MW contingency
ERCOT_SHIFT = 0.5  # ERCOT shifts the error's mean up by this many standard deviations

# Annualized capital cost by RTS-GMLC category, $/kW-year. Round placeholders:
# RTS-GMLC gives none.
INVESTMENT_COST_PER_KW_YEAR = {
    "Nuclear": 400.0,
    "Coal": 250.0,
    "Gas CC": 80.0,
    "Gas CT": 60.0,
    "Oil CT": 60.0,
    "Oil ST": 200.0,
    "Hydro": 200.0,
    "Wind": 100.0,
    "Solar PV": 60.0,
    "Solar RTPV": 60.0,
    "CSP": 350.0,
}
EXCLUDED = ("Storage", "Sync_Cond", "CSP")  # no single-period dispatch model
RENEWABLE = ("pv", "rtpv", "wind", "hydro")  # availability from the time series


# ----------------------------------------------------------------------------
# ω and δ
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Scenario:
    """One operating window. Shapes: T hours, J generator columns."""

    delta: np.ndarray  # (T,) the load's preferred consumption δ, MW
    d_other: np.ndarray  # (T,) all other load d°, MW
    cost_gen: np.ndarray  # (J,) energy cost cᵍ, $/MWh
    cost_res: np.ndarray  # (J,) reserve cost cʳ, $/MW-h
    cost_inv: np.ndarray  # (J,) investment cost cⁱⁿᵛ, $/MW per year
    capacity: np.ndarray  # (J, T) available capacity ḡ, MW
    nameplate: np.ndarray  # (J,) installed capacity, MW
    unit: np.ndarray  # (J,) int, physical unit of each column
    names: tuple[str, ...]
    renewable: np.ndarray  # (J,) bool: wind, solar and hydro columns, which offer no reserve and are not a contingency
    error_fit: Normal  # (m, v) of the normal fit to the year's net-load error, MW
    trip: np.ndarray  # (J,) hourly probability that the column's unit trips, 1/MTTF; zero for renewables
    error: np.ndarray  # (T, 12) the window's net-load error: each five-minute value less the hour's mean, MW
    start: int = 0  # first hour of the window in the year

    @property
    def T(self) -> int:
        return self.delta.shape[0]

    @property
    def J(self) -> int:
        return self.cost_gen.shape[0]

    @property
    def d_sys(self) -> np.ndarray:
        """System load when the flexible load consumes δ: the B0 path."""
        return self.delta + self.d_other

    @property
    def units(self) -> np.ndarray:
        """(U, J) membership: row k sums the columns of unit k."""
        ids = np.unique(self.unit)
        return (ids[:, None] == self.unit[None, :]).astype(float)

def scenario(
    start: int = 29 * 168,
    T: int = 168,
    alpha: float = 0.1,
    reserve_margin: float | None = None,
    reserve_offer: float = 0.1,
) -> Scenario:
    """Hours ``[start, start + T)`` of RTS-GMLC's real-time series at one node.
    Each hour is the mean of its twelve five-minute values, and the movement
    around that mean is ``error``. δ is the share ``alpha`` of system load in
    every hour and d° is the rest. ``reserve_margin`` scales both loads so this
    window's tightest hour has that margin (``tighten``); None leaves the data
    as it is. Thermal blocks offer reserve at cʳⱼ = ``reserve_offer`` × cᵍⱼ;
    wind, solar and hydro offer none."""
    lo, hi = start, start + T
    if hi > HOURS_PER_YEAR:
        raise ValueError(f"hours {lo}:{hi} are not in the year")
    total = _real_time("load")[1][lo:hi].mean(axis=1).sum(axis=1)  # the hour's mean, the three areas summed
    delta = alpha * total

    blocks = rts.offer_blocks().filter(pl.col("mw") > 0.0)
    renewable = {}  # unit -> (T,) available output, the hour's mean
    for kind in RENEWABLE:
        names, mw = _real_time(kind)
        renewable |= {uid: mw[lo:hi, :, i].mean(axis=1) for i, uid in enumerate(names)}
    cols = []  # one dict per generator column, keyed by Scenario's fields
    for k, gen in enumerate(rts.gen().iter_rows(named=True)):
        uid, cat = gen["gen_uid"], gen["category"]
        if cat in EXCLUDED:
            continue
        unit = dict(name=uid, unit=k, cost_inv=INVESTMENT_COST_PER_KW_YEAR[cat] * 1000.0)
        if uid in renewable:  # one column: its available output, no reserve offer, no trip
            cols.append(
                unit
                | dict(
                    cost_gen=float(gen["vom"] or 0.0),
                    cost_res=0.0,
                    capacity=renewable[uid],
                    nameplate=float(gen["pmax_mw"]),
                    trip=0.0,
                    renewable=True,
                )
            )
            continue
        trip = 1.0 / float(gen["mttf_hr"])  # a failure every MTTF hours of running
        for mw, cost in blocks.filter(pl.col("gen_uid") == uid).select("mw", "cost").iter_rows():  # one column per offer block
            cols.append(
                unit
                | dict(
                    cost_gen=float(cost),
                    cost_res=reserve_offer * float(cost),
                    capacity=mw * np.ones(T),
                    nameplate=float(mw),
                    trip=trip,
                    renewable=False,
                )
            )
    arrays = ("cost_gen", "cost_res", "cost_inv", "capacity", "nameplate", "unit", "renewable", "trip")
    s = Scenario(
        delta=delta,
        d_other=total - delta,
        names=tuple(c["name"] for c in cols),
        **{k: np.array([c[k] for c in cols]) for k in arrays},
        error_fit=Normal(float(_net_load_error().mean()), float(_net_load_error().std())),
        error=_net_load_error()[lo:hi],
        start=start,
    )
    return tighten([s], reserve_margin)[0]


@lru_cache(maxsize=None)
def _real_time(kind: str) -> tuple[tuple[str, ...], np.ndarray]:
    """The year's real-time series of ``kind`` (load, wind, pv, rtpv, hydro),
    February 29 dropped: its column names and an (8760, 12, C) array, MW in
    each five-minute interval of each hour."""
    series = rts.timeseries(kind, "real_time").filter(~((pl.col("month") == 2) & (pl.col("day") == 29)))
    names = tuple(c for c in series.columns if c not in rts.TIME_COLS)
    return names, series.select(names).to_numpy().astype(float).reshape(-1, 12, len(names))


@lru_cache(maxsize=None)
def _net_load_error() -> np.ndarray:
    """(8760, 12) net-load error over the year, MW: net load in each
    five-minute interval less its hour's mean. Net load is load less wind and
    solar."""
    net = sum(sign * _real_time(kind)[1].sum(axis=2) for kind, sign in (("load", 1.0), ("wind", -1.0), ("pv", -1.0), ("rtpv", -1.0)))
    return net - net.mean(axis=1, keepdims=True)


def windows(
    T: int = 168,
    alpha: float = 0.1,
    reserve_margin: float | None = 0.06,
    reserve_offer: float = 0.1,
) -> list[Scenario]:
    """The year cut into operating windows of T hours, with load scaled by one
    factor so the year's tightest hour has ``reserve_margin`` (``tighten``).
    The hours left after the last whole window are dropped."""
    hours = HOURS_PER_YEAR
    return tighten(
        [
            scenario(s, T, alpha, reserve_margin=None, reserve_offer=reserve_offer)
            for s in range(0, hours - hours % T, T)
        ],
        reserve_margin,
    )


def tighten(scenarios: list[Scenario], reserve_margin: float | None) -> list[Scenario]:
    """Scale δ, d° and the net-load error in every scenario by one factor so
    that the tightest hour across them has ``margin == reserve_margin``.
    Capacity is not scaled. None returns the scenarios as given."""
    if reserve_margin is None:
        return scenarios
    s = (min(margin(sc) for sc in scenarios) + 1.0) / (1.0 + reserve_margin)
    return [
        replace(
            sc,
            delta=sc.delta * s,
            d_other=sc.d_other * s,
            error_fit=Normal(sc.error_fit.m * s, sc.error_fit.v * s),
            error=sc.error * s,
        )
        for sc in scenarios
    ]


def margin(scenario: Scenario) -> float:
    """The tightest hour's available capacity over system load, minus one."""
    return float((scenario.capacity.sum(axis=0) / scenario.d_sys).min() - 1.0)


# ----------------------------------------------------------------------------
# 𝓜_ω
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class Normal:
    """An error model: error ~ N(m, v²), in MW. ``m`` and ``v`` are two
    numbers, or two (T,) vectors for an error that differs by hour."""

    m: float | np.ndarray
    v: float | np.ndarray


@dataclass(frozen=True)
class Points:
    """An error model: the error is ``mw[i]`` with ``probability[i]``. One
    point at zero is no error."""

    mw: np.ndarray
    probability: np.ndarray


@dataclass(frozen=True)
class Expectation:
    """A risk measure: the expectation, priced at c^pen. The curve is
    π(z) = c^pen · Pr[error > z]."""

    c_pen: float


@dataclass(frozen=True)
class Maximum:
    """A risk measure: the maximum. Reserve must cover the largest error: a
    requirement, priced at c^shed."""


@dataclass(frozen=True)
class ORDC:
    """A reserve construct: the operator's model of the imbalance,
    ε_t = contingency_t + error, and the risk measure ρ that prices it.
    The contingency is the larger of the level R̲ (``min_contingency``) and the
    largest online unit's output and reserve, each unit weighted by
    ``multiple``: 0 leaves a unit out, 1 covers it, 2 covers it twice."""

    min_contingency: float  # R̲, MW
    multiple: np.ndarray  # (U,) the multiple of each unit's output and reserve the requirement covers
    error: Normal | Points
    risk_measure: Expectation | Maximum
    name: str = ""


def steps(ordc: ORDC, c_shed: float, n: int = 50) -> tuple[np.ndarray, np.ndarray]:
    """The curve π as steps. ``edges`` e_1 < … < e_S are MW of reserve above
    the contingency and ``prices`` are π_1, …, π_S: π_s prices reserve between
    e_{s−1} and e_s, the first step starts at zero reserve, and reserve above
    e_S is priced at zero. So the first step's width is contingency_t + e_1,
    at the top price, and the others' are w_s = e_s − e_{s−1}, each priced at
    the curve's height at its left edge. A normal error is cut into ``n``
    steps evenly spaced in price, so its tail below 1/n of c^pen is priced at
    zero. ``edges`` is (S,), or (S, T) for an error that differs by hour."""
    error, risk_measure = ordc.error, ordc.risk_measure
    if isinstance(error, Normal):
        exceed = np.arange(n - 1, 0, -1) / n  # Pr[error > e_s]
        edges = error.m + np.multiply.outer(norm.ppf(1.0 - exceed), error.v)
    else:
        order = np.argsort(error.mw)
        edges = np.asarray(error.mw, float)[order]
        exceed = np.maximum(1.0 - np.cumsum(np.asarray(error.probability, float)[order]), 0.0)
    edges = np.maximum(edges, 0.0)  # the top price up to the contingency
    if isinstance(risk_measure, Maximum):
        if isinstance(error, Normal):
            raise ValueError("the maximum of a normal error is unbounded")
        return edges[-1:], np.array([c_shed])
    prices = risk_measure.c_pen * np.concatenate([[1.0], exceed[:-1]])
    wide = (np.diff(edges, axis=0) > 0.0).reshape(len(edges) - 1, -1).any(axis=1)  # a step of zero width in every hour says nothing
    keep = np.concatenate([[True], wide])
    return edges[keep], prices[keep]


def named_ordcs(scenario: Scenario) -> dict[str, ORDC]:
    """The constructs, on the scenario's fleet and net-load error. A
    contingency is a thermal unit.
    ``ercot``: R̲ at twice the largest thermal unit's nameplate; the normal
    fit to the error with its mean shifted up by half its standard deviation;
    the expectation at VOLL less the highest fuel cost.
    ``pjm``: twice the largest online thermal unit, at least twice the largest
    unit's nameplate; PJM's second step as an error (zero, or the extended
    requirement with probability 300/850); the expectation at the $850 penalty.
    ``n-1``: the largest online thermal unit, at least the largest unit's
    nameplate, no error, the maximum: a hard requirement.
    The floors hold the requirement in hours when renewables serve all load
    and every thermal unit is off, where the largest online unit is zero."""
    thermal = (scenario.units @ ~scenario.renewable > 0).astype(float)
    largest = float((scenario.units @ (scenario.nameplate * ~scenario.renewable)).max())
    m, v = scenario.error_fit.m, scenario.error_fit.v
    second = PJM_SECOND_STEP / PJM_PENALTY
    extended = Points(np.array([0.0, PJM_EXTENDED * largest]), np.array([1.0 - second, second]))
    return {
        "ercot": ORDC(
            CONTINGENCY_MULTIPLE * largest, np.zeros(thermal.size), Normal(m + ERCOT_SHIFT * v, v),
            Expectation(VOLL - float(scenario.cost_gen.max())), "ercot",
        ),
        "pjm": ORDC(CONTINGENCY_MULTIPLE * largest, CONTINGENCY_MULTIPLE * thermal, extended, Expectation(PJM_PENALTY), "pjm"),
        "n-1": ORDC(largest, thermal, Points(np.zeros(1), np.ones(1)), Maximum(), "n-1"),
    }


@dataclass(frozen=True)
class Dispatch:
    """What 𝓜_ω(d, σ) determined: the load's consumption d and cleared reserve
    σ, generation g and reserve r, the other load shed s, prices (λ, μ, ν), the
    ORDC's cost C^ORDC_t, and the cost of each layer Cᵏ. ``d_bid`` is the bid it
    answered. Shapes (T,) unless noted."""

    d: np.ndarray  # consumption served
    sigma: np.ndarray  # reserve cleared from the load's offer
    g: np.ndarray  # (J, T) generation
    r: np.ndarray  # (J, T) generator reserve
    s: np.ndarray  # other load shed in dispatch, at c^shed
    lam: np.ndarray  # energy price λ
    mu: np.ndarray  # reserve price μ
    nu: np.ndarray  # (J, T) capacity rent ν
    C_ordc: np.ndarray  # the ORDC's cost C^ORDC_t = Σ_s π_s (w_st − z_st): expected imbalance reserve does not cover
    C_energy: np.ndarray  # cost of the energy layer, λ_t (d_sys_t − s_t): on load served, not on load shed
    C_res: np.ndarray  # cost of the reserve layer, μ_t (Σ_j r_jt + σ_t)
    C_inv: float  # cost of the investment layer for the window: annual Cⁱⁿᵛ × T/8760
    d_bid: np.ndarray  # the load's bid
    d_firm: np.ndarray  # the firm level the operator may not curtail below
    curtailable: bool  # the load declared a firm level, so d may sit below d_bid


def reserve(r, sigma, d, d_firm):
    """(T,) reserve held, R_t = Σ_j r_jt + σ_t + (d_t − dᶠⁱʳᵐ_t): generator
    reserve, the load's cleared offer, and its headroom above the firm level."""
    return cp.sum(r, axis=0) + sigma + (d - d_firm)


def rent(scenario: Scenario, dispatch: Dispatch) -> float:
    """The fleet's rent over the window, in $: its revenue above fuel and
    reserve offers, Σ_jt (λ_t − cᵍ_j) g_jt + (μ_t − cʳ_j) r_jt."""
    return float(
        np.sum((dispatch.lam - scenario.cost_gen[:, None]) * dispatch.g)
        + np.sum((dispatch.mu - scenario.cost_res[:, None]) * dispatch.r)
    )


def solve(problem: cp.Problem, solver: str, options: dict, what: str) -> None:
    """Solve, and raise if the program did not reach an optimum."""
    problem.solve(solver=solver, **options)
    if problem.status not in ("optimal", "optimal_inaccurate"):
        raise RuntimeError(f"{what} failed: {problem.status}")


@dataclass(frozen=True)
class Market:
    """The environment: the reserve construct ``ordc`` and the price c^shed on
    load shed. ``C_inv_year`` is the annual cost of the investment layer from
    :func:`C_inv`; ``clear`` prorates it to the window."""

    ordc: ORDC
    c_shed: float = VOLL
    C_inv_year: float | None = None
    solver: str = "GUROBI"
    solver_options: dict = field(default_factory=dict)

    # --- the objective and constraints, written once; used by clear, planner, S_hat --
    def C_ordc(self, scenario: Scenario, g, r, z):
        """C^ORDC_t = Σ_s π_s (w_st − z_st), the expected cost of the imbalance
        that reserve does not cover; z_st is how much of step s reserve fills.
        The first step's width is the contingency plus e_1. Where the
        contingency is the largest online unit that width moves with dispatch,
        so the step's unfilled part is max(0, w − z), one row per unit."""
        edges, prices = steps(self.ordc, self.c_shed)
        M = (scenario.units * self.ordc.multiple[:, None])[self.ordc.multiple > 0]
        contingency = self.ordc.min_contingency
        if M.shape[0] > 0:
            contingency = cp.maximum(contingency, cp.max(M @ (g + r), axis=0))
        cost = prices[0] * cp.pos(contingency + edges[0] - z[0])
        if len(edges) > 1:
            cost = cost + prices[1:] @ (np.diff(edges, axis=0).reshape(len(edges) - 1, -1) - z[1:])
        return cost

    def C_sys(self, scenario: Scenario, g, r, sigma, c_sigma, s, C_ordc):
        """System cost: Σ_t [Σ_j (cᵍ g + cʳ r) + c^σ σ + c^shed s + C^ORDC_t]."""
        cost = cp.sum(cp.multiply(scenario.cost_gen[:, None], g)) + cp.sum(
            cp.multiply(scenario.cost_res[:, None], r)
        )
        return (
            cost
            + cp.sum(cp.multiply(c_sigma, sigma))
            + self.c_shed * cp.sum(s)
            + cp.sum(C_ordc)
        )

    def constraints(self, scenario: Scenario, d, sigma, g, r, s, z, sigma_bid, d_firm) -> dict:
        """Balance (λ), capacity (ν), reserve (μ) and the load's offer, as
        named cvxpy constraints. Reserve held fills the ORDC's steps:
        R_t = Σ_s z_st."""
        d_sys = d + scenario.d_other
        cons = {"balance": cp.sum(g, axis=0) + s == d_sys}
        cons["capacity"] = g + r <= scenario.capacity
        if scenario.renewable.any():  # wind, solar and hydro do not offer reserve
            cons["renewable_reserve"] = r[np.flatnonzero(scenario.renewable), :] == 0
        cons["reserve"] = cp.sum(z, axis=0) == reserve(r, sigma, d, d_firm)  # dual: the height of the step in use, μ_t
        edges = steps(self.ordc, self.c_shed)[0]
        if len(edges) > 1:  # the first step's width is in C_ordc
            cons["steps"] = z[1:] <= np.diff(edges, axis=0).reshape(len(edges) - 1, -1)
        cons["offer"] = sigma <= sigma_bid
        return cons

    # --- dispatch ------------------------------------------------------------------
    def clear(
        self,
        scenario: Scenario,
        d_bid: np.ndarray,
        sigma_bid: np.ndarray,
        c_sigma: np.ndarray,
        d_firm: np.ndarray | None = None,
    ) -> Dispatch:
        """𝓜_ω(d, σ): dispatch against the load's bid (d_bid, sigma_bid) at offer
        price c^σ, minimizing C_sys plus the load's own curtailment at c^shed.
        ``d_firm`` is a curtailable load's firm level, ``None`` otherwise: the
        operator serves any d between dᶠⁱʳᵐ and the bid. A cut frees a MW for
        other load and loses a MW of headroom, which is reserve, so in a
        shortage the LP sheds other load first."""
        if self.C_inv_year is None:
            raise ValueError("clear needs Market.C_inv_year; see C_inv(market, windows(...))")
        T, J = scenario.T, scenario.J
        d_bid = np.asarray(d_bid, float)
        sigma_bid = np.broadcast_to(np.maximum(np.asarray(sigma_bid, float), 0.0), (T,))  # a solver's −1e-10 on σ ≥ 0 is no offer
        c_sigma = np.broadcast_to(np.asarray(c_sigma, float), (T,))
        curtailable = d_firm is not None
        d_firm = np.asarray(d_firm, float) if curtailable else d_bid

        d, sigma, s = cp.Variable(T), cp.Variable(T, nonneg=True), cp.Variable(T, nonneg=True)
        g, r = cp.Variable((J, T), nonneg=True), cp.Variable((J, T), nonneg=True)
        z = cp.Variable((steps(self.ordc, self.c_shed)[1].size, T), nonneg=True)
        C_ordc = self.C_ordc(scenario, g, r, z)

        cost = self.C_sys(scenario, g, r, sigma, c_sigma, s, C_ordc) + self.c_shed * cp.sum(d_bid - d)
        cons = self.constraints(scenario, d, sigma, g, r, s, z, sigma_bid, d_firm)
        cons["curtail"], cons["serve"] = d >= d_firm, d <= d_bid
        problem = cp.Problem(cp.Minimize(cost), list(cons.values()))
        solve(problem, self.solver, self.solver_options, "clearing")

        # cvxpy reports an equality dual as −∂cost/∂rhs. Balance has load on the right, so λ = −dual.
        # The reserve row has reserve on the right and more reserve lowers cost, so μ = +dual.
        lam, mu = -cons["balance"].dual_value, cons["reserve"].dual_value
        d, sigma, g, r, s = d.value, sigma.value, g.value, r.value, s.value
        return Dispatch(
            d=d,
            sigma=sigma,
            g=g,
            r=r,
            s=s,
            lam=lam,
            mu=mu,
            nu=cons["capacity"].dual_value,
            C_ordc=C_ordc.value,
            C_energy=lam * (d + scenario.d_other - s),
            C_res=mu * (r.sum(axis=0) + sigma),
            C_inv=float(self.C_inv_year) * T / HOURS_PER_YEAR,
            d_bid=d_bid,
            d_firm=d_firm,
            curtailable=curtailable,
        )


def baseline(market: Market, windows: list[Scenario]) -> list[Dispatch]:
    """B0 in each window: dispatch at (δ, 0). ``C_inv`` computes the
    investment pool from these dispatches, so they carry a pool of zero."""
    m = replace(market, C_inv_year=0.0)
    return [m.clear(s, s.delta, np.zeros(s.T), np.zeros(s.T)) for s in windows]


def C_inv(market: Market, windows: list[Scenario], cache: bool = True) -> float:
    """The annual cost of the investment layer, in $:
    max(0, Σ_j cⁱⁿᵛ_j ḡ_j − rent), the fleet's investment cost on nameplate
    less its rent on the B0 path, summed over the windows and scaled to 8760
    hours. Cached under ``~/.cache/flexload`` by this file's source, the
    market and the windows' data; the cache keeps the signed value."""
    key = None
    if cache:
        h = hashlib.sha1(Path(__file__).read_bytes())  # a change to the code is a new key
        h.update(repr((market.ordc.min_contingency, market.c_shed)).encode())
        for a in (*steps(market.ordc, market.c_shed), market.ordc.multiple):
            h.update(np.ascontiguousarray(a, dtype=float).tobytes())
        for s in windows:
            for a in (
                s.d_sys,
                s.capacity,
                s.cost_inv,
                s.cost_gen,
                s.cost_res,
                s.nameplate,
                s.unit,
                s.renewable,
                np.array([s.error_fit.m, s.error_fit.v]),
            ):
                h.update(np.ascontiguousarray(a).tobytes())
        key = Path.home() / ".cache" / "flexload" / "C_inv" / f"{h.hexdigest()}.json"
        if key.exists():
            return max(float(json.loads(key.read_text())["annual"]), 0.0)
    by_window = [rent(s, b0) for s, b0 in zip(windows, baseline(market, windows))]  # the fleet's rent in each window
    cost = float(np.sum(windows[0].cost_inv * windows[0].nameplate))
    annual = cost - float(np.sum(by_window)) * HOURS_PER_YEAR / sum(s.T for s in windows)
    if key is not None:
        key.parent.mkdir(parents=True, exist_ok=True)
        key.write_text(json.dumps({"annual": annual, "by_window": by_window, "starts": [s.start for s in windows]}))
    return max(annual, 0.0)
