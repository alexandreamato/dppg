"""
Exportação de dados PPG para CSV e JSON.

Este módulo fornece funções para salvar os dados capturados
em diferentes formatos de arquivo.
"""

import json
from datetime import datetime
from typing import List, Optional

from .config import ESTIMATED_SAMPLING_RATE
from .models import PPGBlock
from .analysis import calculate_parameters


def export_csv(
    blocks: List[PPGBlock],
    raw_samples: Optional[List[int]] = None,
    filename: Optional[str] = None
) -> str:
    """
    Exporta blocos PPG para formato CSV.

    Args:
        blocks: Lista de blocos PPG
        raw_samples: Amostras brutas (fallback)
        filename: Nome do arquivo (gerado automaticamente se None)

    Returns:
        Nome do arquivo criado

    Raises:
        ValueError: Se não houver dados para exportar
    """
    total_samples = sum(len(b.samples) for b in blocks)
    if raw_samples:
        total_samples += len(raw_samples)

    if total_samples == 0:
        raise ValueError("Nenhum dado para exportar")

    if filename is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"ppg_data_{timestamp}.csv"

    with open(filename, 'w', encoding='utf-8', newline='') as f:
        f.write("block,exam_number,label,sample_index,value\n")

        # Salvar blocos parseados
        for block_idx, block in enumerate(blocks):
            exam_str = str(block.exam_number) if block.exam_number else ""
            for sample_idx, val in enumerate(block.samples):
                f.write(f"{block_idx},{exam_str},L{block.label_char},{sample_idx},{val}\n")

        # Salvar amostras brutas (se houver)
        if raw_samples:
            for sample_idx, val in enumerate(raw_samples):
                f.write(f"raw,,raw,{sample_idx},{val}\n")

    return filename


def export_json(
    blocks: List[PPGBlock],
    raw_samples: Optional[List[int]] = None,
    filename: Optional[str] = None
) -> str:
    """
    Exporta blocos PPG para formato JSON estruturado.

    Args:
        blocks: Lista de blocos PPG
        raw_samples: Amostras brutas (fallback)
        filename: Nome do arquivo (gerado automaticamente se None)

    Returns:
        Nome do arquivo criado

    Raises:
        ValueError: Se não houver dados para exportar
    """
    if not blocks and not raw_samples:
        raise ValueError("Nenhum dado para exportar")

    if filename is None:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"ppg_data_{timestamp}.json"

    blocks_data = []
    for i, block in enumerate(blocks):
        params = calculate_parameters(block)
        block_data = {
            "index": i,
            "label": f"L{block.label_char}",
            "label_byte": block.label_byte,
            "label_desc": block.label_desc,
            "exam_number": block.exam_number,
            "timestamp": block.timestamp.isoformat(),
            "duration_seconds": block.get_duration_seconds(),
            "sample_count": len(block.samples),
            "samples": block.samples,
            "samples_ppg_percent": block.to_ppg_percent(),
            "trimmed_count": block.trimmed_count,
            "samples_raw": block.samples_raw if block.trimmed_count > 0 else None,
            "metadata_hex": block.metadata_raw.hex() if block.metadata_raw else None,
            "hw_metadata": {
                "baseline": block.hw_baseline,
                "peak_index": block.hw_peak_index,
                "end_index": block.hw_end_index,
                "amplitude": block.hw_amplitude,
                "To_samples": block.hw_To_samples,
                "Th_samples": block.hw_Th_samples,
                "Ti_s": block.hw_Ti,
                "Fo_x100": block.hw_Fo_x100,
                "flags": block.hw_flags,
            } if getattr(block, 'hw_baseline', None) is not None else None,
            "parameters": params.to_dict() if params else None,
        }
        blocks_data.append(block_data)

    data = {
        "export_timestamp": datetime.now().isoformat(),
        "sampling_rate_hz": ESTIMATED_SAMPLING_RATE,
        "blocks": blocks_data,
        "raw_samples": raw_samples if raw_samples else None,
    }

    with open(filename, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=2)

    return filename


COHORT_COLUMNS = [
    "patient_id", "sex", "birth_date", "age_at_exam", "exam_id", "exam_date",
    "channel", "limb", "tourniquet", "device_exam_number", "samples",
    "To_s", "Th_s", "Ti_s", "Vo_percent", "Fo_percent_s", "tau_s",
    "grade", "pump", "hardware_assisted", "app_version",
]

_LIMB = {0xE2: ("right", "yes"), 0xE1: ("right", "no"),
         0xE0: ("left", "yes"), 0xDF: ("left", "no")}


def export_cohort_csv(db, filename: str, include_names: bool = False) -> int:
    """One row per stored curve, for every exam in the database.

    Parameters are computed again with the current analysis, so the file says
    what this version of the application reports. Names and document numbers
    stay out unless asked for: the file is meant for research tables.
    Returns the number of rows written.
    """
    import csv
    from . import __version__
    from .diagnosis.classifier import classify_channel, classify_pump

    columns = list(COHORT_COLUMNS)
    if include_names:
        columns[1:1] = ["last_name", "first_name", "document"]

    def number(value, digits):
        return "" if value is None else f"{value:.{digits}f}"

    rows = 0
    with open(filename, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        for exam in db.list_all_exams():
            patient = exam.patient
            born = patient.date_of_birth
            age = ""
            if born and exam.exam_date:
                age = exam.exam_date.year - born.year - (
                    (exam.exam_date.month, exam.exam_date.day) < (born.month, born.day))
            for channel in exam.channels:
                block = db.channel_to_block(channel)
                p = calculate_parameters(block)
                limb, tourniquet = _LIMB.get(channel.label_byte, ("", ""))
                row = {
                    "patient_id": patient.id,
                    "sex": patient.gender or "",
                    # The full date identifies; the age at the exam is enough
                    # for a research table.
                    "birth_date": born.isoformat() if born and include_names else "",
                    "age_at_exam": age,
                    "exam_id": exam.id,
                    "exam_date": exam.exam_date.isoformat() if exam.exam_date else "",
                    "channel": block.label_desc,
                    "limb": limb,
                    "tourniquet": tourniquet,
                    "device_exam_number": block.exam_number or "",
                    "samples": len(block.samples),
                    "To_s": number(p.To if p else None, 1),
                    "Th_s": number(p.Th if p else None, 1),
                    "Ti_s": number(p.Ti if p else None, 0),
                    "Vo_percent": number(p.Vo if p else None, 1),
                    "Fo_percent_s": number(p.Fo if p else None, 0),
                    "tau_s": number(p.tau if p else None, 2),
                    "grade": classify_channel(p.To).value if p else "",
                    "pump": classify_pump(p.Vo) if p else "",
                    "hardware_assisted": ("yes" if p.hardware_assisted else "no") if p else "",
                    "app_version": __version__,
                }
                if include_names:
                    row.update(last_name=patient.last_name, first_name=patient.first_name,
                               document=patient.id_number or "")
                writer.writerow(row)
                rows += 1
    return rows
