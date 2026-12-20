"""Evolution of a patient's exams over time."""

import tkinter as tk
from tkinter import ttk
from typing import List

from ..analysis import calculate_parameters, exact_to
from ..db.operations import DatabaseOps
from ..db.schema import Patient
from ..diagnosis.classifier import classify_channel

# Limb without tourniquet first: it is the measurement the grade comes from.
CHANNELS = [(0xE1, "MID"), (0xE2, "MID c/ Tq"), (0xDF, "MIE"), (0xE0, "MIE c/ Tq")]


def evolution_rows(db: DatabaseOps, patient_id: int) -> List[dict]:
    """One entry per exam, oldest first: {date, exam_id, channels: {label: params}}."""
    rows = []
    for exam in reversed(db.list_exams(patient_id)):
        params = {}
        for channel in exam.channels:
            p = calculate_parameters(db.channel_to_block(channel))
            if p:
                params[channel.label_byte] = p
        rows.append({"date": exam.exam_date, "exam_id": exam.id, "channels": params})
    return rows


def _cell(p) -> str:
    if p is None:
        return "—"
    return f"{p.To:.1f} s · {p.Vo:.1f}% · {classify_channel(p.To).value}"


def _change(first, last) -> str:
    if first is None or last is None:
        return "—"
    delta = exact_to(last) - exact_to(first)
    if abs(delta) < 0.05:
        return "To igual"
    return f"To {delta:+.1f} s"


class EvolutionDialog(tk.Toplevel):
    """Table with To, Vo and grade of every exam of the patient, side by side."""

    def __init__(self, parent, db: DatabaseOps, patient: Patient):
        super().__init__(parent)
        self.title(f"Evolução - {patient.full_name}")
        self.transient(parent.winfo_toplevel())
        self.geometry("980x360")

        rows = evolution_rows(db, patient.id)
        frame = ttk.Frame(self, padding=10)
        frame.pack(fill=tk.BOTH, expand=True)
        ttk.Label(frame, text="Cada célula: To · Vo · classificação pelo To. "
                              "A última linha compara o exame mais recente com o primeiro.",
                  foreground="gray").pack(anchor="w", pady=(0, 6))

        columns = ["date"] + [str(lb) for lb, _ in CHANNELS]
        self.tree = ttk.Treeview(frame, columns=columns, show="headings", selectmode="none")
        self.tree.heading("date", text="Data")
        self.tree.column("date", width=100, anchor="center")
        for lb, title in CHANNELS:
            self.tree.heading(str(lb), text=title)
            self.tree.column(str(lb), width=205, anchor="center")
        self.tree.tag_configure("summary", font=("Helvetica", 10, "bold"))
        self.tree.pack(fill=tk.BOTH, expand=True)

        for row in rows:
            self.tree.insert("", "end", values=[row["date"].strftime("%d/%m/%Y")] + [
                _cell(row["channels"].get(lb)) for lb, _ in CHANNELS])
        if len(rows) > 1:
            first, last = rows[0]["channels"], rows[-1]["channels"]
            self.tree.insert("", "end", tags=("summary",), values=["Variação"] + [
                _change(first.get(lb), last.get(lb)) for lb, _ in CHANNELS])

        ttk.Button(frame, text="Fechar", command=self.destroy).pack(anchor="e", pady=(8, 0))
        self.bind("<Escape>", lambda e: self.destroy())
