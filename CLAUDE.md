# flexload — working notes

Tariff design for price-responsive loads in wholesale electricity markets, built
for the 6.S974 wargame. **The spec is the Workshop II report** (`wargame_workshopII.tex`
in the Overleaf project, §3 Game formulation). This repo transcribes it: one class
per object, one function per equation, nothing else.

## To do

State on 2026-12-07. The paper compares three reserve constructs under one tariff, with a firm data center; the curtailable contract and the reserve-selling types stay in the code and out of the paper.

Open from the audit (`docs/2026-11-11_audit.md`; findings 2 and 3 were fixed on 2026-11-24, in the code and in the report):

1. Dispatch never curtails a curtailable load. In a shortage, cutting 1 MW frees 1 MW for other load (saves c^shed) and loses 1 MW of headroom, which is reserve priced at the top of the curve (about c^shed), so the cut and the shed tie, and any positive price on the cut loses the tie (tried 2026-11-24: c^shed − $1 changes nothing). A price of zero curtails whenever fuel is saved, every hour. The fix is a decision: either headroom is not reserve and a cut is priced just below c^shed, or a cut is not a dispatch action and the headroom is deployed only after dispatch, in `shed`. Off the paper's path while the contract is out of it.

Decide:

2. Which belief is the base. `results.py` runs both (`BELIEFS`); Table 1 has one row per belief and its last column is the fixed point's last change, which says whether the consistent one settled. Pick from the tables.
3. The values: χ, ψ, β and κ by workload (κ is 0.25 for training and 0.15 for inference), the fleet's fixed costs, reserve offers. The report's Table 4 lists the sensitivities; the margin, α, the scale and κ have run on the four tight weeks, χ = 3,000 and ψ = 2,000 have not.
Build:

4. Learning, built 2026-12-06 as `notebooks/learning.py`: an operator on the ERCOT construct that learns κ, against the fixed curve. The curve is built at each hour's bid: `Normal` takes (T,) vectors and `steps` returns (S, T) edges. The 52-week run is about five minutes and has not been run.
5. Nature's draw of the workload. What the operator believes about η is the learner's κ̂.
6. The 52-week run (`WEEKS = tuple(range(52))` in `results.py`, about ten minutes), the sensitivities, and the figures.

Clean, done on 2026-11-24 (finding numbers in brackets): σ and d always Variables in `clear` and `planner` [14, 15]; the summary columns no table reads [16]; one B0 loop, `baseline` [19]; the emergency type, `P["high"]`, `Tariff.credit` and `Marginal.ex_ante` [29]; WORKLOAD as keyword rows, one `FIRM` [31]; `ORDC.multiple` [32]; `Market.C_inv_year` [33]; `Scenario.renewable` as a field [5]; the `C_inv` cache key hashes system.py [7]; `scenario()` defaults to no tightening [8]; `results.py`'s key carries every setting [9]; scipy declared [40]; the calibration numbers live in the tune notebook [37].

Clean, 2026-12-06: docstrings say what the code does, with no dates, history or to-do pointers; `fit`, `_year`, `_value`, `_dual` and `alignment_summary` removed (each had one caller or none). The tariff module collapsed to τ₀: one `bill` function, no `tariff` argument anywhere; the charge forms, the exemption, alignment and recovery are in git 7950517.

7. Left of the audit: the test for a shortage that curtails waits on to-do 1 [39]; the sensitivity table reruns dispatch for κ, which only enters step 4. `notebooks/tables/rows.parquet` predates the 2026-12-06 code: set `REFRESH = True` once before the final tables.

Write:

8. Results, Learning, Discussion and the findings in the introduction. The literature review: the reading notes are `\todo{}` lines in the report's Current practice and Literature sections.

## Working rules

- Propose before editing. No code, file edits or commits without a go-ahead in chat
  for that piece of work. List the decisions a change needs, then stop.
- Use the report's terms. A capitalized class is a record for one of the report's
  objects, with no behavior. If a name needs explaining, it is wrong.
- Letters where the report has a letter, words where it has a word (table below).
- An option exists only if a research question varies it; an option is an enum value
  or a vector, never a branch in a solver; the report's base configuration is the
  default.
