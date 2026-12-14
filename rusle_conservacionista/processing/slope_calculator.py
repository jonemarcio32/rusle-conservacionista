import numpy as np


def calculate_slope(mdt, pixel_size):
    """Declividade em percentual usando kernel 3x3 de Horn (1981)."""
    dzdx = (
        mdt[:-2, 2:] + 2.0 * mdt[1:-1, 2:] + mdt[2:, 2:]
        - mdt[:-2, :-2] - 2.0 * mdt[1:-1, :-2] - mdt[2:, :-2]
    ) / (8.0 * pixel_size)

    dzdy = (
        mdt[:-2, :-2] + 2.0 * mdt[:-2, 1:-1] + mdt[:-2, 2:]
        - mdt[2:, :-2] - 2.0 * mdt[2:, 1:-1] - mdt[2:, 2:]
    ) / (8.0 * pixel_size)

    slope_pct = np.sqrt(dzdx ** 2 + dzdy ** 2) * 100.0
    result = np.full_like(mdt, np.nan, dtype=np.float32)
    result[1:-1, 1:-1] = slope_pct
    return result
