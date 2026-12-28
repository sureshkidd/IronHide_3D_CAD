"""
Drop-in Page 4 generator for pdf_report.py:
Renders the bay-wise Shop-Floor Manufacturing BOM & Stores Kitting Sheet
from thermal_tank["shop_floor_kitting"] using ReportLab.

Usage in pdf_report.py:
    from pdf_page4_kitting import append_shop_floor_kitting_page
    ...
    # Right before doc.build(story):
    append_shop_floor_kitting_page(story, spec, thermal_tank, work_order=req.get("Work_Order", "DRAFT"), customer=req.get("Customer", "Standard"))
"""
from typing import Any
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, Spacer, Table, TableStyle

NAVY = colors.HexColor("#0f3460")
LIGHT_BG = colors.HexColor("#f0f4f9")
WARN_BG = colors.HexColor("#fffbeb")
WARN_BORDER = colors.HexColor("#f59e0b")
WARN_TEXT = colors.HexColor("#92400e")
GRID_CLR = colors.HexColor("#cbd5e1")
TEXT_DARK = colors.HexColor("#1e293b")


def append_shop_floor_kitting_page(
    story: list,
    spec: dict[str, Any],
    thermal_tank: dict[str, Any] | None,
    work_order: str = "DRAFT",
    customer: str = "Standard",
    usable_width_pt: float | None = None,
) -> None:
    """Appends Page 4 (Shop-Floor Kitting & Material Issue Sheet) to an existing ReportLab story."""
    if not thermal_tank:
        return
    kit = thermal_tank.get("shop_floor_kitting")
    if not kit or not kit.get("bays"):
        return

    w_pt = usable_width_pt if usable_width_pt else (A4[0] - 24 * mm)
    base = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "KitTitle", parent=base["Heading2"], fontName="Helvetica-Bold",
        fontSize=10.5, leading=13, textColor=colors.white, spaceAfter=0,
    )
    sub_style = ParagraphStyle(
        "KitSub", parent=base["Normal"], fontName="Helvetica",
        fontSize=7.5, leading=10, textColor=colors.HexColor("#e2e8f0"),
    )
    banner_style = ParagraphStyle(
        "KitWarn", parent=base["Normal"], fontName="Helvetica-Bold",
        fontSize=7.2, leading=9.5, textColor=WARN_TEXT, alignment=1,
    )
    sec_style = ParagraphStyle(
        "KitSec", parent=base["Normal"], fontName="Helvetica-Bold",
        fontSize=7.8, leading=10, textColor=colors.white,
    )
    cell_style = ParagraphStyle(
        "KitCell", parent=base["Normal"], fontName="Helvetica",
        fontSize=6.8, leading=8.5, textColor=TEXT_DARK,
    )
    cell_bold = ParagraphStyle(
        "KitCellBold", parent=cell_style, fontName="Helvetica-Bold",
    )
    cell_ctr = ParagraphStyle(
        "KitCellCtr", parent=cell_style, alignment=1,
    )
    cell_num = ParagraphStyle(
        "KitCellNum", parent=cell_bold, alignment=2,
    )

    story.append(PageBreak())

    # Header Strip
    s = kit.get("summary", {})
    rating = int(round(float(spec.get("Rating", s.get("rating_kva", 0)))))
    hv_kv = float(spec.get("HV_Line_Voltage", 0)) / 1000.0
    lv_kv = float(spec.get("LV_Line_Voltage", 0)) / 1000.0
    vg = s.get("vector_group", spec.get("Vector_Group", ""))
    cool = s.get("cooling_type", spec.get("Cooling_Type", ""))

    hdr_tbl = Table(
        [[
            Paragraph("PAGE 4 · SHOP-FLOOR MANUFACTURING BOM & STORES KITTING SHEET", title_style),
            Paragraph(f"W/O: {work_order}  |  Customer: {customer}", sub_style),
        ], [
            Paragraph(
                f"{rating:,} kVA · {hv_kv:g}/{lv_kv:g} kV · {vg} · {cool} · "
                f"{s.get('total_bays', 5)} Bays / {s.get('total_line_items', 0)} Kitting Items",
                sub_style,
            ),
            Paragraph(f"Tap Changer: {'OLTC' if s.get('has_oltc') else 'OCTS'}", sub_style),
        ]],
        colWidths=[w_pt * 0.68, w_pt * 0.32],
    )
    hdr_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), NAVY),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(hdr_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Preliminary Approval Watermark Banner
    warn_tbl = Table(
        [[Paragraph(f"⚠ {kit.get('approval_banner', 'PRELIMINARY — FOR ENGINEERING VERIFICATION BEFORE SHOP RELEASE')}", banner_style)]],
        colWidths=[w_pt],
    )
    warn_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), WARN_BG),
        ("BOX", (0, 0), (-1, -1), 0.8, WARN_BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    story.append(warn_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Bay-by-Bay Tables
    col_w = [
        w_pt * 0.08,  # Code
        w_pt * 0.24,  # Item
        w_pt * 0.38,  # Specification
        w_pt * 0.09,  # Qty
        w_pt * 0.06,  # Unit
        w_pt * 0.09,  # Basis
        w_pt * 0.06,  # Issued
    ]

    for bay in kit.get("bays", []):
        sec_tbl = Table(
            [[Paragraph(f"{bay['bay_name']} ({len(bay.get('items', []))} items)", sec_style)]],
            colWidths=[w_pt],
        )
        sec_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), NAVY),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 2.5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
        ]))
        story.append(sec_tbl)

        rows = [[
            Paragraph("<b>Code</b>", cell_ctr),
            Paragraph("<b>Material / Component</b>", cell_bold),
            Paragraph("<b>Specification / Size / Drilling</b>", cell_bold),
            Paragraph("<b>Qty</b>", cell_num),
            Paragraph("<b>Unit</b>", cell_ctr),
            Paragraph("<b>Basis</b>", cell_ctr),
            Paragraph("<b>Check</b>", cell_ctr),
        ]]
        for it in bay.get("items", []):
            qty_val = it.get("qty", "")
            qty_txt = f"{qty_val:,.1f}".rstrip("0").rstrip(".") if isinstance(qty_val, (int, float)) else str(qty_val)
            basis_short = "Calc" if str(it.get("source", "")).lower().startswith("calc") else "Std Def"
            rows.append([
                Paragraph(str(it.get("code", "")), cell_ctr),
                Paragraph(f"<b>{it.get('item', '')}</b>", cell_style),
                Paragraph(str(it.get("spec", "")), cell_style),
                Paragraph(qty_txt, cell_num),
                Paragraph(str(it.get("unit", "")), cell_ctr),
                Paragraph(basis_short, cell_ctr),
                Paragraph("☐", cell_ctr),
            ])

        tbl = Table(rows, colWidths=col_w, repeatRows=1)
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), LIGHT_BG),
            ("GRID", (0, 0), (-1, -1), 0.35, GRID_CLR),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3),
            ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ("TOPPADDING", (0, 0), (-1, -1), 2),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
        ]))
        story.append(tbl)
        story.append(Spacer(1, 2.2 * mm))

    # Sign-off Footer Strip
    sign_tbl = Table(
        [[
            Paragraph("<b>Design Engg Verified:</b> ___________________", cell_style),
            Paragraph("<b>Stores Kitted By:</b> ___________________", cell_style),
            Paragraph("<b>Shop QA Sign-off:</b> ___________________", cell_style),
        ]],
        colWidths=[w_pt / 3.0] * 3,
    )
    sign_tbl.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.5, GRID_CLR),
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
    ]))
    story.append(sign_tbl)
