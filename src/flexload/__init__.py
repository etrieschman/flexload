"""flexload: reserve constructs and tariffs for a price-responsive load, the report transcribed.

    weeks    = windows(T=168, alpha=0.1, reserve_margin=0.06)   # ω and δ: the year in operating windows
    market   = Market(named_ordcs(weeks[29])["ercot"])           # the environment: a reserve construct
    market   = replace(market, C_inv_year=C_inv(market, weeks))                      # annual cost of the investment layer
    scenario = weeks[29]
    theta    = named_types(scenario.T, "training")["mover"]            # θ
    b0       = market.clear(scenario, scenario.delta, 0, c_sigma(theta, scenario.delta))   # B0
    d, sigma = best_response(theta, scenario, Belief(b0, False), b0)                        # R, exogenous price-taker, under today's tariff
    dispatch = market.clear(scenario, d, sigma, c_sigma(theta, scenario.delta))
    charges  = settle(scenario, dispatch, b0)                                               # the bill under τ₀, by layer
    d1, s1 = planner(theta, market, scenario)                                             # B1
"""

from .load import FIRM, P, WORKLOAD, Belief, LoadType, S_hat, V, best_response, c_sigma, feasible, fixed_point, named_types, payoff, planner, welfare
from .realized import outcomes, shed, worst
from .metrics import fairness, respond, settle, summary, table, terms, tex
from .system import HOURS_PER_YEAR, VOLL, C_inv, Dispatch, Expectation, Market, Maximum, Normal, ORDC, Points, Scenario, baseline, margin, named_ordcs, rent, reserve, scenario, steps, tighten, windows
from .tariff import LAYERS, bill, peak_hour, share

__all__ = [
    "Belief", "C_inv", "Dispatch", "Expectation", "FIRM", "HOURS_PER_YEAR", "LAYERS", "LoadType", "Market", "Maximum", "Normal", "ORDC", "P", "Points", "S_hat", "Scenario",
    "V", "VOLL", "WORKLOAD", "baseline", "best_response", "bill", "c_sigma", "fairness", "feasible",
    "fixed_point", "margin", "named_ordcs", "named_types", "outcomes", "payoff", "peak_hour", "planner",
    "rent", "reserve", "respond", "scenario", "settle", "shed", "share", "steps", "summary", "table", "terms", "tex", "tighten", "welfare", "windows", "worst",
]
