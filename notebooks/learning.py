# %% [markdown]
# # Learning: an operator that refits the data center's variability
#
# Run cell by cell, or as a script: `uv run python notebooks/learning.py`.
# Report Section "RQ4: Learning and resilient design".
#
# Three operators on the ERCOT construct play the year's weeks in order: the
# fixed curve and two learners. A learner holds a posterior Inv-Gamma(a, b) on
# κ², and its estimate κ̂² is the posterior mean, b / (a − 1). Each week it
# builds the ERCOT curve at the bid, with v replaced in hour t by
# v_t = sqrt(v² + κ̂² d_t²), and dispatch clears on that curve. It then meters
# z = η / d in every interval and updates: a += n/2, b += Σz²/2.
# The fixed curve is κ̂ = 0 in every week.
#
# The data center plays B0 and R under the exogenous belief, with today's
# tariff. No planner. Shed is over the same draws as `results.py`.
#
# | table | question | rows |
# |---|---|---|
# | 4 | Do the learners shed less, what does the added reserve cost, and who pays it? | workload × operator × weeks × strategy (B0, R) |
# | 5 | How much does the first week's estimate depend on the draw? | workload × learner |
#
# Rows are cached in `notebooks/tables/learning.parquet`: a row already there
# is read, not recomputed. The key carries a hash of `src/flexload` and the
# week's κ̂, so rows from older code or another prior are left unread.

# %%
import hashlib
import os
import shutil
import time
from dataclasses import replace
from itertools import product
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import polars as pl
from scipy.stats import invgamma

import flexload as fl
from flexload.system import ERCOT_SHIFT

pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_width_chars(1000)

# %%
# Settings.
T = 168
WEEKS = tuple(range(52))  # played in order; a learner's estimate in a week comes from the weeks before it
TIGHT = (29, 34, 35, 28)  # the four tightest weeks, as in results.py
ALPHA, MARGIN, RESERVE_OFFER = 0.1, 0.06, 0.1  # the base setting of results.py
WORKLOADS = ("training", "inference")
# The operators: the prior (a, b) on κ², None for the fixed curve. Both priors
# have mean b / (a − 1) = PRIOR_KAPPA²; a week of n observations adds n/2 to
# the shape, so the shapes weigh the prior as one week and as 52 weeks of them.
PRIOR_KAPPA = 0.2  # the midpoint of the workloads' κ
n = T * 12  # observations of z a week
OPERATORS = {
    "fixed": None,
    "learner, one week": (1 + n / 2, n / 2 * PRIOR_KAPPA**2),
    "learner, one year": (1 + 52 * n / 2, 52 * n / 2 * PRIOR_KAPPA**2),
}
SEED = 0  # the path of z the learners meter
SEEDS = range(20)  # the paths for the spread of the first week's estimate
DRAWS = 200  # draws of realized dispatch per week
REFRESH = False  # True recomputes every row
M = 1e6  # dollars per M$

here = Path(__file__).parent if "__file__" in globals() else Path(".")
tables, figures = here / "tables", here / "figures"
tables.mkdir(exist_ok=True)
figures.mkdir(exist_ok=True)
dotenv = here.parent / ".env"
if dotenv.exists():  # KEY=VALUE lines; the environment wins
    for line in dotenv.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
OUT = Path(os.environ["FLEXLOAD_OUT"]).expanduser() if os.environ.get("FLEXLOAD_OUT") else None


def save(table: pl.DataFrame, name: str, digits: int = 1) -> None:
    """Print a table and write it as .csv and .tex; copy the .tex to FLEXLOAD_OUT, if set."""
    print(table)
    table.write_csv(tables / f"{name}.csv")
    fl.tex(table, tables / f"{name}.tex", digits=digits)
    if OUT is not None:
        OUT.mkdir(parents=True, exist_ok=True)
        shutil.copy(tables / f"{name}.tex", OUT / f"{name}.tex")


# %%
# The year in weeks and today's ERCOT construct. The fleet and the fit (m, v)
# are the same in every week, so the fixed curve is one object. Every operator
# bills the fixed curve's investment pool, which is zero at this margin.
weeks = fl.windows(T=T, alpha=ALPHA, reserve_margin=MARGIN, reserve_offer=RESERVE_OFFER)
ercot = fl.named_ordcs(weeks[0])["ercot"]
fixed = fl.Market(ercot)
fixed = replace(fixed, C_inv_year=fl.C_inv(fixed, weeks))
fit = weeks[0].error_fit


def market(kappa_hat: float, d: np.ndarray) -> fl.Market:
    """The ERCOT construct at the bid d, with v replaced in hour t by
    v_t = sqrt(v² + κ̂² d_t²) in the mean and the standard deviation of the
    error."""
    v = np.hypot(fit.v, kappa_hat * d)
    return replace(fixed, ordc=replace(ercot, error=fl.Normal(fit.m + ERCOT_SHIFT * v, v)))


