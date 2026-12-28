"""
pdf_report.py — Generates an A4 Transformer Design Sheet PDF
with the "Optimus Prime - Transformer Design Predictor" header,
vector Optimus Prime head logo, dynamic v4.4 versioning, INR/kg radiator billing,
and (when Phase 1 + Phase 2 outputs are provided) Page 3: Manufacturing Details,
Tank/Cooling/Oil Sizing & Full Itemized Material BOM.
"""

from datetime import datetime
import html
from io import BytesIO
from typing import Any, Optional
from pdf_page4_kitting import append_shop_floor_kitting_page
from reportlab.graphics.shapes import Drawing, Group, Line, Polygon, Rect
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

BRAND_TITLE = "Optimus Prime - Transformer Design Predictor"

# Color palette
NAVY = colors.HexColor("#0F3460")
SLATE_BG = colors.HexColor("#F0F4F9")
LIGHT_BG = colors.HexColor("#FAFBFD")
BORDER = colors.HexColor("#CBD5E1")
WARN_BG = colors.HexColor("#FFF8E1")
WARN_BORDER = colors.HexColor("#D97706")
OK_BG = colors.HexColor("#ECFDF5")
OK_TEXT = colors.HexColor("#065F46")
TEXT_DARK = colors.HexColor("#1E293B")
TEXT_MUTED = colors.HexColor("#64748B")


def _optimus_logo(size_mm: float = 11.5) -> Drawing:
    """Draws a crisp vector Optimus Prime head logo (no external image needed)."""
    size_pt = size_mm * mm
    d = Drawing(size_pt, size_pt)
    scale = size_pt / 40.0

    blue_dark = colors.HexColor("#1D4ED8")
    blue_mid = colors.HexColor("#2563EB")
    blue_light = colors.HexColor("#60A5FA")
    blue_edge = colors.HexColor("#93C5FD")
    visor_bg = colors.HexColor("#091930")
    eye_cyan = colors.HexColor("#38BDF8")
    silver_light = colors.HexColor("#E2E8F0")
    silver_mid = colors.HexColor("#CBD5E1")
    silver_dark = colors.HexColor("#64748B")

    g = Group(
        Polygon([4, 15, 4, 32, 8, 35, 9.5, 28, 9.5, 14], fillColor=blue_mid, strokeColor=blue_edge, strokeWidth=0.45),
        Polygon([36, 15, 36, 32, 32, 35, 30.5, 28, 30.5, 14], fillColor=blue_mid, strokeColor=blue_edge, strokeWidth=0.45),
        Polygon([9, 13, 9, 30, 14, 35, 26, 35, 31, 30, 31, 13, 27, 8, 13, 8], fillColor=blue_dark, strokeColor=blue_edge, strokeWidth=0.5),
        Polygon([16.8, 27, 15.8, 38.2, 24.2, 38.2, 23.2, 27], fillColor=blue_mid, strokeColor=blue_edge, strokeWidth=0.45),
        Polygon([18.5, 28, 18.0, 36.6, 22.0, 36.6, 21.5, 28], fillColor=silver_light, strokeColor=None),
        Polygon([11, 25.8, 20, 23.8, 29, 25.8, 28, 28.5, 20, 26.8, 12, 28.5], fillColor=blue_light, strokeColor=None),
        Polygon([11, 20, 29, 20, 29, 25.6, 20, 23.8, 11, 25.6], fillColor=visor_bg, strokeColor=None),
        Polygon([12.4, 22.1, 18.2, 21.4, 18.2, 23.4, 12.4, 24.2], fillColor=eye_cyan, strokeColor=None),
        Polygon([27.6, 22.1, 21.8, 21.4, 21.8, 23.4, 27.6, 24.2], fillColor=eye_cyan, strokeColor=None),
        Polygon([18.6, 19.8, 21.4, 19.8, 21.0, 24.6, 19.0, 24.6], fillColor=silver_mid, strokeColor=None),
        Rect(9.2, 11.2, 2.1, 5.8, fillColor=silver_dark, strokeColor=None),
        Rect(28.7, 11.2, 2.1, 5.8, fillColor=silver_dark, strokeColor=None),
        Polygon([11, 19.6, 20, 21.2, 29, 19.6, 27.4, 9.5, 20, 6.2, 12.6, 9.5], fillColor=silver_light, strokeColor=silver_dark, strokeWidth=0.5),
        Polygon([20, 21.2, 29, 19.6, 27.4, 9.5, 20, 6.2], fillColor=silver_mid, strokeColor=None),
        Line(20, 21.0, 20, 6.5, strokeColor=silver_dark, strokeWidth=0.6),
        Line(13.2, 16.4, 18.4, 17.2, strokeColor=silver_dark, strokeWidth=0.55),
        Line(13.8, 13.4, 18.4, 14.2, strokeColor=silver_dark, strokeWidth=0.55),
        Line(26.8, 16.4, 21.6, 17.2, strokeColor=silver_dark, strokeWidth=0.55),
        Line(26.2, 13.4, 21.6, 14.2, strokeColor=silver_dark, strokeWidth=0.55),
        Polygon([15.4, 6.4, 24.6, 6.4, 23.0, 3.6, 17.0, 3.6], fillColor=blue_mid, strokeColor=blue_edge, strokeWidth=0.45),
    )
    g.transform = (scale, 0, 0, scale, 0, 0)
    d.add(g)
    return d


