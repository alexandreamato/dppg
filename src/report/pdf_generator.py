"""PDF report generator using reportlab.

The report fits on one page in the usual case; long complaints or diagnosis
text continue on further pages instead of running over the footer.
"""

import io
from datetime import date
from typing import Dict, List, Optional

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import ImageReader

from ..models import PPGBlock
from ..derived import tourniquet_correction_text
from ..analysis import (
    calculate_parameters, bilateral_asymmetry, tourniquet_effect, exact_to,
)
from ..config import LABEL_DESCRIPTIONS, RESEARCH_NOTICE, RESEARCH_NOTICE_SHORT
from ..diagnosis.classifier import (
    classify_channel, classify_pump, tourniquet_comparison, TOURNIQUET_LABEL, VenousGrade,
)
from ..diagnosis.text_generator import generate_classification_table
from .templates import (
    MARGIN_LEFT, MARGIN_RIGHT, MARGIN_TOP, MARGIN_BOTTOM,
    CONTENT_WIDTH, PAGE_WIDTH, PAGE_HEIGHT,
    FONT_TITLE, FONT_SUBTITLE, FONT_BODY, FONT_SMALL, FONT_TABLE,
    COLOR_CYAN, COLOR_BLACK, COLOR_GRAY, COLOR_RED,
    METHOD_TEXT, METHOD_TOURNIQUET_TEXT, CHANNEL_GRID, CHANNEL_POINT_INFO,
)
from .chart_renderer import render_ppg_chart, render_diagnostic_chart, render_bilateral_radar

BIBLIOGRAPHY = (
    "Amato ACM. Propedêutica vascular. São Paulo: Amato - Instituto de Medicina "
    "Avançada; 2024. Capítulo 8, Propedêutica arterial armada; p. 106-167."
)


