# %% [markdown]
# # Figures for the slides
#
# Two figures, written to `notebooks/figures` and copied to `FLEXLOAD_OUT` when
# that folder exists: the three reserve constructs as demand curves, and one
# week of prices and consumption by workload under the ERCOT construct.
#
# Run it as a script, `uv run python notebooks/slides.py`; about a minute.

# %%
import os
import shutil
from dataclasses import replace
from pathlib import Path

import matplotlib
import numpy as np

import flexload as fl

matplotlib.use("Agg")
import matplotlib.pyplot as plt

# %%
# Settings: the walkthrough's.
T = 168  # hours per operating window: one week
WEEK = 29  # the week with the year's tightest hour
ALPHA = 0.1  # the data center's size, its share of system load
RESERVE_MARGIN = 0.06
RESERVE_OFFER = 0.1
WORKLOADS = ("training", "inference")
TITLE = {"n-1": "Hard requirement", "pjm": "PJM", "ercot": "ERCOT"}
BLUE, ORANGE, GREY = "#257de0", "#f47230", "0.45"

here = Path(__file__).parent if "__file__" in globals() else Path(".")
figures = here / "figures"
figures.mkdir(exist_ok=True)
dotenv = here.parent / ".env"
if dotenv.exists():  # KEY=VALUE lines; the environment wins
    for line in dotenv.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
OUT = Path(os.environ.get("FLEXLOAD_OUT", "")).expanduser()


def save(fig, name: str) -> None:
    """Write a figure to notebooks/figures and copy it to FLEXLOAD_OUT, if that folder exists."""
    fig.savefig(figures / name, dpi=200)
    print(f"figure saved to:\t{figures / name}")
    if os.environ.get("FLEXLOAD_OUT") and OUT.is_dir():
        shutil.copy(figures / name, OUT / name)


plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})

# %%
# The year and the week.
weeks = fl.windows(T=T, alpha=ALPHA, reserve_margin=RESERVE_MARGIN, reserve_offer=RESERVE_OFFER)
scenario = weeks[WEEK]
ordcs = fl.named_ordcs(scenario)

# %%
# The three constructs as demand curves: the price of the next MW of reserve
# against the reserve held. Each curve holds its top price up to its
# contingency level; the labels give that price and that level.
print("\nFigure: the three constructs")
R_MAX = 1400.0
fig, ax = plt.subplots(1, 3, figsize=(6.6, 2.3), sharey=True)
for a, name in zip(ax, ("n-1", "pjm", "ercot")):
    ordc = ordcs[name]
    edges, prices = fl.steps(ordc, fl.VOLL)
    x = np.concatenate([[0.0], ordc.min_contingency + edges, [R_MAX]])
    y = np.concatenate([prices, [0.0, 0.0]])
    a.step(x, y, where="post", color=BLUE, linewidth=1.6)
    a.set_title(TITLE[name], fontsize=10)
    a.set_xlabel("reserve held $R$ [MW]")
    a.set_xlim(0, R_MAX)
    a.set_xticks([0, 400, 800, 1200])
    a.text(20, prices[0] + 130, f"\\${prices[0]:,.0f} up to {x[1]:,.0f} MW", fontsize=8, color="0.25")
    print(f"{name}: top price [$/MWh]:\t{prices[0]:,.0f}\tup to [MW]:\t{x[1]:,.0f}\tpays to [MW]:\t{x[-2]:,.0f}")
pjm = ordcs["pjm"]
ax[1].text(
    950,
    350,
    f"\\${pjm.risk_measure.c_pen * pjm.error.probability[1]:,.0f} for\n{pjm.error.mw[1]:,.0f} MW more",
    fontsize=8,
    color="0.25",
)
ax[2].text(40, 700, "then the\npenalty times\nthe chance a\nnormal error\nexceeds $R$", fontsize=8, color="0.25")
ax[0].set_ylabel(r"reserve price $\pi(R)$ [\$/MWh]")
ax[0].set_ylim(0, 5600)
fig.tight_layout()
save(fig, "fig_constructs.png")

# %%
# One week under the ERCOT construct, one column per workload. Top: the energy
# price with the data center inflexible (B0) and at its best response (R, the
# exogenous price-taker). Bottom: its preferred profile, its best response and
# the planner's bid (B1).
print(f"\nFigure: prices and consumption, week {WEEK}, ERCOT")
market = fl.Market(ordcs["ercot"])
market = replace(market, C_inv_year=fl.C_inv(market, weeks))
types = {w: replace(fl.named_types(T, w)["mover"], name=w) for w in WORKLOADS}
hours = np.arange(T) / 24.0
fig, ax = plt.subplots(2, 2, figsize=(6.4, 3.7), sharex=True, sharey="row")
for col, w in enumerate(WORKLOADS):
    theta = types[w]
    offer = fl.c_sigma(theta, scenario.delta)
    b0 = market.clear(scenario, scenario.delta, np.zeros(T), offer)
    d_r, sigma_r = fl.best_response(theta, scenario, fl.Belief(b0, consistent=False), b0)
    r = market.clear(scenario, d_r, sigma_r, offer)
    d_b1, _ = fl.planner(theta, market, scenario)
    ax[0, col].plot(hours, b0.lam, color=GREY, linewidth=1.0, label="inflexible (B0)")
    ax[0, col].plot(hours, r.lam, color=ORANGE, linewidth=1.2, label="best response (R)")
    ax[1, col].plot(hours, scenario.delta, color=GREY, linewidth=1.0, label="inflexible (B0)")
    ax[1, col].plot(hours, r.d, color=ORANGE, linewidth=1.2, label="best response (R)")
    ax[1, col].plot(hours, d_b1, color=BLUE, linewidth=1.0, linestyle="--", label="planner (B1)")
    ax[0, col].set_title(f"{w}", fontsize=10)
    ax[1, col].set_xlabel(f"day of week {WEEK}")
    ax[1, col].set_xticks(range(8))
    print(
        f"{w}: hours with lambda > $1,000 at B0, at R [count]:\t{(b0.lam > 1000).sum()}, {(r.lam > 1000).sum()}"
        f"\tenergy at R less at B0 [MWh]:\t{(r.d - scenario.delta).sum():,.0f}"
    )
ax[0, 0].set_ylabel("energy price [\\$/MWh]")
ax[1, 0].set_ylabel("consumption [MW]")
handles, labels = ax[1, 0].get_legend_handles_labels()
fig.legend(handles, ["inflexible (B0)", "best response (R)", "planner (B1)"], frameon=False, fontsize=8, ncols=3, loc="lower center")
fig.tight_layout(rect=(0, 0.05, 1, 1))
save(fig, f"fig_response_week{WEEK}.png")
