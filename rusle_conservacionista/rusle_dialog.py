from qgis.PyQt.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QWidget, QFormLayout,
    QDoubleSpinBox, QComboBox, QCheckBox, QPushButton, QProgressBar,
    QTextEdit, QMessageBox, QGroupBox, QLabel, QFrame, QSizePolicy,
    QButtonGroup
)
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.gui import QgsMapLayerComboBox, QgsFileWidget, QgsCollapsibleGroupBox
from qgis.core import QgsMapLayerProxyModel, QgsProcessingFeedback
import processing


class DialogFeedback(QgsProcessingFeedback):
    def __init__(self, progress_bar, log_box):
        super().__init__()
        self.progress_bar = progress_bar
        self.log_box = log_box

    def setProgress(self, progress):
        self.progress_bar.setValue(int(progress))

    def pushInfo(self, info):
        self.log_box.append(info)

    def pushWarning(self, warning):
        self.log_box.append(f"[AVISO] {warning}")

    def reportError(self, error, fatalError=False):
        self.log_box.append(f"[ERRO] {error}")


# --- Dados regionais padrão ---
SOIL_PRESETS = {
    0: {"label": "A — Latossolo Vermelho / Roxo", "a": 1.5, "b": 1.0, "K": 0.012},
    1: {"label": "B — Argissolo / Cambissolo",    "a": 1.0, "b": 0.8, "K": 0.020},
    2: {"label": "C — Neossolo / Gleissolo",       "a": 0.5, "b": 0.6, "K": 0.030},
}

SCENARIO_DESC = {
    "min":  "Intervenção mínima: cordões apenas nas zonas de maior declividade (Z3–Z4).\n"
            "Menor perda de área produtiva, proteção focada nos pontos críticos.",
    "opt":  "Equilíbrio entre proteção e produção: cordões em todas as zonas (Z1–Z4)\n"
            "com drenagem apenas nos talvegues de alto risco. Recomendado ★",
    "full": "Proteção máxima: cordões em todas as zonas + drenagem em todos os\n"
            "níveis de risco (alto, moderado, baixo).",
}


