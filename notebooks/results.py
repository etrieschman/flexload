# %% [markdown]
# # Results: the reserve constructs and a flexible load
#
# Run cell by cell, or as a script: `uv run python notebooks/results.py`.
# The settings cell says what is run. To drop a construct, a workload, a
# belief or a sensitivity, take it out of its list there; the rows cell then
# skips those runs.
#
# | table | question | rows |
# |---|---|---|
# | 0 | How do the constructs differ before the data center responds? | construct, over the baseline year |
# | 1 | RQ1. What is the data center's flexibility worth under each construct, and how is that value split between it and other customers? RQ2. How much of the fleet's fixed cost does generators' rent cover, before and after the data center responds? | construct × workload × belief |
# | 2 | RQ3. When the imbalance realizes, how much energy goes unserved under each construct, and at what reserve cost? | construct × workload × strategy (B0, R under each belief) |
# | 3 | How sensitive are the answers to each parameter? | setting × construct × workload |
#
# RQ4, learning, is `learning.py`, Tables 4 to 6. Every construct runs with
# today's tariff, tau_0. Tables 1 and 2 sum the weeks in `WEEKS` for the
# exogenous belief and `CONSISTENT_WEEKS` for the consistent one, and show a
# row only when every week of its span was run; with the year in `WEEKS` they
# are also written for the four tightest weeks, as `table_1_tight` and
# `table_2_tight`. Table 3 sums `SENSITIVITY_WEEKS`. Each table fits a
# portrait page. Rows are cached in `notebooks/tables/rows.parquet`: a row already
# there is read, not recomputed. Delete that file after the code changes.
# Tables go to `notebooks/tables` as .csv and as booktabs .tex for `\input`;
# with `FLEXLOAD_OUT` set (in the environment or in `.env` at the repo root)
# each .tex is also copied there.

# %%
import os
import shutil
import time
from dataclasses import replace
from itertools import product
from pathlib import Path

import numpy as np
import polars as pl

import flexload as fl

pl.Config.set_tbl_rows(-1)
pl.Config.set_tbl_cols(-1)
pl.Config.set_tbl_width_chars(1000)

# %%
# Settings.
T = 168
TIGHT = (29, 34, 35, 28)  # the four tightest weeks; 29 holds the year's tightest hour
WEEKS = TIGHT  # TIGHT or tuple(range(52)). the weeks of the base setting under the exogenous belief: the year, about two seconds per row and week
CONSISTENT_WEEKS = TIGHT  # the weeks of the base setting under the consistent belief, about a minute per row and week
SENSITIVITY_WEEKS = TIGHT  # the weeks of each sensitivity, under the exogenous belief
RESERVE_OFFER = 0.1
CONSTRUCTS = ("ercot", "pjm", "n-1")  # remove one to drop its runs
WORKLOADS = ("training", "inference")
CONTRACTS = {
    "firm": "mover"
}  # the contract and the named type that carries it; add "curtailable": "curtailable" for the curtailable contract
BELIEFS = {
    "exogenous": False,
    "consistent": True,
}  # the belief and whether it is the consistent one
# The base setting and the sensitivities (report Table 4): alpha is the load's
# size, margin the reserve margin at the year's tightest hour, scale multiplies
# the strike and the penalty, chi and psi set them outright, kappa is the
# load's variability. None keeps the workload's own value. Each sensitivity
# changes one value and repeats the run under the exogenous belief.
BASE = {
    "alpha": 0.1,
    "margin": 0.06,
    "scale": 1.0,
    "chi": None,
    "psi": None,
    "kappa": None,
}
SENSITIVITIES = {
    "margin": (0.04, 0.10),
    "alpha": (0.05, 0.20),
    "scale": (0.5, 2.0),
    "chi": (3000.0,),  # the spot value of compute, Billimoria and Byers 2026
    "psi": (2000.0,),  # the marginal loss at the band's edge, 2 psi beta, at that value
    "kappa": (0.0, 0.10, 0.35, 0.50),
}
DRAWS = 200  # draws of realized dispatch per window
REFRESH = True  # True recomputes every row and the baseline year
M = 1e6  # dollars per M$

here = Path(__file__).parent if "__file__" in globals() else Path(".")
tables = here / "tables"
tables.mkdir(exist_ok=True)
dotenv = here.parent / ".env"
if dotenv.exists():  # KEY=VALUE lines; the environment wins
    for line in dotenv.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())
