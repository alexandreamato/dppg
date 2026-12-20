"""Two exams of the same patient side by side: curves overlaid, table, PDF."""

import re
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Dict, List, Optional

import numpy as np

from ..analysis import calculate_parameters
from ..comparison import CHANNELS, MODE_NOTE, RULE_NOTE, compare
from ..config import ADC_TO_PPG_FACTOR, ESTIMATED_SAMPLING_RATE, RESEARCH_NOTICE_SHORT
from ..db.operations import DatabaseOps
from ..db.schema import Exam, Patient
from ..models import PPGBlock, PPGParameters
from ..report import printing
from ..report.comparison_pdf import generate_comparison_pdf
from .report_editor import print_document

BEFORE_COLOR = "#777777"
AFTER_COLOR = "#cc0000"


class OverlayCanvas(tk.Canvas):
    """The same measurement site in two exams, aligned at the peak."""

    def __init__(self, parent, **kwargs):
        kwargs.setdefault("bg", "white")
        kwargs.setdefault("height", 120)
        super().__init__(parent, **kwargs)
        self._curves: List[tuple] = []     # (seconds, %PPG, end index or None, color, dash)
        self.bind("<Configure>", lambda e: self._render())

    def plot(self, before: Optional[PPGBlock], before_params: Optional[PPGParameters],
             after: Optional[PPGBlock], after_params: Optional[PPGParameters]):
        self._curves = []
        for block, params, color, dash in ((before, before_params, BEFORE_COLOR, (4, 3)),
                                           (after, after_params, AFTER_COLOR, None)):
            if block is None or len(block.samples) < 2:
                continue
            samples = np.array(block.samples, dtype=float)
            baseline = params.baseline_value if params else float(np.mean(samples[:5]))
            peak = params.peak_index if params else int(np.argmax(samples))
            seconds = (np.arange(len(samples)) - peak) / ESTIMATED_SAMPLING_RATE
            ppg = (samples - baseline) / ADC_TO_PPG_FACTOR
            end = min(max(params.To_end_index, 0), len(samples) - 1) if params else None
            self._curves.append((seconds, ppg, end, color, dash))
        self._render()

    def _render(self):
        self.delete("all")
        width, height = self.winfo_width(), self.winfo_height()
        left, right, top, bottom = 40, 10, 8, 20
        plot_w, plot_h = width - left - right, height - top - bottom
        if plot_w < 10 or plot_h < 10:
            return
        if not self._curves:
            self.create_text(width / 2, height / 2, text="sem medida", fill="gray")
            return

        t_min = min(c[0][0] for c in self._curves)
        t_max = max(c[0][-1] for c in self._curves)
        y_min = min(-2.0, min(float(c[1].min()) for c in self._curves) - 0.5)
        y_max = max(8.0, max(float(c[1].max()) for c in self._curves) + 0.5)

        def tx(t):
            return left + (t - t_min) / (t_max - t_min) * plot_w

        def vy(v):
            return top + plot_h - (v - y_min) / (y_max - y_min) * plot_h

        self.create_line(left, top, left, top + plot_h, fill="gray")
        self.create_line(left, top + plot_h, left + plot_w, top + plot_h, fill="gray")
        for v in range(int(y_min), int(y_max) + 1, 2):
            self.create_line(left, vy(v), left + plot_w, vy(v), fill="lightgray", dash=(2, 2))
            self.create_text(left - 5, vy(v), anchor="e", text=str(v),
                             font=("Helvetica", 9), fill="gray")
        step = 10 if t_max - t_min > 40 else 5
        for t in range(int(np.ceil(t_min / step)) * step, int(t_max) + 1, step):
            self.create_text(tx(t), top + plot_h + 10, text=f"{t}s",
                             font=("Helvetica", 9), fill="gray")

        for seconds, ppg, end, color, dash in self._curves:
            points = []
            for t, v in zip(seconds, ppg):
                points.extend((tx(t), vy(v)))
            self.create_line(points, fill=color, width=1.5, dash=dash)
            if end is not None:
                x, y, size = tx(seconds[end]), vy(ppg[end]), 5
                self.create_line(x - size, y - size, x + size, y + size, fill=color, width=2)
                self.create_line(x - size, y + size, x + size, y - size, fill=color, width=2)


