"""
thermal_tank_engine.py — Phase 2 BIL Clearances, Oil, Radiator & Tank Fabrication Engine
for Optimus Prime - Transformer Design Predictor (v4.4).

Consumes Phase 1 active-part output (manufacturing_engine.py) to calculate:
  - Typical IS 2026 / IEC 60076-3 BIL-indexed internal oil & external air clearances
  - Tank inner/outer fabrication dimensions, plate thicknesses & MS steel weight
  - Thermal heat balance, pressed-steel (PS) radiator panel sizing & bank layout
  - Net oil volume (tank + radiators), conservator cylinder & total oil quantity
  - Combined Phase 1 + Phase 2 material BOM vs. ML-predicted Total_Cost
"""

import math
import re
from typing import Any

# ---------------------------------------------------------------------------
# MATERIAL & THERMAL CONSTANTS (TYPICAL OIL-IMMERSED DESIGN PRACTICE)
# ---------------------------------------------------------------------------

DENSITY_MS_STEEL = 7850.0        # kg/m3
DENSITY_CRGO = 7650.0            # kg/m3 (7.65 kg/litre)
DENSITY_CU = 8890.0              # kg/m3 (8.89 kg/litre)
DENSITY_AL = 2703.0              # kg/m3 (2.703 kg/litre)
DENSITY_INSULATION = 1150.0      # kg/m3 (typical kraft/pressboard)

# Conservative defaults suited to typical Indian utility ambient specs (45/50 deg C).
# Standard IEC 60076-2 / IS 2026-2 allows up to 60 K top-oil rise over 40 deg C ambient.
DEFAULT_TOP_OIL_RISE_LIMIT_C = 45.0
MEAN_TO_TOP_OIL_RISE_RATIO = 0.80
TANK_WALL_RISE_RATIO = 0.90

# Combined radiation + natural convection coefficient for painted plain MS tank walls
H_TANK_W_M2_C = 11.5             # W / (m2 * deg C)
TANK_WALL_RADIATOR_SHIELD = 0.85 # Derating for tank wall area partially shielded by banks

# Pressed-steel (PS) radiator fin panel baseline (typical 520 mm wide, 1.2 mm sheet)
STD_FIN_WIDTH_MM = 520.0
SMALL_FIN_WIDTH_MM = 300.0
STD_FIN_PITCH_MM = 45.0
BASE_FIN_W_AT_1M_35C = 252.0     # Typical ONAN W per 520 mm x 1000 mm C-to-C section at 35 K mean rise
FIN_WEIGHT_KG_PER_M_520 = 10.8   # 1.2 mm formed double sheet + weld/header allowance (kg/m/fin)
FIN_OIL_L_PER_M_520 = 4.0        # Typical internal oil volume (litres/m/fin)
HEADER_OIL_L_PER_BANK = 2.0
ONAF_FAN_MULTIPLIER = 1.50       # Typical dissipation boost with forced-air cooling fans

# Mineral oil expansion & conservator sizing
CONSERVATOR_VOL_FRACTION = 0.10  # ~10% of operating oil volume covers ~-5 to 95 deg C swing + margin
CONSERVATOR_INITIAL_FILL = 0.35  # Typical normal-ambient working fill fraction in conservator
CONSERVATOR_L_OVER_D = 2.3

# Structural allowance (stiffeners, base channels, lifting lugs, jacking pads, turrets, scrap)
TANK_STRUCTURAL_FACTOR = 1.18

# Typical BIL-indexed clearance table:
# (max_bil_kv, hv_to_tank_oil_mm, hv_phase_oil_mm, hv_to_yoke_oil_mm,
#  core_to_cover_mm, core_to_bottom_mm, air_phase_earth_mm, air_phase_phase_mm)
_BIL_CLEARANCE_TABLE = [
    (40,   15,  15,  20,  100,  40,   60,   75),
    (60,   20,  18,  25,  120,  45,   90,  120),
    (75,   25,  20,  30,  150,  50,  140,  180),
    (95,   30,  25,  40,  175,  55,  160,  210),
    (125,  40,  32,  50,  210,  60,  220,  270),
    (145,  45,  36,  55,  225,  65,  240,  300),
    (170,  55,  42,  60,  260,  75,  320,  380),
    (200,  65,  50,  70,  290,  80,  380,  450),
    (250,  80,  60,  80,  330,  90,  480,  560),
    (325, 105,  80, 100,  400, 110,  630,  730),
    (450, 140, 110, 130,  500, 130,  900, 1050),
    (550, 175, 135, 160,  600, 150, 1100, 1300),
    (650, 210, 160, 185,  680, 170, 1300, 1500),
    (750, 245, 190, 210,  760, 190, 1500, 1750),
    (850, 285, 220, 240,  850, 210, 1750, 2050),
    (1050, 350, 270, 290, 1000, 240, 2200, 2550),
]


def _ceil_to(value: float, step: float) -> float:
    return math.ceil(value / step) * step


def _lookup_bil_clearances(bil_kv: float, lv_line_v: float) -> tuple[dict[str, float], list[str]]:
    flags: list[str] = []
    chosen = _BIL_CLEARANCE_TABLE[-1]
    if bil_kv > _BIL_CLEARANCE_TABLE[-1][0]:
        flags.append(
            f"Standard_BIL ({bil_kv:g} kV) exceeds built-in table max (1050 kV); "
            f"clamped to 1050 kV tier — verify manually"
        )
    else:
        for row in _BIL_CLEARANCE_TABLE:
            if bil_kv <= row[0]:
                chosen = row
                break

    lv_kv = lv_line_v / 1000.0
    if lv_kv <= 1.1:
        lv_oil_clr = 20.0
    elif lv_kv <= 3.6:
        lv_oil_clr = 25.0
    elif lv_kv <= 12.0:
        lv_oil_clr = 35.0
    elif lv_kv <= 36.0:
        lv_oil_clr = 60.0
    else:
        lv_oil_clr = min(200.0, 60.0 + (lv_kv - 36.0) * 1.5)

    _, hv_wall, hv_ph, hv_yoke, cover_clr, bot_clr, air_ph_e, air_ph_ph = chosen
    return (
        {
            "matched_bil_tier_kv": float(chosen[0]),
            "hv_to_tank_wall_oil_mm": float(hv_wall),
            "hv_phase_to_phase_oil_mm": float(hv_ph),
            "hv_to_yoke_oil_mm": float(hv_yoke),
            "lv_to_tank_wall_oil_mm": round(lv_oil_clr, 1),
            "core_top_to_cover_mm": float(cover_clr),
            "core_bottom_to_tank_base_mm": float(bot_clr),
            "air_phase_to_earth_mm": float(air_ph_e),
            "air_phase_to_phase_mm": float(air_ph_ph),
        },
        flags,
    )


