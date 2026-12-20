"""Indices derived from the curves, beyond the standard parameters.

Research aids, not validated against any reference: the quality of a
measurement (should it be repeated while the patient is still in the room?)
and how much of the refilling deficit the tourniquet corrects.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import numpy as np

from .config import ESTIMATED_SAMPLING_RATE
from .models import PPGBlock, PPGParameters

NORMAL_TO_S = 25.0            # same limit as the classification
EXPECTED_MOVEMENTS = 8        # the device paces eight dorsiflexions, one every 2 s

GOOD, CHECK, REPEAT = "Boa", "Conferir", "Repetir"


@dataclass
class Quality:
    """What the curve itself says about how the measurement went."""
    verdict: str = GOOD
    movements: int = 0
    rhythm_cv: Optional[float] = None       # % variation of the interval between movements
    remarks: List[Tuple[str, str]] = field(default_factory=list)   # (CHECK or REPEAT, text)

    def summary(self) -> str:
        if not self.remarks:
            return f"{self.movements} movimentos regulares, sem artefatos."
        return " ".join(text for _, text in self.remarks)


def assess_quality(block: PPGBlock, params: Optional[PPGParameters] = None) -> Quality:
    """Judge a measurement from its curve: exercise, baseline and artifacts."""
    samples = np.asarray(block.samples, dtype=float)
    quality = Quality()

    def remark(level, text):
        quality.remarks.append((level, text))

    if len(samples) < 40:
        remark(REPEAT, "Gravação curta demais.")
        quality.verdict = REPEAT
        return quality

    if params is not None and params.peak_value > params.baseline_value:
        baseline, peak_index = params.baseline_value, params.peak_index
        amplitude = params.peak_value - params.baseline_value
    else:
        baseline = float(samples[:5].mean())
        peak_index = int(np.argmax(samples))
        amplitude = float(samples[peak_index] - baseline)
    peak_index = min(max(peak_index, 0), len(samples) - 1)

    if amplitude <= 0 or baseline <= 0 or amplitude / baseline * 100 < 1.0:
        remark(REPEAT, "Sinal quase ausente (Vo abaixo de 1%): confira a posição do sensor.")
        quality.verdict = REPEAT
        return quality

    if len(samples) - peak_index < 10:
        remark(REPEAT, "Gravação terminou logo depois do exercício: sem reenchimento "
                       "para medir.")

    # Rest before the exercise: the level every other number is measured from
    start_level = float(samples[:5].mean())
    moved = np.where(np.abs(samples[:peak_index] - start_level) > 0.05 * amplitude)[0]
    rest = int(moved[0]) if len(moved) else peak_index
    if rest < 4:
        remark(REPEAT, "Sem repouso antes do exercício: a linha de base não é confiável.")
    elif rest < 8:
        remark(CHECK, f"Repouso curto antes do exercício ({rest / ESTIMATED_SAMPLING_RATE:.0f} s).")

    # Dorsiflexions: one dip of the detrended curve for each movement
    exercise = samples[:peak_index + 1]
    window = 9
    padded = np.pad(exercise, window // 2, mode="edge")
    trend = np.convolve(padded, np.ones(window) / window, mode="valid")
    dips = _dips(trend - exercise, max(0.05 * amplitude, 3.0))
    quality.movements = len(dips)
    if len(dips) > 2:
        intervals = np.diff(dips)
        quality.rhythm_cv = float(intervals.std() / intervals.mean() * 100)
    if quality.movements <= EXPECTED_MOVEMENTS - 3:
        remark(REPEAT, f"Só {quality.movements} movimentos reconhecidos (esperados "
                       f"{EXPECTED_MOVEMENTS}).")
    elif abs(quality.movements - EXPECTED_MOVEMENTS) >= 2:
        remark(CHECK, f"{quality.movements} movimentos reconhecidos (esperados "
                      f"{EXPECTED_MOVEMENTS}).")
    if quality.rhythm_cv is not None and quality.rhythm_cv > 25:
        remark(CHECK, "Movimentos fora do ritmo.")

    # Refilling should only go down: steps up are the leg or the sensor moving
    refilling = samples[peak_index:]
    steps_up = int((np.diff(refilling) > 0.03 * amplitude).sum())
    if steps_up >= 5:
        remark(REPEAT, f"Artefatos de movimento no reenchimento ({steps_up}).")
    elif steps_up >= 2:
        remark(CHECK, f"Artefatos de movimento no reenchimento ({steps_up}).")

    if len(refilling) >= 8:
        end_level = (float(refilling[-8:].mean()) - baseline) / amplitude * 100
        if end_level < -50:
            remark(CHECK, "A curva terminou bem abaixo do nível inicial (deriva).")
    if block.hw_flags is not None and block.hw_flags & 0x80:
        remark(CHECK, "O aparelho não encontrou o fim do reenchimento sozinho.")

    levels = {level for level, _ in quality.remarks}
    quality.verdict = REPEAT if REPEAT in levels else CHECK if CHECK in levels else GOOD
    return quality


def _dips(signal: np.ndarray, prominence: float) -> List[int]:
    """Indices of the peaks of `signal` that stand out by at least `prominence`."""
    from scipy.signal import find_peaks
    found, _ = find_peaks(signal, prominence=prominence, distance=4)
    return [int(i) for i in found]


def tourniquet_correction(to_without: float, to_with: float) -> Optional[float]:
    """Share of the refilling deficit that the tourniquet corrects, in %.

    The deficit is what the refilling time without the tourniquet lacks to
    reach the normal limit. 100 means the tourniquet brought the time to the
    normal range; 0 or less, that it corrected nothing. None when there is no
    deficit to correct.
    """
    if to_without is None or to_with is None or to_without <= 0:
        return None
    deficit = NORMAL_TO_S - to_without
    if deficit <= 0:
        return None
    return round(min((to_with - to_without) / deficit * 100, 100.0), 0)


def tourniquet_correction_text(to_without: float, to_with: float) -> str:
    """Short phrase for the screens and the report; empty when it does not apply."""
    share = tourniquet_correction(to_without, to_with)
    if share is None:
        return ""
    if share <= 0:
        return "garrote não corrige o déficit"
    if share >= 100:
        # 25 s is still Grau I (normal is above 25 s): not "normalized".
        if to_with > NORMAL_TO_S:
            return "com garrote o To passa de 25 s (faixa normal)"
        return "com garrote o To chega ao limite de 25 s"
    return f"garrote corrige {share:.0f}% do déficit"
