"""Comparison of two exams of the same patient (before and after).

Kept outside analysis.py on purpose: nothing here changes the parameters of
an exam, it only puts two sets of them side by side.

The rule for calling a change relevant is the same one used for the
tourniquet (more than 3 s and more than 15% of the earlier To). It has no
validation for follow-up: the repeatability of the measurement between two
days was never studied with this program.
"""
from dataclasses import dataclass
from typing import Dict, List, Optional

from .analysis import exact_to
from .diagnosis.classifier import classify_channel, tourniquet_comparison
from .models import PPGParameters

# Order of the report: left limb first, without and then with tourniquet.
CHANNELS = [(0xDF, "MIE s/ Tq"), (0xE0, "MIE c/ Tq"),
            (0xE1, "MID s/ Tq"), (0xE2, "MID c/ Tq")]

VERDICT_LABEL = {
    "melhora": "To maior (melhora)",
    "piora": "To menor (piora)",
    "sem_alteracao": "sem variação relevante",
}

RULE_NOTE = ("Variação relevante: mais de 3 s e mais de 15% do To anterior, a mesma regra "
             "usada para o garrote. Não há validação desse limite para seguimento.")


@dataclass
class ChannelChange:
    """One measurement site in the two exams. Either side may be missing."""
    label_byte: int
    title: str
    before: Optional[PPGParameters]
    after: Optional[PPGParameters]

    @property
    def comparable(self) -> bool:
        return self.before is not None and self.after is not None

    @property
    def delta_to(self) -> Optional[float]:
        if not self.comparable:
            return None
        return exact_to(self.after) - exact_to(self.before)

    @property
    def delta_to_pct(self) -> Optional[float]:
        if not self.comparable or exact_to(self.before) <= 0:
            return None
        return self.delta_to / exact_to(self.before) * 100

    @property
    def delta_vo(self) -> Optional[float]:
        if not self.comparable:
            return None
        return self.after.Vo - self.before.Vo

    @property
    def grade_before(self) -> Optional[str]:
        return classify_channel(self.before.To).value if self.before else None

    @property
    def grade_after(self) -> Optional[str]:
        return classify_channel(self.after.To).value if self.after else None

    @property
    def verdict(self) -> Optional[str]:
        """"melhora", "piora" or "sem_alteracao"; None when a side is missing."""
        if not self.comparable:
            return None
        return tourniquet_comparison(exact_to(self.before), exact_to(self.after))

    @property
    def verdict_text(self) -> str:
        verdict = self.verdict
        if verdict is None:
            if self.before is None and self.after is None:
                return "—"
            return "só no exame " + ("anterior" if self.after is None else "posterior")
        return VERDICT_LABEL[verdict]


def compare(before: Dict[int, PPGParameters],
            after: Dict[int, PPGParameters]) -> List[ChannelChange]:
    """The four sites in report order, whether measured in both exams or not."""
    return [ChannelChange(lb, title, before.get(lb), after.get(lb))
            for lb, title in CHANNELS]


def summary_lines(changes: List[ChannelChange]) -> List[str]:
    """One sentence for each site measured in both exams."""
    lines = []
    for ch in changes:
        if not ch.comparable:
            continue
        pct = f", {ch.delta_to_pct:+.0f}%" if ch.delta_to_pct is not None else ""
        grade = (ch.grade_before if ch.grade_before == ch.grade_after
                 else f"{ch.grade_before} para {ch.grade_after}")
        # No arrows: the PDF fonts only have Latin-1.
        lines.append(
            f"{ch.title}: To de {ch.before.To:.1f} s para {ch.after.To:.1f} s "
            f"({ch.delta_to:+.1f} s{pct}); Vo de {ch.before.Vo:.1f}% para {ch.after.Vo:.1f}%; "
            f"{grade}; {ch.verdict_text}.")
    return lines
