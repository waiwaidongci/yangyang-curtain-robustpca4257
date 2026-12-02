"""Locate local fabric discrepancies using principal component pursuit."""
import numpy as np

from src.domain.numeric import matrix, number


CHANNELS = ("transmit_pct", "color_delta", "drape_mm", "thickness_mm", "reflect_pct")
SOLVER_TOLERANCE = 1e-6
LIMIT_ITERATIONS = 500
SPARSE_PENALTY = 0.20


def soft_threshold(value, minimum):
    return np.sign(value) * np.maximum(np.abs(value) - minimum, 0)


def decompose(values):
    # Inexact augmented Lagrange multiplication, Lin, Chen and Ma (2010).
    # A batch-by-channel matrix lets the model distinguish correlated shifts
    # across all swatch channels from a handful of contaminated cells.
    singular_max = np.linalg.svd(values, compute_uv=False)[0]
    if singular_max < 1e-8:
        raise ValueError("No material deviation remains after centering the curtain observations.")
    magnitude = np.linalg.norm(values, ord="fro")
    # The five-channel layout is much narrower than an image. This fixed
    # penalty reflects that only one channel at a blemish typically shifts.
    dual = values / max(singular_max, np.max(np.abs(values)) / SPARSE_PENALTY)
    sparse = np.zeros_like(values)
    mu = 1.25 / singular_max
    for step in range(1, LIMIT_ITERATIONS + 1):
        previous = sparse
        u, singular, vt = np.linalg.svd(values - sparse + dual / mu, full_matrices=False)
        shrunken = np.maximum(singular - 1 / mu, 0)
        low_rank = (u * shrunken) @ vt
        sparse = soft_threshold(values - low_rank + dual / mu, SPARSE_PENALTY / mu)
        residual = values - low_rank - sparse
        error = np.linalg.norm(residual, ord="fro") / magnitude
        dual_change = mu * np.linalg.norm(sparse - previous, ord="fro") / magnitude
        if error < SOLVER_TOLERANCE and dual_change < 1e-5:
            return low_rank, sparse, shrunken, error, step
        dual += mu * residual
        # Balance primal feasibility with change in the dual constraint, so
        # correlated baseline channels and large spots can converge together.
        if error > 10 * dual_change:
            mu *= 1.4
        elif dual_change > 10 * error:
            mu /= 1.4
    raise ValueError("Low-rank decomposition did not converge. Check the coverage by curtain segment.")


def evaluate(rows, params):
    measured = matrix(rows, CHANNELS)
    center = np.median(measured, axis=0)
    mad = 1.4826 * np.median(np.abs(measured - center), axis=0)
    if np.any(mad < 1e-6):
        raise ValueError("All five curtain channels need measurable batch variation.")
    low_rank, sparse, singular, error, steps = decompose((measured - center) / mad)
    baseline = low_rank * mad + center
    energy = singular ** 2
    if energy.sum() < 1e-12:
        raise ValueError("No common baseline component could be recovered from these channels.")
    deviations = np.amax(np.abs(sparse), axis=1)
    channels = np.argmax(np.abs(sparse), axis=1)
    return {
        "metrics": {
            "relative_decomposition_error": number(error),
            "baseline_two_component_share": number(energy[:2].sum() / energy.sum()),
            "segments_to_recheck": int(np.count_nonzero(deviations >= params.deviation_limit)),
        },
        "diagnostics": {
            "solver_steps": steps,
            "channel_order": list(CHANNELS),
            "scale": dict(zip(CHANNELS, map(number, mad))),
            "center": dict(zip(CHANNELS, map(number, center))),
            "baseline_singular_values": list(map(number, singular)),
            "sparse_penalty": SPARSE_PENALTY,
            "sparse_recheck_limit": params.deviation_limit,
        },
        "records": [
            {"id": row["id"], "sparse_peak": number(dev),
             "repeat_channel": CHANNELS[channel] if dev > 1e-6 else "none",
             "signed_deviation_in_units": number(sparse[index, channel] * mad[channel]),
             "channel_baseline_in_units": number(baseline[index, channel]),
             "review": bool(dev >= params.deviation_limit)}
            for index, (row, channel, dev) in enumerate(zip(rows, channels, deviations))
        ],
    }
