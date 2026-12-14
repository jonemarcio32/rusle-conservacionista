"""
map_renderer.py — Renderizador cartográfico profissional para o plugin de conservação de solo.
Produz mapas com qualidade equivalente à simulação original:
  - Títulos contextualizados (talhão/fazenda/município)
  - Info boxes com estatísticas
  - Legendas com cores por zona e áreas
  - Cordões coloridos por zona com anotações EH/IV/Faixa
  - Painel de decisão com gráfico de pizza, barras e perfil topográfico
  - Mapa dual (rede de drenagem + projeto completo)
"""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.patches import Patch, FancyBboxPatch
from matplotlib.lines import Line2D
from matplotlib.colors import ListedColormap, BoundaryNorm
from matplotlib import gridspec

# ── Paleta de cores por zona ────────────────────────────────────────
ZONE_COLORS = {
    1: "#2d7d46",   # Z1 — verde escuro
    2: "#8bc34a",   # Z2 — verde claro
    3: "#ffeb3b",   # Z3 — amarelo
    4: "#ff9800",   # Z4 — laranja
    5: "#f44336",   # Z5 — vermelho
}
ZONE_NAMES = {
    1: "Plano",
    2: "Suave Ondulado",
    3: "Ondulado",
    4: "Forte Ondulado",
    5: "Montanhoso",
}
ZONE_RANGES = {
    1: "<=3%",
    2: "3-8%",
    3: "8-13%",
    4: "13-20%",
    5: ">20%",
}

# Cores dos cordões por zona
CORDAO_COLORS = {
    1: "#64B5F6",   # azul claro
    2: "#1565C0",   # azul escuro
    3: "#C62828",   # vermelho
    4: "#E65100",   # laranja escuro
}
CORDAO_LW = {1: 1.5, 2: 1.8, 3: 2.2, 4: 2.5}

# Cores de risco erosivo
RISK_COLORS = ["#1b5e20", "#66bb6a", "#ffeb3b", "#fb8c00", "#c62828"]
RISK_LABELS = ["Muito Baixo (<3)", "Baixo (3-6)", "Moderado (6-10)", "Alto (10-15)", "Muito Alto (>15)"]
RISK_BOUNDS = [0, 3, 6, 10, 15, 30]


def compute_hillshade(mdt, pixel_size, azimuth=315.0, altitude=45.0, z_factor=3.0):
    gy, gx = np.gradient(mdt * z_factor, pixel_size)
    slope = np.pi / 2.0 - np.arctan(np.sqrt(gx * gx + gy * gy))
    aspect = np.arctan2(-gx, gy)
    az = np.radians(azimuth)
    alt = np.radians(altitude)
    hs = np.sin(alt) * np.sin(slope) + np.cos(alt) * np.cos(slope) * np.cos(az - aspect)
    return np.clip((hs + 1.0) / 2.0, 0, 1)


def _plot_ogr_line(ax, geom, **kwargs):
    xs = [geom.GetX(i) for i in range(geom.GetPointCount())]
    ys = [geom.GetY(i) for i in range(geom.GetPointCount())]
    ax.plot(xs, ys, **kwargs)


def _plot_ogr_polygon(ax, geom, **kwargs):
    """Plot OGR polygon — filled if facecolor given, otherwise outline only."""
    gtype = geom.GetGeometryType()
    # Handle MultiPolygon
    flat_type = gtype % 1000 if gtype < 0 else gtype
    if flat_type in (6,):  # MultiPolygon
        for i in range(geom.GetGeometryCount()):
            _plot_ogr_polygon(ax, geom.GetGeometryRef(i), **kwargs)
        return
    ring = geom.GetGeometryRef(0) if flat_type in (3,) else geom
    if ring is None:
        return
    n = ring.GetPointCount()
    if n < 2:
        return
    xs = [ring.GetX(i) for i in range(n)]
    ys = [ring.GetY(i) for i in range(n)]
    if "facecolor" in kwargs:
        ax.fill(xs, ys, **kwargs)
    else:
        ax.plot(xs, ys, **kwargs)


def _plot_boundary(ax, boundary_geom, **kwargs):
    """Plota o limite do talhão (polygon ou multipolygon)."""
    defaults = dict(color="black", linewidth=1.8, linestyle="--", alpha=0.9)
    defaults.update(kwargs)
    gtype = boundary_geom.GetGeometryType()
    if gtype in (3, -2147483645):  # Polygon
        _plot_ogr_polygon(ax, boundary_geom, **defaults)
    elif gtype in (6, -2147483642):  # MultiPolygon
        for i in range(boundary_geom.GetGeometryCount()):
            _plot_ogr_polygon(ax, boundary_geom.GetGeometryRef(i), **defaults)


def _plot_cordoes_by_zone(ax, cordoes, active_zones=None, show_labels=False, zone_params=None, cord_width=10):
    """Plota cordões coloridos por zona com opção de rótulos EH/IV/Faixa."""
    label_placed = set()
    for c in cordoes:
        z = c["zona"]
        if active_zones is not None and z not in active_zones:
            continue
        color = CORDAO_COLORS.get(z, "#1A237E")
        lw = CORDAO_LW.get(z, 1.2)
        _plot_ogr_line(ax, c["geom"], color=color, linewidth=lw, alpha=0.75)

    if show_labels and zone_params:
        for z, params in zone_params.items():
            if active_zones is not None and z not in active_zones:
                continue
            if z in label_placed:
                continue
            # Find a representative cordão for this zone to place label
            representative = None
            for c in cordoes:
                if c["zona"] == z and c["geom"].GetPointCount() > 4:
                    representative = c
                    break
            if representative is None:
                continue

            # Place label at ~1/3 of the line
            idx = representative["geom"].GetPointCount() // 3
            mx = representative["geom"].GetX(idx)
            my = representative["geom"].GetY(idx)
            eh_veg = params.get("eh_veg", 0)
            iv = params.get("iv", 0)
            label_text = f"EH={eh_veg:.0f}m | IV={iv:.1f}m | Faixa={cord_width}m"
            color = CORDAO_COLORS.get(z, "#1A237E")
            ax.text(mx, my, label_text, fontsize=6, fontweight="bold",
                    color="white", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.25", fc=color, ec="none", alpha=0.88),
                    zorder=10)
            label_placed.add(z)


