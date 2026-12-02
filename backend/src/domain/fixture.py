"""Sample observations for the documented workflow."""
import numpy as np


def observation(i, rng):
    light, tension = rng.normal(0, 0.85, size=2)
    base = np.array([29.0, 7.2, 59.0, 1.43, 18.0])
    loads = np.array([[2.8, 0.1], [0.43, -0.19], [2.3, 3.8], [0.033, 0.018], [1.32, -0.25]])
    values = base + loads @ np.array([light, tension]) + rng.normal(0, [0.19, 0.035, 0.32, 0.005, 0.08])
    channels = ("transmit_pct", "color_delta", "drape_mm", "thickness_mm", "reflect_pct")
    if i % 17 == 1:
        j = (i // 17) % len(channels)
        values[j] += [11.5, 2.6, 19.0, 0.203, 6.4][j]
    return dict(zip(channels, values))


def sample_rows():
    rng = np.random.default_rng(769)
    rows = []
    for i in range(180):
        fields = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in fields.items()}
        rows.append({"id": f"curtain-ro-{i + 1:03d}", **values})
    return rows