def _select_plate_thicknesses(rating_kva: float) -> dict[str, float]:
    if rating_kva < 315:
        wall = 5.0
    elif rating_kva < 1000:
        wall = 6.0
    elif rating_kva < 2500:
        wall = 8.0
    elif rating_kva < 10000:
        wall = 10.0
    else:
        wall = 12.0

    bottom = min(16.0, max(8.0, wall + 2.0))
    cover = min(16.0, max(8.0, wall + 2.0))
    flange_w = 60.0 if wall <= 6.0 else (75.0 if wall <= 10.0 else 90.0)
    flange_t = max(10.0, cover)

    return {
        "wall_thk_mm": wall,
        "bottom_thk_mm": bottom,
        "cover_thk_mm": cover,
        "flange_width_mm": flange_w,
        "flange_thk_mm": flange_t,
    }


def _select_radiator_layout(total_fins_needed: int, tank_inner_l_mm: float, panel_width_mm: float) -> dict[str, Any]:
    """Splits total fin sections into balanced even banks along the long tank walls."""
    if total_fins_needed <= 0:
        return {
            "num_banks": 0,
            "fins_per_bank": 0,
            "total_fins": 0,
            "bank_stack_len_mm": 0.0,
            "bank_projection_mm": 0.0,
            "wall_fit_ok": True,
            "required_wall_l_mm": 0.0,
        }

    if total_fins_needed <= 8:
        num_banks = 2
        fins_per_bank = max(2, math.ceil(total_fins_needed / 2))
    else:
        # Prefer balanced 2..12 banks with 4..10 fins/bank before packing >10 fins/bank
        chosen = None
        for max_fpb in (10, 14, 24):
            for candidate_banks in (2, 4, 6, 8, 10, 12):
                per_bank = math.ceil(total_fins_needed / candidate_banks)
                if 4 <= per_bank <= max_fpb:
                    chosen = (candidate_banks, per_bank)
                    break
            if chosen is not None:
                break
        if chosen is not None:
            num_banks, fins_per_bank = chosen
        else:
            num_banks = 12
            fins_per_bank = math.ceil(total_fins_needed / num_banks)

    total_fins = num_banks * fins_per_bank
    bank_stack_len = (fins_per_bank - 1) * STD_FIN_PITCH_MM + 45.0
    banks_per_long_side = num_banks // 2
    required_wall_l = banks_per_long_side * bank_stack_len + (banks_per_long_side + 1) * 100.0
    wall_fit_ok = required_wall_l <= (tank_inner_l_mm * 1.05)

    return {
        "num_banks": num_banks,
        "fins_per_bank": fins_per_bank,
        "total_fins": total_fins,
        "bank_stack_len_mm": round(bank_stack_len, 1),
        "bank_projection_mm": round(panel_width_mm + 90.0, 1),
        "wall_fit_ok": wall_fit_ok,
        "required_wall_l_mm": round(required_wall_l, 1),
    }


def _parse_vg_flags(vg: str) -> dict[str, Any]:
    """Extracts HV/LV connection type, neutrals, and dual-LV flag from IEC vector group."""
    vg_clean = str(vg or "Dyn11").strip()
    hv_m = re.match(r"^([DYZ]N?)", vg_clean)
    hv_tok = hv_m.group(1) if hv_m else "D"
    hv_conn = "Delta" if hv_tok.startswith("D") else ("Zigzag" if hv_tok.startswith("Z") else "Star")
    has_hv_neutral = "N" in hv_tok
    rest = vg_clean[len(hv_tok):]
    sec_matches = re.findall(r"([dyz])(n?)(\d+)", rest)
    lv_code = sec_matches[0][0] if sec_matches else "y"
    lv_conn = "Delta" if lv_code == "d" else ("Zigzag" if lv_code == "z" else "Star")
    has_lv_neutral = any(m[1] == "n" for m in sec_matches)
    is_dual_lv = len(sec_matches) >= 2
    return {
        "vg": vg_clean,
        "hv_conn": hv_conn,
        "lv_conn": lv_conn,
        "has_hv_neutral": has_hv_neutral,
        "has_lv_neutral": has_lv_neutral,
        "is_dual_lv": is_dual_lv,
    }