OUT = (
    Path(os.environ["FLEXLOAD_OUT"]).expanduser()
    if os.environ.get("FLEXLOAD_OUT")
    else None
)


def save(table: pl.DataFrame, name: str, digits: int = 1) -> None:
    """Print a table and write it as .csv and .tex; copy the .tex to FLEXLOAD_OUT, if set."""
    print(table)
    table.write_csv(tables / f"{name}.csv")
    fl.tex(table, tables / f"{name}.tex", digits=digits)
    if OUT is not None:
        OUT.mkdir(parents=True, exist_ok=True)
        shutil.copy(tables / f"{name}.tex", OUT / f"{name}.tex")


# %%
# The environment at a size and a margin: the year in weeks, and each construct
# as a market with its annual investment-layer cost (the fleet's cost less its
# rent on the baseline year, floored at zero; cached on disk).
environments = {}


def environment(alpha: float, margin: float) -> tuple[list, dict]:
    if (alpha, margin) not in environments:
        t0 = time.time()
        weeks = fl.windows(
            T=T, alpha=alpha, reserve_margin=margin, reserve_offer=RESERVE_OFFER
        )
        markets = {c: fl.Market(fl.named_ordcs(weeks[0])[c]) for c in CONSTRUCTS}
        markets = {
            c: replace(mk, C_inv_year=fl.C_inv(mk, weeks)) for c, mk in markets.items()
        }
        environments[(alpha, margin)] = (weeks, markets)
        print(f"environment alpha {alpha} margin {margin} [s]:\t{time.time() - t0:.0f}")
    return environments[(alpha, margin)]


weeks, markets = environment(BASE["alpha"], BASE["margin"])
fleet = float(
    np.sum(weeks[0].cost_inv * weeks[0].nameplate)
)  # the fleet's annual investment cost
largest = float((weeks[0].units @ (weeks[0].nameplate * ~weeks[0].renewable)).max())

# %%
# Table 0. The constructs on the baseline year, the load inflexible: the curve
# each one prices reserve on, the rent it pays the fleet and what that leaves,
# how often reserve is scarce, and what it holds.
path = tables / "table_0.csv"
if (
    path.exists()
    and not REFRESH
    and set(pl.read_csv(path)["construct"]) == set(CONSTRUCTS)
):
    table_0 = pl.read_csv(path)
else:
    rows = []
    for c, mk in markets.items():
        edges, prices = fl.steps(mk.ordc, mk.c_shed)
        level = max(mk.ordc.min_contingency, mk.ordc.multiple.max() * largest)
        b0s = fl.baseline(mk, weeks)
        rent = (
            sum(fl.rent(w, b0) for w, b0 in zip(weeks, b0s))
            * fl.HOURS_PER_YEAR
            / sum(w.T for w in weeks)
        )
        held = np.mean(
            [fl.reserve(b0.r, b0.sigma, b0.d, b0.d_firm).value.mean() for b0 in b0s]
        )
        rows.append(
            {
                "construct": c,
                "top price [$/MWh]": float(prices[0]),
                "up to [MW]": level,
                "pays to [MW]": level + float(edges.max()),
                "rent [M$]": rent / M,
                "fleet cost [M$]": fleet / M,
                "left unpaid [M$]": max(fleet - rent, 0.0) / M,
                ">$100 [hours]": int(sum((b0.mu > 100).sum() for b0 in b0s)),
                ">$1,000 [hours]": int(sum((b0.mu > 1000).sum() for b0 in b0s)),
                "reserve held, mean [MW]": float(held),
                "reserve cost [M$]": sum(float(b0.C_res.sum()) for b0 in b0s) / M,
                "shed in dispatch [MWh]": sum(float(b0.s.sum()) for b0 in b0s),
            }
        )
    table_0 = pl.DataFrame(rows)
print(
    "\nTable 0: the constructs on the baseline year, the data center at B0 (no response)"
)
save(table_0, "table_0", digits=0)

