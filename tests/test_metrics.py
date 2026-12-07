from __future__ import annotations

import numpy as np

from flexload.load import c_sigma, named_types, welfare
from flexload.metrics import terms


def test_the_terms_of_S_hat_add_up(market, small):
    theta = named_types(small.T)["mover"]
    dp = market.clear(small, small.delta, np.zeros(small.T), c_sigma(theta, small.delta), theta.d_firm(small.delta))
    t = terms(theta, market, small, dp)
    assert np.isclose(welfare(theta, market, small, dp), t["V"] - t["fuel"] - t["offers"] - t["shed_dispatch"] - t["C_ordc"], rtol=1e-9)
