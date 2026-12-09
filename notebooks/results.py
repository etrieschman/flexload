# %% [markdown]
# # Results: the reserve constructs and a flexible data center
#
# Run cell by cell, or as a script: `uv run python notebooks/results.py`.
# The settings cell says what is run: the weeks (four or the year), the
# constructs, the workloads, the belief, and the sensitivities. Rows are
# cached in `notebooks/tables/rows.parquet`, so a run only computes what the
# cache does not hold; a row's key carries a hash of `src/flexload`, so rows
# from older code are left unread, not reused.
#
# | table | question | rows |
# |---|---|---|
# | 0 | How do the constructs differ before the data center responds? | construct, over the baseline year |
# | 1 | RQ1. What is the data center's flexibility worth under each construct, and how is that value split between it and other customers? RQ2. How much of the fleet's fixed cost does generators' rent cover, before and after the data center responds? | construct × workload |
# | 2 | RQ3. When the imbalance realizes, how much energy goes unserved under each construct, and at what reserve cost? | construct × workload × strategy (B0, R) |
# | 3 | How sensitive are the answers to each parameter, and to the data center's belief? | setting × construct × workload |
#
# RQ4, learning, is `learning.py`, Table 4. Every construct runs with
# today's tariff. Tables 1 to 3 sum the weeks run. Tables go to
# `notebooks/tables` as .csv and as booktabs .tex for `\input`; with
# `FLEXLOAD_OUT` set (in the environment or in `.env` at the repo root) each
# .tex is also copied there.

# %%
import hashlib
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
YEAR = tuple(range(52))
WEEKS = YEAR  # the weeks of Tables 1 and 2; TIGHT for a quick look
SENSITIVITY_WEEKS = TIGHT  # the weeks of Table 3
CONSTRUCTS = ("ercot", "pjm", "n-1")
WORKLOADS = ("training", "inference")
BELIEF = (
    "exogenous"  # the data center's belief at R; the consistent one is a sensitivity
)
ALPHA, MARGIN, RESERVE_OFFER = (
    0.1,
    0.06,
    0.1,
)  # the data center's size, the reserve margin at the year's tightest hour, cʳ as a share of cᵍ
# The sensitivities (report Table 4): one value changed for both workloads,
# or one for each; the belief is a value. {} runs none.
SENSITIVITIES = {
    "consistent belief": {
        "belief": "consistent"
    },  # about a minute per row and week; the exogenous one a few seconds
    "margin 4%": {"margin": 0.04},
    "margin 10%": {"margin": 0.10},
    "size 5%": {"alpha": 0.05},
    "size 20%": {"alpha": 0.20},
    "value half": {"training": {"psi": 50.0}, "inference": {"chi": 250.0}},
    "value double": {"training": {"psi": 200.0}, "inference": {"chi": 1000.0}},
    "value of compute": {
        "training": {"psi": 2000.0},
        "inference": {"chi": 3000.0},
    },  # the spot value of compute, Billimoria and Byers 2026, and the penalty whose loss at the band's edge matches it
    "kappa 10%": {"kappa": 0.10},
    "kappa 20%": {
        "kappa": 0.20
    },  # between the workloads' κ, and the learners' prior mean
    "kappa 35%": {"kappa": 0.35},
    "kappa 50%": {"kappa": 0.50},
}
SENSITIVITY_CONSTRUCTS = ("ercot", "pjm")  # n-1 barely responds in any setting
DRAWS = 200  # draws of realized dispatch per week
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


weeks, markets = environment(ALPHA, MARGIN)
fleet = float(
    np.sum(weeks[0].cost_inv * weeks[0].nameplate)
)  # the fleet's annual fixed cost
largest = float((weeks[0].units @ (weeks[0].nameplate * ~weeks[0].renewable)).max())

# %%
# Table 0. The constructs on the baseline year, the data center at B0: the
# curve each one prices reserve on, the rent it pays the fleet, how often
# reserve is scarce, and what it holds.
path = tables / "table_0.csv"
if path.exists() and set(pl.read_csv(path)["construct"]) == set(CONSTRUCTS):
    table_0 = pl.read_csv(path)
