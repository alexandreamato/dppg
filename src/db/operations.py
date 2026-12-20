"""CRUD operations for D-PPG Manager database."""

import zlib
import struct
import unicodedata
from datetime import date, datetime
from typing import Iterable, List, Optional

from sqlalchemy.orm import Session

from sqlalchemy import func

from .schema import (Patient, Exam, ExamChannel, Settings, default_db_path, get_engine,
                     get_session)
from ..models import PPGBlock
from ..analysis import calculate_parameters


class DatabaseOps:
    """Database operations wrapper."""

    def __init__(self, db_path=None):
        # Resolved now, not when the module was imported: DPPG_MANAGER_DB set
        # later (tests, the self-test) must still keep the real database out.
        self.path = db_path or default_db_path()
        self.engine = get_engine(self.path)
        self.session = get_session(self.engine)

    def close(self):
        self.session.close()
        # Releases the file itself; on Windows it stays locked otherwise.
        self.engine.dispose()

    def _commit(self):
        """Commit, and leave the session usable if the commit fails.

        Without the rollback a single failed write (disk full, locked file)
        poisons the session: every later operation raises until the app is
        restarted.
        """
        try:
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise

    # ---- Settings ----

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.session.query(Settings).filter_by(key=key).first()
        return row.value if row else default

    def set_setting(self, key: str, value: str):
        row = self.session.query(Settings).filter_by(key=key).first()
        if row:
            row.value = value
        else:
            self.session.add(Settings(key=key, value=value))
        self._commit()

    def set_settings(self, values: dict):
        """Save several settings together: all of them or none."""
        try:
            with self.session.no_autoflush:
                existing = {r.key: r for r in self.session.query(Settings).all()}
                for key, value in values.items():
                    if key in existing:
                        existing[key].value = value
                    else:
                        self.session.add(Settings(key=key, value=value))
        except Exception:
            self.session.rollback()
            raise
        self._commit()

    def get_all_settings(self) -> dict:
        rows = self.session.query(Settings).all()
        return {r.key: r.value for r in rows}

    # ---- Patients ----

    def add_patient(self, last_name: str, first_name: str, **kwargs) -> Patient:
        patient = Patient(last_name=last_name, first_name=first_name, **kwargs)
        self.session.add(patient)
        self._commit()
        return patient

    def update_patient(self, patient_id: int, **kwargs):
        patient = self.session.get(Patient, patient_id)
        if patient:
            for k, v in kwargs.items():
                setattr(patient, k, v)
            patient.updated_at = datetime.now()
            self._commit()

    def delete_patient(self, patient_id: int):
        patient = self.session.get(Patient, patient_id)
        if patient:
            self.session.delete(patient)
            self._commit()

    def get_patient(self, patient_id: int) -> Optional[Patient]:
        return self.session.get(Patient, patient_id)

    def search_patients(self, query: str = "") -> List[Patient]:
        """Patients whose name or document contains every word of the query.

        Matching ignores case and accents ("joao" finds "João"), which SQLite's
        LIKE does not do for non-ASCII letters.
        """
        patients = self.list_patients()
        words = _fold(query).split()
        if not words:
            return patients
        result = []
        for p in patients:
            haystack = _fold(f"{p.first_name} {p.last_name} {p.id_number or ''}")
            if all(w in haystack for w in words):
                result.append(p)
        return result

    def list_patients(self) -> List[Patient]:
        return self.session.query(Patient).order_by(Patient.last_name, Patient.first_name).all()

    # ---- Exams ----

    def add_exam(self, patient_id: int, exam_date: date = None,
                 complaints: str = "", diagnosis_text: str = "") -> Exam:
        exam = Exam(
            patient_id=patient_id,
            exam_date=exam_date or date.today(),
            complaints=complaints,
            diagnosis_text=diagnosis_text,
        )
        self.session.add(exam)
        self._commit()
        return exam

    def save_exam_with_blocks(self, patient_id: int, blocks: Iterable[PPGBlock],
                              exam_date: date = None) -> Exam:
        """Create an exam and all of its channels in one transaction.

        Either the whole exam is stored or nothing is: a failure halfway must
        not leave an exam with only some of its channels.
        """
        exam = Exam(patient_id=patient_id, exam_date=exam_date or date.today(),
                    complaints="", diagnosis_text="")
        try:
            self.session.add(exam)
            self.session.flush()
            for block in blocks:
                self.session.add(self._channel_from_block(exam.id, block))
            self.session.commit()
        except Exception:
            self.session.rollback()
            raise
        return exam

    def update_exam(self, exam_id: int, **kwargs):
        exam = self.session.get(Exam, exam_id)
        if exam:
            for k, v in kwargs.items():
                setattr(exam, k, v)
            exam.updated_at = datetime.now()
            self._commit()

    def delete_exam(self, exam_id: int):
        exam = self.session.get(Exam, exam_id)
        if exam:
            self.session.delete(exam)
            self._commit()

    def get_exam(self, exam_id: int) -> Optional[Exam]:
        return self.session.get(Exam, exam_id)

    def list_exams(self, patient_id: int) -> List[Exam]:
        return (self.session.query(Exam)
                .filter_by(patient_id=patient_id)
                .order_by(Exam.exam_date.desc(), Exam.id.desc())
                .all())

    def exam_summary(self) -> dict:
        """{patient_id: (number of exams, date of the latest)} in one query."""
        rows = (self.session.query(Exam.patient_id, func.count(Exam.id), func.max(Exam.exam_date))
                .group_by(Exam.patient_id).all())
        return {pid: (count, latest) for pid, count, latest in rows}

    def list_all_exams(self) -> List[Exam]:
        """Every exam, by patient and date; for the research export."""
        return (self.session.query(Exam)
                .order_by(Exam.patient_id, Exam.exam_date, Exam.id).all())

    # ---- Exam Channels ----

    def add_channel_from_block(self, exam_id: int, block: PPGBlock) -> ExamChannel:
        """Save a PPGBlock as an ExamChannel in the database."""
        channel = self._channel_from_block(exam_id, block)
        self.session.add(channel)
        self._commit()
        return channel

    @staticmethod
    def _channel_from_block(exam_id: int, block: PPGBlock) -> ExamChannel:
        # Compress samples
        samples_bytes = struct.pack(f"<{len(block.samples)}H", *block.samples)
        samples_blob = zlib.compress(samples_bytes)

        # Calculate parameters
        params = calculate_parameters(block)

        return ExamChannel(
            exam_id=exam_id,
            label_byte=block.label_byte,
            label_desc=block.label_desc,
            exam_number=block.exam_number,
            sample_count=len(block.samples),
            samples_blob=samples_blob,
            hw_baseline=block.hw_baseline,
            hw_peak_index=block.hw_peak_index,
            hw_end_index=block.hw_end_index,
            hw_amplitude=block.hw_amplitude,
            hw_To_samples=block.hw_To_samples,
            hw_Th_samples=block.hw_Th_samples,
            hw_Ti=block.hw_Ti,
            hw_Fo_x100=block.hw_Fo_x100,
            hw_flags=block.hw_flags,
            To=params.To if params else None,
            Th=params.Th if params else None,
            Ti=params.Ti if params else None,
            Vo=params.Vo if params else None,
            Fo=params.Fo if params else None,
            peak_index=params.peak_index if params else None,
            baseline_value=params.baseline_value if params else None,
            peak_value=params.peak_value if params else None,
        )

    def get_channel_samples(self, channel: ExamChannel) -> List[int]:
        """Decompress and return samples from an ExamChannel."""
        if not channel.samples_blob:
            return []
        try:
            raw = zlib.decompress(channel.samples_blob)
        except zlib.error:
            # A damaged curve must not take the whole exam (or the patient's
            # other exams) with it: the channel shows up without a signal.
            return []
        count = len(raw) // 2
        raw = raw[:count * 2]
        return list(struct.unpack(f"<{count}H", raw))

    def channel_to_block(self, channel: ExamChannel) -> PPGBlock:
        """Convert an ExamChannel back to a PPGBlock for analysis/display."""
        samples = self.get_channel_samples(channel)
        # trim=False: the stored samples were already cleaned at capture time;
        # trimming again could shorten the signal and change the results.
        block = PPGBlock(channel.label_byte, samples, channel.exam_number, trim=False)
        block.hw_baseline = channel.hw_baseline
        block.hw_peak_index = channel.hw_peak_index
        block.hw_end_index = channel.hw_end_index
        block.hw_amplitude = channel.hw_amplitude
        block.hw_To_samples = channel.hw_To_samples
        block.hw_Th_samples = channel.hw_Th_samples
        block.hw_Ti = channel.hw_Ti
        block.hw_Fo_x100 = channel.hw_Fo_x100
        block.hw_flags = channel.hw_flags
        return block


def _fold(text: str) -> str:
    """Lowercase and strip accents, for accent-insensitive matching."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()
