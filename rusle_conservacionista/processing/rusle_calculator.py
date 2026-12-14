import numpy as np


def compute_ls_factor(slope_pct, ramp_length_m, m=0.5):
    """LS = (lambda / 22.13)^m * (0.065 + 0.045*s + 0.0065*s^2)."""
    s = np.maximum(slope_pct, 0.1)
    l_fac = (ramp_length_m / 22.13) ** m
    s_fac = 0.065 + 0.045 * s + 0.0065 * (s ** 2)
    return l_fac * s_fac


def calculate_rusle_and_scenarios(slope_pct, zones, mask, mdt_info, zone_params,
                                  cordoes, talvegues, R, K, C, custom_zones, custom_risks):
    """Calcula RUSLE por zona e compara cenários (Sem, Mínimo, Otimizado, Completo, Personalizado)."""
    px_ha = (mdt_info["pixel_size"] ** 2) / 10000.0
    total_area_ha = float(np.sum(mask) * px_ha)

    rusle_sem_map = np.full_like(slope_pct, np.nan, dtype=np.float32)
    rusle_com_map = np.full_like(slope_pct, np.nan, dtype=np.float32)

    zone_stats = {}
    for z in [1, 2, 3, 4, 5]:
        zm = (zones == z)
        if not np.any(zm):
            continue
        area_ha = float(np.sum(zm) * px_ha)
        s_mean = float(np.nanmean(slope_pct[zm]))
        eh_base = zone_params.get(z, {}).get("eh", 120.0)
        ls_arr = compute_ls_factor(slope_pct[zm], eh_base, m=0.5)

        a_sem = R * K * ls_arr * C * 1.0
        a_com = R * K * ls_arr * C * 0.25

        rusle_sem_map[zm] = a_sem
        rusle_com_map[zm] = a_com

        zone_stats[f"Z{z}"] = {
            "area_ha": round(area_ha, 2),
            "pct_talhao": round(100.0 * area_ha / max(total_area_ha, 0.01), 1),
            "decliv_media_pct": round(s_mean, 2),
            "rusle_sem": round(float(np.nanmean(a_sem)), 2),
            "rusle_com": round(float(np.nanmean(a_com)), 2),
        }

    def eval_scenario(active_zones, active_risks):
        veg_cord_ha = sum(c["buffer"].GetArea() for c in cordoes if c["zona"] in active_zones) / 10000.0
        veg_talv_ha = sum(t["buffer"].GetArea() for t in talvegues if t["risco"] in active_risks) / 10000.0
        veg_ha = min(total_area_ha, veg_cord_ha + veg_talv_ha)

        weighted_a = 0.0
        for z_key, st in zone_stats.items():
            z_num = int(z_key[1:])
            a_val = st["rusle_com"] if z_num in active_zones else st["rusle_sem"]
            weighted_a += a_val * st["area_ha"]
        rusle_mean = weighted_a / max(total_area_ha, 0.01)

        return {
            "rusle_t_ha_ano": round(rusle_mean, 2),
            "vegetacao_ha": round(veg_ha, 2),
            "vegetacao_pct": round(100.0 * veg_ha / max(total_area_ha, 0.01), 1),
            "producao_ha": round(max(0.0, total_area_ha - veg_ha), 2),
        }

    scenarios = {
        "SEM_CONSERVACAO": eval_scenario([], []),
        "MINIMO": eval_scenario([3, 4], ["Alto"]),
        "OTIMIZADO": eval_scenario([1, 2, 3, 4], ["Alto"]),
        "COMPLETO": eval_scenario([1, 2, 3, 4], ["Alto", "Moderado", "Baixo"]),
        "PERSONALIZADO": eval_scenario(custom_zones, custom_risks),
    }

    return {
        "area_total_ha": round(total_area_ha, 2),
        "zonas": zone_stats,
        "cenarios": scenarios,
        "rusle_sem_map": rusle_sem_map,
        "rusle_com_map": rusle_com_map,
    }
