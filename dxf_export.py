"""
dxf_export.py — AutoCAD DXF General Arrangement (GA) & CNC Tank Cutout Generator
for Optimus Prime - Transformer Design Predictor (v4.4).

Generates a multi-layer AutoCAD R2010 (.dxf) drawing in millimeters containing:
  1. Front Elevation (Rails, rollers, skids, tank, stiffeners, radiators, bushings, conservator)
  2. Side Elevation (Tank depth, roller bogies, radiator profile, marshalling box, conservator)
  3. Top Cover Plan / CNC Cutout Pattern (Cover flange, bolt pitch, HV/LV turret & manhole holes)
  4. Engineering Title Block & Linear Millimeter Dimensions
"""

from io import StringIO
import math
import ezdxf


def build_transformer_dxf(spec: dict) -> bytes:
    """Build an AutoCAD R2010 DXF byte stream from transformer design dimensions."""
    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = 4  # Millimeters

    # Setup standard layers with AutoCAD ACI colors
    layers = [
        ("OUTLINE", 7),       # White/Black main structural outlines
        ("RADIATORS", 3),     # Green cooling banks & fans
        ("BUSHINGS", 1),      # Red HV/LV bushings & turret cutouts
        ("CONSERVATOR", 4),   # Cyan conservator & Buchholz pipe
        ("CENTERLINES", 2),   # Yellow axes & hole centers
        ("DIMENSIONS", 5),    # Blue millimeter dimensions
        ("TITLEBLOCK", 7),    # Title block frame & text
    ]
    for name, color in layers:
        if name not in doc.layers:
            doc.layers.add(name=name, color=color)

    if "CENTER" not in doc.linetypes:
        doc.linetypes.add("CENTER", pattern=[1.5, 1.0, -0.25, 0.25, -0.25])

    msp = doc.modelspace()

    # Extract engineering parameters (mm)
    rating = float(spec.get("rating") or spec.get("Rating") or 1000)
    hv_v = float(spec.get("hvVolt") or spec.get("HV_Line_Voltage") or 11000)
    lv_v = float(spec.get("lvVolt") or spec.get("LV_Line_Voltage") or 433)
    bil = float(spec.get("bil") or spec.get("Standard_BIL") or 95)
    vg = str(spec.get("vectorGroup") or spec.get("Vector_Group") or "Dyn11")
    cooling = str(spec.get("cooling") or spec.get("Cooling_Type") or "ONAN").upper()
    conductor = str(spec.get("conductor") or spec.get("Conductor_Material") or "Cu")
    core_grade = str(spec.get("coreGrade") or spec.get("Core_Grade") or "M4")
    work_order = str(spec.get("workOrder") or spec.get("Work_Order") or "DRAFT")
    customer = str(spec.get("customer") or spec.get("Customer") or "Standard Customer")

    core_w = max(100.0, float(spec.get("coreWidth") or spec.get("Core_Width") or 220.0))
    lv_thk = max(2.0, float(spec.get("lvThickness") or spec.get("LV_Thickness") or 6.0))
    hv_dia = max(2.0, float(spec.get("hvDia") or spec.get("HV_Width_Dia") or 8.0))
    lv_hv_gap = max(12.0, float(spec.get("lvHvGap") or spec.get("LV_to_HV_Gap") or 40.0))

    # Match radial & tank geometry formulas to viewer3d.html
    core_to_mandrel = max(6.0, round(core_w * 0.03))
    mandrel_wall = 4.0 if core_w < 250 else 6.0
    lv_id = core_w + 2.0 * (core_to_mandrel + mandrel_wall)
    lv_radial = max(12.0, lv_thk * 2.0 + 4.0)
    lv_od = lv_id + 2.0 * lv_radial
    capped_gap = min(lv_hv_gap, core_w * 0.90)
    hv_id = lv_od + 2.0 * capped_gap
    hv_radial = max(18.0, min(core_w * 0.42, hv_dia * 4.5))
    hv_od = hv_id + 2.0 * hv_radial

    phase_gap = max(core_w * 0.18, capped_gap * 0.45)
    limb_pitch = hv_od + phase_gap

    winding_h = core_w * 2.35
    yoke_h = core_w
    win_h_in = spec.get("windowHeight")
    window_h = max(winding_h * 1.08, float(win_h_in)) if win_h_in else (winding_h + core_w * 0.45)
    total_core_h = yoke_h * 2.0 + window_h

    tank_w = round(limb_pitch * 2.0 + hv_od + core_w * 1.0)
    tank_d = round(hv_od + core_w * 1.0)
    tank_h = round(total_core_h + core_w * 0.66)
    plate_thk = 6 if rating < 500 else (8 if rating < 2500 else (10 if rating < 15000 else 12))

    rail_h = round(max(16.0, core_w * 0.055))
    wheel_d = round(max(84.0, core_w * 0.28))
    skid_h = round(max(36.0, core_w * 0.13))
    base_elev = rail_h + wheel_d * 0.8 + skid_h
    cover_t = round(plate_thk * 1.5)
    flange_over = round(plate_thk * 4.0)
    cover_w = tank_w + flange_over * 2
    cover_d = tank_d + flange_over * 2

    banks_per_side = 3 if rating >= 10000 else (2 if rating >= 1000 else 1)
    rad_h = round(tank_h * 0.74)
    rad_depth = round(max(core_w * 0.7, tank_d * 0.36))
    has_fans = "F" in cooling

    hv_kv = max(3.3, hv_v / 1000.0)
    lv_kv = max(0.24, lv_v / 1000.0)
    hv_bush_h = round(max(core_w * 1.15, min(tank_h * 1.35, (0.35 + math.sqrt(hv_kv) * 0.14) * (core_w / 0.38))))
    lv_bush_h = round(max(core_w * 0.55, min(hv_bush_h * 0.48, (0.2 + math.sqrt(lv_kv) * 0.12) * (core_w / 0.38))))
    hv_turret_d = round(max(68.0, core_w * 0.35))
    lv_turret_d = round(max(52.0, core_w * 0.25))

    def draw_rect(x0, y0, w, h, layer="OUTLINE"):
        pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})

    def add_dim_h(x1, x2, y_line, text_override=None):
        dim = msp.add_linear_dim(
            base=((x1 + x2) * 0.5, y_line),
            p1=(x1, y_line),
            p2=(x2, y_line),
            angle=0,
            text=text_override or "<>",
            override={"dimtxt": max(28.0, tank_w * 0.018), "dimasz": max(20.0, tank_w * 0.012)},
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    def add_dim_v(x_line, y1, y2, text_override=None):
        dim = msp.add_linear_dim(
            base=(x_line, (y1 + y2) * 0.5),
            p1=(x_line, y1),
            p2=(x_line, y2),
            angle=90,
            text=text_override or "<>",
            override={"dimtxt": max(28.0, tank_w * 0.018), "dimasz": max(20.0, tank_w * 0.012)},
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    # =========================================================================
    # VIEW 1: FRONT ELEVATION (Origin X = 0, Ground Y = 0)
    # =========================================================================
    draw_rect(-tank_w * 0.58, 0, tank_w * 1.16, rail_h, "OUTLINE")
    for wx in (-tank_w * 0.34, tank_w * 0.34):
        msp.add_circle((wx, rail_h + wheel_d * 0.5), wheel_d * 0.5, dxfattribs={"layer": "OUTLINE"})
    draw_rect(-tank_w * 0.52, base_elev - skid_h, tank_w * 1.04, skid_h, "OUTLINE")

    # Main tank wall & bolted top cover
    draw_rect(-tank_w * 0.5, base_elev, tank_w, tank_h, "OUTLINE")
    draw_rect(-cover_w * 0.5, base_elev + tank_h, cover_w, cover_t, "OUTLINE")

    # Vertical stiffener ribs
    rib_w = max(18.0, core_w * 0.055)
    for r in range(5):
        rx = ((r / 4.0) - 0.5) * (tank_w * 0.82) - rib_w * 0.5
        draw_rect(rx, base_elev + tank_h * 0.07, rib_w, tank_h * 0.86, "OUTLINE")

    # Left & Right Radiator Banks + Cooling Fans
    rad_y0 = base_elev + (tank_h - rad_h) * 0.5
    for side in (-1, 1):
        rx0 = side * (tank_w * 0.5 + rad_depth * 0.25) if side == 1 else -(tank_w * 0.5 + rad_depth * 1.25)
        draw_rect(rx0, rad_y0, rad_depth, rad_h, "RADIATORS")
        # Header pipes
        for hy in (rad_y0 + rad_h * 0.12, rad_y0 + rad_h * 0.88):
            px0 = tank_w * 0.5 if side == 1 else -(tank_w * 0.5 + rad_depth * 0.25)
            draw_rect(px0, hy - 25.0, rad_depth * 0.25, 50.0, "RADIATORS")
        if has_fans:
            fan_x = (tank_w * 0.5 + rad_depth * 1.28) if side == 1 else -(tank_w * 0.5 + rad_depth * 1.28)
            msp.add_circle((fan_x, rad_y0 + rad_h * 0.48), min(rad_h * 0.24, 280.0), dxfattribs={"layer": "RADIATORS"})

    # 3 HV Bushings + 3 LV Bushings on Cover
    cover_top_y = base_elev + tank_h + cover_t
    limb_xs = [-limb_pitch, 0.0, limb_pitch]
    for lx in limb_xs:
        bx = lx * 0.9
        draw_rect(bx - hv_turret_d * 0.5, cover_top_y, hv_turret_d, hv_bush_h * 0.16, "BUSHINGS")
        draw_rect(bx - hv_turret_d * 0.34, cover_top_y + hv_bush_h * 0.16, hv_turret_d * 0.68, hv_bush_h * 0.84, "BUSHINGS")
        msp.add_line(
            (bx, cover_top_y - 40.0),
            (bx, cover_top_y + hv_bush_h + 60.0),
            dxfattribs={"layer": "CENTERLINES", "linetype": "CENTER"},
        )

    # Elevated Oil Conservator Tank
    cons_r = round(max(110.0, tank_h * 0.14))
    cons_x = -tank_w * 0.44
    cons_y = cover_top_y + tank_h * 0.36
    msp.add_circle((cons_x, cons_y), cons_r, dxfattribs={"layer": "CONSERVATOR"})
    draw_rect(cons_x - 20.0, cover_top_y, 40.0, cons_y - cover_top_y - cons_r, "CONSERVATOR")

    # Front Elevation Dimensions
    add_dim_h(-tank_w * 0.5, tank_w * 0.5, -220.0, f"TANK LENGTH = {tank_w} mm")
    total_span_x = tank_w * 0.5 + rad_depth * 1.25
    add_dim_h(-total_span_x, total_span_x, -420.0, f"OVERALL WIDTH = {round(total_span_x * 2)} mm")
    add_dim_v(total_span_x + 240.0, 0.0, cover_top_y, f"COVER HEIGHT = {round(cover_top_y)} mm")
    add_dim_v(total_span_x + 460.0, 0.0, cover_top_y + hv_bush_h, f"OVERALL HEIGHT = {round(cover_top_y + hv_bush_h)} mm")

    msp.add_text(
        "FRONT ELEVATION (GA)",
        dxfattribs={"layer": "TITLEBLOCK", "height": max(42.0, tank_w * 0.025)},
    ).set_placement((-tank_w * 0.35, -620.0))

    # =========================================================================
    # VIEW 2: SIDE ELEVATION (Shifted Right)
    # =========================================================================
    side_cx = total_span_x + tank_d * 0.85 + 900.0
    for sz in (-tank_d * 0.36, tank_d * 0.36):
        draw_rect(side_cx + sz - 45.0, 0.0, 90.0, rail_h, "OUTLINE")
        draw_rect(side_cx + sz - 65.0, base_elev - skid_h, 130.0, skid_h, "OUTLINE")

    draw_rect(side_cx - tank_d * 0.5, base_elev, tank_d, tank_h, "OUTLINE")
    draw_rect(side_cx - cover_d * 0.5, base_elev + tank_h, cover_d, cover_t, "OUTLINE")

    # Radiator bank depth profile & marshalling box
    draw_rect(side_cx - tank_d * 0.38, rad_y0, tank_d * 0.76, rad_h, "RADIATORS")
    box_d = max(120.0, core_w * 0.28)
    draw_rect(side_cx + tank_d * 0.12, base_elev + tank_h * 0.22, box_d, tank_h * 0.32, "OUTLINE")

    # Conservator cylinder side profile
    cons_l = round(max(tank_d * 0.82, core_w * 2.1))
    draw_rect(side_cx - cons_l * 0.5 - tank_d * 0.14, cons_y - cons_r, cons_l, cons_r * 2.0, "CONSERVATOR")

    add_dim_h(side_cx - tank_d * 0.5, side_cx + tank_d * 0.5, -220.0, f"TANK DEPTH = {tank_d} mm")
    msp.add_text(
        "SIDE ELEVATION",
        dxfattribs={"layer": "TITLEBLOCK", "height": max(42.0, tank_w * 0.025)},
    ).set_placement((side_cx - tank_d * 0.35, -620.0))

    # =========================================================================
    # VIEW 3: TOP COVER PLATE CNC CUTOUT & BOLT PLAN (Below Front Elevation)
    # =========================================================================
    plan_cy = -(cover_d * 0.5 + 1150.0)
    draw_rect(-cover_w * 0.5, plan_cy - cover_d * 0.5, cover_w, cover_d, "OUTLINE")
    draw_rect(-tank_w * 0.5, plan_cy - tank_d * 0.5, tank_w, tank_d, "CENTERLINES")

    # Perimeter flange bolt holes
    bolt_r = max(7.0, plate_thk * 0.9)
    bx_edge = cover_w * 0.5 - flange_over * 0.45
    bz_edge = cover_d * 0.5 - flange_over * 0.45
    n_cols_x = max(8, round(cover_w / max(120.0, core_w * 0.38)))
    n_cols_z = max(5, round(cover_d / max(120.0, core_w * 0.38)))
    for i in range(n_cols_x):
        bx = -bx_edge + (i / (n_cols_x - 1)) * (bx_edge * 2.0)
        msp.add_circle((bx, plan_cy - bz_edge), bolt_r, dxfattribs={"layer": "OUTLINE"})
        msp.add_circle((bx, plan_cy + bz_edge), bolt_r, dxfattribs={"layer": "OUTLINE"})
    for j in range(1, n_cols_z - 1):
        bz = -bz_edge + (j / (n_cols_z - 1)) * (bz_edge * 2.0)
        msp.add_circle((-bx_edge, plan_cy + bz), bolt_r, dxfattribs={"layer": "OUTLINE"})
        msp.add_circle((bx_edge, plan_cy + bz), bolt_r, dxfattribs={"layer": "OUTLINE"})

    # 3 HV Turret Cutouts + 3 LV Turret Cutouts + Inspection Manhole Cutout
    hv_plan_y = plan_cy + tank_d * 0.22
    lv_plan_y = plan_cy - tank_d * 0.24
    for lx in limb_xs:
        msp.add_circle((lx * 0.9, hv_plan_y), hv_turret_d * 0.5, dxfattribs={"layer": "BUSHINGS"})
        msp.add_circle((lx * 0.72, lv_plan_y), lv_turret_d * 0.5, dxfattribs={"layer": "BUSHINGS"})

    man_r = max(80.0, core_w * 0.24)
    msp.add_circle((tank_w * 0.28, plan_cy - tank_d * 0.18), man_r, dxfattribs={"layer": "OUTLINE"})

    add_dim_h(-cover_w * 0.5, cover_w * 0.5, plan_cy - cover_d * 0.5 - 200.0, f"COVER LENGTH = {cover_w} mm")
    add_dim_v(cover_w * 0.5 + 220.0, plan_cy - cover_d * 0.5, plan_cy + cover_d * 0.5, f"COVER WIDTH = {cover_d} mm")

    msp.add_text(
        "TOP COVER PLATE — CNC CUTOUT & BOLT PATTERN",
        dxfattribs={"layer": "TITLEBLOCK", "height": max(42.0, tank_w * 0.025)},
    ).set_placement((-cover_w * 0.45, plan_cy - cover_d * 0.5 - 420.0))

    # =========================================================================
    # ENGINEERING TITLE BLOCK (Bottom Right of Sheet)
    # =========================================================================
    tb_x = side_cx - tank_d * 0.5
    tb_y = plan_cy - cover_d * 0.5
    tb_w = max(1450.0, tank_d * 1.1)
    tb_h = 680.0
    draw_rect(tb_x, tb_y, tb_w, tb_h, "TITLEBLOCK")

    txt_h = 34.0
    title_lines = [
        f"OPTIMUS PRIME - TRANSFORMER DESIGN PREDICTOR (v4.4)",
        f"CUSTOMER: {customer}   |   WORK ORDER: {work_order}",
        f"RATING: {rating:g} kVA   |   VOLTS: {hv_v/1000:g}/{lv_v/1000:g} kV   |   VECTOR: {vg}",
        f"COOLING: {cooling} ({banks_per_side}x2 Banks)   |   BIL: {bil:g} kV   |   COND/CORE: {conductor}/{core_grade}",
        f"TANK INNER (L x W x H): {tank_w} x {tank_d} x {tank_h} mm   |   PLATE THK: {plate_thk} mm",
        f"CORE WIDTH: {core_w:.1f} mm   |   LV-HV GAP: {lv_hv_gap:.1f} mm   |   GENERATED GA DXF",
    ]
    for idx, line in enumerate(title_lines):
        row_y = tb_y + tb_h - (idx + 1) * (tb_h / (len(title_lines) + 0.6))
        msp.add_line((tb_x, row_y - 18.0), (tb_x + tb_w, row_y - 18.0), dxfattribs={"layer": "TITLEBLOCK"})
        msp.add_text(
            line,
            dxfattribs={"layer": "TITLEBLOCK", "height": txt_h if idx > 0 else txt_h * 1.12},
        ).set_placement((tb_x + 30.0, row_y))

    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")