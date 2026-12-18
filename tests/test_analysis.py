import numpy as np
import pytest

from src.analysis import (
    calculate_parameters, bilateral_asymmetry, tourniquet_effect, _calculate_tau,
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


@pytest.mark.parametrize("samples", [[], [2000] * 10, [2000] * 300, [0] * 300,
                                     list(range(2000, 2300))])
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
