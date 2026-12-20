"""Matplotlib chart rendering for PDF reports (Agg backend -> PNG in memory)."""

import io
from typing import List, Tuple, Dict, Optional

import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from ..config import ESTIMATED_SAMPLING_RATE, ADC_TO_PPG_FACTOR, LABEL_DESCRIPTIONS
from ..models import PPGBlock, PPGParameters
from ..analysis import calculate_parameters


def render_ppg_chart(block: PPGBlock, width_inches=3.0, height_inches=1.8, dpi=150,
                     point_number: int = None, point_color: str = None) -> bytes:
    """Render a single PPG channel chart as PNG bytes.

    Shows the PPG curve in %PPG with peak and endpoint markers,
    matching the VASOSCREEN report style.

    Args:
        point_number: Optional number (1-4) matching diagnostic scatter chart dot.
        point_color: Optional color matching diagnostic scatter chart dot.
    """
    params = calculate_parameters(block)
    samples = np.array(block.samples, dtype=float)

    if len(samples) < 10:
        return _empty_chart(width_inches, height_inches, dpi)

    # Convert to %PPG
    baseline = params.baseline_value if params else float(np.mean(samples[:5]))
    ppg = (samples - baseline) / ADC_TO_PPG_FACTOR

    sr = ESTIMATED_SAMPLING_RATE
    peak_idx = params.peak_index if params else int(np.argmax(samples))

    # Time axis relative to peak (peak = 0)
    time_axis = (np.arange(len(samples)) - peak_idx) / sr

    fig, ax = plt.subplots(figsize=(width_inches, height_inches), dpi=dpi)

    # Plot PPG curve
    ax.plot(time_axis, ppg, color='red', linewidth=1.0)

    # Y axis range like VASOSCREEN: -2 to 8 %PPG (or wider if needed)
    y_min = min(-2, np.min(ppg) - 0.5)
    y_max = max(8, np.max(ppg) + 0.5)
    ax.set_ylim(y_min, y_max)

    # Markers (distinct colors from the red curve)
    if params:
        # Peak marker (X) - blue
        peak_t = 0
        peak_ppg = ppg[min(max(params.peak_index, 0), len(samples) - 1)]
        ax.plot(peak_t, peak_ppg, 'x', color='#0000CC', markersize=8, markeredgewidth=2)

        # Endpoint marker (X) - green
        end_idx = min(max(params.To_end_index, 0), len(samples) - 1)
        end_t = (end_idx - peak_idx) / sr
        end_ppg = ppg[end_idx]
        ax.plot(end_t, end_ppg, 'x', color='#008800', markersize=8, markeredgewidth=2)

    # Label
    label_desc = block.label_desc
    exam_str = f" #{block.exam_number}" if block.exam_number else ""
    ax.text(0.02, 0.95, f"{label_desc}{exam_str}",
            transform=ax.transAxes, fontsize=8, color='darkcyan',
            verticalalignment='top', fontweight='bold',
            bbox=dict(boxstyle='round,pad=0.2', facecolor='lightyellow', alpha=0.8))

    # Point indicator matching diagnostic scatter chart
    if point_number is not None and point_color:
        ax.plot(0.96, 0.95, 'o', color=point_color, markersize=12,
                markeredgecolor='black', markeredgewidth=0.8,
                transform=ax.transAxes, zorder=10, clip_on=False)
        ax.text(0.96, 0.95, str(point_number),
                transform=ax.transAxes, fontsize=8, fontweight='bold',
                color='white', ha='center', va='center', zorder=11)

    # Axis labels
    ax.set_xlabel("s", fontsize=7)
    ax.set_ylabel("%PPG", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.grid(True, alpha=0.3)
    ax.axhline(y=0, color='gray', linewidth=0.5, linestyle='--')

    fig.tight_layout(pad=0.3)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def render_diagnostic_chart(points: List[Tuple[float, float, str]],
                            width_inches=3.5, height_inches=2.5, dpi=150) -> bytes:
    """Render the Vo% x To diagnostic scatter chart as PNG bytes.

    Args:
        points: list of (To, Vo, label) or (To, Vo, label, number, color) tuples.
            Number and color identify the channel and must match the badge on
            its PPG chart; without them points are numbered in list order.
    """
    fig, ax = plt.subplots(figsize=(width_inches, height_inches), dpi=dpi)

    max_to = 50
    max_vo = 15

    # Zones: the same limits the classification uses (To 20 and 25 s, Vo 3%)
    ax.axvspan(25, max_to, ymin=0, ymax=1, color='#ccffcc', zorder=0)
    ax.axvspan(20, 25, ymin=3/max_vo, ymax=1, color='#ffffcc', zorder=1)
    ax.axvspan(0, 20, color='#ffcccc', zorder=2)
    ax.fill_between([20, max_to], [0, 0], [3, 3], color='#ffcccc', zorder=2)

    # Border lines
    ax.axvline(x=20, color='#cc0000', linewidth=0.8, zorder=3)
    ax.axvline(x=25, color='#cccc00', linewidth=0.8, ymin=3/max_vo, zorder=3)
    ax.axhline(y=3, color='#cc0000', linewidth=0.8, xmin=20/max_to, zorder=3)

    # Zone labels
    ax.text(10, 12, "abnormal", ha='center', fontsize=7, color='red', zorder=4)
    ax.text(38, 12, "normal", ha='center', fontsize=7, color='green', zorder=4)
    ax.text(22.5, 7, "Border line", ha='center', va='center', rotation=90,
            fontsize=6, color='#999900', zorder=4)

    # Data points
    colors = ['blue', 'red', 'green', 'orange']
    for i, point in enumerate(points):
        to_val, vo_val = point[0], point[1]
        number = point[3] if len(point) > 3 else i + 1
        color = point[4] if len(point) > 4 else colors[i % len(colors)]
        # Um valor além do eixo fica na borda em vez de sumir do gráfico.
        x = min(max(to_val, 0), max_to)
        y = min(max(vo_val, 0), max_vo)
        ax.plot(x, y, 'o', color=color, markersize=7, clip_on=False,
                markeredgecolor='black', markeredgewidth=0.5, zorder=5)
        near_right, near_top = x > max_to * 0.9, y > max_vo * 0.85
        ax.annotate(str(number), (x, y), textcoords="offset points",
                    xytext=(-10 if near_right else 6, -10 if near_top else 6),
                    fontsize=7, fontweight='bold', color=color, zorder=5)

    ax.set_xlim(0, max_to)
    ax.set_ylim(0, max_vo)
    ax.set_xlabel("To s", fontsize=8)
    ax.set_ylabel("Vo%", fontsize=8)
    ax.tick_params(labelsize=7)
    ax.set_xticks([0, 25, 50])
    ax.set_yticks([0, 5, 10, 15])

    fig.tight_layout(pad=0.3)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def render_bilateral_radar(params_by_label: Dict[int, 'PPGParameters'],
                           width_inches=2.8, height_inches=2.8, dpi=150) -> Optional[bytes]:
    """Render a radar chart comparing MIE vs MID parameters.

    Shows To, Vo, and tau on normalized axes (0-100% of max) for each limb,
    making bilateral asymmetry immediately visible.

    Args:
        params_by_label: dict {label_byte: PPGParameters}

    Returns:
        PNG bytes, or None if insufficient data.
    """
    p_mie = params_by_label.get(0xDF)  # MIE s/ Tq
    p_mid = params_by_label.get(0xE1)  # MID s/ Tq

    if not p_mie or not p_mid:
        return None

    # Build parameter lists: (label, mie_val, mid_val, unit, reference)
    axes = []
    axes.append(("To", p_mie.To, p_mid.To, "s", 25.0))
    axes.append(("Vo", p_mie.Vo, p_mid.Vo, "%", 6.0))
    if p_mie.tau is not None and p_mid.tau is not None:
        axes.append(("\u03c4", p_mie.tau, p_mid.tau, "s", 15.0))
    axes.append(("Th", p_mie.Th, p_mid.Th, "s", 10.0))
    axes.append(("Fo", p_mie.Fo, p_mid.Fo, "%s", 60.0))

    n = len(axes)
    if n < 3:
        return None

    # Normalize values: fraction of axis max (max = max of both values * 1.3, minimum = reference)
    labels = []
    mie_vals = []
    mid_vals = []
    for label, mie_v, mid_v, unit, ref in axes:
        axis_max = max(mie_v, mid_v, ref) * 1.2
        labels.append(f"{label}\n({unit})")
        mie_vals.append(mie_v / axis_max if axis_max > 0 else 0)
        mid_vals.append(mid_v / axis_max if axis_max > 0 else 0)

    # Compute angles
    angles = np.linspace(0, 2 * np.pi, n, endpoint=False).tolist()
    # Close the polygon
    mie_vals.append(mie_vals[0])
    mid_vals.append(mid_vals[0])
    angles.append(angles[0])

    fig, ax = plt.subplots(figsize=(width_inches, height_inches), dpi=dpi,
                           subplot_kw=dict(polar=True))

    # Draw MIE polygon
    ax.plot(angles, mie_vals, 'o-', color='#0066CC', linewidth=1.5,
            markersize=4, label='MIE', zorder=5)
    ax.fill(angles, mie_vals, color='#0066CC', alpha=0.15, zorder=2)

    # Draw MID polygon
    ax.plot(angles, mid_vals, 's-', color='#CC3300', linewidth=1.5,
            markersize=4, label='MID', zorder=5)
    ax.fill(angles, mid_vals, color='#CC3300', alpha=0.15, zorder=2)

    # Axis labels with actual values
    ax.set_xticks(angles[:-1])
    tick_labels = []
    for i, (label, mie_v, mid_v, unit, ref) in enumerate(axes):
        fmt = ".0f" if label in ("Fo", "Ti") else ".1f"
        tick_labels.append(f"{label}\n{mie_v:{fmt}}/{mid_v:{fmt}}")
    ax.set_xticklabels(tick_labels, fontsize=6, fontweight='bold')

    # Radial grid
    ax.set_ylim(0, 1.05)
    ax.set_yticks([0.25, 0.5, 0.75, 1.0])
    ax.set_yticklabels(["", "50%", "", ""], fontsize=4, color='gray')
    ax.set_rlabel_position(360 / n / 2)

    ax.grid(True, alpha=0.3)
    ax.spines['polar'].set_visible(False)

    # Legend
    # Legenda no canto inferior direito, o único sem rótulo de eixo por perto
    ax.legend(loc='upper left', bbox_to_anchor=(0.98, 0.08), fontsize=6,
              framealpha=0.9, handlelength=1.2)

    # Title
    ax.set_title("Compara\u00e7\u00e3o Bilateral", fontsize=8, fontweight='bold',
                 pad=12, color='#333333')

    fig.tight_layout(pad=0.3)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def _empty_chart(w, h, dpi):
    fig, ax = plt.subplots(figsize=(w, h), dpi=dpi)
    ax.text(0.5, 0.5, "Sem dados", ha='center', va='center', fontsize=10, color='gray')
    ax.set_xticks([])
    ax.set_yticks([])
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def render_comparison_chart(before: Optional[PPGBlock], after: Optional[PPGBlock],
                            title: str, before_label: str = "antes",
                            after_label: str = "depois",
                            width_inches=3.3, height_inches=1.9, dpi=150) -> bytes:
    """Two curves of the same site, aligned at the peak, as PNG bytes.

    The earlier exam is drawn in gray, dashed; the later one in red.
    """
    fig, ax = plt.subplots(figsize=(width_inches, height_inches), dpi=dpi)
    low, high = -2.0, 8.0
    drawn = False
    for block, label, style in ((before, before_label, dict(color='#777777', linestyle='--')),
                                (after, after_label, dict(color='red', linestyle='-'))):
        if block is None or len(block.samples) < 10:
            continue
        params = calculate_parameters(block)
        samples = np.array(block.samples, dtype=float)
        baseline = params.baseline_value if params else float(np.mean(samples[:5]))
        ppg = (samples - baseline) / ADC_TO_PPG_FACTOR
        peak_idx = params.peak_index if params else int(np.argmax(samples))
        time_axis = (np.arange(len(samples)) - peak_idx) / ESTIMATED_SAMPLING_RATE
        ax.plot(time_axis, ppg, linewidth=1.0, label=label, **style)
        if params:
            end_idx = min(max(params.To_end_index, 0), len(samples) - 1)
            ax.plot(time_axis[end_idx], ppg[end_idx], 'x', color=style['color'],
                    markersize=7, markeredgewidth=1.8)
        low, high = min(low, np.min(ppg) - 0.5), max(high, np.max(ppg) + 0.5)
        drawn = True

    ax.set_ylim(low, high)
    ax.text(0.02, 0.95, title, transform=ax.transAxes, fontsize=8, color='darkcyan',
            verticalalignment='top', fontweight='bold',
            bbox=dict(boxstyle='round,pad=0.2', facecolor='lightyellow', alpha=0.8))
    if drawn:
        ax.legend(loc='upper right', fontsize=6, frameon=False)
    else:
        ax.text(0.5, 0.5, "sem medida", transform=ax.transAxes, ha='center',
                va='center', fontsize=8, color='gray')
    ax.set_xlabel("s", fontsize=7)
    ax.set_ylabel("%PPG", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.grid(True, alpha=0.3)
    ax.axhline(y=0, color='gray', linewidth=0.5, linestyle='--')

    fig.tight_layout(pad=0.3)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi)
    plt.close(fig)
    buf.seek(0)
    return buf.read()
