"""Rasch (1PL) item calibration by marginal maximum likelihood with EM (Bock & Aitkin).

Persons are assessment attempts (each attempt has its own ability); abilities are
integrated out over a N(0, 1) prior on a fixed quadrature grid, which also identifies the
scale. Unanswered items are treated as missing, not wrong. Person-level estimates are
used only transiently for fit statistics and are never stored.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

FloatArray = NDArray[np.float64]


@dataclass(frozen=True, slots=True)
class RaschResult:
    difficulty: FloatArray  # b_i
    standard_error: FloatArray
    infit: FloatArray  # information-weighted mean-square (expected ~1)
    outfit: FloatArray  # unweighted mean-square (expected ~1)
    responses: NDArray[np.int64]
    reliability: float  # EAP reliability of the ability scale
    iterations: int
    converged: bool
    log_likelihood: float


def _sigmoid(x: FloatArray) -> FloatArray:
    return np.asarray(1.0 / (1.0 + np.exp(-x)), dtype=np.float64)


def fit_rasch(
    responses: FloatArray,
    *,
    quadrature_points: int = 41,
    max_iterations: int = 200,
    tolerance: float = 1e-4,
) -> RaschResult:
    """``responses``: persons x items, 1 = correct, 0 = incorrect, NaN = not presented."""
    observed = ~np.isnan(responses)
    x = np.where(observed, responses, 0.0)
    m = observed.astype(np.float64)
    n_items = responses.shape[1]
    if responses.shape[0] < 2 or n_items < 2:
        raise ValueError("need at least 2 persons and 2 items")

    nodes = np.linspace(-4.0, 4.0, quadrature_points)
    log_prior = -0.5 * nodes**2
    log_prior -= np.logaddexp.reduce(log_prior)

    p_values = np.clip(x.sum(0) / np.maximum(m.sum(0), 1), 0.02, 0.98)
    b = np.log((1 - p_values) / p_values)  # logit start values
    previous = -np.inf
    converged = False
    iteration = 0
    log_likelihood = -np.inf
    for iteration in range(1, max_iterations + 1):  # noqa: B007
        p = _sigmoid(nodes[:, None] - b[None, :])  # Q x I
        log_p, log_q = np.log(p), np.log1p(-p)
        # persons x Q log-likelihood of the observed responses
        ll = x @ log_p.T + (m - x) @ log_q.T
        joint = ll + log_prior[None, :]
        marginal = np.logaddexp.reduce(joint, axis=1)
        posterior = np.exp(joint - marginal[:, None])  # persons x Q
        log_likelihood = float(marginal.sum())

        n_iq = posterior.T @ m  # expected presentations per node and item
        r_iq = posterior.T @ x  # expected correct
        gradient = (n_iq * p - r_iq).sum(0)
        information = (n_iq * p * (1 - p)).sum(0)
        b = b + gradient / np.maximum(information, 1e-9)

        if abs(log_likelihood - previous) < tolerance:
            converged = True
            break
        previous = log_likelihood

    p = _sigmoid(nodes[:, None] - b[None, :])
    information = (n_iq * p * (1 - p)).sum(0)
    se = 1.0 / np.sqrt(np.maximum(information, 1e-9))

    # EAP abilities (transient) for fit statistics and reliability.
    eap = posterior @ nodes
    psd2 = posterior @ nodes**2 - eap**2
    expected = _sigmoid(eap[:, None] - b[None, :])
    variance = expected * (1 - expected)
    residual2 = np.where(observed, (x - expected) ** 2, 0.0)
    count = m.sum(0)
    outfit = (np.where(observed, residual2 / np.maximum(variance, 1e-9), 0.0)).sum(0) / np.maximum(
        count, 1
    )
    infit = residual2.sum(0) / np.maximum((variance * m).sum(0), 1e-9)
    var_eap = float(np.var(eap))
    reliability = var_eap / (var_eap + float(np.mean(psd2))) if var_eap > 0 else 0.0

    return RaschResult(
        difficulty=b,
        standard_error=se,
        infit=infit,
        outfit=outfit,
        responses=count.astype(np.int64),
        reliability=reliability,
        iterations=iteration,
        converged=converged,
        log_likelihood=log_likelihood,
    )
