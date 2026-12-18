"""
Análise e cálculo de parâmetros do sinal D-PPG.

Este módulo implementa os algoritmos de processamento de sinal
para extrair os parâmetros quantitativos da curva PPG.

MÉTODO: definições dos parâmetros derivadas da análise do software original e
implementadas de forma independente (nenhum código original é reproduzido):

- To: Tempo entre pico e endpoint de recuperação
      Com metadados: endpoint informado pelo aparelho
      Sem metadados: endpoint via threshold crossing a 3%
- Th: Tempo até 50% de recuperação (threshold crossing)
- Ti: Extrapolação linear adaptativa do slope inicial de recuperação
      NÃO usa threshold crossing. Usa janela de 3s ou 6s.
- Vo: Amplitude relativa ao baseline: (peak - baseline) / baseline × 100
- Fo: Integral (área sob curva) de peak a endpoint, normalizada
      NÃO é Vo × Th. É integral real com correção trapezoidal.

NOTA: o Ti usa extrapolação linear adaptativa, não cruzamento de threshold.
"""

import warnings
from typing import Optional

import numpy as np
# Importado aqui, e não dentro do ajuste, para que um pacote montado sem as
# dependências do SciPy falhe ao abrir, e não entregue laudos sem τ em silêncio.
from scipy.optimize import curve_fit

from .config import ESTIMATED_SAMPLING_RATE, AnalysisParams
from .models import PPGParameters, PPGBlock


def hardware_metadata_usable(block: PPGBlock) -> bool:
    """True when the device metadata exists and agrees with the recorded curve.

    The device reports baseline, peak position and amplitude. They are used only
    if the curve really has that peak there: a trailer that belongs to another
    curve, or a corrupt one, would otherwise print the device's numbers next to
    a signal that does not show them.
    """
    baseline = getattr(block, 'hw_baseline', None)
    peak = getattr(block, 'hw_peak_index', None)
    amplitude = getattr(block, 'hw_amplitude', None)
    if baseline is None or peak is None or amplitude is None:
        return False
    samples = block.samples
    if baseline <= 0 or amplitude <= 0 or not 0 <= peak < len(samples):
        return False
    # The peak sample equals baseline + amplitude within a few ADC units in
    # every captured exam; the window and the slack allow for that.
    around = samples[max(0, peak - 4):peak + 5]
    observed = max(around) - baseline
    return abs(observed - amplitude) <= max(10.0, 0.5 * amplitude)


