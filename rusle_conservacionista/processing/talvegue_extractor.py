import numpy as np
from osgeo import ogr
from .flow_d8 import NEIGHBORS
from .contour_generator import smooth_coords


def extract_talvegues(fdir, acc_ha, slope_pct, mask, mdt_info, boundary_geom,
                      min_threshold_ha=1.5, widths=(30.0, 20.0, 10.0), feedback=None):
    """Extrai linhas de talvegue do D8 sobre MDT completo, dividindo nos confluências,
    recorta ao talhão, filtra segmentos curtos e suaviza.

    Abordagem:
    1. Identifica rede de drenagem (acc >= limiar) no MDT completo
    2. Detecta confluências (pixels com >= 2 tributários entrando)
    3. Detecta cabeceiras (pixels de drenagem sem upstream)
    4. Traça segmentos de cabeceira até confluência, e de confluência até próxima confluência
    5. Cada segmento entre nós é um talvegue independente
    6. Recorta ao boundary e descarta segmentos < 15m
    """
    if boundary_geom is None:
        if feedback:
            feedback.reportError("boundary_geom é None — impossível extrair talvegues!")
        return []

    # Validar boundary geometry
    if not boundary_geom.IsValid():
        if feedback:
            feedback.pushWarning("[Talvegues] boundary_geom inválido — tentando Buffer(0) para corrigir")
        boundary_geom = boundary_geom.Buffer(0)

    rows, cols = acc_ha.shape
    gt = mdt_info["geotransform"]

    # Extent do boundary para diagnóstico
    b_env = boundary_geom.GetEnvelope()  # (minX, maxX, minY, maxY)
    if feedback:
        feedback.pushInfo(f"[Talvegues] Boundary extent: X=[{b_env[0]:.0f}, {b_env[1]:.0f}], "
                          f"Y=[{b_env[2]:.0f}, {b_env[3]:.0f}]")
        feedback.pushInfo(f"[Talvegues] MDT extent: X=[{gt[0]:.0f}, {gt[0]+cols*gt[1]:.0f}], "
                          f"Y=[{gt[3]+rows*gt[5]:.0f}, {gt[3]:.0f}]")

    # Estatísticas de acumulação para diagnóstico
    valid_acc = acc_ha[~np.isnan(acc_ha)]
    if feedback and len(valid_acc) > 0:
        feedback.pushInfo(f"[Talvegues] Acumulação MDT: min={valid_acc.min():.2f} ha, "
                          f"max={valid_acc.max():.2f} ha, "
                          f"mediana={np.median(valid_acc):.2f} ha")

    # Verificar acumulação DENTRO da máscara do talhão
    acc_in_mask = acc_ha[mask & (~np.isnan(acc_ha))]
    if feedback and len(acc_in_mask) > 0:
        feedback.pushInfo(f"[Talvegues] Dentro do talhão: max acum.={acc_in_mask.max():.2f} ha, "
                          f"pixels >={min_threshold_ha} ha: {int(np.sum(acc_in_mask >= min_threshold_ha))}")

    # Rede de drenagem sobre o MDT COMPLETO (sem restrição à máscara).
    # O recorte ao talhão acontece DEPOIS, via Intersection(boundary_geom).
    stream = (acc_ha >= min_threshold_ha) & (~np.isnan(acc_ha))

    stream_count = int(np.sum(stream))
    if feedback:
        feedback.pushInfo(f"[Talvegues] Pixels de drenagem (total MDT): {stream_count}")

    if stream_count == 0:
        if feedback:
            feedback.pushWarning("[Talvegues] Sem pixels de drenagem acima do limiar!")
        return []

    # --- Detectar CONFLUÊNCIAS (pixels com >= 2 tributários entrando) ---
    incoming_count = np.zeros((rows, cols), dtype=np.int8)
    has_upstream_stream = np.zeros_like(stream, dtype=bool)

    for idx, (dr, dc, _) in enumerate(NEIGHBORS):
        r_src = slice(max(0, -dr), rows - max(0, dr))
        c_src = slice(max(0, -dc), cols - max(0, dc))
        r_dst = slice(max(0, dr), rows - max(0, -dr))
        c_dst = slice(max(0, dc), cols - max(0, -dc))
        flows_here = stream[r_src, c_src] & (fdir[r_src, c_src] == idx)
        has_upstream_stream[r_dst, c_dst] |= flows_here
        incoming_count[r_dst, c_dst] += flows_here.astype(np.int8)

    confluences = stream & (incoming_count >= 2)
    confluence_count = int(np.sum(confluences))

    # --- Detectar CABECEIRAS (sem upstream na rede de drenagem) ---
    headwaters = np.argwhere(stream & (~has_upstream_stream))

    if feedback:
        feedback.pushInfo(f"[Talvegues] Cabeceiras: {len(headwaters)}, "
                          f"Confluências: {confluence_count}")

    # --- Traçar segmentos entre nós (cabeceira→confluência e confluência→confluência) ---
    w_high, w_mod, w_low = widths
    mdt_arr = mdt_info["array"]
    min_segment_len = 15.0
    min_coords = 2  # Mínimo de 2 pontos por segmento

    def _trace_to_next_node(start_r, start_c):
        """Traça a partir de (start_r, start_c) seguindo fdir, parando na próxima confluência."""
        r, c = start_r, start_c
        coords = []
        max_acc_val = 0.0
        slopes_list = []
        local_visited = set()
        first_pixel = True

        while 0 <= r < rows and 0 <= c < cols and stream[r, c]:
            if (r, c) in local_visited:
                break

            # Parar se chegamos a uma confluência (que não seja o ponto de partida)
            if not first_pixel and confluences[r, c]:
                # Incluir o ponto de confluência no segmento e parar
                x = gt[0] + (c + 0.5) * gt[1]
                y = gt[3] + (r + 0.5) * gt[5]
                coords.append((x, y))
                if acc_ha[r, c] > max_acc_val:
                    max_acc_val = float(acc_ha[r, c])
                if not np.isnan(slope_pct[r, c]):
                    slopes_list.append(float(slope_pct[r, c]))
                break

            local_visited.add((r, c))
            x = gt[0] + (c + 0.5) * gt[1]
            y = gt[3] + (r + 0.5) * gt[5]
            coords.append((x, y))
            if acc_ha[r, c] > max_acc_val:
                max_acc_val = float(acc_ha[r, c])
            if not np.isnan(slope_pct[r, c]):
                slopes_list.append(float(slope_pct[r, c]))

            d = fdir[r, c]
            if d < 0:
                break
            dr, dc, _ = NEIGHBORS[d]
            r += dr
            c += dc
            first_pixel = False

        elev_start = float(mdt_arr[start_r, start_c]) \
            if not np.isnan(mdt_arr[start_r, start_c]) else 0.0

        return coords, max_acc_val, slopes_list, elev_start

    # Coletar pontos de partida: cabeceiras + confluências
    start_points = []
    for r0, c0 in headwaters:
        start_points.append((int(r0), int(c0), "headwater"))
    conf_positions = np.argwhere(confluences)
    for r0, c0 in conf_positions:
        start_points.append((int(r0), int(c0), "confluence"))

    if feedback:
        feedback.pushInfo(f"[Talvegues] Pontos de partida: {len(headwaters)} cabeceiras + "
                          f"{len(conf_positions)} confluências = {len(start_points)} total")

    talvegues = []
    raw_lines = 0
    after_clip = 0

    for start_r, start_c, start_type in start_points:
        coords, max_acc, slopes, elev_start = _trace_to_next_node(start_r, start_c)

        if len(coords) < min_coords:
            continue

        raw_geom = ogr.Geometry(ogr.wkbLineString)
        for x, y in coords:
            raw_geom.AddPoint(float(x), float(y))
        raw_lines += 1

        # Diagnóstico para as primeiras 5 linhas
        if feedback and raw_lines <= 5:
            env = raw_geom.GetEnvelope()
            feedback.pushInfo(
                f"  [Diag] Seg {raw_lines} ({start_type}): {len(coords)} pts, "
                f"comp={raw_geom.Length():.1f}m, acc={max_acc:.1f}ha"
            )

        # Recortar ao boundary do talhão
        try:
            clipped = raw_geom.Intersection(boundary_geom)
        except Exception as e:
            if feedback:
                feedback.pushWarning(f"[Talvegues] Intersection falhou: {e}")
            continue

        if clipped is None or clipped.IsEmpty() or clipped.Length() < min_segment_len:
            continue
        after_clip += 1

        # Flatten 3D/25D → comparar tipo base
        clipped_base = ogr.GT_Flatten(clipped.GetGeometryType())
        parts = [clipped] if clipped_base == ogr.wkbLineString else [
            clipped.GetGeometryRef(i) for i in range(clipped.GetGeometryCount())
        ]
        for part in parts:
            part_base = ogr.GT_Flatten(part.GetGeometryType())
            if part_base != ogr.wkbLineString or part.Length() < min_segment_len:
                continue
            pts = [(part.GetX(i), part.GetY(i)) for i in range(part.GetPointCount())]
            sm_pts = smooth_coords(pts)
            sm_geom = ogr.Geometry(ogr.wkbLineString)
            for x, y in sm_pts:
                sm_geom.AddPoint(float(x), float(y))

            # Classificação de risco pela acumulação máxima do segmento
            if max_acc > 10.0:
                risco, w = "Alto", w_high
            elif max_acc >= 5.0:
                risco, w = "Moderado", w_mod
            else:
                risco, w = "Baixo", w_low

            decliv_m = round(float(np.mean(slopes)) if slopes else 0.0, 1)
            comp_m = round(sm_geom.Length(), 1)
            cota_ini = round(elev_start, 1)

            # Recomendação baseada no risco
            if risco == "Alto":
                recomendacao = f"Cobertura permanente {int(w)}m + dissipador de energia na saída"
            elif risco == "Moderado":
                recomendacao = f"Cobertura permanente {int(w)}m"
            else:
                recomendacao = f"Faixa vegetada {int(w)}m"

            talvegues.append({
                "geom": sm_geom,
                "buffer": sm_geom.Buffer(w / 2.0),
                "risco": risco,
                "area_dren_ha": round(max_acc, 1),
                "decliv_media": decliv_m,
                "largura_m": w,
                "comprimento_m": comp_m,
                "cota_inicio_m": cota_ini,
                "recomendacao": recomendacao,
                "tipo": "Linha de Orientação — Talvegue",
                "uso": "Piloto automático — cobertura permanente no talvegue",
                "especie": "",   # preenchido pelo algorithm.py
            })

    if feedback:
        feedback.pushInfo(f"[Talvegues] Segmentos brutos: {raw_lines}, após clip (>={min_segment_len}m): "
                          f"{after_clip}, talvegues finais: {len(talvegues)}")
        # Resumo por risco
        by_risk = {}
        for t in talvegues:
            by_risk[t["risco"]] = by_risk.get(t["risco"], 0) + 1
        feedback.pushInfo(f"[Talvegues] Por risco: {by_risk}")

        if raw_lines > 0 and after_clip == 0:
            feedback.pushWarning(
                "[Talvegues] Todas as linhas foram descartadas após o recorte ao boundary.\n"
                "  Possíveis causas:\n"
                "  1) Os canais de drenagem passam fora dos limites do talhão\n"
                "  2) Os segmentos dentro do limite são muito curtos (<15m)\n"
                "  3) O boundary_geom não está no mesmo CRS que o MDT\n"
                "  Tente reduzir o limiar mínimo de fluxo."
            )

    return talvegues
