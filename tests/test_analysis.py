import numpy as np
import pytest

from src.analysis import (
    calculate_parameters, bilateral_asymmetry, tourniquet_effect, _calculate_tau,
    hardware_metadata_usable, exact_to,
)
from src.models import PPGBlock, PPGParameters
from conftest import synthetic_samples


def test_software_only_parameters_are_plausible():
    p = calculate_parameters(PPGBlock(0xDF, synthetic_samples(tau_s=8, amplitude=150)))
    assert p.Vo == pytest.approx(7.5, abs=0.3)
    assert p.tau == pytest.approx(8.0, abs=0.5)
    assert p.Th == pytest.approx(8 * np.log(2), abs=0.6)
    assert 20 < p.To < 40
    assert p.peak_index == pytest.approx(71, abs=3)


def test_hardware_values_take_precedence():
    block = PPGBlock(0xDF, synthetic_samples())
    block.hw_baseline, block.hw_peak_index, block.hw_amplitude = 2000, 72, 150
    block.hw_To_samples, block.hw_Th_samples, block.hw_Ti = 100, 20, 12
    block.hw_Fo_x100, block.hw_end_index, block.hw_flags = 4500, 172, 0
    p = calculate_parameters(block)
    assert (p.To, p.Th, p.Ti, p.Fo) == (25.0, 5.0, 12, 45)
    assert p.Vo == 7.5
    assert p.To_end_index == 172


def test_hardware_peak_outside_signal_does_not_crash():
    block = PPGBlock(0xDF, synthetic_samples())
    block.hw_baseline, block.hw_peak_index, block.hw_amplitude = 2000, 9999, 150
    block.hw_To_samples, block.hw_end_index = 250, 9999 + 250
    p = calculate_parameters(block)
    assert p is not None and p.To_end_index < len(block.samples)


@pytest.mark.parametrize("samples", [[], [2000] * 10, [2000] * 300, [0] * 300])
def test_degenerate_signals_return_none_or_valid(samples):
    p = calculate_parameters(PPGBlock(0xDF, samples))
    assert p is None or (p.To > 0 and p.Vo > 0)


def test_tau_rejects_a_rising_curve():
    """A fit with negative tau is growth, not refilling; |tau| must not be reported."""
    t = np.arange(120) / 4.0
    rising = 2000 + 20 * np.exp(t / 10.0)
    assert _calculate_tau(rising, 0, 119, 2000.0, 2020.0, 4.0) is None
    decaying = 2000 + 150 * np.exp(-t / 10.0)
    assert _calculate_tau(decaying, 0, 119, 2000.0, 2150.0, 4.0) == pytest.approx(10.0, abs=0.1)


def test_asymmetry_and_tourniquet_effect():
    a = PPGParameters(To=30, Th=5, Ti=10, Vo=6, Fo=40, tau=10)
    b = PPGParameters(To=15, Th=5, Ti=10, Vo=3, Fo=40, tau=None)
    assert bilateral_asymmetry(a, b) == {"To": 50.0, "Vo": 50.0}
    assert tourniquet_effect(b, a) == {"To_pct": 100.0, "Vo_pct": 100.0}


def test_reloaded_block_is_not_trimmed_again():
    samples = synthetic_samples()
    samples[-1] = 9000  # artefact, removed at capture
    captured = PPGBlock(0xDF, samples)
    assert captured.trimmed_count == 1
    reloaded = PPGBlock(0xDF, captured.samples, trim=False)
    assert reloaded.samples == captured.samples


# --- findings of the external review -------------------------------------

def hw_block(samples=None, to_samples=100, fo_x100=4500):
    block = PPGBlock(0xDF, synthetic_samples() if samples is None else samples)
    block.hw_baseline, block.hw_peak_index, block.hw_amplitude = 2000, 72, 150
    block.hw_To_samples, block.hw_Th_samples, block.hw_Ti = to_samples, 20, 12
    block.hw_Fo_x100, block.hw_end_index, block.hw_flags = fo_x100, 72 + to_samples, 0
    return block


@pytest.mark.parametrize("samples", [
    [2000] * 12 + [2150] * 280,                      # goes up and stays there
    list(range(2000, 2300)),                         # keeps rising
])
def test_signal_that_never_recovers_has_no_parameters(samples):
    """It used to come out as To = 120 s, i.e. a normal limb."""
    assert calculate_parameters(PPGBlock(0xDF, samples)) is None


def test_metadata_that_contradicts_the_curve_is_not_used():
    flat = hw_block(samples=[2000] * 200)
    assert not hardware_metadata_usable(flat)
    assert calculate_parameters(flat) is None        # nothing to measure in a flat line

    shifted = hw_block()
    shifted.hw_peak_index = 150                      # the peak is not there
    assert not hardware_metadata_usable(shifted)
    p = calculate_parameters(shifted)
    assert p is not None and not p.hardware_assisted
    assert p.To != 25.0                              # the device's To was not printed


def test_coherent_metadata_is_used_and_flagged():
    block = hw_block()
    assert hardware_metadata_usable(block)
    p = calculate_parameters(block)
    assert p.hardware_assisted and (p.To, p.Fo) == (25.0, 45)


def test_zero_device_endpoint_falls_back_consistently():
    p = calculate_parameters(hw_block(to_samples=0, fo_x100=0))
    assert not p.hardware_assisted                   # the reader is warned
    assert p.To > 0 and p.Fo > 0 and p.tau is not None
    assert p.To_end_index > p.peak_index


def test_exact_to_survives_display_rounding():
    p = calculate_parameters(hw_block(to_samples=91))
    assert p.To == 22.8 and p.To_exact == 22.75 and exact_to(p) == 22.75
    without, with_ = p, calculate_parameters(hw_block(to_samples=105))
    assert tourniquet_effect(without, with_)["To_pct"] == 15.4
