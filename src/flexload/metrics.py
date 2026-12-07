"""Settlement, welfare, the outcomes, and the loop that fills the operator's
table, one row per (type, construct, window).

Outcomes: expected welfare Ŝ at B0, B1 and R; efficiency Ŝ^B1 − Ŝ^R; the bills and
fairness; and, once the imbalance realizes, load shed and realized welfare
(``realized.outcomes``).
"""

from __future__ import annotations

from itertools import product
from pathlib import Path

import numpy as np
import polars as pl

from .load import V, Belief, LoadType, best_response, c_sigma, fixed_point, planner, welfare
from .realized import outcomes
from .system import Dispatch, Market, Scenario, rent
from .tariff import LAYERS, bill, peak_hour


# ----------------------------------------------------------------------------
# settlement
# ----------------------------------------------------------------------------
def settle(scenario: Scenario, dispatch: Dispatch, b0: Dispatch, own: bool = True) -> dict[str, float]:
    """The bill in dollars, by layer plus the credit. ``dispatch`` is the
    dispatch at the bid, ``b0`` the one at (δ, 0). ``own=False`` bills everyone
    else as one load: d and d° swapped and σ = 0, so the credit is zero."""
    peak = peak_hour(scenario.d_sys)
    if own:
        charges = bill(dispatch.d, dispatch.sigma, dispatch, scenario.d_other, b0, peak)
    else:
        charges = bill(scenario.d_other, np.zeros(scenario.T), dispatch, dispatch.d, b0, peak)
    return {k: float(v.value) for k, v in charges.items()}


# ----------------------------------------------------------------------------
# outcomes at dispatch
# ----------------------------------------------------------------------------
def fairness(scenario: Scenario, responding: Dispatch, b0: Dispatch) -> dict[str, float]:
    """Bᵏ(d°)|R − Bᵏ(d°)|B0: how everyone else's bill moves when the load
    responds, against the bill before it did. Positive: others pay more."""
    at_r = settle(scenario, responding, b0, own=False)
    at_b0 = settle(scenario, b0, b0, own=False)
    return {k: at_r[k] - at_b0[k] for k in LAYERS}


def terms(theta: LoadType, market: Market, scenario: Scenario, dispatch: Dispatch) -> dict[str, float]:
    """The terms of Ŝ at a dispatch, in dollars: the load's value V, fuel
    Σ cᵍ g, the reserve offers Σ cʳ r, the other load shed in dispatch at
    c^shed, and the ORDC's cost C^ORDC. Ŝ = V − fuel − offers − shed − C^ORDC;
    S replaces C^ORDC with the realized shed at c^shed."""
    return {
        "V": float(V(theta, scenario.delta, dispatch.d, dispatch.sigma).value),
        "fuel": float(np.sum(scenario.cost_gen[:, None] * dispatch.g)),
        "offers": float(np.sum(scenario.cost_res[:, None] * dispatch.r)),
        "shed_dispatch": market.c_shed * float(dispatch.s.sum()),
        "C_ordc": float(dispatch.C_ordc.sum()),
    }


# ----------------------------------------------------------------------------
# one row of the operator's table
# ----------------------------------------------------------------------------
def respond(
    theta: LoadType, market: Market, scenario: Scenario, consistent: bool = False
) -> tuple[Dispatch, Dispatch, Dispatch, list[float]]:
    """R: the load's response as an exogenous price-taker (the clearing at
    (δ, 0), the posted rate, consumption as bid) or, if ``consistent``, as the
    consistent one (the fixed point, knowing its share, cut to dᶠⁱʳᵐ where the
    last clearing cut it). Returns the dispatch at the response, b0, the
    dispatch the bid answered to, and the fixed point's bid changes (empty when
    exogenous)."""
    delta, T = scenario.delta, scenario.T
    offer, d_firm = c_sigma(theta, delta), theta.d_firm(delta)
    b0 = market.clear(scenario, delta, np.zeros(T), offer, d_firm)
    if consistent:
        dispatch, believed, history = fixed_point(theta, market, scenario, b0)
        return dispatch, b0, believed, history
    d_bid, sigma_bid = best_response(theta, scenario, Belief(b0, consistent=False), b0, solver=market.solver)
    return market.clear(scenario, d_bid, sigma_bid, offer, d_firm), b0, b0, []


