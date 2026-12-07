# %% [markdown]
# # flexload walkthrough
#
# One operating window of the game, as the report's timeline plays it: the
# operator commits to a reserve construct; the data center forms its belief and
# bids; dispatch clears and the bill settles under today's tariff; the
# imbalance realizes and load is shed where reserve falls short. Then the two
# benchmarks (B0, B1), the consistent price-taker, the table over the two
# workloads, and one figure. The results tables are in `results.py`.
#
# Run it as a script, `uv run python notebooks/walkthrough.py`, or cell by cell
# in the `flexload (uv)` kernel. The first code cell holds every setting: the
# window, the data center's size and workload, the construct, the reserve
# margin. Each later cell prints what it does. The RTS-GMLC data is fetched
# once into `~/.cache/rts_gmlc`; the first run downloads it. The report (§3)
# has the model; `docs/assumptions.md` has every choice the report does not
# make.


# %%
import time
from dataclasses import replace
from pathlib import Path

import matplotlib
import numpy as np
import polars as pl
import rts_gmlc as rts

import flexload as fl

matplotlib.use("Agg")
import matplotlib.pyplot as plt

pl.Config.set_tbl_rows(-1)  # every row
pl.Config.set_tbl_cols(-1)  # every column
pl.Config.set_tbl_width_chars(1000)
pl.Config.set_fmt_str_lengths(100)
np.set_printoptions(precision=1, suppress=True, linewidth=140)

# %%
# Settings. Every knob the walkthrough turns is here.
print("\nSettings")
T = 168  # hours per operating window: one week
WEEK = 29  # the window shown: late July, the week with the year's tightest hour
ALPHA = 0.1  # the data center's size, its share of system load
RESERVE_MARGIN = 0.06  # spare capacity at the year's tightest hour (the default)
RESERVE_OFFER = 0.1  # cʳⱼ = RESERVE_OFFER × cᵍⱼ; RTS-GMLC does not give reserve offers
CONSTRUCT = (
    "ercot"  # "ercot" (a curve), "pjm" (two steps) or "n-1" (a hard requirement)
)
WORKLOAD = "training"  # or "inference": what the data center runs, which sets (psi, chi, beta, A, kappa)
WORKLOADS = ("training", "inference")  # both, for the table and the figure
DRAWS = 200  # draws of the realized imbalance
SETTING = f"{CONSTRUCT}, {WORKLOAD} data center"  # what the single-run cells show
print(f"RTS-GMLC data folder:\t{rts.data_root()}")
print(f"RTS-GMLC git ref:\t{rts.REF[:8]}")

