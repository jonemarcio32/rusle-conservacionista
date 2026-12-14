import numpy as np


def classify_zones(slope_pct, mask):
    """Classifica zonas dentro do talhão: Z1(0-3%), Z2(3-8%), Z3(8-13%), Z4(13-20%), Z5(>20%)."""
    zones = np.zeros_like(slope_pct, dtype=np.uint8)
    valid = mask & (~np.isnan(slope_pct))

    zones[valid & (slope_pct <= 3.0)] = 1
    zones[valid & (slope_pct > 3.0) & (slope_pct <= 8.0)] = 2
    zones[valid & (slope_pct > 8.0) & (slope_pct <= 13.0)] = 3
    zones[valid & (slope_pct > 13.0) & (slope_pct <= 20.0)] = 4
    zones[valid & (slope_pct > 20.0)] = 5
    return zones