class RusleDialog(QDialog):
    def __init__(self, iface, parent=None):
        super().__init__(parent or iface.mainWindow())
        self.iface = iface
        self.setWindowTitle("RUSLE Conservacionista — Cordões e Canais Vegetados")
        self.resize(580, 620)
        self._selected_scenario = "opt"  # padrão
        self._build_ui()

    # ------------------------------------------------------------------ #
    #  CONSTRUÇÃO DA INTERFACE  (página única, sem abas)                  #
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        main = QVBoxLayout(self)
        main.setSpacing(10)

        # ═══ TÍTULO ═══
        title = QLabel("Planejamento de Conservação de Solo")
        title.setAlignment(Qt.AlignCenter)
        font_title = QFont()
        font_title.setPointSize(13)
        font_title.setBold(True)
        title.setFont(font_title)
        main.addWidget(title)

        # ═══ SEÇÃO 1: DADOS DE ENTRADA ═══
        gb_input = QGroupBox("Dados de Entrada")
        f_in = QFormLayout(gb_input)
        f_in.setLabelAlignment(Qt.AlignRight)

        self.cb_mdt = QgsMapLayerComboBox()
        self.cb_mdt.setFilters(QgsMapLayerProxyModel.RasterLayer)
        self.cb_boundary = QgsMapLayerComboBox()
        self.cb_boundary.setFilters(QgsMapLayerProxyModel.PolygonLayer)
        self.fw_outdir = QgsFileWidget()
        self.fw_outdir.setStorageMode(QgsFileWidget.GetDirectory)

        f_in.addRow("MDT (com área de contribuição):", self.cb_mdt)
        f_in.addRow("Limite dos talhões:", self.cb_boundary)
        f_in.addRow("Pasta de saída:", self.fw_outdir)
        main.addWidget(gb_input)

        # ═══ SEÇÃO 2: TIPO DE SOLO ═══
        gb_soil = QGroupBox("Tipo de Solo")
        f_soil = QFormLayout(gb_soil)
        f_soil.setLabelAlignment(Qt.AlignRight)

        self.cb_soil = QComboBox()
        for idx, info in SOIL_PRESETS.items():
            self.cb_soil.addItem(info["label"])
        self.cb_soil.setCurrentIndex(0)
        self.cb_soil.currentIndexChanged.connect(self._on_soil_changed)
        f_soil.addRow("Grupo (Lombardi Neto):", self.cb_soil)
        main.addWidget(gb_soil)

        # ═══ SEÇÃO 3: CENÁRIO ═══
        gb_scen = QGroupBox("Cenário de Conservação")
        v_scen = QVBoxLayout(gb_scen)

        # Botões de cenário
        h_btns = QHBoxLayout()
        self.btn_min  = QPushButton("Mínimo")
        self.btn_opt  = QPushButton("Otimizado ★")
        self.btn_full = QPushButton("Completo")

        for btn in (self.btn_min, self.btn_opt, self.btn_full):
            btn.setCheckable(True)
            btn.setMinimumHeight(36)
            btn.setCursor(Qt.PointingHandCursor)
            h_btns.addWidget(btn)

        self.btn_opt.setChecked(True)
        self._scenario_btns = {"min": self.btn_min, "opt": self.btn_opt, "full": self.btn_full}

        self.btn_min.clicked.connect(lambda: self._select_scenario("min"))
        self.btn_opt.clicked.connect(lambda: self._select_scenario("opt"))
        self.btn_full.clicked.connect(lambda: self._select_scenario("full"))
        v_scen.addLayout(h_btns)

        # Descrição do cenário selecionado
        self.lbl_scen_desc = QLabel(SCENARIO_DESC["opt"])
        self.lbl_scen_desc.setWordWrap(True)
        self.lbl_scen_desc.setStyleSheet("color: #555; padding: 4px 8px;")
        v_scen.addWidget(self.lbl_scen_desc)

        main.addWidget(gb_scen)

        # ═══ SEÇÃO 4: PARÂMETROS AVANÇADOS (colapsável, fechada por padrão) ═══
        self.gb_adv = QgsCollapsibleGroupBox("Parâmetros Avançados")
        self.gb_adv.setCollapsed(True)
        f_adv = QFormLayout(self.gb_adv)
        f_adv.setLabelAlignment(Qt.AlignRight)

        # RUSLE
        self.sp_r = QDoubleSpinBox(); self.sp_r.setRange(3000, 15000); self.sp_r.setValue(7500); self.sp_r.setDecimals(1)
        self.sp_k = QDoubleSpinBox(); self.sp_k.setRange(0.001, 0.100); self.sp_k.setValue(0.012); self.sp_k.setDecimals(4); self.sp_k.setSingleStep(0.001)
        self.sp_c = QDoubleSpinBox(); self.sp_c.setRange(0.01, 1.00); self.sp_c.setValue(0.15); self.sp_c.setDecimals(3); self.sp_c.setSingleStep(0.01)
        self.sp_tol = QDoubleSpinBox(); self.sp_tol.setRange(2.0, 20.0); self.sp_tol.setValue(10.0)

        f_adv.addRow("R — Erosividade (MJ·mm/ha·h·ano):", self.sp_r)
        f_adv.addRow("K — Erodibilidade (t·h/MJ·mm):", self.sp_k)
        f_adv.addRow("C — Cobertura/Manejo:", self.sp_c)
        f_adv.addRow("Tolerância (t/ha·ano):", self.sp_tol)

        # Separador visual
        sep = QFrame(); sep.setFrameShape(QFrame.HLine); sep.setFrameShadow(QFrame.Sunken)
        f_adv.addRow(sep)

        # Projeto de conservação
        self.sp_cord_w = QDoubleSpinBox(); self.sp_cord_w.setRange(2, 50); self.sp_cord_w.setValue(10.0)
        self.cb_species = QComboBox()
        self.cb_species.addItems([
            "Brachiaria brizantha cv. Marandu",
            "Brachiaria decumbens",
            "Panicum maximum cv. Massai",
            "Outro"
        ])
        self.sp_flow_th = QDoubleSpinBox(); self.sp_flow_th.setRange(0.5, 50.0); self.sp_flow_th.setValue(2.0)
        self.sp_w_high = QDoubleSpinBox(); self.sp_w_high.setRange(5, 100); self.sp_w_high.setValue(30.0)
        self.sp_w_mod  = QDoubleSpinBox(); self.sp_w_mod.setRange(5, 100);  self.sp_w_mod.setValue(20.0)
        self.sp_w_low  = QDoubleSpinBox(); self.sp_w_low.setRange(5, 100);  self.sp_w_low.setValue(10.0)

        f_adv.addRow("Largura dos cordões (m):", self.sp_cord_w)
        f_adv.addRow("Espécie vegetal:", self.cb_species)
        f_adv.addRow("Limiar mínimo de fluxo (ha):", self.sp_flow_th)
        f_adv.addRow("Faixa talvegue alto risco (m):", self.sp_w_high)
        f_adv.addRow("Faixa talvegue moderado (m):", self.sp_w_mod)
        f_adv.addRow("Faixa talvegue baixo risco (m):", self.sp_w_low)

        main.addWidget(self.gb_adv)

        # ═══ PROGRESSO E LOG ═══
        self.progress = QProgressBar()
        self.progress.setTextVisible(True)
        self.log = QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(100)
        self.log.setPlaceholderText("O log de processamento aparecerá aqui...")
        main.addWidget(self.progress)
        main.addWidget(self.log)

        # ═══ BOTÕES DE AÇÃO ═══
        h_act = QHBoxLayout()
        h_act.addStretch()
        self.btn_run = QPushButton("  Executar Planejamento  ")
        self.btn_run.setMinimumHeight(38)
        font_run = QFont(); font_run.setBold(True)
        self.btn_run.setFont(font_run)
        self.btn_run.setCursor(Qt.PointingHandCursor)
        self.btn_run.clicked.connect(self._execute)

        btn_close = QPushButton("Fechar")
        btn_close.setMinimumHeight(38)
        btn_close.clicked.connect(self.close)

        h_act.addWidget(self.btn_run)
        h_act.addWidget(btn_close)
        main.addLayout(h_act)

        # Estilo dos botões de cenário
        self._update_scenario_style()

    # ------------------------------------------------------------------ #
    #  LÓGICA DE CENÁRIO E SOLO                                          #
    # ------------------------------------------------------------------ #
    def _select_scenario(self, mode):
        self._selected_scenario = mode
        for key, btn in self._scenario_btns.items():
            btn.setChecked(key == mode)
        self.lbl_scen_desc.setText(SCENARIO_DESC[mode])
        self._update_scenario_style()

    def _update_scenario_style(self):
        STYLE_ON  = "QPushButton { background-color: #2b7a3e; color: white; border-radius: 4px; font-weight: bold; }"
        STYLE_OFF = "QPushButton { background-color: #e0e0e0; color: #333; border-radius: 4px; }"
        for key, btn in self._scenario_btns.items():
            btn.setStyleSheet(STYLE_ON if btn.isChecked() else STYLE_OFF)

    def _on_soil_changed(self, index):
        preset = SOIL_PRESETS.get(index, SOIL_PRESETS[0])
        self.sp_k.setValue(preset["K"])

    def _get_scenario_params(self):
        """Retorna (zones_list, risks_list) conforme cenário selecionado."""
        sc = self._selected_scenario
        if sc == "min":
            return [3, 4], ["Alto"]
        elif sc == "opt":
            return [1, 2, 3, 4], ["Alto"]
        elif sc == "full":
            return [1, 2, 3, 4], ["Alto", "Moderado", "Baixo"]
        # fallback
        return [1, 2, 3, 4], ["Alto"]

    # ------------------------------------------------------------------ #
    #  EXECUÇÃO                                                          #
    # ------------------------------------------------------------------ #
    def _execute(self):
        outdir = self.fw_outdir.filePath()
        if not self.cb_mdt.currentLayer() or not self.cb_boundary.currentLayer() or not outdir:
            QMessageBox.warning(
                self, "Campos obrigatórios",
                "Selecione o MDT, o limite do talhão e a pasta de saída."
            )
            return

        zones, risks = self._get_scenario_params()

        params = {
            'INPUT_MDT': self.cb_mdt.currentLayer(),
            'INPUT_BOUNDARY': self.cb_boundary.currentLayer(),
            'OUTPUT_DIR': outdir,
            'PARAM_R': self.sp_r.value(),
            'PARAM_K': self.sp_k.value(),
            'PARAM_C': self.sp_c.value(),
            'PARAM_SOIL_GROUP': self.cb_soil.currentIndex(),
            'PARAM_CORD_WIDTH': self.sp_cord_w.value(),
            'PARAM_SPECIES': self.cb_species.currentText(),
            'PARAM_FLOW_THRESHOLD': self.sp_flow_th.value(),
            'PARAM_WIDTH_HIGH': self.sp_w_high.value(),
            'PARAM_WIDTH_MOD': self.sp_w_mod.value(),
            'PARAM_WIDTH_LOW': self.sp_w_low.value(),
            'PARAM_SCENARIO_ZONES': ",".join(map(str, zones)),
            'PARAM_SCENARIO_RISKS': ",".join(risks),
        }

        self.log.clear()
        self.btn_run.setEnabled(False)
        fb = DialogFeedback(self.progress, self.log)
        try:
            processing.run("rusle_conservacionista:planejamento", params, feedback=fb)
            QMessageBox.information(
                self, "Concluído",
                f"Processamento finalizado!\n\n"
                f"Cenário: {self._selected_scenario.upper()}\n"
                f"Arquivos salvos em:\n{outdir}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Erro", str(e))
        finally:
            self.btn_run.setEnabled(True)