def _pdf_inr(amount: float) -> str:
    """Indian comma grouping using ASCII 'INR' (safe in built-in PDF fonts)."""
    n = int(round(float(amount)))
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) <= 3:
        return f"{sign}INR {s}"
    last3, rest = s[-3:], s[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return f"{sign}INR {','.join(reversed(groups))},{last3}"


def _pdf_lakhs_crores(amount: float, short: bool = False) -> str:
    sign = "-" if amount < 0 else ""
    abs_val = abs(float(amount))
    if abs_val >= 1e7:
        val = abs_val / 1e7
        unit = "Cr" if short else ("Crore" if round(val, 2) == 1.0 else "Crores")
        return f"{sign}INR {val:.2f} {unit}"
    if abs_val >= 1e5:
        val = abs_val / 1e5
        unit = "L" if short else ("Lakh" if round(val, 2) == 1.0 else "Lakhs")
        return f"{sign}INR {val:.2f} {unit}"
    return _pdf_inr(amount)


def _section_bar(title: str, style: ParagraphStyle) -> Table:
    tbl = Table([[Paragraph(title, style)]], colWidths=[190 * mm])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 2.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
    ]))
    return tbl


def _kv_grid(rows: list[list[str]], col_widths: list[float], font_size: float = 7.6, vpad: float = 2.8) -> Table:
    tbl = Table(rows, colWidths=col_widths)
    style_cmds = [
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), font_size),
        ("TEXTCOLOR", (0, 0), (-1, -1), TEXT_DARK),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), vpad),
        ("BOTTOMPADDING", (0, 0), (-1, -1), vpad),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]
    for c in range(0, len(col_widths), 2):
        style_cmds.append(("BACKGROUND", (c, 0), (c, -1), SLATE_BG))
        style_cmds.append(("FONTNAME", (c, 0), (c, -1), "Helvetica-Bold"))
        style_cmds.append(("TEXTCOLOR", (c, 0), (c, -1), NAVY))
    tbl.setStyle(TableStyle(style_cmds))
    return tbl


def _mini_header(
    rating_kva: float,
    work_order: str,
    date_str: str,
    title_style: ParagraphStyle,
    subtitle_style: ParagraphStyle,
) -> Table:
    tbl = Table(
        [[
            _optimus_logo(9.5),
            Paragraph(BRAND_TITLE, title_style),
            Paragraph(f"{rating_kva:g} kVA | WO: {html.escape(work_order)} | {date_str}", subtitle_style),
        ]],
        colWidths=[13 * mm, 111 * mm, 66 * mm],
    )
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("ALIGN", (0, 0), (0, 0), "CENTER"),
        ("ALIGN", (2, 0), (2, 0), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 5),
        ("RIGHTPADDING", (0, 0), (0, 0), 2),
        ("LEFTPADDING", (1, 0), (1, 0), 3),
        ("RIGHTPADDING", (2, 0), (2, 0), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 4.0),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4.0),
    ]))
    return tbl