else:
    rows_0 = []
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
        rows_0.append(
            {
                "construct": c,
                "top price [$/MWh]": float(prices[0]),
                "up to [MW]": level,
                "pays to [MW]": level + float(edges.max()),
                "rent [% of fixed cost]": 100 * rent / fleet,
                r"$\mu_t > \$100$ [hours]": int(sum((b0.mu > 100).sum() for b0 in b0s)),
                r"$\mu_t > \$1,000$ [hours]": int(
                    sum((b0.mu > 1000).sum() for b0 in b0s)
                ),
                "reserve held [mean, MW]": float(held),
                "reserve cost [M$]": sum(float(b0.C_res.sum()) for b0 in b0s) / M,
                "unserved in dispatch [MWh]": sum(float(b0.s.sum()) for b0 in b0s),
            }
        )
    table_0 = pl.DataFrame(rows_0)
print("\nTable 0: the constructs on the baseline year, the data center at B0")
save(table_0, "table_0", digits=0)
rent_year = dict(
    zip(table_0["construct"], table_0["rent [% of fixed cost]"] / 100 * fleet)
)  # the baseline year's rent, by construct

# %%
# The rows. Each is `fl.summary` for one construct, workload and week under a
# belief: B0, the data center's response R under its belief, the planner's B1,
# settlement, and realized dispatch over DRAWS draws. The data center is the
# workload's mover type with a setting's values in place of its own; a row's
# key is every value that went into it and the code it ran.
SOURCE = hashlib.sha1(
    b"".join(p.read_bytes() for p in sorted(Path(fl.__file__).parent.glob("*.py")))
).hexdigest()[:8]
KEY = [
    "source",
    "construct",
    "workload",
    "belief",
    "start",
    "alpha",
    "margin",
    "chi",
    "psi",
    "kappa",
    "reserve_offer",
    "T",
    "draws",
]
path = tables / "rows.parquet"  # parquet: each row keeps its draws as a list
cached = pl.read_parquet(path) if path.exists() else None


def rows(setting: str, values: dict, weeks_run: tuple = WEEKS) -> pl.DataFrame:
    """One row per construct, workload and week run, for the setting's
    values: read from the cache, or computed and added to it. ``values``
    holds belief, alpha, margin, chi, psi or kappa, for both workloads or
    under a workload's name."""
    global cached
    out, t0 = [], time.time()
    for workload, c, week in product(WORKLOADS, CONSTRUCTS, weeks_run):
        own = {k: v for k, v in values.items() if k not in WORKLOADS} | values.get(
            workload, {}
        )
        belief = own.get("belief", BELIEF)
        alpha, margin = own.get("alpha", ALPHA), own.get("margin", MARGIN)
        weeks_, markets_ = environment(alpha, margin)
        scenario = weeks_[week]
        theta = replace(
            fl.named_types(T, workload)["mover"],
            **{k: v for k, v in own.items() if k in ("chi", "psi", "kappa")},
        )
        key = dict(
            source=SOURCE,
            construct=c,
            workload=workload,
            belief=belief,
            start=scenario.start,
            alpha=alpha,
            margin=margin,
            chi=theta.chi,
            psi=theta.psi,
            kappa=theta.kappa,
            reserve_offer=RESERVE_OFFER,
            T=T,
            draws=DRAWS,
        )
        hit = (
            cached.filter(pl.all_horizontal(pl.col(k) == v for k, v in key.items()))
            if cached is not None
            else None
        )
        if hit is not None and hit.height > 0:
            row = hit.row(0, named=True)
        else:
            row = (
                fl.summary(
                    theta, markets_[c], scenario, belief == "consistent", draws=DRAWS
                )
                | key
            )
            cached = pl.concat(
                [x for x in (cached, pl.DataFrame([row])) if x is not None],
                how="diagonal_relaxed",
            )
            cached.write_parquet(path)
            print(
                f"{time.time() - t0:5.0f} s\t{setting}\t{c}\t{workload}\t{belief}\tweek {week}",
                flush=True,
            )
        out.append(row | {"setting": setting})
    return pl.DataFrame(out)