def generate_report_pdf(
    filepath: str,
    patient_name: str,
    patient_dob: Optional[str],
    patient_gender: Optional[str],
    patient_id: Optional[str],
    exam_date: date,
    blocks: Dict[int, PPGBlock],
    complaints: str = "",
    diagnosis_text: str = "",
    clinic_name: str = "",
    clinic_id: str = "",
    doctor_name: str = "",
    doctor_crm: str = "",
    report_title: str = "D-PPG",
    report_app_line: str = "D-PPG Digital Photoplethysmography",
):
    """Generate the PDF report (one page, more if the text is long)."""
    c = Canvas(filepath, pagesize=A4)
    c.setTitle(report_title or "D-PPG")
    w, h = A4
    y = h - MARGIN_TOP
    dpi = 150

    # Aviso de uso em pesquisa no topo e no rodapé de toda página, dentro das
    # margens, para não deslocar o layout.
    _draw_page_furniture(c)
    flow = _TextFlow(c, f"{patient_name} - {exam_date.strftime('%d/%m/%Y')}")

    # ================================================================
    # 1. HEADER
    # ================================================================
    c.setFont("Helvetica-Bold", FONT_TITLE)
    c.setFillColorRGB(*COLOR_CYAN)
    c.drawString(MARGIN_LEFT, y, report_title)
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
    y -= 8

    # ================================================================
    # 2. PATIENT DATA
    # ================================================================
    c.setFont("Helvetica-Bold", FONT_SUBTITLE)
    c.setFillColorRGB(*COLOR_BLACK)
    c.drawString(MARGIN_LEFT, y, f"Paciente: {patient_name}")

    info_parts = []
    if patient_dob:
        info_parts.append(f"Nasc: {patient_dob}")
    if patient_gender:
        info_parts.append(f"Sexo: {'Masculino' if patient_gender == 'M' else 'Feminino'}")
    if patient_id:
        info_parts.append(f"ID: {patient_id}")
    if info_parts:
        c.setFont("Helvetica", FONT_BODY)
        c.drawRightString(w - MARGIN_RIGHT, y, "  |  ".join(info_parts))
    y -= 12

    # ================================================================
    # 3. APPLICATION LINE
    # ================================================================
    c.setFont("Helvetica", FONT_BODY)
    c.setFillColorRGB(*COLOR_GRAY)
    c.drawString(MARGIN_LEFT, y, report_app_line)
    c.drawRightString(w - MARGIN_RIGHT, y, f"Data: {exam_date.strftime('%d/%m/%Y')}")
    y -= 12

    # ================================================================
    # 4. PPG CHARTS (2x2 grid) — reduced height for single page
    # ================================================================
    chart_w_pt = CONTENT_WIDTH / 2 - 5
    chart_h_pt = 82
    chart_w_in = chart_w_pt / 72
    chart_h_in = chart_h_pt / 72

    for row_idx, row in enumerate(CHANNEL_GRID):
        for col_idx, label_byte in enumerate(row):
            block = blocks.get(label_byte)
            point_info = CHANNEL_POINT_INFO.get(label_byte)
            pt_num = point_info[0] if point_info else None
            pt_color = point_info[1] if point_info else None

            if block:
                png_data = render_ppg_chart(block, width_inches=chart_w_in,
                                            height_inches=chart_h_in, dpi=dpi,
                                            point_number=pt_num, point_color=pt_color)
            else:
                png_data = _placeholder_png(label_byte, chart_w_in, chart_h_in, dpi)

            x_pos = MARGIN_LEFT + col_idx * (chart_w_pt + 10)
            img = ImageReader(io.BytesIO(png_data))
            c.drawImage(img, x_pos, y - chart_h_pt, chart_w_pt, chart_h_pt,
                        preserveAspectRatio=True, anchor='c')

        y -= chart_h_pt + 3

    y -= 2

    # ================================================================
    # 5. PARAMETERS TABLE + DIAGNOSTIC CHART (side by side)
    # ================================================================
    params_by_label = {}
    for label_byte, block in blocks.items():
        p = calculate_parameters(block)
        if p:
            params_by_label[label_byte] = p

    # --- Left: params table (narrower columns) ---
    table_col_widths = [95, 55, 55, 55, 55]
    table_w = sum(table_col_widths)
    y_table_start = y
    y_after_table = _draw_params_table(c, y, params_by_label, table_col_widths)

    # --- Right: diagnostic chart ---
    diag_points = []
    # Número e cor vêm de CHANNEL_POINT_INFO, os mesmos do selo em cada curva;
    # numerar pela ordem de chegada trocaria os pontos quando falta um canal.
    for lb in (0xDF, 0xE1, 0xE0, 0xE2):
        p = params_by_label.get(lb)
        if p:
            number, color = CHANNEL_POINT_INFO[lb]
            diag_points.append((p.To, p.Vo, LABEL_DESCRIPTIONS[lb], number, color))

    diag_gap = 15
    diag_w_pt = CONTENT_WIDTH - table_w - diag_gap
    diag_h_pt = 100
    diag_w_in = diag_w_pt / 72
    diag_h_in = diag_h_pt / 72

    if diag_points:
        diag_png = render_diagnostic_chart(diag_points, diag_w_in, diag_h_in, dpi)
        diag_x = MARGIN_LEFT + table_w + diag_gap
        c.drawImage(ImageReader(io.BytesIO(diag_png)), diag_x,
                    y_table_start - diag_h_pt, diag_w_pt, diag_h_pt,
                    preserveAspectRatio=True, anchor='c')

    y = min(y_after_table, y_table_start - diag_h_pt) - 4

    # Quem lê o laudo precisa saber quando um canal não usou os valores do
    # aparelho: nesse modo a concordância com o laudo original é bem menor.
    software_only = [LABEL_DESCRIPTIONS.get(lb, f"0x{lb:02X}")
                     for lb in (0xDF, 0xE0, 0xE1, 0xE2)
                     if lb in params_by_label and not params_by_label[lb].hardware_assisted]
    not_analysed = [LABEL_DESCRIPTIONS.get(lb, f"0x{lb:02X}")
                    for lb in (0xDF, 0xE0, 0xE1, 0xE2)
                    if lb in blocks and lb not in params_by_label]
    notes = []
    if software_only:
        notes.append("Sem metadados utilizáveis do aparelho, analisado no modo somente software "
                     "(menor concordância): " + ", ".join(software_only) + ".")
    if not_analysed:
        notes.append("Sinal sem resposta mensurável, parâmetros não calculados: "
                     + ", ".join(not_analysed) + ".")
    if notes:
        c.setFont("Helvetica-Oblique", 7)
        c.setFillColorRGB(*COLOR_RED)
        for note in notes:
            for line in _wrap_text(note, CONTENT_WIDTH, "Helvetica-Oblique", 7, c):
                c.drawString(MARGIN_LEFT, y, line)
                y -= 8
        y -= 3

    # ================================================================
    # 6. METHOD TEXT + CLASSIFICATION TABLE (left) + RADAR CHART (right)
    # ================================================================
    left_w = CONTENT_WIDTH * 0.52
    y_section6_start = y

    # Left: method text
    c.setFont("Helvetica-Oblique", 6.5)
    c.setFillColorRGB(*COLOR_GRAY)
    method = METHOD_TEXT + (METHOD_TOURNIQUET_TEXT
                            if any(lb in blocks for lb in (0xE0, 0xE2)) else "")
    wrapped_method = _wrap_text(method, left_w, "Helvetica-Oblique", 6.5, c)
    text_obj = c.beginText(MARGIN_LEFT, y)
    text_obj.setFont("Helvetica-Oblique", 6.5)
    text_obj.setFillColorRGB(*COLOR_GRAY)
    for line in wrapped_method:
        text_obj.textLine(line)
    c.drawText(text_obj)
    y_after_method = y - (6.5 + 1.5) * len(wrapped_method)

    # Left: classification table (below method text)
    channels_dict = {}
    for lb, p in params_by_label.items():
        channels_dict[lb] = {"To": p.To, "Th": p.Th, "Ti": p.Ti, "Vo": p.Vo, "Fo": p.Fo,
                                "To_exact": p.To_exact}
    class_rows = generate_classification_table(channels_dict)
    if class_rows:
        y_after_class = _draw_classification_table(c, y_after_method - 4, class_rows,
                                                    x_offset=MARGIN_LEFT)
    else:
        y_after_class = y_after_method

    # Right: bilateral radar chart (rendered square to avoid distortion)
    radar_gap = 10
    radar_size_pt = 108  # square: same width and height
    radar_size_in = radar_size_pt / 72
    radar_x = MARGIN_LEFT + left_w + radar_gap + (CONTENT_WIDTH - left_w - radar_gap - radar_size_pt) / 2

    radar_png = render_bilateral_radar(params_by_label, radar_size_in, radar_size_in, dpi)
    if radar_png:
        c.drawImage(ImageReader(io.BytesIO(radar_png)), radar_x,
                    y_section6_start - radar_size_pt, radar_size_pt, radar_size_pt,
                    preserveAspectRatio=True, anchor='c')

    y_after_right = y_section6_start - radar_size_pt if radar_png else y_section6_start
    y = min(y_after_class, y_after_right) - 4

    # ================================================================
    # 6b. ADVANCED ANALYSIS (asymmetry + tourniquet effect)
    # ================================================================
    y = _draw_advanced_analysis(c, y, params_by_label)

    # ================================================================
    # 7. COMPLAINTS
    # ================================================================
    flow.y = y
    if complaints:
        flow.heading("Queixas:")
        flow.text(complaints)

    # ================================================================
    # 8. DIAGNOSIS
    # ================================================================
    if diagnosis_text:
        flow.heading("Diagnóstico:")
        flow.text(diagnosis_text)

    # ================================================================
    # 9. SIGNATURE
    # ================================================================
    if doctor_name:
        # Espaço para a rubrica: 25 pt quando cabe, encolhendo até 10 pt antes
        # de mandar a assinatura sozinha para outra página.
        flow.ensure_space(14)
        gap = min(25.0, max(10.0, flow.y - _TEXT_FLOOR - 4))
        sig_y = flow.y - gap
        c.setStrokeColorRGB(*COLOR_BLACK)
        c.setLineWidth(0.5)
        c.line(MARGIN_LEFT + 100, sig_y, MARGIN_LEFT + 350, sig_y)
        sig_y -= 10
        c.setFont("Helvetica", FONT_BODY)
        c.setFillColorRGB(*COLOR_BLACK)
        sig_text = doctor_name
        if doctor_crm:
            sig_text += f" - CRM {doctor_crm}"
        c.drawCentredString(MARGIN_LEFT + 225, sig_y, sig_text)

    c.save()


