"""
dxf_export.py — Phase 3 AutoCAD DXF General Arrangement (GA), CNC Tank Cover Cutout
& Plate Cut-List Generator for Optimus Prime - Transformer Design Predictor (v4.4).

Consumes optional Phase 1 (`manufacturing`) and Phase 2 (`thermal_tank`) dicts when
provided, and falls back gracefully to legacy spec-only empirical sizing otherwise.
"""

from io import StringIO
import math
from typing import Any, Optional

try:
    import ezdxf
    _HAS_EZDXF = True
except ImportError:
    ezdxf = None
    _HAS_EZDXF = False


def _rect_bolt_positions(
    half_x: float,
    half_y: float,
    target_pitch: float,
) -> list[tuple[float, float]]:
    """Generates perimeter bolt-hole centers evenly spaced around a rectangle."""
    span_x = 2.0 * half_x
    span_y = 2.0 * half_y
    nx = max(2, int(round(span_x / max(target_pitch, 40.0))) + 1)
    ny = max(2, int(round(span_y / max(target_pitch, 40.0))) + 1)

    pts: list[tuple[float, float]] = []
    dx = span_x / (nx - 1)
    dy = span_y / (ny - 1)

    for i in range(nx):
        x = -half_x + i * dx
        pts.append((x, half_y))
        pts.append((x, -half_y))
    for j in range(1, ny - 1):
        y = -half_y + j * dy
        pts.append((-half_x, y))
        pts.append((half_x, y))
    return pts


def _bolt_circle_positions(
    cx: float,
    cy: float,
    pcd: float,
    n_holes: int,
) -> list[tuple[float, float]]:
    r = pcd * 0.5
    return [
        (cx + r * math.cos(2.0 * math.pi * k / n_holes), cy + r * math.sin(2.0 * math.pi * k / n_holes))
        for k in range(n_holes)
    ]