# %%
# The rows: one per setting, construct, workload, contract, belief and week.
# Each is `fl.summary`: B0, the load's response R under its belief, the
# planner's B1, settlement, and realized dispatch over DRAWS draws. The base
# setting runs under every belief, over WEEKS or CONSISTENT_WEEKS; each
# sensitivity under the exogenous one, over SENSITIVITY_WEEKS.
SETTINGS = [
    (BASE, belief, CONSISTENT_WEEKS if BELIEFS[belief] else WEEKS) for belief in BELIEFS
] + [
    ({**BASE, k: v}, "exogenous", SENSITIVITY_WEEKS)
    for k, vs in SENSITIVITIES.items()
    for v in vs
]
ALL_WEEKS = sorted(set(WEEKS) | set(CONSISTENT_WEEKS) | set(SENSITIVITY_WEEKS))
KEY = [
    "construct",
    "workload",
    "contract",
    "belief",
    "start",
    "alpha",
    "margin",
    "scale",
    "chi",
    "psi",
    "kappa",
    "reserve_offer",
    "T",
    "draws",
]
path = tables / "rows.parquet"  # parquet: each row keeps its draws as a list
cached = pl.read_parquet(path) if path.exists() and not REFRESH else None
if (
    cached is not None
):  # rows written before a setting existed carry it as null, and match nothing
    cached = cached.with_columns(
        [pl.lit(None).alias(k) for k in KEY if k not in cached.columns]
    )
done = set(cached.select(KEY).iter_rows()) if cached is not None else set()
new = []
t0 = time.time()
for (setting, belief, some), c, workload, (contract, kind) in product(
    SETTINGS, CONSTRUCTS, WORKLOADS, CONTRACTS.items()
):
    for week in some:
        weeks_, markets_ = environment(setting["alpha"], setting["margin"])
        scenario = weeks_[week]
        tags = {
            "workload": workload,
            "contract": contract,
            "belief": belief,
            **setting,
            "reserve_offer": RESERVE_OFFER,
            "T": T,
            "draws": DRAWS,
        }
        key = (
            c,
            workload,
            contract,
            belief,
            scenario.start,
            *(tags[k] for k in KEY[5:]),
        )
        if key in done:
            continue
        theta = fl.named_types(T, workload)[kind]
        theta = replace(
            theta, chi=setting["scale"] * theta.chi, psi=setting["scale"] * theta.psi
        )
        theta = replace(
            theta,
            **{
                k: setting[k] for k in ("chi", "psi", "kappa") if setting[k] is not None
            },
        )
        row = fl.summary(theta, markets_[c], scenario, BELIEFS[belief], draws=DRAWS)
        new.append({**row, **tags})
        print(
            f"{time.time() - t0:5.0f} s\t{c}\t{workload}\t{belief}\t{setting}\tweek {week}",
            flush=True,
        )
if new:
    cached = pl.concat(
        [x for x in (cached, pl.DataFrame(new)) if x is not None],
        how="diagonal_relaxed",
    )
    cached.write_parquet(path)
rows = cached.filter(
    pl.col("construct").is_in(CONSTRUCTS)
    & pl.col("workload").is_in(WORKLOADS)
    & pl.col("contract").is_in(list(CONTRACTS))
    & pl.col("belief").is_in(list(BELIEFS))
    & pl.col("start").is_in([weeks[w].start for w in ALL_WEEKS])
    & (pl.col("reserve_offer") == RESERVE_OFFER)
    & (pl.col("T") == T)
    & (pl.col("draws") == DRAWS)
)
print(f"rows: {rows.height} ({len(new)} computed, {rows.height - len(new)} read)")
GROUP = ["construct", "workload", "belief"]
STRATEGIES = ("B0", "R, exogenous belief", "R, consistent belief")
others = pl.sum_horizontal("fairness_energy", "fairness_reserve", "fairness_investment")


def at(rows: pl.DataFrame, setting: dict) -> pl.DataFrame:
    """The rows of one setting; None matches a null, the workload's own value."""
    return rows.filter(
        pl.all_horizontal(
            pl.col(k).is_null() if v is None else pl.col(k) == v
            for k, v in setting.items()
        )
    )


def ordered(table: pl.DataFrame) -> pl.DataFrame:
    """Rows in the order of the settings: construct, workload, belief or strategy."""
    order = {
        "construct": CONSTRUCTS,
        "workload": WORKLOADS,
        "belief": tuple(BELIEFS),
        "strategy": STRATEGIES,
    }
    keys = [k for k in order if k in table.columns]
    return (
        table.with_columns(pl.col(k).cast(pl.Enum(order[k])) for k in keys)
        .sort(keys)
        .with_columns(pl.col(k).cast(pl.String) for k in keys)
    )


