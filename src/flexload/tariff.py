"""τ₀, today's tariff: how the load's bill B recovers each layer's cost.
Report §3, "Tariff".

    energy       λᵀd                               the price on each MWh
    reserve      Σ_t Cʳᵉˢ_t d_t / (d̂_t + d°_t)     the load's share of the pool, hour by hour
    investment   Ĉⁱⁿᵛ d_t* / (d̂_t* + d°_t*)        its share on the peak hour t*
    credit       −μᵀσ                              the payment for the reserve it sold

The reserve pool Cʳᵉˢ is the dispatch's own, μ × the reserve bought in each
hour. The investment pool Ĉⁱⁿᵛ is ex ante: it comes from the dispatch at (δ, 0).
x̂ is the consumption the load's charge is linearized at, so that its best
response is a QP. A load that takes the posted rate pays the average rate
C/(x̂ + x°) on each MWh (the exogenous price-taker). A load that knows its
share pays along the tangent of the exact charge at x̂ (the consistent
price-taker). At settlement x̂ = x and the split is exact either way.

Formulas are cvxpy expressions on numbers or variables alike; read ``.value``.
"""

from __future__ import annotations

import cvxpy as cp
import numpy as np

from .system import Dispatch

LAYERS = ("energy", "reserve", "investment")


def peak_hour(d_sys: np.ndarray) -> np.ndarray:
    """Hours one-hot at the peak of ``d_sys``."""
    hours = np.zeros(d_sys.shape[0])
    hours[int(np.argmax(d_sys))] = 1.0
    return hours


def share(pool: np.ndarray, x, x_hat: np.ndarray, x_other: np.ndarray, knows_share: bool = False):
    """Σ_t pool_t x_t / (x̂_t + x°_t), the load's share of a pool by its share of
    consumption, linear in x around x̂. Posted rate: the average rate at x̂ times
    x. Knows its share: the tangent at x̂, slope pool x° / (x̂ + x°)²."""
    rate = pool / (x_hat + x_other)
    if not knows_share:
        return cp.sum(cp.multiply(rate, x))
    return np.sum(rate * x_hat) + cp.sum(cp.multiply(rate * x_other / (x_hat + x_other), x - x_hat))


def bill(
    d,
    sigma,
    dispatch: Dispatch,
    d_other: np.ndarray,
    b0: Dispatch,
    peak: np.ndarray,
    d_hat: np.ndarray | None = None,
    knows_share: bool = False,
) -> dict:
    """The bill under τ₀, by layer: energy at λ; the reserve pool of
    ``dispatch`` split in every hour; the investment pool of ``b0`` split on
    the hour ``peak``; and the reserve payment −μᵀσ as ``credit``. ``dispatch``
    is the dispatch at the bid, or the load's belief inside its objective;
    ``b0`` is the dispatch at (δ, 0). ``d_hat`` (x̂) is where the split is linearized: d
    itself at settlement, and required when d is a variable."""
    d_hat = d if d_hat is None else d_hat
    return {
        "energy": cp.sum(cp.multiply(dispatch.lam, d)),
        "reserve": share(dispatch.C_res, d, d_hat, d_other, knows_share),
        "investment": share(b0.C_inv * peak, d, d_hat, d_other, knows_share),
        "credit": -cp.sum(cp.multiply(dispatch.mu, sigma)),
    }
