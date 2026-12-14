import os
from collections import defaultdict

import numpy as np
from osgeo import gdal, ogr
from scipy.interpolate import splprep, splev

SOIL_COEFFS = {
    0: (1.5, 1.0),
    1: (1.0, 0.8),
    2: (0.5, 0.6),
}

ZONE_NAMES = {
    1: "Z1-Plano (≤3%)",
    2: "Z2-Suave Ondulado (3-8%)",
    3: "Z3-Ondulado (8-13%)",
    4: "Z4-Forte Ondulado (13-20%)",
}


def smooth_coords(coords, num_points=200):
    """Suavização com spline cúbica (scipy.interpolate.splprep/splev)."""
    if len(coords) < 4:
        return coords
    xf, yf = [coords[0][0]], [coords[0][1]]
    for x, y in coords[1:]:
        if x != xf[-1] or y != yf[-1]:
            xf.append(x)
            yf.append(y)
    if len(xf) < 4:
        return coords
    try:
        tck, _ = splprep([xf, yf], s=None, k=3)
        u_new = np.linspace(0, 1, min(max(len(xf) * 2, num_points), 500))
        xn, yn = splev(u_new, tck)
        return list(zip(xn, yn))
    except Exception:
        return coords


def lombardi_neto_spacing(slope_mean, soil_group_idx):
    """Calcula IV, EH e EH_veg (70% do EH) segundo Lombardi Neto (1989)."""
    a, b = SOIL_COEFFS.get(soil_group_idx, (1.5, 1.0))
    d = max(float(slope_mean), 0.5)
    iv = a + (b * d)
    eh = iv / (d / 100.0)
    eh_veg = eh * 0.70
    iv_veg = iv * 0.70
    return iv, eh, eh_veg, iv_veg


def _create_masked_band(mdt_info, mask, work_dir):
    """Cria um raster temporário do MDT mascarado (pixels fora da máscara = nodata).

    Isso é essencial para ContourGenerate: ao operar apenas nos pixels dentro
    do talhão, as curvas de nível são geradas somente na área de interesse,
    produzindo o mesmo resultado da simulação original.
    """
    mdt_arr = mdt_info["array"].copy()
    nodata_val = -9999.0

    # Mascarar pixels fora do talhão
    mdt_arr[~mask] = nodata_val

    # Criar GeoTIFF temporário
    masked_path = os.path.join(work_dir, "mdt_masked.tif")
    rows, cols = mdt_arr.shape
    gt = mdt_info["geotransform"]
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(masked_path, cols, rows, 1, gdal.GDT_Float32)
    ds.SetGeoTransform(gt)
    ds.SetProjection(mdt_info["projection"])
    b = ds.GetRasterBand(1)
    b.SetNoDataValue(nodata_val)
    b.WriteArray(mdt_arr)
    ds.FlushCache()
    ds = None

    # Reabrir para leitura
    ds = gdal.Open(masked_path)
    band = ds.GetRasterBand(1)
    return ds, band, nodata_val


def _vectorize_zone(zones, z, gt, proj, boundary_geom):
    """Converte zona raster em polígono vetorial, clippado ao limite do talhão."""
    rows, cols = zones.shape
    z_arr = np.zeros((rows, cols), dtype=np.uint8)
    z_arr[zones == z] = 1

    drv_mem = gdal.GetDriverByName("MEM")
    mem_ds = drv_mem.Create("", cols, rows, 1, gdal.GDT_Byte)
    mem_ds.SetGeoTransform(gt)
    mem_ds.SetProjection(proj)
    mem_ds.GetRasterBand(1).WriteArray(z_arr)

    vec_drv = ogr.GetDriverByName("Memory")
    vec_ds = vec_drv.CreateDataSource(f"zone_{z}")
    vec_lyr = vec_ds.CreateLayer(f"z{z}", geom_type=ogr.wkbPolygon)
    vec_lyr.CreateField(ogr.FieldDefn("DN", ogr.OFTInteger))
    gdal.Polygonize(mem_ds.GetRasterBand(1), None, vec_lyr, 0)

    zone_multi = ogr.Geometry(ogr.wkbMultiPolygon)
    for f in vec_lyr:
        if f.GetField("DN") == 1:
            g = f.GetGeometryRef()
            if g:
                zone_multi.AddGeometry(g.Clone())

    mem_ds = None
    vec_ds = None

    zone_union = zone_multi.UnionCascaded()
    return zone_union.Intersection(boundary_geom)


