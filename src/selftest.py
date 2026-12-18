"""Self-test of the packaged application: `DPPG Manager --self-test`.

The test suite runs on the source tree, so it cannot tell whether the packaged
application carries everything it needs. This runs inside the package itself and
exercises what a missing dependency would break: the curve fit, the database
and the PDF. It uses a synthetic signal and a temporary folder only.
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


def run() -> int:
    """Return 0 when everything works, 1 otherwise. Prints one line per check."""
    failures = []

    def check(name, func):
        try:
            func()
            print(f"ok    {name}")
        except Exception as exc:  # o autoteste relata qualquer falha
            failures.append(name)
            print(f"FAIL  {name}: {type(exc).__name__}: {exc}")

    from .models import PPGBlock
    block = PPGBlock(0xDF, _synthetic_samples())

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
            finally:
                db.close()
            pdf = os.path.join(folder, "selftest.pdf")
            generate_report_pdf(
                filepath=pdf, patient_name="Teste, Autoteste", patient_dob="",
                patient_gender="", patient_id="", exam_date=date(2026, 1, 2),
                blocks={0xDF: block}, complaints="", diagnosis_text="Autoteste.")
            assert os.path.getsize(pdf) > 10000, "PDF too small"

    def interface_modules():
        from .gui import app  # noqa: F401  (imports every screen; opens no window)

    check("analysis and curve fit", analysis)
    check("database and PDF", database_and_pdf)
    check("interface modules", interface_modules)

    print("SELF-TEST " + ("FAILED: " + ", ".join(failures) if failures else "OK"))
    sys.stdout.flush()
    return 1 if failures else 0