# %%
# The operator commits. `windows` cuts the year into T-hour windows and scales
# load so the year's tightest hour has the reserve margin. `Market` holds the
# reserve construct; `C_inv` is the annual cost of the investment layer from a
# B0 run over the year (cached). The data center is the paper's: firm, buying
# all its energy at wholesale, selling no reserve (the `mover` type), with the
# workload's (psi, chi, beta, A, kappa). The tariff is today's in every run.
print(
    f"\nThe operator commits: the {CONSTRUCT} construct; week {WEEK}, size {ALPHA:.0%}, margin {RESERVE_MARGIN:.0%}"
)
t0 = time.time()
weeks = fl.windows(
    T=T, alpha=ALPHA, reserve_margin=RESERVE_MARGIN, reserve_offer=RESERVE_OFFER
)
scenario = weeks[WEEK]
market = fl.Market(fl.named_ordcs(scenario)[CONSTRUCT])
market = replace(market, C_inv_year=fl.C_inv(market, weeks))
types = {
    w: replace(fl.named_types(T, w)["mover"], name=w) for w in WORKLOADS
}  # the data center under each workload
theta = types[WORKLOAD]
offer = fl.c_sigma(theta, scenario.delta)
edges, prices = fl.steps(
    market.ordc, market.c_shed
)  # the ORDC as steps: MW of reserve above the contingency, and the price below each edge
steps = list(zip(edges.round().tolist(), prices.round().tolist()))
print(f"setup time [s]:\t{time.time() - t0:.0f}")
print(f"hours in the window T:\t{scenario.T}")
print(f"generator offer blocks J:\t{scenario.J}")
print(f"physical units:\t{scenario.units.shape[0]}")
print(f"peak system load [MW]:\t{scenario.d_sys.max():,.0f}")
delta_range = f"{scenario.delta.min():,.0f}-{scenario.delta.max():,.0f}"
print(f"data center's preferred profile delta, min-max [MW]:\t{delta_range}")
print(f"this window's tightest-hour margin [fraction]:\t{fl.margin(scenario):.3f}")
print(f"ex-ante peak hour t* [hour of window]:\t{int(np.argmax(scenario.d_sys))}")
print(f"annual investment-layer cost C_inv [M$]:\t{market.C_inv_year / 1e6:,.1f}")
print(f"this window's share of C_inv [M$]:\t{market.C_inv_year * T / 8760 / 1e6:,.2f}")
print(
    f"within-hour net-load error, normal fit (m, v) [MW]:\t{scenario.error_fit.m:,.0f}, {scenario.error_fit.v:,.0f}"
)
print(
    f"ORDC first steps (edge above the contingency [MW], price below it [$/MWh]):\n\t{steps[:4]} ..."
)

# %%
# The data center's belief, as an exogenous price-taker: the clearing at the
# preferred profile with no reserve offered. This dispatch is also B0.
print(
    f"\nThe data center's belief, exogenous: dispatch at the preferred profile (B0) under {CONSTRUCT}; the same for both workloads"
)
t0 = time.time()
b0 = market.clear(scenario, scenario.delta, np.zeros(T), offer)
print(f"clearing time [s]:\t{time.time() - t0:.1f}")
print(f"energy price lambda, mean [$/MWh]:\t{b0.lam.mean():.1f}")
print(f"energy price lambda, max [$/MWh]:\t{b0.lam.max():.1f}")
print(f"hours with a positive reserve price mu [count]:\t{(b0.mu > 1e-6).sum()}")
print(f"energy layer cost over the window [M$]:\t{b0.C_energy.sum() / 1e6:,.2f}")
print(f"reserve layer cost over the window [M$]:\t{b0.C_res.sum() / 1e6:,.2f}")
print(f"investment layer cost over the window [M$]:\t{b0.C_inv / 1e6:,.2f}")

# %%
# The data center bids. The exogenous price-taker solves its QP taking the B0
# prices, layer costs and posted rates as given; the result is the bid.
print(f"\nThe data center bids: {SETTING}, exogenous belief")
d_bid, sigma_bid = fl.best_response(
    theta, scenario, fl.Belief(b0, consistent=False), b0
)
shift = np.abs(d_bid - scenario.delta)
print(
    f"energy moved away from delta over the window [MWh]:\t{shift.sum():,.0f}",
    f"({shift.sum() / scenario.delta.sum():,.2%})",
)
print(f"hours moved most [hour of window]:\t{np.argsort(-shift)[:8]}")
print(
    f"largest hour-to-hour swing in the bid [MW]:\t{np.abs(np.diff(d_bid)).max():,.0f} (in delta: {np.abs(np.diff(scenario.delta)).max():,.0f})"
)

# %%
# Dispatch clears at the bid: what the data center consumed, the prices, the
# cost of each layer. The gap between the believed energy price and the one at
# the bid is the belief's error.
print(f"\nDispatch clears at the bid: {SETTING}, exogenous belief")
dispatch = market.clear(scenario, d_bid, sigma_bid, offer)
print(f"energy bid [MWh]:\t{d_bid.sum():,.0f}")
print(f"energy served [MWh]:\t{dispatch.d.sum():,.0f}")
price_error = np.abs(b0.lam - dispatch.lam).mean()
print(f"mean |believed lambda - lambda at the bid| [$/MWh]:\t{price_error:.1f}")

