import csv
import json
from datetime import date

import pytest

from src.db.operations import DatabaseOps
from src.exporters import export_csv, export_json
from src.models import PPGBlock
from src.report.pdf_generator import generate_report_pdf
from conftest import synthetic_samples


@pytest.fixture
def db(tmp_path):
    ops = DatabaseOps(str(tmp_path / "test.db"))
    yield ops
    ops.close()


def test_search_ignores_case_and_accents(db):
    db.add_patient("Conceição", "João")
    db.add_patient("Silva", "Ana", id_number="123")
    assert [p.first_name for p in db.search_patients("joao conceicao")] == ["João"]
    assert [p.first_name for p in db.search_patients("SILVA")] == ["Ana"]
    assert [p.first_name for p in db.search_patients("123")] == ["Ana"]
    assert db.search_patients("zzz") == []
    assert len(db.search_patients("")) == 2


def test_exam_round_trip_and_cascade(db, four_blocks):
    patient = db.add_patient("Teste", "Paciente")
    exam = db.save_exam_with_blocks(patient.id, four_blocks.values(), date(2026, 1, 2))
    assert len(exam.channels) == 4 and exam.exam_date == date(2026, 1, 2)
    for channel in exam.channels:
        block = db.channel_to_block(channel)
        assert block.samples == four_blocks[channel.label_byte].samples
        assert block.exam_number == four_blocks[channel.label_byte].exam_number
    db.delete_patient(patient.id)
    assert db.list_patients() == [] and db.get_exam(exam.id) is None


def test_failed_save_leaves_nothing_and_session_usable(db, four_blocks):
    patient = db.add_patient("Teste", "Paciente")
    broken = PPGBlock(0xDF, [70000] * 50)  # does not fit in 16 bits
    with pytest.raises(Exception):
        db.save_exam_with_blocks(patient.id, [four_blocks[0xE1], broken])
    assert db.list_exams(patient.id) == []
    db.save_exam_with_blocks(patient.id, [four_blocks[0xE1]])
    assert len(db.list_exams(patient.id)) == 1


def test_exams_newest_first(db, four_blocks):
    patient = db.add_patient("Teste", "Paciente")
    old = db.save_exam_with_blocks(patient.id, [four_blocks[0xDF]], date(2025, 5, 1))
    a = db.save_exam_with_blocks(patient.id, [four_blocks[0xDF]], date(2026, 5, 1))
    b = db.save_exam_with_blocks(patient.id, [four_blocks[0xDF]], date(2026, 5, 1))
    assert [e.id for e in db.list_exams(patient.id)] == [b.id, a.id, old.id]