# %%
# Tables 1 and 2: the base setting. Flexibility is
# Ŝ^B1 − Ŝ^B0 and efficiency Ŝ^B1 − Ŝ^R, what the tariff loses of it. ΔΦ(d)
# and ΔΦ(d°) are the bills at R less at B0, the data center's and everyone
# else's. Rent is what generators earn above fuel and reserve offers; Δrent is
# R less B0 over the weeks, and rent at B0 and at R is a share of the fleet's
# fixed cost over the year: the baseline year's rent (Table 0), plus Δrent at R.
def flexibility(rows: pl.DataFrame, group: list[str]) -> pl.DataFrame:
    """Table 1, RQ1 and RQ2: one row per group, the weeks summed."""
    out = []
    for keys, x in rows.group_by(group, maintain_order=True):
        value, lost, change = (
            x["value_of_flexibility"].sum(),
            x["efficiency"].sum(),
            (x["rent"] - x["rent_b0"]).sum(),
        )
        year = rent_year[keys[group.index("construct")]]
        own = (x["bill_total"] - x["bill_b0_total"]).sum()
        other = (x["fairness_energy"] + x["fairness_reserve"] + x["fairness_investment"]).sum()
        out.append(
            dict(zip(group, keys))
            | {
                "flexibility [M$]": value / M,
                "lost to the tariff [%]": 100 * lost / value
                if value > 0.0005 * M
                else None,  # blank where the value rounds to zero
                r"$\Delta\Phi(d)$ [M$]": own / M,
                r"$\Delta\Phi(d)$ [% of bill at B0]": 100 * own / x["bill_b0_total"].sum(),
                r"$\Delta\Phi(d^\circ)$ [M$]": other / M,
                r"$\Delta\Phi(d^\circ)$ [% of bill at B0]": 100 * other / x["bill_other_b0_total"].sum(),
                r"$\Delta$rent [M$]": change / M,
                "rent, B0 [% of fixed cost]": 100 * year / fleet,
                "rent, R [% of fixed cost]": 100 * (year + change) / fleet,
            }
        )
    return pl.DataFrame(out)


# ΔΦ is each party's bill at R less at B0, in M$ and as a share of its bill at B0.
# Reserve held is the mean over the hours of the year. Reserve cost is the pool
# μ × reserve bought. Shed is over DRAWS draws of trips and the data center's own
# variability: a simulated run of the weeks is one draw of each week, so shed
# is summed over the weeks within a draw, then reported as its mean over
# draws and the mean of the worst 5% of draws. Then the terms of welfare:
# Ŝ = V − fuel − reserve offers − C^ORDC (no load is shed in dispatch), and S
# replaces C^ORDC with the mean shed at c^shed, so C^ORDC and the shed's cost
# follow from the five columns. Reserve offers are what generators are paid
# at cost; the reserve cost is the pool the tariff bills.
STRATEGIES = {
    "B0": "_b0",
    "R": "",
}  # the data center at B0, then at R; the suffix of the row's columns


