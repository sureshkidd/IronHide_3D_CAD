"""
dxf_export.py — AutoCAD DXF General Arrangement (GA) & CNC Tank Cutout Generator
for Optimus Prime - Transformer Design Predictor (v4.4).
"""

from io import StringIO
import math

try:
    import ezdxf
    _HAS_EZDXF = True
except ImportError:
    ezdxf = None
    _HAS_EZDXF = False


def _compute_ga_dims(spec: dict) -> dict:
    rating = float(spec.get("rating") or spec.get("Rating") or 1000)
    hv_v = float(spec.get("hv_volt") or spec.get("hvVolt") or spec.get("HV_Line_Voltage") or 11000)
    lv_v = float(spec.get("lv_volt") or spec.get("lvVolt") or spec.get("LV_Line_Voltage") or 433)
    bil = float(spec.get("bil") or spec.get("Standard_BIL") or 95)
    vg = str(spec.get("vector_group") or spec.get("vectorGroup") or spec.get("Vector_Group") or "Dyn11")
    cooling = str(spec.get("cooling") or spec.get("Cooling_Type") or "ONAN").upper()
    conductor = str(spec.get("conductor") or spec.get("Conductor_Material") or "Cu")
    core_grade = str(spec.get("core_grade") or spec.get("coreGrade") or spec.get("Core_Grade") or "M4")
    work_order = str(spec.get("work_order") or spec.get("workOrder") or spec.get("Work_Order") or "DRAFT")
    customer = str(spec.get("customer") or spec.get("Customer") or "Standard Customer")

    core_w = max(100.0, float(spec.get("core_width") or spec.get("coreWidth") or spec.get("Core_Width") or 220.0))
    lv_thk = max(2.0, float(spec.get("lv_thickness") or spec.get("lvThickness") or spec.get("LV_Thickness") or 6.0))
    hv_dia = max(2.0, float(spec.get("hv_dia") or spec.get("hvDia") or spec.get("HV_Width_Dia") or 8.0))
    lv_hv_gap = max(12.0, float(spec.get("lv_hv_gap") or spec.get("lvHvGap") or spec.get("LV_to_HV_Gap") or 40.0))

    core_to_mandrel = max(6.0, round(core_w * 0.03))
    mandrel_wall = 4.0 if core_w < 250 else 6.0
    lv_id = core_w + 2.0 * (core_to_mandrel + mandrel_wall)
    lv_radial = max(12.0, lv_thk * 2.0 + 4.0)
    lv_od = lv_id + 2.0 * lv_radial
    capped_gap = min(lv_hv_gap, core_w * 0.90)
    hv_id = lv_od + 2.0 * capped_gap
    hv_radial = max(18.0, min(core_w * 0.42, hv_dia * 4.5))
    hv_od = hv_id + 2.0 * hv_radial

    phase_gap = max(core_w * 0.22, capped_gap * 0.48)
    limb_pitch = hv_od + phase_gap

    winding_h = core_w * 2.35
    yoke_h = core_w
    win_h_in = spec.get("window_height") or spec.get("windowHeight")
    window_h = max(winding_h * 1.08, float(win_h_in)) if win_h_in else (winding_h + core_w * 0.45)
    total_core_h = yoke_h * 2.0 + window_h

    has_neutral = vg.upper().startswith("YN") or ("n" in vg[1:])
    neutral_bonus = core_w * 0.42 if has_neutral else 0.0
    tank_w = round(limb_pitch * 2.0 + hv_od + core_w * 1.05 + neutral_bonus)
    tank_d = round(max(hv_od + core_w * 1.05, core_w * 2.1))
    tank_h = round(total_core_h + core_w * 0.68)
    plate_thk = 6 if rating < 500 else (8 if rating < 2500 else (10 if rating < 15000 else 12))

    rail_h = round(max(16.0, core_w * 0.055))
    wheel_d = round(max(84.0, core_w * 0.28))
    skid_h = round(max(36.0, core_w * 0.13))
    base_elev = rail_h + wheel_d * 0.8 + skid_h
    cover_t = round(plate_thk * 1.5)
    flange_over = round(plate_thk * 4.0)
    cover_w = tank_w + flange_over * 2
    cover_d = tank_d + flange_over * 2

    rad_h = round(tank_h * 0.74)
    rad_depth = round(max(core_w * 0.7, tank_d * 0.36))
    has_fans = "F" in cooling

    hv_kv = max(3.3, hv_v / 1000.0)
    hv_bush_h = round(max(core_w * 1.15, min(tank_h * 1.35, (0.35 + math.sqrt(hv_kv) * 0.14) * (core_w / 0.38))))
    hv_turret_d = round(max(68.0, core_w * 0.35))
    lv_turret_d = round(max(52.0, core_w * 0.25))

    return {
        "rating": rating,
        "hv_v": hv_v,
        "lv_v": lv_v,
        "bil": bil,
        "vg": vg,
        "cooling": cooling,
        "conductor": conductor,
        "core_grade": core_grade,
        "work_order": work_order,
        "customer": customer,
        "core_w": core_w,
        "limb_pitch": limb_pitch,
        "tank_w": tank_w,
        "tank_d": tank_d,
        "tank_h": tank_h,
        "plate_thk": plate_thk,
        "rail_h": rail_h,
        "wheel_d": wheel_d,
        "skid_h": skid_h,
        "base_elev": base_elev,
        "cover_t": cover_t,
        "cover_w": cover_w,
        "cover_d": cover_d,
        "rad_h": rad_h,
        "rad_depth": rad_depth,
        "has_fans": has_fans,
        "hv_bush_h": hv_bush_h,
        "hv_turret_d": hv_turret_d,
        "lv_turret_d": lv_turret_d,
    }