# Abaixo desta altura ficam a referência bibliográfica e o aviso do rodapé.
_TEXT_FLOOR = MARGIN_BOTTOM + 18


class _TextFlow:
    """Escreve texto corrido de cima para baixo, abrindo página nova quando acaba o espaço."""

    def __init__(self, c: Canvas, running_header: str):
        self.c = c
        self.running_header = running_header
        self.y = PAGE_HEIGHT - MARGIN_TOP
        self.page = 1

    def ensure_space(self, needed: float):
        if self.y - needed >= _TEXT_FLOOR:
            return
        c = self.c
        c.showPage()
        self.page += 1
        _draw_page_furniture(c)
        # Página de continuação precisa dizer de quem é o laudo.
        c.setFont("Helvetica", FONT_SMALL)
        c.setFillColorRGB(*COLOR_GRAY)
        c.drawString(MARGIN_LEFT, PAGE_HEIGHT - MARGIN_TOP, self.running_header)
        c.drawRightString(PAGE_WIDTH - MARGIN_RIGHT, PAGE_HEIGHT - MARGIN_TOP,
                          f"Página {self.page}")
        self.y = PAGE_HEIGHT - MARGIN_TOP - 18

    def heading(self, title: str):
        self.ensure_space(11 + 10)  # título nunca fica sozinho no pé da página
        self.c.setFont("Helvetica-Bold", FONT_BODY)
        self.c.setFillColorRGB(*COLOR_BLACK)
        self.c.drawString(MARGIN_LEFT, self.y, title)
        self.y -= 11

    def text(self, text: str):
        """Texto com as quebras de linha de quem escreveu; linha em branco separa parágrafos."""
        c = self.c
        for raw_line in text.replace("\r\n", "\n").split("\n"):
            if not raw_line.strip():
                self.y -= 3
                continue
            for line in _wrap_text(raw_line.strip(), CONTENT_WIDTH, "Helvetica", FONT_BODY, c):
                self.ensure_space(10)
                # a fonte é refeita a cada linha: uma página nova zera o estado
                c.setFont("Helvetica", FONT_BODY)
                c.setFillColorRGB(*COLOR_BLACK)
                c.drawString(MARGIN_LEFT, self.y, line)
                self.y -= 10
        self.y -= 3


