import os
import json
import tempfile
from datetime import date
from osgeo import ogr, osr, gdal
import numpy as np
from qgis.core import (
    QgsProcessingAlgorithm, QgsProcessingParameterRasterLayer,
    QgsProcessingParameterVectorLayer, QgsProcessingParameterFolderDestination,
    QgsProcessingParameterNumber, QgsProcessingParameterString,
    QgsProcessingParameterEnum, QgsVectorLayer, QgsFeature, QgsField,
    QgsProcessingParameterBoolean
)
from .mdt_processor import prepare_mdt, reproject_and_rasterize_boundary, save_geotiff
from .slope_calculator import calculate_slope
from .flow_d8 import compute_d8_flow
from .zone_classifier import classify_zones
from .contour_generator import generate_cordoes
from .talvegue_extractor import extract_talvegues
from .rusle_calculator import calculate_rusle_and_scenarios
from .map_renderer import render_all_maps


class RusleConservacionistaAlgorithm(QgsProcessingAlgorithm):
    def name(self):
        return 'planejamento'

    def displayName(self):
        return 'Planejamento de Conservação de Solo (Cordões e Talvegues)'

    def group(self):
        return 'Conservação de Solo'

    def groupId(self):
        return 'conservacao_solo'

    def createInstance(self):
        return RusleConservacionistaAlgorithm()

    def initAlgorithm(self, config=None):
        self.addParameter(QgsProcessingParameterRasterLayer('INPUT_MDT', 'MDT Completo'))
        self.addParameter(QgsProcessingParameterVectorLayer('INPUT_BOUNDARY', 'Limite do Talhão'))
        self.addParameter(QgsProcessingParameterFolderDestination('OUTPUT_DIR', 'Diretório de Saída'))
        self.addParameter(QgsProcessingParameterNumber('PARAM_R', 'R (Erosividade)', QgsProcessingParameterNumber.Double, 7500.0))
        self.addParameter(QgsProcessingParameterNumber('PARAM_K', 'K (Erodibilidade)', QgsProcessingParameterNumber.Double, 0.012))
        self.addParameter(QgsProcessingParameterNumber('PARAM_C', 'C (Cobertura)', QgsProcessingParameterNumber.Double, 0.15))
        self.addParameter(QgsProcessingParameterEnum('PARAM_SOIL_GROUP', 'Grupo de Solo', ['A', 'B', 'C'], defaultValue=0))
        self.addParameter(QgsProcessingParameterNumber('PARAM_CORD_WIDTH', 'Largura Cordões (m)', QgsProcessingParameterNumber.Double, 10.0))
        self.addParameter(QgsProcessingParameterString('PARAM_SPECIES', 'Espécie Vegetal', 'Brachiaria brizantha cv. Marandu'))
        self.addParameter(QgsProcessingParameterNumber('PARAM_FLOW_THRESHOLD', 'Limiar Fluxo (ha)', QgsProcessingParameterNumber.Double, 1.5))
        self.addParameter(QgsProcessingParameterNumber('PARAM_WIDTH_HIGH', 'Faixa Alto Risco (m)', QgsProcessingParameterNumber.Double, 30.0))
        self.addParameter(QgsProcessingParameterNumber('PARAM_WIDTH_MOD', 'Faixa Moderado (m)', QgsProcessingParameterNumber.Double, 20.0))
        self.addParameter(QgsProcessingParameterNumber('PARAM_WIDTH_LOW', 'Faixa Baixo (m)', QgsProcessingParameterNumber.Double, 10.0))
        self.addParameter(QgsProcessingParameterString('PARAM_SCENARIO_ZONES', 'Zonas Cenário', '1,2,3,4'))
        self.addParameter(QgsProcessingParameterString('PARAM_SCENARIO_RISKS', 'Riscos Cenário', 'Alto'))
        self.addParameter(QgsProcessingParameterBoolean('USE_SELECTED', 'Usar apenas feições selecionadas (ou primeira)', True))

    def _write_gpkg(self, gpkg_path, projection_wkt, boundary_geom, cordoes, talvegues,
                    talhao_name="", fazenda_name="", area_total_ha=0.0, especie=""):
        if os.path.exists(gpkg_path):
            os.remove(gpkg_path)
        drv = ogr.GetDriverByName("GPKG")
        ds = drv.CreateDataSource(gpkg_path)
        srs = osr.SpatialReference(wkt=projection_wkt)

        # ── limite_talhao ──
        l_lim = ds.CreateLayer("limite_talhao", srs, ogr.wkbPolygon)
        for fname, ftype in [("tipo", ogr.OFTString), ("area_ha", ogr.OFTReal),
                              ("talhao", ogr.OFTString), ("fazenda", ogr.OFTString)]:
            l_lim.CreateField(ogr.FieldDefn(fname, ftype))
        f = ogr.Feature(l_lim.GetLayerDefn())
        f.SetGeometry(boundary_geom)
        f.SetField("tipo", f"Limite Talhão {talhao_name}" if talhao_name else "Limite Talhão")
        f.SetField("area_ha", area_total_ha)
        f.SetField("talhao", talhao_name)
        f.SetField("fazenda", fazenda_name)
        l_lim.CreateFeature(f)

        # ── cordoes_vegetacao (linhas) ──
        l_cl = ds.CreateLayer("cordoes_vegetacao", srs, ogr.wkbLineString)
        cord_fields = [
            ("zona", ogr.OFTInteger), ("zona_nome", ogr.OFTString),
            ("elevacao_m", ogr.OFTReal), ("iv_m", ogr.OFTReal),
            ("eh_m", ogr.OFTReal), ("comprimento_m", ogr.OFTReal),
            ("largura_faixa_m", ogr.OFTInteger), ("especie", ogr.OFTString),
            ("fator_P", ogr.OFTReal),
        ]
        for fname, ftype in cord_fields:
            l_cl.CreateField(ogr.FieldDefn(fname, ftype))

        for c in cordoes:
            feat = ogr.Feature(l_cl.GetLayerDefn())
            feat.SetGeometry(c["geom"])
            feat.SetField("zona", c["zona"])
            feat.SetField("zona_nome", c.get("zona_nome", f"Z{c['zona']}"))
            feat.SetField("elevacao_m", c["cota"])
            feat.SetField("iv_m", c.get("iv_m", 0.0))
            feat.SetField("eh_m", c.get("eh_m", 0.0))
            feat.SetField("comprimento_m", c["comprimento_m"])
            feat.SetField("largura_faixa_m", c.get("largura_faixa_m", 10))
            feat.SetField("especie", c.get("especie", "") or especie)
            feat.SetField("fator_P", c.get("fator_P", 0.25))
            l_cl.CreateFeature(feat)

        # ── talvegues_linhas_orientacao (linhas) ──
        l_tl = ds.CreateLayer("talvegues_linhas_orientacao", srs, ogr.wkbLineString)
        talv_fields = [
            ("id", ogr.OFTInteger), ("tipo", ogr.OFTString),
            ("comprimento_m", ogr.OFTReal), ("area_drenagem_ha", ogr.OFTReal),
            ("decliv_media_pct", ogr.OFTReal), ("risco", ogr.OFTString),
            ("largura_faixa_m", ogr.OFTInteger), ("especie", ogr.OFTString),
            ("recomendacao", ogr.OFTString), ("cota_inicio_m", ogr.OFTReal),
            ("uso", ogr.OFTString),
        ]
        for fname, ftype in talv_fields:
            l_tl.CreateField(ogr.FieldDefn(fname, ftype))

        # ── talvegues_faixa_cobertura (polígonos buffer) ──
        l_tf = ds.CreateLayer("talvegues_faixa_cobertura", srs, ogr.wkbPolygon)
        talv_buf_fields = [
            ("id", ogr.OFTInteger), ("tipo", ogr.OFTString),
            ("largura_m", ogr.OFTInteger), ("area_ha", ogr.OFTReal),
            ("risco", ogr.OFTString), ("especie", ogr.OFTString),
        ]
        for fname, ftype in talv_buf_fields:
            l_tf.CreateField(ogr.FieldDefn(fname, ftype))

        for idx, t in enumerate(talvegues, 1):
            # Linha de orientação
            feat = ogr.Feature(l_tl.GetLayerDefn())
            feat.SetGeometry(t["geom"])
            feat.SetField("id", idx)
            feat.SetField("tipo", t.get("tipo", "Linha de Orientação — Talvegue"))
            feat.SetField("comprimento_m", t["comprimento_m"])
            feat.SetField("area_drenagem_ha", t["area_dren_ha"])
            feat.SetField("decliv_media_pct", t["decliv_media"])
            feat.SetField("risco", t["risco"])
            feat.SetField("largura_faixa_m", int(t["largura_m"]))
            feat.SetField("especie", t.get("especie", "") or especie)
            feat.SetField("recomendacao", t.get("recomendacao", ""))
            feat.SetField("cota_inicio_m", t.get("cota_inicio_m", 0.0))
            feat.SetField("uso", t.get("uso", "Piloto automático — cobertura permanente no talvegue"))
            l_tl.CreateFeature(feat)

            # Faixa de cobertura (buffer)
            feat2 = ogr.Feature(l_tf.GetLayerDefn())
            feat2.SetGeometry(t["buffer"])
            feat2.SetField("id", idx)
            feat2.SetField("tipo", "Faixa de Cobertura Permanente — Talvegue")
            feat2.SetField("largura_m", int(t["largura_m"]))
            feat2.SetField("area_ha", round(t["buffer"].GetArea() / 10000.0, 2))
            feat2.SetField("risco", t["risco"])
            feat2.SetField("especie", t.get("especie", "") or especie)
            l_tf.CreateFeature(feat2)

        ds = None

    def _extract_feature_names(self, feat, bound_layer):
        """Extrai nomes de talhão e fazenda de uma feição."""
        field_names = [f.name().lower() for f in bound_layer.fields()]
        talhao_name = ""
        fazenda_name = ""

        for fn in ['talhao', 'talhão', 'nome', 'name', 'cod_talhao', 'id_talhao',
                    'cod', 'label', 'descricao', 'desc']:
            if fn in field_names:
                val = feat[bound_layer.fields().lookupField(
                    next(f.name() for f in bound_layer.fields() if f.name().lower() == fn)
                )]
                if val is not None and str(val).strip():
                    talhao_name = str(val).strip()
                    break

        for fn in ['fazenda', 'farm', 'propriedade', 'prop', 'unidade']:
            if fn in field_names:
                val = feat[bound_layer.fields().lookupField(
                    next(f.name() for f in bound_layer.fields() if f.name().lower() == fn)
                )]
                if val is not None and str(val).strip():
                    fazenda_name = str(val).strip()
                    break

        return talhao_name, fazenda_name

    def _build_single_feature_layer(self, feat, bound_layer, work_dir, suffix=""):
        """Cria uma camada temporária com uma única feição."""
        temp_layer = QgsVectorLayer(
            f"Polygon?crs={bound_layer.crs().authid()}", f"limite_temp{suffix}", "memory"
        )
        temp_dp = temp_layer.dataProvider()
        temp_dp.addAttributes(bound_layer.fields())
        temp_layer.updateFields()
        temp_dp.addFeatures([feat])
        return temp_layer

    def _get_target_features(self, bound_layer, use_selected, feedback):
        """Retorna lista de feições a processar (selecionadas ou todas)."""
        if use_selected:
            selected_feats = list(bound_layer.selectedFeatures())
            if selected_feats:
                feedback.pushInfo(f">>> {len(selected_feats)} feição(ões) SELECIONADA(S)")
                return selected_feats

        # Sem seleção: usar TODAS as feições
        all_feats = list(bound_layer.getFeatures())
        feedback.pushInfo(f">>> Nenhuma seleção — processando TODAS as {len(all_feats)} feição(ões)")
        return all_feats

    def _process_single_talhao(self, feat, feat_idx, total_feats, bound_layer,
                                mdt_info, slope_pct, fdir, acc_ha,
                                parameters, context, out_dir, work_dir, feedback):
        """Processa um único talhão: máscara, zonas, cordões, talvegues, GPKG, mapas, relatório.
        Retorna True se processou, False se pulou (fora do MDT)."""
        talhao_name, fazenda_name = self._extract_feature_names(feat, bound_layer)
        area_approx = feat.geometry().area() / 10000.0
        feedback.pushInfo(
            f"\n{'='*60}\n"
            f"[{feat_idx}/{total_feats}] Talhão: '{talhao_name}' | Fazenda: '{fazenda_name}' | ~{area_approx:.1f} ha\n"
            f"{'='*60}"
        )

        # Criar camada temporária com esta feição
        suffix = f"_{feat_idx}"
        temp_layer = self._build_single_feature_layer(feat, bound_layer, work_dir, suffix)

        # Reprojetar e rasterizar máscara para este talhão
        feat_work_dir = os.path.join(work_dir, f"talhao_{feat_idx}")
        os.makedirs(feat_work_dir, exist_ok=True)
        _, mask, boundary_geom = reproject_and_rasterize_boundary(
            temp_layer, mdt_info, feat_work_dir, feedback
        )

        # Verificar se o talhão intercepta o MDT
        mask_pixels = int(np.sum(mask)) if mask is not None else 0
        if mask_pixels == 0:
            feedback.pushWarning(
                f"[AVISO] Talhão '{talhao_name}' (Fazenda '{fazenda_name}') está FORA do extent do MDT — pulando.\n"
                f"  O MDT não cobre esta região. Para processá-lo, forneça um MDT que cubra a área."
            )
            return False

        # Classificar zonas DENTRO deste talhão (usando slope do MDT completo)
        zones = classify_zones(slope_pct, mask)

        # Verificar se há pixels válidos de zona (slope pode ser NaN na borda)
        valid_zone_pixels = int(np.sum(zones > 0))
        if valid_zone_pixels == 0:
            feedback.pushWarning(
                f"[AVISO] Talhão '{talhao_name}' (Fazenda '{fazenda_name}') não possui pixels "
                f"válidos de declividade — resolução do MDT ({mdt_info['pixel_size']:.1f}m) "
                f"pode ser insuficiente para este talhão. Pulando."
            )
            return False

        # Gerar cordões para este talhão
        cordoes, zone_params = generate_cordoes(
            mdt_info, slope_pct, zones, boundary_geom,
            self.parameterAsEnum(parameters, 'PARAM_SOIL_GROUP', context),
            self.parameterAsDouble(parameters, 'PARAM_CORD_WIDTH', context),
            feat_work_dir, feedback
        )

        # Extrair talvegues para este talhão (flow accumulation do MDT completo, clip ao boundary)
        widths = (
            self.parameterAsDouble(parameters, 'PARAM_WIDTH_HIGH', context),
            self.parameterAsDouble(parameters, 'PARAM_WIDTH_MOD', context),
            self.parameterAsDouble(parameters, 'PARAM_WIDTH_LOW', context),
        )
        talvegues = extract_talvegues(
            fdir, acc_ha, slope_pct, mask, mdt_info, boundary_geom,
            self.parameterAsDouble(parameters, 'PARAM_FLOW_THRESHOLD', context), widths, feedback
        )

        # Calcular RUSLE e cenários
        c_zones = [int(z) for z in self.parameterAsString(parameters, 'PARAM_SCENARIO_ZONES', context).split(',') if z]
        c_risks = [r for r in self.parameterAsString(parameters, 'PARAM_SCENARIO_RISKS', context).split(',') if r]
        rusle_res = calculate_rusle_and_scenarios(
            slope_pct, zones, mask, mdt_info, zone_params, cordoes, talvegues,
            self.parameterAsDouble(parameters, 'PARAM_R', context),
            self.parameterAsDouble(parameters, 'PARAM_K', context),
            self.parameterAsDouble(parameters, 'PARAM_C', context),
            c_zones, c_risks
        )

        # Filtrar cordões e talvegues pelo cenário PERSONALIZADO (zonas e riscos selecionados)
        filtered_cordoes = [c for c in cordoes if c["zona"] in c_zones]
        filtered_talvegues = [t for t in talvegues if t["risco"] in c_risks]
        feedback.pushInfo(
            f"  Cenário: zonas={c_zones}, riscos={c_risks} → "
            f"{len(filtered_cordoes)}/{len(cordoes)} cordões, "
            f"{len(filtered_talvegues)}/{len(talvegues)} talvegues"
        )

        # Diretório de saída por talhão
        talhao_slug = talhao_name.replace(" ", "_").replace("/", "-") if talhao_name else f"talhao_{feat_idx}"
        if total_feats > 1:
            talhao_out_dir = os.path.join(out_dir, talhao_slug)
        else:
            talhao_out_dir = out_dir  # Se só tem 1, usa a raiz
        os.makedirs(talhao_out_dir, exist_ok=True)

        # Salvar GeoTIFFs por talhão (apenas se multi-talhão)
        if total_feats > 1:
            save_geotiff(os.path.join(talhao_out_dir, "zonas_conservacao.tif"),
                         zones.astype('float32'), mdt_info, gdal.GDT_Byte, 0)

        # Salvar GPKG
        especie = self.parameterAsString(parameters, 'PARAM_SPECIES', context)
        gpkg_name = f"simulacao_{talhao_slug}.gpkg" if talhao_name else "conservacao_solo.gpkg"
        gpkg_path = os.path.join(talhao_out_dir, gpkg_name)
        self._write_gpkg(
            gpkg_path, mdt_info["projection"], boundary_geom, filtered_cordoes, filtered_talvegues,
            talhao_name=talhao_name, fazenda_name=fazenda_name,
            area_total_ha=rusle_res["area_total_ha"], especie=especie,
        )

        # Renderizar mapas
        cord_w = self.parameterAsDouble(parameters, 'PARAM_CORD_WIDTH', context)
        render_all_maps(
            os.path.join(talhao_out_dir, "mapas_png"), mdt_info, slope_pct, acc_ha, zones,
            rusle_res, filtered_cordoes, filtered_talvegues, feedback,
            zone_params=zone_params,
            especie=especie,
            cord_width=cord_w,
            R=self.parameterAsDouble(parameters, 'PARAM_R', context),
            K=self.parameterAsDouble(parameters, 'PARAM_K', context),
            C=self.parameterAsDouble(parameters, 'PARAM_C', context),
            boundary_geom=boundary_geom,
            talhao_name=talhao_name,
            fazenda_name=fazenda_name,
        )

        # ── Montar relatório ──
        self._write_report(
            talhao_out_dir, mdt_info, slope_pct, zones, rusle_res,
            filtered_cordoes, filtered_talvegues, zone_params,
            talhao_name, fazenda_name, especie,
            parameters, context
        )

        feedback.pushInfo(
            f"[{feat_idx}/{total_feats}] ✓ Talhão '{talhao_name}' concluído: "
            f"{len(filtered_cordoes)} cordões, {len(filtered_talvegues)} talvegues → {talhao_out_dir}"
        )
        return True

    def _write_report(self, out_dir, mdt_info, slope_pct, zones, rusle_res,
                      cordoes, talvegues, zone_params,
                      talhao_name, fazenda_name, especie,
                      parameters, context):
        """Gera relatorio_simulacao.json e relatorio_tecnico.txt."""
        mdt_arr = mdt_info["array"]
        mask_valid = ~np.isnan(mdt_arr) & (zones > 0)

        elev_min = float(np.nanmin(mdt_arr[mask_valid])) if np.any(mask_valid) else 0.0
        elev_max = float(np.nanmax(mdt_arr[mask_valid])) if np.any(mask_valid) else 0.0
        decliv_media = float(np.nanmean(slope_pct[mask_valid])) if np.any(mask_valid) else 0.0
        decliv_max = float(np.nanmax(slope_pct[mask_valid])) if np.any(mask_valid) else 0.0
        decliv_mediana = float(np.nanmedian(slope_pct[mask_valid])) if np.any(mask_valid) else 0.0

        km_total = sum(c["comprimento_m"] for c in cordoes) / 1000.0
        area_faixas = sum(c["buffer"].GetArea() for c in cordoes) / 10000.0
        pct_faixas = 100.0 * area_faixas / max(rusle_res["area_total_ha"], 0.01)

        from collections import Counter
        risk_counts = Counter(t["risco"] for t in talvegues)
        talv_km = sum(t["geom"].Length() for t in talvegues) / 1000.0
        talv_cob_ha = sum(t["buffer"].GetArea() for t in talvegues) / 10000.0

        espacamento = {}
        for z, params in zone_params.items():
            espacamento[f"Z{z}"] = {
                "iv": params.get("iv", 0.0),
                "eh_terraco": params.get("eh", 0.0),
                "eh_vegetacao": params.get("eh_veg", 0.0),
            }

        total_veg = area_faixas + talv_cob_ha
        pct_veg_total = 100.0 * total_veg / max(rusle_res["area_total_ha"], 0.01)

        report_data = {
            "talhao": talhao_name,
            "fazenda": fazenda_name,
            "municipio": "Alto Garças",
            "proprietario": "ATTO Sementes",
            "data_simulacao": date.today().isoformat(),
            "crs": "EPSG:32722",
            "resolucao_mdt_original_m": mdt_info.get("pixel_size_original", mdt_info["pixel_size"]),
            "resolucao_processamento_m": mdt_info["pixel_size"],
            "area_poligono_ha": rusle_res["area_total_ha"],
            "area_valida_ha": rusle_res.get("area_valida_ha", rusle_res["area_total_ha"]),
            "elevacao": {
                "min": elev_min,
                "max": elev_max,
                "amplitude": elev_max - elev_min,
            },
            "declividade": {
                "media_pct": decliv_media,
                "max_pct": decliv_max,
                "mediana_pct": decliv_mediana,
            },
            "zonas": rusle_res["zonas"],
            "espacamento": espacamento,
            "cordoes": {
                "total": len(cordoes),
                "km_total": km_total,
                "area_faixas_ha": area_faixas,
                "pct_area": pct_faixas,
                "largura_m": int(self.parameterAsDouble(parameters, 'PARAM_CORD_WIDTH', context)),
                "especie": especie,
                "fator_P": 0.25,
            },
            "areas_acumulo": {
                "total": 0,
                "area_ha": 0.0,
            },
            "estrategia": {
                "Z1": "Plantio em nível, faixas opcionais",
                "Z2": "Faixas de vegetação permanente a cada ~60-90m",
                "Z3": "Faixas a cada ~35-40m + cobertura em talvegues",
                "Z4": "Faixas densas ~22m + cobertura contínua",
                "Z5": "Cobertura total permanente recomendada",
            },
            "referencias": {
                "espacamento": "Bertoni & Lombardi Neto (2014): IV = a + b × d",
                "coeficientes": "a=1.5, b=1.0 (Latossolo)",
                "ajuste_vegetacao": "Fator 0.70 (-30%) sobre EH de terraço",
                "fator_P": "P=0.25 para cordões de vegetação (Bertoni & Lombardi Neto)",
                "zonas": "EMBRAPA Classes de Declividade + Lei 12.651/2012",
                "especie": f"{especie} - tolerante a herbicidas graminicidas pós-emergentes de soja/milho",
            },
            "talvegues": {
                "metodo": "Flow Accumulation D8 com traçado contínuo e suavização spline cúbica",
                "threshold_ha": self.parameterAsDouble(parameters, 'PARAM_FLOW_THRESHOLD', context),
                "canais_total": len(talvegues),
                "km_total": round(talv_km, 1),
                "cobertura_ha": round(talv_cob_ha, 1),
                "risco_alto": risk_counts.get("Alto", 0),
                "risco_moderado": risk_counts.get("Moderado", 0),
                "risco_baixo": risk_counts.get("Baixo", 0),
                "largura_cobertura": "20m (baixo risco) a 30m (moderado/alto)",
                "linhas_orientacao": "Layer talvegues_linhas_orientacao no GPKG — prontas para piloto automático",
                "faixas_cobertura": "Layer talvegues_faixa_cobertura no GPKG — polígonos para plantio",
                "recomendacao": f"Cobertura permanente com {especie} nos talvegues",
            },
            "projeto_integrado": {
                "cordoes_contorno": {
                    "total": len(cordoes),
                    "km": km_total,
                    "area_faixas_ha": area_faixas,
                },
                "cobertura_talvegues": {
                    "canais": len(talvegues),
                    "km": round(talv_km, 1),
                    "area_ha": round(talv_cob_ha, 1),
                },
                "area_total_vegetacao_ha": round(total_veg, 1),
                "pct_area": round(pct_veg_total, 1),
            },
            "cenarios": rusle_res["cenarios"],
        }
        with open(os.path.join(out_dir, "relatorio_simulacao.json"), "w", encoding="utf-8") as f:
            json.dump(report_data, f, indent=2, ensure_ascii=False)

        with open(os.path.join(out_dir, "relatorio_tecnico.txt"), "w", encoding="utf-8") as f:
            f.write("=== RELATÓRIO TÉCNICO — RUSLE CONSERVACIONISTA ===\n")
            if talhao_name or fazenda_name:
                f.write(f"Talhão: {talhao_name} | Fazenda: {fazenda_name}\n")
            f.write(f"Área total: {report_data['area_poligono_ha']:.1f} ha | Espécie: {especie}\n")
            f.write(f"Cordões gerados: {len(cordoes)} | Talvegues: {len(talvegues)}\n")
            f.write(f"Elevação: {elev_min:.1f} - {elev_max:.1f} m | Decliv. média: {decliv_media:.1f}%\n\n")
            for k, v in rusle_res["cenarios"].items():
                f.write(f"[{k}] RUSLE: {v['rusle_t_ha_ano']} t/ha·ano | Veg: {v['vegetacao_ha']} ha ({v['vegetacao_pct']}%) | Prod: {v['producao_ha']} ha\n")

    def processAlgorithm(self, parameters, context, feedback):
        mdt_layer = self.parameterAsRasterLayer(parameters, 'INPUT_MDT', context)
        bound_layer = self.parameterAsVectorLayer(parameters, 'INPUT_BOUNDARY', context)
        out_dir = self.parameterAsString(parameters, 'OUTPUT_DIR', context)
        use_selected = self.parameterAsBool(parameters, 'USE_SELECTED', context)
        os.makedirs(out_dir, exist_ok=True)
        work_dir = tempfile.mkdtemp(prefix="rusle_")

        # === ETAPA 1: Preparar MDT (UMA VEZ — cobre toda a área) ===
        feedback.pushInfo("=" * 60)
        feedback.pushInfo("ETAPA 1: Preparando MDT completo (slope, flow direction, flow accumulation)")
        feedback.pushInfo("O MDT cobre a área maior para capturar dinâmica de contribuição hídrica")
        feedback.pushInfo("=" * 60)

        feedback.setProgress(5)
        mdt_info = prepare_mdt(mdt_layer.source(), work_dir, feedback)

        feedback.setProgress(10)
        slope_pct = calculate_slope(mdt_info["array"], mdt_info["pixel_size"])

        feedback.setProgress(20)
        fdir, acc_ha = compute_d8_flow(mdt_info["array"], mdt_info["pixel_size"], feedback)

        # Salvar rasters globais (do MDT completo)
        save_geotiff(os.path.join(out_dir, "declividade_pct.tif"), slope_pct, mdt_info)
        save_geotiff(os.path.join(out_dir, "flow_accumulation_ha.tif"), acc_ha, mdt_info)

        # === ETAPA 2: Identificar talhões a processar ===
        target_feats = self._get_target_features(bound_layer, use_selected, feedback)
        if not target_feats:
            feedback.reportError("ERRO: Nenhuma feição encontrada na camada de limite!")
            return {}

        total_feats = len(target_feats)
        feedback.pushInfo(f"\n{'='*60}")
        feedback.pushInfo(f"ETAPA 2: Processando {total_feats} talhão(ões) individualmente")
        feedback.pushInfo(f"Cálculos de slope/flow do MDT completo → recorte por talhão")
        feedback.pushInfo(f"{'='*60}")

        # Listar campos disponíveis
        field_names_display = [f.name() for f in bound_layer.fields()]
        feedback.pushInfo(f">>> Campos disponíveis: {field_names_display}")

        # === ETAPA 3: Loop por talhão ===
        processed = 0
        skipped = 0
        last_gpkg_path = ""

        for feat_idx, feat in enumerate(target_feats, 1):
            if feedback.isCanceled():
                break

            # Progresso: 40% a 95% distribuídos entre os talhões
            pct_base = 40 + int(55 * (feat_idx - 1) / total_feats)
            feedback.setProgress(pct_base)

            success = self._process_single_talhao(
                feat, feat_idx, total_feats, bound_layer,
                mdt_info, slope_pct, fdir, acc_ha,
                parameters, context, out_dir, work_dir, feedback
            )

            if success:
                processed += 1
                talhao_name, _ = self._extract_feature_names(feat, bound_layer)
                talhao_slug = talhao_name.replace(" ", "_").replace("/", "-") if talhao_name else f"talhao_{feat_idx}"
                gpkg_name = f"simulacao_{talhao_slug}.gpkg" if talhao_name else "conservacao_solo.gpkg"
                if total_feats > 1:
                    last_gpkg_path = os.path.join(out_dir, talhao_slug, gpkg_name)
                else:
                    last_gpkg_path = os.path.join(out_dir, gpkg_name)
            else:
                skipped += 1

        # === Resumo final ===
        feedback.pushInfo(f"\n{'='*60}")
        feedback.pushInfo(f"PROCESSAMENTO CONCLUÍDO")
        feedback.pushInfo(f"  Talhões processados: {processed}")
        if skipped > 0:
            feedback.pushWarning(f"  Talhões pulados (fora do MDT): {skipped}")
        feedback.pushInfo(f"  Saída: {out_dir}")
        feedback.pushInfo(f"{'='*60}")

        feedback.setProgress(100)
        return {'OUTPUT_GPKG': last_gpkg_path, 'OUTPUT_DIR': out_dir}
