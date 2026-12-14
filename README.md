# RUSLE Conservacionista — Plugin QGIS

**Planejamento conservacionista com cordões de vegetação permanente, talvegues vegetados e modelagem RUSLE integrada.**

[![QGIS](https://img.shields.io/badge/QGIS-%E2%89%A53.28-green?logo=qgis)](https://qgis.org)
[![License: GPL v3](https://img.shields.io/badge/License-GPLv3-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.10%2B-blue?logo=python)](https://python.org)

---

## Visão Geral

O **RUSLE Conservacionista** é um plugin para QGIS que automatiza o planejamento de conservação do solo em áreas agrícolas, substituindo terraços físicos por **cordões de vegetação permanente** (faixas de braquiária em nível) e **canais vegetados em talvegues naturais**.

O plugin integra a **Equação Universal de Perda de Solo Revisada (RUSLE)** com o **espaçamento de Lombardi Neto** e algoritmos hidrológicos **D8**, gerando:

- Cordões de contorno suavizados (compatíveis com piloto automático)
- Talvegues vegetados com detecção de confluências
- Classificação de zonas de declividade (Z1–Z5)
- Cálculo RUSLE completo (A = R × K × LS × C × P)
- GeoPackage consolidado com atributos técnicos
- 10 mapas técnicos em 250 DPI

### Por que cordões de vegetação?

| Aspecto | Terraço Físico | Cordão de Vegetação |
|---------|---------------|-------------------|
| Custo de implantação | Alto (terraplenagem) | Baixo (plantio de braquiária) |
| Operação de máquinas | Interrompida | Contínua (redução de manobras) |
| Manutenção | Frequente | Mínima (autossustentável) |
| Colheita | Perda de área útil | Área aproveitável |
| Biodiversidade | Baixa | Alta (refúgio de fauna) |

O fator P = 0,25 do RUSLE para cordões de vegetação bem posicionados reduz a perda de solo estimada em até 75% em comparação com solo descoberto.

---

## Fundamentação Técnica

### RUSLE (Revised Universal Soil Loss Equation)

```
A = R × K × LS × C × P
```

| Fator | Descrição | Padrão |
|-------|-----------|--------|
| **R** | Erosividade da chuva (MJ·mm·ha⁻¹·h⁻¹·ano⁻¹) | 7500 |
| **K** | Erodibilidade do solo (t·h·MJ⁻¹·mm⁻¹) | 0,012 |
| **C** | Cobertura e manejo | 0,15 |
| **P** | Práticas conservacionistas | 0,25 |
| **LS** | Fator topográfico (calculado do MDT) | — |

### Fator LS — Horn (1981) + O'Callaghan & Mark (1984)

- **Declividade**: Kernel 3×3 de Horn (1981) sobre o MDT
- **Comprimento de rampa (λ)**: Derivado da acumulação de fluxo D8
- **Equação**: `LS = (λ/22,13)^0,5 × (0,065 + 0,045·s + 0,0065·s²)`

### Espaçamento de Lombardi Neto

```
IV = a + b × d
EH = IV / (d / 100)
EH_veg = EH × 0,70
```

Onde `d` = declividade média da zona (%), `a` e `b` = coeficientes do tipo de solo (Latossolo: a=1,5, b=1,0).

A redução de 30% (`× 0,70`) para cordões de vegetação em relação a terraços físicos segue a literatura conservacionista (Bertoni & Lombardi Neto, 2014).

### Classificação de Zonas

| Zona | Declividade | Risco |
|------|------------|-------|
| Z1 | 0–3% | Muito baixo |
| Z2 | 3–8% | Baixo |
| Z3 | 8–13% | Moderado |
| Z4 | 13–20% | Alto |
| Z5 | > 20% | Muito alto |

### Detecção de Talvegues — Algoritmo D8

1. Direção de fluxo D8 (O'Callaghan & Mark, 1984) em NumPy puro
2. Acumulação de fluxo convertida para hectares
3. Limiar configurável (padrão: 1,5 ha)
4. **Splitting em confluências**: segmentos entre nós da rede hidrológica
5. Suavização cúbica (spline) para compatibilidade com autopiloto

---

## Instalação

### Via arquivo ZIP

1. Baixe o arquivo `.zip` da [Release mais recente](../../releases/latest)
2. No QGIS: `Complementos` → `Gerenciar e Instalar Complementos` → `Instalar a partir de ZIP`
3. Selecione o arquivo `.zip` baixado
4. O plugin aparecerá na Caixa de Ferramentas de Processamento

### Requisitos

- QGIS ≥ 3.28
- Python ≥ 3.10
- GDAL/OGR (incluído no QGIS)
- NumPy, SciPy (incluídos no QGIS)

---

## Uso

### Dados de Entrada

| Parâmetro | Descrição |
|-----------|-----------|
| **MDT (raster)** | Modelo Digital de Terreno (GeoTIFF). Aceita CRS projetado (UTM) ou geográfico (SIRGAS 2000). O MDT deve cobrir área maior que os talhões para capturar a dinâmica de contribuição hídrica. |
| **Limite dos talhões (vetor)** | Polígono(s) dos talhões em GeoPackage ou Shapefile. Campos `talhao` e `fazenda` opcionais. |

### Parâmetros Configuráveis

| Parâmetro | Padrão | Descrição |
|-----------|--------|-----------|
| Fator R | 7500 | Erosividade da chuva |
| Fator K | 0,012 | Erodibilidade do solo |
| Fator C | 0,15 | Cobertura e manejo |
| Fator P | 0,25 | Práticas conservacionistas |
| Tipo de solo | Latossolo | Coeficientes de Lombardi Neto |
| Limiar de fluxo | 1,5 ha | Área mínima para definir talvegue |
| Cenário | Conservador | Zonas e riscos incluídos |

### Saídas

```
📂 saida/
├── 📄 resultado.gpkg          # GeoPackage com 4 camadas
│   ├── cordoes_vegetacao       # Cordões suavizados (3D LineString)
│   ├── talvegues_linhas_orientacao  # Talvegues (3D LineString)
│   ├── talvegues_faixa_cobertura    # Buffer de cobertura (3D MultiPolygon)
│   └── limite_talhao           # Limite com atributos RUSLE
├── 📂 mapas_png/              # 10 mapas em 250 DPI
│   ├── 01_mdt.png
│   ├── 02_declividade.png
│   ├── 03_zonas.png
│   ├── 04_rusle_sem_pratica.png
│   ├── 05_rusle_com_pratica.png
│   ├── 06_cordoes.png
│   ├── 07_talvegues.png
│   ├── 08_cenario_completo.png
│   ├── 09_perfil_longitudinal.png
│   └── 10_resumo.png
├── 📄 declividade_pct.tif     # Declividade em percentual
└── 📄 flow_accumulation_ha.tif # Acumulação de fluxo em hectares
```

### Atributos do GeoPackage

**Cordões de vegetação:**
- `zona`, `decliv_media_pct`, `IV_m`, `EH_m`, `EH_veg_m`, `elevacao_m`, `comprimento_m`

**Talvegues:**
- `comprimento_m`, `risco`, `acc_max_ha`

**Limite do talhão:**
- `area_ha`, `talhao`, `fazenda`, `R`, `K`, `C`, `P`, `LS_medio`, `A_media_t_ha_ano`

---

## Validação — Estudo de Caso: Talhão 1305

O plugin foi validado com uma **auditoria técnica independente** no Talhão 1305 (Fazenda Sávio, Alto Garças–MT, 276 ha de Latossolo Vermelho sob grãos).

### Resultados da Auditoria

| Item | Plugin | Auditoria | Status |
|------|--------|-----------|--------|
| Área do talhão | 276,08 ha | 276,11 ha | ✅ |
| Declividade média | 4,85% | 4,85% (Horn 3×3) | ✅ |
| Zonas Z1/Z2/Z3 | 18%/71%/11% | 18%/70,7%/11,1% | ✅ |
| Cordões de vegetação | 28 | 28 | ✅ |
| Talvegues (D8) | 74 | 68–73* | ✅ |
| RUSLE média | 4,42 t/ha/ano | Consistente | ✅ |
| Tolerância (< 12 t/ha/ano) | 94,3% da área | Confirmado | ✅ |

*\*Variação por diferença de grid (5,007 m vs 5,0 m exato); algoritmo verificado.*

### Eficácia dos Cordões

- **Sem prática conservacionista**: 50% da área acima da tolerância de 12 t/ha/ano
- **Com cordões (P=0,25)**: apenas 5,7% acima da tolerância
- **Redução efetiva**: ~75% na perda de solo estimada

**Parecer da auditoria**: Resultados **CONFIÁVEIS e APLICÁVEIS** em campo, com riscos mitigáveis conforme os dados indicam.

---

## Arquitetura do Plugin

```
rusle_conservacionista/
├── __init__.py                    # Registro do plugin
├── rusle_conservacionista.py      # Ponto de entrada
├── rusle_dialog.py                # Interface gráfica
├── metadata.txt                   # Metadados QGIS
├── resources/
│   └── icon.png
└── processing/
    ├── algorithm.py               # Algoritmo principal (QgsProcessingAlgorithm)
    ├── mdt_processor.py           # Preparação do MDT (reprojeção UTM automática)
    ├── slope_calculator.py        # Cálculo de declividade (Horn, 1981)
    ├── zone_classifier.py         # Classificação Z1–Z5
    ├── flow_d8.py                 # Direção e acumulação D8 (NumPy puro)
    ├── contour_generator.py       # Geração de cordões (Lombardi Neto + spline)
    ├── talvegue_extractor.py      # Extração de talvegues (confluence-splitting)
    ├── rusle_calculator.py        # Cálculo RUSLE com 5 cenários
    ├── map_renderer.py            # Renderização de 10 mapas (250 DPI)
    └── provider.py                # Registro no Processing Framework
```

### Pipeline de Processamento

1. **Preparação do MDT** → Detecta CRS geográfico e reprojeta para UTM automaticamente
2. **Declividade** → Horn (1981) kernel 3×3 sobre o MDT completo
3. **Zonas** → Classificação por breakpoints de declividade
4. **Fluxo D8** → Direção e acumulação de fluxo em NumPy puro
5. **Cordões** → Contornos no MDT mascarado pelo limite → clip por zona → mais longo por elevação
6. **Talvegues** → Headwaters → trace D8 → split em confluências → suavização
7. **RUSLE** → Cálculo pixel-a-pixel com todos os fatores
8. **GeoPackage** → 4 camadas com atributos técnicos completos
9. **Mapas** → 10 cartas temáticas em 250 DPI

> **Princípio-chave**: O MDT/declividade/fluxo são calculados UMA VEZ sobre o raster completo; o loop por talhão usa a mesma base, garantindo consistência hidrológica.

---

## Cenários Conservacionistas

| Cenário | Zonas Incluídas | Descrição |
|---------|----------------|-----------|
| Conservador | Z2, Z3 | Apenas zonas de risco moderado a alto |
| Moderado | Z1, Z2, Z3 | Inclui áreas planas |
| Agressivo | Z1, Z2, Z3, Z4 | Inclui áreas íngremes |
| Máximo | Z1, Z2, Z3, Z4, Z5 | Cobertura total |
| Personalizado | Configurável | Seleção manual de zonas e riscos |

---

## Referências

- **Bertoni, J.; Lombardi Neto, F.** (2014). *Conservação do Solo*. 9ª ed. São Paulo: Ícone.
- **Horn, B. K. P.** (1981). Hill shading and the reflectance map. *Proceedings of the IEEE*, 69(1), 14–47.
- **O'Callaghan, J. F.; Mark, D. M.** (1984). The extraction of drainage networks from digital elevation data. *Computer Vision, Graphics, and Image Processing*, 28(3), 323–344.
- **Renard, K. G. et al.** (1997). Predicting soil erosion by water: A guide to conservation planning with the RUSLE. *USDA Agriculture Handbook*, 703.
- **Wischmeier, W. H.; Smith, D. D.** (1978). Predicting rainfall erosion losses — A guide to conservation planning. *USDA Agriculture Handbook*, 537.

---

## Citação

Se você utilizar este plugin em pesquisa científica, por favor cite:

```bibtex
@software{ribeiro_rusle_conservacionista_2026,
  author       = {Ribeiro, Jonemarcio G.},
  title        = {{RUSLE Conservacionista}: Planejamento de conservação de solo
                  com cordões de vegetação permanente — Plugin QGIS},
  year         = {2026},
  publisher    = {GitHub},
  url          = {https://github.com/jonemarcio/rusle-conservacionista}
}
```

---

## Licença

Este projeto é licenciado sob a [GNU General Public License v3.0](LICENSE).

---

## Autor

**Jonemarcio G. Ribeiro**
Superintendente de Agricultura Digital — ATTO Sementes (Grupo ATTO)
Alto Garças, Mato Grosso, Brasil
📧 jonemarcio.gomes@attosementes.com.br