def _draw_page_furniture(c: Canvas):
    """Aviso de pesquisa no topo e no rodapé, e a referência, em toda página."""
    _draw_research_notice(c, PAGE_WIDTH / 2, PAGE_HEIGHT - 24)
    c.setFont("Helvetica-Oblique", 6)
    c.setFillColorRGB(*COLOR_GRAY)
    c.drawString(MARGIN_LEFT, MARGIN_BOTTOM + 4, f"Ref: {BIBLIOGRAPHY}")
    _draw_research_notice(c, PAGE_WIDTH / 2, MARGIN_BOTTOM - 8)


def _draw_research_notice(c: Canvas, x_center: float, y: float):
    """Aviso em duas linhas curtas: numa linha só ele passa da área imprimível do A4."""
    c.setFillColorRGB(*COLOR_RED)
    c.setFont("Helvetica-Bold", 7)
    c.drawCentredString(x_center, y, RESEARCH_NOTICE_SHORT)
    c.setFont("Helvetica", 6.5)
    c.drawCentredString(x_center, y - 8, RESEARCH_NOTICE)


def _draw_params_table(c: Canvas, y: float, params: Dict,
                       col_widths: List[int] = None) -> float:
    """Draw the parameters table with red coloring for abnormal values."""
    col_labels = ["Parâmetro", "MIE", "MID", "MIE Tq", "MID Tq"]
    col_bytes = [None, 0xDF, 0xE1, 0xE0, 0xE2]
    if col_widths is None:
        col_widths = [150, 80, 80, 80, 80]

    rows = [
        ("To (s)", "To"),
        ("Th (s)", "Th"),
        ("Ti (s)", "Ti"),
        ("Vo (%)", "Vo"),
        ("Fo (%s)", "Fo"),
        ("\u03c4 (s)", "tau"),
    ]

    # Header
    x = MARGIN_LEFT
    c.setFont("Helvetica-Bold", FONT_TABLE)
    c.setFillColorRGB(*COLOR_BLACK)
    for i, label in enumerate(col_labels):
        c.drawString(x + 2, y, label)
        x += col_widths[i]

    # Separator line
    y -= 4
    c.setStrokeColorRGB(*COLOR_GRAY)
    c.setLineWidth(0.5)
    c.line(MARGIN_LEFT, y, MARGIN_LEFT + sum(col_widths), y)
    y -= 8

    # Data rows
    c.setFont("Helvetica", FONT_TABLE)
    for row_label, attr in rows:
        x = MARGIN_LEFT
        c.setFillColorRGB(*COLOR_BLACK)
        c.drawString(x + 2, y, row_label)
        x += col_widths[0]

        for i in range(1, 5):
            lb = col_bytes[i]
            p = params.get(lb)
            val = getattr(p, attr, None) if p else None
            if val is not None:
                text = str(int(round(val))) if attr in ("Fo", "Ti") else f"{val:.1f}"
                is_abnormal = False
                if attr == "To" and classify_channel(val) != VenousGrade.NORMAL:
                    is_abnormal = True
                elif attr == "Vo" and classify_pump(val) != "normal":
                    is_abnormal = True
                if is_abnormal:
                    c.setFillColorRGB(*COLOR_RED)
                else:
                    c.setFillColorRGB(*COLOR_CYAN)
                c.drawString(x + 8, y, text)
            else:
                c.setFillColorRGB(*COLOR_GRAY)
                c.drawString(x + 8, y, "-")
            x += col_widths[i]

        y -= 10

    return y


