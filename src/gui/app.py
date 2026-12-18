"""Main application window with navigation between screens."""

import sys
import traceback
import tkinter as tk
from tkinter import ttk, messagebox
from typing import Optional, Dict

from .. import __version__
from ..db.operations import DatabaseOps
from ..db.schema import Patient, Exam
from ..models import PPGBlock
from ..analysis import calculate_parameters
from .patient_list import PatientListView
from .capture_view import CaptureView
from .exam_view import ExamView
from .report_editor import ReportEditorView
from .settings_view import SettingsDialog
from ..config import RESEARCH_NOTICE, RESEARCH_NOTICE_SHORT, AFFILIATION_NOTICE

APP_VERSION = __version__
AUTHOR_NAME = "Dr. Alexandre Amato"


class DPPGManagerApp:
    """Main application class for D-PPG Manager."""

    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f"D-PPG Manager - Vasoquant 1000 - {AUTHOR_NAME} - {RESEARCH_NOTICE_SHORT}")
        self.root.geometry("1050x780")

        # The packaged app has no console: without this, an unexpected error in
        # a button handler would vanish and the button would just "do nothing".
        self.root.report_callback_exception = self._report_error
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        self.db = DatabaseOps()

        # Menu bar
        self._build_menu()

        # Faixa fixa no topo: fica visível em todas as telas, não só no Sobre.
        tk.Label(self.root, text=f"{RESEARCH_NOTICE_SHORT} — {RESEARCH_NOTICE}",
                 bg="#fff3cd", fg="#8a1c1c", font=("Helvetica", 11, "bold"),
                 wraplength=1000, justify="center", padx=8, pady=6).pack(fill=tk.X)

        # Container for switching views
        self.container = ttk.Frame(self.root)
        self.container.pack(fill=tk.BOTH, expand=True)

        # Current view
        self._current_view: Optional[ttk.Frame] = None
        self._current_patient: Optional[Patient] = None

        # Show patient list
        self._show_patient_list()

    def _build_menu(self):
        menubar = tk.Menu(self.root)

        edit_menu = tk.Menu(menubar, tearoff=0)
        edit_menu.add_command(label="Configurações", command=self._show_settings)
        menubar.add_cascade(label="Editar", menu=edit_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="Sobre", command=self._show_about)
        menubar.add_cascade(label="Ajuda", menu=help_menu)

        self.root.config(menu=menubar)

    def _report_error(self, exc_type, exc, tb):
        traceback.print_exception(exc_type, exc, tb, file=sys.stderr)
        try:
            self.db.session.rollback()
        except Exception:
            pass
        messagebox.showerror(
            "Erro inesperado",
            f"{exc_type.__name__}: {exc}\n\nA operação não foi concluída.",
            parent=self.root)

    def _on_close(self):
        """Closing the window must not silently discard captured blocks or text."""
        confirm = getattr(self._current_view, "confirm_leave", None)
        if confirm is not None and not confirm():
            return
        self._clear_container()
        self.root.destroy()

    def _clear_container(self):
        if self._current_view:
            self._current_view.destroy()
            self._current_view = None

    # ================================================================
    # Navigation
    # ================================================================

    def _show_patient_list(self):
        self._clear_container()
        view = PatientListView(self.container, self.db)
        view.on_open_patient = self._open_patient_exams
        view.on_capture = self._show_capture
        view.on_settings = self._show_settings
        view.pack(fill=tk.BOTH, expand=True)
        self._current_view = view

    def _open_patient_exams(self, patient: Patient):
        """Show exam list for a patient. If exams exist, show the most recent."""
        self._current_patient = patient
        exams = self.db.list_exams(patient.id)
        if exams:
            self._show_exam_view(exams[0], patient)
        else:
            messagebox.showinfo("Sem exames",
                                f"Paciente {patient.full_name} não tem exames.\n"
                                "Use 'Capturar' para adquirir dados.",
                                parent=self.root)

    def _show_capture(self, patient: Patient = None):
        self._clear_container()
        view = CaptureView(self.container, self.db)
        view.on_back = self._show_patient_list
        view.on_exam_saved = self._open_saved_exam
        if patient:
            view.select_patient(patient)
        view.pack(fill=tk.BOTH, expand=True)
        self._current_view = view

    def _open_saved_exam(self, exam: Exam):
        """After a capture is saved, go straight to the exam just stored."""
        self._show_exam_view(exam, exam.patient)

    def _show_exam_view(self, exam: Exam, patient: Patient):
        self._clear_container()
        view = ExamView(self.container, self.db)
        view.on_back = self._show_patient_list
        view.on_generate_report = lambda e: self._show_report_editor(e, patient)
        view.load_exam(exam, patient)
        view.pack(fill=tk.BOTH, expand=True)
        self._current_view = view

    def _show_report_editor(self, exam: Exam, patient: Patient):
        """Open report editor for an exam."""
        # Load blocks from db
        blocks: Dict[int, PPGBlock] = {}
        for ch in exam.channels:
            block = self.db.channel_to_block(ch)
            blocks[ch.label_byte] = block

        self._clear_container()
        view = ReportEditorView(self.container, self.db)
        view.on_back = lambda: self._show_exam_view(exam, patient)
        view.load_exam(exam, patient, blocks)
        view.pack(fill=tk.BOTH, expand=True)
        self._current_view = view

    def _show_settings(self):
        SettingsDialog(self.root, self.db)

    def _show_about(self):
        about = tk.Toplevel(self.root)
        about.title("Sobre")
        about.resizable(False, False)
        about.transient(self.root)
        about.grab_set()

        frame = ttk.Frame(about, padding=20)
        frame.pack()

        ttk.Label(frame, text="D-PPG Manager", font=("Helvetica", 16, "bold")).pack(pady=(0, 5))
        ttk.Label(frame, text=f"Versão {APP_VERSION}", font=("Helvetica", 10)).pack()
        ttk.Label(frame, text="Vasoquant 1000 Digital Photoplethysmography",
                  font=("Helvetica", 10)).pack(pady=(5, 10))

        sep = ttk.Separator(frame, orient="horizontal")
        sep.pack(fill=tk.X, pady=5)

        ttk.Label(frame, text=AUTHOR_NAME, font=("Helvetica", 12, "bold")).pack(pady=(5, 2))
        ttk.Label(frame, text="Instituto Amato de Medicina Avançada",
                  font=("Helvetica", 10)).pack()
        ttk.Label(frame, text="software.amato.com.br", font=("Helvetica", 9),
                  foreground="gray").pack(pady=(2, 10))

        ttk.Separator(frame, orient="horizontal").pack(fill=tk.X, pady=5)
        ttk.Label(frame, text=RESEARCH_NOTICE_SHORT, font=("Helvetica", 11, "bold"),
                  foreground="#8a1c1c").pack(pady=(5, 2))
        ttk.Label(frame, text=RESEARCH_NOTICE, font=("Helvetica", 9), wraplength=360,
                  justify="center").pack()
        ttk.Label(frame, text=AFFILIATION_NOTICE, font=("Helvetica", 9), wraplength=360,
                  justify="center", foreground="gray").pack(pady=(4, 10))

        ttk.Button(frame, text="OK", command=about.destroy).pack()

        # Center on parent
        about.update_idletasks()
        pw = self.root.winfo_width()
        ph = self.root.winfo_height()
        px = self.root.winfo_x()
        py = self.root.winfo_y()
        aw = about.winfo_width()
        ah = about.winfo_height()
        about.geometry(f"+{px + (pw - aw) // 2}+{py + (ph - ah) // 2}")

    # ================================================================
    # Run
    # ================================================================

    def run(self):
        self.root.mainloop()
        self.db.close()