# %%
# The bill settles at the dispatch, for the data center at B0 and at R.
print(f"\nThe bill settles: {SETTING}, at B0 and at R under the exogenous belief")
bill_b0 = fl.settle(scenario, b0, b0)
bill_r = fl.settle(scenario, dispatch, b0)
bills = {"layer": list(bill_b0)}
bills["B0 [$]"], bills["R, exogenous belief [$]"] = (
    list(bill_b0.values()),
    list(bill_r.values()),
)
print("bill by layer:")
print(pl.DataFrame(bills))

# %%
# The other belief, the consistent price-taker. Bid, clear at the bid, make
# that dispatch the belief, repeat until the bid stops moving; the data center knows its own
# share. Harmonic damping averages out the cycle a step merit order can
# produce.
print(
    f"\nThe consistent price-taker: belief, bid and clearing iterated to a fixed point; {SETTING}"
)
t0 = time.time()
dispatch_c, believed, history = fl.fixed_point(
    theta, market, scenario, b0, max_iter=20, damping=None
)
print(f"rounds [count]:\t{len(history)}")
print(f"fixed-point time [s]:\t{time.time() - t0:.0f}")
print(f"last change in the bid [MW]:\t{history[-1]:.2f}")
S_hat_R = fl.welfare(theta, market, scenario, dispatch)
S_hat_R_c = fl.welfare(theta, market, scenario, dispatch_c)
print(f"S_hat at R, exogenous belief [$]:\t{S_hat_R:,.0f}")
print(f"S_hat at R, consistent belief [$]:\t{S_hat_R_c:,.0f}")

# %%
# The imbalance realizes: units trip at their outage rates, net load follows
# the year's five-minute path, and the data center's consumption varies with
# sd kappa × d_t. Load is shed where reserve falls short. `outcomes` draws the
# window DRAWS times and reads the shed, the worst hour under one trip, and
# realized welfare S, which is S_hat with the ORDC's cost replaced by shed at
# c^shed. One row per workload and strategy: B0, and R under each belief.
# `at` keeps each dispatch for the figure.
print(
    f"\nThe imbalance realizes: {CONSTRUCT}, both workloads, B0 and R under each belief ({DRAWS} draws)"
)
t0 = time.time()
at = {}  # (workload, strategy) -> dispatch
rows = []
for w in WORKLOADS:
    th, offer_w = types[w], fl.c_sigma(types[w], scenario.delta)
    d_w, s_w = fl.best_response(th, scenario, fl.Belief(b0, consistent=False), b0)
    at[w, "B0"] = b0
    at[w, "R, exogenous belief"] = market.clear(scenario, d_w, s_w, offer_w)
    at[w, "R, consistent belief"] = fl.fixed_point(
        th, market, scenario, b0, max_iter=20, damping=None
    )[0]
    for strategy in ("B0", "R, exogenous belief", "R, consistent belief"):
        out = fl.outcomes(th, market, scenario, at[w, strategy], DRAWS)
        mwh = np.array(out["shed_draws"])
        rows.append(
            {
                "workload": w,
                "strategy": strategy,
                "lowest reserve [MW]": out["reserve_min"],
                "shed, mean over draws [MWh]": mwh.mean(),
                "shed, worst draw [MWh]": mwh.max(),
                "shed if the largest unit trips, worst hour [MW]": out["worst_1"],
                "S_hat [M$]": fl.welfare(th, market, scenario, at[w, strategy]) / 1e6,
                "realized welfare S [M$]": out["S_realized"] / 1e6,
            }
        )
print(f"time [s]:\t{time.time() - t0:.0f}")
print(pl.DataFrame(rows))