def build_design_sheet_pdf(
    spec: dict[str, Any],
    hybrid: dict[str, float],
    mlp: dict[str, float],
    meta: dict[str, Any],
    warnings_out: list[str],
    project_info: dict[str, str],
    manufacturing: Optional[dict[str, Any]] = None,
    thermal_tank: Optional[dict[str, Any]] = None,
) -> bytes:
    """
    Builds a 2-page A4 design sheet PDF, or a 3-page A4 PDF including
    active-part manufacturing, tank/cooling sizing, and full itemized BOM
    when `manufacturing` or `thermal_tank` is passed.
    """
    buf = BytesIO()
    rating_kva = float(spec["Rating"])
    has_p3 = bool(manufacturing or thermal_tank)
    total_pages = 3 if has_p3 else 2

    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=10 * mm,
        rightMargin=10 * mm,
        topMargin=10 * mm,
        bottomMargin=10 * mm,
        title=f"{BRAND_TITLE} - {rating_kva:g} kVA",
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("TitleBar", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=11, leading=14, textColor=colors.white)
    subtitle_style = ParagraphStyle("SubBar", parent=styles["Normal"], fontName="Helvetica", fontSize=8, leading=11, textColor=colors.HexColor("#DCE8F8"))
    sec_style = ParagraphStyle("SecBar", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=8.2, leading=10.0, textColor=colors.white)
    small_style = ParagraphStyle("Small", parent=styles["Normal"], fontName="Helvetica", fontSize=6.9, leading=9.0, textColor=TEXT_MUTED)
    warn_style = ParagraphStyle("Warn", parent=styles["Normal"], fontName="Helvetica", fontSize=6.9, leading=9.0, textColor=colors.HexColor("#7C2D12"))

    model_ver = meta.get("model_version", "4.4")
    customer = project_info.get("customer") or "Standard Customer"
    work_order = project_info.get("work_order") or "DRAFT-EST"
    designed_by = project_info.get("designed_by") or f"Optimus Prime AI (v{model_ver})"
    company_name = (project_info.get("company_name") or "").strip()
    date_str = datetime.now().strftime("%d-%m-%Y")

    hv_v = float(spec["HV_Line_Voltage"])
    lv_v = float(spec["LV_Line_Voltage"])
    hv_kv = hv_v / 1000.0
    lv_kv = lv_v / 1000.0
    cond_mat = str(spec["Conductor_Material"])
    core_grade = str(spec["Core_Grade"])
    cooling = str(spec["Cooling_Type"])

    total_cost = float(hybrid["Total_Cost"])
    mlp_cost = float(mlp["Total_Cost"])

    sub_prefix = (
        f"{html.escape(company_name)} | "
        if company_name and company_name.lower() != BRAND_TITLE.lower()
        else ""
    )

    story = []

    # PAGE 1 — FULL TRANSFORMER DESIGN SHEET
    banner_left = Paragraph(
        f"{BRAND_TITLE}<br/>"
        f"<font size='8.2'>{sub_prefix}{rating_kva:g} kVA, {hv_kv:g}/{lv_kv:g} kV, 3-Phase, "
        f"{spec['Vector_Group']}, {cooling} ({cond_mat} / {core_grade})</font>",
        title_style,
    )
    banner_right = Paragraph(
        f"<b>Estimated Total Cost</b><br/>"
        f"<font size='10.8'><b>{_pdf_inr(total_cost)}</b></font><br/>"
        f"<font size='7.8'>{_pdf_lakhs_crores(total_cost, False)} | {meta.get('cost_source', 'XGB 100%')}</font>",
        subtitle_style,
    )
    banner_tbl = Table([[_optimus_logo(11.5), banner_left, banner_right]], colWidths=[15 * mm, 109 * mm, 66 * mm])
    banner_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("ALIGN", (0, 0), (0, 0), "CENTER"),
        ("ALIGN", (2, 0), (2, 0), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (0, 0), 5),
        ("RIGHTPADDING", (0, 0), (0, 0), 2),
        ("LEFTPADDING", (1, 0), (1, 0), 3),
        ("RIGHTPADDING", (1, 0), (1, 0), 4),
        ("LEFTPADDING", (2, 0), (2, 0), 4),
        ("RIGHTPADDING", (2, 0), (2, 0), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    story.append(banner_tbl)
    story.append(Spacer(1, 3.5 * mm))

    story.append(_kv_grid(
        [
            ["Customer", customer, "Work Order", work_order, "Ref. Temp", "75 deg C", "Date", date_str],
            ["Rating (kVA)", f"{rating_kva:g}", "Volt Ratio", f"{hv_v:g}/{lv_v:g} V", "Standard BIL", f"{spec['Standard_BIL']:g} kV", "Capitalisation", "Yes (1)" if int(spec["Capitalization"]) == 1 else "No (0)"],
        ],
        [24 * mm, 24 * mm, 24 * mm, 24 * mm, 24 * mm, 23 * mm, 24 * mm, 23 * mm],
    ))
    story.append(Spacer(1, 3 * mm))

    story.append(_section_bar("1. ELECTRICAL SPECIFICATION & GUARANTEED RATINGS", sec_style))
    story.append(_kv_grid(
        [
            ["HV Line Volts", f"{hv_v:,.0f} V", "Cooling Type", cooling, "HV Conn. Type", meta["hv_conn"]],
            ["LV Line Volts", f"{lv_v:,.0f} V", "Frequency", f"{spec['Frequency']:g} Hz", "LV Conn. Type", meta["lv_conn"]],
            ["Vector Group", str(spec["Vector_Group"]), "% Impedance", f"{spec['Target_Pct_Impedance']:g} %", "Conductor (LV/HV)", f"{cond_mat} / {cond_mat}"],
            ["Core Grade", core_grade, "Bmax Limit", f"{spec['Max_Flux_Density_max']:.3f} T", "Volts / Turn", f"{meta['volts_per_turn']:.3f} V"],
            ["HV Current (Ph/Ln)", f"{meta['hv_phase_current_a']:.2f} / {meta['hv_line_current_a']:.2f} A",
             "LV Current (Ph/Ln)", f"{meta['lv_phase_current_a']:.2f} / {meta['lv_line_current_a']:.2f} A",
             "Model Version", f"Hybrid MLP+XGB v{model_ver}"],
        ],
        [32 * mm, 31 * mm, 32 * mm, 31 * mm, 33 * mm, 31 * mm],
    ))
    story.append(Spacer(1, 3 * mm))

    story.append(_section_bar("2. CORE, WINDING & CLEARANCE DESIGN PARAMETERS", sec_style))
    story.append(_kv_grid(
        [
            ["Core Width (SW)", f"{hybrid['Core_Width']:.3f} mm",
             "LV Turns (Derived)", f"{hybrid['LV_Turns']:.2f} (Rnd: {meta['lv_turns_rounded']})",
             "HV Turns (Derived)", f"{meta['hv_turns_derived']} turns"],
            ["Flux Density (Oper.)", f"{hybrid['Flux_Density']:.4f} T",
             "LV Width / Dia", f"{hybrid['LV_Width_Dia']:.3f} mm",
             "HV Width / Dia", f"{hybrid['HV_Width_Dia']:.3f} mm"],
            ["Core Area (Net)", f"{meta['core_area_cm2']:.1f} cm2",
             "LV Thickness", f"{hybrid['LV_Thickness']:.3f} mm",
             "LV to HV Gap", f"{hybrid['LV_to_HV_Gap']:.3f} mm"],
            ["Core Stacking Factor", f"{meta['stacking_factor']:.2f}",
             "LV Cond. Area (WxT)", f"{meta['lv_conductor_area_mm2']:.2f} mm2",
             "LV Edge Strip", f"{hybrid['LV_Edge_Strip']:.3f} mm"],
            ["Core Area Bounds", f"{spec['Core_Area_min']:,.0f} - {spec['Core_Area_max']:,.0f} mm2",
             "LV Current Density", f"{meta['lv_current_density_a_mm2']:.2f} A/mm2",
             "Window H / W Bounds", f"H:{spec['Window_Height_min']:g}-{spec['Window_Height_max']:g} | W:{spec['Window_Width_min']:g}-{spec['Window_Width_max']:g} mm"],
        ],
        [34 * mm, 29 * mm, 34 * mm, 29 * mm, 35 * mm, 29 * mm],
    ))
    story.append(Spacer(1, 3 * mm))

    story.append(_section_bar("3. LOSSES & ELECTRICAL PERFORMANCE", sec_style))
    story.append(_kv_grid(
        [
            ["No-Load Loss (NLL)", f"{spec['No_Load_Loss']:,.2f} W",
             "100% Total Losses", f"{meta['total_loss_100_w']:,.2f} W",
             "Efficiency (100% Load)", f"{meta['efficiency_100_pct']:.3f} %"],
            ["Load Loss (LL)", f"{spec['Load_Loss']:,.2f} W",
             "50% Total Losses", f"{meta['total_loss_50_w']:,.2f} W",
             "Target Impedance", f"{spec['Target_Pct_Impedance']:g} %"],
        ],
        [35 * mm, 28 * mm, 35 * mm, 28 * mm, 35 * mm, 29 * mm],
    ))
    story.append(Spacer(1, 3 * mm))

    story.append(_section_bar("4. INPUT MATERIAL RATES & COST ESTIMATION SUMMARY", sec_style))
    rate_rows = [
        ["Material / Cost Component", "Unit", "Input Rate", "Model Reference / Notes"],
        ["Core Steel (AMTSA1 / CRGO)", "INR / kg", f"{spec['AMTSA1']:,.2f}", f"Grade: {core_grade}"],
        ["LV Conductor Copper (SE)", "INR / kg", f"{spec['LV_Strip_Cu_SE']:,.2f}", f"Active Cond.: {cond_mat}"],
        ["LV Conductor Aluminium (SE)", "INR / kg", f"{spec['LV_Strip_Al_SE']:,.2f}", "Runtime input / derived"],
        ["HV Conductor Copper (SE)", "INR / kg", f"{spec['HV_Wire_Cu_SE']:,.2f}", "HV winding rate"],
        ["Transformer Oil", "INR / litre", f"{spec['Oil_Cost']:,.2f}", f"Cooling: {cooling}"],
        ["MS Tank Steel", "INR / kg", f"{spec['MS_Cost']:,.2f}", "Tank & structure"],
        ["PS Radiator Panel", "INR / kg", f"{spec['PS_Radiator_Cost']:,.2f}", "Radiator steel rate"],
        ["Insulation Paper", "INR / kg", f"{spec['Insulation_Cost']:,.2f}", f"BIL: {spec['Standard_BIL']:g} kV"],
        ["Other Materials / Sundries", "INR", f"{spec['Other_Material_Cost']:,.2f}", "Fittings & accessories"],
        ["MLP Pre-Correction Cost", "INR", _pdf_inr(mlp_cost), _pdf_lakhs_crores(mlp_cost, False)],
        ["PREDICTED TOTAL COST (HYBRID)", "INR", _pdf_inr(total_cost), f"{_pdf_lakhs_crores(total_cost, False)} ({meta.get('cost_source', 'XGB 100%')})"],
    ]
    rate_tbl = Table(rate_rows, colWidths=[62 * mm, 28 * mm, 42 * mm, 58 * mm])
    rate_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
        ("FONTNAME", (0, 1), (-1, -2), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.6),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("ROWBACKGROUNDS", (0, 1), (-1, -3), [colors.white, LIGHT_BG]),
        ("BACKGROUND", (0, -1), (-1, -1), NAVY),
        ("TEXTCOLOR", (0, -1), (-1, -1), colors.white),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, -1), (-1, -1), 8.2),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 2.8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.8),
    ]))
    story.append(rate_tbl)

    if warnings_out:
        story.append(Spacer(1, 3 * mm))
        warn_html = "<b>DIAGNOSTIC WARNINGS (Review Before Manufacturing / Quoting):</b><br/>" + "<br/>".join(
            f"&bull; {html.escape(w)}" for w in warnings_out
        )
        w_tbl = Table([[Paragraph(warn_html, warn_style)]], colWidths=[190 * mm])
        w_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), WARN_BG),
            ("BOX", (0, 0), (-1, -1), 0.7, WARN_BORDER),
            ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        story.append(w_tbl)

    story.append(Spacer(1, 5 * mm))
    sign_tbl = Table(
        [[f"Designed by: {designed_by}", "Checked by: ____________________", "Approved by: ____________________"]],
        colWidths=[64 * mm, 63 * mm, 63 * mm],
    )
    sign_tbl.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.8),
        ("TEXTCOLOR", (0, 0), (-1, -1), TEXT_DARK),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("LINEABOVE", (0, 0), (-1, 0), 0.5, BORDER),
    ]))
    story.append(sign_tbl)
    story.append(Spacer(1, 2 * mm))
    story.append(Paragraph(f"Page 1 / {total_pages}  |  {BRAND_TITLE} (Hybrid MLP+XGBoost v{model_ver})", small_style))

    # PAGE 2 — DESIGN ITERATION & SUMMARY TABLE
    story.append(PageBreak())
    story.append(_mini_header(rating_kva, work_order, date_str, title_style, subtitle_style))
    story.append(Spacer(1, 3.5 * mm))

    story.append(_section_bar("DESIGN SUMMARY & SPECIFICATION RECORD", sec_style))
    story.append(Spacer(1, 2 * mm))
    story.append(_kv_grid(
        [
            ["Customer", customer, "Work Order", work_order, "Date", date_str],
            ["Rating", f"{rating_kva:g} kVA", "Voltage", f"{hv_v:g}/{lv_v:g} V", "Frequency", f"{spec['Frequency']:g} Hz"],
            ["Vector Group", str(spec["Vector_Group"]), "Cooling", cooling, "Impedance", f"{spec['Target_Pct_Impedance']:g} %"],
            ["Core Grade", core_grade, "Cond. Material", f"{cond_mat}/{cond_mat}", "Impulse BIL", f"{spec['Standard_BIL']:g} kV"],
            ["Core Width", f"{hybrid['Core_Width']:.3f} mm", "Flux Density", f"{hybrid['Flux_Density']:.4f} T", "LV Turns", f"{hybrid['LV_Turns']:.2f} ({meta['lv_turns_rounded']})"],
            ["LV Width/Dia", f"{hybrid['LV_Width_Dia']:.3f} mm", "LV Thickness", f"{hybrid['LV_Thickness']:.3f} mm", "HV Width/Dia", f"{hybrid['HV_Width_Dia']:.3f} mm"],
            ["LV to HV Gap", f"{hybrid['LV_to_HV_Gap']:.3f} mm", "LV Edge Strip", f"{hybrid['LV_Edge_Strip']:.3f} mm", "Valid Designs", f"1 (Hybrid v{model_ver})"],
        ],
        [32 * mm, 31 * mm, 32 * mm, 31 * mm, 33 * mm, 31 * mm],
    ))
    story.append(Spacer(1, 5 * mm))

    story.append(_section_bar("OPTIMISED DESIGN OUTPUT TABLE", sec_style))
    summary_headers = [
        "Sno", "Flux\n(T)", "Core W\n(mm)", "LV\nTurns", "LV Wd\n(mm)", "LV Thk\n(mm)",
        "HV Dia\n(mm)", "LV-HV\n(mm)", "LV Edge\n(mm)", "NLL\n(W)", "LL\n(W)", "%Z", "Price\n(INR)"
    ]
    summary_row = [
        "1",
        f"{hybrid['Flux_Density']:.3f}",
        f"{hybrid['Core_Width']:.2f}",
        f"{meta['lv_turns_rounded']}",
        f"{hybrid['LV_Width_Dia']:.2f}",
        f"{hybrid['LV_Thickness']:.2f}",
        f"{hybrid['HV_Width_Dia']:.2f}",
        f"{hybrid['LV_to_HV_Gap']:.2f}",
        f"{hybrid['LV_Edge_Strip']:.2f}",
        f"{spec['No_Load_Loss']:.1f}",
        f"{spec['Load_Loss']:.1f}",
        f"{spec['Target_Pct_Impedance']:.2f}",
        _pdf_inr(total_cost).replace("INR ", ""),
    ]
    sum_widths = [8 * mm, 13 * mm, 15 * mm, 13 * mm, 13 * mm, 13 * mm, 13 * mm, 15 * mm, 14 * mm, 15 * mm, 16 * mm, 11 * mm, 31 * mm]
    sum_tbl = Table([summary_headers, summary_row], colWidths=sum_widths)
    sum_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
        ("FONTNAME", (0, 1), (-1, 1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.2),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("ALIGN", (-1, 1), (-1, 1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(sum_tbl)
    story.append(Spacer(1, 5 * mm))

    story.append(_section_bar("HYBRID (FINAL) VS. MLP PRE-CORRECTION COMPARISON", sec_style))
    comp_rows = [["Parameter", "Unit", "Hybrid (Final)", "MLP Only", "Delta"]]
    for label, key, unit in [
        ("Total Cost", "INR", "INR"),
        ("Core Width", "Core_Width", "mm"),
        ("Flux Density", "Flux_Density", "T"),
        ("LV Turns (Derived)", "LV_Turns", "turns"),
        ("LV Width / Dia", "LV_Width_Dia", "mm"),
        ("LV Thickness", "LV_Thickness", "mm"),
        ("HV Width / Dia", "HV_Width_Dia", "mm"),
        ("LV to HV Gap", "LV_to_HV_Gap", "mm"),
        ("LV Edge Strip", "LV_Edge_Strip", "mm"),
    ]:
        if label == "Total Cost":
            delta_pct = (total_cost - mlp_cost) / max(mlp_cost, 1.0) * 100.0
            comp_rows.append([
                label, unit,
                f"{_pdf_inr(total_cost)} ({_pdf_lakhs_crores(total_cost, True)})",
                f"{_pdf_inr(mlp_cost)} ({_pdf_lakhs_crores(mlp_cost, True)})",
                f"{delta_pct:+.1f}%",
            ])
        else:
            h_v, m_v = float(hybrid[key]), float(mlp[key])
            d_v = h_v - m_v
            d_pct = (d_v / abs(m_v) * 100.0) if m_v != 0 else 0.0
            comp_rows.append([label, unit, f"{h_v:.3f}", f"{m_v:.3f}", f"{d_v:+.2f} ({d_pct:+.1f}%)"])

    comp_tbl = Table(comp_rows, colWidths=[48 * mm, 18 * mm, 46 * mm, 46 * mm, 32 * mm])
    comp_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
        ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.6),
        ("ALIGN", (2, 0), (-1, -1), "RIGHT"),
        ("GRID", (0, 0), (-1, -1), 0.4, BORDER),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(comp_tbl)
    story.append(Spacer(1, 6 * mm))

    story.append(Paragraph(
        f"Note: Core Width, Flux Density, LV/HV conductor dimensions, clearances, and Total Cost are predicted by the "
        f"v{model_ver} Hybrid MLP+XGBoost model (5:1 asymmetric cost loss, INR/kg radiator billing, decoupled geometry/cost). "
        f"LV/HV Turns, currents, volts/turn, net core area, and full-load efficiency are derived from standard transformer physics. "
        f"Verify all mechanical clearances and short-circuit thermal limits prior to shop-floor release.",
        small_style,
    ))
    story.append(Spacer(1, 4 * mm))
    story.append(Paragraph(f"Page 2 / {total_pages}  |  {BRAND_TITLE} (Hybrid MLP+XGBoost v{model_ver})", small_style))

    # PAGE 3 — PHASE 1 + 2 MANUFACTURING DETAILS, TANK/COOLING & FULL BOM
    if has_p3:
        story.append(PageBreak())
        story.append(_mini_header(rating_kva, work_order, date_str, title_style, subtitle_style))
        story.append(Spacer(1, 2.0 * mm))

        p3_flags: list[str] = []

        if manufacturing:
            core = manufacturing["core"]
            lv_w = manufacturing["lv_winding"]
            hv_w = manufacturing["hv_winding"]
            verif = manufacturing["verification"]
            p3_flags.extend(verif.get("flags", []))

            story.append(_section_bar("5. ACTIVE-PART MANUFACTURING (STEPPED CORE, WINDINGS & PHYSICS CHECK)", sec_style))
            story.append(Spacer(1, 1.2 * mm))

            pkt_rows = [["Step", "Slit W (mm)", "Stack T (mm)", "Gross (mm2)"]]
            for pkt in core.get("packets", []):
                pkt_rows.append([
                    str(pkt["step"]),
                    f"{pkt['slit_width_mm']:.1f}",
                    f"{pkt['stack_thickness_mm']:.1f}",
                    f"{pkt['gross_area_mm2']:,.0f}",
                ])
            pkt_tbl = Table(pkt_rows, colWidths=[14 * mm, 24 * mm, 24 * mm, 24 * mm])
            pkt_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("ALIGN", (3, 1), (3, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("TOPPADDING", (0, 0), (-1, -1), 1.0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.0),
            ]))

            v_status = verif.get("status", "REVIEW")
            verif_rows = [
                ["Core Dia / Steps", f"{core['circumscribing_dia_mm']:.1f} mm ({core['step_count']} steps)"],
                ["Net Core Area / Fill", f"{core['net_core_area_cm2']:.1f} cm2 ({core['circle_fill_factor']:.3f})"],
                ["Core Weight / Window", f"{core['weight_kg']:,.1f} kg | H:{core['window_height_mm']:.0f} W:{core['window_width_mm']:.0f}"],
                ["NLL Calc vs. Guar.", f"{verif['calc_no_load_loss_w']:,.0f} vs {verif['guaranteed_nll_w']:,.0f} W ({verif['nll_deviation_pct']:+.1f}%)"],
                ["LL Calc vs. Guar.", f"{verif['calc_load_loss_w']:,.0f} vs {verif['guaranteed_ll_w']:,.0f} W ({verif['ll_deviation_pct']:+.1f}%)"],
                ["%R / %X / %Z (Calc)", f"{verif['calc_pct_r']:.2f} / {verif['calc_pct_x']:.2f} / {verif['calc_pct_z']:.2f}%"],
                ["Target %Z / Dev.", f"{verif['target_pct_z']:.2f}% ({verif['z_deviation_pct']:+.1f}%)"],
                ["Active-Part Check", v_status],
            ]
            verif_tbl = _kv_grid(verif_rows, [38 * mm, 62 * mm], font_size=6.6, vpad=1.5)
            if v_status == "PASS":
                verif_tbl.setStyle(TableStyle([("BACKGROUND", (1, -1), (1, -1), OK_BG), ("TEXTCOLOR", (1, -1), (1, -1), OK_TEXT), ("FONTNAME", (1, -1), (1, -1), "Helvetica-Bold")]))
            else:
                verif_tbl.setStyle(TableStyle([("BACKGROUND", (1, -1), (1, -1), WARN_BG), ("TEXTCOLOR", (1, -1), (1, -1), WARN_BORDER), ("FONTNAME", (1, -1), (1, -1), "Helvetica-Bold")]))

            side_by_side = Table([[pkt_tbl, "", verif_tbl]], colWidths=[86 * mm, 4 * mm, 100 * mm])
            side_by_side.setStyle(TableStyle([
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]))
            story.append(side_by_side)
            story.append(Spacer(1, 1.8 * mm))

            w_rows = [
                ["Winding", "Type", "Bare (mm)", "Ins. (mm)", "Turns", "Layers x TPL", "Height (mm)", "ID / OD (mm)", "MTL / R75", "Wt (kg)"],
                [
                    f"LV ({lv_w['conductor']})",
                    "Strip",
                    f"{lv_w['bare_width_mm']:.1f}x{lv_w['bare_thickness_mm']:.1f}",
                    f"{lv_w['insulated_width_mm']:.1f}x{lv_w['insulated_thickness_mm']:.1f}",
                    str(lv_w["turns"]),
                    f"{lv_w['layers']} x {lv_w['turns_per_layer']}",
                    f"{lv_w['axial_height_mm']:.0f}",
                    f"{lv_w['id_mm']:.0f}/{lv_w['od_mm']:.0f}",
                    f"{lv_w['mtl_mm']:.0f}/{lv_w['resistance_75c_ohm']:.4f}",
                    f"{lv_w['weight_kg']:,.1f}",
                ],
                [
                    f"HV ({hv_w['conductor']})",
                    "Round" if "Round" in hv_w.get("conductor_type", "") else "Strip",
                    f"{hv_w['bare_width_mm']:.1f}x{hv_w['bare_thickness_mm']:.1f}",
                    f"{hv_w['insulated_width_mm']:.1f}x{hv_w['insulated_thickness_mm']:.1f}",
                    str(hv_w["turns"]),
                    f"{hv_w['layers']} x {hv_w['turns_per_layer']}",
                    f"{hv_w['axial_height_mm']:.0f}",
                    f"{hv_w['id_mm']:.0f}/{hv_w['od_mm']:.0f}",
                    f"{hv_w['mtl_mm']:.0f}/{hv_w['resistance_75c_ohm']:.3f}",
                    f"{hv_w['weight_kg']:,.1f}",
                ],
            ]
            w_tbl = Table(w_rows, colWidths=[18 * mm, 13 * mm, 19 * mm, 19 * mm, 12 * mm, 19 * mm, 18 * mm, 24 * mm, 30 * mm, 18 * mm])
            w_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.5),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
            ]))
            story.append(w_tbl)
            story.append(Spacer(1, 2.0 * mm))

        if thermal_tank:
            tk = thermal_tank["tank"]
            rad = thermal_tank["cooling_and_radiators"]
            oil = thermal_tank["oil_and_conservator"]
            bil_c = thermal_tank["bil_clearances_mm"]
            wt_s = thermal_tank["weights_summary_kg"]
            p3_flags.extend(thermal_tank.get("flags", []))

            story.append(_section_bar("6. TANK FABRICATION, BIL CLEARANCES, RADIATORS & OIL SIZING", sec_style))
            story.append(_kv_grid(
                [
                    ["Tank Inner (LxWxH)", f"{tk['inner_length_mm']:.0f}x{tk['inner_width_mm']:.0f}x{tk['inner_height_mm']:.0f} mm",
                     "Plate Thk (W/B/C)", f"{tk['wall_thk_mm']:.0f}/{tk['bottom_thk_mm']:.0f}/{tk['cover_thk_mm']:.0f} mm",
                     "Cover (LxW)", f"{tk['cover_outer_length_mm']:.0f}x{tk['cover_outer_width_mm']:.0f} mm"],
                    ["Flange (W x Thk)", f"{tk['flange_width_mm']:.0f} x {tk['flange_thk_mm']:.0f} mm",
                     "Limb Pitch", f"{tk['limb_pitch_mm']:.0f} mm",
                     "Neutrals (HV / LV)", f"{'Yes' if tk['has_hv_neutral'] else 'No'} / {'Yes' if tk['has_lv_neutral'] else 'No'}"],
                    ["BIL Tier Matched", f"{bil_c['matched_bil_tier_kv']:.0f} kV",
                     "Oil Clr (Wall/Ph/Yk)", f"{bil_c['hv_to_tank_wall_oil_mm']:.0f}/{bil_c['hv_phase_to_phase_oil_mm']:.0f}/{bil_c['hv_to_yoke_oil_mm']:.0f} mm",
                     "Air Clr (Ph-E/Ph-Ph)", f"{bil_c['air_phase_to_earth_mm']:.0f}/{bil_c['air_phase_to_phase_mm']:.0f} mm"],
                    ["Radiator Banks", f"{rad['num_banks']} x {rad['fins_per_bank']} fins ({rad['total_fins']})",
                     "Fin Size (W x C-C)", f"{rad['panel_width_mm']:.0f} x {rad['rad_cc_height_mm']:.0f} mm",
                     "Cooling Fans", f"{rad['fan_count']} x {rad['fan_dia_mm']} mm" if rad["has_fans"] else "None (ONAN)"],
                    ["Loss Basis / Cap.", f"{rad['design_loss_basis_w']:,.0f} / {rad['total_cooling_capacity_w']:,.0f} W",
                     "Est. Top-Oil Rise", f"{rad['est_top_oil_rise_c']:.1f} C (lim {rad['top_oil_rise_limit_c']:.0f} C)",
                     "ONAN Cap. Share", f"{rad['onan_capacity_pct_of_loss']:.1f} %"],
                    ["Oil (Tank + Rad.)", f"{oil['main_tank_oil_l']:,.0f} + {oil['radiator_oil_l']:,.0f} L",
                     "Conservator (DxL)", f"{oil['conservator_dia_mm']:.0f}x{oil['conservator_length_mm']:.0f} mm ({oil['conservator_volume_l']:.0f} L)",
                     "Purchase Oil / Tot Wt", f"{oil['total_oil_purchase_l']:,.0f} L | {wt_s['total_approx_filled_weight_kg']:,.0f} kg"],
                ],
                [31 * mm, 33 * mm, 31 * mm, 33 * mm, 31 * mm, 31 * mm],
                font_size=6.5,
                vpad=1.5,
            ))
            story.append(Spacer(1, 2.0 * mm))

            full_bom = thermal_tank["full_material_bom"]
            bom_items = full_bom.get("items", [])
            bom_title = "7. FULL ITEMIZED MATERIAL BOM (PHASE 1 ACTIVE PART + PHASE 2 TANK / OIL / COOLING)"
            bom_rows = [["Material / Component", "Qty", "Unit", "Unit Rate (INR)", "Est. Cost (INR)"]]
            for item in bom_items:
                qty_s = f"{item['qty']:,.1f}" if isinstance(item["qty"], float) else str(item["qty"])
                bom_rows.append([
                    item["item"], qty_s, item["unit"], f"{item['rate_inr']:,.2f}", _pdf_inr(item["cost_inr"])
                ])
            bom_rows.append(["Subtotal — Active Part (Core + Windings + Ins.)", "", "", "", _pdf_inr(full_bom["active_part_material_cost_inr"])])
            bom_rows.append(["Subtotal — Tank, Oil, Radiators & Sundries", "", "", "", _pdf_inr(full_bom["tank_oil_cooling_cost_inr"])])
            bom_rows.append(["TOTAL BOTTOM-UP MATERIAL BOM COST", "", "", "", _pdf_inr(full_bom["total_material_cost_inr"])])
            if full_bom.get("ml_predicted_total_cost_inr") is not None:
                delta_str = f"{_pdf_inr(full_bom['delta_vs_ml_inr'])} ({full_bom['delta_vs_ml_pct']:+.1f}%)"
                bom_rows.append(["ML Predicted Total Cost (Hybrid v4.4)", "", "", "", _pdf_inr(full_bom["ml_predicted_total_cost_inr"])])
                bom_rows.append(["Margin / Overheads / Variance (ML - BOM)", "", "", "", delta_str])
            sub_start = len(bom_items) + 1
            tot_idx = sub_start + 2
        elif manufacturing:
            active_bom = manufacturing["active_part_bom"]
            bom_items = active_bom.get("items", [])
            bom_title = "7. ACTIVE-PART BILL OF MATERIALS (PHASE 1)"
            bom_rows = [["Material / Component", "Qty", "Unit", "Unit Rate (INR)", "Est. Cost (INR)"]]
            for item in bom_items:
                bom_rows.append([
                    item["item"], f"{item['qty']:,.1f}", item["unit"], f"{item['rate_inr']:,.2f}", _pdf_inr(item["cost_inr"])
                ])
            bom_rows.append(["TOTAL ACTIVE-PART MATERIAL COST", f"{active_bom['total_active_weight_kg']:,.1f}", "kg", "", _pdf_inr(active_bom["total_active_material_cost_inr"])])
            sub_start = len(bom_items) + 1
            tot_idx = sub_start
        else:
            bom_rows = []
            sub_start = tot_idx = 0

        if bom_rows:
            story.append(_section_bar(bom_title, sec_style))
            bom_tbl = Table(bom_rows, colWidths=[80 * mm, 20 * mm, 16 * mm, 32 * mm, 42 * mm])
            bom_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), SLATE_BG),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 6.8),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("ALIGN", (2, 0), (2, -1), "CENTER"),
                ("ALIGN", (3, 0), (4, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, BORDER),
                ("ROWBACKGROUNDS", (0, 1), (-1, sub_start - 1), [colors.white, LIGHT_BG]),
                ("BACKGROUND", (0, sub_start), (-1, -1), SLATE_BG),
                ("FONTNAME", (0, tot_idx), (-1, tot_idx), "Helvetica-Bold"),
                ("BACKGROUND", (0, tot_idx), (-1, tot_idx), NAVY),
                ("TEXTCOLOR", (0, tot_idx), (-1, tot_idx), colors.white),
                ("LEFTPADDING", (0, 0), (-1, -1), 4.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4.5),
                ("TOPPADDING", (0, 0), (-1, -1), 1.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
            ]))
            story.append(bom_tbl)

        if p3_flags:
            story.append(Spacer(1, 1.8 * mm))
            flag_html = "<b>MANUFACTURING & THERMAL REVIEW FLAGS:</b><br/>" + "<br/>".join(
                f"&bull; {html.escape(f)}" for f in p3_flags
            )
            f_tbl = Table([[Paragraph(flag_html, warn_style)]], colWidths=[190 * mm])
            f_tbl.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, -1), WARN_BG),
                ("BOX", (0, 0), (-1, -1), 0.7, WARN_BORDER),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 2.4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
            ]))
            story.append(f_tbl)

        story.append(Spacer(1, 1.6 * mm))
        story.append(Paragraph(
            "Notes: Bottom-up BOM uses INR/kg billing for PS radiators and excludes factory labor, overheads, testing, "
            "freight, taxes, and commercial margin. Short-circuit withstand forces, impulse voltage stress distribution, "
            "3D lead routing, and tank pressure/vacuum FEA must be independently signed off prior to shop-floor release.",
            small_style,
        ))
        story.append(Spacer(1, 1.0 * mm))
        story.append(Paragraph(f"Page 3 / {total_pages}  |  {BRAND_TITLE} (Hybrid MLP+XGBoost v{model_ver})", small_style))
    append_shop_floor_kitting_page(
    story,
    spec,
    thermal_tank,
    work_order=str(req.get("Work_Order", "DRAFT")),
    customer=str(req.get("Customer", "Standard")),
    )
    doc.build(story)
    return buf.getvalue()