# κ̂ = 0 is today's curve in every hour.
(edges, prices), (edges_0, prices_0) = fl.steps(market(0.0, weeks[0].delta).ordc, fixed.c_shed), fl.steps(ercot, fixed.c_shed)
assert (edges == edges_0[:, None]).all() and np.array_equal(prices, prices_0)

# %%
# The rows: one per operator, workload and week. B0 clears on the curve at δ.
# R is the exogenous price-taker's bid against that B0, cleared on the curve
# at the bid. Then realized dispatch over DRAWS draws, and the reserve charge
# the data center and everyone else pay. z does not depend on dispatch, so one
# seed gives every operator the same path within a workload. κ̂ is in the key:
# a learner's row depends on the weeks played before it.
SOURCE = hashlib.sha1(b"".join(p.read_bytes() for p in sorted(Path(fl.__file__).parent.glob("*.py")))).hexdigest()[:8]
KEY = ["source", "operator", "workload", "start", "kappa_hat", "seed", "draws"]
path = tables / "learning.parquet"  # parquet: each row keeps its draws as a list
cached = pl.read_parquet(path) if path.exists() and not REFRESH else None
done = set(cached.select(KEY).iter_rows()) if cached is not None else set()
new = []
t0 = time.time()
for (operator, prior), workload in product(OPERATORS.items(), WORKLOADS):
    theta = fl.named_types(T, workload)["mover"]
    rng = np.random.default_rng(SEED)
    a, b = prior or (None, None)
    for week in WEEKS:
        scenario = weeks[week]
        kappa_hat = float(np.sqrt(invgamma(a, scale=b).mean())) if prior else 0.0  # from the weeks before this one
        z = theta.kappa * rng.standard_normal((T, 12))  # what the operator meters this week, η / d
        if prior:
            a, b = a + z.size / 2, b + (z**2).sum() / 2
        if (SOURCE, operator, workload, scenario.start, kappa_hat, SEED, DRAWS) in done:
            continue
        delta = scenario.delta
        offer = fl.c_sigma(theta, delta)
        b0 = market(kappa_hat, delta).clear(scenario, delta, np.zeros(T), offer)
        d_bid, sigma_bid = fl.best_response(theta, scenario, fl.Belief(b0, consistent=False), b0)
        dispatch = market(kappa_hat, d_bid).clear(scenario, d_bid, sigma_bid, offer)
        row = {"source": SOURCE, "operator": operator, "workload": workload, "week": week, "start": scenario.start, "seed": SEED, "draws": DRAWS, "kappa_hat": kappa_hat}
        for at, x in (("_b0", b0), ("", dispatch)):
            out = fl.outcomes(theta, market(kappa_hat, x.d_bid), scenario, x, DRAWS)
            row |= {
                f"reserve_cost{at}": out["reserve_cost"],
                f"shed_draws{at}": out["shed_draws"],
                f"charge{at}": fl.settle(scenario, x, b0)["reserve"],
                f"charge_others{at}": fl.settle(scenario, x, b0, own=False)["reserve"],
            }
        new.append(row)
        print(f"{time.time() - t0:5.0f} s\t{operator}\t{workload}\tweek {week}\tkappa_hat {kappa_hat:.4f}", flush=True)
if new:
    cached = pl.concat([x for x in (cached, pl.DataFrame(new)) if x is not None], how="diagonal_relaxed")
    cached.write_parquet(path)
rows = (
    cached.filter(
        (pl.col("source") == SOURCE)
        & pl.col("operator").is_in(list(OPERATORS))
        & pl.col("workload").is_in(WORKLOADS)
        & pl.col("start").is_in([weeks[w].start for w in WEEKS])
        & (pl.col("seed") == SEED)
        & (pl.col("draws") == DRAWS)
    )
    .with_columns(pl.col("workload").cast(pl.Enum(WORKLOADS)), pl.col("operator").cast(pl.Enum(list(OPERATORS))))
    .sort("workload", "operator", "week")
)
print(f"rows: {rows.height} ({len(new)} computed, {rows.height - len(new)} read)")
GROUP = ["workload", "operator"]