def _draw_classification_table(c: Canvas, y: float, rows: list,
                                x_offset: float = None) -> float:
    """Draw the classification summary table with red for all abnormal results."""
    x0 = x_offset if x_offset is not None else MARGIN_LEFT

    c.setFont("Helvetica-Bold", 7.5)
    c.setFillColorRGB(*COLOR_BLACK)

    headers = ["Membro", "Cond.", "Classif.", "Bomba"]
    col_widths = [40, 40, 65, 60]
    x = x0
    for i, h in enumerate(headers):
        c.drawString(x + 2, y, h)
        x += col_widths[i]

    y -= 3
    c.setStrokeColorRGB(*COLOR_GRAY)
    c.setLineWidth(0.5)
    c.line(x0, y, x0 + sum(col_widths), y)
    y -= 8

    c.setFont("Helvetica", 7.5)
    for row in rows:
        x = x0
        c.setFillColorRGB(*COLOR_BLACK)
        c.drawString(x + 2, y, row["limb"])
        x += col_widths[0]
        c.drawString(x + 2, y, row["tourniquet"])
        x += col_widths[1]

        grade = row["grade"]
        if grade == "Normal":
            c.setFillColorRGB(0, 0.5, 0)
        else:
            c.setFillColorRGB(*COLOR_RED)
        c.drawString(x + 2, y, grade)
        x += col_widths[2]

        pump = row["pump"]
        if pump == "Adequada":
            c.setFillColorRGB(0, 0.5, 0)
        else:
            c.setFillColorRGB(*COLOR_RED)
        c.drawString(x + 2, y, pump)

        y -= 10

    return y