def summary(
    theta: LoadType,
    market: Market,
    scenario: Scenario,
    consistent: bool = False,
    bid_b1: tuple | None = None,
    draws: int = 200,
) -> dict:
    """One row. At dispatch: expected welfare Ŝ at B0, B1 and R; the value of flexibility
    Ŝ^B1 − Ŝ^B0 and what the tariff loses of it, Ŝ^B1 − Ŝ^R; the load's bill at
    B0 and R and everyone else's at B0; everyone else's bill change by layer
    (fairness); the fleet's rent at B0 and R; and the fixed point's iterations
    and last change (None when exogenous). At B0 (keys ending ``_b0``) and at
    R: the ``terms`` of Ŝ, and ``realized.outcomes`` once the imbalance
    realizes. ``bid_b1`` is the planner's bid
    ``(d_bid, σ_bid)`` if already solved."""
    dispatch, b0, believed, history = respond(theta, market, scenario, consistent)
    d1, s1 = planner(theta, market, scenario) if bid_b1 is None else bid_b1
    planned = market.clear(scenario, d1, s1, c_sigma(theta, scenario.delta), theta.d_firm(scenario.delta))
    charges, charges_b0 = (settle(scenario, x, b0) for x in (dispatch, b0))
    S_hat_B0, S_hat_R, S_hat_B1 = (welfare(theta, market, scenario, x) for x in (b0, dispatch, planned))
    realized = {}
    for at, x in (("_b0", b0), ("", dispatch)):
        realized |= {f"{k}{at}": v for k, v in (terms(theta, market, scenario, x) | outcomes(theta, market, scenario, x, draws)).items()}
    return {
        "type": theta.name,
        "construct": market.ordc.name,
        "consistent": consistent,
        "start": scenario.start,
        "S_hat_B0": S_hat_B0,
        "S_hat_B1": S_hat_B1,
        "S_hat_R": S_hat_R,
        "value_of_flexibility": S_hat_B1 - S_hat_B0,
        "efficiency": S_hat_B1 - S_hat_R,
        "bill_total": sum(charges.values()),
        "bill_b0_total": sum(charges_b0.values()),
        "bill_other_b0_total": sum(settle(scenario, b0, b0, own=False).values()),
        **{f"fairness_{k}": v for k, v in fairness(scenario, dispatch, b0).items()},
        "rent_b0": rent(scenario, b0),
        "rent": rent(scenario, dispatch),
        **realized,
        "iterations": len(history) or None,
        "last_change": history[-1] if history else None,
    }


def table(types: dict[str, LoadType], markets: list[Market], scenarios: list[Scenario], consistent: bool = False) -> pl.DataFrame:
    """The operator's table: one row per (type, construct, window)."""
    return pl.DataFrame([summary(theta, market, scenario, consistent) for theta, market, scenario in product(types.values(), markets, scenarios)])


# ----------------------------------------------------------------------------
# a table for the report
# ----------------------------------------------------------------------------
def tex(
    table: pl.DataFrame,
    path: str | Path,
    digits: int | dict[str, int] = 0,
    groups: dict[str, list[str]] | None = None,
) -> None:
    """Write ``table`` as a booktabs ``tabular`` for ``\\input`` inside a table
    environment the document controls. Column names are the headers, with
    LaTeX's special characters escaped, as in every string cell, unless the
    name holds a backslash or is wrapped in ``$``, in which case it is LaTeX
    and written as given; a unit in
    brackets at the end of a name, as in ``rent [M$]``, goes on a second
    header row. Floats get ``digits`` decimals, one number for every column
    or a dict by column name with ``"*"`` for the rest; integers get none;
    both get thousands separators; nulls print as --. ``groups`` maps a header that spans several
    adjacent columns to their names; it adds a first header row with the
    spans."""

    def text(v: str) -> str:
        if "\\" in v or (v.startswith("$") and v.endswith("$")):  # written in LaTeX already
            return v
        return "".join("\\" + c if c in "$%&#_" else f"${c}$" if c in "<>" else c for c in v)

    def cell(v, d: int) -> str:
        if v is None or (isinstance(v, float) and np.isnan(v)):
            return "--"
        if isinstance(v, float):
            return f"{round(v, d) or 0.0:,.{d}f}"  # no −0
        return f"{v:,d}" if isinstance(v, int) else text(str(v))

    by_column = digits if isinstance(digits, dict) else {"*": digits}
    decimals = [by_column.get(c, by_column.get("*", 0)) for c in table.columns]

    align = "".join("r" if dt.is_numeric() else "l" for dt in table.dtypes)
    names = [c.split(" [")[0] for c in table.columns]
    units = ["[" + c.split(" [", 1)[1] if " [" in c else "" for c in table.columns]
    header = [" & ".join(text(c) for c in names) + r" \\"]
    if any(units):
        header.append(" & ".join(text(u) for u in units) + r" \\")
    if groups:
        cols, cells, rules = list(table.columns), [""] * table.width, []
        for name, members in groups.items():
            idx = [cols.index(c) for c in members]
            a, b = min(idx), max(idx)
            if idx != list(range(a, b + 1)):
                raise ValueError(f"group {name!r} must span adjacent columns")
            cells[a] = rf"\multicolumn{{{b - a + 1}}}{{c}}{{{text(name)}}}"
            cells[a + 1 : b + 1] = [None] * (b - a)
            rules.append(rf"\cmidrule(lr){{{a + 1}-{b + 1}}}")
        header = [" & ".join(c for c in cells if c is not None) + r" \\", " ".join(rules), *header]
    lines = [
        rf"\begin{{tabular}}{{@{{}}{align}@{{}}}}",
        r"\toprule",
        *header,
        r"\midrule",
        *(" & ".join(cell(v, d) for v, d in zip(row, decimals)) + r" \\" for row in table.iter_rows()),
        r"\bottomrule",
        r"\end{tabular}",
    ]
    Path(path).write_text("\n".join(lines) + "\n")