base = at(rows, BASE)


def over(rows: pl.DataFrame, some: tuple, group: list[str] = GROUP) -> pl.DataFrame:
    """The rows of the weeks ``some``, for the groups that have every one of
    them: a sum over a span never comes from part of it."""
    part = rows.filter(pl.col("start").is_in([weeks[w].start for w in some]))
    full = part.group_by(group).len().filter(pl.col("len") == len(some)).select(group)
    return part.join(full, on=group)


print(
    "\nThe consistent price-taker's fixed point: the bid's last change [MW], by week; above the tolerance the map did not settle"
)
print(
    base.filter(pl.col("belief") == "consistent").pivot(
        "start", index=["construct", "workload"], values="last_change"
    )
)


# %%
# The two tables for a set of weeks: Table 1 for RQ1 and RQ2, Table 2 for RQ3.
def flexibility(rows: pl.DataFrame, group: list[str] = GROUP) -> pl.DataFrame:
    """Table 1, RQ1 and RQ2. What the data center's flexibility is worth and who
    gets it, and what generators' rent covers of the fleet's fixed cost, the
    weeks summed. Flexibility value is Ŝ^B1 − Ŝ^B0 [M$]; the tariff loses
    Ŝ^B1 − Ŝ^R of it [%]. The bill changes are R less B0: the data center's
    and everyone else's [M$]. Rent is what generators earn above fuel and
    reserve offers; its change is R less B0 over the weeks [M$]. Rent covers
    the fleet's fixed cost over the year at B0 (the baseline year, Table 0) and
    at R, that plus the change over the weeks summed [%]: exact when the year
    is run, otherwise the response in the weeks not run counts as zero."""
    year_b0 = table_0.select("construct", (pl.col("rent [M$]") * M).alias("year_b0"))
    return (
        rows.group_by(group, maintain_order=True)
        .agg(
            (pl.col("value_of_flexibility").sum() / M).alias("flexibility value [M$]"),
            pl.when(
                pl.col("value_of_flexibility").sum() > 0.005 * M
            )  # blank where the value rounds to zero
            .then(
                100 * pl.col("efficiency").sum() / pl.col("value_of_flexibility").sum()
            )
            .alias("tariff loses [%]"),
            ((pl.col("bill_total") - pl.col("bill_b0_total")).sum() / M).alias(
                "data center's bill [M$]"
            ),
            (others.sum() / M).alias("others' bill [M$]"),
            ((pl.col("rent") - pl.col("rent_b0")).sum() / M).alias("rent change [M$]"),
        )
        .join(year_b0, on="construct", how="left")
        .with_columns(
            (100 * pl.col("year_b0") / fleet).alias("rent covers at B0 [%]"),
            (100 * (pl.col("year_b0") + M * pl.col("rent change [M$]")) / fleet).alias(
                "rent covers at R [%]"
            ),
        )
        .drop("year_b0")
        .pipe(ordered)
    )