def _draw_advanced_analysis(c: Canvas, y: float, params: Dict) -> float:
    """Draw the advanced analysis section: asymmetry + tourniquet effect."""
    lines = []

    # Bilateral asymmetry
    p_mie = params.get(0xDF)
    p_mid = params.get(0xE1)
    if p_mie and p_mid:
        asym = bilateral_asymmetry(p_mie, p_mid)
        if asym:
            parts = []
            for attr, pct in asym.items():
                val_mie = getattr(p_mie, attr)
                val_mid = getattr(p_mid, attr)
                unit = "s" if attr in ("To", "tau") else "%"
                label = "\u03c4" if attr == "tau" else attr
                severity = ""
                if pct > 40:
                    severity = " (muito significativa)"
                elif pct > 20:
                    severity = " (significativa)"
                parts.append(f"{label}: MIE {val_mie:.1f}{unit} vs MID {val_mid:.1f}{unit}"
                             f" = {pct:.1f}%{severity}")
            lines.append(("Assimetria bilateral: ", parts))

    # Tourniquet effect
    tq_parts = []
    for limb, lb_sem, lb_com in [("MIE", 0xDF, 0xE0), ("MID", 0xE1, 0xE2)]:
        p_sem = params.get(lb_sem)
        p_com = params.get(lb_com)
        if p_sem and p_com:
            eff = tourniquet_effect(p_sem, p_com)
            to_pct = eff.get("To_pct")
            if to_pct is not None:
                sign = "+" if to_pct >= 0 else ""
                # Mesma regra do texto do diagnóstico e da tela.
                interp = TOURNIQUET_LABEL[tourniquet_comparison(exact_to(p_sem), exact_to(p_com))]
                tq_parts.append(
                    f"{limb}: To {p_sem.To:.1f}s \u2192 {p_com.To:.1f}s "
                    f"({sign}{to_pct:.1f}%) {interp}"
                )
                share = tourniquet_correction_text(exact_to(p_sem), exact_to(p_com))
                if share:
                    tq_parts[-1] += f"; {share}"
    if tq_parts:
        lines.append(("Efeito do garrote: ", tq_parts))

    if not lines:
        return y

    # Draw
    font_size = 7.5
    c.setFont("Helvetica-Bold", font_size)
    c.setFillColorRGB(*COLOR_CYAN)
    c.drawString(MARGIN_LEFT, y, "Análise Avançada")
    y -= 10

    for header, parts in lines:
        c.setFont("Helvetica-Bold", font_size)
        c.setFillColorRGB(*COLOR_BLACK)
        c.drawString(MARGIN_LEFT, y, header)
        y -= 9
        c.setFont("Helvetica", font_size)
        for part in parts:
            c.setFillColorRGB(*COLOR_CYAN)
            c.drawString(MARGIN_LEFT + 10, y, part)
            y -= 9

    y -= 3
    return y


def _wrap_text(text: str, max_width: float, font_name: str, font_size: float,
               canvas: Canvas) -> List[str]:
    """Simple word-wrap for text into lines that fit max_width."""
    words = []
    for word in text.split():
        # A word wider than the line (a long code, a URL) is cut to fit.
        while canvas.stringWidth(word, font_name, font_size) > max_width and len(word) > 1:
            cut = len(word) - 1
            while cut > 1 and canvas.stringWidth(word[:cut], font_name, font_size) > max_width:
                cut -= 1
            words.append(word[:cut])
            word = word[cut:]
        words.append(word)
    lines = []
    current = ""
    for word in words:
        test = f"{current} {word}".strip()
        if canvas.stringWidth(test, font_name, font_size) <= max_width:
            current = test
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [""]


def _placeholder_png(label_byte: int, w_in: float, h_in: float, dpi: int) -> bytes:
    """Generate a placeholder chart PNG for missing channels."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(w_in, h_in), dpi=dpi)
    desc = LABEL_DESCRIPTIONS.get(label_byte, f"0x{label_byte:02X}")
    ax.text(0.5, 0.5, f"{desc}\nSem dados", ha='center', va='center',
            fontsize=9, color='gray')
    ax.set_xticks([])
    ax.set_yticks([])
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=dpi, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    return buf.read()