def _build_shop_floor_kitting_list(
    spec: dict[str, Any],
    meta: dict[str, Any],
    manufacturing: dict[str, Any],
    tank_info: dict[str, Any],
    rad_info: dict[str, Any],
    oil_info: dict[str, Any],
    bil_clr: dict[str, float],
) -> dict[str, Any]:
    """
    Generates a rating- and design-driven, bay-wise Shop-Floor Manufacturing BOM
    & Stores Kitting List synced to Phase 1 (active part), Phase 2 (tank/cooling),
    and the 3D CAD fastener/hole schedule (v4.9.25).
    """
    rating_kva = float(spec["Rating"])
    hv_kv = float(spec["HV_Line_Voltage"]) / 1000.0
    lv_kv = float(spec["LV_Line_Voltage"]) / 1000.0
    bil_kv = float(spec.get("Standard_BIL", 95.0))
    cooling = str(spec.get("Cooling_Type", "ONAN")).strip().upper()
    cond_mat = str(spec.get("Conductor_Material", "Cu")).strip()
    is_al = cond_mat.lower() in ("al", "aluminium", "aluminum")
    is_ester = cooling.startswith("K")
    has_fans = bool(rad_info.get("has_fans", "F" in cooling))
    has_pumps = cooling.startswith(("OF", "OD"))
    has_oltc = rating_kva >= 2500.0

    vg_info = _parse_vg_flags(str(spec.get("Vector_Group", "Dyn11")))
    has_hv_n = vg_info["has_hv_neutral"]
    has_lv_n = vg_info["has_lv_neutral"]
    is_dual_lv = vg_info["is_dual_lv"]

    core = manufacturing["core"]
    lv_w = manufacturing["lv_winding"]
    hv_w = manufacturing["hv_winding"]
    clr = manufacturing.get("clearances_mm", {})

    core_dia = float(core["circumscribing_dia_mm"])
    core_wt = float(core["weight_kg"])
    core_grade = str(core.get("grade", spec.get("Core_Grade", "M4")))
    step_count = int(core.get("step_count", 7))
    win_h = float(core["window_height_mm"])
    limb_pitch = float(tank_info["limb_pitch_mm"])

    lv_wt = float(lv_w["weight_kg"])
    hv_wt = float(hv_w["weight_kg"])
    lv_line_total_a = float(meta.get("lv_line_current_a", 0.0))
    lv_line_per_sec_a = lv_line_total_a * 0.5 if is_dual_lv else lv_line_total_a
    is_high_current_lv = (lv_kv <= 1.2) and (lv_line_per_sec_a >= 900.0)

    # Tank dimensions & thicknesses
    tank_l = int(round(float(tank_info["inner_length_mm"])))
    tank_w = int(round(float(tank_info["inner_width_mm"])))
    tank_h = int(round(float(tank_info["inner_height_mm"])))
    cover_l = int(round(float(tank_info["cover_outer_length_mm"])))
    cover_w = int(round(float(tank_info["cover_outer_width_mm"])))
    wt = float(tank_info["wall_thk_mm"])
    bt = float(tank_info["bottom_thk_mm"])
    ct = float(tank_info["cover_thk_mm"])
    fw = float(tank_info["flange_width_mm"])
    ft = float(tank_info["flange_thk_mm"])
    tank_steel_kg = float(tank_info["tank_with_structurals_kg"])
    cons_steel_kg = float(tank_info["conservator_steel_kg"])

    # Fastener & hole sizing synced to viewer3d v4.9.25
    cover_bolt_m = 12 if rating_kva < 500 else (16 if rating_kva < 10000 else 20)
    cover_hole_mm = cover_bolt_m + 2
    n_cols_x = max(8, round(cover_l / max(core_dia * 0.38, 80.0)))
    n_cols_z = max(5, round(cover_w / max(core_dia * 0.38, 80.0)))
    cover_bolt_count = 2 * n_cols_x + 2 * max(0, n_cols_z - 2)
    cover_bolt_pitch = int(round(2.0 * (cover_l + cover_w) / max(1, cover_bolt_count)))

    hv_bush_qty = 3 + (1 if has_hv_n else 0)
    hv_turret_bolts = 6 if hv_kv < 60 else 8
    hv_turret_m = 16 if hv_kv >= 110 else 12
    hv_radius_mm = max(26.0, min(115.0, 24.0 + math.sqrt(max(hv_kv, 1.0)) * 4.6))
    hv_cutout_mm = int(round(hv_radius_mm * (2.8 if hv_kv >= 60 else 2.3)))
    hv_pcd_mm = int(round(hv_cutout_mm + hv_turret_m * 3.2))

    num_banks = int(rad_info.get("num_banks", 2))
    fins_per_bank = int(rad_info.get("fins_per_bank", 7))
    panel_w = int(round(float(rad_info.get("panel_width_mm", 520))))
    rad_cc = int(round(float(rad_info.get("rad_cc_height_mm", 1200))))
    rad_wt = float(rad_info.get("radiator_weight_kg", 0.0))
    nb_lbl = "NB50" if rating_kva <= 100 else ("NB80" if rating_kva <= 5000 else "NB100")
    nb_od = 60.3 if rating_kva <= 100 else (88.9 if rating_kva <= 5000 else 114.3)
    rad_bolt_m = 12 if rating_kva <= 100 else 16
    rad_pcd = int(round(nb_od * 1.48))

    cons_dia = int(round(float(oil_info["conservator_dia_mm"])))
    cons_len = int(round(float(oil_info["conservator_length_mm"])))
    cons_vol = int(round(float(oil_info["conservator_volume_l"])))
    oil_qty_l = int(round(float(oil_info["total_oil_purchase_l"])))
    cons_cap_pcd = int(round(cons_dia * 0.98))

    drain_port_mm = 25 if rating_kva < 500 else (40 if rating_kva < 5000 else 50)
    earth_bolt_m = 12 if rating_kva < 1000 else 16
    has_manhole = rating_kva >= 500
    man_dia_mm = int(round(max(80.0, min(220.0, core_dia * 0.24)) * 2.0)) if has_manhole else 0

    # Estimated clamping steel, leads, insulation, and paint
    clamp_wt = round(core_wt * 0.08 + (lv_wt + hv_wt) * 0.03, 1)
    tie_rod_m = 12 if rating_kva < 500 else (16 if rating_kva < 5000 else 20)
    insul_wt = round(max(8.0, (lv_wt + hv_wt) * 0.065), 1)
    lead_wt = round(max(4.0, (lv_wt + hv_wt) * 0.045), 1)
    tank_ext_area_m2 = 2.0 * ((tank_l + tank_w) * tank_h + cover_l * cover_w) / 1e6
    rad_area_m2 = num_banks * fins_per_bank * (panel_w * rad_cc * 2.2) / 1e6
    paint_litres = max(6, int(round((tank_ext_area_m2 + rad_area_m2 * 0.65) * 0.45)))

    # ── BAY 1: CORE CUTTING & STACKING ──
    sheet_thk = 0.23 if core_grade in ("ZDKH", "Hi-B") else (0.27 if core_grade in ("M4", "NL-M4") else 0.30)
    bay1_items = [
        {
            "code": "B1-01",
            "item": f"CRGO Electrical Steel ({core_grade})",
            "spec": f"{sheet_thk} mm · Ø{core_dia:.0f} mm ({step_count}-step 45° mitered + V-notch) · Window H {win_h:.0f} mm · Pitch {limb_pitch:.0f} mm",
            "qty": round(core_wt, 1),
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B1-02",
            "item": "Core Clamping Channels & Flitch Plates",
            "spec": f"ISMC MS top/bottom yoke frames · Span ~{int(round(2 * limb_pitch + core_dia * 1.28))} mm + bottom foot blocks",
            "qty": clamp_wt,
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B1-03",
            "item": "Core Tie-Rods, Studs & Insulating Sleeves",
            "spec": f"High-tensile M{tie_rod_m} tie-rods (L ~{int(round(win_h + core_dia))} mm) + Bakelite sleeves & washers",
            "qty": 4,
            "unit": "Sets",
            "source": "Calculated",
        },
        {
            "code": "B1-04",
            "item": "Limb Banding Tape & Core Earthing Strip",
            "spec": "Resiglass/fiberglass limb banding tape + 25×1 mm tinned Cu single-point core grounding strip",
            "qty": 1,
            "unit": "Lot",
            "source": "Std Default (Verify GTP)",
        },
    ]

    # ── BAY 2: COIL WINDING & INSULATION ──
    lv_cond_label = "Al" if is_al else "Cu"
    lv_scrap_wt = round(lv_wt * 1.04, 1)
    hv_scrap_wt = round(hv_wt * 1.04, 1)
    mandrel_id = int(round(max(core_dia + 10.0, float(lv_w["id_mm"]) - 10.0)))
    mandrel_wall = 4 if core_dia < 250 else 6
    lv_hv_gap = float(clr.get("lv_to_hv", 25.0))
    lv_label_extra = " (2× axially split for Dy11y11)" if is_dual_lv else ""

    bay2_items = [
        {
            "code": "B2-01",
            "item": f"Winding Mandrels / Formers ({mandrel_wall} mm wall)",
            "spec": f"Phenolic / Pressboard cylinder · ID Ø{mandrel_id} mm × H {int(round(float(lv_w['axial_height_mm']) * 1.06))} mm",
            "qty": 3,
            "unit": "Nos",
            "source": "Calculated",
        },
        {
            "code": "B2-02",
            "item": f"LV Winding Conductor ({lv_cond_label} Strip/Foil){lv_label_extra}",
            "spec": f"Bare {lv_w['bare_width_mm']}×{lv_w['bare_thickness_mm']} mm · {lv_w['turns']}T · ID/OD Ø{lv_w['id_mm']}/{lv_w['od_mm']} mm (incl. 4% scrap)",
            "qty": lv_scrap_wt,
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B2-03",
            "item": f"HV Winding Conductor ({hv_w['conductor']} {hv_w['conductor_type']})",
            "spec": f"Bare {hv_w['bare_width_mm']}×{hv_w['bare_thickness_mm']} mm · {hv_w['turns']}T · ID/OD Ø{hv_w['id_mm']}/{hv_w['od_mm']} mm (incl. 4% scrap)",
            "qty": hv_scrap_wt,
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B2-04",
            "item": "Pre-Compressed Pressboard & Insulation Kit",
            "spec": f"T-IV main LV–HV barrier ({lv_hv_gap:.1f} mm gap, {bil_kv:.0f} kV BIL), oil-duct spacers, end-rings, crepe & Kraft paper",
            "qty": insul_wt,
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B2-05",
            "item": f"Internal Leads, Jumpers & Cleats ({vg_info['vg']})",
            "spec": f"HV {vg_info['hv_conn']} + LV {vg_info['lv_conn']} busbars, 5-tap leads, crimped lugs & pressboard cleats",
            "qty": lead_wt,
            "unit": "kg",
            "source": "Calculated",
        },
    ]

    # ── BAY 3: MS TANK & STRUCTURAL FABRICATION ──
    rail_gauge_mm = int(round(tank_w * 0.72))
    wheel_dia_mm = int(round(max(42.0, core_dia * 0.14) * 2.0))
    bay3_items = [
        {
            "code": "B3-01",
            "item": "MS Tank Walls, Base, Cover & Stiffeners",
            "spec": f"IS 2062 E250 · Inner {tank_l}×{tank_w}×{tank_h} mm · Wall/Bot/Cov {wt:.0f}/{bt:.0f}/{ct:.0f} mm · Cover {cover_l}×{cover_w} mm (Flange {fw:.0f}×{ft:.0f})",
            "qty": round(tank_steel_kg, 1),
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B3-02",
            "item": "Conservator Drum, Bolted End-Caps & Cover-Rim Legs",
            "spec": f"Ø{cons_dia}×{cons_len} mm ({cons_vol} L{' · Main+OLTC partition' if has_oltc else ''}), 2× saddle legs + top lifting eye",
            "qty": round(cons_steel_kg, 1),
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B3-03",
            "item": "Bi-Directional Flanged Roller Wheels & Bogies",
            "spec": f"Ø{wheel_dia_mm} mm forged/cast steel rollers · Rail gauge {rail_gauge_mm} mm + locking pins",
            "qty": 4,
            "unit": "Nos",
            "source": "Calculated",
        },
        {
            "code": "B3-04",
            "item": "Tank Lifting Lugs, Jacking Pads & Earthing Bosses",
            "spec": f"4× crane lifting lugs + 4× jacking pads + 2× diagonal Cu/brass earthing pads (2× M{earth_bolt_m} holes each)",
            "qty": 1,
            "unit": "Set",
            "source": "Calculated",
        },
        {
            "code": "B3-05",
            "item": "Welded Nozzles, Thermowell Pockets & Nameplate",
            "spec": f"{num_banks * 2}× {nb_lbl} radiator nozzles, OTI/WTI pockets, {'inspection manhole Ø' + str(man_dia_mm) + ' mm, ' if has_manhole else ''}SS 304 rating plate",
            "qty": 1,
            "unit": "Set",
            "source": "Calculated",
        },
    ]

    # ── BAY 4: COOLING, BUSHINGS, PROTECTION & OIL (TRIGGER-DRIVEN) ──
    hv_class_kv = 12 if hv_kv <= 12 else (24 if hv_kv <= 24 else (36 if hv_kv <= 36 else (72.5 if hv_kv <= 72.5 else (145 if hv_kv <= 145 else (245 if hv_kv <= 245 else 420)))))
    hv_type_str = "EHV OIP Condenser + Corona Ring" if hv_kv >= 110 else ("OIP Condenser" if hv_kv >= 60 else "Outdoor Porcelain + Arcing Horn")
    lv_term_qty = (2 if is_dual_lv else 1) if is_high_current_lv else (6 if is_dual_lv else (3 + (1 if has_lv_n else 0)))
    lv_term_spec = (
        f"High-current LV Bus-Duct ({lv_kv:g} kV · ~{int(round(lv_line_per_sec_a)):,} A/sec · Cu palm flags)"
        if is_high_current_lv
        else f"{'1.1' if lv_kv <= 1.1 else f'{lv_kv:g}'} kV Porcelain Bushings ({'2×3-Ph' if is_dual_lv else ('3-Ph + 2n' if has_lv_n else '3-Ph')})"
    )
    fan_count = int(rad_info.get("fan_count", 0))
    fan_dia = int(round(float(rad_info.get("fan_dia_mm", 450))))

    bay4_items = [
        {
            "code": "B4-01",
            "item": f"Pressed-Steel Radiator Banks ({cooling})",
            "spec": f"{num_banks} banks × {fins_per_bank} fins ({panel_w}×{rad_cc} mm C-C) · {nb_lbl} headers, lifting eyes & anti-vib tie-bars",
            "qty": round(rad_wt, 1),
            "unit": "kg",
            "source": "Calculated",
        },
        {
            "code": "B4-02",
            "item": f"Radiator Isolation Butterfly Valves ({nb_lbl})",
            "spec": f"Wafer shutoff valves (Ø{nb_od} mm bore) with companion flanges, red levers & bleed/drain brass plugs",
            "qty": num_banks * 2,
            "unit": "Nos",
            "source": "Calculated",
        },
        {
            "code": "B4-03",
            "item": f"HV Bushings ({hv_class_kv:g} kV · {bil_kv:.0f} kV BIL)",
            "spec": f"{hv_type_str}{' (incl. 1N neutral bushing)' if has_hv_n else ' (3-Ph)'}",
            "qty": hv_bush_qty,
            "unit": "Nos",
            "source": "Calculated",
        },
        {
            "code": "B4-04",
            "item": "LV Terminals / Bus-Duct Assembly",
            "spec": lv_term_spec,
            "qty": lv_term_qty,
            "unit": "Bank" if is_high_current_lv else "Nos",
            "source": "Calculated",
        },
        {
            "code": "B4-05",
            "item": "On-Load Tap Changer (OLTC) + Drive Cabinet" if has_oltc else "Off-Circuit Tap Switch (OCTS)",
            "spec": (
                f"{hv_class_kv:g} kV motorized 17-step OLTC, OSR surge relay & -X drive cabinet (Verify make vs. GTP)"
                if has_oltc
                else f"{hv_class_kv:g} kV 3-phase 5-position (±5% in 2.5% steps) manual rotary switch + padlock handle"
            ),
            "qty": 1,
            "unit": "Set",
            "source": "Std Default (Verify GTP)",
        },
        {
            "code": "B4-06",
            "item": "Buchholz Relay, PRD & MOG Protection Suite",
            "spec": f"8° sloped Buchholz relay + curved gooseneck pipe + shutoff valve, spring PRD w/ flag, Ø150 mm MOG dial",
            "qty": 1,
            "unit": "Set",
            "source": "Calculated",
        },
        {
            "code": "B4-07",
            "item": "Silica-Gel Dehydrating Breather(s) & Curved Pipes",
            "spec": f"{'2× (Main + OLTC compartment)' if has_oltc else '1× (Main tank)'} eye-level breather w/ oil-seal cup, brass union & clamps",
            "qty": 2 if has_oltc else 1,
            "unit": "Sets",
            "source": "Calculated",
        },
        {
            "code": "B4-08",
            "item": "Marshalling Box (IP55) + WTI / OTI Gauges",
            "spec": "+X side enclosure w/ Oil & Winding Temp Indicator dials, alarm/trip contacts, heater & terminal blocks",
            "qty": 1,
            "unit": "Set",
            "source": "Std Default (Verify GTP)",
        },
        {
            "code": "B4-09",
            "item": "Drain T-Manifold, Filter & Sampling Valves",
            "spec": f"Bottom NB{drain_port_mm} brass gate valve + T-manifold + sampling/moisture port, top filter valve & conservator sump drain",
            "qty": 1,
            "unit": "Set",
            "source": "Calculated",
        },
        {
            "code": "B4-10",
            "item": "Insulating Fluid (Ester — Verify Spec)" if is_ester else "Insulating Transformer Oil (IS 335 / IEC 60296)",
            "spec": f"Main tank ({oil_info['main_tank_oil_l']} L) + Radiators ({oil_info['radiator_oil_l']} L) + Conservator fill + 5% margin",
            "qty": oil_qty_l,
            "unit": "L",
            "source": "Calculated",
        },
    ]
    if has_fans and fan_count > 0:
        bay4_items.insert(2, {
            "code": "B4-02A",
            "item": "ONAF Cooling Fans + Wire-Mesh Safety Guards",
            "spec": f"Ø{fan_dia} mm axial blowers w/ concentric finger-safe grilles, weatherproof motors & fan control switches",
            "qty": fan_count,
            "unit": "Nos",
            "source": "Calculated",
        })
    if has_pumps:
        bay4_items.insert(3 if (has_fans and fan_count > 0) else 2, {
            "code": "B4-02B",
            "item": f"Forced Oil Circulation Pumps ({cooling})",
            "spec": f"Glandless oil pumps + drive motors & flow indicators{' + directed lower oil manifold' if cooling.startswith('OD') else ''}",
            "qty": num_banks,
            "unit": "Nos",
            "source": "Calculated",
        })

    # ── BAY 5: STORES HARDWARE, GASKETS & PAINT KIT ──
    m12_total = (
        (hv_bush_qty * hv_turret_bolts if hv_turret_m == 12 else 0)
        + (0 if is_high_current_lv else lv_term_qty * 6)
        + (num_banks * 2 * 4 if rad_bolt_m == 12 else 0)
        + 24  # conservator end-caps (2x12)
        + 8   # conservator cover-rim legs (2x4)
        + 20  # Buchholz & gooseneck flanges (2x6 + 2x4)
        + 4   # bottom drain T-flange
        + (10 if has_manhole else 0)
        + (4 if earth_bolt_m == 12 else 0)
        + (cover_bolt_count if cover_bolt_m == 12 else 0)
    )
    m16_total = (
        (cover_bolt_count if cover_bolt_m == 16 else 0)
        + (hv_bush_qty * hv_turret_bolts if hv_turret_m == 16 else 0)
        + (num_banks * 2 * 4 if rad_bolt_m == 16 else 0)
        + (4 if earth_bolt_m == 16 else 0)
    )
    m20_total = cover_bolt_count if cover_bolt_m == 20 else 0

    bay5_items = [
        {
            "code": "B5-01",
            "item": f"Top Cover Flange Bolt Set (M{cover_bolt_m})",
            "spec": f"M{cover_bolt_m} hex bolts, nuts, plain & spring washers · Ø{cover_hole_mm} mm holes · Pitch ~{cover_bolt_pitch} mm",
            "qty": cover_bolt_count,
            "unit": "Sets",
            "source": "Calculated",
        },
        {
            "code": "B5-02",
            "item": f"Turret, Radiator, Conservator & Fitting Fasteners",
            "spec": f"HV turret ({hv_bush_qty}×{hv_turret_bolts}-M{hv_turret_m}, PCD Ø{hv_pcd_mm}), Rad valves ({num_banks * 8}-M{rad_bolt_m}, PCD Ø{rad_pcd}), Cons caps (24-M12, PCD Ø{cons_cap_pcd}), Buchholz (20-M12)",
            "qty": f"M12:{m12_total} / M16:{m16_total}" + (f" / M20:{m20_total}" if m20_total else ""),
            "unit": "Sets",
            "source": "Calculated",
        },
        {
            "code": "B5-03",
            "item": "Oil-Resistant Nitrile Cork Gasket Kit (RC-70C)",
            "spec": f"6–8 mm gaskets for cover ({cover_l}×{cover_w}), {'manhole, ' if has_manhole else ''}2× conservator caps, {hv_bush_qty}× HV, LV, {num_banks * 2}× rad valves & Buchholz",
            "qty": 1,
            "unit": "Kit",
            "source": "Calculated",
        },
        {
            "code": "B5-04",
            "item": "Shot-Blasting, Primer & PU Finish Paint System",
            "spec": "SA 2.5 blast, hot-oil internal varnish, 2× zinc-chromate/epoxy primer + 2× PU Battleship Grey (IS 5 Shade 631/632)",
            "qty": paint_litres,
            "unit": "L",
            "source": "Std Default (Verify GTP)",
        },
        {
            "code": "B5-05",
            "item": "Welding & Shop Assembly Consumables",
            "spec": "E7018 / MIG oil-tight seam wire, PTFE tape, thread sealant, cotton tying tape & drying-oven cycle",
            "qty": 1,
            "unit": "Lot",
            "source": "Std Default (Verify GTP)",
        },
    ]

    bays = [
        {"bay_code": "BAY-1", "bay_name": "Bay 1 · Core Cutting & Stacking", "items": bay1_items},
        {"bay_code": "BAY-2", "bay_name": "Bay 2 · Coil Winding & Insulation", "items": bay2_items},
        {"bay_code": "BAY-3", "bay_name": "Bay 3 · MS Tank & Structural Fabrication", "items": bay3_items},
        {"bay_code": "BAY-4", "bay_name": "Bay 4 · Cooling, Bushings, Protection & Oil", "items": bay4_items},
        {"bay_code": "BAY-5", "bay_name": "Bay 5 · Stores Hardware, Gaskets & Paint Kit", "items": bay5_items},
    ]

    total_items = sum(len(b["items"]) for b in bays)
    return {
        "approval_banner": "PRELIMINARY — FOR ENGINEERING VERIFICATION BEFORE SHOP RELEASE",
        "summary": {
            "total_bays": len(bays),
            "total_line_items": total_items,
            "rating_kva": rating_kva,
            "hv_kv": hv_kv,
            "lv_kv": lv_kv,
            "bil_kv": bil_kv,
            "vector_group": vg_info["vg"],
            "cooling_type": cooling,
            "has_oltc": has_oltc,
            "is_dual_lv": is_dual_lv,
            "is_high_current_lv": is_high_current_lv,
        },
        "bays": bays,
    }


