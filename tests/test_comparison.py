"""Two exams of the same patient side by side."""
from datetime import date

import pytest

from conftest import synthetic_samples
from src.analysis import calculate_parameters
from src.comparison import compare, summary_lines
from src.db.operations import DatabaseOps
from src.models import PPGBlock


def block(label, to_samples=100, tau_s=8.0, amplitude=150):
    b = PPGBlock(label, synthetic_samples(tau_s=tau_s, amplitude=amplitude, movements=8), 100)
    b.hw_baseline, b.hw_peak_index, b.hw_amplitude = 2000, 72, amplitude
    b.hw_To_samples, b.hw_Th_samples, b.hw_Ti, b.hw_Fo_x100 = to_samples, 20, 12, 4500
    b.hw_end_index, b.hw_flags = 72 + to_samples, 0
    return b


def params(**blocks):
    return {label: calculate_parameters(b) for label, b in blocks.items()}


def test_change_is_relevant_only_when_large_in_seconds_and_in_percent():
    before = {0xDF: calculate_parameters(block(0xDF, 48, tau_s=3)),      # 12 s
              0xE1: calculate_parameters(block(0xE1, 100)),              # 25 s
              0xE0: calculate_parameters(block(0xE0, 100))}
    after = {0xDF: calculate_parameters(block(0xDF, 100)),               # 25 s
             0xE1: calculate_parameters(block(0xE1, 92)),                # 23 s: 2 s less
             0xE2: calculate_parameters(block(0xE2, 100))}
    mie, mie_tq, mid, mid_tq = compare(before, after)

    assert (mie.title, mie.verdict) == ("MIE s/ Tq", "melhora")
    assert mie.delta_to == pytest.approx(13.0) and mie.delta_to_pct == pytest.approx(108.3, abs=0.1)
    assert (mie.grade_before, mie.grade_after) == ("Grau II", "Grau I")
    assert (mid.verdict, mid.verdict_text) == ("sem_alteracao", "sem variação relevante")
    assert mie_tq.verdict is None and mie_tq.verdict_text == "só no exame anterior"
    assert mid_tq.verdict is None and mid_tq.verdict_text == "só no exame posterior"

    worse, = [c for c in compare(after, before) if c.verdict == "piora"]
    assert worse.title == "MIE s/ Tq" and worse.delta_to == pytest.approx(-13.0)

    lines = summary_lines(compare(before, after))
    assert len(lines) == 2                                   # only sites measured twice
    assert lines[0].startswith("MIE s/ Tq: To de 12.0 s para 25.0 s (+13.0 s, +108%)")
    assert lines[0].endswith("Grau II para Grau I; To maior (melhora).")
    lines[0].encode("latin-1")                               # the PDF fonts have nothing else


def test_comparison_pdf_names_both_exams_and_keeps_the_research_notice(tmp_path):
    pypdf = pytest.importorskip("pypdf")
    from src.config import RESEARCH_NOTICE_SHORT
    from src.report.comparison_pdf import generate_comparison_pdf
    path = tmp_path / "c.pdf"
    generate_comparison_pdf(
        filepath=str(path), patient_name="Teste, Paciente",
        before_date=date(2025, 6, 1), after_date=date(2026, 6, 1),
        before_blocks={0xDF: block(0xDF, 48, tau_s=3), 0xE1: block(0xE1)},
        after_blocks={0xDF: block(0xDF), 0xE0: block(0xE0)},
        clinic_name="Clínica", doctor_name="Dr. Fulano", doctor_crm="000")
    pages = pypdf.PdfReader(str(path)).pages
    assert len(pages) == 1
    text = pages[0].extract_text()
    for expected in ("Comparação de exames", "Teste, Paciente", "01/06/2025", "01/06/2026",
                     "365 dias", "To maior (melhora)", "Grau II para Grau I",
                     "só no exame anterior", "Não há validação"):
        assert expected in text, expected
    assert text.count(RESEARCH_NOTICE_SHORT) == 2            # top and bottom