def calculate_parameters(block: PPGBlock) -> Optional[PPGParameters]:
    """
    Calcula os parâmetros quantitativos da curva D-PPG.

    Usa valores do hardware (baseline, peak, endpoint) quando disponíveis
    nos metadados do protocolo. Caso contrário, calcula por software.

    Args:
        block: Bloco PPG com as amostras (e opcionalmente hw_* metadata)

    Returns:
        PPGParameters com os valores calculados, ou None se inválido
    """
    samples = np.array(block.samples, dtype=float)

    if len(samples) < 40:
        return None

    sr = ESTIMATED_SAMPLING_RATE
    has_hw = hardware_metadata_usable(block)

    # ================================================================
    # 1. BASELINE
    # ================================================================
    if has_hw:
        initial_baseline = float(block.hw_baseline)
    else:
        # Firmware baseline inferred from 45 paired exams: the device
        # uses the mean of the first ~5 resting samples (mean|Δ| = 0.6 ADC vs the
        # hardware-reported baseline; median[:10] was less accurate).
        initial_baseline = float(np.mean(samples[:5]))

    stable_baseline = float(np.median(samples[-20:]))

    # ================================================================
    # 2. PICO
    # ================================================================
    if has_hw:
        peak_idx = block.hw_peak_index
        peak_value = float(samples[peak_idx])
    else:
        # Fallback: detecção por software.
        # The firmware peak is the end-of-exercise venous-emptying maximum, which
        # satisfies samples[peak] = baseline + amplitude (verified 45/45 on paired
        # exams). We take the exercise-phase maximum of a lightly smoothed signal:
        # smoothing rejects single-sample artifacts, and restricting the search to
        # the exercise window (<=25 s) avoids late-recovery spikes that the old
        # [10%, 90%] smoothed-argmax sometimes locked onto (errors up to 40 samples).
        window = AnalysisParams.SMOOTHING_WINDOW

        exercise_start = 5
        exercise_end = min(int(25 * sr), len(samples) - 10)

        if exercise_end <= exercise_start:
            return None

        if len(samples) > window:
            smoothed = np.convolve(samples, np.ones(window) / window, mode='same')
        else:
            smoothed = samples

        peak_idx = int(exercise_start + np.argmax(smoothed[exercise_start:exercise_end]))
        peak_idx = min(peak_idx, len(samples) - 1)
        peak_value = float(samples[peak_idx])

    # ================================================================
    # 3. Vo (Venous Pump Power)
    # ================================================================
    if has_hw:
        amplitude_vo = float(block.hw_amplitude)
    else:
        amplitude_vo = peak_value - initial_baseline

    if amplitude_vo <= 0 or initial_baseline <= 0:
        return None

    Vo = (amplitude_vo / initial_baseline) * 100.0

    if Vo < AnalysisParams.MIN_AMPLITUDE:
        return None

    # ================================================================
    # 4. TEMPOS
    # ================================================================
    recovery_start = peak_idx
    recovery_samples = samples[recovery_start:]

    if len(recovery_samples) < 10:
        return None

    sample_time = 1.0 / sr

    # ----------------------------------------------------------------
    # 4a. Th
    # ----------------------------------------------------------------
    if has_hw and block.hw_Th_samples is not None and block.hw_Th_samples > 0:
        Th = block.hw_Th_samples * sample_time
    else:
        level_Th = initial_baseline + amplitude_vo * AnalysisParams.THRESHOLD_TH
        Th_samples_val = _find_crossing(recovery_samples, level_Th, direction='down')
        if Th_samples_val is None:
            Th_samples_val = float(len(recovery_samples) - 1)
        Th = Th_samples_val * sample_time

    # ----------------------------------------------------------------
    # 4b. Ti
    # ----------------------------------------------------------------
    if has_hw and block.hw_Ti is not None and block.hw_Ti > 0:
        Ti = float(block.hw_Ti)
    else:
        Ti = _calculate_ti(samples, peak_idx, peak_value, initial_baseline, sr)

    # ----------------------------------------------------------------
    # 4c. To
    # ----------------------------------------------------------------
    hw_flags = getattr(block, 'hw_flags', None)
    # The device transmits To_samples in the export metadata; it is the device's
    # own (firmware- or operator-set) refilling-time endpoint and is consistently
    # more accurate than any signal-only reconstruction, so we trust it whenever
    # present — even when the 0x80 "endpoint not auto-detected" flag is set, where
    # it carries the operator/extrapolated value. Array indices derived from it are
    # bounds-clamped below.
    to_from_hw = bool(has_hw and block.hw_To_samples is not None and block.hw_To_samples > 0)
    if to_from_hw:
        To_samples_val = block.hw_To_samples
        To = To_samples_val * sample_time
    else:
        reference_baseline = max(stable_baseline, initial_baseline)
        amplitude_ref = peak_value - reference_baseline

        if amplitude_ref <= 0:
            amplitude_ref = amplitude_vo
            reference_baseline = initial_baseline

        level_To = reference_baseline + amplitude_ref * AnalysisParams.THRESHOLD_TO
        To_samples_val = _find_crossing(recovery_samples, level_To, direction='down')
        if To_samples_val is None:
            # None when the tail is not falling: the endpoint was not observed
            # and cannot be estimated, so the channel is left without parameters
            # instead of being reported with a made-up refilling time.
            To_samples_val = _extrapolate_crossing(recovery_samples, level_To)
        To = To_samples_val * sample_time if To_samples_val else None

    # Validar resultados
    if Th is None or Ti is None or To is None:
        return None
    if To <= 0 or Th <= 0 or Ti <= 0:
        return None

    # ================================================================
    # 5. Fo (Integral da curva de recuperação)
    # ================================================================
    if has_hw and block.hw_Fo_x100 is not None and block.hw_Fo_x100 > 0:
        Fo = block.hw_Fo_x100 / 100.0
    else:
        # Same endpoint as To, whichever source it came from.
        fo_end_idx = min(recovery_start + int(To_samples_val), len(samples) - 1)
        Fo = _calculate_fo(samples, recovery_start, fo_end_idx, initial_baseline, sr)

    # ================================================================
    # 6. ÍNDICES PARA VISUALIZAÇÃO
    # ================================================================
    if to_from_hw and block.hw_end_index is not None:
        To_end_index = min(block.hw_end_index, len(samples) - 1)
    else:
        To_end_index = min(recovery_start + int(To_samples_val), len(samples) - 1)

    exercise_threshold = initial_baseline + amplitude_vo * 0.10
    exercise_start_index = 0
    for i in range(peak_idx):
        if samples[i] >= exercise_threshold:
            exercise_start_index = i
            break

    # ================================================================
    # 7. TAU (Exponential time constant)
    # ================================================================
    tau = _calculate_tau(samples, peak_idx, To_end_index, initial_baseline, peak_value, sr)

    return PPGParameters(
        To=round(To, 1),
        Th=round(Th, 1),
        Ti=round(Ti, 0),
        Vo=round(Vo, 1),
        Fo=round(Fo, 0),
        tau=tau,
        peak_index=peak_idx,
        To_end_index=To_end_index,
        exercise_start_index=exercise_start_index,
        baseline_value=initial_baseline,
        peak_value=peak_value,
        To_exact=float(To),
        hardware_assisted=to_from_hw,
    )


