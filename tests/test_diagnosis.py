import pytest

from src.diagnosis.classifier import (
    classify_channel, classify_pump, tourniquet_comparison, VenousGrade,
)
from src.diagnosis.text_generator import generate_diagnosis, generate_classification_table


@pytest.mark.parametrize("to,grade", [
    (25.1, VenousGrade.NORMAL), (25.0, VenousGrade.GRADE_I), (20.1, VenousGrade.GRADE_I),
    (20.0, VenousGrade.GRADE_II), (10.1, VenousGrade.GRADE_II), (10.0, VenousGrade.GRADE_III),
])
def test_grade_boundaries(to, grade):
    assert classify_channel(to) == grade


def test_pump():
    assert classify_pump(3.0) == "normal" and classify_pump(2.9) == "patológica"


@pytest.mark.parametrize("without,with_,expected", [
    (10, 14, "melhora"),        # +4 s, +40%
    (10, 12.5, "sem_alteracao"),  # +25% but only 2.5 s
    (30, 34, "sem_alteracao"),    # +4 s but only 13%
    (20, 15, "piora"),
    (0, 15, "sem_alteracao"),
])
def test_tourniquet_needs_both_thresholds(without, with_, expected):
    assert tourniquet_comparison(without, with_) == expected


def ch(to, vo=5.0):
    return {"To": to, "Th": 5.0, "Ti": 10.0, "Vo": vo, "Fo": 30.0}


def test_improvement_from_abnormal_suggests_superficial_reflux():
    text = generate_diagnosis({0xDF: ch(12), 0xE0: ch(28)})
    assert "refluxo em sistema venoso superficial" in text
    assert "melhora ao garrote indicando refluxo superficial" in text


def test_improvement_from_normal_draws_no_inference():
    text = generate_diagnosis({0xDF: ch(30), 0xE0: ch(40)})
    assert "refluxo" not in text
    assert "função venosa adequada em MIE" in text.lower() or "Função venosa adequada em MIE" in text


def test_worsening_that_stays_normal_draws_no_inference():
    text = generate_diagnosis({0xE1: ch(45), 0xE2: ch(30)})
    assert "profunda" not in text


def test_single_channel_and_empty():
    assert generate_diagnosis({}) == ""
    text = generate_diagnosis({0xE2: ch(8, vo=1.0)})
    assert "grau III" in text and "insuficiente" in text


def test_classification_table():
    rows = generate_classification_table({0xDF: ch(30), 0xE2: ch(15, vo=2)})
    assert rows == [
        {"limb": "MIE", "tourniquet": "s/ Tq", "grade": "Normal", "pump": "Adequada"},
        {"limb": "MID", "tourniquet": "c/ Tq", "grade": "Grau II", "pump": "Patológica"},
    ]


# --- findings of the external review -------------------------------------

def test_tourniquet_uses_unrounded_values():
    assert tourniquet_comparison(22.75, 26.25) == "melhora"       # +3.5 s, +15.4%
    assert tourniquet_comparison(22.8, 26.2) == "sem_alteracao"   # what rounding gave


def test_exactly_three_seconds_is_not_more_than_three():
    assert 8.8 - 5.8 > 3.0                                        # binary rounding
    assert tourniquet_comparison(5.8, 8.8) == "sem_alteracao"


def test_text_compares_exact_values_when_given():
    without = {**ch(22.8), "To_exact": 22.75}
    with_ = {**ch(26.2), "To_exact": 26.25}
    assert "melhora significativa" in generate_diagnosis({0xDF: without, 0xE0: with_})
    assert "sem alteração" in generate_diagnosis({0xDF: ch(22.8), 0xE0: ch(26.2)})


@pytest.mark.parametrize("to", [30, 8])
def test_tourniquet_only_gives_no_conclusion_about_the_limb(to):
    text = generate_diagnosis({0xE2: ch(to)})
    conclusion = text.split("Conclusão:")[1]
    assert "apenas a medida com garrote" in conclusion
    assert "não se conclui" in conclusion
    assert "Função venosa adequada" not in text
    assert "Insuficiência venosa" not in conclusion
