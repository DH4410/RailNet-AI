"""Variable-width conformal intervals for completed-arrival delay forecasts."""
from __future__ import annotations

import numpy as np


def envelope(lower, upper, center):
    """Repair quantile crossing and include the selected point forecast."""
    lo, hi, point = map(lambda x: np.asarray(x, dtype=float), (lower, upper, center))
    if lo.shape != hi.shape or lo.shape != point.shape:
        raise ValueError("Bounds and point forecasts must have identical shapes")
    if not all(np.isfinite(v).all() for v in (lo, hi, point)):
        raise ValueError("Nonfinite prediction")
    return np.minimum(np.minimum(lo, hi), point), np.maximum(np.maximum(lo, hi), point)


def expansion(y, lower, upper, coverage=.9):
    """Conservative split-CQR expansion; never shrink already wide intervals.

    The finite-sample quantile rank is ceil((n+1)*coverage). The nonnegative
    conformity score measures how far a label lies outside its interval.
    Exchangeability is not established for correlated rail observations.
    """
    y, lo, hi = map(lambda x: np.asarray(x, dtype=float), (y, lower, upper))
    if y.ndim != 1 or y.shape != lo.shape or y.shape != hi.shape or not len(y):
        raise ValueError("Expected equally sized nonempty one-dimensional arrays")
    if not 0 < coverage < 1 or np.any(lo > hi) or not all(
        np.isfinite(v).all() for v in (y, lo, hi)
    ):
        raise ValueError("Invalid bounds, labels or coverage")
    rank = int(np.ceil((len(y)+1)*coverage))
    if rank > len(y):
        raise ValueError("Too few calibration rows")
    residual = np.maximum(0, np.maximum(lo-y, y-hi))
    return float(np.partition(residual, rank-1)[rank-1])


def interval_scores(y, lower, upper, coverage=.9):
    """Empirical coverage, width and proper interval score (lower is better)."""
    y, lo, hi = map(lambda x: np.asarray(x, dtype=float), (y, lower, upper))
    if y.ndim != 1 or y.shape != lo.shape or y.shape != hi.shape or not len(y):
        raise ValueError("Expected equally sized nonempty one-dimensional arrays")
    if not 0 < coverage < 1 or np.any(lo > hi) or not all(
        np.isfinite(v).all() for v in (y, lo, hi)
    ):
        raise ValueError("Invalid interval")
    width = hi-lo
    outside = np.maximum(lo-y, 0) + np.maximum(y-hi, 0)
    return {"coverage": float(np.mean((lo <= y) & (y <= hi))),
            "mean_width_minutes": float(width.mean()),
            "median_width_minutes": float(np.median(width)),
            "interval_score": float(np.mean(width + 2/(1-coverage)*outside))}
