import os
import numpy as np
from osgeo import gdal, ogr, osr
from qgis.core import QgsCoordinateTransform, QgsCoordinateReferenceSystem, QgsProject, QgsVectorFileWriter

gdal.UseExceptions()


def _is_geographic_crs(ds):
    """Detecta se o raster está em coordenadas geográficas (graus).
    Verifica o SRS e, como fallback, a magnitude do pixel e das coordenadas."""
    srs = osr.SpatialReference(wkt=ds.GetProjection())
    if srs.IsGeographic():
        return True
    # SRS vazio ou indefinido — inferir pelos valores
    gt = ds.GetGeoTransform()
    px = abs(gt[1])
    cx = gt[0] + ds.RasterXSize * gt[1] / 2.0
    cy = gt[3] + ds.RasterYSize * gt[5] / 2.0
    if px < 0.01 and abs(cx) <= 180 and abs(cy) <= 90:
        return True
    return False


def _detect_utm_epsg(lon, lat):
    """Calcula o código EPSG UTM a partir de lon/lat."""
    zone = int((lon + 180) / 6) + 1
    if lat >= 0:
        epsg = 32600 + zone
    else:
        epsg = 32700 + zone
    return epsg, zone


def prepare_mdt(mdt_path, work_dir, feedback):
    """Verifica CRS e resolução; reprojeta para UTM se geográfico; reamostra para 5 m se < 2 m."""
    ds = gdal.Open(mdt_path)
    gt = ds.GetGeoTransform()
    px_size_raw = abs(gt[1])

    # --- Detectar CRS geográfico (graus) e reprojetar para UTM ---
    srs = osr.SpatialReference(wkt=ds.GetProjection())
    out_path = mdt_path
    pixel_size_original = px_size_raw

    if _is_geographic_crs(ds):
        # Coordenadas geográficas (graus) — reprojetar para UTM
        cx = gt[0] + ds.RasterXSize * gt[1] / 2.0
        cy = gt[3] + ds.RasterYSize * gt[5] / 2.0
        epsg, zone = _detect_utm_epsg(cx, cy)
        hemisphere = "S" if cy < 0 else "N"

        # Determinar srcSRS: usar o SRS do raster se definido, senão assumir SIRGAS 2000
        src_srs = None
        wkt = ds.GetProjection()
        if not wkt or len(wkt.strip()) == 0 or (not srs.IsGeographic() and not srs.IsProjected()):
            src_srs = "EPSG:4674"  # SIRGAS 2000
            feedback.pushInfo(
                f"MDT sem CRS definido (pixel={px_size_raw:.8f}, coords ~{cx:.2f},{cy:.2f}). "
                f"Assumindo SIRGAS 2000 (EPSG:4674)."
            )

        feedback.pushInfo(
            f"MDT em coordenadas geográficas (pixel={px_size_raw:.8f}°). "
            f"Reprojetando para UTM zona {zone}{hemisphere} (EPSG:{epsg})..."
        )
        reproj_path = os.path.join(work_dir, "mdt_utm.tif")
        warp_opts = dict(
            dstSRS=f"EPSG:{epsg}",
            resampleAlg=gdal.GRA_Bilinear,
            format="GTiff",
        )
        if src_srs:
            warp_opts["srcSRS"] = src_srs
        gdal.Warp(reproj_path, ds, **warp_opts)
        ds = gdal.Open(reproj_path)
        gt = ds.GetGeoTransform()
        px_size_raw = abs(gt[1])
        out_path = reproj_path
        pixel_size_original = px_size_raw  # resolução em metros após reprojeção
        feedback.pushInfo(
            f"MDT reprojetado: {ds.RasterXSize}x{ds.RasterYSize} px, "
            f"{px_size_raw:.2f} m/px, EPSG:{epsg}"
        )

    px_size = px_size_raw

    if px_size > 10.0:
        feedback.pushWarning(f"Resolução do MDT ({px_size:.2f} m) > 10 m. Qualidade pode ser insuficiente.")

    if px_size < 2.0:
        feedback.pushInfo(f"MDT de alta resolução ({px_size:.2f} m). Reamostrando para 5.0 m (bilinear)...")
        resamp_path = os.path.join(work_dir, "mdt_5m.tif")
        gdal.Warp(resamp_path, ds, xRes=5.0, yRes=5.0, resampleAlg=gdal.GRA_Bilinear, format="GTiff")
        pixel_size_original = px_size  # guardar resolução antes do resample
        ds = gdal.Open(resamp_path)
        gt = ds.GetGeoTransform()
        px_size = abs(gt[1])
        out_path = resamp_path

    band = ds.GetRasterBand(1)
    nodata = band.GetNoDataValue()
    arr = band.ReadAsArray().astype(np.float32)
    if nodata is not None:
        arr[arr == nodata] = np.nan
        # Also handle NaN nodata (nan != nan, so arr[arr == nan] won't work)
        if np.isnan(nodata):
            arr[np.isnan(arr)] = np.nan  # already NaN, but explicit

    feedback.pushInfo(f"MDT: {ds.RasterXSize}x{ds.RasterYSize} px, {px_size:.2f} m, "
                      f"nodata={nodata}, valid={int(np.sum(~np.isnan(arr)))} px")

    return {
        "path": out_path,
        "array": arr,
        "geotransform": gt,
        "projection": ds.GetProjection(),
        "pixel_size": px_size,
        "pixel_size_original": pixel_size_original,
        "cols": ds.RasterXSize,
        "rows": ds.RasterYSize,
        "nodata": nodata,
    }


