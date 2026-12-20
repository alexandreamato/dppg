"""Report editor screen - complaints, diagnosis text, and PDF generation."""

import atexit
import os
import re
import shutil
import sys
import tempfile
import tkinter as tk
from tkinter import ttk, messagebox, filedialog
from typing import Optional, Callable, Dict

from ..db.operations import DatabaseOps
from ..db.schema import Exam, Patient
from ..models import PPGBlock
from ..analysis import calculate_parameters
from ..diagnosis.text_generator import generate_diagnosis
from ..report import printing
from ..report.pdf_generator import generate_report_pdf


class ReportEditorView(ttk.Frame):
    """Report editor with complaints, auto-generated diagnosis, and PDF generation."""

    def __init__(self, parent, db: DatabaseOps, **kwargs):
        super().__init__(parent, **kwargs)
        self.db = db
        self.exam: Optional[Exam] = None
        self.patient: Optional[Patient] = None
        self.blocks: Dict[int, PPGBlock] = {}

        # Callbacks
        self.on_back: Optional[Callable] = None
        self._saved_texts = ("", "")

        self._build_ui()

    def _build_ui(self):
        # Top bar
        top = ttk.Frame(self)
        top.pack(fill=tk.X, padx=10, pady=5)

        ttk.Button(top, text="< Voltar", command=self._go_back).pack(side=tk.LEFT)
        self.header_label = ttk.Label(top, text="Editor de Laudo", font=("Helvetica", 13, "bold"))
        self.header_label.pack(side=tk.LEFT, padx=20)

        # Complaints
        complaints_frame = ttk.LabelFrame(self, text="Queixas do Paciente", padding=5)
        complaints_frame.pack(fill=tk.X, padx=10, pady=5)

        self.complaints_text = tk.Text(complaints_frame, height=3, font=("Helvetica", 10),
                                       undo=True)
        self.complaints_text.pack(fill=tk.X)

        # Diagnosis
        diag_frame = ttk.LabelFrame(self, text="Diagnóstico", padding=5)
        diag_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        btn_bar = ttk.Frame(diag_frame)
        btn_bar.pack(fill=tk.X, pady=(0, 5))
        ttk.Button(btn_bar, text="Regenerar Texto", command=self._regenerate_clicked).pack(side=tk.LEFT)

        self.diagnosis_text = tk.Text(diag_frame, font=("Courier", 10), wrap=tk.WORD,
                                      undo=True, maxundo=200)
        self.diagnosis_text.pack(fill=tk.BOTH, expand=True)

        # Bottom buttons
        bottom = ttk.Frame(self)
        bottom.pack(fill=tk.X, padx=10, pady=10)

        ttk.Button(bottom, text="Salvar Textos", command=self._save_texts).pack(side=tk.LEFT, padx=5)
        ttk.Button(bottom, text="Gerar PDF", command=self._generate_pdf).pack(side=tk.RIGHT, padx=5)
        ttk.Button(bottom, text="Imprimir Laudo", command=self._print_report).pack(side=tk.RIGHT, padx=5)

        # Cmd on macOS, Ctrl elsewhere
        mod = "Command" if sys.platform == "darwin" else "Control"
        for text in (self.complaints_text, self.diagnosis_text):
            text.bind(f"<{mod}-s>", lambda e: (self._save_texts(), "break")[1])
            text.bind(f"<{mod}-p>", lambda e: (self._print_report(), "break")[1])

    def load_exam(self, exam: Exam, patient: Patient, blocks: Dict[int, PPGBlock]):
        """Load exam data for report editing."""
        self.exam = exam
        self.patient = patient
        self.blocks = blocks

        self.header_label.config(
            text=f"Laudo - {patient.full_name} - {exam.exam_date.strftime('%d/%m/%Y')}")

        # Load existing text or generate
        self.complaints_text.delete("1.0", tk.END)
        if exam.complaints:
            self.complaints_text.insert("1.0", exam.complaints)

        self.diagnosis_text.delete("1.0", tk.END)
        if exam.diagnosis_text:
            self.diagnosis_text.insert("1.0", exam.diagnosis_text)
        else:
            self._regenerate()
        self._saved_texts = self._current_texts()

    def _current_texts(self):
        return (self.complaints_text.get("1.0", tk.END).strip(),
                self.diagnosis_text.get("1.0", tk.END).strip())

    def confirm_leave(self) -> bool:
        """Offer to save edited text before leaving. Also used on window close."""
        if not self.exam or self._current_texts() == self._saved_texts:
            return True
        answer = messagebox.askyesnocancel(
            "Textos não salvos",
            "As queixas ou o diagnóstico foram alterados e não foram salvos.\n"
            "Salvar antes de sair?", parent=self)
        if answer is None:
            return False
        return self._save_texts(confirm=False) if answer else True

    def _regenerate_clicked(self):
        current = self.diagnosis_text.get("1.0", tk.END).strip()
        if current and not messagebox.askyesno(
                "Regenerar texto",
                "O texto atual do diagnóstico será substituído pelo texto automático.\n"
                "Continuar?", parent=self):
            return
        self._regenerate()

    def _regenerate(self):
        """Regenerate diagnosis text from channel parameters."""
        channels = {}
        params_objects = {}
        for lb, block in self.blocks.items():
            p = calculate_parameters(block)
            if p:
                channels[lb] = {"To": p.To, "Th": p.Th, "Ti": p.Ti, "Vo": p.Vo, "Fo": p.Fo,
                                "To_exact": p.To_exact}
                params_objects[lb] = p

        text = generate_diagnosis(channels, params_objects=params_objects)
        self.diagnosis_text.delete("1.0", tk.END)
        self.diagnosis_text.insert("1.0", text)

    def _save_texts(self, confirm: bool = True) -> bool:
        """Save complaints and diagnosis to database. Returns False on failure."""
        if not self.exam:
            return False
        complaints, diagnosis = self._current_texts()
        try:
            self.db.update_exam(self.exam.id, complaints=complaints, diagnosis_text=diagnosis)
        except Exception as e:
            messagebox.showerror("Erro", f"Os textos não foram salvos:\n{e}", parent=self)
            return False
        self._saved_texts = (complaints, diagnosis)
        if confirm:
            messagebox.showinfo("Salvo", "Textos salvos.", parent=self)
        return True

    def _write_pdf(self, filepath: str) -> None:
        """Write the report for the texts now on screen."""
        settings = self.db.get_all_settings()
        dob_str = (self.patient.date_of_birth.strftime("%d/%m/%Y")
                   if self.patient.date_of_birth else "")
        generate_report_pdf(
            filepath=filepath,
            patient_name=self.patient.full_name,
            patient_dob=dob_str,
            patient_gender=self.patient.gender,
            patient_id=self.patient.id_number,
            exam_date=self.exam.exam_date,
            blocks=self.blocks,
            complaints=self.complaints_text.get("1.0", tk.END).strip(),
            diagnosis_text=self.diagnosis_text.get("1.0", tk.END).strip(),
            clinic_name=settings.get("clinic_name", ""),
            clinic_id=settings.get("clinic_id", ""),
            doctor_name=settings.get("doctor_name", ""),
            doctor_crm=settings.get("doctor_crm", ""),
            report_title=settings.get("report_title", "D-PPG"),
            report_app_line=settings.get("report_app_line",
                                         "D-PPG Digital Photoplethysmography"),
        )

    def _generate_pdf(self):
        """Generate PDF report."""
        if not self.exam or not self.patient:
            return

        # Save texts first (silently: the PDF confirmation is enough)
        if not self._save_texts(confirm=False):
            return

        # A name with "/" or ":" would be an invalid file name
        safe_name = re.sub(r'[^\w\-]+', '_', self.patient.last_name, flags=re.UNICODE).strip('_')
        filepath = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
            initialfile=f"laudo_{safe_name or 'paciente'}_{self.exam.exam_date.strftime('%Y%m%d')}.pdf",
            parent=self,
        )
        if not filepath:
            return

        try:
            self._write_pdf(filepath)
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao gerar PDF:\n{e}", parent=self)
            return
        if messagebox.askyesno("PDF Gerado", f"Laudo salvo em:\n{filepath}\n\nAbrir agora?",
                               parent=self):
            try:
                printing.open_file(filepath)
            except Exception as e:
                messagebox.showerror("Erro", f"Não foi possível abrir o PDF:\n{e}", parent=self)

    def _print_report(self):
        """Print the report without having to save a PDF first."""
        if not self.exam or not self.patient:
            return
        if not self._save_texts(confirm=False):
            return

        print_document(self, self._write_pdf)

    def _go_back(self):
        if not self.confirm_leave():
            return
        if self.on_back:
            self.on_back()