- No docs for their own sake. The walkthrough notebook is the documentation;
  `docs/assumptions.md` is one bulleted list: each modeling assumption in a clause,
  then one sentence on the gap with reality. Do not grow `docs/specifications.md`.


## Notation: report → code

| report | code | where |
|---|---|---|
| ω = (d°, cᵍ, cʳ, cⁱⁿᵛ, ḡ), δ = α × system load | `Scenario(delta, d_other, cost_gen, cost_res, cost_inv, capacity, nameplate, unit, names, renewable, error_fit, trip, error, start)` | `system.py` |
| operating window 𝒯, the year, α, tightness | `scenario(start, T, alpha, reserve_margin, reserve_offer)`; `windows(T, alpha, reserve_margin, reserve_offer)` (the year, one tightness scale); `tighten`; `margin` | `system.py` |
| the environment: a reserve construct, c^shed, Cⁱⁿᵛ (annual); cⱽᴼᴸᴸ a constant | `Market(ordc, c_shed=VOLL, C_inv_year, solver)`; `VOLL` | `system.py` |
| a reserve construct: ε_t = contingency + error, and the risk measure ρ that prices it. Contingency: the larger of R̲ and the largest online unit, each weighted by `multiple` (per physical unit: 0 leaves it out, 2 covers it twice). Error: `Normal(m, v)`, two numbers or two (T,) vectors for an error that differs by hour, or `Points(mw, probability)`. Risk measure: `Expectation(c_pen)` or `Maximum()` (CVaR would be one more) | `ORDC(min_contingency, multiple, error, risk_measure, name)`; `steps(ordc, c_shed, n)` gives the curve π as (edges above the contingency, prices), top price below the contingency; `named_ordcs(scenario)`: `ercot`, `pjm` ($850 then $300, a two-point error), `n-1` (the hard row); every construct's contingency is the largest thermal unit's nameplate (times `CONTINGENCY_MULTIPLE` for ercot and pjm), a level rather than the largest online unit: dispatch turns every thermal unit off when renewables serve all load, and practice keeps the nuclear plant on | `system.py` |
| dispatch 𝓜_ω(d, σ) | `market.clear(scenario, d_bid, sigma_bid, c_sigma, d_firm) -> Dispatch` | `system.py` |
| (g, r, σᶜˡʳ, dᶜᵘʳᵗ, s), (λ, μ, ν), C^ORDC_t, Cᵏ | `Dispatch(d, sigma, g, r, s, lam, mu, nu, C_ordc, C_energy, C_res, C_inv, d_bid, d_firm, curtailable)`: `d, sigma` are what cleared, `d_bid` what the load bid, `s` the other load shed in dispatch; `C_energy` = λ × load served, d + d° − s. `C_ordc` is the ORDC's cost Σ_s π_s (w_st − z_st), a real cost in C_sys; `C_res` = μ × reserve bought is the pool the tariff bills; μ_t = −∂C^ORDC/∂R_t | `system.py` |
| Cⁱⁿᵛ := (T/8760) max{0, Σⱼ cⁱⁿᵛⱼ ḡⱼ − the fleet's rent over the year} | `C_inv(market, windows)`, annual, from `baseline(market, windows)`, the B0 dispatch in each window; `clear` prorates. Not "missing money": that needs a price cap, which there is none of | `system.py` |
| C_sys (the one cost formula: dispatch objective, planner, Ŝ), C^ORDC | `market.C_sys(scenario, g, r, sigma, c_sigma, s, C_ordc)`; `market.C_ordc(scenario, g, r, z)`; `market.constraints(scenario, d, sigma, g, r, s, z, sigma_bid, d_firm)`; `reserve(r, sigma, d, d_firm)` (R_t, written once); `rent(scenario, dispatch)`; `solve(problem, solver, options, what)` | `system.py` |
| θ = (ψ, χ, β, A, κ, p, 𝕀{sells reserve}, firm); dᶠⁱʳᵐ = firm × minₜ δₜ, the data center's contract | `LoadType(psi, chi, beta, A, kappa, p, sells_reserve, firm)`; `theta.curtailable`; `theta.d_firm(delta)` (a level; None if not curtailable); `FIRM` = 0.9 | `load.py` |
| A ∈ {1ᵀ, 0, I}; θ₀…θ₃ for a data center running training or inference | `np.ones((1, T))`, `np.zeros((0, T))`, `np.eye(T)` in `named_types(T, workload)` with `WORKLOAD` (keyword rows, A a function of T), `P` | `load.py` |
| V = −χ Σₜ max(δₜ − dₜ, 0) − Σₜ (ψ/δₜ)(dₜ − δₜ)² − c^σᵀσ: χ the strike, ψ a penalty per MW of load, both $/MWh; c^σ = p(χ + 2ψβ), ∂V/∂d at the band's edge times p, a rate; 𝒟_θ (a curtailable load bids d ≥ dᶠⁱʳᵐ; σ = 0 unless it sells reserve) | `V`, `c_sigma`, `feasible` | `load.py` |
| 𝓜̃, a price-taker's belief: a dispatch and the Table 2 row | `Belief(dispatch, consistent)`; `consistent=False` is the exogenous price-taker, `True` the consistent one | `load.py` |
| the load's objective under a belief 𝓜̃ | `payoff(theta, scenario, belief, b0, d, sigma)` = V − B on the expected (d̃, σ̃); `b0` holds the ex-ante investment pool under every belief | `load.py` |
| R (QP) | `best_response(theta, scenario, belief, b0) -> (d_bid, sigma_bid)`; builds the tildes: σ̃ = σ_bid, constrained to 0 where μ̃ < c^σ; d̃ = dᶠⁱʳᵐ where the believed dispatch cut the load, if consistent | `load.py` |
| consistent price-taker | `fixed_point(theta, market, scenario, b0) -> (dispatch, believed, history)`; `b0` given, as for `best_response` | `load.py` |
| B1 | `planner(theta, market, scenario) -> (d_bid, sigma_bid)`; Ŝ^B1 is read from its clearing, as for R | `load.py` |
| B0 | `market.clear(scenario, delta, zeros, c_sigma, d_firm)`; no function | — |
| the load's belief about curtailment | set by the belief (report Table 2): the exogenous price-taker consumes its bid; the consistent one expects dᶠⁱʳᵐ where the believed dispatch cut it, `belief.dispatch.d < belief.dispatch.d_bid`. Same as λ̃ at VOLL except at an exact tie, where the LP may shed others instead | `load.py` |
| τ₀, today's tariff, the same under every construct: energy at λ, the reserve pool of the dispatch at the bid split in every hour, the investment pool split ex ante on the peak hour, and the credit μᵀσ. B = Σₖ Bᵏ | `bill(d, sigma, dispatch, d_other, b0, peak, d_hat, knows_share)`: a dict of cvxpy expressions by layer plus `credit`. `share(pool, x, x_hat, x_other, knows_share)` is the split, written once; `peak_hour(d_sys)`. `dispatch` is the dispatch at the bid, the source of λ, μ and the reserve pool; `b0` the one at (δ, 0), the source of the investment pool. Everyone else's bill is `settle(own=False)`: d and d° swapped, σ = 0. Under ERCOT the investment pool is zero at the calibrated margin, so the layer bills nothing there | `tariff.py` |
| other tariffs: charge forms (marginal, split pool, two-part), ex-post pools, the reserve exemption for a curtailable load, alignment Δᵏₜ, recovery ρᵏ | not in the code since 2026-12-06; git 7950517 has `Tariff`, `Marginal`, `Share`, `TwoPart`, `exempt_curtailable`, `alignment`, `recovery` and `marginal_cost`. A curtailable load now pays the reserve charge like any other | — |
| Ŝ, expected welfare, one formula: the planner's objective and the outcome | `S_hat(theta, market, scenario, d, sigma, g, r, s, C_ordc)`, a cvxpy expression; `welfare(theta, market, scenario, dispatch)` reads it off a dispatch | `load.py` |
| settlement; fairness = everyone else's bill at R less at B0 | `settle(scenario, dispatch, b0, own)`, `fairness(scenario, responding, b0)` | `metrics.py` |
| realized dispatch: ε_t = tripped units' output + net-load error + η_t, η_t ~ N(0, (κ dₜ)²); shed is what reserve does not cover | `shed(scenario, dispatch, theta, rng, n) -> (n, T)` MWh; `worst(scenario, dispatch, k)`; `outcomes(theta, market, scenario, dispatch, draws)`: what the dispatch holds, what it sheds, and realized welfare, the report's S; `Scenario.trip` (1/MTTF), `Scenario.error` (T, 12), `Scenario.error_fit` | `realized.py` |
| R under a belief; the operator's table | `respond(theta, market, scenario, consistent) -> (dispatch, b0, believed, history)`; `summary`: one row with what the tables read: Ŝ at B0, B1, R (`S_hat_B0`, `S_hat_B1`, `S_hat_R`), `value_of_flexibility`, `efficiency`, `bill_total`, `bill_b0_total`, `bill_other_b0_total`, `fairness_*`, `rent_b0`, `rent`; at B0 and at R the terms of Ŝ (`terms`: `V`, `fuel`, `offers`, `shed_dispatch`, `C_ordc`), `reserve_cost`, `reserve_min`, `shed_draws` (results.py sums them over weeks draw by draw: a simulated year is one draw of each week), `worst_1` and `worst_2` (the worst hour's shed if the largest thermal unit trips, or the two largest), `S_realized`, `S_worst_1`, `S_worst_2` (the report's S: Ŝ with C^ORDC replaced by shed at c^shed: the mean over draws, or that one hour's); the fixed point's `iterations` and `last_change`; `table(types, markets, scenarios)` | `metrics.py` |
| the operator's rule: max-min / expected welfare s.t. g(ρ) ≤ 0 | not in the code; git 22257a4 has a `choose` | — |
| the learner (RQ4): κ² ~ Inv-Gamma(a, b), a += n/2, b += Σz²/2, κ̂² = b/(a − 1); the ERCOT curve at the bid, with v replaced in hour t by v_t = sqrt(v² + κ̂² d_t²) | no object in `src`: (a, b) are two floats in the loop, κ̂² is `scipy.stats.invgamma(a, scale=b).mean()`, the curve is `market(kappa_hat, d)`, a `replace` on today's ERCOT `ORDC`. The fixed curve is κ̂ = 0. Every operator bills the fixed curve's investment pool | `notebooks/learning.py` |
| a load that learns (fourth belief) | not in the code; git 0d47d74 has the last version | — |