def reproject_and_rasterize_boundary(boundary_layer, mdt_info, work_dir, feedback):
    """Reprojeta o limite do talhão para o CRS do MDT, filtra ao extent do MDT,
    gera máscara booleana e boundary_geom recortado (2D, validado)."""
    out_shp = os.path.join(work_dir, "limite_reproj.gpkg")

    qgis_crs = QgsCoordinateReferenceSystem()
    qgis_crs.createFromWkt(mdt_info["projection"])

    options = QgsVectorFileWriter.SaveVectorOptions()
    options.driverName = "GPKG"
    options.ct = QgsCoordinateTransform(boundary_layer.crs(), qgis_crs, QgsProject.instance())
    QgsVectorFileWriter.writeAsVectorFormatV3(boundary_layer, out_shp, QgsProject.instance().transformContext(), options)

    # --- Rasterizar máscara ---
    mem_drv = gdal.GetDriverByName("MEM")
    mask_ds = mem_drv.Create("", mdt_info["cols"], mdt_info["rows"], 1, gdal.GDT_Byte)
    mask_ds.SetGeoTransform(mdt_info["geotransform"])
    mask_ds.SetProjection(mdt_info["projection"])
    mask_ds.GetRasterBand(1).Fill(0)

    vec_ds = ogr.Open(out_shp)
    vec_lyr = vec_ds.GetLayer(0)
    gdal.RasterizeLayer(mask_ds, [1], vec_lyr, burn_values=[1])
    mask = mask_ds.GetRasterBand(1).ReadAsArray().astype(bool)
    mask_pixels = int(np.sum(mask))
    feedback.pushInfo(f"Máscara: {mask_pixels} pixels dentro do limite "
                      f"({mask_pixels * mdt_info['pixel_size']**2 / 10000:.1f} ha)")

    # --- Construir extent do MDT como geometria OGR para filtro espacial ---
    gt = mdt_info["geotransform"]
    x_min = gt[0]
    y_max = gt[3]
    x_max = x_min + mdt_info["cols"] * gt[1]
    y_min = y_max + mdt_info["rows"] * gt[5]  # gt[5] is negative

    extent_ring = ogr.Geometry(ogr.wkbLinearRing)
    extent_ring.AddPoint(x_min, y_min)
    extent_ring.AddPoint(x_max, y_min)
    extent_ring.AddPoint(x_max, y_max)
    extent_ring.AddPoint(x_min, y_max)
    extent_ring.AddPoint(x_min, y_min)
    extent_poly = ogr.Geometry(ogr.wkbPolygon)
    extent_poly.AddGeometry(extent_ring)

    feedback.pushInfo(f"Extent MDT: X [{x_min:.1f}, {x_max:.1f}], Y [{y_min:.1f}, {y_max:.1f}]")

    # --- Iterar features, extrair APENAS polígonos que intersectam o MDT extent ---
    vec_lyr.ResetReading()
    total_feats = vec_lyr.GetFeatureCount()
    feedback.pushInfo(f"Boundary layer: {total_feats} feature(s)")

    local_parts = []
    total_parts_checked = 0

    for feat in vec_lyr:
        geom = feat.GetGeometryRef()
        if geom is None:
            continue

        # Se for Multi*, extrair sub-geometrias individualmente
        if geom.GetGeometryType() in (ogr.wkbMultiPolygon, ogr.wkbMultiPolygon25D):
            for i in range(geom.GetGeometryCount()):
                sub = geom.GetGeometryRef(i)
                total_parts_checked += 1
                if sub.Intersects(extent_poly):
                    # Clonar, achatar para 2D
                    clone = sub.Clone()
                    clone.FlattenTo2D()
                    local_parts.append(clone)
        else:
            total_parts_checked += 1
            if geom.Intersects(extent_poly):
                clone = geom.Clone()
                clone.FlattenTo2D()
                local_parts.append(clone)

    feedback.pushInfo(f"Polígonos verificados: {total_parts_checked}, "
                      f"dentro do extent MDT: {len(local_parts)}")

    if len(local_parts) == 0:
        feedback.reportError("ERRO: Nenhum polígono do limite intercepta o extent do MDT!")
        # Fallback: usar geometria completa (pode não funcionar)
        vec_lyr.ResetReading()
        feat = vec_lyr.GetNextFeature()
        union_geom = feat.GetGeometryRef().Clone() if feat else None
        if union_geom:
            union_geom.FlattenTo2D()
        return out_shp, mask, union_geom

    # Construir MultiPolygon apenas com as partes locais
    union_geom = ogr.Geometry(ogr.wkbMultiPolygon)
    for part in local_parts:
        union_geom.AddGeometry(part)

    # UnionCascaded é mais eficiente e robusto que Union iterativo
    try:
        union_geom = union_geom.UnionCascaded()
    except Exception:
        # Fallback: union simples
        result = local_parts[0].Clone()
        for p in local_parts[1:]:
            result = result.Union(p)
        union_geom = result

    # Garantir 2D e válida
    union_geom.FlattenTo2D()
    if not union_geom.IsValid():
        feedback.pushWarning("boundary_geom inválida — aplicando MakeValid()...")
        union_geom = union_geom.MakeValid()

    feedback.pushInfo(f"boundary_geom final: {ogr.GeometryTypeToName(union_geom.GetGeometryType())}, "
                      f"envelope: {union_geom.GetEnvelope()}")

    return out_shp, mask, union_geom


def save_geotiff(path, array, mdt_info, dtype=gdal.GDT_Float32, nodata=-9999.0):
    drv = gdal.GetDriverByName("GTiff")
    ds = drv.Create(path, mdt_info["cols"], mdt_info["rows"], 1, dtype, options=["COMPRESS=LZW"])
    ds.SetGeoTransform(mdt_info["geotransform"])
    ds.SetProjection(mdt_info["projection"])
    band = ds.GetRasterBand(1)
    out = np.where(np.isnan(array), nodata, array)
    band.WriteArray(out)
    band.SetNoDataValue(nodata)
    ds = None
