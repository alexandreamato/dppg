"""One-page PDF that puts two exams of the same patient side by side."""

import io
from datetime import date
from typing import Dict, Optional

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import ImageReader

from ..analysis import calculate_parameters
from ..comparison import CHANNELS, MODE_NOTE, RULE_NOTE, compare, summary_lines
from ..models import PPGBlock
from .chart_renderer import render_comparison_chart
from .pdf_generator import _draw_page_furniture, _wrap_text
from .templates import (
    MARGIN_LEFT, MARGIN_RIGHT, MARGIN_TOP, CONTENT_WIDTH,
    FONT_TITLE, FONT_SUBTITLE, FONT_BODY, FONT_SMALL, FONT_TABLE,
    COLOR_CYAN, COLOR_BLACK, COLOR_GRAY, COLOR_RED,
)

_GREEN = (0, 0.5, 0)


def _signed(value: Optional[float], unit: str, digits: int = 1) -> str:
    return "—" if value is None else f"{value:+.{digits}f}{unit}"


def generate_comparison_pdf(
    filepath: str,
    patient_name: str,
    before_date: date,
    after_date: date,
    before_blocks: Dict[int, PPGBlock],
    after_blocks: Dict[int, PPGBlock],
    clinic_name: str = "",
    clinic_id: str = "",
    doctor_name: str = "",
    doctor_crm: str = "",
    report_title: str = "D-PPG",
    before_label: Optional[str] = None,
    after_label: Optional[str] = None,
):
    """Write the comparison of two exams (curves overlaid, table and summary)."""
    c = Canvas(filepath, pagesize=A4)
    c.setTitle(f"{report_title or 'D-PPG'} - comparação de exames")
    w, h = A4
    y = h - MARGIN_TOP
    _draw_page_furniture(c)

    # Two exams on the same day need more than the date to be told apart.
    before_txt = before_label or before_date.strftime("%d/%m/%Y")
    after_txt = after_label or after_date.strftime("%d/%m/%Y")
    if before_txt == after_txt:
        before_txt, after_txt = before_txt + " (anterior)", after_txt + " (posterior)"

    c.setFont("Helvetica-Bold", FONT_TITLE)
    c.setFillColorRGB(*COLOR_CYAN)
    c.drawString(MARGIN_LEFT, y, f"{report_title or 'D-PPG'} - Comparação de exames")
    y -= 14
    c.setFont("Helvetica", FONT_SMALL)
    c.setFillColorRGB(*COLOR_GRAY)
    clinic_line = " - ".join(part for part in (clinic_name, clinic_id) if part)
    if clinic_line:
        c.drawString(MARGIN_LEFT, y, clinic_line)
        y -= 9
    if doctor_name:
        label = f"Examinador: {doctor_name}"
        if doctor_crm:
            label += f"  CRM {doctor_crm}"
        c.drawString(MARGIN_LEFT, y, label)
        y -= 9
    y -= 2
    c.setStrokeColorRGB(*COLOR_CYAN)
    c.setLineWidth(1)
    c.line(MARGIN_LEFT, y, w - MARGIN_RIGHT, y)
    y -= 14

    c.setFont("Helvetica-Bold", FONT_SUBTITLE)
    c.setFillColorRGB(*COLOR_BLACK)
    c.drawString(MARGIN_LEFT, y, f"Paciente: {patient_name}")
    y -= 13
    c.setFont("Helvetica", FONT_BODY)
    days = (after_date - before_date).days
    interval = f"   ({days} dias de intervalo)" if days > 0 else ""
    c.drawString(MARGIN_LEFT, y,
                 f"Exame anterior: {before_txt}      Exame posterior: {after_txt}{interval}")
    y -= 12

    # Curves, 2 x 2: left limb on top, without tourniquet on the left.
    gap = 15
    chart_w = (CONTENT_WIDTH - gap) / 2
    chart_h = chart_w * 1.9 / 3.3
    for i, (lb, title) in enumerate(CHANNELS):
        png = render_comparison_chart(before_blocks.get(lb), after_blocks.get(lb), title,
                                      before_label=before_txt, after_label=after_txt)
        x = MARGIN_LEFT + (i % 2) * (chart_w + gap)
        top = y - (i // 2) * (chart_h + 6)
        c.drawImage(ImageReader(io.BytesIO(png)), x, top - chart_h,
                    width=chart_w, height=chart_h)
    y -= 2 * (chart_h + 6) + 10

    # Table
    params_before = {lb: p for lb, b in before_blocks.items()
                     if (p := calculate_parameters(b))}
    params_after = {lb: p for lb, b in after_blocks.items()
                    if (p := calculate_parameters(b))}
    changes = compare(params_before, params_after, before_blocks, after_blocks)

    headers = ["Medida", "To antes", "To depois", "Var. do To", "Vo antes", "Vo depois",
               "Classificação", "Variação"]
    widths = [55, 45, 48, 66, 44, 48, 97, 92]
    c.setFont("Helvetica-Bold", FONT_TABLE)
    c.setFillColorRGB(*COLOR_BLACK)
    x = MARGIN_LEFT
    for head, width in zip(headers, widths):
        c.drawString(x + 2, y, head)
        x += width
    y -= 3
    c.setStrokeColorRGB(*COLOR_GRAY)
    c.setLineWidth(0.5)
    c.line(MARGIN_LEFT, y, MARGIN_LEFT + sum(widths), y)
    y -= 10

    def value(p, attr, unit):
        return "—" if p is None else f"{getattr(p, attr):.1f}{unit}"

    c.setFont("Helvetica", FONT_TABLE)
    for ch in changes:
        delta = _signed(ch.delta_to, " s")
        if ch.delta_to_pct is not None:
            delta += f" ({ch.delta_to_pct:+.0f}%)"
        if ch.grade_before and ch.grade_after and ch.grade_before != ch.grade_after:
            grade = f"{ch.grade_before} para {ch.grade_after}"
        else:
            grade = ch.grade_after or ch.grade_before or "—"
        cells = [ch.title, value(ch.before, "To", " s"), value(ch.after, "To", " s"), delta,
                 value(ch.before, "Vo", "%"), value(ch.after, "Vo", "%"), grade,
                 ch.verdict_text]
        x = MARGIN_LEFT
        for i, (cell, width) in enumerate(zip(cells, widths)):
            color = COLOR_BLACK
            if i == len(cells) - 1:
                color = {"melhora": _GREEN, "piora": COLOR_RED}.get(ch.verdict, COLOR_GRAY)
            c.setFillColorRGB(*color)
            c.drawString(x + 2, y, cell)
            x += width
        y -= 11
    y -= 8

    # Summary
    lines = summary_lines(changes)
    c.setFont("Helvetica-Bold", FONT_BODY)
    c.setFillColorRGB(*COLOR_BLACK)
    c.drawString(MARGIN_LEFT, y, "Resumo")
    y -= 11
    if not lines:
        lines = ["Nenhuma medida do mesmo membro e da mesma condição pôde ser comparada "
                 "entre os dois exames."]
    c.setFont("Helvetica", FONT_BODY)
    for sentence in lines:
        for line in _wrap_text(sentence, CONTENT_WIDTH, "Helvetica", FONT_BODY, c):
            c.drawString(MARGIN_LEFT, y, line)
            y -= 10
    y -= 6
    c.setFont("Helvetica-Oblique", FONT_SMALL)
    c.setFillColorRGB(*COLOR_GRAY)
    notes = [RULE_NOTE] + ([MODE_NOTE] if any(ch.software_mode for ch in changes) else [])
    for note in notes:
        for line in _wrap_text(note, CONTENT_WIDTH, "Helvetica-Oblique", FONT_SMALL, c):
            c.drawString(MARGIN_LEFT, y, line)
            y -= 9

    c.save()