def _calculate_ti(
    samples: np.ndarray,
    peak_idx: int,
    peak_value: float,
    baseline: float,
    sr: float
) -> Optional[float]:
    """
    Calcula Ti usando extrapolação linear adaptativa.

    Definição do software original:
    1. Verifica queda do sinal nos primeiros 3 segundos após o pico
    2. Se queda >= 10 unidades ADC: usa janela de 3s (decaimento rápido)
    3. Se queda < 10: usa janela de 6s (decaimento lento)
    4. Extrapola: Ti = janela × amplitude / queda_na_janela

    Args:
        samples: Array completo de amostras
        peak_idx: Índice do pico
        peak_value: Valor do pico (ADC)
        baseline: Valor do baseline (ADC)
        sr: Taxa de amostragem (Hz)

    Returns:
        Ti em segundos, ou None se não for possível calcular
    """
    amplitude = peak_value - baseline
    if amplitude <= 0:
        return None

    # Verificar queda nos primeiros 3 segundos
    offset_3sec = peak_idx + int(AnalysisParams.TI_FAST_WINDOW * sr)

    if offset_3sec >= len(samples):
        # Não há dados suficientes para calcular Ti
        return None

    delta_3sec = peak_value - samples[offset_3sec]

    # Escolher janela adaptativa
    if delta_3sec >= AnalysisParams.TI_DELTA_THRESHOLD:
        window_periods = AnalysisParams.TI_FAST_WINDOW  # 3 segundos
    else:
        window_periods = AnalysisParams.TI_SLOW_WINDOW  # 6 segundos

    # Índice do alvo na janela escolhida
    target_idx = peak_idx + int(window_periods * sr)
    if target_idx >= len(samples):
        # Usar último sample disponível se não houver dados suficientes
        target_idx = len(samples) - 1
        # Ajustar janela efetiva
        window_periods = (target_idx - peak_idx) / sr

    target_value = samples[target_idx]
    denominator = peak_value - target_value

    if denominator <= 0:
        # Sinal não está recuperando: overflow
        return AnalysisParams.TI_MAX_SECONDS

    # Extrapolação linear: Ti = janela × amplitude / queda
    Ti = window_periods * amplitude / denominator

    # Teto de 120 segundos
    if Ti > AnalysisParams.TI_MAX_SECONDS:
        Ti = AnalysisParams.TI_MAX_SECONDS

    return float(Ti)


