import numpy as np

NEIGHBORS = [
    (-1,  0, 1.0),
    (-1,  1, np.sqrt(2)),
    ( 0,  1, 1.0),
    ( 1,  1, np.sqrt(2)),
    ( 1,  0, 1.0),
    ( 1, -1, np.sqrt(2)),
    ( 0, -1, 1.0),
    (-1, -1, np.sqrt(2)),
]


def compute_d8_flow(mdt, pixel_size, feedback=None):
    """
    Calcula Flow Direction (0..7, -1 = pit/nodata) e Flow Accumulation (ha)
    em NumPy puro sobre o MDT completo (O'Callaghan & Mark, 1984).
    """
    rows, cols = mdt.shape
    fdir = np.full((rows, cols), -1, dtype=np.int8)
    max_slope = np.zeros((rows, cols), dtype=np.float32)
    valid = ~np.isnan(mdt)

    if feedback:
        feedback.pushInfo("Calculando D8 Flow Direction (MDT completo)...")

    for idx, (dr, dc, dfac) in enumerate(NEIGHBORS):
        dist = pixel_size * dfac
        r_src = slice(max(0, -dr), rows - max(0, dr))
        c_src = slice(max(0, -dc), cols - max(0, dc))
        r_dst = slice(max(0, dr), rows - max(0, -dr))
        c_dst = slice(max(0, dc), cols - max(0, -dc))

        diff = (mdt[r_src, c_src] - mdt[r_dst, c_dst]) / dist
        better = valid[r_src, c_src] & valid[r_dst, c_dst] & (diff > max_slope[r_src, c_src])

        ms_view = max_slope[r_src, c_src]
        fd_view = fdir[r_src, c_src]
        ms_view[better] = diff[better]
        fd_view[better] = idx

    if feedback:
        feedback.pushInfo("Calculando Flow Accumulation (ordenando células da mais alta para a mais baixa)...")

    valid_indices = np.flatnonzero(valid)
    elev_valid = mdt.ravel()[valid_indices]
    order = valid_indices[np.argsort(-elev_valid)]

    acc = np.zeros(rows * cols, dtype=np.float32)
    acc[valid_indices] = 1.0
    fdir_flat = fdir.ravel()
    offsets = np.array([dr * cols + dc for dr, dc, _ in NEIGHBORS], dtype=np.int64)

    n_total = len(order)
    step_report = max(1, n_total // 20)
    for i, idx in enumerate(order):
        d = fdir_flat[idx]
        if d >= 0:
            acc[idx + offsets[d]] += acc[idx]
        if feedback and (i % step_report == 0):
            feedback.setProgress(20 + int(30 * i / n_total))

    acc_2d = acc.reshape((rows, cols))
    acc_ha = acc_2d * (pixel_size ** 2) / 10000.0
    acc_ha[~valid] = np.nan
    return fdir, acc_ha