def compute_thermal_and_tank(
    spec: dict[str, Any],
    hybrid: dict[str, float],
    meta: dict[str, Any],
    manufacturing: dict[str, Any],
    top_oil_rise_limit_c: float = DEFAULT_TOP_OIL_RISE_LIMIT_C,
) -> dict[str, Any]:
    """
    Computes BIL clearances, tank dimensions, MS steel weight, PS radiator sizing,
    oil/conservator volumes, and full bottom-up material BOM.
    """
    rating_kva = float(spec["Rating"])
    lv_v = float(spec["LV_Line_Voltage"])
    bil_kv = float(spec.get("Standard_BIL", 95.0))
    vg = str(spec.get("Vector_Group", "Dyn11")).strip()
    cooling = str(spec.get("Cooling_Type", "ONAN")).strip().upper()
    cond_mat = str(spec.get("Conductor_Material", "Cu")).strip()
    is_al = cond_mat.lower() in ("al", "aluminium", "aluminum")
    has_fans = "F" in cooling
    is_ester = cooling.startswith("K")

    core = manufacturing["core"]
    lv_w = manufacturing["lv_winding"]
    hv_w = manufacturing["hv_winding"]
    verif = manufacturing["verification"]
    active_bom = manufacturing["active_part_bom"]

    flags: list[str] = []
    if is_ester:
        flags.append(
            f"Cooling_Type '{cooling}' typically uses ester fluid; "
            f"thermal/expansion sizing currently assumes mineral oil properties"
        )

    # 1. BIL CLEARANCES
    bil_clr, bil_flags = _lookup_bil_clearances(bil_kv, lv_v)
    flags.extend(bil_flags)

    # 2. TANK INTERNAL & EXTERNAL DIMENSIONS
    core_dia = float(core["circumscribing_dia_mm"])
    window_h = float(core["window_height_mm"])
    hv_od = float(hv_w["od_mm"])
    core_stack_depth = float(core.get("total_stack_depth_mm", core_dia))

    packets = core.get("packets") or []
    yoke_h = max(float(p["slit_width_mm"]) for p in packets) if packets else round(core_dia * 0.92, 1)
    total_core_h = 2.0 * yoke_h + window_h

    min_limb_pitch_oil = hv_od + bil_clr["hv_phase_to_phase_oil_mm"]
    limb_pitch_mm = max(float(core["limb_pitch_mm"]), min_limb_pitch_oil)

    if limb_pitch_mm < bil_clr["air_phase_to_phase_mm"]:
        flags.append(
            f"Limb pitch ({limb_pitch_mm:.0f} mm) is below typical external air phase-to-phase "
            f"clearance ({bil_clr['air_phase_to_phase_mm']:.0f} mm); consider splayed HV turrets/bushings"
        )

    has_hv_neutral = vg.upper().startswith(("YN", "ZN"))
    has_lv_neutral = len(vg) > 1 and ("n" in vg[1:])
    has_neutral = has_hv_neutral or has_lv_neutral
    neutral_clearance_mm = max(120.0, core_dia * 0.35) if has_neutral else 0.0

    lv_line_a = float(meta.get("lv_line_current_a", 0.0))
    end_wall_clr = max(bil_clr["hv_to_tank_wall_oil_mm"] + 25.0, 55.0)
    hv_side_clr = max(bil_clr["hv_to_tank_wall_oil_mm"] + 30.0, 75.0)
    lv_busbar_extra = min(120.0, max(0.0, lv_line_a - 1000.0) * 0.04)
    lv_side_clr = max(bil_clr["lv_to_tank_wall_oil_mm"] + 45.0, 70.0) + lv_busbar_extra

    tank_inner_l_mm = _ceil_to(2.0 * limb_pitch_mm + hv_od + 2.0 * end_wall_clr + neutral_clearance_mm, 10.0)
    tank_inner_w_mm = _ceil_to(max(hv_od, core_stack_depth) + hv_side_clr + lv_side_clr, 10.0)
    tank_inner_h_mm = _ceil_to(
        total_core_h + bil_clr["core_bottom_to_tank_base_mm"] + bil_clr["core_top_to_cover_mm"], 10.0
    )

    plates = _select_plate_thicknesses(rating_kva)
    wt = plates["wall_thk_mm"]
    bt = plates["bottom_thk_mm"]
    ct = plates["cover_thk_mm"]
    fw = plates["flange_width_mm"]
    ft = plates["flange_thk_mm"]

    tank_outer_l_mm = tank_inner_l_mm + 2.0 * wt
    tank_outer_w_mm = tank_inner_w_mm + 2.0 * wt
    cover_outer_l_mm = tank_outer_l_mm + 2.0 * fw
    cover_outer_w_mm = tank_outer_w_mm + 2.0 * fw

    l_m = tank_inner_l_mm / 1000.0
    w_m = tank_inner_w_mm / 1000.0
    h_m = tank_inner_h_mm / 1000.0

    walls_kg = 2.0 * (l_m + w_m) * h_m * (wt / 1000.0) * DENSITY_MS_STEEL
    bottom_kg = (tank_outer_l_mm / 1000.0) * (tank_outer_w_mm / 1000.0) * (bt / 1000.0) * DENSITY_MS_STEEL
    cover_kg = (cover_outer_l_mm / 1000.0) * (cover_outer_w_mm / 1000.0) * (ct / 1000.0) * DENSITY_MS_STEEL
    flange_perim_m = 2.0 * ((tank_outer_l_mm + fw) + (tank_outer_w_mm + fw)) / 1000.0
    flange_kg = flange_perim_m * (fw / 1000.0) * (ft / 1000.0) * DENSITY_MS_STEEL

    bare_tank_kg = walls_kg + bottom_kg + cover_kg + flange_kg
    tank_with_struct_kg = bare_tank_kg * TANK_STRUCTURAL_FACTOR

    # 3. THERMAL DISSIPATION & PRESSED-STEEL (PS) RADIATOR SIZING
    guar_total_loss_w = float(spec["No_Load_Loss"]) + float(spec["Load_Loss"])
    calc_total_loss_w = float(verif["calc_no_load_loss_w"]) + float(verif["calc_load_loss_w"])
    design_loss_w = max(guar_total_loss_w, calc_total_loss_w)

    if calc_total_loss_w > guar_total_loss_w * 1.05:
        flags.append(
            f"Thermal sizing used Phase 1 calculated loss ({calc_total_loss_w:.0f} W) "
            f"because it exceeds guaranteed loss ({guar_total_loss_w:.0f} W)"
        )

    mean_oil_rise_c = top_oil_rise_limit_c * MEAN_TO_TOP_OIL_RISE_RATIO
    tank_wall_rise_c = mean_oil_rise_c * TANK_WALL_RISE_RATIO

    tank_side_area_m2 = 2.0 * (l_m + w_m) * h_m
    tank_eff_area_m2 = (tank_side_area_m2 * TANK_WALL_RADIATOR_SHIELD) + (0.5 * l_m * w_m)
    tank_dissipation_w = tank_eff_area_m2 * H_TANK_W_M2_C * tank_wall_rise_c
    rad_required_w = max(0.0, design_loss_w - tank_dissipation_w)

    panel_width_mm = SMALL_FIN_WIDTH_MM if rating_kva <= 100 else STD_FIN_WIDTH_MM
    rad_cc_h_mm = min(3000.0, max(600.0, math.floor((tank_inner_h_mm - 250.0) / 100.0) * 100.0))

    cooling_mult = ONAF_FAN_MULTIPLIER if has_fans else 1.0
    fin_w_onan = (
        BASE_FIN_W_AT_1M_35C
        * (panel_width_mm / STD_FIN_WIDTH_MM)
        * ((rad_cc_h_mm / 1000.0) ** 0.90)
        * ((mean_oil_rise_c / 35.0) ** 1.25)
    )
    w_per_fin_eff = fin_w_onan * cooling_mult
    total_fins_needed = math.ceil(rad_required_w / max(w_per_fin_eff, 1.0)) if rad_required_w > 0 else 0

    rad_layout = _select_radiator_layout(total_fins_needed, tank_inner_l_mm, panel_width_mm)
    if not rad_layout["wall_fit_ok"]:
        flags.append(
            f"Radiator layout ({rad_layout['num_banks']} banks x {rad_layout['fins_per_bank']} fins) "
            f"needs ~{rad_layout['required_wall_l_mm']:.0f} mm wall length vs. {tank_inner_l_mm:.0f} mm "
            f"tank length — consider taller fins, ONAF fans, or detachable header banks"
        )

    actual_rad_cap_w = rad_layout["total_fins"] * w_per_fin_eff
    total_cooling_cap_w = tank_dissipation_w + actual_rad_cap_w
    est_top_oil_rise_c = (
        top_oil_rise_limit_c * ((design_loss_w / max(total_cooling_cap_w, 1.0)) ** 0.80)
    )
    onan_cap_w = tank_dissipation_w + rad_layout["total_fins"] * fin_w_onan
    onan_cap_pct = min(100.0, (onan_cap_w / max(design_loss_w, 1.0)) * 100.0) if has_fans else 100.0

    fan_count = max(2, rad_layout["num_banks"] // 2) if (has_fans and rad_layout["num_banks"] > 0) else 0
    fan_dia_mm = 400 if rating_kva < 5000 else 500

    fin_wt_per_m = FIN_WEIGHT_KG_PER_M_520 * (panel_width_mm / STD_FIN_WIDTH_MM)
    radiator_weight_kg = rad_layout["total_fins"] * (rad_cc_h_mm / 1000.0) * fin_wt_per_m

    # 4. OIL VOLUME & CONSERVATOR CYLINDER SIZING
    tank_gross_vol_l = (tank_inner_l_mm * tank_inner_w_mm * tank_inner_h_mm) / 1e6

    core_wt_kg = float(core["weight_kg"])
    cond_wt_kg = float(lv_w["weight_kg"]) + float(hv_w["weight_kg"])
    cond_density_kg_l = (DENSITY_AL if is_al else DENSITY_CU) / 1000.0

    ins_wt_kg = 0.0
    for item in active_bom.get("items", []):
        if "Insulation" in item.get("item", ""):
            ins_wt_kg += float(item.get("qty", 0.0))

    active_vol_l = (
        core_wt_kg / (DENSITY_CRGO / 1000.0)
        + cond_wt_kg / cond_density_kg_l
        + ins_wt_kg / (DENSITY_INSULATION / 1000.0)
    )
    displaced_vol_l = active_vol_l * 1.06
    main_tank_oil_l = max(30.0, tank_gross_vol_l - displaced_vol_l)

    fin_oil_per_m = FIN_OIL_L_PER_M_520 * (panel_width_mm / STD_FIN_WIDTH_MM)
    radiator_oil_l = (
        rad_layout["total_fins"] * (rad_cc_h_mm / 1000.0) * fin_oil_per_m
        + rad_layout["num_banks"] * HEADER_OIL_L_PER_BANK
    )
    net_operating_oil_l = main_tank_oil_l + radiator_oil_l

    conservator_vol_l = max(25.0, net_operating_oil_l * CONSERVATOR_VOL_FRACTION)
    cons_vol_m3 = conservator_vol_l / 1000.0
    cons_dia_m = ((4.0 * cons_vol_m3) / (math.pi * CONSERVATOR_L_OVER_D)) ** (1.0 / 3.0)
    cons_dia_mm = _ceil_to(cons_dia_m * 1000.0, 10.0)
    cons_area_m2 = math.pi * ((cons_dia_mm / 2000.0) ** 2)
    cons_len_mm = _ceil_to((cons_vol_m3 / max(cons_area_m2, 1e-4)) * 1000.0, 10.0)

    if cons_len_mm > tank_inner_l_mm * 0.90:
        cons_len_mm = _ceil_to(tank_inner_l_mm * 0.85, 10.0)
        cons_dia_m = math.sqrt((4.0 * cons_vol_m3) / (math.pi * max(cons_len_mm / 1000.0, 0.2)))
        cons_dia_mm = _ceil_to(cons_dia_m * 1000.0, 10.0)

    cons_shell_thk_mm = 3.0 if conservator_vol_l < 200.0 else 4.0
    cd_m = cons_dia_mm / 1000.0
    cl_m = cons_len_mm / 1000.0
    cons_steel_kg = (
        (math.pi * cd_m * cl_m + 2.0 * math.pi * ((cd_m / 2.0) ** 2))
        * (cons_shell_thk_mm / 1000.0)
        * DENSITY_MS_STEEL
        * 1.15
    )

    conservator_fill_l = conservator_vol_l * CONSERVATOR_INITIAL_FILL
    total_oil_qty_l = _ceil_to(net_operating_oil_l + conservator_fill_l, 5.0)
    total_ms_steel_kg = tank_with_struct_kg + cons_steel_kg

    # 5. COMBINED FULL MATERIAL BOM (PHASE 1 + PHASE 2)
    oil_rate = float(spec["Oil_Cost"])
    ms_rate = float(spec["MS_Cost"])
    rad_rate = float(spec["PS_Radiator_Cost"])
    other_cost = float(spec.get("Other_Material_Cost", 0.0))

    phase2_items = [
        {
            "item": "Transformer Oil (Tank + Radiators + Conservator Fill)",
            "qty": round(total_oil_qty_l, 1),
            "unit": "litre",
            "rate_inr": round(oil_rate, 2),
            "cost_inr": round(total_oil_qty_l * oil_rate, 0),
        },
        {
            "item": "MS Tank, Cover, Flange, Structurals & Conservator",
            "qty": round(total_ms_steel_kg, 1),
            "unit": "kg",
            "rate_inr": round(ms_rate, 2),
            "cost_inr": round(total_ms_steel_kg * ms_rate, 0),
        },
        {
            "item": f"PS Radiator Panels ({int(panel_width_mm)} mm, {int(rad_cc_h_mm)} mm C-C)",
            "qty": round(radiator_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(rad_rate, 2),
            "cost_inr": round(radiator_weight_kg * rad_rate, 0),
        },
        {
            "item": "Other Materials / Fittings / Sundries (Input)",
            "qty": 1,
            "unit": "lot",
            "rate_inr": round(other_cost, 2),
            "cost_inr": round(other_cost, 0),
        },
    ]

    all_bom_items = list(active_bom.get("items", [])) + phase2_items
    phase2_cost_inr = sum(x["cost_inr"] for x in phase2_items)
    active_cost_inr = float(active_bom.get("total_active_material_cost_inr", 0.0))
    total_bom_cost_inr = active_cost_inr + phase2_cost_inr

    ml_total_cost = float(hybrid.get("Total_Cost", 0.0))
    cost_gap_inr = ml_total_cost - total_bom_cost_inr
    cost_gap_pct = (cost_gap_inr / max(ml_total_cost, 1.0) * 100.0) if ml_total_cost > 0 else 0.0

    oil_weight_kg = total_oil_qty_l * 0.875
    total_tx_weight_kg = (
        float(active_bom.get("total_active_weight_kg", 0.0))
        + total_ms_steel_kg
        + radiator_weight_kg
        + oil_weight_kg
    )

    return {
        "bil_clearances_mm": bil_clr,
        "tank": {
            "limb_pitch_mm": round(limb_pitch_mm, 1),
            "yoke_height_mm": round(yoke_h, 1),
            "has_hv_neutral": has_hv_neutral,
            "has_lv_neutral": has_lv_neutral,
            "inner_length_mm": tank_inner_l_mm,
            "inner_width_mm": tank_inner_w_mm,
            "inner_height_mm": tank_inner_h_mm,
            "outer_length_mm": tank_outer_l_mm,
            "outer_width_mm": tank_outer_w_mm,
            "cover_outer_length_mm": cover_outer_l_mm,
            "cover_outer_width_mm": cover_outer_w_mm,
            **plates,
            "bare_tank_steel_kg": round(bare_tank_kg, 1),
            "tank_with_structurals_kg": round(tank_with_struct_kg, 1),
            "conservator_steel_kg": round(cons_steel_kg, 1),
            "total_ms_steel_kg": round(total_ms_steel_kg, 1),
        },
        "cooling_and_radiators": {
            "cooling_type": cooling,
            "has_fans": has_fans,
            "fan_count": fan_count,
            "fan_dia_mm": fan_dia_mm if has_fans else 0,
            "design_loss_basis_w": round(design_loss_w, 1),
            "top_oil_rise_limit_c": round(top_oil_rise_limit_c, 1),
            "mean_oil_rise_c": round(mean_oil_rise_c, 1),
            "tank_dissipation_w": round(tank_dissipation_w, 1),
            "radiator_required_w": round(rad_required_w, 1),
            "panel_width_mm": panel_width_mm,
            "fin_pitch_mm": STD_FIN_PITCH_MM,
            "rad_cc_height_mm": rad_cc_h_mm,
            "w_per_fin_effective": round(w_per_fin_eff, 1),
            **rad_layout,
            "radiator_capacity_w": round(actual_rad_cap_w, 1),
            "total_cooling_capacity_w": round(total_cooling_cap_w, 1),
            "est_top_oil_rise_c": round(est_top_oil_rise_c, 1),
            "onan_capacity_pct_of_loss": round(onan_cap_pct, 1),
            "radiator_weight_kg": round(radiator_weight_kg, 1),
        },
        "oil_and_conservator": {
            "tank_gross_volume_l": round(tank_gross_vol_l, 1),
            "active_part_displacement_l": round(displaced_vol_l, 1),
            "main_tank_oil_l": round(main_tank_oil_l, 1),
            "radiator_oil_l": round(radiator_oil_l, 1),
            "net_operating_oil_l": round(net_operating_oil_l, 1),
            "conservator_volume_l": round(conservator_vol_l, 1),
            "conservator_dia_mm": cons_dia_mm,
            "conservator_length_mm": cons_len_mm,
            "conservator_shell_thk_mm": cons_shell_thk_mm,
            "conservator_initial_fill_l": round(conservator_fill_l, 1),
            "total_oil_purchase_l": round(total_oil_qty_l, 1),
            "approx_oil_weight_kg": round(oil_weight_kg, 1),
        },
        "weights_summary_kg": {
            "active_part_kg": round(float(active_bom.get("total_active_weight_kg", 0.0)), 1),
            "ms_tank_and_conservator_kg": round(total_ms_steel_kg, 1),
            "ps_radiators_kg": round(radiator_weight_kg, 1),
            "oil_kg": round(oil_weight_kg, 1),
            "total_approx_filled_weight_kg": round(total_tx_weight_kg, 1),
        },
        "full_material_bom": {
            "items": all_bom_items,
            "active_part_material_cost_inr": round(active_cost_inr, 0),
            "tank_oil_cooling_cost_inr": round(phase2_cost_inr, 0),
            "total_material_cost_inr": round(total_bom_cost_inr, 0),
            "ml_predicted_total_cost_inr": round(ml_total_cost, 0) if ml_total_cost > 0 else None,
            "delta_vs_ml_inr": round(cost_gap_inr, 0) if ml_total_cost > 0 else None,
            "delta_vs_ml_pct": round(cost_gap_pct, 1) if ml_total_cost > 0 else None,
        },
        "shop_floor_kitting": _build_shop_floor_kitting_list(
            spec=spec,
            meta=meta,
            manufacturing=manufacturing,
            tank_info={
                "inner_length_mm": tank_inner_l_mm,
                "inner_width_mm": tank_inner_w_mm,
                "inner_height_mm": tank_inner_h_mm,
                "cover_outer_length_mm": cover_outer_l_mm,
                "cover_outer_width_mm": cover_outer_w_mm,
                "wall_thk_mm": wt,
                "bottom_thk_mm": bt,
                "cover_thk_mm": ct,
                "flange_width_mm": fw,
                "flange_thk_mm": ft,
                "limb_pitch_mm": limb_pitch_mm,
                "tank_with_structurals_kg": tank_with_struct_kg,
                "conservator_steel_kg": cons_steel_kg,
            },
            rad_info={
                "has_fans": has_fans,
                "panel_width_mm": panel_width_mm,
                "rad_cc_height_mm": rad_cc_h_mm,
                **rad_layout,
                "radiator_weight_kg": radiator_weight_kg,
            },
            oil_info={
                "main_tank_oil_l": round(main_tank_oil_l, 1),
                "radiator_oil_l": round(radiator_oil_l, 1),
                "conservator_volume_l": round(conservator_vol_l, 1),
                "conservator_dia_mm": cons_dia_mm,
                "conservator_length_mm": cons_len_mm,
                "total_oil_purchase_l": round(total_oil_qty_l, 1),
            },
            bil_clr=bil_clr,
        ),
        "status": "PASS" if not flags else "REVIEW",
        "flags": flags,
    }