def _calculate_fo(
    samples: np.ndarray,
    peak_idx: int,
    end_idx: int,
    baseline: float,
    sr: float
) -> float:
    """
    Calcula Fo usando integração real (área sob a curva de recuperação).

    Definição do software original:
    1. Soma (sample[i] - baseline) de peak a end
    2. Aplica correção trapezoidal para excesso residual
    3. Normaliza: × 100 / baseline / sr → resultado em %×s

    Args:
        samples: Array completo de amostras
        peak_idx: Índice do pico (início da integração)
        end_idx: Índice do endpoint (fim da integração)
        baseline: Valor do baseline (ADC)
        sr: Taxa de amostragem (Hz)

    Returns:
        Fo em %×s (percent × seconds)
    """
    if end_idx <= peak_idx or baseline <= 0:
        return 0.0

    # Garantir limites válidos
    end_idx = min(end_idx, len(samples) - 1)

    # Soma de (sample - baseline) de peak a end
    segment = samples[peak_idx:end_idx]
    area = float(np.sum(segment - baseline))

    # Correção trapezoidal: subtrai metade do retângulo residual
    # Isso compensa o fato de que o sinal pode não ter retornado
    # completamente ao baseline no endpoint
    last_excess = float(samples[end_idx] - baseline)
    n_samples = end_idx - peak_idx
    correction = last_excess * n_samples / 2.0

    adjusted = area - correction

    # Normalizar para %×s
    # area está em ADC×amostras, baseline em ADC, sr em Hz
    # Fo = area / baseline × 100 / sr = %×s
    Fo = adjusted * 100.0 / (baseline * sr)

    return max(Fo, 0.0)


def _find_crossing(
    samples: np.ndarray,
    level: float,
    direction: str = 'down'
) -> Optional[float]:
    """
    Encontra o índice (com interpolação) onde o sinal cruza um nível.

    Args:
        samples: Array de amostras
        level: Nível a ser cruzado
        direction: 'down' para sinal decrescente, 'up' para crescente

    Returns:
        Índice fracionário do cruzamento, ou None se não cruzar
    """
    for i in range(len(samples) - 1):
        if direction == 'down':
            if samples[i] >= level and samples[i + 1] < level:
                frac = (samples[i] - level) / (samples[i] - samples[i + 1])
                return i + frac
        else:
            if samples[i] <= level and samples[i + 1] > level:
                frac = (level - samples[i]) / (samples[i + 1] - samples[i])
                return i + frac

    return None