def generate_cordoes(mdt_info, slope_pct, zones, boundary_geom, soil_group_idx,
                     cord_width, work_dir, feedback=None):
    """Gera cordões de vegetação por zona — idêntico à simulação original.

    Abordagem:
      1. Contornos são gerados no MDT mascarado ao LIMITE do talhão (não por zona).
         Isso produz linhas de contorno suaves e contínuas.
      2. Cada zona é vetorizada em polígono.
      3. Para cada zona, os contornos gerados no IV da zona são clippados ao
         polígono da zona.
      4. Para cada nível de elevação, mantém-se apenas o segmento MAIS LONGO
         (≥ 50 m), evitando fragmentos curtos de bordas de zona.
    """
    if boundary_geom is None:
        if feedback:
            feedback.reportError("boundary_geom é None — impossível gerar cordões!")
        return [], {}

    mdt_arr = mdt_info["array"]
    gt = mdt_info["geotransform"]
    proj = mdt_info["projection"]

    if feedback:
        feedback.pushInfo("[Cordões] Gerando contornos no MDT do talhão, "
                          "clip por zona, maior segmento por cota")

    # ── 1. Criar MDT mascarado ao LIMITE (todas as zonas) ──
    boundary_mask = (zones > 0)
    n_valid = int(np.sum(boundary_mask))
    if n_valid == 0:
        if feedback:
            feedback.pushWarning(
                "[Cordões] Nenhum pixel válido (zona > 0) dentro do limite — "
                "talhão pode ser menor que a resolução do MDT. Pulando cordões."
            )
        return [], {}

    bnd_ds, bnd_band, nodata_val = _create_masked_band(
        mdt_info, boundary_mask, work_dir
    )
    elev_min_full = float(np.nanmin(mdt_arr[boundary_mask]))

    # ── 2. Vetorizar zonas ──
    zone_polys = {}
    for z in [1, 2, 3, 4]:
        z_mask = (zones == z)
        n_px = int(np.sum(z_mask))
        if n_px < 100:
            if feedback and n_px > 0:
                feedback.pushInfo(
                    f"  Zona {z}: apenas {n_px} px "
                    f"({n_px * abs(gt[1]) ** 2 / 10000:.2f} ha) — insuficiente"
                )
            continue
        zone_polys[z] = _vectorize_zone(zones, z, gt, proj, boundary_geom)

    # ── 3. Gerar cordões por zona ──
    cordoes_features = []
    zone_params = {}

    for z in [1, 2, 3, 4]:
        if z not in zone_polys:
            continue

        z_mask = (zones == z)
        n_px = int(np.sum(z_mask))
        s_mean = float(np.nanmean(slope_pct[z_mask]))
        iv, eh, eh_veg, iv_veg = lombardi_neto_spacing(s_mean, soil_group_idx)
        zone_params[z] = {"slope_mean": s_mean, "iv": iv, "eh": eh, "eh_veg": eh_veg}

        if feedback:
            feedback.pushInfo(
                f"  Zona {z}: {n_px} px, slope_mean={s_mean:.2f}%, "
                f"iv={iv:.2f} m, eh_veg={eh_veg:.1f} m"
            )

        # ContourGenerate no MDT completo do talhão, no IV desta zona
        mem_drv = ogr.GetDriverByName("Memory")
        tmp_ds = mem_drv.CreateDataSource(f"contours_z{z}")
        tmp_lyr = tmp_ds.CreateLayer("c", geom_type=ogr.wkbLineString)
        tmp_lyr.CreateField(ogr.FieldDefn("ELEV", ogr.OFTReal))

        gdal.ContourGenerate(
            bnd_band, iv, elev_min_full, [], 1, nodata_val,
            tmp_lyr, -1, 0
        )

        total_contours = tmp_lyr.GetFeatureCount()
        if feedback:
            feedback.pushInfo(
                f"    ContourGenerate: {total_contours} linhas (IV={iv:.2f} m)"
            )

        # Clipar cada contorno ao polígono da zona e coletar segmentos
        # Chave: (elevação arredondada) → lista de (comprimento, WKT)
        zone_poly = zone_polys[z]
        elev_segments = defaultdict(list)

        tmp_lyr.ResetReading()
        for feat in tmp_lyr:
            elev = feat.GetField("ELEV")
            if elev is None:
                continue

            geom = feat.GetGeometryRef()
            if geom is None or geom.IsEmpty():
                continue

            try:
                clipped = geom.Intersection(zone_poly)
            except Exception:
                continue

            if clipped is None or clipped.IsEmpty():
                continue

            # Extrair partes LineString (pode vir como Multi ou Collection)
            clipped_base = ogr.GT_Flatten(clipped.GetGeometryType())
            if clipped_base == ogr.wkbLineString:
                parts = [clipped]
            elif clipped_base in (ogr.wkbMultiLineString,
                                  ogr.wkbGeometryCollection):
                parts = []
                for i in range(clipped.GetGeometryCount()):
                    g = clipped.GetGeometryRef(i)
                    if ogr.GT_Flatten(g.GetGeometryType()) == ogr.wkbLineString:
                        parts.append(g)
            else:
                continue

            for part in parts:
                if ogr.GT_Flatten(part.GetGeometryType()) != ogr.wkbLineString:
                    continue
                length = part.Length()
                if length < 50.0:
                    continue
                elev_segments[round(elev, 2)].append(
                    (length, part.ExportToWkt())
                )

        # Para cada elevação, manter apenas o segmento MAIS LONGO
        kept = 0
        for elev_key, segments in sorted(elev_segments.items()):
            segments.sort(reverse=True, key=lambda x: x[0])
            best_length, best_wkt = segments[0]

            part = ogr.CreateGeometryFromWkt(best_wkt)
            pts = [
                (part.GetX(i), part.GetY(i))
                for i in range(part.GetPointCount())
            ]
            sm_pts = smooth_coords(pts)
            sm_geom = ogr.Geometry(ogr.wkbLineString)
            for x, y in sm_pts:
                sm_geom.AddPoint(float(x), float(y))

            cordoes_features.append({
                "geom": sm_geom,
                "buffer": sm_geom.Buffer(cord_width / 2.0),
                "zona": z,
                "zona_nome": ZONE_NAMES.get(z, f"Z{z}"),
                "cota": round(elev_key, 2),
                "iv_m": round(iv, 2),
                "eh_m": round(eh_veg, 1),
                "eh_veg": round(eh_veg, 1),
                "comprimento_m": round(sm_geom.Length(), 1),
                "largura_faixa_m": int(cord_width),
                "especie": "",   # preenchido pelo algorithm.py
                "fator_P": 0.25,
            })
            kept += 1

        if feedback:
            feedback.pushInfo(
                f"    Zona {z}: {len(elev_segments)} elevações com segmentos "
                f">50 m → {kept} cordões (maior por cota)"
            )

    # Liberar MDT mascarado
    bnd_ds = None

    if feedback:
        feedback.pushInfo(f"[Cordões] Total: {len(cordoes_features)} cordões gerados")

    return cordoes_features, zone_params
