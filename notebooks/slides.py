# %% [markdown]
# # Tables and figures for the slides
#
# The slides show the constructs in `CONSTRUCTS`. Six tables, written to
# `notebooks/tables` as .tex for `\input`: one for each results slide, with its
# rows and columns taken from the .csv tables `results.py` and `learning.py`
# write, so those run first, and Tables 0 to 2 for the appendix. The RQ3 and
# RQ4 tables have the same columns in the same order. Two figures, written to
# `notebooks/figures`: the reserve constructs as demand curves, and one week of
# prices and consumption by workload under the ERCOT construct. Each file is
# copied to `FLEXLOAD_OUT` when that folder exists.
#
# Run it as a script, `uv run python notebooks/slides.py`; about a minute.

# %%
import os
import re
import shutil
from dataclasses import replace
from pathlib import Path

import matplotlib
import numpy as np
import polars as pl

import flexload as fl

matplotlib.use("Agg")
import matplotlib.pyplot as plt

pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_width_chars(1000)

# %%
# Settings: the walkthrough's.
T = 168  # hours per operating window: one week
WEEK = 29  # the week with the year's tightest hour
ALPHA = 0.1  # the data center's size, its share of system load
RESERVE_MARGIN = 0.06
RESERVE_OFFER = 0.1
WORKLOADS = ("training", "inference")
CONSTRUCTS = ("pjm", "ercot")  # the constructs the slides show; the panels of their figure, left to right
NAME = {"n-1": "hard requirement", "pjm": "PJM", "ercot": "ERCOT"}
BLUE, ORANGE, GREY = "#257de0", "#f47230", "0.45"

here = Path(__file__).parent if "__file__" in globals() else Path(".")
figures = here / "figures"
figures.mkdir(exist_ok=True)
tables = here / "tables"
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


def save_table(table: pl.DataFrame, name: str, digits: int | dict[str, int] = 0, groups: dict | None = None) -> None:
    """Print a table and write it as .tex to notebooks/tables, a minus sign on
    each negative number; copy it to FLEXLOAD_OUT, if that folder exists."""
    print(table)
    path = tables / f"{name}.tex"
    fl.tex(table, path, digits=digits, groups=groups)
    path.write_text(re.sub(r"(^|& )-(?=\d)", r"\1$-$", path.read_text(), flags=re.M))
    if os.environ.get("FLEXLOAD_OUT") and OUT.is_dir():
        shutil.copy(path, OUT / path.name)


plt.rcParams.update({"font.size": 9, "axes.spines.top": False, "axes.spines.right": False})

# %%
# The year and the week.
weeks = fl.windows(T=T, alpha=ALPHA, reserve_margin=RESERVE_MARGIN, reserve_offer=RESERVE_OFFER)
scenario = weeks[WEEK]
ordcs = fl.named_ordcs(scenario)

# %%
# The tables. Table 0 is the constructs at B0, Table 1 is RQ1 and RQ2, Table 2
# is RQ3 (results.py), each with the rows of CONSTRUCTS; Table 4 is RQ4
# (learning.py), on the ERCOT construct.
table_0, table_1, table_2 = (pl.read_csv(tables / f"table_{i}.csv").filter(pl.col("construct").is_in(CONSTRUCTS)) for i in (0, 1, 2))
table_4 = pl.read_csv(tables / "table_4.csv")
construct = pl.col("construct").replace(NAME)
STRATEGY = pl.col("strategy").replace({"B0": "inflexible (B0)", "R": "best response (R)"}).alias("data center")

# The appendix: Tables 0 to 2 as the report prints them.
print("\nSlide tables, appendix: Tables 0 to 2")
save_table(table_0.with_columns(construct), "slide_table_0")
save_table(table_1.with_columns(construct), "slide_table_1", digits={"flexibility [M$]": 3, "*": 1})
save_table(table_2.with_columns(construct), "slide_table_2", digits={"fuel [M$]": 0, "*": 1})

print("\nSlide table, RQ1 and RQ2: over the year")
save_table(
    table_1.select(
        "workload",
        construct,
        "flexibility [M$]",
        pl.col("efficiency [%]").alias("lost to the tariff [%]"),
        pl.col(r"$\Delta\Phi(d)$ [% of bill at B0]").alias("data center's bill [% change]"),
        pl.col(r"$\Delta\Phi(d^\circ)$ [% of bill at B0]").alias("others' bill [% change]"),
        "rent, B0 [% of fixed cost]",
        "rent, R [% of fixed cost]",
    ),
    "slide_rq12",
    digits={"flexibility [M$]": 1, "*": 0},
    groups={
        "RQ1: value of flexibility": ["flexibility [M$]", "lost to the tariff [%]", "data center's bill [% change]", "others' bill [% change]"],
        "RQ2: generator investment recovery": ["rent, B0 [% of fixed cost]", "rent, R [% of fixed cost]"],
    },
)