def print_document(parent, write_pdf: Callable[[str], None], noun: str = "laudo",
                   title: str = "Imprimir laudo") -> bool:
    """Ask for the printer, write the PDF to a private folder and queue it.

    `write_pdf(path)` writes the document. Returns True when it was sent.
    """
    article = "a" if noun.endswith("a") or noun.endswith("ão") else "o"
    printer, copies = None, 1
    if printing.can_choose_printer():
        choice = PrintDialog.ask(parent)
        if choice is None:
            return False
        printer, copies = choice
    elif not messagebox.askokcancel(
            title, f"Enviar {article} {noun} para a impressora padrão?", parent=parent):
        return False

    # The document holds patient data: it goes to a private temporary folder
    # and is removed as soon as the print system has taken its copy.
    folder = tempfile.mkdtemp(prefix="dppg-laudo-")
    path = os.path.join(folder, "laudo.pdf")
    keep = sys.platform == "win32"   # o Windows lê o arquivo depois, sozinho
    try:
        write_pdf(path)
        printing.print_pdf(path, printer, copies)
    except Exception as e:
        keep = False
        messagebox.showerror(
            "Erro", f"{article.upper()} {noun} não foi impress{article}:\n{e}", parent=parent)
        return False
    finally:
        if keep:
            atexit.register(shutil.rmtree, folder, True)
        else:
            shutil.rmtree(folder, ignore_errors=True)
    where = f" em {printer}" if printer else ""
    messagebox.showinfo(
        title, f"{noun.capitalize()} enviad{article} para impressão{where}.", parent=parent)
    return True


