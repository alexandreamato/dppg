"""Self-test of the packaged application: `DPPG Manager --self-test [report.txt]`.

The test suite runs on the source tree, so it cannot tell whether the packaged
application carries everything it needs. This runs inside the package itself and
exercises what a missing dependency would break: the curve fit, the database
and the PDF. It uses a synthetic signal and a temporary folder only.

The Windows package has no console, hence no standard output: the result is the
exit code, and the lines are also written to the report file when one is given.
"""
import math
import os
import sys
import tempfile
from datetime import date


def _synthetic_samples(tau_s: float = 8.0):
    rest = [2000] * 12
    ramp = [int(2000 + 150 * i / 60) for i in range(60)]
    decay = [int(2000 + 150 * math.exp(-i / (tau_s * 4))) for i in range(220)]
    return rest + ramp + decay


def run(report_path: str = None) -> int:
    """Return 0 when everything works, 1 otherwise. Reports one line per check."""
    failures = []
    lines = []
    if report_path and os.path.exists(report_path):
        # Only a previous report is replaced: a mistyped argument must not
        # cost the user a file (the database, for one).
        try:
            with open(report_path, "rb") as f:
                head = f.read(17)
            previous = head in (b"", b"self-test started")
        except OSError:
            previous = False
        if previous:
            os.remove(report_path)
        else:
            report_path = None

    def say(line):
        lines.append(line)
        if report_path:  # written as it goes, so a stall shows where it stopped
            with open(report_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        if sys.stdout is not None:
            try:
                print(line, flush=True)
            except Exception:
                pass

    def check(name, func):
        try:
            func()
            say(f"ok    {name}")
        except Exception as exc:  # o autoteste relata qualquer falha
            failures.append(name)
            say(f"FAIL  {name}: {type(exc).__name__}: {exc}")

    say("self-test started")
    try:
        from .models import PPGBlock
        block = PPGBlock(0xDF, _synthetic_samples())
    except Exception as exc:
        block = None
        failures.append("models")
        say(f"FAIL  models: {type(exc).__name__}: {exc}")

    def analysis():
        from .analysis import calculate_parameters
        p = calculate_parameters(block)
        assert p is not None, "no parameters"
        assert p.tau is not None and abs(p.tau - 8.0) < 0.5, f"tau = {p.tau}"
        assert abs(p.Vo - 7.5) < 0.3, f"Vo = {p.Vo}"

    def database_and_pdf():
        from .db.operations import DatabaseOps
        from .report.pdf_generator import generate_report_pdf
        with tempfile.TemporaryDirectory() as folder:
            db = DatabaseOps(os.path.join(folder, "selftest.db"))
            try:
                patient = db.add_patient("Teste", "Autoteste")
                exam = db.save_exam_with_blocks(patient.id, [block], date(2026, 1, 2))
                stored = db.channel_to_block(exam.channels[0])
                assert stored.samples == block.samples, "samples changed in the database"
                from .db import backup
                from .exporters import export_cohort_csv
                copy = backup.daily_backup(db.path)
                assert copy and os.path.getsize(copy) > 0, "no safety copy"
                table = os.path.join(folder, "selftest.csv")
                assert export_cohort_csv(db, table) == 1, "research table"
            finally:
                db.close()
            pdf = os.path.join(folder, "selftest.pdf")
            generate_report_pdf(
                filepath=pdf, patient_name="Teste, Autoteste", patient_dob="",
                patient_gender="", patient_id="", exam_date=date(2026, 1, 2),
                blocks={0xDF: block}, complaints="", diagnosis_text="Autoteste.")
            assert os.path.getsize(pdf) > 10000, "PDF too small"
            from .report.comparison_pdf import generate_comparison_pdf
            pdf = os.path.join(folder, "comparison.pdf")
            generate_comparison_pdf(
                filepath=pdf, patient_name="Teste, Autoteste",
                before_date=date(2025, 1, 2), after_date=date(2026, 1, 2),
                before_blocks={0xDF: block}, after_blocks={0xDF: block})
            assert os.path.getsize(pdf) > 10000, "comparison PDF too small"

    def interface_modules():
        from .gui import app  # noqa: F401  (imports every screen; opens no window)
        from .capture.serial_connection import serial_available, list_serial_ports
        assert serial_available(), "serial port support is missing from the package"
        list_serial_ports()
        from .capture.serial_connection import rfc2217_available
        assert rfc2217_available(), "RFC 2217 support is missing from the package"
        from .capture.connection import TCPListener
        from .derived import assess_quality
        from .models import PPGBlock
        assess_quality(PPGBlock(0xDF, _synthetic_samples(), 1))
        listener = TCPListener(0, "127.0.0.1")
        listener.connect()
        listener.disconnect()

    def main_window():
        # Importing the screens is not enough: only opening the window shows
        # whether the files of the toolkit are all inside the package.
        import tkinter as tk
        from .gui.app import DPPGManagerApp
        with tempfile.TemporaryDirectory() as tmp:
            before = os.environ.get("DPPG_MANAGER_DB")
            os.environ["DPPG_MANAGER_DB"] = os.path.join(tmp, "window.db")
            try:
                try:
                    application = DPPGManagerApp()
                except tk.TclError as exc:
                    if "display" in str(exc).lower():
                        say("      (no display: window not opened)")
                        return
                    raise
                application.root.update()
                application._show_capture()
                application.root.update()
                application.db.close()
                application.root.destroy()
            finally:
                if before is None:
                    os.environ.pop("DPPG_MANAGER_DB", None)
                else:
                    os.environ["DPPG_MANAGER_DB"] = before

    check("analysis and curve fit", analysis)
    check("database, safety copy and PDF", database_and_pdf)
    check("interface modules", interface_modules)
    check("main window and capture screen", main_window)

    say("SELF-TEST " + ("FAILED: " + ", ".join(failures) if failures else "OK"))
    return 1 if failures else 0