def _compute_ga_dims(
    spec: dict[str, Any],
    manufacturing: Optional[dict[str, Any]] = None,
    thermal_tank: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Resolves final tank, radiator, bushing, bolt-hole & cut-list dimensions."""
    mfg = manufacturing or spec.get("manufacturing") or {}
    tt = thermal_tank or spec.get("thermal_tank") or {}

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

    mfg_core = mfg.get("core") or {}
    mfg_hv = mfg.get("hv_winding") or {}
    tt_tank = tt.get("tank") or {}
    tt_rad = tt.get("cooling_and_radiators") or {}
    tt_oil = tt.get("oil_and_conservator") or {}
    tt_bil = tt.get("bil_clearances_mm") or {}

    used_phase2 = bool(tt_tank)

    if "has_hv_neutral" in tt_tank or "has_lv_neutral" in tt_tank:
        has_hv_neutral = bool(tt_tank.get("has_hv_neutral", False))
        has_lv_neutral = bool(tt_tank.get("has_lv_neutral", False))
    else:
        has_hv_neutral = vg.upper().startswith(("YN", "ZN"))
        has_lv_neutral = len(vg) > 1 and ("n" in vg[1:])

    has_neutral = has_hv_neutral or has_lv_neutral

    if used_phase2:
        limb_pitch = float(tt_tank["limb_pitch_mm"])
        tank_w = round(float(tt_tank["inner_length_mm"]))
        tank_d = round(float(tt_tank["inner_width_mm"]))
        tank_h = round(float(tt_tank["inner_height_mm"]))
        plate_thk = round(float(tt_tank["wall_thk_mm"]))
        bottom_thk = round(float(tt_tank["bottom_thk_mm"]))
        cover_t = round(float(tt_tank["cover_thk_mm"]))
        flange_w = round(float(tt_tank["flange_width_mm"]))
        flange_t = round(float(tt_tank["flange_thk_mm"]))
        tank_outer_l = round(float(tt_tank["outer_length_mm"]))
        tank_outer_w = round(float(tt_tank["outer_width_mm"]))
        cover_w = round(float(tt_tank["cover_outer_length_mm"]))
        cover_d = round(float(tt_tank["cover_outer_width_mm"]))
        core_dia = float(mfg_core.get("circumscribing_dia_mm") or core_w)
        hv_od = float(mfg_hv.get("od_mm") or (core_w * 1.6))
        end_wall_clr = max(float(tt_bil.get("hv_to_tank_wall_oil_mm", 30.0)) + 25.0, 55.0)
        neutral_bonus = max(120.0, core_dia * 0.35) if has_neutral else 0.0
    else:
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

        neutral_bonus = max(120.0, core_w * 0.42) if has_neutral else 0.0
        tank_w = round(limb_pitch * 2.0 + hv_od + core_w * 1.05 + neutral_bonus)
        tank_d = round(max(hv_od + core_w * 1.05, core_w * 2.1))
        tank_h = round(total_core_h + core_w * 0.68)
        plate_thk = 6 if rating < 500 else (8 if rating < 2500 else (10 if rating < 15000 else 12))
        bottom_thk = min(16, max(8, plate_thk + 2))
        cover_t = min(16, max(8, plate_thk + 2))
        flange_w = 60 if plate_thk <= 6 else (75 if plate_thk <= 10 else 90)
        flange_t = max(10, cover_t)
        tank_outer_l = tank_w + 2 * plate_thk
        tank_outer_w = tank_d + 2 * plate_thk
        cover_w = tank_outer_l + 2 * flange_w
        cover_d = tank_outer_w + 2 * flange_w
        core_dia = core_w
        end_wall_clr = max(55.0, core_w * 0.25)

    rail_h = round(max(16.0, core_dia * 0.055))
    wheel_d = round(max(84.0, core_dia * 0.28))
    skid_h = round(max(36.0, core_dia * 0.13))
    base_elev = rail_h + wheel_d * 0.8 + skid_h

    # Standard NB radiator header sizing matching viewer3d.html (IS 2026 / IEC 60076)
    if rating <= 100:
        nb_label, hdr_od = "NB50", 60.3
    elif rating <= 5000:
        nb_label, hdr_od = "NB80", 88.9
    else:
        nb_label, hdr_od = "NB100", 114.3

    if tt_rad:
        num_banks = int(tt_rad.get("num_banks", 0))
        fins_per_bank = int(tt_rad.get("fins_per_bank", 0))
        panel_w = float(tt_rad.get("panel_width_mm", 520.0))
        rad_h = round(float(tt_rad.get("rad_cc_height_mm", tank_h * 0.74)))
        bank_stack_len = float(tt_rad.get("bank_stack_len_mm") or max(200.0, (fins_per_bank - 1) * 45.0 + 45.0))
        raw_proj = float(tt_rad.get("bank_projection_mm") or (panel_w + 90.0))
        rad_standoff = round(max(145.0, float(flange_w) + 65.0, plate_thk * 3.5 + hdr_od * 1.05))
        rad_depth = round(max(panel_w, raw_proj - 90.0))
        has_fans = bool(tt_rad.get("has_fans", "F" in cooling))
        fan_count = int(tt_rad.get("fan_count", 0))
        fan_dia = float(tt_rad.get("fan_dia_mm", 400.0))
    else:
        num_banks = 6 if rating >= 10000 else (4 if rating >= 1000 else 2)
        fins_per_bank = 8 if rating >= 1000 else 6
        panel_w = 520.0 if rating > 100 else 300.0
        rad_h = round(tank_h * 0.74)
        bank_stack_len = float((fins_per_bank - 1) * 45.0 + 45.0)
        rad_standoff = round(max(145.0, float(flange_w) + 65.0, plate_thk * 3.5 + hdr_od * 1.05))
        rad_depth = round(panel_w)
        has_fans = "F" in cooling
        fan_count = max(2, num_banks // 2) if has_fans else 0
        fan_dia = 400.0 if rating < 5000 else 500.0

    banks_per_side = max(0, num_banks // 2)
    collector_inset = round(min(rad_depth * 0.20, max(hdr_od * 0.675, 55.0)), 1)
    collector_len = round(bank_stack_len + max(48.0, hdr_od * 0.625), 1)
    valve_thk = round(max(38.0, hdr_od * 0.46), 1)
    valve_flange_d = round(hdr_od * 1.62, 1)
    valve_flange_t = round(max(12.0, hdr_od * 0.15), 1)

    if tt_oil:
        cons_dia = float(tt_oil.get("conservator_dia_mm", max(220.0, tank_h * 0.26)))
        cons_len = float(tt_oil.get("conservator_length_mm", max(500.0, tank_w * 0.52)))
        cons_thk = float(tt_oil.get("conservator_shell_thk_mm", 3.0))
        cons_vol_l = float(tt_oil.get("conservator_volume_l", 0.0))
        oil_total_l = float(tt_oil.get("total_oil_purchase_l", 0.0))
    else:
        cons_dia = round(max(220.0, tank_h * 0.26))
        cons_len = round(max(500.0, min(tank_w * 0.70, cons_dia * 2.3)))
        cons_thk = 3.0 if rating < 1600 else 4.0
        cons_vol_l = 0.0
        oil_total_l = 0.0

    hv_kv = max(3.3, hv_v / 1000.0)
    lv_kv = max(0.24, lv_v / 1000.0)
    hv_bush_h = round(max(core_dia * 1.15, min(tank_h * 1.35, (0.35 + math.sqrt(hv_kv) * 0.14) * (core_dia / 0.38))))
    lv_bush_h = round(max(core_dia * 0.55, min(hv_bush_h * 0.50, (0.20 + math.sqrt(lv_kv) * 0.12) * (core_dia / 0.38))))
    hv_turret_d = round(max(72.0, min(core_dia * 0.42, 220.0)))
    lv_turret_d = round(max(56.0, min(core_dia * 0.32, 160.0)))
    neutral_turret_d = round(max(52.0, lv_turret_d * 0.90))

    limb_shift = -neutral_bonus * 0.5 if has_neutral else 0.0
    limb_xs = [-limb_pitch + limb_shift, limb_shift, limb_pitch + limb_shift]

    hv_row_y_off = min(tank_d * 0.24, max(0.0, tank_d * 0.5 - hv_turret_d * 0.85))
    lv_row_y_off = -min(tank_d * 0.24, max(0.0, tank_d * 0.5 - lv_turret_d * 0.85))
    neutral_x = tank_w * 0.5 - max(end_wall_clr, neutral_turret_d * 0.95)
    min_neutral_x = limb_xs[-1] + max(hv_turret_d, lv_turret_d) * 0.95 + 35.0
    if neutral_x < min_neutral_x:
        neutral_x = min(tank_w * 0.5 - neutral_turret_d * 0.65, min_neutral_x)

    bolt_size = "M12" if rating < 1000 else ("M16" if rating < 10000 else "M20")
    bolt_hole_d = 14.0 if bolt_size == "M12" else (18.0 if bolt_size == "M16" else 22.0)
    bolt_pitch = 110.0 if rating < 2500 else 125.0
    bolt_half_x = (tank_outer_l + flange_w) * 0.5
    bolt_half_y = (tank_outer_w + flange_w) * 0.5
    flange_bolts = _rect_bolt_positions(bolt_half_x, bolt_half_y, bolt_pitch)

    n_turret_bolts_hv = 8 if hv_turret_d >= 160 else 6
    n_turret_bolts_lv = 6
    plate_cut_list = [
        f"1. SIDE WALLS (LONG)  : 2 x {tank_outer_l} x {tank_h} x {plate_thk} mm MS",
        f"2. END WALLS (SHORT)  : 2 x {tank_d} x {tank_h} x {plate_thk} mm MS",
        f"3. BOTTOM PLATE       : 1 x {tank_outer_l} x {tank_outer_w} x {bottom_thk} mm MS",
        f"4. TOP COVER (CNC)    : 1 x {cover_w} x {cover_d} x {cover_t} mm MS",
        f"5. CURB FLANGE STRIP  : {flange_w} mm wide x {flange_t} mm thk (perim)",
        f"6. CONSERVATOR SHELL  : 1 x DIA {round(cons_dia)} x {round(cons_len)} x {cons_thk:g} mm",
        f"7. FLANGE BOLT HOLES  : {len(flange_bolts)} x DIA {bolt_hole_d:g} mm ({bolt_size})",
        f"8. RAD HEADERS/VALVES : {num_banks * 2}x {nb_label} (OD {hdr_od:g} mm) + {num_banks * 2}x BUTTERFLY VALVES ({rad_standoff} mm NECK)",
    ]

    return {
        "used_phase2": used_phase2,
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
        "core_dia": core_dia,
        "limb_pitch": limb_pitch,
        "limb_xs": limb_xs,
        "has_hv_neutral": has_hv_neutral,
        "has_lv_neutral": has_lv_neutral,
        "neutral_x": neutral_x,
        "hv_row_y_off": hv_row_y_off,
        "lv_row_y_off": lv_row_y_off,
        "tank_w": tank_w,
        "tank_d": tank_d,
        "tank_h": tank_h,
        "tank_outer_l": tank_outer_l,
        "tank_outer_w": tank_outer_w,
        "plate_thk": plate_thk,
        "bottom_thk": bottom_thk,
        "cover_t": cover_t,
        "flange_w": flange_w,
        "flange_t": flange_t,
        "cover_w": cover_w,
        "cover_d": cover_d,
        "rail_h": rail_h,
        "wheel_d": wheel_d,
        "skid_h": skid_h,
        "base_elev": base_elev,
        "num_banks": num_banks,
        "banks_per_side": banks_per_side,
        "fins_per_bank": fins_per_bank,
        "rad_h": rad_h,
        "rad_depth": rad_depth,
        "rad_standoff": rad_standoff,
        "bank_stack_len": bank_stack_len,
        "nb_label": nb_label,
        "hdr_od": hdr_od,
        "collector_inset": collector_inset,
        "collector_len": collector_len,
        "valve_thk": valve_thk,
        "valve_flange_d": valve_flange_d,
        "valve_flange_t": valve_flange_t,
        "has_fans": has_fans,
        "fan_count": fan_count,
        "fan_dia": fan_dia,
        "cons_dia": cons_dia,
        "cons_len": cons_len,
        "cons_thk": cons_thk,
        "cons_vol_l": cons_vol_l,
        "oil_total_l": oil_total_l,
        "hv_bush_h": hv_bush_h,
        "lv_bush_h": lv_bush_h,
        "hv_turret_d": hv_turret_d,
        "lv_turret_d": lv_turret_d,
        "neutral_turret_d": neutral_turret_d,
        "n_turret_bolts_hv": n_turret_bolts_hv,
        "n_turret_bolts_lv": n_turret_bolts_lv,
        "bolt_size": bolt_size,
        "bolt_hole_d": bolt_hole_d,
        "flange_bolts": flange_bolts,
        "plate_cut_list": plate_cut_list,
    }


def _bank_center_xs(tank_len: float, banks_per_side: int, bank_stack_len: float) -> list[float]:
    if banks_per_side <= 0:
        return []
    if banks_per_side == 1:
        return [0.0]
    usable = max(bank_stack_len * banks_per_side, tank_len - 180.0)
    span = max(0.0, usable - bank_stack_len)
    return [-span * 0.5 + i * (span / (banks_per_side - 1)) for i in range(banks_per_side)]


def _build_pure_python_r12_dxf(d: dict[str, Any]) -> bytes:
    """
    Minimal strict-R12 fallback (AC1009, no R2000+ $INSUNITS) when ezdxf is absent.
    Draws Front Elevation, Side Elevation, Plan Outline, bushings & neutral cutouts.
    Install ezdxf for full layers, extension-line dimensions, bolt holes & cut-list.
    """
    entities: list[str] = []

    def add_rect(x0: float, y0: float, w: float, h: float, layer: str = "OUTLINE") -> None:
        pts = [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h), (x0, y0)]
        for i in range(4):
            entities.append(
                f"0\nLINE\n8\n{layer}\n10\n{pts[i][0]:.1f}\n20\n{pts[i][1]:.1f}\n30\n0.0\n"
                f"11\n{pts[i+1][0]:.1f}\n21\n{pts[i+1][1]:.1f}\n31\n0.0"
            )

    def add_circle(cx: float, cy: float, r: float, layer: str = "OUTLINE") -> None:
        entities.append(f"0\nCIRCLE\n8\n{layer}\n10\n{cx:.1f}\n20\n{cy:.1f}\n30\n0.0\n40\n{r:.1f}")

    tw, td, th = d["tank_outer_l"], d["tank_outer_w"], d["tank_h"]
    cw, cd, ct = d["cover_w"], d["cover_d"], d["cover_t"]
    be = d["base_elev"]

    add_rect(-tw * 0.5, be, tw, th, "OUTLINE")
    add_rect(-cw * 0.5, be + th, cw, ct, "OUTLINE")
    side_cx = tw + td * 0.8 + 800.0
    add_rect(side_cx - td * 0.5, be, td, th, "OUTLINE")
    plan_cy = -(cd * 0.5 + d["rad_standoff"] + d["rad_depth"] + 900.0)
    add_rect(-cw * 0.5, plan_cy - cd * 0.5, cw, cd, "OUTLINE")

    for lx in d["limb_xs"]:
        add_circle(lx, plan_cy + d["hv_row_y_off"], d["hv_turret_d"] * 0.5, "BUSHINGS")
        add_circle(lx, plan_cy + d["lv_row_y_off"], d["lv_turret_d"] * 0.5, "BUSHINGS")
    if d["has_hv_neutral"]:
        add_circle(d["neutral_x"], plan_cy + d["hv_row_y_off"], d["neutral_turret_d"] * 0.5, "BUSHINGS")
    if d["has_lv_neutral"]:
        add_circle(d["neutral_x"], plan_cy + d["lv_row_y_off"], d["neutral_turret_d"] * 0.5, "BUSHINGS")

    layer_defs = [("0", 7), ("OUTLINE", 7), ("BUSHINGS", 1)]
    layer_entries = "\n".join(
        f"0\nLAYER\n2\n{name}\n70\n0\n62\n{color}\n6\nCONTINUOUS" for name, color in layer_defs
    )
    tables = (
        f"0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n{len(layer_defs)}\n"
        f"{layer_entries}\n0\nENDTAB\n0\nENDSEC\n"
    )
    body = "\n".join(entities)
    return (
        f"0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1009\n0\nENDSEC\n"
        f"{tables}0\nSECTION\n2\nENTITIES\n{body}\n0\nENDSEC\n0\nEOF\n"
    ).encode("utf-8")


def build_transformer_dxf(
    spec: dict[str, Any],
    manufacturing: Optional[dict[str, Any]] = None,
    thermal_tank: Optional[dict[str, Any]] = None,
) -> bytes:
    """
    Build a fabrication-grade AutoCAD R2010 DXF (in mm) with:
      - Front Elevation, Side Elevation, Top Cover CNC Cutout Plan
      - Extension-line anchored dimensions & true CENTER-linetype dashed lines
      - Radiator banks aligned on long walls, cooling fans, conservator cylinder
      - HV/LV/Neutral bushing turret cutouts, turret bolt circles & cover flange bolts
      - Title Block + CNC Plate Cut-List
    """
    d = _compute_ga_dims(spec, manufacturing=manufacturing, thermal_tank=thermal_tank)
    if not _HAS_EZDXF:
        return _build_pure_python_r12_dxf(d)

    doc = ezdxf.new(dxfversion="R2010")
    doc.header["$INSUNITS"] = 4

    if "CENTER" not in doc.linetypes:
        doc.linetypes.add("CENTER", pattern=[100.0, 60.0, -15.0, 10.0, -15.0])
    doc.header["$LTSCALE"] = round(max(0.5, d["tank_outer_l"] / 1500.0), 2)

    layer_specs = [
        ("OUTLINE", 7, "CONTINUOUS"),
        ("RADIATORS", 3, "CONTINUOUS"),
        ("BUSHINGS", 1, "CONTINUOUS"),
        ("CONSERVATOR", 4, "CONTINUOUS"),
        ("CENTERLINES", 2, "CENTER"),
        ("FLANGE_HOLES", 6, "CONTINUOUS"),
        ("DIMENSIONS", 5, "CONTINUOUS"),
        ("TITLEBLOCK", 7, "CONTINUOUS"),
    ]
    for name, color, ltype in layer_specs:
        if name not in doc.layers:
            doc.layers.add(name=name, color=color, linetype=ltype)

    msp = doc.modelspace()
    tw_in, td_in, th = d["tank_w"], d["tank_d"], d["tank_h"]
    tw_out, td_out = d["tank_outer_l"], d["tank_outer_w"]
    cw, cd, ct = d["cover_w"], d["cover_d"], d["cover_t"]
    be, rail_h, wheel_d, skid_h = d["base_elev"], d["rail_h"], d["wheel_d"], d["skid_h"]
    rad_h, rad_depth, rad_standoff = d["rad_h"], d["rad_depth"], d["rad_standoff"]
    bank_stack_len, banks_per_side = d["bank_stack_len"], d["banks_per_side"]
    hv_bush_h, lv_bush_h = d["hv_bush_h"], d["lv_bush_h"]
    hv_td, lv_td, n_td = d["hv_turret_d"], d["lv_turret_d"], d["neutral_turret_d"]
    limb_xs = d["limb_xs"]

    dim_txt = max(28.0, tw_out * 0.018)
    dim_asz = max(20.0, tw_out * 0.012)
    dim_ovr = {"dimtxt": dim_txt, "dimasz": dim_asz, "dimexo": dim_txt * 0.35, "dimexe": dim_txt * 0.45}

    def draw_rect(x0: float, y0: float, w: float, h: float, layer: str = "OUTLINE") -> None:
        msp.add_lwpolyline(
            [(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)],
            close=True,
            dxfattribs={"layer": layer},
        )

    def add_dim_h(x1: float, x2: float, y_anchor: float, y_line: float, label: str) -> None:
        dim = msp.add_linear_dim(
            base=((x1 + x2) * 0.5, y_line),
            p1=(x1, y_anchor),
            p2=(x2, y_anchor),
            angle=0,
            text=label,
            override=dim_ovr,
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    def add_dim_v(x_anchor: float, x_line: float, y1: float, y2: float, label: str) -> None:
        dim = msp.add_linear_dim(
            base=(x_line, (y1 + y2) * 0.5),
            p1=(x_anchor, y1),
            p2=(x_anchor, y2),
            angle=90,
            text=label,
            override=dim_ovr,
            dxfattribs={"layer": "DIMENSIONS"},
        )
        dim.render()

    # VIEW 1: FRONT ELEVATION
    draw_rect(-tw_out * 0.58, 0.0, tw_out * 1.16, rail_h, "OUTLINE")
    for wx in (-tw_out * 0.34, tw_out * 0.34):
        msp.add_circle((wx, rail_h + wheel_d * 0.5), wheel_d * 0.5, dxfattribs={"layer": "OUTLINE"})
    draw_rect(-tw_out * 0.52, be - skid_h, tw_out * 1.04, skid_h, "OUTLINE")
    draw_rect(-tw_out * 0.5, be, tw_out, th, "OUTLINE")
    draw_rect(-cw * 0.5, be + th, cw, ct, "OUTLINE")

    rib_w = max(18.0, d["core_dia"] * 0.055)
    for r in range(5):
        rx = ((r / 4.0) - 0.5) * (tw_out * 0.86) - rib_w * 0.5
        draw_rect(rx, be + th * 0.06, rib_w, th * 0.88, "OUTLINE")

    rad_y0 = be + (th - rad_h) * 0.5
    bank_xs = _bank_center_xs(tw_out, banks_per_side, bank_stack_len)
    for bcx in bank_xs:
        bx0 = bcx - bank_stack_len * 0.5
        draw_rect(bx0, rad_y0, bank_stack_len, rad_h, "RADIATORS")
        n_fin_lines = min(d["fins_per_bank"], 18)
        for f_idx in range(1, n_fin_lines):
            fx = bx0 + bank_stack_len * (f_idx / n_fin_lines)
            msp.add_line((fx, rad_y0), (fx, rad_y0 + rad_h), dxfattribs={"layer": "RADIATORS"})
        hdr_od = d["hdr_od"]
        coll_len = d["collector_len"]
        coll_x0 = bcx - coll_len * 0.5
        hdr_bot_y = rad_y0 + rad_h * 0.08
        hdr_top_y = rad_y0 + rad_h * 0.92
        # Full-width upper & lower NB collector header pipes across all fins + vent/drain plugs
        draw_rect(coll_x0, hdr_bot_y - hdr_od * 0.5, coll_len, hdr_od, "RADIATORS")
        draw_rect(coll_x0, hdr_top_y - hdr_od * 0.5, coll_len, hdr_od, "RADIATORS")
        plug_w = max(18.0, hdr_od * 0.28)
        plug_h = max(20.0, hdr_od * 0.30)
        draw_rect(bcx + coll_len * 0.34 - plug_w * 0.5, hdr_top_y + hdr_od * 0.5, plug_w, plug_h, "RADIATORS")
        draw_rect(bcx + coll_len * 0.34 - plug_w * 0.5, hdr_bot_y - hdr_od * 0.5 - plug_h, plug_w, plug_h, "RADIATORS")
        if d["has_fans"]:
            fan_r = min(d["fan_dia"] * 0.5, bank_stack_len * 0.45, rad_h * 0.25)
            msp.add_circle((bcx, rad_y0 + rad_h * 0.28), fan_r, dxfattribs={"layer": "RADIATORS"})

    cover_top_y = be + th + ct

    for lx in limb_xs:
        draw_rect(lx - hv_td * 0.5, cover_top_y, hv_td, hv_bush_h * 0.18, "BUSHINGS")
        draw_rect(lx - hv_td * 0.30, cover_top_y + hv_bush_h * 0.18, hv_td * 0.60, hv_bush_h * 0.82, "BUSHINGS")
        msp.add_line(
            (lx, be),
            (lx, cover_top_y + hv_bush_h + 60.0),
            dxfattribs={"layer": "CENTERLINES"},
        )
    if d["has_hv_neutral"]:
        nx = d["neutral_x"]
        draw_rect(nx - n_td * 0.5, cover_top_y, n_td, hv_bush_h * 0.16, "BUSHINGS")
        draw_rect(nx - n_td * 0.30, cover_top_y + hv_bush_h * 0.16, n_td * 0.60, hv_bush_h * 0.62, "BUSHINGS")
    if d["has_lv_neutral"]:
        nx = d["neutral_x"]
        draw_rect(nx - n_td * 0.45, cover_top_y, n_td * 0.90, lv_bush_h * 0.18, "BUSHINGS")
        draw_rect(nx - n_td * 0.28, cover_top_y + lv_bush_h * 0.18, n_td * 0.56, lv_bush_h * 0.68, "BUSHINGS")

    cons_r = d["cons_dia"] * 0.5
    cons_gap_x = max(120.0, d["core_dia"] * 0.35)
    # Cantilever conservator cleanly to the left (-X) of the tank cover & 1U HV bushing
    cons_x_right = min(-cw * 0.5 - cons_gap_x, limb_xs[0] - hv_td * 0.5 - cons_gap_x)
    cons_x0 = cons_x_right - d["cons_len"]
    cons_y_center = max(
        cover_top_y + lv_bush_h + cons_r + 140.0,
        cover_top_y + max(hv_bush_h * 0.55, cons_r + 220.0),
    )
    draw_rect(cons_x0, cons_y_center - cons_r, d["cons_len"], d["cons_dia"], "CONSERVATOR")
    # Support frame bracket from left tank wall (-X) + sloped Buchholz pipe to cover edge
    brk_y = cover_top_y - min(th * 0.14, 240.0)
    msp.add_line((-tw_out * 0.5, brk_y), (cons_x_right - d["cons_len"] * 0.22, brk_y), dxfattribs={"layer": "CONSERVATOR"})
    msp.add_line(
        (cons_x_right - d["cons_len"] * 0.22, brk_y),
        (cons_x_right - d["cons_len"] * 0.22, cons_y_center - cons_r),
        dxfattribs={"layer": "CONSERVATOR"},
    )
    msp.add_line(
        (cons_x_right - d["cons_len"] * 0.78, brk_y),
        (cons_x_right - d["cons_len"] * 0.78, cons_y_center - cons_r),
        dxfattribs={"layer": "CONSERVATOR"},
    )
    msp.add_line((-tw_out * 0.5, brk_y), (cons_x_right - d["cons_len"] * 0.78, brk_y), dxfattribs={"layer": "CONSERVATOR"})
    # Buchholz riser pipe from left cover edge sloping up into conservator bottom
    pipe_x_cov = -tw_out * 0.5 + max(40.0, d["plate_thk"] * 4.0)
    pipe_knee_y = cover_top_y + max(100.0, (cons_y_center - cons_r - cover_top_y) * 0.65)
    msp.add_line((pipe_x_cov, cover_top_y), (pipe_x_cov, pipe_knee_y), dxfattribs={"layer": "CONSERVATOR"})
    msp.add_line((pipe_x_cov, pipe_knee_y), (cons_x_right - d["cons_len"] * 0.12, cons_y_center - cons_r), dxfattribs={"layer": "CONSERVATOR"})

    overall_front_top = max(cover_top_y + hv_bush_h, cons_y_center + cons_r)
    add_dim_h(-tw_out * 0.5, tw_out * 0.5, be, -220.0, f"TANK OUTER L = {tw_out} mm")
    add_dim_h(-cw * 0.5, cw * 0.5, be + th, -430.0, f"COVER L = {cw} mm")
    add_dim_v(cw * 0.5, cw * 0.5 + 260.0, 0.0, cover_top_y, f"COVER H = {round(cover_top_y)} mm")
    add_dim_v(cw * 0.5, cw * 0.5 + 480.0, 0.0, overall_front_top, f"OVERALL H = {round(overall_front_top)} mm")
    msp.add_text("VIEW 1: FRONT ELEVATION", dxfattribs={"layer": "TITLEBLOCK", "height": dim_txt * 1.15}).set_placement(
        (-tw_out * 0.5, -600.0)
    )

    # VIEW 2: SIDE ELEVATION
    side_span = td_out * 0.5 + (rad_standoff + rad_depth if banks_per_side > 0 else 0.0)
    side_cx = cw * 0.5 + 820.0 + side_span

    # Underbase foundation rails, end-view roller wheels & skid beam (aligned to y = 0.0)
    rail_w_side = max(36.0, d["core_dia"] * 0.14)
    wheel_w_side = max(32.0, d["core_dia"] * 0.11)
    skid_gauge_half = td_out * 0.36
    for s_sign in (-1, 1):
        rx_c = side_cx + s_sign * skid_gauge_half
        draw_rect(rx_c - rail_w_side * 0.5, 0.0, rail_w_side, rail_h, "OUTLINE")
        draw_rect(rx_c - wheel_w_side * 0.5, rail_h, wheel_w_side, wheel_d, "OUTLINE")
    draw_rect(side_cx - td_out * 0.48, be - skid_h, td_out * 0.96, skid_h, "OUTLINE")

    draw_rect(side_cx - td_out * 0.5, be, td_out, th, "OUTLINE")
    draw_rect(side_cx - cd * 0.5, be + th, cd, ct, "OUTLINE")
    msp.add_line((side_cx, 0.0), (side_cx, overall_front_top + 60.0), dxfattribs={"layer": "CENTERLINES"})

    if banks_per_side > 0:
        hdr_od = d["hdr_od"]
        coll_inset = d["collector_inset"]
        v_thk = d["valve_thk"]
        v_fl_d = d["valve_flange_d"]
        v_fl_t = d["valve_flange_t"]
        hdr_bot_y = rad_y0 + rad_h * 0.08
        hdr_top_y = rad_y0 + rad_h * 0.92
        plug_w = max(18.0, hdr_od * 0.28)
        plug_h = max(20.0, hdr_od * 0.30)

        for side in (-1, 1):
            pipe_x0 = side_cx + side * td_out * 0.5
            fin_inner_x = side_cx + side * (td_out * 0.5 + rad_standoff)
            coll_cx = fin_inner_x + side * coll_inset
            fin_x0 = fin_inner_x if side == 1 else (fin_inner_x - rad_depth)
            draw_rect(fin_x0, rad_y0, rad_depth, rad_h, "RADIATORS")

            neck_len = abs(coll_cx - pipe_x0)
            neck_x0 = pipe_x0 if side == 1 else coll_cx
            valve_cx = pipe_x0 + side * (rad_standoff * 0.50)

            for is_upper, py_c in ((False, hdr_bot_y), (True, hdr_top_y)):
                # NB standoff neck pipe from tank wall to collector header center
                draw_rect(neck_x0, py_c - hdr_od * 0.5, neck_len, hdr_od, "RADIATORS")
                # Tank-wall weld flange
                tfl_x0 = pipe_x0 if side == 1 else (pipe_x0 - v_fl_t)
                draw_rect(tfl_x0, py_c - v_fl_d * 0.5, v_fl_t, v_fl_d, "RADIATORS")
                # Exposed flanged wafer butterfly isolation valve (centered in standoff gap)
                v_body_d = hdr_od * 1.28
                draw_rect(valve_cx - v_thk * 0.5, py_c - v_body_d * 0.5, v_thk, v_body_d, "RADIATORS")
                draw_rect(valve_cx - v_thk * 0.5 - v_fl_t, py_c - v_fl_d * 0.5, v_fl_t, v_fl_d, "RADIATORS")
                draw_rect(valve_cx + v_thk * 0.5, py_c - v_fl_d * 0.5, v_fl_t, v_fl_d, "RADIATORS")
                # Vertical valve stem + shutoff lever handle
                stem_h = max(45.0, hdr_od * 0.68)
                msp.add_line((valve_cx, py_c + v_body_d * 0.5), (valve_cx, py_c + v_body_d * 0.5 + stem_h), dxfattribs={"layer": "RADIATORS"})
                lever_l = max(55.0, hdr_od * 0.75)
                msp.add_line(
                    (valve_cx - lever_l * 0.35, py_c + v_body_d * 0.5 + stem_h),
                    (valve_cx + lever_l * 0.65, py_c + v_body_d * 0.5 + stem_h),
                    dxfattribs={"layer": "RADIATORS"},
                )
                # Collector header end-view circle + top vent / bottom drain plug
                msp.add_circle((coll_cx, py_c), hdr_od * 0.5, dxfattribs={"layer": "RADIATORS"})
                if is_upper:
                    draw_rect(coll_cx - plug_w * 0.5, py_c + hdr_od * 0.5, plug_w, plug_h, "RADIATORS")
                else:
                    draw_rect(coll_cx - plug_w * 0.5, py_c - hdr_od * 0.5 - plug_h, plug_w, plug_h, "RADIATORS")

            if d["has_fans"]:
                fan_x = fin_x0 + rad_depth * 0.5
                msp.add_circle(
                    (fan_x, rad_y0 - max(45.0, d["fan_dia"] * 0.14)),
                    min(d["fan_dia"] * 0.18, rad_depth * 0.25),
                    dxfattribs={"layer": "RADIATORS"},
                )

    hv_sy = side_cx + d["hv_row_y_off"]
    lv_sy = side_cx + d["lv_row_y_off"]
    draw_rect(hv_sy - hv_td * 0.5, cover_top_y, hv_td, hv_bush_h * 0.18, "BUSHINGS")
    draw_rect(hv_sy - hv_td * 0.30, cover_top_y + hv_bush_h * 0.18, hv_td * 0.60, hv_bush_h * 0.82, "BUSHINGS")
    draw_rect(lv_sy - lv_td * 0.5, cover_top_y, lv_td, lv_bush_h * 0.20, "BUSHINGS")
    draw_rect(lv_sy - lv_td * 0.30, cover_top_y + lv_bush_h * 0.20, lv_td * 0.60, lv_bush_h * 0.80, "BUSHINGS")

    # Position conservator end-view on the LV side (left of HV bushing) and strictly above LV bushing
    cons_side_x = min(hv_sy - hv_td * 0.5 - cons_r - 90.0, lv_sy)
    msp.add_circle((cons_side_x, cons_y_center), cons_r, dxfattribs={"layer": "CONSERVATOR"})
    msp.add_line(
        (cons_side_x, cover_top_y),
        (cons_side_x, cons_y_center - cons_r),
        dxfattribs={"layer": "CONSERVATOR"},
    )

    add_dim_h(side_cx - td_out * 0.5, side_cx + td_out * 0.5, be, -220.0, f"TANK OUTER W = {td_out} mm")
    if banks_per_side > 0:
        add_dim_h(
            side_cx - side_span,
            side_cx + side_span,
            rad_y0,
            -430.0,
            f"OVERALL DEPTH = {round(side_span * 2.0)} mm",
        )
    msp.add_text("VIEW 2: SIDE ELEVATION", dxfattribs={"layer": "TITLEBLOCK", "height": dim_txt * 1.15}).set_placement(
        (side_cx - td_out * 0.6, -600.0)
    )

    # VIEW 3: TOP COVER CNC CUTOUT & RADIATOR PLAN
    plan_top_margin = (rad_standoff + rad_depth if banks_per_side > 0 else 0.0) + 750.0
    plan_cy = -(650.0 + plan_top_margin + cd * 0.5)

    draw_rect(-cw * 0.5, plan_cy - cd * 0.5, cw, cd, "OUTLINE")
    draw_rect(-tw_in * 0.5, plan_cy - td_in * 0.5, tw_in, td_in, "CENTERLINES")
    draw_rect(-tw_out * 0.5, plan_cy - td_out * 0.5, tw_out, td_out, "OUTLINE")

    msp.add_line((-cw * 0.55, plan_cy), (cw * 0.55, plan_cy), dxfattribs={"layer": "CENTERLINES"})
    msp.add_line((0.0, plan_cy - cd * 0.55), (0.0, plan_cy + cd * 0.55), dxfattribs={"layer": "CENTERLINES"})

    if banks_per_side > 0:
        hdr_od = d["hdr_od"]
        coll_inset = d["collector_inset"]
        coll_len = d["collector_len"]
        v_thk = d["valve_thk"]
        v_fl_d = d["valve_flange_d"]
        v_fl_t = d["valve_flange_t"]
        v_body_d = hdr_od * 1.28

        for side in (-1, 1):
            wall_y = plan_cy + side * td_out * 0.5
            fin_inner_y = plan_cy + side * (td_out * 0.5 + rad_standoff)
            coll_cy = fin_inner_y + side * coll_inset
            neck_len = abs(coll_cy - wall_y)
            neck_y0 = wall_y if side == 1 else coll_cy
            valve_cy = wall_y + side * (rad_standoff * 0.50)

            for bcx in bank_xs:
                bx0 = bcx - bank_stack_len * 0.5
                by0 = fin_inner_y if side == 1 else (fin_inner_y - rad_depth)
                draw_rect(bx0, by0, bank_stack_len, rad_depth, "RADIATORS")
                # Full-width transverse NB collector header pipe across all fins
                draw_rect(bcx - coll_len * 0.5, coll_cy - hdr_od * 0.5, coll_len, hdr_od, "RADIATORS")
                # NB standoff neck pipe from tank wall to collector header
                draw_rect(bcx - hdr_od * 0.5, neck_y0, hdr_od, neck_len, "RADIATORS")
                # Tank-wall weld flange
                tfl_y0 = wall_y if side == 1 else (wall_y - v_fl_t)
                draw_rect(bcx - v_fl_d * 0.5, tfl_y0, v_fl_d, v_fl_t, "RADIATORS")
                # Exposed flanged wafer butterfly isolation valve in standoff gap
                draw_rect(bcx - v_body_d * 0.5, valve_cy - v_thk * 0.5, v_body_d, v_thk, "RADIATORS")
                draw_rect(bcx - v_fl_d * 0.5, valve_cy - v_thk * 0.5 - v_fl_t, v_fl_d, v_fl_t, "RADIATORS")
                draw_rect(bcx - v_fl_d * 0.5, valve_cy + v_thk * 0.5, v_fl_d, v_fl_t, "RADIATORS")
                # Manual shutoff lever bar in plan view
                lever_l = max(55.0, hdr_od * 0.75)
                msp.add_line((bcx, valve_cy), (bcx + lever_l, valve_cy), dxfattribs={"layer": "RADIATORS"})

    bolt_r = d["bolt_hole_d"] * 0.5
    for bx, by in d["flange_bolts"]:
        msp.add_circle((bx, plan_cy + by), bolt_r, dxfattribs={"layer": "FLANGE_HOLES"})

    def draw_turret_cutout(cx: float, cy: float, td_mm: float, n_bolts: int, label: str) -> None:
        msp.add_circle((cx, cy), td_mm * 0.5, dxfattribs={"layer": "BUSHINGS"})
        pcd = td_mm + 40.0
        for hx, hy in _bolt_circle_positions(cx, cy, pcd, n_bolts):
            msp.add_circle((hx, hy), 7.0, dxfattribs={"layer": "FLANGE_HOLES"})
        msp.add_text(
            label,
            dxfattribs={"layer": "TITLEBLOCK", "height": max(18.0, dim_txt * 0.65)},
        ).set_placement((cx - td_mm * 0.25, cy + td_mm * 0.5 + 28.0))

    hv_labels = ["1U", "1V", "1W"]
    lv_labels = ["2U", "2V", "2W"]
    for idx, lx in enumerate(limb_xs):
        draw_turret_cutout(lx, plan_cy + d["hv_row_y_off"], hv_td, d["n_turret_bolts_hv"], hv_labels[idx])
        draw_turret_cutout(lx, plan_cy + d["lv_row_y_off"], lv_td, d["n_turret_bolts_lv"], lv_labels[idx])

    if d["has_hv_neutral"]:
        draw_turret_cutout(d["neutral_x"], plan_cy + d["hv_row_y_off"], n_td, 6, "1N")
    if d["has_lv_neutral"]:
        draw_turret_cutout(d["neutral_x"], plan_cy + d["lv_row_y_off"], n_td, 6, "2N")

    plan_bot_dim_y = plan_cy - cd * 0.5 - (rad_standoff + rad_depth if banks_per_side > 0 else 0.0) - 240.0
    add_dim_h(-cw * 0.5, cw * 0.5, plan_cy - cd * 0.5, plan_bot_dim_y, f"COVER L = {cw} mm ({len(d['flange_bolts'])}x {d['bolt_size']})")
    add_dim_v(cw * 0.5, cw * 0.5 + 260.0, plan_cy - cd * 0.5, plan_cy + cd * 0.5, f"COVER W = {cd} mm")
    msp.add_text("VIEW 3: TOP COVER CNC CUTOUT & RADIATOR PLAN", dxfattribs={"layer": "TITLEBLOCK", "height": dim_txt * 1.15}).set_placement(
        (-cw * 0.5, plan_bot_dim_y - 200.0)
    )

    # TITLE BLOCK & CNC PLATE CUT-LIST
    tb_x = max(side_cx - side_span, cw * 0.5 + 650.0)
    txt_h = max(24.0, tw_out * 0.0155)
    row_step = txt_h * 1.85
    tb_w = max(1750.0, txt_h * 62.0)

    src_tag = "PHASE 1+2 MFG" if d["used_phase2"] else "LEGACY GA EST"
    title_rows = [
        f"OPTIMUS PRIME - TRANSFORMER DESIGN PREDICTOR (v4.4 | {src_tag})",
        f"CUSTOMER: {d['customer']}   |   WORK ORDER: {d['work_order']}",
        f"RATING: {d['rating']:g} kVA   |   VOLTS: {d['hv_v']/1000:g}/{d['lv_v']/1000:g} kV   |   VECTOR: {d['vg']}",
        f"COOLING: {d['cooling']} ({d['num_banks']}x{d['fins_per_bank']} FINS)   |   BIL: {d['bil']:g} kV   |   {d['conductor']}/{d['core_grade']}",
        f"TANK INNER: {tw_in} x {td_in} x {th} mm   |   OIL: {d['oil_total_l']:.0f} L   |   CONS: D{round(d['cons_dia'])}x{round(d['cons_len'])}",
        "--- CNC PLATE CUT-LIST & FLANGE SCHEDULE ---",
        *d["plate_cut_list"],
    ]
    tb_h = row_step * (len(title_rows) + 1.0)
    tb_y = plan_cy - tb_h * 0.5
    draw_rect(tb_x, tb_y, tb_w, tb_h, "TITLEBLOCK")

    for idx, line in enumerate(title_rows):
        ry = tb_y + tb_h - (idx + 1.15) * row_step
        msp.add_text(line, dxfattribs={"layer": "TITLEBLOCK", "height": txt_h}).set_placement((tb_x + 35.0, ry))

    stream = StringIO()
    doc.write(stream)
    return stream.getvalue().encode("utf-8")