Conventions: capitalized = class holding data; lowercase = function; order is always
(d, σ). **One number system**: every formula is a cvxpy expression whether its
inputs are numbers or variables; read a number with `.value`. No wrapper layer.

## Design decisions (settled; do not relitigate)

| topic | decision |
|---|---|
| accounting | c^σᵀσ sits in V **and** in the LP objective (the load offers at cost). Welfare counts it once: `S_hat = V − C_sys + c^σᵀσ`. The reserve payment μᵀσ is a **credit layer of the bill** (the `credit` entry of `bill`); the load's payoff is V − B. |
| the tariff is a function | one tariff, τ₀, written as `bill`: no object, no option. The split is `share`, used by the reserve and the investment layers; the investment pool sits on the peak hour. The credit μᵀσ is always in the bill. Tariff design is out of scope until the theory is redone; the earlier charge forms are in git 7950517. |
| what the bill reads | two `Dispatch`es plus d°: the one at the bid for λ, μ and the reserve pool, and `b0`, the one at (δ, 0), for the investment pool. The reserve charges of all load sum to the reserve cost at the cleared dispatch (changed 2026-12-08; before, the reserve pool was `b0`'s too). Inside the load's objective the dispatch at the bid is its belief; a price-setter's belief would be a dispatch whose prices are expressions. |
| own share | The exogenous price-taker takes the **posted average rate** at x̂ = δ (ERCOT posts a provisional share). The consistent price-taker **knows its share**: its charge is linearized at x̂ with the true slope Cᵏx°/(x̂+x°)², and the fixed point iterates x̂ with the prices, so it is exact at convergence. The exact charge is concave in x, so one QP cannot do it; the iteration can. x̂ is the bid the belief answered, `belief.dispatch.d_bid` (δ for the exogenous one); `bill` takes `d_hat` and `knows_share` since tariff.py cannot see the load. |
| beliefs | `Belief(dispatch, consistent)`, a frozen record with no methods. A price-taker reads λ, μ, the pools, x̂ and its expected curtailment off `dispatch`; `consistent` is the Table 2 row. A price-setter's belief is the market itself (bilevel, not built): its dispatch will carry prices that are expressions of the bid, and `payoff` reads it unchanged; `planner` already embeds dispatch with the load's bid as a variable, which is its shape. The operator knows which belief the load holds (report §3); RQ4 relaxes that. |
| clearing | `clear` takes dᶠⁱʳᵐ as a vector from the type (`theta.d_firm`), not a tariff. The cost `C_sys` and the `constraints` are written once and shared by `clear`, `planner` and `S_hat`. Net reserve X is its own variable so per-unit rows stay sparse. `clear` clips a negative offer to zero (a solver's −1e-10 on σ ≥ 0); the QPs return the solver's value. Other load sheds at VOLL (`Dispatch.s`), so λ and μ reach VOLL in shortage hours in both markets. |
| curtailment | a public contract on the data center, `LoadType.firm`: it keeps dᶠⁱʳᵐ = (1−β_min) minₜ δₜ firm whatever workload runs, constant over the window, as ERCOT SB6 and PJM Non-Firm Contract Demand use a MW level. A curtailable load bids at least dᶠⁱʳᵐ (training tolerates more than β_min, and headroom below zero would subtract from reserve). The LP curtails only where serving the load costs more than c^shed; unpaid, in exchange for connection. The reserve exemption is not in the bill: a curtailable load pays the reserve charge (git 7950517 has `exempt_curtailable`). |
| operating window | T hours from `start` (report: 𝒯); the week is the default instance, nothing is hard-coded to it. cⁱⁿᵛ is annual on the scenario and prorated by T/8760. A is one of the report's three matrices. |
| solver | Gurobi (academic license) for the LP and the QPs; about 3× HiGHS on the clearing. `Market(solver="HIGHS")` switches all of them. Clearing ≈ 1.3 s, planner ≈ 2–3 s. |
| scenario knobs | carve-out α with the system's shape; **no flat or area profile** until an RQ needs it; tightness by `reserve_margin` at the tightest hour, scaling load not capacity; over a year one scale factor (`windows`), so only the annual peak window is at the margin. Outages are not modeled; git history has them. Reserve offers are cʳⱼ = `reserve_offer` × cᵍⱼ, 0.1 in the notebooks (with cʳ = 0 the reserve price is zero outside scarcity). |
| investment pool | annual, from the B0 run over the year, spread evenly (× T/8760), floored at zero. Not per window (negative in peak weeks, where it would pay the load to consume at the peak), not allocated to scarcity weeks. The rent is the fleet's profit on available capacity, ν_jt ḡ_jt, including the reserve row's dual. |
| calibration | Dispatch clears on RTS-GMLC's real-time series at hourly means; the error is each five-minute net-load value less its hour's mean (sd 132 MW, 1.3% of peak), one series for the curve's fit and the realized path. A contingency is a thermal unit; the largest is 400 MW. Both markets hold their top price up to `CONTINGENCY_MULTIPLE` = 2 times the largest unit (PJM's memo gives 1.95, ERCOT's 3,000 MW level is 2.2 of its 1,375 MW unit): PJM at $850 on the largest online unit, then $300 for 12% of a unit more; ERCOT at VOLL less the highest fuel cost on nameplate, then a normal curve with its mean shifted up half a standard deviation. Renewables do not offer reserve. The year is 8,760 h with February 29 dropped; the base window is week 29, the year's tightest hour. Investment costs are round placeholders (1,757 M$). The reserve margin is 0.06, where ERCOT's rent (1,796 M$) pays the fleet; PJM's rent is 683 M$, leaving about 1,070 M$. Neither market sheds load in dispatch there. Dispatch does not model outages. χ = 500 for inference, κ = 0.25 for training and 0.15 for inference (placeholders). `notebooks/tune_reserve_margin.py` is the sweep. |
| operator's objective | max-min welfare over Θ **without the inflexible load** (its welfare does not move with τ), or expected welfare under a prior; subject to g(ρ) ≤ 0 per layer or in total. No regret; `efficiency` = Ŝ^B1 − Ŝ^R is reported, not optimized. |
| named types | θ₀ inflexible, θ₁ mover, θ₂ controllable, θ₃ curtailable; each for a data center running **training** (ψ, energy conserved over the window, β 0.5) or **inference** (strike χ, nothing conserved, β 0.1). The emergency row and `P["high"]` went with audit finding 29: no question varied them. Values are placeholders. The bitcoin mine is in git history; it is inference's form with a low strike. |
| repos | data from `rts-gmlc` (github.com/etrieschman/rts-gmlc, public, data only); never re-add a fetcher here. Tariff catalog lives in `docs/catalog/`. |
| parameter objects | frozen dataclasses throughout (arrays inside parameter objects); pydantic when a YAML config layer arrives with the experiment grids. |

## Layout

```
src/flexload/
  system.py   Scenario; scenario, windows, tighten, margin; Normal, Points, Expectation, Maximum, ORDC, steps, named_ordcs; Dispatch; reserve, rent, solve; Market (C_ordc, C_sys, constraints, clear); baseline, C_inv
  tariff.py   peak_hour; share; bill (τ₀)
  load.py     LoadType; WORKLOAD, FIRM, P; named_types; c_sigma; V; feasible; S_hat; welfare; Belief; payoff; best_response; fixed_point; planner
  realized.py shed; worst; outcomes
  metrics.py  settle; fairness; terms; respond; summary; table; tex
notebooks/walkthrough.py          jupytext cells; the documentation
notebooks/results.py              the results tables, in cells: settings at the top (weeks, constructs, workloads, beliefs, the base setting and the sensitivities of report Table 4); rows cached in notebooks/tables/rows.parquet, keyed by every setting; the mean reserve held at B0 and R (Table 2) is cleared separately and cached in notebooks/tables/reserve_held.csv, which is not keyed by the code: delete it after a change to dispatch or the response; writes .csv and .tex to notebooks/tables and copies .tex to FLEXLOAD_OUT (`.env`, gitignored)
notebooks/learning.py             the learning run (report RQ4), in cells: three operators on the ERCOT construct over the weeks in order, B0 and R under the exogenous belief; rows cached in notebooks/tables/learning.parquet; writes table 4, kappa_hat.csv and figure_kappa_hat.png
notebooks/tune_reserve_margin.py  the reserve-margin sweep behind the calibration
tests/        conftest (3-generator, 4-hour scenario); test_system, test_tariff, test_load, test_realized, test_metrics
docs/         assumptions.md (each assumption and its gap with reality); specifications.md (frozen); catalog/large_load_arrangements.md (designations), catalog/bill_decomposition.md (every ERCOT charge)
```

Imports run one way: system ← tariff ← load ← realized ← metrics. 52 tests.

## What is built and what is not

Built: the reserve construct as one object (ERCOT, PJM, hard N−1); the curtailable
contract; the two workloads; today's tariff; the price-taker QP (posted rate or known share);
the consistent fixed point; the planner; realized dispatch; the outcomes; the results
workbook; the learning run, a loop in a notebook.

Not built: the price-setter (bilevel); the operator's choice
of tariff; a run over 52 weeks and seeds. See "To do" at the top.

Two findings to keep in mind:

1. **The consistent price-taker can cycle under ERCOT.** The load leaves the scarcity
   hours, scarcity vanishes, prices fall, the load returns. The map from prices to
   response to prices does not have a pure-strategy fixed point when the load's tolerance band
   straddles a merit-order step at the peak: the load is large enough to change the
   marginal unit. `fixed_point(damping=None)` averages the iteration and `history`
   shows whether it settled; `damping=0.5` converges in ~17 steps on PJM.
2. `C_sys` carries the ORDC as a cost, C^ORDC, under every construct, so welfare levels
   are costs; each construct still prices its own model of ε, so compare constructs on
   realized shed, not on C^ORDC.
