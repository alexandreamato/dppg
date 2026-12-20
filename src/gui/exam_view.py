"""Exam visualization screen - shows PPG charts, parameters, and diagnostic chart."""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional, Callable, Dict, List

from ..db.operations import DatabaseOps
from ..db.schema import Exam, Patient
from ..models import PPGBlock, PPGParameters
from ..analysis import calculate_parameters
from ..exporters import export_csv, export_json
from ..report.templates import CHANNEL_POINT_INFO
from .evolution_view import EvolutionDialog
from .comparison_view import ComparisonDialog
from .widgets import PPGCanvas, DiagnosticChart, ParametersTable, AdvancedAnalysisPanel


class ExamView(ttk.Frame):
    """Exam visualization with 4 PPG charts, parameters table, and diagnostic chart."""

    def __init__(self, parent, db: DatabaseOps, **kwargs):
        super().__init__(parent, **kwargs)
        self.db = db
        self.exam: Optional[Exam] = None
        self.patient: Optional[Patient] = None
        self.blocks: Dict[int, PPGBlock] = {}
        self.params: Dict[int, PPGParameters] = {}
        self._exams: List[Exam] = []

        # Callbacks
        self.on_back: Optional[Callable] = None
        self.on_generate_report: Optional[Callable] = None

        self._build_ui()

    def _build_ui(self):
        # Top bar, in two lines: a long patient name must not push the buttons
        # out of the window.
        top = ttk.Frame(self)
        top.pack(fill=tk.X, padx=10, pady=(5, 0))

        ttk.Button(top, text="< Voltar", command=self._go_back).pack(side=tk.LEFT)
        ttk.Button(top, text="Gerar Laudo", command=self._on_report).pack(side=tk.RIGHT, padx=3)
        self.header_label = ttk.Label(top, text="", font=("Helvetica", 13, "bold"))
        self.header_label.pack(side=tk.LEFT, padx=(20, 10))

        bar = ttk.Frame(self)
        bar.pack(fill=tk.X, padx=10, pady=(4, 5))

        # Exam selector: a patient can have several exams
        ttk.Label(bar, text="Exame:").pack(side=tk.LEFT)
        self.exam_var = tk.StringVar()
        self.exam_combo = ttk.Combobox(bar, textvariable=self.exam_var, width=26,
                                       state="readonly")
        self.exam_combo.pack(side=tk.LEFT, padx=5)
        self.exam_combo.bind("<<ComboboxSelected>>", self._on_exam_selected)
        # Only useful, and only enabled, when there is more than one exam
        self.evolution_btn = ttk.Button(bar, text="Evolução", command=self._show_evolution)
        self.evolution_btn.pack(side=tk.LEFT, padx=3)
        self.compare_btn = ttk.Button(bar, text="Comparar", command=self._show_comparison)
        self.compare_btn.pack(side=tk.LEFT, padx=3)

        ttk.Button(bar, text="Excluir Exame", command=self._delete_exam).pack(side=tk.RIGHT, padx=3)
        ttk.Button(bar, text="JSON", command=self._export_json).pack(side=tk.RIGHT, padx=3)
        ttk.Button(bar, text="CSV", command=self._export_csv).pack(side=tk.RIGHT, padx=3)
        ttk.Label(bar, text="Exportar curvas:").pack(side=tk.RIGHT, padx=(10, 2))

        # Shown only when a channel had to be analysed without device metadata
        self.mode_label = ttk.Label(self, text="", foreground="#b35900",
                                    font=("Helvetica", 10, "bold"))

        # The fixed-height parts are packed first, from the bottom, so that on a
        # small window it is the curves that shrink, not the analysis that is cut.
        self.advanced_panel = AdvancedAnalysisPanel(self, padding=5)
        self.advanced_panel.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=(0, 5))
        bottom = ttk.Frame(self)
        bottom.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=5)

        # Charts grid (2x2)
        self.charts_frame = charts_frame = ttk.Frame(self)
        charts_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        # Grid layout: row0=MIE, row1=MID; col0=s/Tq, col1=c/Tq
        chart_labels = [
            [(0xDF, "MIE s/ Tq"), (0xE0, "MIE c/ Tq")],
            [(0xE1, "MID s/ Tq"), (0xE2, "MID c/ Tq")],
        ]

        self.charts: Dict[int, PPGCanvas] = {}
        for row_idx, row in enumerate(chart_labels):
            for col_idx, (lb, title) in enumerate(row):
                frame = ttk.LabelFrame(charts_frame, text=title, padding=3)
                frame.grid(row=row_idx, column=col_idx, sticky='nsew', padx=3, pady=3)
                canvas = PPGCanvas(frame, height=90)
                canvas.pack(fill=tk.BOTH, expand=True)
                self.charts[lb] = canvas

        charts_frame.columnconfigure(0, weight=1)
        charts_frame.columnconfigure(1, weight=1)
        charts_frame.rowconfigure(0, weight=1)
        charts_frame.rowconfigure(1, weight=1)

        # Bottom area: params table + diagnostic chart
        # Parameters table
        params_frame = ttk.LabelFrame(bottom, text="Parâmetros", padding=5)
        params_frame.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(0, 5))
        self.params_table = ParametersTable(params_frame)
        self.params_table.pack(fill=tk.BOTH, expand=True)

        # Diagnostic chart
        diag_frame = ttk.LabelFrame(bottom, text="Diagnóstico Vo% × To(s)", padding=5)
        diag_frame.pack(side=tk.RIGHT, padx=(5, 0))
        self.diag_chart = DiagnosticChart(diag_frame, width=260, height=185)
        self.diag_chart.pack()

    @staticmethod
    def _exam_title(exam: Exam) -> str:
        n = len(exam.channels)
        return f"{exam.exam_date.strftime('%d/%m/%Y')} - {n} {'canal' if n == 1 else 'canais'}"

    def load_exam(self, exam: Exam, patient: Patient):
        """Load an exam and display all channels."""
        self.exam = exam
        self.patient = patient
        self.blocks.clear()
        self.params.clear()

        self.header_label.config(text=patient.full_name)

        # Exam selector (most recent first). Titles carry the position so that
        # two exams on the same day stay distinguishable.
        self._exams = self.db.list_exams(patient.id)
        titles = [f"{self._exam_title(e)} ({len(self._exams) - i}º)"
                  for i, e in enumerate(self._exams)]
        self.exam_combo['values'] = titles
        several = tk.NORMAL if len(self._exams) > 1 else tk.DISABLED
        self.evolution_btn.config(state=several)
        self.compare_btn.config(state=several)
        for i, e in enumerate(self._exams):
            if e.id == exam.id:
                self.exam_combo.current(i)
                break

        # Load channels
        unanalysed = []
        software_only = []
        for ch in exam.channels:
            block = self.db.channel_to_block(ch)
            self.blocks[ch.label_byte] = block
            p = calculate_parameters(block)
            if p:
                self.params[ch.label_byte] = p
                if not p.hardware_assisted:
                    software_only.append(block.label_desc)
            else:
                unanalysed.append(block.label_desc)

        notes = []
        if software_only:
            notes.append("Sem metadados utilizáveis do aparelho (modo somente software, menor "
                         "concordância com o laudo do aparelho): " + ", ".join(software_only))
        if unanalysed:
            notes.append("Sinal sem resposta mensurável, parâmetros não calculados: "
                         + ", ".join(unanalysed))
        if notes:
            self.mode_label.config(text="  |  ".join(notes))
            self.mode_label.pack(fill=tk.X, padx=12, before=self.charts_frame)
        else:
            self.mode_label.pack_forget()

        # Set block data on each chart canvas — actual rendering happens
        # on <Configure> once tkinter assigns the real canvas size.
        for lb, canvas in self.charts.items():
            if lb in self.blocks:
                canvas.plot_block(self.blocks[lb], self.params.get(lb))
            else:
                canvas.clear()

        # Update parameters table
        self.params_table.update_params(self.params)

        # Update diagnostic chart
        points = []
        labels_order = [(0xDF, "MIE"), (0xE1, "MID"), (0xE0, "MIE Tq"), (0xE2, "MID Tq")]
        for lb, lbl in labels_order:
            p = self.params.get(lb)
            if p:
                number, color = CHANNEL_POINT_INFO[lb]
                points.append((p.To, p.Vo, lbl, number, color))
        self.diag_chart.draw(points)

        # Update advanced analysis panel
        self.advanced_panel.update_analysis(self.params)

    def _show_evolution(self):
        if self.patient:
            EvolutionDialog(self, self.db, self.patient)

    def _show_comparison(self):
        if self.patient and len(self._exams) > 1:
            ComparisonDialog(self, self.db, self.patient, self.exam)

    def _on_exam_selected(self, _event=None):
        idx = self.exam_combo.current()
        if 0 <= idx < len(self._exams) and self._exams[idx].id != self.exam.id:
            self.load_exam(self._exams[idx], self.patient)

    def _delete_exam(self):
        if not self.exam:
            return
        if not messagebox.askyesno(
                "Excluir exame",
                f"Excluir o exame de {self.exam.exam_date.strftime('%d/%m/%Y')} "
                f"de {self.patient.full_name}?\n\n"
                "As curvas e o texto do laudo serão apagados. Não há como desfazer.",
                icon="warning", parent=self):
            return
        try:
            self.db.delete_exam(self.exam.id)
        except Exception as e:
            messagebox.showerror("Erro", f"O exame não foi excluído:\n{e}", parent=self)
            return
        remaining = self.db.list_exams(self.patient.id)
        if remaining:
            self.load_exam(remaining[0], self.patient)
        else:
            self._go_back()

    def _go_back(self):
        if self.on_back:
            self.on_back()

    def _on_report(self):
        if self.on_generate_report and self.exam:
            self.on_generate_report(self.exam)

    def _blocks_in_order(self) -> List[PPGBlock]:
        order = [0xDF, 0xE0, 0xE1, 0xE2]
        known = [self.blocks[lb] for lb in order if lb in self.blocks]
        others = [b for lb, b in sorted(self.blocks.items()) if lb not in order]
        return known + others

    def _export_csv(self):
        self._export(export_csv, "csv", "CSV")

    def _export_json(self):
        self._export(export_json, "json", "JSON")

    def _export(self, exporter, ext: str, name: str):
        if not self.blocks:
            messagebox.showinfo("Sem dados", "Este exame não tem curvas para exportar.",
                                parent=self)
            return
        filepath = filedialog.asksaveasfilename(
            defaultextension=f".{ext}", filetypes=[(name, f"*.{ext}")],
            initialfile=f"exam_{self.exam.id}.{ext}", parent=self)
        if filepath:
            try:
                exporter(self._blocks_in_order(), filename=filepath)
                messagebox.showinfo("Exportado", f"{name} salvo em {filepath}", parent=self)
            except Exception as e:
                messagebox.showerror("Erro", str(e), parent=self)