def realized(rows: pl.DataFrame, group: list[str] = GROUP[:2]) -> pl.DataFrame:
    """Table 2, RQ3. Unserved energy and reserve cost once the imbalance
    realizes, the weeks summed, one row per strategy: B0, and R under each
    belief. Reserve cost is the pool μ × reserve bought [M$]. Lowest reserve is
    the tightest hour's [MW]. Shed is over DRAWS draws of trips and the data
    center's own variability [MWh]: a simulated run of the weeks is one draw of
    each week, so shed is summed over the weeks within a draw, then reported as
    its mean over draws, the mean of the worst 5% of draws, and the worst draw.
    With every week of the year a draw is a simulated year. One trip and two
    trips are the shed if the thermal unit with the most output and reserve
    trips, or the two with the most, in the worst hour of the weeks [MW].
    Realized welfare is Ŝ with the ORDC's cost replaced by the mean shed at
    c^shed, which compares constructs [M$]."""
    tail = max(DRAWS // 20, 1)
    parts = []
    for strategy, at, belief in zip(
        STRATEGIES, ("_b0", "", ""), ("exogenous", "exogenous", "consistent")
    ):
        part = rows.filter(pl.col("belief") == belief)
        if part.height == 0:
            continue
        by_draw = (
            part.select(*group, pl.col(f"shed_draws{at}").alias("shed"))
            .with_columns(pl.int_ranges(pl.col("shed").list.len()).alias("draw"))
            .explode("shed", "draw")
            .group_by(*group, "draw", maintain_order=True)
            .agg(pl.col("shed").sum())
        )
        shed = by_draw.group_by(group, maintain_order=True).agg(
            pl.col("shed").mean().alias("shed, mean [MWh]"),
            pl.col("shed").top_k(tail).mean().alias("shed, worst 5% [MWh]"),
            pl.col("shed").max().alias("shed, worst draw [MWh]"),
        )
        held = part.group_by(group, maintain_order=True).agg(
            (pl.col(f"reserve_cost{at}").sum() / M).alias("reserve cost [M$]"),
            pl.col(f"reserve_min{at}").min().alias("lowest reserve [MW]"),
            pl.col(f"worst_1{at}").max().alias("one trip [MW]"),
            pl.col(f"worst_2{at}").max().alias("two trips [MW]"),
            (pl.col(f"S_realized{at}").sum() / M).alias("realized welfare [M$]"),
        )
        parts.append(
            held.join(shed, on=group).select(
                *group,
                pl.lit(strategy).alias("strategy"),
                "reserve cost [M$]",
                "lowest reserve [MW]",
                *shed.columns[len(group) :],
                "one trip [MW]",
                "two trips [MW]",
                "realized welfare [M$]",
            )
        )
    return ordered(pl.concat(parts))


# %%
# The tables over WEEKS, and over the four tightest weeks when WEEKS is more.
for suffix, some in {
    "": WEEKS,
    **({} if set(WEEKS) == set(TIGHT) else {"_tight": TIGHT}),
}.items():
    part = over(base, some)
    span = "the year" if len(some) == len(weeks) else f"weeks {some}"
    if part.height == 0:
        print(f"\nTables 1 and 2 over {span}: no setting has every week")
        continue
    print(
        f"\nTable 1 (RQ1, RQ2): the value of flexibility, who gets it, and what rent covers of the fleet's cost, {span}"
    )
    save(flexibility(part), f"table_1{suffix}", digits=1)
    print(
        f"\nTable 2 (RQ3): unserved energy and reserve cost once the imbalance realizes, {span}"
    )
    save(realized(part), f"table_2{suffix}", digits=1)

# %%
# Table 3. How sensitive the answers are to each parameter: the base first,
# then one row per setting, construct and workload, under the exogenous
# belief, for the constructs in SENSITIVITY_CONSTRUCTS; the columns the two
# tables turn on. Flexibility value, what the tariff loses of it and the rent
# change are Table 1's; reserve cost, shed and realized welfare at R are
# Table 2's.
SENSITIVITY_CONSTRUCTS = ("ercot", "pjm")  # n-1 barely responds in any setting
parts = []
for k, vs in (("base", (None,)), *SENSITIVITIES.items()):
    for v in vs:
        setting = BASE if v is None else {**BASE, k: v}
        part = over(
            at(rows, setting).filter(
                (pl.col("belief") == "exogenous")
                & pl.col("construct").is_in(SENSITIVITY_CONSTRUCTS)
            ),
            SENSITIVITY_WEEKS,
            ["construct", "workload"],
        )
        if part.height == 0:
            continue
        group = ["construct", "workload"]
        one = (
            flexibility(part, group)
            .join(
                realized(part, group).filter(
                    pl.col("strategy") == "R, exogenous belief"
                ),
                on=group,
            )
            .select(
                pl.lit("base" if v is None else f"{k} {v:g}").alias("setting"),
                *group,
                "flexibility value [M$]",
                "tariff loses [%]",
                "rent change [M$]",
                "reserve cost [M$]",
                "shed, mean [MWh]",
                "shed, worst 5% [MWh]",
                "realized welfare [M$]",
            )
        )
        parts.append(one)
if parts:
    print(
        f"\nTable 3: how sensitive the answers are to each parameter, weeks {SENSITIVITY_WEEKS}, R under the exogenous belief, {SENSITIVITY_CONSTRUCTS}"
    )
    save(pl.concat(parts), "table_3", digits=1)