# %%
# Table 4. By workload and operator, over the year and over the four tightest
# weeks, the data center at B0 and at R. Reserve cost is the pool μ × reserve
# bought. The reserve charge is what the data center pays of it and what
# everyone else pays: the tariff splits the B0 pool by consumption in every
# hour, so at B0 the two sum to the reserve cost. Shed is over DRAWS draws of
# trips and the data center's own variability, each draw summed over the weeks,
# as its mean over draws and the mean of the worst 5%.
STRATEGIES = {"B0": "_b0", "R": ""}  # the data center at B0, then at R; the suffix of the row's columns
SPANS = {"year" if len(WEEKS) == len(weeks) else "weeks run": WEEKS, "four tightest": TIGHT}
out, tail = [], max(DRAWS // 20, 1)
for (workload, operator), x in rows.group_by(GROUP, maintain_order=True):
    for span, some in SPANS.items():
        if not set(some) <= set(WEEKS):
            continue
        part = x.filter(pl.col("week").is_in(some))
        for strategy, at in STRATEGIES.items():
            shed = np.array(part[f"shed_draws{at}"].to_list()).sum(axis=0)  # (DRAWS,): each draw summed over the weeks
            out.append(
                {
                    "workload": workload,
                    "operator": operator,
                    "weeks": span,
                    "strategy": strategy,
                    "reserve cost [M$]": part[f"reserve_cost{at}"].sum() / M,
                    "reserve charge [data center, M$]": part[f"charge{at}"].sum() / M,
                    "reserve charge [others, M$]": part[f"charge_others{at}"].sum() / M,
                    "shed in ops. [mean, MWh]": shed.mean(),
                    "shed in ops. [worst 5%, MWh]": np.sort(shed)[-tail:].mean(),
                }
            )
print("\nTable 4: reserve cost, the reserve charge and shed, by workload and operator; ERCOT, B0 and R under the exogenous belief")
save(pl.DataFrame(out), "table_4", digits=1)

# %%
# κ̂ by week, for each learner and workload: the estimate the week's curve was
# built on. Dashed lines are the workloads' κ.
estimates = rows.filter(pl.col("operator") != "fixed").select("workload", "operator", "week", "kappa_hat")
estimates.write_csv(tables / "kappa_hat.csv")

COLOR = {"training": "#257de0", "inference": "#f47230"}
STYLE = {"learner, one week": "-", "learner, one year": "--"}
fig, ax = plt.subplots(figsize=(6.5, 3.5))
for workload, operator in product(WORKLOADS, STYLE):
    line = estimates.filter((pl.col("workload") == workload) & (pl.col("operator") == operator))
    ax.plot(line["week"], 100 * line["kappa_hat"], color=COLOR[workload], linestyle=STYLE[operator], linewidth=1.2, alpha=0.8, label=f"{workload}, {operator}")
for workload in WORKLOADS:
    kappa = 100 * fl.WORKLOAD[workload]["kappa"]
    ax.axhline(kappa, color=COLOR[workload], linewidth=0.8, linestyle=":")
    ax.annotate(f"{workload}'s $\\kappa$", (len(WEEKS) - 1, kappa), xytext=(0, 4), textcoords="offset points", ha="right", fontsize=8, color="0.3")
ax.set_xlabel("week")
ax.set_ylabel(r"$\hat\kappa$ at the start of the week [%]")
ax.spines[["top", "right"]].set_visible(False)
ax.grid(axis="y", color="0.9", linewidth=0.6)
ax.legend(frameon=False, fontsize=8, ncols=2, loc="upper center", bbox_to_anchor=(0.5, 1.2))
fig.tight_layout()
fig.savefig(figures / "figure_kappa_hat.png", dpi=200)
if OUT is not None:
    shutil.copy(figures / "figure_kappa_hat.png", OUT / "figure_kappa_hat.png")

# %%
# Table 5. Each learner's estimate after the first week, κ̂₁, over SEEDS paths
# of z: its mean, its standard deviation, and its range, beside the workload's
# κ and the prior's κ̂₀. No dispatch: the update reads z only.
spread = []
for workload, (operator, prior) in product(WORKLOADS, OPERATORS.items()):
    if not prior:
        continue
    kappa = fl.WORKLOAD[workload]["kappa"]
    first = []
    for seed in SEEDS:
        z = kappa * np.random.default_rng(seed).standard_normal((T, 12))
        first.append(100 * np.sqrt(invgamma(prior[0] + z.size / 2, scale=prior[1] + (z**2).sum() / 2).mean()))
    spread.append(
        {
            "workload": workload,
            "operator": operator,
            r"$\kappa$ [%]": 100 * kappa,
            r"$\hat\kappa_0$ [%]": 100 * float(np.sqrt(invgamma(prior[0], scale=prior[1]).mean())),
            r"$\hat\kappa_1$ [mean, %]": float(np.mean(first)),
            r"$\hat\kappa_1$ [sd, %]": float(np.std(first)),
            r"$\hat\kappa_1$ [min, %]": float(np.min(first)),
            r"$\hat\kappa_1$ [max, %]": float(np.max(first)),
        }
    )
print(f"\nTable 5: each learner's estimate after the first week, by workload, over {len(SEEDS)} paths of z")
save(pl.DataFrame(spread), "table_5", digits=2)
