import csv
import json
import os
from datetime import date

import pytest

from src.analysis import calculate_parameters
from src.db.operations import DatabaseOps
from src.diagnosis.classifier import classify_channel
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
    # The self-test opens the main window. The Python of some CI machines
    # cannot always start Tk (the screen tests skip for the same reason);
    # the packaged application runs this same self-test in the build.
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("Tk cannot start here")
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


# ---- safety copies ---------------------------------------------------------

def test_daily_backup_is_made_once_and_old_ones_are_pruned(tmp_path, four_blocks):
    import sqlite3
    from datetime import date as d, timedelta
    from src.db import backup
    path = str(tmp_path / "clinic.db")
    db = DatabaseOps(path)
    assert backup.daily_backup(path) is None                 # no patients: nothing to keep
    patient = db.add_patient("Teste", "Paciente")
    db.save_exam_with_blocks(patient.id, four_blocks.values(), d(2026, 1, 2))

    start = d(2026, 3, 1)
    made = [backup.daily_backup(path, today=start + timedelta(days=i), keep=3) for i in range(5)]
    assert all(made)
    assert backup.daily_backup(path, today=start + timedelta(days=4), keep=3) is None
    names = [os.path.basename(p) for p in backup.list_backups(path)]
    assert names == ["dppg_manager_2026-03-03.db", "dppg_manager_2026-03-04.db",
                     "dppg_manager_2026-03-05.db"]

    # the copy is a complete database, taken while the original was open
    copy = DatabaseOps(backup.list_backups(path)[-1])
    (restored,) = copy.list_exams(patient.id)
    assert len(restored.channels) == 4
    assert copy.get_channel_samples(restored.channels[0]) == db.get_channel_samples(
        db.list_exams(patient.id)[0].channels[0])
    copy.close()
    db.close()
    assert not [n for n in os.listdir(backup.backup_folder(path)) if n.endswith(".partial")]


def test_backup_of_a_missing_database_fails_without_leaving_a_file(tmp_path):
    from src.db import backup
    with pytest.raises(FileNotFoundError):
        backup.copy_database(str(tmp_path / "nothing.db"), str(tmp_path / "out" / "copy.db"))
    assert not (tmp_path / "out" / "copy.db").exists()


# ---- research table --------------------------------------------------------

def test_cohort_table_has_one_row_per_curve_and_no_names_by_default(tmp_path, four_blocks):
    import csv
    from src.exporters import export_cohort_csv, COHORT_COLUMNS
    db = DatabaseOps(str(tmp_path / "t.db"))
    a = db.add_patient("Sobrenome", "Fulana", gender="F", date_of_birth=date(1980, 6, 15),
                       id_number="123.456")
    b = db.add_patient("Outro", "Beltrano")
    db.save_exam_with_blocks(a.id, four_blocks.values(), date(2026, 6, 14))
    db.save_exam_with_blocks(b.id, [four_blocks[0xE1]], date(2026, 1, 2))

    out = tmp_path / "cohort.csv"
    assert export_cohort_csv(db, str(out)) == 5
    text = out.read_text(encoding="utf-8-sig")
    assert "Sobrenome" not in text and "Fulana" not in text and "123.456" not in text
    rows = list(csv.DictReader(text.splitlines()))
    assert list(rows[0]) == COHORT_COLUMNS
    first = [r for r in rows if r["patient_id"] == str(a.id)]
    assert {(r["limb"], r["tourniquet"]) for r in first} == {
        ("right", "yes"), ("right", "no"), ("left", "yes"), ("left", "no")}
    assert {r["age_at_exam"] for r in first} == {"45"}       # birthday is the next day
    row = next(r for r in first if r["channel"] == "MID s/ Tq")
    p = calculate_parameters(four_blocks[0xE1])
    assert (float(row["To_s"]), float(row["Vo_percent"])) == (p.To, p.Vo)
    assert row["grade"] == classify_channel(p.To).value
    assert row["hardware_assisted"] == ("yes" if p.hardware_assisted else "no")
    assert rows[-1]["age_at_exam"] == "" and rows[-1]["sex"] == ""

    assert {r["birth_date"] for r in rows} == {""}            # the age is enough
    export_cohort_csv(db, str(out), include_names=True)
    assert "Sobrenome" in out.read_text(encoding="utf-8-sig")
    db.close()


