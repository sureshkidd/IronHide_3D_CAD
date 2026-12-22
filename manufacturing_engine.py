"""
manufacturing_engine.py — Phase 1 Active-Part Manufacturing & BOM Calculator
for Optimus Prime - Transformer Design Predictor (v4.4).

Converts ML-predicted electrical/geometry parameters into deterministic:
  - Stepped cruciform CRGO core packet schedule & weight
  - LV & HV winding layer build, radial/axial geometry, MTL & conductor weights
  - Window fit, 75 deg C I2R losses, Rogowski-corrected %Z verification
  - Itemized Active-Part Bill of Materials (BOM)
"""

import math
from typing import Any

# ---------------------------------------------------------------------------
# MATERIAL & PHYSICS CONSTANTS (IS 2026 / IEC 60076)
# ---------------------------------------------------------------------------

MU_0 = 4.0 * math.pi * 1e-7          # H/m

DENSITY_CRGO = 7650.0                # kg/m3
DENSITY_CU = 8890.0                  # kg/m3
DENSITY_AL = 2703.0                  # kg/m3

# Resistivity at 75 deg C reference temperature (ohm * mm2 / m)
RHO_CU_75C = 0.0211
RHO_AL_75C = 0.0345

# Typical specific core loss at 1.7 T, 50 Hz (W/kg)
CORE_SPECIFIC_LOSS_17T_50HZ = {
    "M4": 0.95,
    "M3": 0.90,
    "Hi-B": 0.85,
    "ZDKH": 0.78,
    "CRGO": 0.98,
}
CORE_BUILDING_FACTOR = 1.18          # Mitered corner + clamping loss multiplier
STRAY_LOAD_LOSS_FACTOR = 1.12        # Eddy + stray + lead loss multiplier over DC I2R

# Approximate circle fill factor by number of core steps
_STEP_FILL_FACTOR = {
    5: 0.850,
    7: 0.890,
    9: 0.915,
    11: 0.930,
}


def _select_step_count(target_area_mm2: float) -> int:
    approx_dia = math.sqrt((4.0 * target_area_mm2) / (math.pi * 0.85))
    if approx_dia < 180.0:
        return 5
    if approx_dia < 300.0:
        return 7
    if approx_dia < 480.0:
        return 9
    return 11


def _build_stepped_core_schedule(
    target_net_area_mm2: float,
    stacking_factor: float,
) -> dict[str, Any]:
    """
    Fits an N-step symmetric cruciform CRGO core inside a circumscribing circle.
    Packet widths are snapped to standard 5 mm CRGO slit widths.
    """
    n_steps = _select_step_count(target_net_area_mm2)
    fill_est = _STEP_FILL_FACTOR[n_steps]
    target_gross_area = target_net_area_mm2 / max(stacking_factor, 0.85)

    # Initial circumscribing circle diameter (mm)
    dia = math.sqrt((4.0 * target_gross_area) / (math.pi * fill_est))
    dia = math.ceil(dia / 5.0) * 5.0
    radius = dia / 2.0

    # Generate step widths along equal-angle increments in (0, pi/2)
    steps: list[dict[str, float | int]] = []
    prev_y = 0.0
    gross_area = 0.0
    total_stack_mm = 0.0

    for k in range(1, n_steps + 1):
        # Angle chosen so widest packet sits near center and narrowest near outer edge
        theta = (math.pi / 2.0) * (k / (n_steps + 0.6))
        raw_w = dia * math.cos(theta)
        slit_w = max(20.0, math.floor(raw_w / 5.0) * 5.0)

        half_w = min(slit_w / 2.0, radius - 0.5)
        y_outer = math.sqrt(max(0.0, radius ** 2 - half_w ** 2))

        # Two symmetric half-packets (front & back of limb), except center packet
        step_thick = max(2.0, round(2.0 * (y_outer - prev_y), 1))
        if y_outer <= prev_y + 0.5:
            continue

        pkt_area = slit_w * step_thick
        gross_area += pkt_area
        total_stack_mm += step_thick
        prev_y = y_outer

        steps.append({
            "step": len(steps) + 1,
            "slit_width_mm": round(slit_w, 1),
            "stack_thickness_mm": round(step_thick, 1),
            "gross_area_mm2": round(pkt_area, 1),
        })

    net_area = gross_area * stacking_factor
    circle_area = math.pi * (radius ** 2)

    return {
        "step_count": len(steps),
        "circumscribing_dia_mm": round(dia, 1),
        "total_stack_depth_mm": round(total_stack_mm, 1),
        "gross_core_area_mm2": round(gross_area, 1),
        "net_core_area_mm2": round(net_area, 1),
        "net_core_area_cm2": round(net_area / 100.0, 2),
        "circle_fill_factor": round(gross_area / max(circle_area, 1.0), 3),
        "packets": steps,
    }