def test_comparison_dialog_starts_on_the_exam_on_screen_and_the_one_before(
        tmp_path, monkeypatch):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    from tkinter import messagebox
    from src.gui import comparison_view, report_editor
    from src.report import printing
    shown = []
    for name in ("showinfo", "showerror"):
        monkeypatch.setattr(messagebox, name, lambda *a, **k: shown.append(a[1]))

    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    first = db.save_exam_with_blocks(patient.id, [block(0xDF, 48, tau_s=3)], date(2024, 6, 1))
    db.save_exam_with_blocks(patient.id, [block(0xDF, 60, tau_s=4)], date(2025, 6, 1))
    last = db.save_exam_with_blocks(patient.id, [block(0xDF), block(0xE1)], date(2026, 6, 1))

    dialog = comparison_view.ComparisonDialog(root, db, patient, last)
    root.update()
    assert dialog.before_combo.get().startswith("01/06/2025")
    assert dialog.after_combo.get().startswith("01/06/2026")
    table = [dialog.tree.item(i, "values") for i in dialog.tree.get_children()]
    assert [r[0] for r in table] == ["MIE s/ Tq", "MIE c/ Tq", "MID s/ Tq", "MID c/ Tq"]
    assert table[0][1:4] == ("15.0 s", "25.0 s", "+10.0 s (+67%)")
    assert table[0][7] == "To maior (melhora)" and table[2][7] == "só no exame posterior"
    assert len(dialog.canvases[0xDF]._curves) == 2 and not dialog.canvases[0xE0]._curves

    dialog.before_combo.current(0)                           # compare with the first exam
    dialog.refresh()
    assert dialog.tree.item(dialog.tree.get_children()[0], "values")[1] == "12.0 s"

    sent = []

    def fake_print(path, printer, copies):
        with open(path, "rb") as f:
            sent.append((printer, f.read(5)))
    monkeypatch.setattr(printing, "can_choose_printer", lambda: True)
    monkeypatch.setattr(report_editor.PrintDialog, "ask", classmethod(lambda cls, p: ("Sala_1", 1)))
    monkeypatch.setattr(printing, "print_pdf", fake_print)
    dialog._print()
    assert sent == [("Sala_1", b"%PDF-")]
    assert shown[-1] == "Comparação enviada para impressão em Sala_1."

    dialog.after_combo.current(0)                            # the same exam twice
    dialog._print()
    assert len(sent) == 1 and "dois exames diferentes" in shown[-1]
    dialog.destroy()

    # Opened from the oldest exam, that one is the "before".
    dialog = comparison_view.ComparisonDialog(root, db, patient, first)
    assert dialog.before_combo.current() == 0 and dialog.after_combo.current() == 1
    dialog.destroy()
    root.destroy()
    db.close()


def test_curve_without_analysis_is_not_reported_as_a_missing_measurement():
    good = calculate_parameters(block(0xDF))
    change = compare({}, {0xDF: good}, before_recorded={0xDF}, after_recorded={0xDF})[0]
    assert change.verdict is None
    assert change.verdict_text == "curva sem análise no anterior"
    assert compare({}, {0xDF: good})[0].verdict_text == "só no exame posterior"


def test_change_between_analysis_modes_is_marked():
    hardware = calculate_parameters(block(0xDF, 48, tau_s=3))
    software_block = PPGBlock(0xDF, synthetic_samples(movements=8), 100)   # no metadata
    software = calculate_parameters(software_block)
    assert hardware.hardware_assisted and not software.hardware_assisted
    change = compare({0xDF: hardware}, {0xDF: software})[0]
    assert change.software_mode and change.verdict_text.endswith(" *")
    assert not compare({0xDF: hardware}, {0xDF: hardware})[0].software_mode


def test_dialog_keeps_the_earlier_exam_as_before_and_refuses_the_same_exam(tmp_path):
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    from src.gui import comparison_view
    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    db.save_exam_with_blocks(patient.id, [block(0xDF, 48, tau_s=3)], date(2026, 6, 1))
    last = db.save_exam_with_blocks(patient.id, [block(0xDF)], date(2026, 6, 1))   # same day
    dialog = comparison_view.ComparisonDialog(root, db, patient, last)

    dialog.before_combo.current(1)          # chosen the wrong way round
    dialog.after_combo.current(0)
    dialog.refresh()
    assert (dialog.before_combo.current(), dialog.after_combo.current()) == (0, 1)
    assert dialog.tree.item(dialog.tree.get_children()[0], "values")[7] == "To maior (melhora)"
    assert dialog._titles() == ("01/06/2026 (1º)", "01/06/2026 (2º)")

    path = tmp_path / "same_day.pdf"
    dialog._write_pdf(str(path))
    pypdf = pytest.importorskip("pypdf")
    text = pypdf.PdfReader(str(path)).pages[0].extract_text()
    assert "01/06/2026 (1º)" in text and "01/06/2026 (2º)" in text

    dialog.after_combo.current(0)
    dialog.refresh()
    assert dialog.tree.get_children() == () and dialog.changes == []
    assert "dois exames diferentes" in dialog.note_label.cget("text")
    dialog.destroy()
    root.destroy()
    db.close()
