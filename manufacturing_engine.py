"""
manufacturing_engine.py — Phase 1 Active-Part Manufacturing & BOM Calculator
for Optimus Prime - Transformer Design Predictor (v4.5).

Converts ML-predicted electrical/geometry parameters into deterministic,
shop-floor-realistic manufacturing specs across all ratings (25 kVA - 100+ MVA)
and vector groups (Dyn11, Dy11y11, YNd11, Dyn1, YNyn0, Dzn0):
  - Stepped cruciform CRGO core packet schedule & weight (area-matched)
  - Impedance-guided physical window height solver (prevents dataset bound blowup)
  - LV winding build: Foil (high-current <= 1.1 kV) or Multi-Parallel / CTC Strip,
    including axially split dual-LV circuits for Dy11y11 / Dzn0
  - HV winding build: Multi-section Crossover Round Wire (>= 11 kV low-A) or
    Multi-Disc Strip coils, sized to the guaranteed Load Loss budget
  - Rogowski-corrected %Z, 75 deg C I2R losses, NLL verification & Active-Part BOM
"""

import math
import re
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
    "M5": 1.05,
    "M6": 1.15,
    "AMST": 1.05,
    "NL-M4": 0.92,
    "CRGO": 0.98,
}
CORE_BUILDING_FACTOR = 1.15          # Mitered corner + clamping loss multiplier
STRAY_LOAD_LOSS_FACTOR = 1.10        # Eddy + stray + lead loss multiplier over DC I2R

_STEP_FILL_FACTOR = {
    5: 0.850,
    7: 0.890,
    9: 0.915,
    11: 0.930,
}


def _parse_vector_group(vg_raw: str) -> dict[str, Any]:
    """Parses HV/LV connections, neutral availability, and dual-LV (Dy11y11) / zigzag flags."""
    vg = str(vg_raw or "Dyn11").strip()
    m_hv = re.match(r"^([DYZ]N?)", vg)
    hv_tok = m_hv.group(1) if m_hv else "D"
    hv_conn = "Delta" if hv_tok.startswith("D") else ("Zigzag" if hv_tok.startswith("Z") else "Star")
    has_hv_neutral = "N" in hv_tok

    rest = vg[len(hv_tok):]
    secs = re.findall(r"([dyz])(n?)(\d+)", rest)
    map_sec = lambda c: "Delta" if c == "d" else ("Zigzag" if c == "z" else "Star")
    lv_conn = map_sec(secs[0][0]) if secs else "Star"
    has_lv_neutral = any(s[1] == "n" for s in secs)
    is_dual_lv = len(secs) >= 2
    is_zigzag_lv = lv_conn == "Zigzag"

    return {
        "vg": vg,
        "hv_conn": hv_conn,
        "lv_conn": lv_conn,
        "has_hv_neutral": has_hv_neutral,
        "has_lv_neutral": has_lv_neutral,
        "is_dual_lv": is_dual_lv,
        "is_zigzag_lv": is_zigzag_lv,
        "lv_circuits": 2 if is_dual_lv else 1,
    }


def _select_step_count(dia_mm: float) -> int:
    if dia_mm < 180.0:
        return 5
    if dia_mm < 300.0:
        return 7
    if dia_mm < 480.0:
        return 9
    return 11