class PrintDialog(tk.Toplevel):
    """Choice of printer and number of copies."""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Imprimir laudo")
        self.transient(parent.winfo_toplevel())
        self.resizable(False, False)
        self.result = None

        printers = printing.list_printers()
        default = printing.default_printer()
        frame = ttk.Frame(self, padding=15)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(frame, text="Impressora:").grid(row=0, column=0, sticky="w", pady=4)
        self.printer_var = tk.StringVar(
            value=default if default in printers else (printers[0] if printers else ""))
        self.printer_combo = ttk.Combobox(frame, textvariable=self.printer_var,
                                          values=printers, state="readonly", width=34)
        self.printer_combo.grid(row=0, column=1, padx=8, pady=4)

        ttk.Label(frame, text="Cópias:").grid(row=1, column=0, sticky="w", pady=4)
        self.copies_var = tk.StringVar(value="1")
        ttk.Spinbox(frame, from_=1, to=20, textvariable=self.copies_var,
                    width=5).grid(row=1, column=1, sticky="w", padx=8, pady=4)

        if not printers:
            ttk.Label(frame, text="Nenhuma impressora encontrada neste computador.",
                      foreground="red").grid(row=2, column=0, columnspan=2, pady=4)

        buttons = ttk.Frame(frame)
        buttons.grid(row=3, column=0, columnspan=2, pady=(12, 0), sticky="e")
        ttk.Button(buttons, text="Cancelar", command=self.destroy).pack(side=tk.RIGHT, padx=4)
        self.print_btn = ttk.Button(buttons, text="Imprimir", command=self._accept,
                                    state=tk.NORMAL if printers else tk.DISABLED)
        self.print_btn.pack(side=tk.RIGHT, padx=4)
        self.bind("<Return>", lambda e: self._accept())
        self.bind("<Escape>", lambda e: self.destroy())

    def _accept(self):
        if not self.printer_var.get():
            return
        try:
            copies = max(1, min(20, int(self.copies_var.get())))
        except ValueError:
            copies = 1
        self.result = (self.printer_var.get(), copies)
        self.destroy()

    @classmethod
    def ask(cls, parent):
        """Show the dialog; returns (printer, copies) or None if cancelled."""
        dialog = cls(parent)
        dialog.grab_set()
        parent.wait_window(dialog)
        return dialog.result