# %%
# Benchmarks. B0 is the dispatch at the preferred profile. B1 is the planner,
# which chooses the bid to maximize welfare. `summary` collects one row:
# welfare at B0, B1 and R, efficiency (S_hat_B1 - S_hat_R), the value of
# flexibility (S_hat_B1 - S_hat_B0), the bill.
print(f"\nBenchmarks: B0 and B1 against R; {SETTING}")
t0 = time.time()
d_b1, sigma_b1 = fl.planner(theta, market, scenario)
print(f"planner time [s]:\t{time.time() - t0:.1f}")
row = fl.summary(theta, market, scenario, bid_b1=(d_b1, sigma_b1), draws=DRAWS)
for k, label in (
    ("S_hat_B0", "S_hat at B0"),
    ("S_hat_B1", "S_hat at B1"),
    ("S_hat_R", "S_hat at R, exogenous belief"),
    ("value_of_flexibility", "value of flexibility, B1 less B0"),
    ("efficiency", "lost to the tariff, B1 less R under the exogenous belief"),
    ("bill_total", "the data center's bill at R, exogenous belief"),
):
    print(f"{label} [$]:\t{row[k]:,.0f}")
print(f"S_hat at R, consistent belief [$]:\t{S_hat_R_c:,.0f}")
print(
    f"lost to the tariff, B1 less R under the consistent belief [$]:\t{row['S_hat_B1'] - S_hat_R_c:,.0f}"
)

# %%
# The table: belief, bid, clearing, settlement and both benchmarks under
# today's tariff, one row per workload and belief; `summary` is the row
# `results.py` fills over the weeks.
print(f"\nThe table: one row per workload and belief; {CONSTRUCT}")
t0 = time.time()
table = pl.concat(
    [
        fl.table(types, [market], [scenario], consistent=c).with_columns(
            pl.lit(belief).alias("belief")
        )
        for belief, c in (("exogenous", False), ("consistent", True))
    ],
    how="diagonal_relaxed",  # the fixed point's columns are null under the exogenous belief
)
print(f"table time [s]:\t{time.time() - t0:.0f}")
print("S_hat at B0, B1 and R, and the two differences [$]:")
print(
    table.select(
        "construct",
        pl.col("type").alias("workload"),
        "belief",
        "S_hat_B0",
        "S_hat_B1",
        "S_hat_R",
        "value_of_flexibility",
        "efficiency",
    )
)

# %%
# Figure, one column per workload. Top: the energy price at B0 and at R under
# each belief, by hour. Bottom: consumption at B0 (the preferred profile), at
# R under each belief, and at B1. Saved to notebooks/figures.
print("\nFigure: prices and consumption on the window, by workload")
here = Path(__file__).parent if "__file__" in globals() else Path(".")
out = here / "figures"
out.mkdir(exist_ok=True)
line = dict(linewidth=1.0, alpha=0.6)
fig, ax = plt.subplots(
    2, len(WORKLOADS), figsize=(6 * len(WORKLOADS), 6), sharex=True, sharey="row"
)
for col, w in enumerate(WORKLOADS):
    d1_w, _ = fl.planner(types[w], market, scenario)
    for strategy in ("B0", "R, exogenous belief", "R, consistent belief"):
        ax[0, col].plot(at[w, strategy].lam, label=strategy, **line)
        ax[1, col].plot(at[w, strategy].d, label=strategy, **line)
    ax[1, col].plot(d1_w, label="B1", **line)
    ax[0, col].set_title(f"{w} data center, {CONSTRUCT}")
    ax[1, col].set_xlabel("hour of window")
ax[0, 0].set_ylabel("energy price [$/MWh]")
ax[1, 0].set_ylabel("consumption [MW]")
ax[0, 1].legend()
ax[1, 1].legend()
fig.tight_layout()
fig.savefig(out / f"walkthrough_week{WEEK}.png", dpi=120)
print(f"figure saved to:\t{out / f'walkthrough_week{WEEK}.png'}")

# %%