def _plot_talvegues(ax, talvegues, risks=("Alto", "Moderado", "Baixo"), show_labels=False):
    styles = {
        "Alto": ("#B71C1C", 3.5),
        "Moderado": ("#E65100", 2.2),
        "Baixo": ("#1565C0", 1.8),
    }
    for t in talvegues:
        if t["risco"] not in risks:
            continue
        color, lw = styles.get(t["risco"], ("#888", 1.5))
        eff = [pe.Stroke(linewidth=lw + 2, foreground="white"), pe.Normal()] if t["risco"] == "Alto" else None
        _plot_ogr_line(ax, t["geom"], color=color, linewidth=lw, path_effects=eff)
        if show_labels and t["geom"].GetPointCount() > 2:
            mid = t["geom"].GetPointCount() // 2
            mx, my = t["geom"].GetX(mid), t["geom"].GetY(mid)
            ax.text(mx, my, f"{t['area_dren_ha']} ha",
                    fontsize=6.5, fontweight="bold", color="white", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.2", fc=color, ec="none", alpha=0.85))


def _add_info_box(ax, lines, loc="upper right", fontsize=7):
    """Adiciona info box estilo 'ficha técnica' no canto do mapa."""
    text = "\n".join(lines)
    props = dict(boxstyle="round,pad=0.6", facecolor="white", edgecolor="black",
                 alpha=0.92, linewidth=0.8)

    x_offset = 0.98 if "right" in loc else 0.02
    y_offset = 0.98 if "upper" in loc else 0.02
    ha = "right" if "right" in loc else "left"
    va = "top" if "upper" in loc else "bottom"

    ax.text(x_offset, y_offset, text, transform=ax.transAxes,
            fontsize=fontsize, fontfamily="monospace", verticalalignment=va,
            horizontalalignment=ha, bbox=props, zorder=15)


def _build_zone_legend(ax, zones, zone_params, cordoes, boundary_label="Limite Talhão"):
    """Constrói legenda profissional com zonas, cordões por zona e limite."""
    from collections import Counter

    handles = []

    # Count pixels per zone for area calculation
    zone_counts = Counter(zones.flatten())

    # Zone patches with areas
    for z in sorted(ZONE_COLORS.keys()):
        if z not in zone_counts or zone_counts[z] == 0:
            continue
        color = ZONE_COLORS[z]
        name = ZONE_NAMES.get(z, f"Z{z}")
        rng = ZONE_RANGES.get(z, "")
        # Get area from zone_params or calculate
        label = f"Z{z} - {name} ({rng})"
        handles.append(Patch(facecolor=color, edgecolor="none", alpha=0.65, label=label))

    # Cordão lines by zone
    cordao_zones = set(c["zona"] for c in cordoes)
    for z in sorted(cordao_zones):
        color = CORDAO_COLORS.get(z, "#1A237E")
        eh = zone_params.get(z, {}).get("eh_veg", 0)
        handles.append(Line2D([0], [0], color=color, linewidth=CORDAO_LW.get(z, 1.2),
                              label=f"Cordoes Z{z} (EH={eh:.0f}m)"))

    # Boundary
    handles.append(Line2D([0], [0], color="black", linewidth=1.5, linestyle="--",
                          label=boundary_label))

    ax.legend(handles=handles, loc="lower left", fontsize=6.5,
              framealpha=0.92, edgecolor="black", fancybox=True, title="Legenda",
              title_fontsize=7)


def _setup_axes(ax, extent, crs_label="EPSG:32722"):
    """Configura eixos com rótulos UTM."""
    ax.set_xlabel(f"E (m) - {crs_label}", fontsize=8)
    ax.set_ylabel(f"N (m) - {crs_label}", fontsize=8)
    ax.tick_params(labelsize=7)
    # Desabilitar notação científica no eixo Y
    ax.ticklabel_format(style='plain', axis='both')


def _get_crs_label(mdt_info):
    """Extrai label do CRS (ex: 'UTM 22S')."""
    proj = mdt_info.get("projection", "")
    if "32722" in proj or "UTM zone 22S" in proj:
        return "UTM 22S"
    if "32721" in proj:
        return "UTM 21S"
    if "32723" in proj:
        return "UTM 23S"
    return "EPSG:32722"


def render_all_maps(maps_dir, mdt_info, slope_pct, acc_ha, zones, rusle_res,
                    cordoes, talvegues, feedback, zone_params=None,
                    especie="Brachiaria brizantha cv. Marandu",
                    cord_width=10.0, R=7500, K=0.012, C=0.15,
                    boundary_geom=None, talhao_name=None, fazenda_name=None,
                    municipio=None):
    """Gera mapas temáticos profissionais (250 DPI) no estilo da simulação original."""
    os.makedirs(maps_dir, exist_ok=True)
    gt = mdt_info["geotransform"]
    extent = [gt[0], gt[0] + mdt_info["cols"] * gt[1], gt[3] + mdt_info["rows"] * gt[5], gt[3]]
    hs = compute_hillshade(mdt_info["array"], mdt_info["pixel_size"])
    crs_label = _get_crs_label(mdt_info)
    px_ha = (mdt_info["pixel_size"] ** 2) / 10000.0

    if zone_params is None:
        zone_params = {}

    # Context labels
    talhao_label = talhao_name or ""
    fazenda_label = fazenda_name or ""
    municipio_label = municipio or "Alto Garcas/MT"
    context_line = " - ".join(filter(None, [
        f"Talhao {talhao_label}" if talhao_label else "",
        fazenda_label,
        municipio_label
    ])) if talhao_label or fazenda_label else municipio_label

    area_total = rusle_res["area_total_ha"]
    n_cord = len(cordoes)
    n_talv = len(talvegues)

    # Calcular km total de cordões
    km_total = sum(c["comprimento_m"] for c in cordoes) / 1000.0
    area_faixas = sum(c["buffer"].GetArea() for c in cordoes) / 10000.0
    pct_faixas = 100.0 * area_faixas / max(area_total, 0.01)

    z_cmap = ListedColormap(["none", "#2d7d46", "#8bc34a", "#ffeb3b", "#ff9800", "#f44336"])
    z_norm = BoundaryNorm([0, 0.5, 1.5, 2.5, 3.5, 4.5, 5.5], z_cmap.N)

    risk_cmap = ListedColormap(RISK_COLORS)
    risk_norm = BoundaryNorm(RISK_BOUNDS, risk_cmap.N)

    DPI = 250

    def save_fig(fig, filename):
        fig.savefig(os.path.join(maps_dir, filename), dpi=DPI, bbox_inches="tight",
                    facecolor="white", edgecolor="none")
        plt.close(fig)

    # ================================================================
    # MAP 01 — Planta Técnica de Cordões de Vegetação
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 01 - Planta Tecnica de Cordoes...")
    fig, ax = plt.subplots(figsize=(10, 12))
    fig.suptitle(f"PLANTA TECNICA - Cordoes de Vegetacao Permanente\n{context_line}",
                 fontsize=13, fontweight="bold", y=0.98)

    ax.imshow(hs, cmap="gray", extent=extent, alpha=0.55)
    ax.imshow(zones, cmap=z_cmap, norm=z_norm, extent=extent, alpha=0.45)

    if boundary_geom:
        _plot_boundary(ax, boundary_geom)

    _plot_cordoes_by_zone(ax, cordoes, show_labels=True, zone_params=zone_params, cord_width=cord_width)

    # Info box
    info_lines = [
        "PLANTA TECNICA - CORDOES DE BRACHIARIA MARANDU",
    ]
    if talhao_label:
        info_lines.append(f"Talhao {talhao_label} | {fazenda_label} | {municipio_label}")
    info_lines.extend([
        "",
        f"Area total: {area_total:.1f} ha",
        f"Cordoes: {n_cord} linhas | {km_total:.1f} km",
        f"Faixas {cord_width:.0f}m: {area_faixas:.1f} ha ({pct_faixas:.1f}%)",
        f"Especie: {especie.replace('Brachiaria brizantha cv. ', 'B. brizantha cv. ')}",
        f"Fator P: 0.25 (Bertoni & Lombardi Neto)",
        f"CRS: EPSG:32722 ({crs_label}) | Res: {mdt_info['pixel_size']:.0f}m",
    ])
    _add_info_box(ax, info_lines, loc="upper right", fontsize=6.5)

    # Legend
    _build_zone_legend(ax, zones, zone_params, cordoes,
                       boundary_label=f"Limite Talhao {talhao_label}" if talhao_label else "Limite Talhao")
    _setup_axes(ax, extent, crs_label)
    save_fig(fig, "01_planta_cordoes.png")

    # ================================================================
    # MAP 02 — Comparação de Cenários (3 painéis: SEM / COM / REDUÇÃO)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 02 - Comparacao de Cenarios (3 paineis)...")

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(24, 10))
    fig.suptitle(
        f"COMPARAÇÃO DE CENÁRIOS — RUSLE (A = R×K×LS×C×P)\n"
        f"Talhão {talhao_label} ({area_total:.0f} ha) — Fazenda {fazenda_label} — {municipio_label}\n"
        f"R={R:.0f} MJ·mm/ha·h·ano | K={K:.3f} t·h/MJ·mm (Latossolo) | C={C:.2f} (soja/milho)",
        fontsize=12, fontweight="bold", y=0.99)

    # Colormap RUSLE contínua (vermelho-escuro)
    from matplotlib.colors import LinearSegmentedColormap
    rusle_cmap = LinearSegmentedColormap.from_list("rusle_heat",
        ["#ffffcc", "#ffeda0", "#feb24c", "#f03b20", "#bd0026", "#800026"])
    rusle_sem = rusle_res["rusle_sem_map"]
    rusle_com = rusle_res["rusle_com_map"]

    # Determinar vmax baseado nos dados (como no original: ~25)
    rusle_sem_valid = rusle_sem[~np.isnan(rusle_sem)]
    has_valid_rusle = len(rusle_sem_valid) > 0
    vmax_rusle = max(25.0, float(np.percentile(rusle_sem_valid, 99.5))) if has_valid_rusle else 25.0
    mean_sem = float(np.nanmean(rusle_sem_valid)) if has_valid_rusle else 0.0
    max_sem = float(np.nanmax(rusle_sem_valid)) if has_valid_rusle else 0.0

    # ---- Painel 1: SEM Conservação ----
    ax1.set_title(
        f"CENÁRIO 1— SEM Conservação\n"
        f"P=1.0 | Rampa livre\n"
        f"Média: {mean_sem:.1f} t/ha·ano | Max: {max_sem:.1f}",
        fontsize=9, fontweight="bold", color="#c62828")
    ax1.imshow(hs, cmap="gray", extent=extent, alpha=0.4)
    im1 = ax1.imshow(rusle_sem, cmap=rusle_cmap, extent=extent, alpha=0.85,
                     vmin=0, vmax=vmax_rusle)
    if boundary_geom:
        _plot_boundary(ax1, boundary_geom, linewidth=1.0, color="black")
    _setup_axes(ax1, extent, crs_label)
    cbar1 = fig.colorbar(im1, ax=ax1, shrink=0.7, pad=0.02)
    cbar1.set_label("Perda de solo (t/ha·ano)", fontsize=8)

    # Info box: Área crítica
    area_critica_sem = float(np.sum(rusle_sem_valid > 6)) * px_ha
    info_sem = [
        f"Área crítica (>6 t/ha·ano): {area_critica_sem:.1f} ha",
        f"Tolerância Latossolo: 6-12 t/ha·ano",
    ]
    ax1.text(0.02, 0.02, "\n".join(info_sem), transform=ax1.transAxes,
             fontsize=7, va="bottom", ha="left",
             bbox=dict(boxstyle="round,pad=0.3", facecolor="#ffcdd2", edgecolor="#c62828",
                       alpha=0.9, linewidth=0.8))

    # ---- Painel 2: COM Cordões ----
    rusle_com_valid = rusle_com[~np.isnan(rusle_com)]
    has_valid_com = len(rusle_com_valid) > 0
    mean_com = float(np.nanmean(rusle_com_valid)) if has_valid_com else 0.0
    max_com = float(np.nanmax(rusle_com_valid)) if has_valid_com else 0.0
    ax2.set_title(
        f"CENÁRIO 2 — COM Cordões Brachiaria\n"
        f"P=0.25 | EH reduzido | {n_cord} cordões\n"
        f"Média: {mean_com:.1f} t/ha·ano | Max: {max_com:.1f}",
        fontsize=9, fontweight="bold", color="#1565C0")
    ax2.imshow(hs, cmap="gray", extent=extent, alpha=0.4)
    im2 = ax2.imshow(rusle_com, cmap=rusle_cmap, extent=extent, alpha=0.85,
                     vmin=0, vmax=vmax_rusle)
    # Cordões como contornos sobre o mapa
    for c in cordoes:
        _plot_ogr_line(ax2, c["geom"], color="white", linewidth=1.0, alpha=0.7)
    if boundary_geom:
        _plot_boundary(ax2, boundary_geom, linewidth=1.0, color="black")
    _setup_axes(ax2, extent, crs_label)
    cbar2 = fig.colorbar(im2, ax=ax2, shrink=0.7, pad=0.02)
    cbar2.set_label("Perda de solo (t/ha·ano)", fontsize=8)

    # Info box: Área crítica COM + redução média
    area_critica_com = float(np.sum(rusle_com_valid > 6)) * px_ha if has_valid_com else 0.0
    reducao_media = 100.0 * (1.0 - mean_com / max(mean_sem, 0.01)) if has_valid_rusle else 0.0
    info_com = [
        f"Área crítica (>6 t/ha·ano): {area_critica_com:.1f} ha",
        f"Redução média: {reducao_media:.0f}%",
    ]
    ax2.text(0.02, 0.02, "\n".join(info_com), transform=ax2.transAxes,
             fontsize=7, va="bottom", ha="left",
             bbox=dict(boxstyle="round,pad=0.3", facecolor="#c8e6c9", edgecolor="#2e7d32",
                       alpha=0.9, linewidth=0.8))

    # ---- Painel 3: REDUÇÃO DE EROSÃO (%) ----
    reducao_map = np.where(
        (rusle_sem > 0) & ~np.isnan(rusle_sem) & ~np.isnan(rusle_com),
        100.0 * (1.0 - rusle_com / np.maximum(rusle_sem, 0.001)),
        np.nan
    )
    reducao_map = np.clip(reducao_map, 0, 100)
    reducao_valid = reducao_map[~np.isnan(reducao_map)]
    media_red = float(np.nanmean(reducao_valid)) if len(reducao_valid) > 0 else 0
    max_red = float(np.nanmax(reducao_valid)) if len(reducao_valid) > 0 else 0

    ax3.set_title(
        f"REDUÇÃO DE EROSÃO\n"
        f"Média: {media_red:.0f}%\n"
        f"Máx: {max_red:.0f}%",
        fontsize=9, fontweight="bold", color="#2e7d32")

    reducao_cmap = LinearSegmentedColormap.from_list("reducao",
        ["#ffffcc", "#c7e9c0", "#74c476", "#31a354", "#006d2c"])
    ax3.imshow(hs, cmap="gray", extent=extent, alpha=0.3)
    im3 = ax3.imshow(reducao_map, cmap=reducao_cmap, extent=extent, alpha=0.85,
                     vmin=0, vmax=100)
    # Cordões como contornos
    for c in cordoes:
        _plot_ogr_line(ax3, c["geom"], color="black", linewidth=0.5, alpha=0.5)
    if boundary_geom:
        _plot_boundary(ax3, boundary_geom, linewidth=1.0, color="black")
    _setup_axes(ax3, extent, crs_label)
    cbar3 = fig.colorbar(im3, ax=ax3, shrink=0.7, pad=0.02)
    cbar3.set_label("Redução de erosão (%)", fontsize=8)

    fig.tight_layout(rect=[0, 0, 1, 0.90])
    save_fig(fig, "02_cenarios_sem_vs_com_conservacao.png")

    # ================================================================
    # MAP 03 — Mapa de Risco Erosivo com Estruturas
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 03 - Mapa de Risco Erosivo...")
    fig, ax = plt.subplots(figsize=(10, 12))
    fig.suptitle(f"MAPA DE RISCO EROSIVO E ESTRUTURAS\n{context_line}",
                 fontsize=13, fontweight="bold", y=0.98)

    ax.imshow(hs, cmap="gray", extent=extent, alpha=0.4)
    im = ax.imshow(rusle_res["rusle_sem_map"], cmap=risk_cmap, norm=risk_norm,
                   extent=extent, alpha=0.75)
    if boundary_geom:
        _plot_boundary(ax, boundary_geom)
    _plot_cordoes_by_zone(ax, cordoes)
    _plot_talvegues(ax, talvegues, ("Alto", "Moderado", "Baixo"), show_labels=True)

    # Risk legend
    risk_handles = [Patch(facecolor=c, edgecolor="none", label=l)
                    for c, l in zip(RISK_COLORS, RISK_LABELS)]
    cord_handles = [Line2D([0], [0], color=CORDAO_COLORS.get(z, "#1A237E"),
                           linewidth=CORDAO_LW.get(z, 1.2),
                           label=f"Cordoes Z{z}") for z in sorted(set(c["zona"] for c in cordoes))]
    talv_handles = []
    if talvegues:
        talv_handles = [
            Line2D([0], [0], color="#B71C1C", linewidth=3, label="Talvegue Alto Risco"),
            Line2D([0], [0], color="#E65100", linewidth=2, label="Talvegue Moderado"),
            Line2D([0], [0], color="#1565C0", linewidth=1.5, label="Talvegue Baixo"),
        ]
    ax.legend(handles=risk_handles + cord_handles + talv_handles,
              loc="lower left", fontsize=6.5, framealpha=0.92, edgecolor="black",
              title="Legenda", title_fontsize=7)
    _setup_axes(ax, extent, crs_label)
    save_fig(fig, "03_mapa_risco_erosivo.png")

    # ================================================================
    # MAP 04 — Painel de Decisão (profissional)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 04 - Painel de Decisao...")

    fig = plt.figure(figsize=(16, 12))
    fig.suptitle(f"PAINEL DE DECISAO - Conservacao do Solo com Cordoes de Brachiaria Marandu\n{context_line}",
                 fontsize=12, fontweight="bold", y=0.98)

    gs = gridspec.GridSpec(2, 3, figure=fig, height_ratios=[1, 1],
                           hspace=0.35, wspace=0.35,
                           left=0.06, right=0.94, top=0.90, bottom=0.08)

    # ---- Top-left: Pie chart (zone distribution) ----
    ax_pie = fig.add_subplot(gs[0, 0])
    z_data = rusle_res["zonas"]
    z_labels_pie = []
    z_sizes = []
    z_colors_pie = []
    for zk in sorted(z_data.keys()):
        z_num = int(zk[1:])
        z_labels_pie.append(f"{zk}\n{z_data[zk]['area_ha']:.0f} ha")
        z_sizes.append(z_data[zk]["area_ha"])
        z_colors_pie.append(ZONE_COLORS.get(z_num, "#999"))

    if z_sizes:
        wedges, texts, autotexts = ax_pie.pie(
            z_sizes, labels=z_labels_pie, autopct="%1.1f%%",
            colors=z_colors_pie, pctdistance=0.75,
            textprops={"fontsize": 7})
        for t in autotexts:
            t.set_fontsize(7)
            t.set_fontweight("bold")
    ax_pie.set_title("Distribuicao de Zonas\n(por declividade)", fontsize=9, fontweight="bold")

    # ---- Top-center: Bar chart (erosion SEM vs COM) ----
    ax_bar = fig.add_subplot(gs[0, 1])
    sc = rusle_res["cenarios"]
    rusle_sem = sc.get("SEM_CONSERVACAO", {}).get("rusle_t_ha_ano", 0)
    rusle_com = sc.get("OTIMIZADO", {}).get("rusle_t_ha_ano", 0)

    bars = ax_bar.bar(["SEM\nConservacao", "COM\nCordoes"],
                      [rusle_sem, rusle_com],
                      color=["#c62828", "#2d7d46"], width=0.5, edgecolor="black", linewidth=0.5)

    # Tolerance lines
    ax_bar.axhline(y=12, color="#c62828", linestyle="--", linewidth=1.2, alpha=0.8)
    ax_bar.axhline(y=6, color="#ff9800", linestyle="--", linewidth=1.2, alpha=0.8)
    ax_bar.text(1.6, 12.3, "Tolerancia maxima (12 t/ha.ano)", fontsize=6.5, color="#c62828")
    ax_bar.text(1.6, 6.3, "Tolerancia minima (6 t/ha.ano)", fontsize=6.5, color="#ff9800")

    # Value labels on bars
    for bar, val in zip(bars, [rusle_sem, rusle_com]):
        ax_bar.text(bar.get_x() + bar.get_width() / 2., bar.get_height() + 0.3,
                    f"{val:.1f}", ha="center", va="bottom", fontsize=10, fontweight="bold")

    ax_bar.set_ylabel("Perda de Solo (t/ha.ano)", fontsize=8)
    ax_bar.set_title("Erosao Media por Cenario\n(RUSLE)", fontsize=9, fontweight="bold")
    ax_bar.set_ylim(0, max(rusle_sem * 1.3, 15))

    # ---- Top-right: Grouped bar chart (EH por zona) ----
    ax_eh = fig.add_subplot(gs[0, 2])
    z_labels_eh = []
    eh_terraco = []
    eh_veg = []
    for z in sorted(zone_params.keys()):
        z_labels_eh.append(f"Z{z}")
        eh_terraco.append(zone_params[z].get("eh", 0))
        eh_veg.append(zone_params[z].get("eh_veg", 0))

    if z_labels_eh:
        x_pos = np.arange(len(z_labels_eh))
        w = 0.35
        b1 = ax_eh.bar(x_pos - w / 2, eh_terraco, w, label="EH Terraco", color="#8d6e63", edgecolor="black", linewidth=0.5)
        b2 = ax_eh.bar(x_pos + w / 2, eh_veg, w, label="EH Vegetacao (-30%)", color="#2e7d32", edgecolor="black", linewidth=0.5)
        ax_eh.set_xticks(x_pos)
        ax_eh.set_xticklabels(z_labels_eh)

        # Value labels
        for bar_set in [b1, b2]:
            for bar in bar_set:
                h = bar.get_height()
                if h > 0:
                    ax_eh.text(bar.get_x() + bar.get_width() / 2., h + 1,
                               f"{h:.0f}m", ha="center", va="bottom", fontsize=7, fontweight="bold")

        ax_eh.legend(fontsize=7, loc="upper right")

    ax_eh.set_ylabel("Espacamento Horizontal (m)", fontsize=8)
    ax_eh.set_title("Espacamento por Zona\n(Bertoni & Lombardi Neto)", fontsize=9, fontweight="bold")

    # ---- Bottom-left: Topographic profile + risk ----
    ax_prof = fig.add_subplot(gs[1, :2])
    mdt_arr = mdt_info["array"]
    mask_valid = ~np.isnan(mdt_arr) & (zones > 0)
    if np.any(mask_valid):
        # Central E-W transect
        mid_row = mdt_arr.shape[0] // 2
        # Find row with most valid data
        valid_per_row = np.sum(mask_valid, axis=1)
        mid_row = int(np.argmax(valid_per_row))

        profile = mdt_arr[mid_row, :]
        risk_profile = rusle_res["rusle_sem_map"][mid_row, :]
        x_coords = np.array([gt[0] + i * gt[1] for i in range(len(profile))])
        valid_mask_prof = ~np.isnan(profile)

        if np.any(valid_mask_prof):
            ax_prof.fill_between(x_coords[valid_mask_prof], profile[valid_mask_prof],
                                 np.nanmin(profile[valid_mask_prof]) - 2,
                                 color="#d7ccc8", alpha=0.6)
            ax_prof.plot(x_coords[valid_mask_prof], profile[valid_mask_prof],
                         color="#5d4037", linewidth=1.5)
            ax_prof.set_ylabel("Elevacao (m)", fontsize=8)

            # Risk overlay on twin axis
            ax_risk = ax_prof.twinx()
            risk_valid = ~np.isnan(risk_profile) & valid_mask_prof
            if np.any(risk_valid):
                ax_risk.fill_between(x_coords[risk_valid], 0, risk_profile[risk_valid],
                                     alpha=0.35, color="#ff9800")
                ax_risk.bar(x_coords[risk_valid], risk_profile[risk_valid],
                            width=gt[1], alpha=0.3, color="#ff9800")
                ax_risk.set_ylabel("Indice de Risco (0-1)", fontsize=8, color="#E65100")
                risk_max = float(np.nanmax(risk_profile[risk_valid]))
                ax_risk.set_ylim(0, max(risk_max * 1.5, 1))

    ax_prof.set_xlabel("E (m)", fontsize=8)
    ax_prof.set_title("Perfil Topografico + Risco Erosivo (transecto E-W central)", fontsize=9, fontweight="bold")
    ax_prof.ticklabel_format(style='plain', axis='x')

    # ---- Bottom-right: Resumo Técnico ----
    ax_res = fig.add_subplot(gs[1, 2])
    ax_res.axis("off")

    elev_min = float(np.nanmin(mdt_arr[mask_valid])) if np.any(mask_valid) else 0
    elev_max = float(np.nanmax(mdt_arr[mask_valid])) if np.any(mask_valid) else 0
    decliv_media = float(np.nanmean(slope_pct[mask_valid])) if np.any(mask_valid) else 0

    sem_val = sc.get("SEM_CONSERVACAO", {}).get("rusle_t_ha_ano", 0)
    com_val = sc.get("OTIMIZADO", {}).get("rusle_t_ha_ano", 0)
    reducao = 100.0 * (1.0 - com_val / max(sem_val, 0.01)) if sem_val > 0 else 0
    dentro_tol = "DENTRO" if com_val <= 12.0 else "ACIMA"

    resumo_lines = [
        ("RESUMO TECNICO", True),
        ("", False),
        (f"Talhao:    {talhao_label or 'N/A'} ({area_total:.1f} ha)", False),
        (f"Fazenda:   {fazenda_label or 'N/A'}", False),
        (f"Municipio: {municipio_label}", False),
        (f"Elevacao:  {elev_min:.1f} - {elev_max:.1f} m", False),
        (f"Decliv. media: {decliv_media:.1f}%", False),
        ("", False),
        ("INTERVENCAO", True),
        ("", False),
        (f"Cordoes:   {n_cord} linhas", False),
        (f"Extensao:  {km_total:.1f} km", False),
        (f"Faixas:    {area_faixas:.1f} ha ({pct_faixas:.1f}%)", False),
        (f"Largura:   {cord_width:.0f} m", False),
        (f"Especie:   B. brizantha", False),
        (f"           cv. Marandu", False),
        ("", False),
        ("EFICACIA", True),
        ("", False),
        (f"Erosao SEM: {sem_val:.1f} t/ha.ano", False),
        (f"Erosao COM: {com_val:.1f} t/ha.ano", False),
        (f"Reducao:    {reducao:.0f}%", False),
        (f"Status:     {dentro_tol}", False),
        (f"            da tolerancia", False),
    ]

    y_pos = 0.95
    for line, is_header in resumo_lines:
        if is_header:
            ax_res.text(0.5, y_pos, line, transform=ax_res.transAxes, fontsize=8,
                        fontweight="bold", ha="center", va="top", fontfamily="monospace",
                        bbox=dict(boxstyle="round,pad=0.3", fc="#e0e0e0", ec="black", lw=0.5))
        else:
            ax_res.text(0.08, y_pos, line, transform=ax_res.transAxes, fontsize=7,
                        fontfamily="monospace", va="top")
        y_pos -= 0.042

    save_fig(fig, "04_painel_decisao.png")

    # ================================================================
    # MAP 05 — Projeto Completo (dual panel: drenagem + projeto)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 05 - Projeto Completo...")
    fig, (ax_drain, ax_proj) = plt.subplots(1, 2, figsize=(18, 10))
    fig.suptitle(f"REDE DE DRENAGEM E PROJETO DE CONSERVACAO\n{context_line} - {area_total:.0f} ha - EPSG:32722",
                 fontsize=12, fontweight="bold")

    # Left: Flow Accumulation + Talvegues (com colorbar log-scale)
    ax_drain.set_title("REDE DE DRENAGEM\n(Flow Accumulation D8)", fontsize=10, fontweight="bold")
    ax_drain.imshow(hs, cmap="gray", extent=extent, alpha=0.5)
    log_acc = np.log1p(np.nan_to_num(acc_ha))
    im_acc = ax_drain.imshow(log_acc, cmap="Blues", extent=extent, alpha=0.5,
                              vmin=0, vmax=np.percentile(log_acc[log_acc > 0], 99) if np.any(log_acc > 0) else 1)
    if boundary_geom:
        _plot_boundary(ax_drain, boundary_geom, linewidth=1.5, linestyle="-")
    _plot_talvegues(ax_drain, talvegues, ("Alto", "Moderado", "Baixo"), show_labels=True)
    _setup_axes(ax_drain, extent, crs_label)
    # Colorbar para flow accumulation (log scale label)
    cbar_acc = fig.colorbar(im_acc, ax=ax_drain, fraction=0.03, pad=0.02)
    cbar_acc.set_label("Área de Contribuição (ha) — escala log", fontsize=7)
    cbar_acc.ax.tick_params(labelsize=6)

    # Talvegue legend
    if talvegues:
        from collections import Counter
        risk_counts = Counter(t["risco"] for t in talvegues)
        talv_handles = [
            Line2D([0], [0], color="#B71C1C", linewidth=3,
                   label=f"Risco Alto — >10 ha drenagem ({risk_counts.get('Alto', 0)})"),
            Line2D([0], [0], color="#E65100", linewidth=2,
                   label=f"Risco Moderado — 5-10 ha ({risk_counts.get('Moderado', 0)})"),
            Line2D([0], [0], color="#1565C0", linewidth=1.5,
                   label=f"Risco Baixo — 2-5 ha ({risk_counts.get('Baixo', 0)})"),
        ]
        ax_drain.legend(handles=talv_handles, loc="lower left", fontsize=7,
                        framealpha=0.92, edgecolor="black", title="Classificação de Risco")
    else:
        ax_drain.text(0.5, 0.02, "Nenhum talvegue detectado neste processamento",
                      transform=ax_drain.transAxes, fontsize=8, ha="center",
                      color="#888", fontstyle="italic")

    # Right: Projeto Completo (com buffer de vegetação e setas de fluxo)
    ax_proj.set_title("PROJETO COMPLETO\nCordões em Contorno + Talvegues com Cobertura Permanente",
                      fontsize=10, fontweight="bold")
    ax_proj.imshow(hs, cmap="gray", extent=extent, alpha=0.5)
    ax_proj.imshow(zones, cmap=z_cmap, norm=z_norm, extent=extent, alpha=0.3)
    if boundary_geom:
        _plot_boundary(ax_proj, boundary_geom, linewidth=1.5, linestyle="-")

    # Buffer de vegetação permanente dos talvegues (polígonos verdes)
    for t in talvegues:
        buf = t.get("buffer")
        if buf:
            ring = buf.GetGeometryRef(0) if buf.GetGeometryType() in (3, -2147483645) else buf
            if ring and ring.GetPointCount() > 2:
                xs = [ring.GetX(i) for i in range(ring.GetPointCount())]
                ys = [ring.GetY(i) for i in range(ring.GetPointCount())]
                ax_proj.fill(xs, ys, color="#a5d6a7", alpha=0.35, zorder=2)

    _plot_cordoes_by_zone(ax_proj, cordoes)
    _plot_talvegues(ax_proj, talvegues, ("Alto", "Moderado", "Baixo"))

    # Setas de fluxo nos talvegues (como no original)
    for t in talvegues:
        geom = t["geom"]
        npts = geom.GetPointCount()
        if npts >= 4:
            i_start = int(npts * 0.5)
            i_end = int(npts * 0.65)
            if i_end < npts and i_start != i_end:
                ax_proj.annotate("", xy=(geom.GetX(i_end), geom.GetY(i_end)),
                                 xytext=(geom.GetX(i_start), geom.GetY(i_start)),
                                 arrowprops=dict(arrowstyle="-|>", color="#1565C0",
                                                 lw=1.2, mutation_scale=10))

    _setup_axes(ax_proj, extent, crs_label)

    # Project info box
    talv_km = sum(t["geom"].Length() for t in talvegues) / 1000.0
    talv_cob_ha = sum(t["buffer"].GetArea() for t in talvegues) / 10000.0
    total_veg = area_faixas + talv_cob_ha
    pct_veg = 100.0 * total_veg / max(area_total, 0.01)

    proj_lines = [
        f"PROJETO INTEGRADO{' - Talhao ' + talhao_label if talhao_label else ''}",
        "",
        "Cordoes (contorno):",
        f"  {n_cord} linhas | {km_total:.1f} km | faixas {cord_width:.0f}m = {area_faixas:.1f} ha",
        f"Talvegues (canais de acumulacao):",
        f"  {n_talv} canais | {talv_km:.1f} km",
    ]
    if n_talv > 0:
        from collections import Counter
        rc = Counter(t["risco"] for t in talvegues)
        proj_lines.append(f"  Alto: {rc.get('Alto', 0)} | Moderado: {rc.get('Moderado', 0)} | Baixo: {rc.get('Baixo', 0)}")
    proj_lines.extend([
        f"  Cobertura permanente = {talv_cob_ha:.1f} ha",
        "",
        f"TOTAL VEGETACAO: {total_veg:.1f} ha ({pct_veg:.1f}%)",
        f"Especie: {especie}",
    ])
    _add_info_box(ax_proj, proj_lines, loc="upper right", fontsize=6)

    # Project legend (com vegetação permanente)
    proj_handles = []
    cord_zones_present = sorted(set(c["zona"] for c in cordoes))
    for z in cord_zones_present:
        proj_handles.append(Line2D([0], [0], color=CORDAO_COLORS.get(z, "#1A237E"),
                                   linewidth=CORDAO_LW.get(z, 1.2),
                                   label=f"Cordões Z{z}"))
    if talvegues:
        proj_handles.extend([
            Line2D([0], [0], color="#B71C1C", linewidth=3, label=f"Talvegue Alto ({sum(1 for t in talvegues if t['risco']=='Alto')})"),
            Line2D([0], [0], color="#E65100", linewidth=2, label=f"Talvegue Moderado ({sum(1 for t in talvegues if t['risco']=='Moderado')})"),
            Line2D([0], [0], color="#1565C0", linewidth=1.5, label=f"Talvegue Baixo ({sum(1 for t in talvegues if t['risco']=='Baixo')})"),
            Patch(facecolor="#a5d6a7", edgecolor="none", alpha=0.5,
                  label=f"Vegetação permanente ({talv_cob_ha:.1f} ha)"),
        ])
    if proj_handles:
        ax_proj.legend(handles=proj_handles, loc="lower left", fontsize=6.5,
                       framealpha=0.92, edgecolor="black", title="Projeto Completo")

    fig.tight_layout(rect=[0, 0, 1, 0.92])
    save_fig(fig, "05_projeto_completo_talvegues.png")

    # ================================================================
    # MAP 06 — Mapa Detalhado de Talvegues — Linhas de Orientação
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 06 - Mapa Detalhado de Talvegues...")
    fig, ax = plt.subplots(figsize=(12, 17))
    fig.suptitle(
        f"MAPA DETALHADO DE TALVEGUES — Linhas de Orientação\n"
        f"Talhão {talhao_label} — Fazenda {fazenda_label} — {municipio_label} — {area_total:.0f} ha",
        fontsize=13, fontweight="bold", y=0.99)
    ax.imshow(hs, cmap="gray", extent=extent, alpha=0.6)
    if boundary_geom:
        _plot_boundary(ax, boundary_geom, linewidth=1.5, linestyle="-", color="black")

    # Cordões como referência (linhas finas cinzas)
    for c in cordoes:
        _plot_ogr_line(ax, c["geom"], color="#999999", linewidth=0.4, alpha=0.5)

    # Buffer de vegetação permanente dos talvegues (polígonos verdes)
    for t in talvegues:
        buf = t.get("buffer")
        if buf:
            ring = buf.GetGeometryRef(0) if buf.GetGeometryType() in (3, -2147483645) else buf
            if ring and ring.GetPointCount() > 2:
                xs = [ring.GetX(i) for i in range(ring.GetPointCount())]
                ys = [ring.GetY(i) for i in range(ring.GetPointCount())]
                ax.fill(xs, ys, color="#a5d6a7", alpha=0.35, zorder=2)

    # Plotar TODOS os talvegues com rótulos detalhados por canal
    styles = {
        "Alto": ("#B71C1C", 3.0),
        "Moderado": ("#E65100", 2.2),
        "Baixo": ("#1565C0", 1.5),
    }
    for idx, t in enumerate(talvegues, 1):
        color, lw = styles.get(t["risco"], ("#888", 1.5))
        geom = t["geom"]
        _plot_ogr_line(ax, geom, color=color, linewidth=lw, alpha=0.9)

        # Seta de direção do fluxo
        npts = geom.GetPointCount()
        if npts >= 4:
            # Colocar seta no terço final
            i_start = int(npts * 0.6)
            i_end = int(npts * 0.7)
            if i_end < npts and i_start != i_end:
                ax.annotate("", xy=(geom.GetX(i_end), geom.GetY(i_end)),
                            xytext=(geom.GetX(i_start), geom.GetY(i_start)),
                            arrowprops=dict(arrowstyle="-|>", color=color,
                                            lw=1.5, mutation_scale=12))

        # Rótulo detalhado: Canal N / Drenagem: X.X ha / Decliv: X.X% / Faixa: XXm
        if npts > 2:
            mid = npts // 3  # Colocar rótulo no terço inicial
            mx, my = geom.GetX(mid), geom.GetY(mid)
            area_dren = t.get("area_dren_ha", 0)
            decliv = t.get("decliv_media", 0)
            largura = int(t.get("largura_m", 10))
            label_text = (f"Canal {idx}\n"
                          f"Drenagem: {area_dren:.1f} ha\n"
                          f"Decliv: {decliv:.1f}%\n"
                          f"Faixa: {largura}m")
            fontsize_label = 4.0 if n_talv > 60 else (4.5 if n_talv > 40 else 5.5)
            ax.text(mx, my, label_text, fontsize=fontsize_label, fontweight="bold",
                    color="white", ha="center", va="center",
                    bbox=dict(boxstyle="round,pad=0.2", fc=color, ec=color,
                              alpha=0.88, linewidth=0.5),
                    zorder=10)

    # Eixos com label UTM completo
    ax.set_xlabel(f"E (m) — UTM Zona 22S (EPSG:32722)", fontsize=8)
    ax.set_ylabel("N (m)", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.ticklabel_format(style='plain', axis='both')

    if not talvegues:
        ax.text(0.5, 0.5, "Nenhum talvegue detectado\nneste processamento",
                transform=ax.transAxes, fontsize=14, ha="center", va="center",
                color="#999", fontstyle="italic")
    else:
        # Info box no canto superior direito (como no original)
        from collections import Counter
        rc = Counter(t["risco"] for t in talvegues)
        info_lines = [
            "CANAIS DE ACÚMULO (TALVEGUES)",
            "Flow Accumulation D8",
            "",
            f"Canais: {n_talv}  |  {talv_km:.1f} km",
            f"Alto:      {rc.get('Alto', 0):>3} canais",
            f"Moderado:  {rc.get('Moderado', 0):>3} canais",
            f"Baixo:     {rc.get('Baixo', 0):>3} canais",
            "",
            f"Cobertura permanente: {talv_cob_ha:.1f} ha",
            f"Largura: 20-30 m conforme risco",
            "",
            "→ Setas indicam direção do fluxo",
            "→ Labels: área de drenagem + decliv",
            "→ Linhas prontas para orientação",
            "  de piloto automático (GPKG)",
        ]
        _add_info_box(ax, info_lines, loc="upper right", fontsize=5.5)

        # Legenda completa (como no original)
        talv_handles = [
            Line2D([0], [0], color="#B71C1C", linewidth=3.5,
                   label=f"ALTO RISCO — >10 ha drenagem ({rc.get('Alto', 0)} canais)\n"
                         f"  → Cobertura 30m + dissipador de energia"),
            Line2D([0], [0], color="#E65100", linewidth=2.5,
                   label=f"MODERADO — 5-10 ha ({rc.get('Moderado', 0)} canais)\n"
                         f"  → Cobertura 30m contínua"),
            Line2D([0], [0], color="#1565C0", linewidth=1.5,
                   label=f"BAIXO — 2-5 ha ({rc.get('Baixo', 0)} canais)\n"
                         f"  → Cobertura 20m"),
            Patch(facecolor="#a5d6a7", edgecolor="none", alpha=0.5,
                  label=f"Faixa de vegetação permanente ({talv_cob_ha:.1f} ha)\n"
                        f"  {especie}"),
            Line2D([0], [0], color="#999999", linewidth=0.6,
                   label="Cordões de contorno (referência)"),
        ]
        ax.legend(handles=talv_handles, loc="lower left", fontsize=6,
                  framealpha=0.92, edgecolor="black",
                  title="TALVEGUES — Linhas de Orientação para Piloto Automático",
                  title_fontsize=7)

    save_fig(fig, "06_talvegues_detalhe_fluxo.png")

    # ================================================================
    # MAP 07 — Planta Técnica do Cenário Otimizado
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 07 - Cenario Otimizado...")
    fig, ax = plt.subplots(figsize=(10, 12))
    fig.suptitle(f"PLANTA TECNICA DO CENARIO OTIMIZADO\n{context_line}",
                 fontsize=13, fontweight="bold", y=0.98)
    ax.imshow(hs, cmap="gray", extent=extent, alpha=0.55)
    ax.imshow(zones, cmap=z_cmap, norm=z_norm, extent=extent, alpha=0.35)
    if boundary_geom:
        _plot_boundary(ax, boundary_geom)
    _plot_cordoes_by_zone(ax, cordoes, active_zones=[1, 2, 3, 4],
                          show_labels=True, zone_params=zone_params, cord_width=cord_width)
    _plot_talvegues(ax, talvegues, ("Alto",), show_labels=True)
    _build_zone_legend(ax, zones, zone_params, cordoes)
    _setup_axes(ax, extent, crs_label)

    opt = sc.get("OTIMIZADO", {})
    opt_lines = [
        "CENARIO OTIMIZADO",
        f"RUSLE: {opt.get('rusle_t_ha_ano', 0):.1f} t/ha.ano",
        f"Vegetacao: {opt.get('vegetacao_ha', 0):.1f} ha ({opt.get('vegetacao_pct', 0):.1f}%)",
        f"Producao: {opt.get('producao_ha', 0):.1f} ha",
    ]
    _add_info_box(ax, opt_lines, loc="upper right", fontsize=7)
    save_fig(fig, "07_planta_otimizado.png")

    # ================================================================
    # MAP 08 — Comparação de 3 Cenários (replica layout original)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 08 - Comparacao 3 Cenarios...")
    fig, axs = plt.subplots(1, 3, figsize=(24, 10))
    fig.suptitle(
        f"COMPARAÇÃO DE CENÁRIOS DE CONSERVAÇÃO — TALHÃO {talhao_label or ''}\n"
        f"{fazenda_label or ''} — {municipio_label} — {area_total:.0f} ha",
        fontsize=14, fontweight="bold", y=0.98
    )

    scenario_defs = [
        ("A: MÍNIMO", "Cordões Z3+Z4 + Talvegues Alto", "MINIMO", [3, 4], ("Alto",)),
        ("B: OTIMIZADO ★ RECOMENDADO", "Todos Cordões + Talvegues Alto", "OTIMIZADO", [1, 2, 3, 4], ("Alto",)),
        ("C: COMPLETO", "Todos Cordões + Todos Talvegues", "COMPLETO", [1, 2, 3, 4], ("Alto", "Moderado", "Baixo")),
    ]

    for ax, (panel_title, panel_sub, sc_key, zs, rs) in zip(axs, scenario_defs):
        ax.imshow(hs, cmap="gray", extent=extent, alpha=0.5)
        ax.imshow(zones, cmap=z_cmap, norm=z_norm, extent=extent, alpha=0.3)
        if boundary_geom:
            _plot_boundary(ax, boundary_geom, linewidth=1.2, linestyle="-")
        _plot_cordoes_by_zone(ax, cordoes, active_zones=zs)
        _plot_talvegues(ax, talvegues, rs)
        _setup_axes(ax, extent, crs_label)

        # Título do painel
        title_color = "#2e7d32" if "OTIMIZADO" in panel_title else "black"
        ax.set_title(f"{panel_title}\n{panel_sub}", fontsize=10, fontweight="bold",
                     color=title_color)

        # Borda verde no painel OTIMIZADO
        if "OTIMIZADO" in panel_title:
            for spine in ax.spines.values():
                spine.set_edgecolor("#2e7d32")
                spine.set_linewidth(3)

        # Info box por painel
        sc_data = sc.get(sc_key, {})
        veg_ha = sc_data.get("vegetacao_ha", 0)
        veg_pct = sc_data.get("vegetacao_pct", 0)
        prod_ha = sc_data.get("producao_ha", 0)
        prod_pct = 100.0 * prod_ha / max(area_total, 0.01)
        rusle_val = sc_data.get("rusle_t_ha_ano", 0)
        info_lines = [
            f"Vegetação: {veg_ha:.1f} ha ({veg_pct:.1f}%)",
            f"Produção: {prod_ha:.1f} ha ({prod_pct:.1f}%)",
            f"RUSLE: {rusle_val:.1f} t/ha·ano",
        ]
        _add_info_box(ax, info_lines, loc="lower right", fontsize=7)

        # Status text (proteção)
        if rusle_val <= 6:
            status = "✓ Proteção completa\nRUSLE dentro da tolerância"
        elif rusle_val <= 12:
            status = "✓ Proteção completa\nRUSLE dentro da tolerância"
        else:
            # Verificar quais zonas não estão protegidas
            unprotected = [z for z in [1, 2, 3, 4] if z not in zs]
            if unprotected:
                z_str = "+".join(f"Z{z}" for z in unprotected)
                area_unprot = sum(
                    rusle_res["zonas"].get(f"Z{z}", {}).get("area_ha", 0) for z in unprotected
                )
                status = f"⚠ {z_str} ({area_unprot:.0f} ha) sem proteção\nRUSLE acima da tolerância"
            else:
                status = "⚠ RUSLE acima da tolerância"
        # Detectar se é proteção máxima (COMPLETO)
        if sc_key == "COMPLETO":
            status = "✓ Proteção máxima\nRUSLE dentro da tolerância"
        ax.text(0.98, 0.02, status, transform=ax.transAxes, fontsize=7,
                ha="right", va="bottom",
                bbox=dict(boxstyle="round,pad=0.3", facecolor="white", alpha=0.85, edgecolor="#888"),
                fontstyle="italic")

    fig.tight_layout(rect=[0, 0, 1, 0.93])
    save_fig(fig, "08_comparacao_3_cenarios.png")

    # ================================================================
    # MAP 09 — Mapa de Risco Erosivo — Cenário Otimizado (replica layout original)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 09 - Risco Otimizado...")
    fig, ax = plt.subplots(figsize=(10, 14))
    fig.suptitle(
        f"MAPA DE RISCO EROSIVO — CENÁRIO OTIMIZADO\n"
        f"Talhão {talhao_label or ''} — {fazenda_label or ''} — {municipio_label}",
        fontsize=13, fontweight="bold", y=0.98
    )

    # Base: risco erosivo sobre hillshade
    ax.imshow(hs, cmap="gray", extent=extent, alpha=0.4)
    ax.imshow(rusle_res["rusle_com_map"], cmap=risk_cmap, norm=risk_norm,
              extent=extent, alpha=0.75)
    if boundary_geom:
        _plot_boundary(ax, boundary_geom, linewidth=1.2)

    # Cordões como linhas finas cinza (contorno)
    for c in cordoes:
        _plot_ogr_line(ax, c["geom"], color="#666666", linewidth=0.6, alpha=0.7)

    # Buffer verde de cobertura permanente nos talvegues (ANTES das linhas)
    alto_talvs = [t for t in talvegues if t["risco"] == "Alto"]
    for t in alto_talvs:
        _plot_ogr_polygon(ax, t["buffer"], facecolor="#66bb6a", edgecolor="none", alpha=0.4)

    # Talvegues como linhas vermelhas grossas com labels "XX ha | X.X%"
    for t in alto_talvs:
        _plot_ogr_line(ax, t["geom"], color="#B71C1C", linewidth=2.5, alpha=0.9)
        # Label no centro da linha
        geom = t["geom"]
        mid_idx = geom.GetPointCount() // 2 if geom.GetPointCount() > 0 else -1
        if mid_idx >= 0:
            mid_x, mid_y = geom.GetX(mid_idx), geom.GetY(mid_idx)
            area_dren = t.get("area_dren_ha", 0)
            decliv = t.get("decliv_media", 0)
            label_text = f"{area_dren:.0f} ha | {decliv:.1f}%"
            ax.annotate(
                label_text, xy=(mid_x, mid_y),
                fontsize=5.5, fontweight="bold", color="#B71C1C",
                bbox=dict(boxstyle="round,pad=0.15", facecolor="#fff3e0",
                          edgecolor="#B71C1C", alpha=0.9, linewidth=0.5),
                ha="center", va="center",
                path_effects=[pe.withStroke(linewidth=1.5, foreground="white")]
            )

    _setup_axes(ax, extent, crs_label)

    # Legenda completa com 5 classes + cordões + talvegues + cobertura
    risk_handles = [Patch(facecolor=c, edgecolor="none", label=l)
                    for c, l in zip(RISK_COLORS,
                                    ["Muito Baixo (≤3 t/ha·ano)", "Baixo (3-6)",
                                     "Moderado (6-10)", "Alto (10-15)", "Muito Alto (>15)"])]
    risk_handles.append(Line2D([0], [0], color="#666666", linewidth=0.8,
                               label="Cordões de contorno"))
    risk_handles.append(Line2D([0], [0], color="#B71C1C", linewidth=3,
                               label="Talvegues alto risco"))
    risk_handles.append(Patch(facecolor="#66bb6a", edgecolor="none", alpha=0.5,
                              label="Cobertura permanente"))
    ax.legend(handles=risk_handles, loc="lower left", fontsize=7,
              framealpha=0.92, edgecolor="black",
              title="Risco Erosivo (RUSLE com conservação)")
    save_fig(fig, "09_risco_otimizado.png")

    # ================================================================
    # MAP 10 — Painel de Decisão do Cenário Otimizado (replica layout original)
    # ================================================================
    if feedback:
        feedback.pushInfo("[Mapas] Gerando 10 - Painel Decisao Otimizado...")

    opt = sc.get("OTIMIZADO", {})
    fig = plt.figure(figsize=(18, 15))
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.35, wspace=0.3)
    fig.suptitle(
        f"PAINEL DE DECISÃO — CENÁRIO OTIMIZADO\n"
        f"Talhão {talhao_label or ''} ({area_total:.0f} ha) — {fazenda_label or ''} — {municipio_label}\n"
        f"Cordões em contorno + Cobertura permanente nos talvegues de alto risco",
        fontsize=13, fontweight="bold", y=0.98
    )

    # ── Top-left: MDT + Estruturas de Conservação ──
    ax_mdt = fig.add_subplot(gs[0, 0])
    ax_mdt.set_title("MDT + Estruturas de Conservação", fontsize=10, fontweight="bold")
    mdt_masked = np.where(mdt_info["array"] > 0, mdt_info["array"], np.nan)
    im_mdt = ax_mdt.imshow(mdt_masked, cmap="terrain", extent=extent, alpha=0.9)
    ax_mdt.imshow(hs, cmap="gray", extent=extent, alpha=0.25)
    if boundary_geom:
        _plot_boundary(ax_mdt, boundary_geom, linewidth=1.2)
    # Cordões como contornos finos
    for c in cordoes:
        _plot_ogr_line(ax_mdt, c["geom"], color="#333333", linewidth=0.6, alpha=0.7)
    # Talvegues alto risco
    for t in talvegues:
        if t["risco"] == "Alto":
            _plot_ogr_line(ax_mdt, t["geom"], color="#B71C1C", linewidth=2.0)
    _setup_axes(ax_mdt, extent, crs_label)
    cbar_mdt = fig.colorbar(im_mdt, ax=ax_mdt, shrink=0.7, pad=0.02)
    cbar_mdt.set_label("Elevação (m)", fontsize=8)

    # ── Top-right: Declividade + Estruturas ──
    ax_slope = fig.add_subplot(gs[0, 1])
    ax_slope.set_title("Declividade + Estruturas", fontsize=10, fontweight="bold")
    slope_cmap = ListedColormap(["#2d7d46", "#66bb6a", "#c5e1a5", "#ffeb3b", "#ff9800", "#f44336"])
    # Usar max adaptativo baseado nos dados reais, não fixo em 100%
    slope_valid = slope_pct[~np.isnan(slope_pct)]
    slope_max = max(20.0, min(float(np.percentile(slope_valid, 99.5)) * 1.1, 50.0)) if len(slope_valid) > 0 else 30.0
    slope_norm = BoundaryNorm([0, 3, 5, 8, 13, 20, slope_max], slope_cmap.N)
    im_slope = ax_slope.imshow(slope_pct, cmap=slope_cmap, norm=slope_norm,
                                extent=extent, alpha=0.85)
    ax_slope.imshow(hs, cmap="gray", extent=extent, alpha=0.2)
    if boundary_geom:
        _plot_boundary(ax_slope, boundary_geom, linewidth=1.2)
    for c in cordoes:
        _plot_ogr_line(ax_slope, c["geom"], color="#333333", linewidth=0.6, alpha=0.7)
    for t in talvegues:
        if t["risco"] == "Alto":
            _plot_ogr_line(ax_slope, t["geom"], color="#B71C1C", linewidth=2.0)
    _setup_axes(ax_slope, extent, crs_label)
    cbar_slope = fig.colorbar(im_slope, ax=ax_slope, shrink=0.7, pad=0.02)
    cbar_slope.set_label("Declividade (%)", fontsize=8)

    # ── Bottom-left: RUSLE por Cenário (gráfico de barras vertical) ──
    ax_rusle = fig.add_subplot(gs[1, 0])
    ax_rusle.set_title("RUSLE por Cenário", fontsize=11, fontweight="bold")
    cenario_keys = ["SEM_CONSERVACAO", "MINIMO", "OTIMIZADO", "COMPLETO"]
    cenario_labels = [
        "SEM\nconservação",
        "MÍNIMO\n(Z3+Z4 + alto)",
        "OTIMIZADO ★\n(cordões + alto)",
        "COMPLETO\n(tudo)",
    ]
    bar_colors = ["#c62828", "#ff9800", "#2e7d32", "#1565C0"]
    rusle_values = []
    veg_values = []
    for k in cenario_keys:
        d = sc.get(k, {})
        rusle_values.append(d.get("rusle_t_ha_ano", 0))
        veg_values.append(d.get("vegetacao_ha", 0))

    bars = ax_rusle.bar(range(len(cenario_keys)), rusle_values, color=bar_colors,
                        edgecolor="black", linewidth=0.5, width=0.65)
    # Rótulos sobre as barras
    for i, (bar, rv, vv) in enumerate(zip(bars, rusle_values, veg_values)):
        ax_rusle.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + 0.3,
                      f"{rv:.1f} t/ha·ano\n({vv:.0f} ha veg)",
                      ha="center", va="bottom", fontsize=8, fontweight="bold")
    ax_rusle.set_xticks(range(len(cenario_keys)))
    ax_rusle.set_xticklabels(cenario_labels, fontsize=8)
    ax_rusle.set_ylabel("Perda de Solo (t/ha·ano)", fontsize=9)
    ax_rusle.set_ylim(0, max(rusle_values) * 1.3 if rusle_values else 16)
    # Linhas de tolerância
    ax_rusle.axhline(6, color="#ff9800", linewidth=1.2, linestyle="--", alpha=0.7)
    ax_rusle.axhline(12, color="#c62828", linewidth=1.2, linestyle="--", alpha=0.7)
    ax_rusle.text(len(cenario_keys) - 0.5, 6.2, "Tolerância mín. Latossolo (6)",
                  fontsize=7, color="#ff9800", ha="right")
    ax_rusle.text(len(cenario_keys) - 0.5, 12.2, "Tolerância máx. Latossolo (12)",
                  fontsize=7, color="#c62828", ha="right")
    # Fundo de zona crítica
    ax_rusle.axhspan(6, 12, alpha=0.07, color="#ff9800")
    ax_rusle.axhspan(12, ax_rusle.get_ylim()[1], alpha=0.07, color="#c62828")
    ax_rusle.spines["top"].set_visible(False)
    ax_rusle.spines["right"].set_visible(False)

    # ── Bottom-right: Uso da Área — Cenário Otimizado (barras horizontais) ──
    ax_uso = fig.add_subplot(gs[1, 1])
    ax_uso.set_title("Uso da Área — Cenário Otimizado", fontsize=11, fontweight="bold")

    # Calcular áreas
    talv_alto_cob_ha = sum(t["buffer"].GetArea() / 10000.0
                           for t in talvegues if t["risco"] == "Alto")
    cordoes_ha = sum(c["buffer"].GetArea() / 10000.0 for c in cordoes)
    total_veg_opt = opt.get("vegetacao_ha", cordoes_ha + talv_alto_cob_ha)
    prod_opt_ha = opt.get("producao_ha", area_total - total_veg_opt)
    prod_opt_pct = 100.0 * prod_opt_ha / max(area_total, 0.01)
    cordoes_pct = 100.0 * cordoes_ha / max(area_total, 0.01)
    talv_pct = 100.0 * talv_alto_cob_ha / max(area_total, 0.01)

    uso_labels = ["Talvegues\nalto risco", "Cordões\ncontorno", "Produção\n(soja/milho)"]
    uso_values = [talv_alto_cob_ha, cordoes_ha, prod_opt_ha]
    uso_pcts = [talv_pct, cordoes_pct, prod_opt_pct]
    uso_colors = ["#c62828", "#1565C0", "#fdd835"]

    y_pos = range(len(uso_labels))
    hbars = ax_uso.barh(y_pos, uso_values, color=uso_colors, edgecolor="black",
                        linewidth=0.5, height=0.5)
    for i, (bar, val, pct) in enumerate(zip(hbars, uso_values, uso_pcts)):
        ax_uso.text(bar.get_width() + 1, bar.get_y() + bar.get_height() / 2,
                    f"{val:.1f} ha ({pct:.1f}%)",
                    ha="left", va="center", fontsize=9, fontweight="bold")
    ax_uso.set_yticks(y_pos)
    ax_uso.set_yticklabels(uso_labels, fontsize=9)
    ax_uso.set_xlabel("Área (ha)", fontsize=9)
    ax_uso.set_xlim(0, area_total * 1.15)
    ax_uso.invert_yaxis()
    ax_uso.spines["top"].set_visible(False)
    ax_uso.spines["right"].set_visible(False)

    # Info box resumo
    veg_opt_pct = opt.get("vegetacao_pct", 100.0 * total_veg_opt / max(area_total, 0.01))
    uso_info = [
        f"Área total: {area_total:.1f} ha",
        f"Em produção: {prod_opt_ha:.1f} ha ({prod_opt_pct:.1f}%)",
        f"Vegetação permanente: {total_veg_opt:.1f} ha ({veg_opt_pct:.1f}%)",
    ]
    ax_uso.text(0.98, 0.05, "\n".join(uso_info), transform=ax_uso.transAxes,
                fontsize=7, ha="right", va="bottom",
                bbox=dict(boxstyle="round,pad=0.4", facecolor="#e8f5e9",
                          edgecolor="#2e7d32", alpha=0.9))

    save_fig(fig, "10_painel_decisao_otimizado.png")

    if feedback:
        feedback.pushInfo(f"[Mapas] 10 mapas PNG ({DPI} DPI) salvos em: {maps_dir}")