def test_exports(tmp_path, four_blocks):
    blocks = list(four_blocks.values())
    csv_path = export_csv(blocks, filename=str(tmp_path / "e.csv"))
    with open(csv_path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == sum(len(b.samples) for b in blocks)
    assert rows[0]["value"] == str(blocks[0].samples[0])

    data = json.load(open(export_json(blocks, filename=str(tmp_path / "e.json")),
                          encoding="utf-8"))
    assert len(data["blocks"]) == 4
    assert data["blocks"][0]["samples_ppg_percent"][0] == 0.0
    with pytest.raises(ValueError):
        export_json([], filename=str(tmp_path / "x.json"))


def pdf_text(path):
    pypdf = pytest.importorskip("pypdf")
    reader = pypdf.PdfReader(path)
    return [page.extract_text() for page in reader.pages]


def make_pdf(path, blocks, diagnosis="Texto do diagnóstico.", **kw):
    generate_report_pdf(
        filepath=str(path), patient_name="Teste, Paciente", patient_dob="01/02/1960",
        patient_gender="F", patient_id="X-1", exam_date=date(2026, 1, 2), blocks=blocks,
        complaints="Queixa um.\nQueixa dois.", diagnosis_text=diagnosis,
        clinic_name="Clínica", clinic_id="REG 1", doctor_name="Dr. Fulano",
        doctor_crm="000", **kw)


def test_pdf_one_page_with_notice(tmp_path, four_blocks):
    path = tmp_path / "laudo.pdf"
    make_pdf(path, four_blocks)
    (page,) = pdf_text(path)
    assert page.count("USO EXCLUSIVO EM PESQUISA") == 2  # top and bottom
    assert "REG 1" in page and "Dr. Fulano - CRM 000" in page
    # line breaks typed by the examiner are kept
    assert "Queixa um.\nQueixa dois." in page


def test_pdf_long_text_continues_on_next_page(tmp_path, four_blocks):
    path = tmp_path / "laudo.pdf"
    make_pdf(path, four_blocks, diagnosis="\n".join(f"Linha {i}." for i in range(80)))
    pages = pdf_text(path)
    assert len(pages) >= 2
    assert all(p.count("USO EXCLUSIVO EM PESQUISA") == 2 for p in pages)
    assert "Linha 79." in pages[-1] and "Dr. Fulano - CRM 000" in pages[-1]
    assert "Página 2" in pages[1] and "Teste, Paciente" in pages[1]


@pytest.mark.parametrize("labels", [[], [0xE2], [0xE1, 0xE2]])
def test_pdf_with_missing_channels(tmp_path, four_blocks, labels):
    path = tmp_path / "laudo.pdf"
    make_pdf(path, {lb: four_blocks[lb] for lb in labels})
    assert len(pdf_text(path)) == 1


def test_pdf_with_unanalysable_channel(tmp_path):
    path = tmp_path / "laudo.pdf"
    make_pdf(path, {0xDF: PPGBlock(0xDF, [2000] * 200), 0xE1: PPGBlock(0xE1, [2000] * 5)})
    (page,) = pdf_text(path)
    assert "parâmetros não calculados" in page


def test_settings_are_saved_together(db, monkeypatch):
    db.set_settings({"doctor_name": "A", "doctor_crm": "1"})
    assert db.get_all_settings() == {"doctor_name": "A", "doctor_crm": "1"}

    def fail():
        db.session.rollback()
        raise RuntimeError("disk full")
    monkeypatch.setattr(db, "_commit", fail)
    with pytest.raises(RuntimeError):
        db.set_settings({"doctor_name": "B", "doctor_crm": "2"})
    assert db.get_all_settings() == {"doctor_name": "A", "doctor_crm": "1"}


def test_pdf_cuts_a_word_longer_than_the_line(tmp_path, four_blocks):
    path = tmp_path / "laudo.pdf"
    make_pdf(path, four_blocks, diagnosis="W" * 400)
    runs = [line for line in "".join(pdf_text(path)).splitlines() if set(line) == {"W"}]
    assert sum(len(line) for line in runs) == 400
    assert len(runs) > 1 and max(len(line) for line in runs) < 200


def test_self_test_passes():
    from src.selftest import run
    assert run() == 0


def test_block_can_be_filed_under_another_channel(four_blocks):
    original = four_blocks[0xE1]
    moved = original.with_label(0xDF)
    assert (moved.label_byte, moved.label_desc) == (0xDF, "MIE s/ Tq")
    assert moved.samples == original.samples and moved.exam_number == original.exam_number
    assert (original.label_byte, original.label_desc) == (0xE1, "MID s/ Tq")
    assert original.with_label(0xE1) is original


def test_printing_through_cups(monkeypatch, tmp_path):
    import subprocess
    from src.report import printing
    monkeypatch.setattr(printing.sys, "platform", "darwin")
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        out = {"-e": "Sala_1\nRecepcao\n", "-d": "system default destination: Recepcao\n"}
        return subprocess.CompletedProcess(cmd, 0, stdout=out.get(cmd[-1], ""), stderr="")
    monkeypatch.setattr(printing.subprocess, "run", fake_run)

    assert printing.list_printers() == ["Sala_1", "Recepcao"]
    assert printing.default_printer() == "Recepcao"
    printing.print_pdf("/tmp/laudo.pdf", "Sala_1", copies=2)
    assert calls[-1] == ["lp", "-n", "2", "-d", "Sala_1", "/tmp/laudo.pdf"]

    monkeypatch.setattr(printing.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 1, stdout="", stderr="lp: printer is offline"))
    with pytest.raises(RuntimeError, match="offline"):
        printing.print_pdf("/tmp/laudo.pdf", "Sala_1")


def test_no_default_printer(monkeypatch):
    import subprocess
    from src.report import printing
    monkeypatch.setattr(printing.sys, "platform", "darwin")
    monkeypatch.setattr(printing.subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(
        cmd, 0, stdout="no system default destination\n", stderr=""))
    assert printing.default_printer() is None