def _build_pure_python_r12_dxf(d: dict) -> bytes:
    entities = []

    def add_rect(x0, y0, w, h, layer="OUTLINE"):
        pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)]
        for i in range(4):
            entities.append(
                f"0\nLINE\n8\n{layer}\n10\n{pts[i][0]:.1f}\n20\n{pts[i][1]:.1f}\n30\n0.0\n"
                f"11\n{pts[i+1][0]:.1f}\n21\n{pts[i+1][1]:.1f}\n31\n0.0"
            )

    def add_circle(cx, cy, r, layer="OUTLINE"):
        entities.append(f"0\nCIRCLE\n8\n{layer}\n10\n{cx:.1f}\n20\n{cy:.1f}\n30\n0.0\n40\n{r:.1f}")

    tw, td, th = d["tank_w"], d["tank_d"], d["tank_h"]
    cw, cd, ct = d["cover_w"], d["cover_d"], d["cover_t"]
    be = d["base_elev"]

    add_rect(-tw * 0.5, be, tw, th, "OUTLINE")
    add_rect(-cw * 0.5, be + th, cw, ct, "OUTLINE")
    side_cx = tw + td * 0.8 + 800.0
    add_rect(side_cx - td * 0.5, be, td, th, "OUTLINE")
    plan_cy = -(cd * 0.5 + 800.0)
    add_rect(-cw * 0.5, plan_cy - cd * 0.5, cw, cd, "OUTLINE")
    for lx in (-d["limb_pitch"], 0.0, d["limb_pitch"]):
        add_circle(lx * 0.9, plan_cy + td * 0.22, d["hv_turret_d"] * 0.5, "BUSHINGS")
        add_circle(lx * 0.72, plan_cy - td * 0.24, d["lv_turret_d"] * 0.5, "BUSHINGS")

    body = "\n".join(entities)
    return f"0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n{body}\n0\nENDSEC\n0\nEOF\n".encode("utf-8")


