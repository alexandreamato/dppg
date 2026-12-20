"""Derived indices: quality of a measurement and tourniquet correction."""
from conftest import synthetic_samples
from src.analysis import calculate_parameters
from src.derived import (assess_quality, tourniquet_correction, tourniquet_correction_text,
                         GOOD, CHECK, REPEAT)
from src.models import PPGBlock


def measured(samples, flags=0):
    block = PPGBlock(0xDF, samples, 100)
    block.hw_baseline, block.hw_peak_index, block.hw_amplitude = 2000, 72, 150
    block.hw_To_samples, block.hw_Th_samples, block.hw_Ti, block.hw_Fo_x100 = 100, 20, 12, 4500
    block.hw_end_index, block.hw_flags = 172, flags
    return block, calculate_parameters(block)


def test_eight_regular_movements_and_a_clean_refilling_are_good():
    quality = assess_quality(*measured(synthetic_samples(movements=8)))
    assert (quality.verdict, quality.movements, quality.remarks) == (GOOD, 8, [])
    assert quality.summary() == "8 movimentos regulares, sem artefatos."


def test_one_movement_more_or_less_is_not_worth_a_remark():
    assert assess_quality(*measured(synthetic_samples(movements=7))).verdict == GOOD


def test_few_movements_ask_for_the_measurement_again():
    quality = assess_quality(*measured(synthetic_samples(movements=4)))
    assert quality.verdict == REPEAT and "Só 4 movimentos" in quality.summary()
    quality = assess_quality(*measured(synthetic_samples(movements=6)))
    assert quality.verdict == CHECK and "6 movimentos" in quality.summary()


def test_signal_too_weak_to_measure_anything():
    block = PPGBlock(0xDF, synthetic_samples(amplitude=10, movements=8), 100)
    quality = assess_quality(block, calculate_parameters(block))
    assert quality.verdict == REPEAT and "Sinal quase ausente" in quality.summary()


def test_leg_moving_during_the_refilling():
    samples = synthetic_samples(movements=8)
    for i in range(90, 150, 10):                             # six jolts on the way down
        samples[i] += 30
    quality = assess_quality(*measured(samples))
    assert quality.verdict == REPEAT and "Artefatos de movimento" in quality.summary()


def test_exercise_started_without_rest():
    samples = synthetic_samples(movements=8)[15:]            # recording starts mid-movement
    block = PPGBlock(0xDF, samples, 100)
    quality = assess_quality(block, calculate_parameters(block))
    assert quality.verdict == REPEAT and "Sem repouso" in quality.summary()


def test_endpoint_not_found_by_the_device_is_a_remark():
    quality = assess_quality(*measured(synthetic_samples(movements=8), flags=0x80))
    assert quality.verdict == CHECK and "fim do reenchimento" in quality.summary()


def test_curve_that_cannot_be_analysed_is_still_judged():
    assert assess_quality(PPGBlock(0xDF, [2000] * 20, 1), None).verdict == REPEAT
    assert assess_quality(PPGBlock(0xDF, [2000] * 200, 1), None).verdict == REPEAT


def test_share_of_the_deficit_the_tourniquet_corrects():
    assert tourniquet_correction(15.0, 20.0) == 50           # half way to 25 s
    assert tourniquet_correction(15.0, 30.0) == 100          # capped: back to normal
    assert tourniquet_correction(15.0, 15.0) == 0
    assert tourniquet_correction(15.0, 12.0) == -30
    assert tourniquet_correction(26.0, 30.0) is None         # no deficit to correct
    assert tourniquet_correction(25.0, 30.0) is None
    assert tourniquet_correction_text(15.0, 20.0) == "garrote corrige 50% do déficit"
    assert tourniquet_correction_text(15.0, 12.0) == "garrote não corrige o déficit"
    assert tourniquet_correction_text(26.0, 30.0) == ""


def test_full_correction_is_not_called_normal_at_exactly_the_limit():
    # 25 s is still Grau I: normal starts above it.
    assert tourniquet_correction_text(15.0, 25.0) == "com garrote o To chega ao limite de 25 s"
    assert tourniquet_correction_text(15.0, 30.0) == "com garrote o To passa de 25 s (faixa normal)"


def test_good_exercise_without_a_refilling_is_not_a_good_measurement():
    samples = synthetic_samples(movements=8)[:12 + 60 + 6]   # stopped right after the peak
    block = PPGBlock(0xDF, samples, 100)
    quality = assess_quality(block, calculate_parameters(block))
    assert quality.verdict == REPEAT and "sem reenchimento" in quality.summary()
