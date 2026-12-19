"""Shared fixtures. Every signal here is synthetic: no patient data in the tests."""
import gc
import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.models import PPGBlock  # noqa: E402

GS, EOT = 0x1D, 0x04


@pytest.fixture(autouse=True)
def _collect_tk_leftovers_in_the_main_thread():
    """Tk objects must be freed by the thread that created them.

    Screens leave reference cycles behind. If the collector happens to run
    inside a connection thread of a later test, Tcl aborts the whole process.
    """
    yield
    gc.collect()


def synthetic_samples(tau_s=8.0, amplitude=150, baseline=2000, recovery=220, movements=0):
    """Rest, 15 s of exercise ramp, then an exponential recovery (4 Hz).

    With `movements`, the ramp carries one dip for each dorsiflexion, as the
    real curves do; the baseline, the peak and the recovery stay the same.
    """
    rest = [baseline] * 12
    ramp = [int(baseline + amplitude * i / 60) for i in range(60)]
    for k in range(movements):
        at = 4 + k * 7
        for i in (at, at + 1):
            ramp[i] -= int(0.15 * amplitude)
    decay = [int(baseline + amplitude * math.exp(-i / (tau_s * 4))) for i in range(recovery)]
    return rest + ramp + decay


def metadata(baseline=2000, exam=1234, to_samples=100, th_samples=20, amplitude=150,
             fo_x100=4500, peak_raw=65, ti=12, flags=0):
    """The 19-byte trailer the device sends after the samples."""
    return bytes([GS, baseline & 0xFF, baseline >> 8, 0, 0, 0, GS, exam & 0xFF, exam >> 8,
                  to_samples, th_samples, amplitude & 0xFF, amplitude >> 8,
                  fo_x100 & 0xFF, fo_x100 >> 8, peak_raw, ti, flags, EOT])


def raw_block(label=0xDF, samples=None, meta=None):
    """One exported channel exactly as it arrives on the wire."""
    samples = synthetic_samples() if samples is None else samples
    out = bytearray([0x1B, 0x4C, label, 0x04, 0x01, GS, 0x00,
                     len(samples) & 0xFF, len(samples) >> 8])
    for v in samples:
        out += bytes([v & 0xFF, v >> 8])
    out += metadata() if meta is None else meta
    return bytes(out)


@pytest.fixture
def four_blocks():
    """A full exam: four channels with different refilling speeds."""
    spec = {0xDF: (6, 150), 0xE0: (14, 170), 0xE1: (11, 90), 0xE2: (4, 50)}
    return {lb: PPGBlock(lb, synthetic_samples(tau, amp), 100 + i)
            for i, (lb, (tau, amp)) in enumerate(spec.items())}