def test_damaged_curve_does_not_break_the_exam(tmp_path, four_blocks):
    db = DatabaseOps(str(tmp_path / "t.db"))
    patient = db.add_patient("Teste", "Paciente")
    exam = db.save_exam_with_blocks(patient.id, four_blocks.values(), date(2026, 1, 2))
    exam.channels[0].samples_blob = b"not a compressed curve"
    db.session.commit()
    block = db.channel_to_block(exam.channels[0])
    assert block.samples == [] and calculate_parameters(block) is None
    assert calculate_parameters(db.channel_to_block(exam.channels[1])) is not None
    db.close()


def test_patient_list_summary(tmp_path, four_blocks):
    db = DatabaseOps(str(tmp_path / "t.db"))
    a = db.add_patient("A", "A")
    b = db.add_patient("B", "B")
    db.save_exam_with_blocks(a.id, [four_blocks[0xE1]], date(2025, 5, 1))
    db.save_exam_with_blocks(a.id, [four_blocks[0xE1]], date(2026, 2, 3))
    assert db.exam_summary() == {a.id: (2, date(2026, 2, 3))}
    assert b.id not in db.exam_summary()
    db.close()


def test_database_path_is_read_when_the_database_is_opened(tmp_path, monkeypatch):
    # The self-test sets DPPG_MANAGER_DB after the modules are imported; the
    # real database must stay untouched all the same.
    target = tmp_path / "later.db"
    monkeypatch.setenv("DPPG_MANAGER_DB", str(target))
    db = DatabaseOps()
    try:
        assert db.path == str(target) and target.exists()
    finally:
        db.close()


def test_self_test_report_never_replaces_a_file_that_is_not_a_report(tmp_path):
    tk = pytest.importorskip("tkinter")
    try:
        tk.Tk().destroy()
    except tk.TclError:
        pytest.skip("Tk cannot start here")
    from src import selftest
    precious = tmp_path / "dppg_manager.db"
    precious.write_bytes(b"SQLite format 3\x00 patients")
    assert selftest.run(str(precious)) == 0
    assert precious.read_bytes() == b"SQLite format 3\x00 patients"

    old_report = tmp_path / "report.txt"
    old_report.write_text("self-test started\nok    something\n")
    assert selftest.run(str(old_report)) == 0
    text = old_report.read_text()
    assert text.startswith("self-test started") and "something" not in text


def test_interrupted_copy_leaves_nothing_behind(tmp_path, monkeypatch):
    import sqlite3
    from src.db import backup
    db = DatabaseOps(str(tmp_path / "t.db"))
    db.add_patient("Teste", "Paciente")
    db.close()
    destination = tmp_path / "copy.db"
    monkeypatch.setattr(backup.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError):
        backup.copy_database(str(tmp_path / "t.db"), str(destination))
    assert [p.name for p in tmp_path.iterdir()] == ["t.db"]


def test_report_method_text_mentions_the_tourniquet_only_when_it_was_used(tmp_path, four_blocks):
    make_pdf(tmp_path / "all.pdf", four_blocks)
    make_pdf(tmp_path / "plain.pdf", {lb: b for lb, b in four_blocks.items()
                                      if lb in (0xDF, 0xE1)})
    assert "com e sem garrote" in " ".join(pdf_text(tmp_path / "all.pdf")[0].split())
    assert "com e sem garrote" not in " ".join(pdf_text(tmp_path / "plain.pdf")[0].split())