def _build_stepped_core_schedule(
    target_net_area_mm2: float,
    stacking_factor: float,
) -> dict[str, Any]:
    """
    Fits an N-step symmetric cruciform CRGO core inside a circumscribing circle.
    Applies a diameter correction pass so net stepped area matches target_net_area_mm2
    within ~2-3% without inflating core diameter or weight.
    """
    target_gross = target_net_area_mm2 / max(stacking_factor, 0.85)
    approx_dia = math.sqrt((4.0 * target_gross) / (math.pi * 0.88))
    n_steps = _select_step_count(approx_dia)
    fill_est = _STEP_FILL_FACTOR[n_steps]

    dia = max(80.0, round(math.sqrt((4.0 * target_gross) / (math.pi * fill_est)) / 5.0) * 5.0)

    def _make_steps(d_mm: float) -> tuple[list[dict[str, float | int]], float, float]:
        r = d_mm / 2.0
        steps: list[dict[str, float | int]] = []
        prev_y = 0.0
        gross = 0.0
        for k in range(1, n_steps + 1):
            theta = (math.pi / 2.0) * (k / (n_steps + 0.65))
            y_outer = r * math.sin(theta)
            half_t = y_outer - prev_y
            if half_t < 1.0:
                continue
            raw_w = 2.0 * math.sqrt(max(0.0, r * r - y_outer * y_outer))
            slit_w = max(20.0, math.floor(raw_w / 5.0) * 5.0)
            if steps and slit_w >= steps[-1]["slit_width_mm"]:
                slit_w = max(15.0, float(steps[-1]["slit_width_mm"]) - 5.0)
            stack_t = round(2.0 * half_t, 1)
            pkt_area = slit_w * stack_t
            gross += pkt_area
            prev_y = y_outer
            steps.append({
                "step": len(steps) + 1,
                "slit_width_mm": round(slit_w, 1),
                "stack_thickness_mm": stack_t,
                "gross_area_mm2": round(pkt_area, 1),
            })
        return steps, gross, 2.0 * prev_y

    steps, gross_area, total_stack_mm = _make_steps(dia)
    if gross_area > 0 and abs(gross_area - target_gross) / target_gross > 0.03:
        dia = max(80.0, round((dia * math.sqrt(target_gross / gross_area)) / 5.0) * 5.0)
        steps, gross_area, total_stack_mm = _make_steps(dia)

    net_area = gross_area * stacking_factor
    circle_area = math.pi * ((dia / 2.0) ** 2)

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
    """HV winding-to-yoke end clearance (each end) from BIL (IS 2026 / IEC 60076-3)."""
    if bil_kv <= 75:
        return 30.0
    if bil_kv <= 95:
        return 40.0
    if bil_kv <= 170:
        return 55.0
    if bil_kv <= 250:
        return 70.0
    if bil_kv <= 450:
        return 95.0
    return 115.0


def _bil_lv_hv_gap_bounds_mm(bil_kv: float) -> tuple[float, float]:
    """Realistic oil-barrier LV-HV radial clearance band (mm) by BIL tier."""
    if bil_kv <= 75:
        return (12.0, 22.0)
    if bil_kv <= 95:
        return (16.0, 26.0)
    if bil_kv <= 170:
        return (24.0, 36.0)
    if bil_kv <= 250:
        return (28.0, 44.0)
    if bil_kv <= 450:
        return (42.0, 68.0)
    return (55.0, 90.0)


def _phase_clearance_mm(bil_kv: float, lv_hv_gap_mm: float) -> float:
    """Minimum HV-to-HV inter-phase oil clearance."""
    bil_min = (
        15.0 if bil_kv <= 75 else (
            20.0 if bil_kv <= 95 else (
                32.0 if bil_kv <= 170 else (
                    45.0 if bil_kv <= 250 else 75.0
                )
            )
        )
    )
    return max(bil_min, round(min(lv_hv_gap_mm * 0.45, bil_min * 1.4), 1))


