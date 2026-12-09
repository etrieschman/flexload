# flexload

A game between a system operator and one large flexible load in a wholesale
electricity market. The operator's reserve construct prices reserve. The load
bids against today's tariff. Dispatch clears on a single-node RTS-GMLC week,
the bill settles, and then the imbalance realizes: units trip, net load moves
within the hour, and reserve covers it or energy goes unserved.

The model is specified in the report, *Operating reserve constructs for flexible
loads in wholesale electricity markets* (§3, Game formulation), and this package
transcribes it. Symbols keep their letters and words keep their words.
`CLAUDE.md` holds the notation table from report to code, the design decisions
and what is built. `docs/assumptions.md` lists each modeling assumption and its
gap with reality.

Five modules, each importing only the ones before it: `system` (the scenario,
the reserve construct, dispatch), `tariff`, `load` (the type, the best
response, the operator's benchmark), `realized` (unserved energy after dispatch),
`metrics`. Every
formula is a cvxpy expression; read a number with `.value`.

```python
from dataclasses import replace

import numpy as np
import flexload as fl

weeks = fl.windows()                                         # the year in weeks: load at 10% of the system, a 6% margin
scenario = weeks[29]                                         # the week with the year's tightest hour
market = fl.Market(fl.named_ordcs(scenario)["ercot"])        # the reserve construct: "ercot", "pjm" or "n-1"
market = replace(market, C_inv_year=fl.C_inv(market, weeks)) # generators' fixed cost less their rent over the year, cached
theta = fl.named_types(scenario.T, "training")["mover"]      # a firm data center running training

offer = fl.c_sigma(theta, scenario.delta)
b0 = market.clear(scenario, scenario.delta, np.zeros(scenario.T), offer)        # B0
d, sigma = fl.best_response(theta, scenario, fl.Belief(b0, False), b0)       # R, exogenous price-taker, under today's tariff
dispatch = market.clear(scenario, d, sigma, offer)
charges = fl.settle(scenario, dispatch, b0)                                  # the bill by layer
mwh = fl.shed(scenario, dispatch, theta, np.random.default_rng(0), 200)      # (draws, T) unserved energy after dispatch
```

Setup, tests, the walkthrough and the results tables:

```bash
uv sync
uv run pytest -q
uv run python notebooks/walkthrough.py     # one window end to end, with the benchmarks and the metrics
uv run python notebooks/results.py      # the results tables; settings at the top, rows cached in notebooks/tables
uv run python notebooks/learning.py     # the learning run: an operator that learns the load's variability
```

The first run fetches the data; the walkthrough takes about a minute, the
tables about ten on a first run and seconds once their rows are cached. Both also run cell by cell in the `flexload (uv)` kernel.
Set `FLEXLOAD_OUT` in the environment or in `.env` at the repo root to a folder
and `results.py` also copies each .tex there, flat, for the report.

Data comes from [rts-gmlc](https://github.com/etrieschman/rts-gmlc), a git
dependency imported as `rts_gmlc` at the top of `system.py`, fetched once into
`~/.cache/rts_gmlc`. The LP and QP solver is Gurobi (academic license).