print("\nSlide table, RQ3: training, inflexible and at its best response")
save_table(
    table_2.filter(pl.col("workload") == "training")
    .sort(pl.col("construct").cast(pl.Enum(CONSTRUCTS)), maintain_order=True)
    .select(
        construct,
        STRATEGY,
        "reserve held [mean, MW]",
        "reserve cost [M$]",
        pl.col("shed in ops. [mean, MWh]").alias("mean"),
        pl.col("shed in ops. [worst 5%, MWh]").alias("worst 5%"),
    ),
    "slide_rq3",
    digits={"mean": 1, "*": 0},
    groups={"unserved energy [MWh]": ["mean", "worst 5%"]},
)

print("\nSlide table, RQ4: training, inflexible and at its best response, by operator")
save_table(
    table_4.filter(pl.col("workload") == "training").select(
        pl.col("operator").replace({"fixed": "fixed curve"}),
        STRATEGY,
        "reserve held [mean, MW]",
        "reserve cost [M$]",
        pl.col("shed in ops. [mean, MWh]").alias("mean"),
        pl.col("shed in ops. [worst 5%, MWh]").alias("worst 5%"),
        "rent [% of fixed cost]",
    ),
    "slide_rq4",
    digits={"mean": 1, "*": 0},
    groups={"unserved energy [MWh]": ["mean", "worst 5%"]},
)

# The numbers the slides' bullets quote, to check them against: the bill changes
# in M$, and reserve cost and unserved energy at B0 and at R.
print("\nFor the bullets")
print(table_1.select("workload", "construct", r"$\Delta\Phi(d)$ [M$]", r"$\Delta\Phi(d^\circ)$ [M$]"))
print(table_2.select("workload", "construct", "strategy", "reserve cost [M$]", "shed in ops. [mean, MWh]"))
print(table_4.drop("shed in ops. [worst 5%, MWh]"))

# %%
# The constructs as demand curves: the price of the next MW of reserve
# against the reserve held. Each curve holds its top price up to its
# contingency level; the labels give that price and that level.
print("\nFigure: the constructs")
R_MAX = 1400.0
fig, ax = plt.subplots(1, len(CONSTRUCTS), figsize=(6.6, 2.3), sharey=True)
ax = dict(zip(CONSTRUCTS, ax))
for name, a in ax.items():
    ordc = ordcs[name]
    edges, prices = fl.steps(ordc, fl.VOLL)
    x = np.concatenate([[0.0], ordc.min_contingency + edges, [R_MAX]])
    y = np.concatenate([prices, [0.0, 0.0]])
    a.step(x, y, where="post", color=BLUE, linewidth=1.6)
    a.set_title(NAME[name][0].upper() + NAME[name][1:], fontsize=10)
    a.set_xlabel("reserve held $R$ [MW]")
    a.set_xlim(0, R_MAX)
    a.set_xticks([0, 400, 800, 1200])
    a.text(20, prices[0] + 130, f"\\${prices[0]:,.0f} up to {x[1]:,.0f} MW", fontsize=8, color="0.25")
    print(f"{name}: top price [$/MWh]:\t{prices[0]:,.0f}\tup to [MW]:\t{x[1]:,.0f}\tpays to [MW]:\t{x[-2]:,.0f}")
if "pjm" in ax:  # the second step, labeled above the first step's label
    pjm = ordcs["pjm"]
    second = pjm.risk_measure.c_pen * pjm.error.probability[1]
    ax["pjm"].annotate(
        f"then \\${second:,.0f}\nfor {pjm.error.mw[1]:,.0f} MW",
        xy=(pjm.min_contingency + fl.steps(pjm, fl.VOLL)[0][0] + pjm.error.mw[1] / 2, second),
        xytext=(960, 1750),
        fontsize=8,
        color="0.25",
        arrowprops={"arrowstyle": "-", "color": "0.6", "linewidth": 0.6},
    )
if "ercot" in ax:
    ax["ercot"].text(40, 700, "then the\npenalty times\nthe chance a\nnormal error\nexceeds $R$", fontsize=8, color="0.25")
first = ax[CONSTRUCTS[0]]
first.set_ylabel(r"reserve price $\pi(R)$ [\$/MWh]")
first.set_ylim(0, 5600)
fig.tight_layout()
save(fig, "fig_constructs.png")

# %%
# One week under the ERCOT construct, one column per workload. Top: the energy
# price with the data center inflexible (B0) and at its best response (R, the
# exogenous price-taker). Bottom: its preferred profile, its best response and
# the operator's bid (B1).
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
    ax[1, col].plot(hours, d_b1, color=BLUE, linewidth=1.0, linestyle="--", label="operator (B1)")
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
fig.legend(handles, ["inflexible (B0)", "best response (R)", "operator (B1)"], frameon=False, fontsize=8, ncols=3, loc="lower center")
fig.tight_layout(rect=(0, 0.05, 1, 1))
save(fig, f"fig_response_week{WEEK}.png")
