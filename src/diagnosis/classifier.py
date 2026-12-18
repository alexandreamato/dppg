"""Classification of D-PPG results into diagnostic grades."""

from enum import Enum
from typing import Optional


class VenousGrade(Enum):
    NORMAL = "Normal"
    GRADE_I = "Grau I"
    GRADE_II = "Grau II"
    GRADE_III = "Grau III"


def classify_channel(To: float) -> VenousGrade:
    """Classify venous function based on To (refilling time).

    Criteria from VASOSCREEN standard:
        To > 25s  -> Normal
        20 < To <= 25s -> Grade I
        10 < To <= 20s -> Grade II
        To <= 10s -> Grade III
    """
    if To > 25:
        return VenousGrade.NORMAL
    elif To > 20:
        return VenousGrade.GRADE_I
    elif To > 10:
        return VenousGrade.GRADE_II
    else:
        return VenousGrade.GRADE_III


def classify_pump(Vo: float) -> str:
    """Classify muscular pump function based on Vo (pump power).

    Criteria:
        Vo >= 3% -> Normal
        Vo < 3%  -> Pathological
    """
    if Vo >= 3.0:
        return "normal"
    else:
        return "patológica"


# A change with the tourniquet counts only when it is large in both absolute
# and relative terms. Every screen and the PDF use tourniquet_comparison(), so
# the diagnosis text and the advanced-analysis lines can never disagree.
TOURNIQUET_MIN_DELTA_S = 3.0
TOURNIQUET_MIN_PCT = 15.0

TOURNIQUET_LABEL = {
    "melhora": "melhora significativa",
    "piora": "piora significativa",
    "sem_alteracao": "sem alteração significativa",
}


def tourniquet_comparison(To_without: float, To_with: float) -> str:
    """Compare To values with and without tourniquet.

    Significant when |ΔTo| > 3 s AND |ΔTo| / To_without > 15%.

    Returns "melhora" (To increased), "piora" (To decreased) or "sem_alteracao".
    """
    if To_without is None or To_with is None or To_without <= 0:
        return "sem_alteracao"
    diff = To_with - To_without
    pct = abs(diff / To_without) * 100

    # The margin keeps binary rounding (8.8 - 5.8 = 3.0000000000000004) from
    # turning a difference of exactly 3 s into "more than 3 s".
    eps = 1e-9
    if abs(diff) > TOURNIQUET_MIN_DELTA_S + eps and pct > TOURNIQUET_MIN_PCT + eps:
        return "melhora" if diff > 0 else "piora"
    return "sem_alteracao"