class ComparisonDialog(tk.Toplevel):
    """Pick two exams of the patient and see what changed between them."""

    def __init__(self, parent, db: DatabaseOps, patient: Patient,
                 current: Optional[Exam] = None):
        super().__init__(parent)
        self.db = db
        self.patient = patient
        self.title(f"Comparar exames - {patient.full_name}")
        self.transient(parent.winfo_toplevel())
        self.geometry("1000x700")

        # Oldest first, so that "before" and "after" read from left to right.
        self._exams: List[Exam] = list(reversed(db.list_exams(patient.id)))
        titles = [f"{e.exam_date.strftime('%d/%m/%Y')} ({i + 1}º)"
                  for i, e in enumerate(self._exams)]
        self._blocks: Dict[int, Dict[int, PPGBlock]] = {}
        self._params: Dict[int, Dict[int, PPGParameters]] = {}

        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)

        top = ttk.Frame(frame)
        top.pack(fill=tk.X)
        tk.Label(top, text="- - -", fg=BEFORE_COLOR,
                 font=("Helvetica", 12, "bold")).pack(side=tk.LEFT)
        ttk.Label(top, text="Antes:").pack(side=tk.LEFT, padx=(2, 4))
        self.before_combo = ttk.Combobox(top, values=titles, width=18, state="readonly")
        self.before_combo.pack(side=tk.LEFT)
        tk.Label(top, text="——", fg=AFTER_COLOR,
                 font=("Helvetica", 12, "bold")).pack(side=tk.LEFT, padx=(20, 0))
        ttk.Label(top, text="Depois:").pack(side=tk.LEFT, padx=(2, 4))
        self.after_combo = ttk.Combobox(top, values=titles, width=18, state="readonly")
        self.after_combo.pack(side=tk.LEFT)
        ttk.Button(top, text="Fechar", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(top, text="Imprimir", command=self._print).pack(side=tk.RIGHT, padx=4)
        ttk.Button(top, text="Salvar PDF", command=self._save_pdf).pack(side=tk.RIGHT)

        # Fixed-height parts first, from the bottom: the curves take the rest.
        ttk.Label(frame, text=RESEARCH_NOTICE_SHORT, foreground="#cc0000",
                  font=("Helvetica", 10, "bold")).pack(side=tk.BOTTOM, pady=(4, 0))
        self.note_label = ttk.Label(frame, text=RULE_NOTE, foreground="gray",
                                    wraplength=960, justify="left")
        self.note_label.pack(side=tk.BOTTOM, anchor="w", pady=(6, 0))
        columns = ["site", "to_before", "to_after", "delta", "vo_before", "vo_after",
                   "grade", "verdict"]
        heads = ["Medida", "To antes", "To depois", "Variação do To", "Vo antes", "Vo depois",
                 "Classificação", "Variação"]
        widths = [90, 80, 80, 130, 80, 80, 180, 190]
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", height=4,
                                 selectmode="none")
        for col, head, width in zip(columns, heads, widths):
            self.tree.heading(col, text=head)
            self.tree.column(col, width=width, anchor="center")
        self.tree.tag_configure("melhora", foreground="#007700")
        self.tree.tag_configure("piora", foreground="#cc0000")
        self.tree.pack(side=tk.BOTTOM, fill=tk.X, pady=(8, 0))

        grid = ttk.Frame(frame)
        grid.pack(fill=tk.BOTH, expand=True, pady=(8, 0))
        self.canvases: Dict[int, OverlayCanvas] = {}
        for i, (lb, title) in enumerate(CHANNELS):
            box = ttk.LabelFrame(grid, text=title, padding=3)
            box.grid(row=i // 2, column=i % 2, sticky="nsew", padx=3, pady=3)
            canvas = OverlayCanvas(box)
            canvas.pack(fill=tk.BOTH, expand=True)
            self.canvases[lb] = canvas
        for i in range(2):
            grid.columnconfigure(i, weight=1)
            grid.rowconfigure(i, weight=1)

        # The exam on screen is the "after"; the one just before it, the "before".
        # When the exam on screen is the first of all, it is the "before".
        last = len(self._exams) - 1
        at = next((i for i, e in enumerate(self._exams)
                   if current is not None and e.id == current.id), last)
        before, after = (at - 1, at) if at > 0 else (0, min(1, last))
        self.before_combo.current(before)
        self.after_combo.current(after)
        self.before_combo.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.after_combo.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.bind("<Escape>", lambda e: self.destroy())
        self.refresh()
        # Modal: an exam deleted on the screen behind would leave this one
        # holding a record that no longer exists.
        try:
            self.grab_set()
        except tk.TclError:
            pass                     # window not on screen yet (tests)

    # -- data ---------------------------------------------------------------

    def _load(self, exam: Exam):
        if exam.id not in self._blocks:
            blocks = {ch.label_byte: self.db.channel_to_block(ch) for ch in exam.channels}
            self._blocks[exam.id] = blocks
            self._params[exam.id] = {lb: p for lb, b in blocks.items()
                                     if (p := calculate_parameters(b))}
        return self._blocks[exam.id], self._params[exam.id]

    @property
    def before_exam(self) -> Exam:
        return self._exams[self.before_combo.current()]

    @property
    def after_exam(self) -> Exam:
        return self._exams[self.after_combo.current()]

    def _titles(self):
        """Date of each side; with the position when both are on the same day."""
        before, after = self.before_exam, self.after_exam
        if before.exam_date != after.exam_date:
            return None, None
        return self.before_combo.get(), self.after_combo.get()

    def refresh(self):
        # "Before" is always the earlier exam: the other way round, an
        # improvement would be reported as a worsening.
        if self.before_combo.current() > self.after_combo.current():
            before, after = self.after_combo.current(), self.before_combo.current()
            self.before_combo.current(before)
            self.after_combo.current(after)
        self.tree.delete(*self.tree.get_children())
        if self.before_exam.id == self.after_exam.id:
            for canvas in self.canvases.values():
                canvas.plot(None, None, None, None)
            self.changes = []
            self.note_label.config(text="Escolha dois exames diferentes em Antes e Depois.")
            return
        before_blocks, before_params = self._load(self.before_exam)
        after_blocks, after_params = self._load(self.after_exam)
        for lb, canvas in self.canvases.items():
            canvas.plot(before_blocks.get(lb), before_params.get(lb),
                        after_blocks.get(lb), after_params.get(lb))

        self.changes = compare(before_params, after_params, before_blocks, after_blocks)
        software = any(ch.software_mode for ch in self.changes)
        self.note_label.config(text=RULE_NOTE + ("\n" + MODE_NOTE if software else ""))

        def value(p, attr, unit):
            return "—" if p is None else f"{getattr(p, attr):.1f}{unit}"

        for ch in self.changes:
            delta = "—"
            if ch.delta_to is not None:
                delta = f"{ch.delta_to:+.1f} s"
                if ch.delta_to_pct is not None:
                    delta += f" ({ch.delta_to_pct:+.0f}%)"
            if ch.grade_before and ch.grade_after and ch.grade_before != ch.grade_after:
                grade = f"{ch.grade_before} → {ch.grade_after}"
            else:
                grade = ch.grade_after or ch.grade_before or "—"
            self.tree.insert("", "end", tags=(ch.verdict or "",), values=[
                ch.title, value(ch.before, "To", " s"), value(ch.after, "To", " s"), delta,
                value(ch.before, "Vo", "%"), value(ch.after, "Vo", "%"), grade,
                ch.verdict_text])

    # -- output -------------------------------------------------------------

    def _write_pdf(self, filepath: str) -> None:
        settings = self.db.get_all_settings()
        generate_comparison_pdf(
            filepath=filepath,
            patient_name=self.patient.full_name,
            before_date=self.before_exam.exam_date,
            after_date=self.after_exam.exam_date,
            before_blocks=self._load(self.before_exam)[0],
            after_blocks=self._load(self.after_exam)[0],
            clinic_name=settings.get("clinic_name", ""),
            clinic_id=settings.get("clinic_id", ""),
            doctor_name=settings.get("doctor_name", ""),
            doctor_crm=settings.get("doctor_crm", ""),
            report_title=settings.get("report_title", "D-PPG"),
            before_label=self._titles()[0],
            after_label=self._titles()[1],
        )

    def _same_exam(self) -> bool:
        if self.before_exam.id != self.after_exam.id:
            return False
        messagebox.showinfo("Comparar exames",
                            "Escolha dois exames diferentes em Antes e Depois.", parent=self)
        return True

    def _save_pdf(self):
        if self._same_exam():
            return
        safe_name = re.sub(r"[^\w\-]+", "_", self.patient.last_name, flags=re.UNICODE).strip("_")
        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")], parent=self,
            initialfile=(f"comparacao_{safe_name or 'paciente'}_"
                         f"{self.before_exam.exam_date.strftime('%Y%m%d')}"
                         f"-{self.before_combo.current() + 1}_"
                         f"{self.after_exam.exam_date.strftime('%Y%m%d')}"
                         f"-{self.after_combo.current() + 1}.pdf"))
        if not filepath:
            return
        try:
            self._write_pdf(filepath)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao gerar PDF:\n{e}", parent=self)
            return
        if messagebox.askyesno("PDF gerado", f"Comparação salva em:\n{filepath}\n\nAbrir agora?",
                               parent=self):
            try:
                printing.open_file(filepath)
            except Exception as e:
                messagebox.showerror("Erro", f"Não foi possível abrir o PDF:\n{e}", parent=self)

    def _print(self):
        if self._same_exam():
            return
        print_document(self, self._write_pdf, noun="comparação", title="Imprimir comparação")