def _extrapolate_crossing(
    samples: np.ndarray,
    level: float
) -> Optional[float]:
    """
    Extrapola linearmente para encontrar quando o sinal cruzaria um nível.

    Usado apenas para To quando o sinal não atinge o threshold de recuperação
    dentro da gravação.

    Args:
        samples: Array de amostras
        level: Nível alvo

    Returns:
        Índice extrapolado (em amostras), ou None se o sinal não estiver caindo
    """
    if len(samples) < 10:
        return None

    n_fit = min(AnalysisParams.EXTRAPOLATION_FIT_SAMPLES, len(samples) // 2)
    n_fit = max(n_fit, 5)

    last_samples = samples[-n_fit:]
    last_value = float(samples[-1])

    slope = (last_samples[-1] - last_samples[0]) / (n_fit - 1)

    if slope >= 0:
        return None  # o sinal não está caindo: não há para onde extrapolar

    remaining = last_value - level

    if remaining <= 0:
        return float(len(samples) - 1)

    additional_samples = remaining / abs(slope)
    crossing_idx = len(samples) - 1 + additional_samples

    max_samples = AnalysisParams.MAX_EXTRAPOLATION_TIME * ESTIMATED_SAMPLING_RATE
    if crossing_idx > max_samples:
        crossing_idx = max_samples

    return crossing_idx


def _calculate_tau(
    samples: np.ndarray,
    peak_idx: int,
    end_idx: int,
    baseline: float,
    peak_value: float,
    sr: float,
) -> Optional[float]:
    """
    Fit exponential decay y(t) = A * exp(-t/τ) + C to the recovery phase.

    τ represents the speed of venous refilling — larger τ means slower
    refilling (better venous function).

    Args:
        samples: Array of all samples
        peak_idx: Index of the peak
        end_idx: Index of the recovery endpoint
        baseline: Baseline ADC value
        peak_value: Peak ADC value
        sr: Sampling rate (Hz)

    Returns:
        τ in seconds, or None if fit fails
    """
    if end_idx <= peak_idx:
        return None

    segment = samples[peak_idx:end_idx + 1]
    if len(segment) < 10:
        return None

    t = np.arange(len(segment)) / sr
    y = np.array(segment, dtype=float)

    A0 = peak_value - baseline
    if A0 <= 0:
        return None
    tau0 = (end_idx - peak_idx) / sr / 3.0

    def exp_decay(t, A, tau, C):
        return A * np.exp(-t / tau) + C

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # overflow/covariância durante a busca
            popt, _ = curve_fit(exp_decay, t, y, p0=[A0, tau0, baseline], maxfev=5000)
        amplitude, tau = float(popt[0]), float(popt[1])
        # Só um decaimento de verdade (A > 0, τ > 0) descreve reenchimento. Um
        # ajuste com τ negativo é uma curva crescente; devolver |τ| daria um
        # número com cara de válido para um sinal que não decai.
        if not np.isfinite(tau) or amplitude <= 0 or tau < 0.5 or tau > 200:
            return None
        return round(tau, 1)
    except (RuntimeError, ValueError, TypeError, FloatingPointError):
        return None  # o ajuste não convergiu


def bilateral_asymmetry(
    params_mie: PPGParameters,
    params_mid: PPGParameters,
) -> dict:
    """Calculate bilateral asymmetry index for each parameter.

    Asymmetry = |param_MIE - param_MID| / max(param_MIE, param_MID) × 100

    Args:
        params_mie: Parameters for left leg (MIE)
        params_mid: Parameters for right leg (MID)

    Returns:
        Dict mapping parameter name to asymmetry percentage.
        Example: {"To": 35.7, "Vo": 33.3, "tau": 12.5}
    """
    result = {}
    for attr in ("To", "Vo", "tau"):
        val_mie = getattr(params_mie, attr, None)
        val_mid = getattr(params_mid, attr, None)
        if val_mie is not None and val_mid is not None and val_mie > 0 and val_mid > 0:
            denom = max(val_mie, val_mid)
            result[attr] = round(abs(val_mie - val_mid) / denom * 100, 1)
    return result


def tourniquet_effect(
    params_sem: PPGParameters,
    params_com: PPGParameters,
) -> dict:
    """Calculate tourniquet effect as % change.

    Positive = improvement (To increased), negative = worsening (To decreased).

    Args:
        params_sem: Parameters without tourniquet
        params_com: Parameters with tourniquet

    Returns:
        Dict with keys "To_pct" and "Vo_pct" (% change).
    """
    result = {}
    to_sem, to_com = exact_to(params_sem), exact_to(params_com)
    if to_sem > 0:
        result["To_pct"] = round((to_com - to_sem) / to_sem * 100, 1)
    if params_sem.Vo > 0:
        result["Vo_pct"] = round((params_com.Vo - params_sem.Vo) / params_sem.Vo * 100, 1)
    return result


def exact_to(params: PPGParameters) -> float:
    """To before rounding for display (the device reports quarter seconds)."""
    return params.To_exact if params.To_exact is not None else params.To