def _end_insulation_clearance_mm(bil_kv: float) -> float:
    """Approximate HV winding-to-yoke end clearance (each end) from BIL (IS 2026)."""
    if bil_kv <= 75:
        return 30.0
    if bil_kv <= 95:
        return 40.0
    if bil_kv <= 170:
        return 60.0
    if bil_kv <= 250:
        return 80.0
    return 100.0


def _phase_clearance_mm(bil_kv: float, lv_hv_gap_mm: float) -> float:
    """Minimum HV-to-HV inter-phase clearance."""
    bil_min = 15.0 if bil_kv <= 75 else (20.0 if bil_kv <= 95 else (32.0 if bil_kv <= 170 else 45.0))
    return max(bil_min, round(lv_hv_gap_mm * 0.55, 1))


def compute_active_part_manufacturing(
    spec: dict[str, Any],
    hybrid: dict[str, float],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """
    Computes stepped core schedule, LV/HV winding manufacturing build,
    impedance & loss verification, and active-part BOM.
    """
    rating_kva = float(spec["Rating"])
    freq = float(spec.get("Frequency", 50.0))
    bil_kv = float(spec.get("Standard_BIL", 95.0))
    cond_mat = str(spec.get("Conductor_Material", "Cu")).strip()
    core_grade = str(spec.get("Core_Grade", "M4")).strip()
    stacking_factor = float(meta.get("stacking_factor", 0.95))

    is_al = cond_mat.lower() in ("al", "aluminium", "aluminum")
    cond_density = DENSITY_AL if is_al else DENSITY_CU
    cond_rho_75 = RHO_AL_75C if is_al else RHO_CU_75C

    # -----------------------------------------------------------------------
    # 1. STEPPED CORE SCHEDULE
    # -----------------------------------------------------------------------
    target_net_area_mm2 = float(meta["core_area_mm2"])
    core = _build_stepped_core_schedule(target_net_area_mm2, stacking_factor)
    core_dia = core["circumscribing_dia_mm"]
    net_core_area_mm2 = core["net_core_area_mm2"]

    # -----------------------------------------------------------------------
    # 2. TARGET WINDING & WINDOW HEIGHT
    # -----------------------------------------------------------------------
    end_clr = _end_insulation_clearance_mm(bil_kv)
    win_h_min = float(spec.get("Window_Height_min") or 0.0)
    win_h_max = float(spec.get("Window_Height_max") or 0.0)
    if win_h_min > 0 and win_h_max > 0:
        window_h = round(0.5 * (win_h_min + win_h_max), 1)
    else:
        window_h = round(max(core_dia * 2.5, 450.0), 1)

    target_winding_h = max(150.0, window_h - 2.0 * end_clr)

    # -----------------------------------------------------------------------
    # 3. LV WINDING BUILD
    # -----------------------------------------------------------------------
    lv_turns = int(meta["lv_turns_rounded"])
    lv_ph_a = float(meta["lv_phase_current_a"])
    lv_v_line = float(spec["LV_Line_Voltage"])
    lv_ph_v = lv_v_line if meta["lv_conn"] == "Delta" else lv_v_line / math.sqrt(3.0)

    lv_w_bare = max(2.0, float(hybrid["LV_Width_Dia"]))
    lv_t_bare = max(1.0, float(hybrid["LV_Thickness"]))
    lv_ins_cover = 0.50 if lv_v_line <= 1100 else 0.80   # total paper cover on width/thickness
    lv_w_ins = lv_w_bare + lv_ins_cover
    lv_t_ins = lv_t_bare + lv_ins_cover

    turns_per_lv_layer = max(1, min(lv_turns, int(target_winding_h // lv_w_ins)))
    lv_layers = max(1, math.ceil(lv_turns / turns_per_lv_layer))
    actual_lv_h = round(min(lv_turns, turns_per_lv_layer) * lv_w_ins + lv_w_ins, 1)  # +1 turn for helical pitch

    # Radial oil cooling duct if LV has >= 4 layers
    lv_ducts = 1 if lv_layers >= 4 else 0
    lv_duct_mm = 4.0
    lv_interlayer_ins = 0.25 if lv_v_line <= 1100 else 0.50
    lv_radial = round(
        lv_layers * lv_t_ins + max(0, lv_layers - 1) * lv_interlayer_ins + lv_ducts * lv_duct_mm,
        2,
    )

    core_to_lv_clr = max(8.0, round(core_dia * 0.035, 1))
    lv_id = round(core_dia + 2.0 * core_to_lv_clr, 1)
    lv_od = round(lv_id + 2.0 * lv_radial, 1)
    lv_mtl_mm = math.pi * 0.5 * (lv_id + lv_od)

    # Bare conductor area with corner-radius factor (~0.985)
    lv_area_mm2 = lv_w_bare * lv_t_bare * 0.985
    lv_len_1ph_m = (lv_turns * lv_mtl_mm) / 1000.0
    lv_weight_kg = 3.0 * lv_len_1ph_m * (lv_area_mm2 * 1e-6) * cond_density
    lv_r_75_ohm = cond_rho_75 * lv_len_1ph_m / max(lv_area_mm2, 1e-3)
    lv_i2r_w = 3.0 * (lv_ph_a ** 2) * lv_r_75_ohm

    # -----------------------------------------------------------------------
    # 4. HV WINDING BUILD
    # -----------------------------------------------------------------------
    hv_turns = int(meta["hv_turns_derived"])
    hv_ph_a = float(meta["hv_phase_current_a"])
    hv_pred_dim = max(0.8, float(hybrid["HV_Width_Dia"]))
    lv_hv_gap = max(10.0, float(hybrid["LV_to_HV_Gap"]))

    # Match HV current density to LV (clamped to standard thermal limits)
    j_target = float(meta.get("lv_current_density_a_mm2", 2.5))
    j_hv = min(2.4, max(1.2, j_target)) if is_al else min(3.6, max(1.8, j_target))
    hv_req_area_mm2 = hv_ph_a / j_hv

    # Choose round wire for low-current HV, rectangular strip for higher-current HV
    if hv_ph_a <= 20.0 and hv_req_area_mm2 <= 10.0:
        hv_cond_type = "Round Wire"
        hv_wire_dia = round(math.sqrt(4.0 * hv_req_area_mm2 / math.pi), 2)
        hv_w_bare = hv_wire_dia
        hv_t_bare = hv_wire_dia
        hv_area_mm2 = math.pi * (hv_wire_dia ** 2) / 4.0
        hv_ins_cover = 0.25 if bil_kv <= 95 else 0.45
    else:
        hv_cond_type = "Rectangular Strip"
        hv_w_bare = round(min(max(hv_pred_dim, 4.0), 16.0), 2)
        hv_t_bare = round(max(1.2, hv_req_area_mm2 / hv_w_bare), 2)
        hv_area_mm2 = hv_w_bare * hv_t_bare * 0.985
        hv_ins_cover = 0.50 if bil_kv <= 95 else 0.75

    hv_w_ins = hv_w_bare + hv_ins_cover
    hv_t_ins = hv_t_bare + hv_ins_cover

    # Match HV winding height to LV winding height for magnetic balance
    hv_axial_target = max(actual_lv_h, target_winding_h * 0.95)
    turns_per_hv_layer = max(1, min(hv_turns, int(hv_axial_target // hv_w_ins)))
    hv_layers = max(1, math.ceil(hv_turns / turns_per_hv_layer))
    actual_hv_h = round(min(hv_turns, turns_per_hv_layer) * hv_w_ins, 1)

    hv_ducts = max(1, hv_layers // 6) if hv_layers >= 6 else 0
    hv_duct_mm = 4.5
    hv_interlayer_ins = 0.35 if bil_kv <= 95 else 0.60
    hv_radial = round(
        hv_layers * hv_t_ins + max(0, hv_layers - 1) * hv_interlayer_ins + hv_ducts * hv_duct_mm,
        2,
    )

    hv_id = round(lv_od + 2.0 * lv_hv_gap, 1)
    hv_od = round(hv_id + 2.0 * hv_radial, 1)
    hv_mtl_mm = math.pi * 0.5 * (hv_id + hv_od)

    hv_len_1ph_m = (hv_turns * hv_mtl_mm) / 1000.0
    hv_weight_kg = 3.0 * hv_len_1ph_m * (hv_area_mm2 * 1e-6) * cond_density
    hv_r_75_ohm = cond_rho_75 * hv_len_1ph_m / max(hv_area_mm2, 1e-3)
    hv_i2r_w = 3.0 * (hv_ph_a ** 2) * hv_r_75_ohm

    # -----------------------------------------------------------------------
    # 5. CORE WEIGHT, WINDOW FIT & NO-LOAD LOSS
    # -----------------------------------------------------------------------
    phase_clr = _phase_clearance_mm(bil_kv, lv_hv_gap)
    limb_pitch_mm = round(hv_od + phase_clr, 1)
    window_w_req = round(limb_pitch_mm - core_dia, 1)
    window_h_req = round(max(actual_lv_h, actual_hv_h) + 2.0 * end_clr, 1)
    final_window_h = max(window_h, window_h_req)

    # 3-phase 3-limb CRGO path length: 3 limbs + 2 yokes (2 * limb_pitch + core_dia each)
    # Mitred corner overlap accounted for via standard 3-limb core length approximation
    total_core_path_m = (3.0 * final_window_h + 4.0 * limb_pitch_mm + 2.0 * core_dia) / 1000.0
    core_weight_kg = (net_core_area_mm2 * 1e-6) * total_core_path_m * DENSITY_CRGO

    b_op = float(hybrid["Flux_Density"])
    base_w_kg = CORE_SPECIFIC_LOSS_17T_50HZ.get(core_grade, 0.95)
    spec_loss_w_kg = base_w_kg * ((b_op / 1.7) ** 2) * ((freq / 50.0) ** 1.3) * CORE_BUILDING_FACTOR
    calc_nll_w = core_weight_kg * spec_loss_w_kg

    # -----------------------------------------------------------------------
    # 6. LOAD LOSS & ROGOWSKI-CORRECTED %Z IMPEDANCE CHECK
    # -----------------------------------------------------------------------
    total_dc_i2r_w = lv_i2r_w + hv_i2r_w
    calc_ll_w = total_dc_i2r_w * STRAY_LOAD_LOSS_FACTOR
    pct_r = (calc_ll_w / (rating_kva * 1000.0)) * 100.0

    h_mean_m = max(0.1, 0.5 * (actual_lv_h + actual_hv_h) / 1000.0)
    g_m = lv_hv_gap / 1000.0
    t_lv_m = lv_radial / 1000.0
    t_hv_m = hv_radial / 1000.0
    mtl_mean_m = 0.5 * (lv_mtl_mm + hv_mtl_mm) / 1000.0

    # Rogowski correction for fringing flux at winding ends
    k_rogowski = max(0.70, 1.0 - (g_m + t_lv_m + t_hv_m) / (math.pi * h_mean_m))
    h_eff_m = h_mean_m / k_rogowski

    pct_x = (
        (2.0 * math.pi * freq * MU_0 * lv_ph_a * (lv_turns ** 2) * mtl_mean_m * (g_m + (t_lv_m + t_hv_m) / 3.0))
        / max(lv_ph_v * h_eff_m, 1e-6)
    ) * 100.0
    pct_z = math.sqrt(pct_r ** 2 + pct_x ** 2)

    # Compare against guaranteed specs
    guar_nll = float(spec["No_Load_Loss"])
    guar_ll = float(spec["Load_Loss"])
    guar_z = float(spec["Target_Pct_Impedance"])

    nll_dev_pct = (calc_nll_w - guar_nll) / max(guar_nll, 1.0) * 100.0
    ll_dev_pct = (calc_ll_w - guar_ll) / max(guar_ll, 1.0) * 100.0
    z_dev_pct = (pct_z - guar_z) / max(guar_z, 0.1) * 100.0

    checks: list[str] = []
    if nll_dev_pct > 15.0:
        checks.append(f"Calculated NLL ({calc_nll_w:.0f} W) exceeds guarantee ({guar_nll:.0f} W) by {nll_dev_pct:+.1f}%")
    if ll_dev_pct > 15.0:
        checks.append(f"Calculated Load Loss ({calc_ll_w:.0f} W) exceeds guarantee ({guar_ll:.0f} W) by {ll_dev_pct:+.1f}%")
    if abs(z_dev_pct) > 10.0:
        checks.append(f"Calculated %Z ({pct_z:.2f}%) deviates from target ({guar_z:.2f}%) by {z_dev_pct:+.1f}% (IS 2026 tol: +/-10%)")

    win_w_max = float(spec.get("Window_Width_max") or 0.0)
    if win_w_max > 0 and window_w_req > win_w_max * 1.05:
        checks.append(f"Required window width ({window_w_req:.0f} mm) exceeds input Window_Width_max ({win_w_max:.0f} mm)")

    # -----------------------------------------------------------------------
    # 7. ACTIVE-PART BILL OF MATERIALS (BOM)
    # -----------------------------------------------------------------------
    crgo_rate = float(spec["AMTSA1"])
    lv_rate = float(spec["LV_Strip_Al_SE"]) if is_al else float(spec["LV_Strip_Cu_SE"])
    hv_rate = float(spec["LV_Strip_Al_SE"]) if is_al else float(spec["HV_Wire_Cu_SE"])
    ins_rate = float(spec["Insulation_Cost"])

    # Active-part pressboard & paper insulation ~4.5% of total winding conductor weight
    insulation_weight_kg = 0.045 * (lv_weight_kg + hv_weight_kg)

    bom_items = [
        {
            "item": f"CRGO Core Steel ({core_grade})",
            "qty": round(core_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(crgo_rate, 2),
            "cost_inr": round(core_weight_kg * crgo_rate, 0),
        },
        {
            "item": f"LV Winding Conductor ({cond_mat} Strip)",
            "qty": round(lv_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(lv_rate, 2),
            "cost_inr": round(lv_weight_kg * lv_rate, 0),
        },
        {
            "item": f"HV Winding Conductor ({cond_mat} {hv_cond_type})",
            "qty": round(hv_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(hv_rate, 2),
            "cost_inr": round(hv_weight_kg * hv_rate, 0),
        },
        {
            "item": "Winding Insulation & Pressboard (Est.)",
            "qty": round(insulation_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(ins_rate, 2),
            "cost_inr": round(insulation_weight_kg * ins_rate, 0),
        },
    ]
    active_part_cost = sum(x["cost_inr"] for x in bom_items)
    active_part_weight = core_weight_kg + lv_weight_kg + hv_weight_kg + insulation_weight_kg

    return {
        "core": {
            **core,
            "grade": core_grade,
            "limb_pitch_mm": limb_pitch_mm,
            "window_width_mm": window_w_req,
            "window_height_mm": round(final_window_h, 1),
            "weight_kg": round(core_weight_kg, 1),
            "calc_no_load_loss_w": round(calc_nll_w, 1),
        },
        "lv_winding": {
            "conductor": cond_mat,
            "bare_width_mm": round(lv_w_bare, 2),
            "bare_thickness_mm": round(lv_t_bare, 2),
            "insulated_width_mm": round(lv_w_ins, 2),
            "insulated_thickness_mm": round(lv_t_ins, 2),
            "turns": lv_turns,
            "layers": lv_layers,
            "turns_per_layer": turns_per_lv_layer,
            "cooling_ducts": lv_ducts,
            "axial_height_mm": actual_lv_h,
            "radial_build_mm": lv_radial,
            "id_mm": lv_id,
            "od_mm": lv_od,
            "mtl_mm": round(lv_mtl_mm, 1),
            "weight_kg": round(lv_weight_kg, 1),
            "resistance_75c_ohm": round(lv_r_75_ohm, 5),
            "i2r_loss_w": round(lv_i2r_w, 1),
        },
        "hv_winding": {
            "conductor": cond_mat,
            "conductor_type": hv_cond_type,
            "bare_width_mm": round(hv_w_bare, 2),
            "bare_thickness_mm": round(hv_t_bare, 2),
            "insulated_width_mm": round(hv_w_ins, 2),
            "insulated_thickness_mm": round(hv_t_ins, 2),
            "turns": hv_turns,
            "layers": hv_layers,
            "turns_per_layer": turns_per_hv_layer,
            "cooling_ducts": hv_ducts,
            "axial_height_mm": actual_hv_h,
            "radial_build_mm": hv_radial,
            "id_mm": hv_id,
            "od_mm": hv_od,
            "mtl_mm": round(hv_mtl_mm, 1),
            "current_density_a_mm2": round(hv_ph_a / max(hv_area_mm2, 1e-3), 2),
            "weight_kg": round(hv_weight_kg, 1),
            "resistance_75c_ohm": round(hv_r_75_ohm, 4),
            "i2r_loss_w": round(hv_i2r_w, 1),
        },
        "clearances_mm": {
            "core_to_lv": core_to_lv_clr,
            "lv_to_hv": round(lv_hv_gap, 1),
            "phase_to_phase": phase_clr,
            "end_to_yoke": end_clr,
        },
        "verification": {
            "calc_no_load_loss_w": round(calc_nll_w, 1),
            "guaranteed_nll_w": round(guar_nll, 1),
            "nll_deviation_pct": round(nll_dev_pct, 1),
            "calc_load_loss_w": round(calc_ll_w, 1),
            "guaranteed_ll_w": round(guar_ll, 1),
            "ll_deviation_pct": round(ll_dev_pct, 1),
            "calc_pct_r": round(pct_r, 3),
            "calc_pct_x": round(pct_x, 3),
            "calc_pct_z": round(pct_z, 2),
            "target_pct_z": round(guar_z, 2),
            "z_deviation_pct": round(z_dev_pct, 1),
            "status": "PASS" if not checks else "REVIEW",
            "flags": checks,
        },
        "active_part_bom": {
            "items": bom_items,
            "total_active_weight_kg": round(active_part_weight, 1),
            "total_active_material_cost_inr": round(active_part_cost, 0),
        },
    }