def build_transformer_dxf(spec: dict) -> bytes:
    """Build an AutoCAD DXF byte stream from transformer design dimensions."""
    d = _compute_ga_dims(spec)
    if not _HAS_EZDXF:
        return _build_pure_python_r12_dxf(d)

    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = 4

    for name, color in [
        ("OUTLINE", 7), ("RADIATORS", 3), ("BUSHINGS", 1),
        ("CONSERVATOR", 4), ("CENTERLINES", 2), ("DIMENSIONS", 5), ("TITLEBLOCK", 7),
    ]:
        if name not in doc.layers:
            doc.layers.add(name=name, color=color)

    if "CENTER" not in doc.linetypes:
        doc.linetypes.add("CENTER", pattern=[1.5, 1.0, -0.25, 0.25, -0.25])

    msp = doc.modelspace()
    tw, td, th = d["tank_w"], d["tank_d"], d["tank_h"]
    cw, cd, ct = d["cover_w"], d["cover_d"], d["cover_t"]
    be, rail_h, wheel_d, skid_h = d["base_elev"], d["rail_h"], d["wheel_d"], d["skid_h"]
    rad_h, rad_depth, core_w = d["rad_h"], d["rad_depth"], d["core_w"]
    hv_bush_h, hv_turret_d, lv_turret_d = d["hv_bush_h"], d["hv_turret_d"], d["lv_turret_d"]

    def draw_rect(x0, y0, w, h, layer="OUTLINE"):
        msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], close=True, dxfattribs={"layer": layer})

    def add_dim_h(x1, x2, y_line, label):
        dim = msp.add_linear_dim(
            base=((x1 + x2) * 0.5, y_line), p1=(x1, y_line), p2=(x2, y_line), angle=0, text=label,
            override={"dimtxt": max(28.0, tw * 0.018), "dimasz": max(20.0, tw * 0.012)},
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    def add_dim_v(x_line, y1, y2, label):
        dim = msp.add_linear_dim(
            base=(x_line, (y1 + y2) * 0.5), p1=(x_line, y1), p2=(x_line, y2), angle=90, text=label,
            override={"dimtxt": max(28.0, tw * 0.018), "dimasz": max(20.0, tw * 0.012)},
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    # View 1: Front Elevation
    draw_rect(-tw * 0.58, 0, tw * 1.16, rail_h, "OUTLINE")
    for wx in (-tw * 0.34, tw * 0.34):
        msp.add_circle((wx, rail_h + wheel_d * 0.5), wheel_d * 0.5, dxfattribs={"layer": "OUTLINE"})
    draw_rect(-tw * 0.52, be - skid_h, tw * 1.04, skid_h, "OUTLINE")
    draw_rect(-tw * 0.5, be, tw, th, "OUTLINE")
    draw_rect(-cw * 0.5, be + th, cw, ct, "OUTLINE")

    rib_w = max(18.0, core_w * 0.055)
    for r in range(5):
        rx = ((r / 4.0) - 0.5) * (tw * 0.82) - rib_w * 0.5
        draw_rect(rx, be + th * 0.07, rib_w, th * 0.86, "OUTLINE")

    rad_y0 = be + (th - rad_h) * 0.5
    for side in (-1, 1):
        rx0 = (tw * 0.5 + rad_depth * 0.25) if side == 1 else -(tw * 0.5 + rad_depth * 1.25)
        draw_rect(rx0, rad_y0, rad_depth, rad_h, "RADIATORS")
        if d["has_fans"]:
            fan_x = (tw * 0.5 + rad_depth * 1.28) if side == 1 else -(tw * 0.5 + rad_depth * 1.28)
            msp.add_circle((fan_x, rad_y0 + rad_h * 0.48), min(rad_h * 0.24, 280.0), dxfattribs={"layer": "RADIATORS"})

    cover_top_y = be + th + ct
    limb_xs = [-d["limb_pitch"], 0.0, d["limb_pitch"]]
    for lx in limb_xs:
        bx = lx * 0.9
        draw_rect(bx - hv_turret_d * 0.5, cover_top_y, hv_turret_d, hv_bush_h * 0.16, "BUSHINGS")
        draw_rect(bx - hv_turret_d * 0.34, cover_top_y + hv_bush_h * 0.16, hv_turret_d * 0.68, hv_bush_h * 0.84, "BUSHINGS")

    cons_r = round(max(110.0, th * 0.13))
    cons_x = -(cw * 0.5 + cons_r * 1.15)
    cons_y = cover_top_y + th * 0.42
    msp.add_circle((cons_x, cons_y), cons_r, dxfattribs={"layer": "CONSERVATOR"})

    total_span_x = tw * 0.5 + rad_depth * 1.25
    add_dim_h(-tw * 0.5, tw * 0.5, -220.0, f"TANK LENGTH = {tw} mm")
    add_dim_h(-total_span_x, total_span_x, -420.0, f"OVERALL WIDTH = {round(total_span_x * 2)} mm")
    add_dim_v(total_span_x + 240.0, 0.0, cover_top_y, f"COVER HEIGHT = {round(cover_top_y)} mm")
    add_dim_v(total_span_x + 460.0, 0.0, cover_top_y + hv_bush_h, f"OVERALL HEIGHT = {round(cover_top_y + hv_bush_h)} mm")

    # View 2: Side Elevation
    side_cx = total_span_x + td * 0.85 + 900.0
    draw_rect(side_cx - td * 0.5, be, td, th, "OUTLINE")
    draw_rect(side_cx - cd * 0.5, be + th, cd, ct, "OUTLINE")
    draw_rect(side_cx - td * 0.38, rad_y0, td * 0.52, rad_h, "RADIATORS")
    add_dim_h(side_cx - td * 0.5, side_cx + td * 0.5, -220.0, f"TANK DEPTH = {td} mm")

    # View 3: Top Cover CNC Cutout Plan
    plan_cy = -(cd * 0.5 + 1150.0)
    draw_rect(-cw * 0.5, plan_cy - cd * 0.5, cw, cd, "OUTLINE")
    draw_rect(-tw * 0.5, plan_cy - td * 0.5, tw, td, "CENTERLINES")
    for lx in limb_xs:
        msp.add_circle((lx * 0.9, plan_cy + td * 0.22), hv_turret_d * 0.5, dxfattribs={"layer": "BUSHINGS"})
        msp.add_circle((lx * 0.72, plan_cy - td * 0.24), lv_turret_d * 0.5, dxfattribs={"layer": "BUSHINGS"})
    add_dim_h(-cw * 0.5, cw * 0.5, plan_cy - cd * 0.5 - 200.0, f"COVER LENGTH = {cw} mm")
    add_dim_v(cw * 0.5 + 220.0, plan_cy - cd * 0.5, plan_cy + cd * 0.5, f"COVER WIDTH = {cd} mm")

    # Title Block
    tb_x, tb_y = side_cx - td * 0.5, plan_cy - cd * 0.5
    tb_w, tb_h = max(1450.0, td * 1.1), 620.0
    draw_rect(tb_x, tb_y, tb_w, tb_h, "TITLEBLOCK")
    rows = [
        "OPTIMUS PRIME - TRANSFORMER DESIGN PREDICTOR (v4.4)",
        f"CUSTOMER: {d['customer']}   |   WORK ORDER: {d['work_order']}",
        f"RATING: {d['rating']:g} kVA   |   VOLTS: {d['hv_v']/1000:g}/{d['lv_v']/1000:g} kV   |   VECTOR: {d['vg']}",
        f"COOLING: {d['cooling']}   |   BIL: {d['bil']:g} kV   |   COND/CORE: {d['conductor']}/{d['core_grade']}",
        f"TANK INNER (L x W x H): {tw} x {td} x {th} mm   |   PLATE THK: {d['plate_thk']} mm",
    ]
    for idx, line in enumerate(rows):
        ry = tb_y + tb_h - (idx + 1) * (tb_h / (len(rows) + 0.6))
        msp.add_text(line, dxfattribs={"layer": "TITLEBLOCK", "height": 34.0}).set_placement((tb_x + 30.0, ry))

    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")