def realized(rows: pl.DataFrame, group: list[str]) -> pl.DataFrame:
    """Table 2, RQ3: one row per group at B0 and at R, the weeks summed."""
    out, tail = [], max(DRAWS // 20, 1)
    for keys, x in rows.group_by(group, maintain_order=True):
        for strategy, at in STRATEGIES.items():
            shed = np.array(x[f"shed_draws{at}"].to_list()).sum(
                axis=0
            )  # (DRAWS,): each draw summed over the weeks
            out.append(
                dict(zip(group, keys))
                | {
                    "strategy": strategy,
                    "reserve cost [M$]": x[f"reserve_cost{at}"].sum() / M,
                    "unserved energy [mean, MWh]": shed.mean(),
                    "unserved energy [worst 5%, MWh]": np.sort(shed)[-tail:].mean(),
                    "$V$ [M$]": x[f"V{at}"].sum() / M,
                    "fuel [M$]": x[f"fuel{at}"].sum() / M,
                    "offers [M$]": x[f"offers{at}"].sum() / M,
                    r"$\hat S$ [M$]": x["S_hat_B0" if at else "S_hat_R"].sum() / M,
                    "$S$ [M$]": x[f"S_realized{at}"].sum() / M,
                }
            )
    return pl.DataFrame(out)


base = rows("base", {})

# Mean reserve held over the year, at B0 and at R. `fl.summary` records the
# year's lowest hour, not the mean, so each week is cleared again here, a few
# seconds a week; cached by workload and construct in
# notebooks/tables/reserve_held.csv, which is not keyed by the code: delete it
# after a change to dispatch or to the response.
HELD = "reserve held [mean, MW]"
path_held = tables / "reserve_held.csv"
held = (
    pl.read_csv(path_held)
    if path_held.exists()
    else pl.DataFrame(schema={"workload": pl.String, "construct": pl.String, "strategy": pl.String, HELD: pl.Float64})
)
for workload, c in product(WORKLOADS, CONSTRUCTS):
    if held.filter((pl.col("workload") == workload) & (pl.col("construct") == c)).height:
        continue
    theta, mean = fl.named_types(T, workload)["mover"], {"B0": [], "R": []}  # one value a week
    for week in WEEKS:
        dispatch, b0, _, _ = fl.respond(theta, markets[c], weeks[week], BELIEF == "consistent")
        for strategy, x in (("B0", b0), ("R", dispatch)):
            mean[strategy].append(float(fl.reserve(x.r, x.sigma, x.d, x.d_firm).value.mean()))
    new = [{"workload": workload, "construct": c, "strategy": k, HELD: float(np.mean(v))} for k, v in mean.items()]
    held = pl.concat([held, pl.DataFrame(new)])
    held.write_csv(path_held)
    print(f"{workload}\t{c}\treserve held at B0, at R [mean, MW]:\t{np.mean(mean['B0']):,.0f}, {np.mean(mean['R']):,.0f}", flush=True)
span = "the year" if len(WEEKS) == len(weeks) else f"weeks {WEEKS}"
print(
    f"\nTable 1 (RQ1, RQ2): the value of flexibility, who gets it, and what rent covers of the fleet's cost, {span}, R under the {BELIEF} belief"
)
save(
    flexibility(base, ["workload", "construct"]).drop(r"$\Delta$rent [M$]"),
    "table_1",
    digits={"flexibility [M$]": 3, "*": 1},
)
print(
    f"\nTable 2 (RQ3): unserved energy and reserve cost once the imbalance realizes, {span}, R under the {BELIEF} belief"
)
save(
    realized(base, ["workload", "construct"])
    .join(held, on=["workload", "construct", "strategy"], how="left")
    .select("workload", "construct", "strategy", HELD, pl.exclude("workload", "construct", "strategy", HELD)),
    "table_2",
    digits={HELD: 0, "fuel [M$]": 0, "*": 1},
)

# %%
# Table 3: the base and each sensitivity over SENSITIVITY_WEEKS, for the
# constructs in SENSITIVITY_CONSTRUCTS; the columns of Tables 1 and 2 at R.
# Rows are ordered by construct, workload, then setting.
if SENSITIVITIES:
    group = ["setting", "workload", "construct"]
    part = pl.concat(
        [
            rows(name, values, SENSITIVITY_WEEKS)
            for name, values in ({"base": {}} | SENSITIVITIES).items()
        ],
        how="diagonal_relaxed",
    )  # the fixed point's columns are null under the exogenous belief
    part = part.filter(pl.col("construct").is_in(SENSITIVITY_CONSTRUCTS))
    if (part["belief"] == "consistent").any():
        print(
            "\nThe consistent price-taker's fixed point: the bid's largest last change over the weeks [MW]; above the tolerance the map did not settle"
        )
        print(
            part.filter(pl.col("belief") == "consistent")
            .group_by("workload", "construct", maintain_order=True)
            .agg(pl.col("last_change").max())
        )
    table_3 = (
        flexibility(part, group)
        .join(realized(part, group).filter(pl.col("strategy") == "R"), on=group)
        .sort(
            pl.col("construct").cast(pl.Enum(SENSITIVITY_CONSTRUCTS)),
            pl.col("workload").cast(pl.Enum(WORKLOADS)),
            pl.col("setting").cast(pl.Enum(["base", *SENSITIVITIES])),
        )
        .select(
            "construct",
            "workload",
            "setting",
            "flexibility [M$]",
            "lost to the tariff [%]",
            r"$\Delta$rent [M$]",
            "reserve cost [M$]",
            "unserved energy [mean, MWh]",
            "unserved energy [worst 5%, MWh]",
            "$S$ [M$]",
        )
    )
    print(
        f"\nTable 3: how sensitive the answers are to each parameter and to the belief, weeks {SENSITIVITY_WEEKS}, {SENSITIVITY_CONSTRUCTS}"
    )
    save(table_3, "table_3", digits={"flexibility [M$]": 3, "*": 1})

# %%