def _evaluate_active_part_candidate(
    spec: dict[str, Any],
    hybrid: dict[str, float],
    meta: dict[str, Any],
    core: dict[str, Any],
    vg_info: dict[str, Any],
    target_hw: float,
    lv_hv_gap: float,
) -> dict[str, Any]:
    """Evaluates a complete LV/HV winding, core weight, loss, and %Z candidate for a given window height."""
    rating_kva = float(spec["Rating"])
    freq = float(spec.get("Frequency", 50.0))
    bil_kv = float(spec.get("Standard_BIL", 95.0))
    hv_v_line = float(spec["HV_Line_Voltage"])
    lv_v_line = float(spec["LV_Line_Voltage"])
    cond_mat = str(spec.get("Conductor_Material", "Cu")).strip()
    core_grade = str(spec.get("Core_Grade", "M4")).strip()

    is_al = cond_mat.lower() in ("al", "aluminium", "aluminum")
    cond_density = DENSITY_AL if is_al else DENSITY_CU
    cond_rho_75 = RHO_AL_75C if is_al else RHO_CU_75C

    guar_nll = float(spec["No_Load_Loss"])
    guar_ll = float(spec["Load_Loss"])
    guar_z = float(spec["Target_Pct_Impedance"])

    core_dia = core["circumscribing_dia_mm"]
    net_core_area_mm2 = core["net_core_area_mm2"]
    end_clr = _end_insulation_clearance_mm(bil_kv)

    is_dual_lv = vg_info["is_dual_lv"]
    is_zigzag_lv = vg_info["is_zigzag_lv"]
    split_gap = round(max(30.0, min(55.0, end_clr * 0.75)), 1) if (is_dual_lv or is_zigzag_lv) else 0.0

    target_winding_h = max(180.0, target_hw - 2.0 * end_clr)
    lv_avail_h = max(120.0, (target_winding_h - split_gap) * 0.5) if is_dual_lv else target_winding_h

    # -----------------------------------------------------------------------
    # LV WINDING BUILD (Foil for high-current <=1.1 kV, else Parallel / CTC Strip)
    # -----------------------------------------------------------------------
    lv_turns = int(meta["lv_turns_rounded"])
    lv_ph_a_total = float(meta["lv_phase_current_a"])
    lv_ph_a = lv_ph_a_total / (2.0 if is_dual_lv else 1.0)
    lv_ph_v = lv_v_line if vg_info["lv_conn"] == "Delta" else lv_v_line / math.sqrt(3.0)

    core_to_lv_clr = max(8.0, round(core_dia * 0.035, 1))
    lv_id = round(core_dia + 2.0 * core_to_lv_clr, 1)
    lv_mtl_est_m = math.pi * (lv_id + max(20.0, core_dia * 0.08)) / 1000.0
    lv_len_est_m = lv_turns * lv_mtl_est_m

    # Allocate ~46% of DC Load Loss budget to LV, ~54% to HV, clamped to safe thermal J limits
    lv_dc_budget = (guar_ll / STRAY_LOAD_LOSS_FACTOR) * 0.46
    lv_area_for_loss = (3.0 * vg_info["lv_circuits"] * (lv_ph_a ** 2) * cond_rho_75 * lv_len_est_m) / max(lv_dc_budget, 20.0)
    j_lo, j_hi = (1.05, 2.10) if is_al else (1.70, 3.30)
    lv_req_area = min(lv_ph_a / j_lo, max(lv_ph_a / j_hi, lv_area_for_loss))

    use_lv_foil = (lv_v_line <= 1100.0) and (lv_turns <= 24) and (lv_ph_a >= 350.0)
    if use_lv_foil:
        lv_cond_type = "Foil"
        lv_w_bare = round(lv_avail_h * 0.96, 1)
        lv_t_bare = round(max(0.40, min(2.50, lv_req_area / max(lv_w_bare, 50.0))), 2)
        lv_ins_cover = 0.15
        lv_w_ins = lv_w_bare
        lv_t_ins = round(lv_t_bare + lv_ins_cover, 2)
        lv_layers = lv_turns
        turns_per_lv_layer = 1
        lv_parallel_strands = 1
        lv_ducts = 1 if lv_turns >= 12 else 0
        lv_radial = round(lv_turns * lv_t_ins + lv_ducts * 4.0 + 1.5, 2)
        actual_lv_h = round((2.0 * lv_w_bare + split_gap) if is_dual_lv else lv_w_bare, 1)
        lv_area_actual = lv_w_bare * lv_t_bare
    else:
        max_t = 3.8 if core_dia < 320 else 4.5
        max_w = 14.0 if core_dia < 320 else 16.0
        lv_ins_cover = 0.45 if lv_v_line <= 1100 else 0.70

        best = None
        for layers in (1, 2, 3, 4, 6):
            tpl = max(1, math.ceil(lv_turns / layers))
            pitch_avail = lv_avail_h / (tpl + 1)
            for n_ax in (1, 2, 3, 4, 6, 8):
                w_bare = min(max_w, pitch_avail / n_ax - lv_ins_cover)
                if w_bare < 4.0:
                    continue
                t_tot = lv_req_area / (n_ax * w_bare * 0.985)
                n_rad = max(1, math.ceil(t_tot / max_t))
                t_bare = t_tot / n_rad
                if t_bare < 1.2 or n_rad > 6:
                    continue
                rad_build = (
                    layers * (n_rad * (t_bare + lv_ins_cover))
                    + max(0, layers - 1) * 0.30
                    + (4.0 if layers >= 3 else 0.0)
                )
                sec_h = (tpl + 1) * n_ax * (w_bare + lv_ins_cover)
                score = abs(sec_h - lv_avail_h * 0.94) + rad_build * 1.2
                if best is None or score < best[0]:
                    best = (
                        score, layers, tpl, n_ax, n_rad,
                        round(w_bare, 2), round(t_bare, 2), round(sec_h, 1), round(rad_build, 2),
                    )

        if best is None:
            layers = 2
            tpl = max(1, math.ceil(lv_turns / 2))
            n_ax = max(1, min(8, int(lv_avail_h / ((tpl + 1) * 10.0))))
            w_bare = round(min(max_w, max(5.0, lv_avail_h / ((tpl + 1) * n_ax) - lv_ins_cover)), 2)
            n_rad = max(1, math.ceil(lv_req_area / (n_ax * w_bare * max_t * 0.985)))
            t_bare = round(max(1.4, lv_req_area / (n_ax * n_rad * w_bare * 0.985)), 2)
            sec_h = round((tpl + 1) * n_ax * (w_bare + lv_ins_cover), 1)
            rad_build = round(layers * n_rad * (t_bare + lv_ins_cover) + 1.0, 2)
        else:
            _, layers, tpl, n_ax, n_rad, w_bare, t_bare, sec_h, rad_build = best

        lv_parallel_strands = n_ax * n_rad
        lv_cond_type = (
            "CTC / Multi-Strip" if lv_parallel_strands >= 8
            else ("Parallel Strip" if lv_parallel_strands > 1 else "Strip")
        )
        lv_w_bare, lv_t_bare = w_bare, t_bare
        lv_w_ins = round(w_bare + lv_ins_cover, 2)
        lv_t_ins = round(t_bare + lv_ins_cover, 2)
        lv_layers = layers
        turns_per_lv_layer = tpl
        lv_ducts = 1 if lv_layers >= 3 else 0
        lv_radial = rad_build
        actual_lv_h = round((2.0 * sec_h + split_gap) if is_dual_lv else sec_h, 1)
        lv_area_actual = lv_parallel_strands * lv_w_bare * lv_t_bare * 0.985

    lv_od = round(lv_id + 2.0 * lv_radial, 1)
    lv_mtl_mm = math.pi * 0.5 * (lv_id + lv_od)
    lv_len_1ph_m = (lv_turns * lv_mtl_mm) / 1000.0
    lv_weight_kg = 3.0 * vg_info["lv_circuits"] * lv_len_1ph_m * (lv_area_actual * 1e-6) * cond_density
    lv_r_75_ohm = cond_rho_75 * lv_len_1ph_m / max(lv_area_actual, 1e-3)
    lv_i2r_w = 3.0 * vg_info["lv_circuits"] * (lv_ph_a ** 2) * lv_r_75_ohm

    # -----------------------------------------------------------------------
    # HV WINDING BUILD (Crossover Round Wire or Multi-Disc Strip)
    # -----------------------------------------------------------------------
    hv_turns = int(meta["hv_turns_derived"])
    hv_ph_a = float(meta["hv_phase_current_a"])
    hv_id = round(lv_od + 2.0 * lv_hv_gap, 1)
    hv_mtl_est_m = math.pi * (hv_id + max(25.0, core_dia * 0.12)) / 1000.0
    hv_len_est_m = hv_turns * hv_mtl_est_m

    rem_dc_w = max(guar_ll / STRAY_LOAD_LOSS_FACTOR - lv_i2r_w, guar_ll * 0.35)
    hv_area_for_loss = (3.0 * (hv_ph_a ** 2) * cond_rho_75 * hv_len_est_m) / max(rem_dc_w, 30.0)
    hv_req_area = min(hv_ph_a / (0.90 if is_al else 1.35), max(hv_ph_a / j_hi, hv_area_for_loss))

    hv_axial_target = max(actual_lv_h, target_winding_h * 0.96)
    if hv_ph_a <= 22.0 and hv_req_area <= 14.0:
        hv_cond_type = "Crossover Round Wire" if hv_v_line >= 11000 else "Round Wire"
        hv_wire_dia = round(math.sqrt(4.0 * hv_req_area / math.pi), 2)
        hv_w_bare = hv_wire_dia
        hv_t_bare = hv_wire_dia
        hv_area_mm2 = math.pi * (hv_wire_dia ** 2) / 4.0
        hv_ins_cover = 0.22 if bil_kv <= 95 else 0.34
        hv_w_ins = round(hv_wire_dia + hv_ins_cover, 2)
        hv_t_ins = hv_w_ins

        n_sec = max(6, min(12, int(round(hv_axial_target / 65.0))))
        sec_gap = 4.5
        sec_h = max(25.0, (hv_axial_target - (n_sec - 1) * sec_gap) / n_sec)
        tpl_sec = max(1, int(sec_h // hv_w_ins))
        hv_layers = max(1, math.ceil(math.ceil(hv_turns / n_sec) / tpl_sec))
        turns_per_hv_layer = tpl_sec * n_sec
        actual_hv_h = round(n_sec * (tpl_sec * hv_w_ins) + (n_sec - 1) * sec_gap, 1)
        hv_ducts = 0
        hv_radial = round(hv_layers * hv_t_ins + max(0, hv_layers - 1) * 0.18 + 1.5, 2)
        hv_build_note = f"{n_sec} crossover coils x {hv_layers}L"
    else:
        hv_cond_type = "Disc Strip"
        hv_ins_cover = 0.45 if bil_kv <= 170 else 0.70
        disc_duct = 3.5 if bil_kv <= 200 else 4.5
        w_bare = round(min(14.0, max(6.0, math.sqrt(hv_req_area * 3.0))), 2)
        n_par_hv = max(1, math.ceil(hv_req_area / (w_bare * 4.5 * 0.985)))
        t_bare = round(max(1.4, min(4.5, hv_req_area / (n_par_hv * w_bare * 0.985))), 2)
        hv_w_bare, hv_t_bare = w_bare, t_bare
        hv_w_ins = round(w_bare + hv_ins_cover, 2)
        hv_t_ins = round(t_bare + hv_ins_cover, 2)
        hv_area_mm2 = n_par_hv * w_bare * t_bare * 0.985

        n_discs = max(20, min(120, int(hv_axial_target // (hv_w_ins + disc_duct))))
        turns_per_disc = max(1, math.ceil(hv_turns / n_discs))
        hv_layers = turns_per_disc
        turns_per_hv_layer = n_discs
        actual_hv_h = round(n_discs * hv_w_ins + (n_discs - 1) * disc_duct, 1)
        hv_ducts = 0
        hv_radial = round(turns_per_disc * (n_par_hv * hv_t_ins) + 2.5, 2)
        hv_build_note = f"{n_discs} discs x {turns_per_disc}T ({n_par_hv}P)"

    hv_od = round(hv_id + 2.0 * hv_radial, 1)
    hv_mtl_mm = math.pi * 0.5 * (hv_id + hv_od)
    hv_len_1ph_m = (hv_turns * hv_mtl_mm) / 1000.0
    hv_weight_kg = 3.0 * hv_len_1ph_m * (hv_area_mm2 * 1e-6) * cond_density
    hv_r_75_ohm = cond_rho_75 * hv_len_1ph_m / max(hv_area_mm2, 1e-3)
    hv_i2r_w = 3.0 * (hv_ph_a ** 2) * hv_r_75_ohm

    # -----------------------------------------------------------------------
    # CORE WEIGHT, NO-LOAD LOSS, LOAD LOSS & ROGOWSKI-CORRECTED %Z
    # -----------------------------------------------------------------------
    phase_clr = _phase_clearance_mm(bil_kv, lv_hv_gap)
    limb_pitch_mm = round(hv_od + phase_clr, 1)
    window_w_req = round(limb_pitch_mm - core_dia, 1)
    window_h_req = round(max(actual_lv_h, actual_hv_h) + 2.0 * end_clr, 1)
    final_window_h = max(target_hw, window_h_req)

    total_core_path_m = (3.0 * final_window_h + 4.0 * limb_pitch_mm + 1.5 * core_dia) / 1000.0
    core_weight_kg = (net_core_area_mm2 * 1e-6) * total_core_path_m * DENSITY_CRGO

    b_op = float(hybrid["Flux_Density"])
    base_w_kg = CORE_SPECIFIC_LOSS_17T_50HZ.get(core_grade, 0.95)
    spec_loss_w_kg = base_w_kg * ((b_op / 1.7) ** 2) * ((freq / 50.0) ** 1.3) * CORE_BUILDING_FACTOR
    calc_nll_w = core_weight_kg * spec_loss_w_kg

    calc_ll_w = (lv_i2r_w + hv_i2r_w) * STRAY_LOAD_LOSS_FACTOR
    pct_r = (calc_ll_w / (rating_kva * 1000.0)) * 100.0

    h_mean_m = max(0.1, 0.5 * (actual_lv_h + actual_hv_h) / 1000.0)
    g_m = lv_hv_gap / 1000.0
    t_lv_m = lv_radial / 1000.0
    t_hv_m = hv_radial / 1000.0
    mtl_mean_m = 0.5 * (lv_mtl_mm + hv_mtl_mm) / 1000.0
    k_rogowski = max(0.70, 1.0 - (g_m + t_lv_m + t_hv_m) / (math.pi * h_mean_m))
    h_eff_m = h_mean_m / k_rogowski

    pct_x = (
        (2.0 * math.pi * freq * MU_0 * lv_ph_a_total * (lv_turns ** 2) * mtl_mean_m * (g_m + (t_lv_m + t_hv_m) / 3.0))
        / max(lv_ph_v * h_eff_m, 1e-6)
    ) * 100.0
    pct_z = math.sqrt(pct_r ** 2 + pct_x ** 2)

    nll_dev_pct = (calc_nll_w - guar_nll) / max(guar_nll, 1.0) * 100.0
    ll_dev_pct = (calc_ll_w - guar_ll) / max(guar_ll, 1.0) * 100.0
    z_dev_pct = (pct_z - guar_z) / max(guar_z, 0.1) * 100.0

    return {
        "final_window_h": round(final_window_h, 1),
        "window_w_req": window_w_req,
        "limb_pitch_mm": limb_pitch_mm,
        "core_weight_kg": core_weight_kg,
        "calc_nll_w": calc_nll_w,
        "calc_ll_w": calc_ll_w,
        "pct_r": pct_r,
        "pct_x": pct_x,
        "pct_z": pct_z,
        "nll_dev_pct": nll_dev_pct,
        "ll_dev_pct": ll_dev_pct,
        "z_dev_pct": z_dev_pct,
        "core_to_lv_clr": core_to_lv_clr,
        "lv_hv_gap": lv_hv_gap,
        "phase_clr": phase_clr,
        "end_clr": end_clr,
        "lv_winding": {
            "conductor": cond_mat,
            "conductor_type": lv_cond_type,
            "parallel_strands": lv_parallel_strands,
            "circuits": vg_info["lv_circuits"],
            "bare_width_mm": lv_w_bare,
            "bare_thickness_mm": lv_t_bare,
            "insulated_width_mm": lv_w_ins,
            "insulated_thickness_mm": lv_t_ins,
            "turns": lv_turns,
            "layers": lv_layers,
            "turns_per_layer": turns_per_lv_layer,
            "cooling_ducts": lv_ducts,
            "axial_height_mm": actual_lv_h,
            "radial_build_mm": lv_radial,
            "id_mm": lv_id,
            "od_mm": lv_od,
            "mtl_mm": round(lv_mtl_mm, 1),
            "current_density_a_mm2": round(lv_ph_a / max(lv_area_actual, 1e-3), 2),
            "weight_kg": round(lv_weight_kg, 1),
            "resistance_75c_ohm": round(lv_r_75_ohm, 5),
            "i2r_loss_w": round(lv_i2r_w, 1),
        },
        "hv_winding": {
            "conductor": cond_mat,
            "conductor_type": hv_cond_type,
            "build_note": hv_build_note,
            "bare_width_mm": hv_w_bare,
            "bare_thickness_mm": hv_t_bare,
            "insulated_width_mm": hv_w_ins,
            "insulated_thickness_mm": hv_t_ins,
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
    }


def compute_active_part_manufacturing(
    spec: dict[str, Any],
    hybrid: dict[str, float],
    meta: dict[str, Any],
) -> dict[str, Any]:
    """
    Computes stepped core schedule, shop-floor-realistic LV/HV winding build,
    impedance & loss verification, and active-part BOM across all ratings & vector groups.
    """
    bil_kv = float(spec.get("Standard_BIL", 95.0))
    cond_mat = str(spec.get("Conductor_Material", "Cu")).strip()
    core_grade = str(spec.get("Core_Grade", "M4")).strip()
    stacking_factor = float(meta.get("stacking_factor", 0.95))
    is_al = cond_mat.lower() in ("al", "aluminium", "aluminum")

    vg_info = _parse_vector_group(spec.get("Vector_Group", "Dyn11"))
    core = _build_stepped_core_schedule(float(meta["core_area_mm2"]), stacking_factor)
    core_dia = core["circumscribing_dia_mm"]

    gap_lo, gap_hi = _bil_lv_hv_gap_bounds_mm(bil_kv)
    pred_gap = float(hybrid["LV_to_HV_Gap"])
    base_gap = round(min(max(pred_gap, gap_lo), gap_hi), 1)
    gap_candidates = sorted({gap_lo, base_gap, round(0.5 * (gap_lo + gap_hi), 1)})

    guar_z = float(spec["Target_Pct_Impedance"])
    best_score = None
    best = None

    # Search physically realistic window height ratios (2.2x to 3.4x core_dia)
    # and BIL-compliant LV-HV gaps to satisfy target %Z without bloating core weight
    for hw_ratio in (2.2, 2.5, 2.8, 3.1, 3.4):
        target_hw = round(core_dia * hw_ratio, 1)
        for g_cand in gap_candidates:
            cand = _evaluate_active_part_candidate(spec, hybrid, meta, core, vg_info, target_hw, g_cand)
            z_err = abs(cand["pct_z"] - guar_z) / max(guar_z, 0.1)
            nll_pen = 0.25 * max(0.0, cand["nll_dev_pct"] / 100.0)
            ll_pen = 0.25 * max(0.0, cand["ll_dev_pct"] / 100.0)
            gap_pen = 0.05 * abs(g_cand - base_gap) / max(base_gap, 10.0)
            score = z_err + nll_pen + ll_pen + gap_pen
            if best_score is None or score < best_score:
                best_score = score
                best = cand

    assert best is not None
    lv_w = best["lv_winding"]
    hv_w = best["hv_winding"]
    core_weight_kg = best["core_weight_kg"]
    calc_nll_w = best["calc_nll_w"]
    calc_ll_w = best["calc_ll_w"]
    guar_nll = float(spec["No_Load_Loss"])
    guar_ll = float(spec["Load_Loss"])

    checks: list[str] = []
    if best["nll_dev_pct"] > 15.0:
        checks.append(f"Calculated NLL ({calc_nll_w:.0f} W) exceeds guarantee ({guar_nll:.0f} W) by {best['nll_dev_pct']:+.1f}%")
    if best["ll_dev_pct"] > 15.0:
        checks.append(f"Calculated Load Loss ({calc_ll_w:.0f} W) exceeds guarantee ({guar_ll:.0f} W) by {best['ll_dev_pct']:+.1f}%")
    if abs(best["z_dev_pct"]) > 10.0:
        checks.append(f"Calculated %Z ({best['pct_z']:.2f}%) deviates from target ({guar_z:.2f}%) by {best['z_dev_pct']:+.1f}% (IS 2026 tol: +/-10%)")

    win_w_max = float(spec.get("Window_Width_max") or 0.0)
    if win_w_max > 0 and best["window_w_req"] > win_w_max * 1.10:
        checks.append(f"Required window width ({best['window_w_req']:.0f} mm) exceeds input Window_Width_max ({win_w_max:.0f} mm)")

    # Active-Part Bill of Materials (BOM)
    crgo_rate = float(spec["AMTSA1"])
    lv_rate = float(spec["LV_Strip_Al_SE"]) if is_al else float(spec["LV_Strip_Cu_SE"])
    hv_rate = float(spec["LV_Strip_Al_SE"]) if is_al else float(spec["HV_Wire_Cu_SE"])
    ins_rate = float(spec["Insulation_Cost"])

    lv_wt = float(lv_w["weight_kg"])
    hv_wt = float(hv_w["weight_kg"])
    insulation_weight_kg = 0.045 * (lv_wt + hv_wt)

    lv_label_suffix = f"{lv_w['conductor_type']}" + (f" x2" if vg_info["is_dual_lv"] else "")
    bom_items = [
        {
            "item": f"CRGO Core Steel ({core_grade})",
            "qty": round(core_weight_kg, 1),
            "unit": "kg",
            "rate_inr": round(crgo_rate, 2),
            "cost_inr": round(core_weight_kg * crgo_rate, 0),
        },
        {
            "item": f"LV Winding Conductor ({cond_mat} {lv_label_suffix})",
            "qty": round(lv_wt, 1),
            "unit": "kg",
            "rate_inr": round(lv_rate, 2),
            "cost_inr": round(lv_wt * lv_rate, 0),
        },
        {
            "item": f"HV Winding Conductor ({cond_mat} {hv_w['conductor_type']})",
            "qty": round(hv_wt, 1),
            "unit": "kg",
            "rate_inr": round(hv_rate, 2),
            "cost_inr": round(hv_wt * hv_rate, 0),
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
    active_part_weight = core_weight_kg + lv_wt + hv_wt + insulation_weight_kg

    return {
        "core": {
            **core,
            "grade": core_grade,
            "limb_pitch_mm": best["limb_pitch_mm"],
            "window_width_mm": best["window_w_req"],
            "window_height_mm": best["final_window_h"],
            "weight_kg": round(core_weight_kg, 1),
            "calc_no_load_loss_w": round(calc_nll_w, 1),
        },
        "lv_winding": lv_w,
        "hv_winding": hv_w,
        "clearances_mm": {
            "core_to_lv": best["core_to_lv_clr"],
            "lv_to_hv": best["lv_hv_gap"],
            "phase_to_phase": best["phase_clr"],
            "end_to_yoke": best["end_clr"],
        },
        "verification": {
            "calc_no_load_loss_w": round(calc_nll_w, 1),
            "guaranteed_nll_w": round(guar_nll, 1),
            "nll_deviation_pct": round(best["nll_dev_pct"], 1),
            "calc_load_loss_w": round(calc_ll_w, 1),
            "guaranteed_ll_w": round(guar_ll, 1),
            "ll_deviation_pct": round(best["ll_dev_pct"], 1),
            "calc_pct_r": round(best["pct_r"], 3),
            "calc_pct_x": round(best["pct_x"], 3),
            "calc_pct_z": round(best["pct_z"], 2),
            "target_pct_z": round(guar_z, 2),
            "z_deviation_pct": round(best["z_dev_pct"], 1),
            "status": "PASS" if not checks else "REVIEW",
            "flags": checks,
        },
        "active_part_bom": {
            "items": bom_items,
            "total_active_weight_kg": round(active_part_weight, 1),
            "total_active_material_cost_inr": round(active_part_cost, 0),
        },
    }
