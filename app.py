"""
app.py — FastAPI web service for Optimus Prime - Transformer Design Predictor (v4.4).

Supports both:
  - v4.4 Decoupled Architecture (31 Geo + 9 Cost-Only features; 287d Geo-XGB / 296d Cost-XGB)
  - v4.2 / v4.3 Legacy Coupled Architecture (40 shared features; 296d XGB)

Endpoints:
  GET/HEAD /            -> HTML frontend (templates/index.html)
  GET/HEAD /viewer3d    -> Interactive 3D CAD viewer (templates/viewer3d.html)
  GET      /health      -> Startup status, architecture & loaded schema diagnostics
  GET      /priors      -> Dataset-verified presets & rating-curve anchors
  GET      /defaults    -> Log-interpolated geometry bounds for any kVA
  POST     /predict     -> Hybrid MLP + XGBoost prediction + derived engineering sheet fields
  POST     /export-pdf      -> Generates & downloads the 3-page A4 Transformer Design Sheet & BOM PDF
  POST     /export-dxf      -> Generates & downloads the AutoCAD GA & CNC Tank Cutout DXF
  POST     /export-dxf-full -> Runs ML + Phase 1 + Phase 2 and downloads the fabrication DXF
"""

import json
import math
import os
import re
import sys
import threading
import warnings
from contextlib import asynccontextmanager
from io import BytesIO
from typing import Any, Optional

import joblib
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import uvicorn
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse, StreamingResponse
from dxf_export import build_transformer_dxf
from manufacturing_engine import compute_active_part_manufacturing
from pdf_report import BRAND_TITLE, build_design_sheet_pdf
from thermal_tank_engine import compute_thermal_and_tank
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

warnings.filterwarnings("ignore")
torch.set_num_threads(1)

# ---------------------------------------------------------------------------
# CUSTOM TRAINING CALLABLES (REQUIRED TO UNPICKLE xgb_models.pkl ON UVICORN)
# ---------------------------------------------------------------------------

UNDER_PREDICT_PENALTY = 5.0
OVER_PREDICT_PENALTY = 1.0


def asymmetric_cost_objective(y_true: np.ndarray, y_pred: np.ndarray):
    residual = y_pred - y_true
    grad = np.where(residual < 0, UNDER_PREDICT_PENALTY * residual, OVER_PREDICT_PENALTY * residual)
    hess = np.where(
        residual < 0,
        UNDER_PREDICT_PENALTY * np.ones_like(residual),
        OVER_PREDICT_PENALTY * np.ones_like(residual),
    )
    return grad, hess


def asymmetric_cost_metric(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    residual = y_pred - y_true
    weights = np.where(residual < 0, UNDER_PREDICT_PENALTY, OVER_PREDICT_PENALTY)
    return float(np.mean(0.5 * weights * (residual ** 2)))


def _register_main_stubs() -> None:
    main_mod = sys.modules.get("__main__")
    if main_mod is not None:
        if not hasattr(main_mod, "asymmetric_cost_objective"):
            setattr(main_mod, "asymmetric_cost_objective", asymmetric_cost_objective)
        if not hasattr(main_mod, "asymmetric_cost_metric"):
            setattr(main_mod, "asymmetric_cost_metric", asymmetric_cost_metric)


# ---------------------------------------------------------------------------
# PATHS & SCHEMA CONSTANTS (EXACT MATCH TO train.py v4.4)
# ---------------------------------------------------------------------------

ARTIFACT_DIR = os.environ.get("ARTIFACT_DIR", "artifacts")
_BASE_DIR = os.path.dirname(os.path.abspath(__file__))
_HTML_FILE = os.path.join(_BASE_DIR, "templates", "index.html")
_VIEWER_FILE = os.path.join(_BASE_DIR, "templates", "viewer3d.html")

CORE_STACKING_FACTOR = 0.95

CATEGORICAL_COLS = [
    "Frequency",
    "Vector_Group",
    "Cooling_Type",
    "Conductor_Material",
    "Core_Grade",
]

COST_ONLY_COLS = [
    "AMTSA1",
    "LV_Strip_Al_SE",
    "LV_Strip_Cu_SE",
    "HV_Wire_Cu_SE",
    "Oil_Cost",
    "MS_Cost",
    "PS_Radiator_Cost",
    "Insulation_Cost",
    "Other_Material_Cost",
]

_DOMAIN_FALLBACKS = {
    "Cooling_Type": {
        "KNAN": "ONAN", "KNAF": "ONAF", "OFWF": "OFAF", "ODWF": "ODAF",
        "AN": "ONAN", "AF": "ONAF",
    },
    "Core_Grade": {
        "NL-M4": "M4", "M3": "M4", "MOH": "Hi-B", "23ZH90": "ZDKH",
        "27ZH95": "ZDKH", "CRGO": "M4",
    },
    "Vector_Group": {
        "Dy11y11": "Dyn11", "Dy11": "Dyn11", "Dyn5": "Dyn11",
        "Yd11": "YNd11", "Yd1": "YNd11", "Yy0": "YNyn0", "Dz0": "Dzn0",
    },
    "Conductor_Material": {
        "Copper": "Cu", "Aluminium": "Al", "Aluminum": "Al",
    },
    "Frequency": {"50.0": "50", "60.0": "60"},
}

_DISPLAY_COLS = [
    "Total_Cost",
    "Core_Width",
    "Flux_Density",
    "LV_Turns",
    "LV_Width_Dia",
    "LV_Thickness",
    "HV_Width_Dia",
    "LV_to_HV_Gap",
    "LV_Edge_Strip",
]

TARGET_UNITS = {
    "Total_Cost":    "INR",
    "Core_Width":    "mm",
    "Flux_Density":  "T",
    "LV_Turns":      "turns",
    "LV_Width_Dia":  "mm",
    "LV_Thickness":  "mm",
    "HV_Width_Dia":  "mm",
    "LV_to_HV_Gap":  "mm",
    "LV_Edge_Strip": "mm",
}

_RATIO_TO_PHYSICAL = {
    "Core_Width_Ratio":   "Core_Width",
    "LV_to_HV_Gap_Ratio": "LV_to_HV_Gap",
    "LV_Width_Dia_Ratio": "LV_Width_Dia",
}

_GLOBAL_TYPICAL = {
    "Total_Cost":    (409_721, 56_435_784),
    "Core_Width":    (218,     1245),
    "Flux_Density":  (1.40,    1.70),
    "LV_Turns":      (2,       116),
    "LV_Width_Dia":  (14,      216),
    "LV_Thickness":  (2.7,     20.0),
    "HV_Width_Dia":  (5.0,     172),
    "LV_to_HV_Gap":  (25,      393),
    "LV_Edge_Strip": (3.8,     10.2),
}


# ---------------------------------------------------------------------------
# INDIAN CURRENCY FORMATTING HELPERS
# ---------------------------------------------------------------------------

def _format_inr(amount: float) -> str:
    n = int(round(amount))
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) <= 3:
        return f"{sign}₹ {s}"
    last3, rest = s[-3:], s[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return f"{sign}₹ {','.join(reversed(groups))},{last3}"


def _format_lakhs_crores(amount: float, short: bool = False) -> str:
    sign = "-" if amount < 0 else ""
    abs_val = abs(amount)
    if abs_val >= 1e7:
        val = abs_val / 1e7
        unit = "Cr" if short else ("Crore" if round(val, 2) == 1.0 else "Crores")
        return f"{sign}₹ {val:.2f} {unit}"
    if abs_val >= 1e5:
        val = abs_val / 1e5
        unit = "L" if short else ("Lakh" if round(val, 2) == 1.0 else "Lakhs")
        return f"{sign}₹ {val:.2f} {unit}"
    return _format_inr(amount)


# ---------------------------------------------------------------------------
# MLP ARCHITECTURES (v4.4 DECOUPLED + v4.2/v4.3 LEGACY)
# ---------------------------------------------------------------------------

class LegacyTransformerMLP(nn.Module):
    """Coupled MLP for v4.2 / v4.3 checkpoints."""
    def __init__(self, n_in: int, n_out: int, hidden: list[int], dropout: float = 0.15):
        super().__init__()
        self.input_bn = nn.BatchNorm1d(n_in)
        layers, in_dim = [], n_in
        for i, h in enumerate(hidden):
            layers += [
                nn.Linear(in_dim, h),
                nn.BatchNorm1d(h),
                nn.GELU(),
                nn.Dropout(dropout if i < len(hidden) // 2 else dropout * 0.67),
            ]
            in_dim = h
        self.final_dropout = layers.pop()
        self.shared_body = nn.Sequential(*layers)
        self.output_head = nn.Linear(in_dim, n_out)

    def forward(self, x: torch.Tensor):
        x = self.input_bn(x)
        hidden_features = self.shared_body(x)
        x = self.final_dropout(hidden_features)
        predictions = self.output_head(x)
        return predictions, hidden_features


class DecoupledTransformerMLP(nn.Module):
    """
    Decoupled MLP (v4.4):
      - geo_body : X[:, geo_idx] (31) -> hidden (256) -> geo_head (7 physical targets)
      - cost_head: [geo_hidden (256) || X[:, cost_idx] (9)] -> 128 -> 1 (Total_Cost)
    """
    def __init__(
        self,
        n_out: int,
        hidden: list[int],
        geo_indices: list[int],
        cost_indices: list[int],
        dropout: float = 0.15,
    ):
        super().__init__()
        self.register_buffer("geo_idx", torch.tensor(geo_indices, dtype=torch.long))
        self.register_buffer("cost_idx", torch.tensor(cost_indices, dtype=torch.long))

        n_geo = len(geo_indices)
        n_cost = len(cost_indices)

        self.geo_bn = nn.BatchNorm1d(n_geo)
        layers, in_dim = [], n_geo
        for i, h in enumerate(hidden):
            layers += [
                nn.Linear(in_dim, h),
                nn.BatchNorm1d(h),
                nn.GELU(),
                nn.Dropout(dropout if i < len(hidden) // 2 else dropout * 0.67),
            ]
            in_dim = h

        self.geo_dropout = layers.pop()
        self.geo_body = nn.Sequential(*layers)
        self.geo_head = nn.Linear(in_dim, n_out - 1)

        self.cost_bn = nn.BatchNorm1d(n_cost)
        self.cost_head = nn.Sequential(
            nn.Linear(in_dim + n_cost, 128),
            nn.BatchNorm1d(128),
            nn.GELU(),
            nn.Dropout(dropout * 0.5),
            nn.Linear(128, 1),
        )

    def forward(self, x: torch.Tensor):
        x_geo = x.index_select(1, self.geo_idx)
        x_cost = x.index_select(1, self.cost_idx)

        geo_hidden = self.geo_body(self.geo_bn(x_geo))
        geo_preds = self.geo_head(self.geo_dropout(geo_hidden))

        cost_in = torch.cat([geo_hidden, self.cost_bn(x_cost)], dim=1)
        cost_pred = self.cost_head(cost_in)

        predictions = torch.cat([cost_pred, geo_preds], dim=1)
        return predictions, geo_hidden


# ---------------------------------------------------------------------------
# PRIORS INTERPOLATION (input_priors.json)
# ---------------------------------------------------------------------------

def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def interpolate_priors(rating_kva: float, rating_curve: list[dict]) -> Optional[dict[str, Any]]:
    if not rating_curve:
        return None
    curve = sorted(rating_curve, key=lambda x: x["rating_kva"])
    r = max(1.0, float(rating_kva))

    if r <= curve[0]["rating_kva"]:
        lo = hi = curve[0]
        t = 0.0
    elif r >= curve[-1]["rating_kva"]:
        lo = hi = curve[-1]
        t = 0.0
    else:
        lo, hi = curve[0], curve[-1]
        for i in range(len(curve) - 1):
            if curve[i]["rating_kva"] <= r <= curve[i + 1]["rating_kva"]:
                lo, hi = curve[i], curve[i + 1]
                break
        denom = math.log(hi["rating_kva"]) - math.log(lo["rating_kva"])
        t = (math.log(r) - math.log(lo["rating_kva"])) / denom if denom > 0 else 0.0

    medians = {
        k: round(_lerp(float(v_lo), float(hi.get("medians", {}).get(k, v_lo)), t), 2)
        for k, v_lo in lo.get("medians", {}).items()
    }
    input_p5_p95 = {
        k: [
            round(_lerp(float(p[0]), float(hi.get("input_p5_p95", {}).get(k, p)[0]), t), 2),
            round(_lerp(float(p[1]), float(hi.get("input_p5_p95", {}).get(k, p)[1]), t), 2),
        ]
        for k, p in lo.get("input_p5_p95", {}).items()
    }
    output_p5_p95 = {
        k: [
            round(_lerp(float(p[0]), float(hi.get("output_p5_p95", {}).get(k, p)[0]), t), 3),
            round(_lerp(float(p[1]), float(hi.get("output_p5_p95", {}).get(k, p)[1]), t), 3),
        ]
        for k, p in lo.get("output_p5_p95", {}).items()
    }

    return {
        "rating_kva": rating_kva,
        "bracket_kva": [lo["rating_kva"], hi["rating_kva"]],
        "medians": medians,
        "input_p5_p95": input_p5_p95,
        "output_p5_p95": output_p5_p95,
    }


# ---------------------------------------------------------------------------
# PHYSICS & FEATURE ENGINEERING (EXACT PARITY WITH train.py v4.4)
# ---------------------------------------------------------------------------

def _parse_frequency(series_or_val):
    if isinstance(series_or_val, pd.Series):
        return series_or_val.apply(
            lambda x: float(str(x).strip()) if str(x).strip().replace(".", "", 1).isdigit() else 50.0
        ).values.astype(np.float64)
    s = str(series_or_val).strip()
    return float(s) if s.replace(".", "", 1).isdigit() else 50.0


def _is_lv_delta(vector_group) -> np.ndarray:
    arr = np.atleast_1d(np.asarray(vector_group, dtype=object))
    out = np.zeros(len(arr), dtype=bool)
    for i, vg in enumerate(arr):
        s = str(vg).strip()
        if s.lower() == "delta":
            out[i] = True
        elif len(s) > 1:
            out[i] = "d" in s[1:]
        else:
            out[i] = False
    return out


def _parse_connections(vector_group: str) -> tuple[str, str]:
    s = str(vector_group).strip()
    hv = "Delta" if s.startswith("D") else ("Zigzag" if s.startswith("Z") else "Star")
    rest = s[1:]
    lv = "Delta" if "d" in rest else ("Zigzag" if "z" in rest else "Star")
    return hv, lv


def _lv_phase_voltage(lv_line_voltage_v, vector_group):
    scalar_in = np.ndim(lv_line_voltage_v) == 0 and np.ndim(vector_group) == 0
    v_line = np.asarray(lv_line_voltage_v, dtype=np.float64)
    is_delta = _is_lv_delta(vector_group)
    if scalar_in:
        return float(v_line if is_delta[0] else v_line / np.sqrt(3.0))
    return np.where(is_delta, v_line, v_line / np.sqrt(3.0))


def _derive_lv_turns(
    core_width_mm,
    flux_density_t,
    lv_voltage_v,
    frequency_hz,
    vector_group,
    stacking_factor: float = CORE_STACKING_FACTOR,
):
    scalar_in = np.ndim(core_width_mm) == 0
    v_phase = _lv_phase_voltage(lv_voltage_v, vector_group)
    core_area_m2 = (np.asarray(core_width_mm, dtype=np.float64) ** 2) * stacking_factor / 1e6
    denom = (
        4.44
        * np.asarray(frequency_hz, dtype=np.float64)
        * np.asarray(flux_density_t, dtype=np.float64)
        * np.maximum(core_area_m2, 1e-9)
    )
    n_turns = np.maximum(1.0, np.asarray(v_phase, dtype=np.float64) / np.maximum(denom, 1e-9))
    return float(n_turns) if scalar_in else n_turns


def add_engineered_features(
    df: pd.DataFrame,
    stacking_factor: float = CORE_STACKING_FACTOR,
    std_cd_al: float = 2.0,
    std_cd_cu: float = 3.0,
) -> pd.DataFrame:
    df = df.copy()

    if "LV_Strip_Al_SE" not in df.columns or df["LV_Strip_Al_SE"].isna().any():
        df["LV_Strip_Al_SE"] = df["LV_Strip_Cu_SE"] * 0.55

    for col in CATEGORICAL_COLS:
        if col in df.columns:
            df[col] = df[col].apply(
                lambda x: str(int(x)) if isinstance(x, (float, np.floating)) and float(x).is_integer() else str(x).strip()
            )

    df["log_Rating"] = np.log(df["Rating"].clip(lower=1.0))
    df["Rating_cbrt"] = np.cbrt(df["Rating"])
    df["kVA_per_HV_kV"] = df["Rating"] / (df["HV_Line_Voltage"] / 1000.0).clip(lower=0.1)
    df["volt_ratio"] = df["LV_Line_Voltage"] / df["HV_Line_Voltage"].clip(lower=1.0)

    freq = _parse_frequency(df["Frequency"])
    phi_max = (df["Core_Area_max"] / 1e6) * df["Max_Flux_Density_max"]
    lv_phase_v = _lv_phase_voltage(df["LV_Line_Voltage"].values, df["Vector_Group"].values)
    df["EMF_per_turn_proxy"] = lv_phase_v / np.maximum(4.44 * freq * phi_max.values, 1e-6)

    vt_proxy = 0.45 * np.sqrt(df["Rating"].clip(lower=1.0))
    theoretical_core_area_m2 = vt_proxy / np.maximum(
        4.44 * freq * df["Max_Flux_Density_max"].values, 0.1
    )
    df["Theoretical_Core_Width"] = np.sqrt(
        (theoretical_core_area_m2 * 1e6) / stacking_factor
    ).clip(lower=10.0)

    sqrt3 = np.sqrt(3.0)
    df["LV_Current_Amps"] = (df["Rating"] * 1000.0) / (sqrt3 * df["LV_Line_Voltage"].clip(lower=1.0))
    df["HV_Current_Amps"] = (df["Rating"] * 1000.0) / (sqrt3 * df["HV_Line_Voltage"].clip(lower=1.0))

    lv_delta = _is_lv_delta(df["Vector_Group"].values)
    lv_phase_current = np.where(lv_delta, df["LV_Current_Amps"].values / sqrt3, df["LV_Current_Amps"].values)
    std_cd = np.where(df["Conductor_Material"].values == "Al", std_cd_al, std_cd_cu)
    df["Theoretical_LV_Area"] = lv_phase_current / std_cd

    df["Theoretical_Gap"] = (df["HV_Line_Voltage"] / 1000.0) * 1.2 + 10.0
    df["Impedance_Rating_Coupling"] = df["Rating"] / df["Target_Pct_Impedance"].clip(lower=1.0)

    return df


def _encode(df: pd.DataFrame, feature_cols: list[str], feature_scaler, label_encoders: dict) -> np.ndarray:
    df = df.copy()
    for col in CATEGORICAL_COLS:
        if col not in df.columns or col not in label_encoders:
            continue
        le = label_encoders[col]
        known = set(le.classes_)
        aliases = _DOMAIN_FALLBACKS.get(col, {})

        def _resolve(x: Any) -> str:
            s = str(int(x)) if isinstance(x, (float, np.floating)) and float(x).is_integer() else str(x).strip()
            if s in known:
                return s
            mapped = aliases.get(s)
            if mapped is not None and mapped in known:
                return mapped
            return le.classes_[0]

        df[col] = le.transform(df[col].apply(_resolve))

    missing = [c for c in feature_cols if c not in df.columns]
    if missing:
        raise ValueError(f"Missing required model features: {missing}")

    return feature_scaler.transform(
        df[feature_cols].values.astype(np.float64)
    ).astype(np.float32)


def _inverse_transform_targets(
    y_sc: np.ndarray,
    target_cols: list[str],
    target_scalers: dict,
    df_features: pd.DataFrame,
) -> dict[str, float]:
    i_lv_thk = target_cols.index("LV_Thickness")
    lv_thk_dec = target_scalers["LV_Thickness"].inverse_transform(
        y_sc[:, i_lv_thk:i_lv_thk + 1]
    ).ravel()

    out: dict[str, float] = {}
    for i, col in enumerate(target_cols):
        unscaled = target_scalers[col].inverse_transform(y_sc[:, i:i + 1]).ravel()
        if col == "Total_Cost":
            val = float(np.exp(np.clip(unscaled[0], -20.0, 25.0)))
        elif col == "Core_Width_Ratio":
            baseline = df_features["Theoretical_Core_Width"].values
            val = float((unscaled * np.maximum(baseline, 1.0))[0])
        elif col == "LV_to_HV_Gap_Ratio":
            baseline = df_features["Theoretical_Gap"].values
            val = float((unscaled * np.maximum(baseline, 1.0))[0])
        elif col == "LV_Width_Dia_Ratio":
            theo_w = df_features["Theoretical_LV_Area"].values / np.maximum(lv_thk_dec, 0.1)
            val = float((unscaled * np.maximum(theo_w, 1.0))[0])
        else:
            val = float(unscaled[0])
        out[_RATIO_TO_PHYSICAL.get(col, col)] = val

    return out


def _xgb_predict_one(model: Any, X_xgb: np.ndarray) -> np.ndarray:
    if model.__class__.__name__ == "Booster":
        import xgboost as xgb
        return np.asarray(model.predict(xgb.DMatrix(X_xgb)), dtype=np.float64).ravel()
    return np.asarray(model.predict(X_xgb), dtype=np.float64).ravel()


# ---------------------------------------------------------------------------
# APP STATE & BACKGROUND ARTIFACT LOADER
# ---------------------------------------------------------------------------

class ModelState:
    mlp: Optional[nn.Module] = None
    xgb_models: Optional[dict[str, Any]] = None
    blend_weights: Optional[dict] = None
    feature_scaler: Any = None
    target_scalers: Optional[dict] = None
    label_encoders: Optional[dict] = None
    feature_cols: Optional[list[str]] = None
    target_cols: Optional[list[str]] = None
    geo_indices: Optional[list[int]] = None
    cost_indices: Optional[list[int]] = None
    is_decoupled: bool = False
    model_version: str = "4.4"
    priors: Optional[dict[str, Any]] = None
    stacking_factor: float = CORE_STACKING_FACTOR
    std_cd_al: float = 2.0
    std_cd_cu: float = 3.0
    device: Optional[torch.device] = None
    ready: bool = False
    error: Optional[str] = None
    ready_event: threading.Event = threading.Event()


state = ModelState()


def load_artifacts() -> None:
    try:
        _register_main_stubs()
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

        schema_path = os.path.join(ARTIFACT_DIR, "schema.pkl")
        schema = joblib.load(schema_path) if os.path.exists(schema_path) else {}

        ckpt = torch.load(
            os.path.join(ARTIFACT_DIR, "mlp_best.pt"),
            map_location=device,
            weights_only=False,
        )
        state_dict = ckpt["state_dict"] if isinstance(ckpt, dict) and "state_dict" in ckpt else ckpt

        feature_cols = list(schema.get("feature_names") or ckpt.get("feature_cols"))
        target_cols = list(schema.get("target_names") or ckpt.get("target_cols"))

        n_in = ckpt.get("n_in", len(feature_cols))
        n_out = ckpt.get("n_out", len(target_cols))
        hidden = ckpt.get("hidden", [256, 512, 512, 256])
        dropout = float(ckpt.get("dropout", 0.15))

        arch = ckpt.get("architecture") or schema.get("architecture") or ""
        is_decoupled = (arch == "decoupled_v4.4") or ("geo_head.weight" in state_dict)

        if is_decoupled:
            geo_indices = list(
                ckpt.get("geo_indices")
                or schema.get("geo_indices")
                or [i for i, c in enumerate(feature_cols) if c not in COST_ONLY_COLS]
            )
            cost_indices = list(
                ckpt.get("cost_indices")
                or schema.get("cost_indices")
                or [i for i, c in enumerate(feature_cols) if c in COST_ONLY_COLS]
            )
            mlp = DecoupledTransformerMLP(
                n_out=n_out,
                hidden=hidden,
                geo_indices=geo_indices,
                cost_indices=cost_indices,
                dropout=dropout,
            )
        else:
            geo_indices = None
            cost_indices = None
            mlp = LegacyTransformerMLP(n_in=n_in, n_out=n_out, hidden=hidden, dropout=dropout)

        mlp.load_state_dict(state_dict)
        mlp.to(device).eval()

        feature_scaler = joblib.load(os.path.join(ARTIFACT_DIR, "feature_scaler.pkl"))
        label_encoders = joblib.load(os.path.join(ARTIFACT_DIR, "label_encoders.pkl"))
        target_scalers = joblib.load(os.path.join(ARTIFACT_DIR, "target_scalers.pkl"))
        blend_weights = joblib.load(os.path.join(ARTIFACT_DIR, "blend_weights.pkl"))
        xgb_models = joblib.load(os.path.join(ARTIFACT_DIR, "xgb_models.pkl"))

        if device.type == "cpu" and isinstance(xgb_models, dict):
            for model in xgb_models.values():
                if hasattr(model, "set_params"):
                    try:
                        model.set_params(device="cpu", n_jobs=1)
                    except Exception:
                        pass
                if hasattr(model, "get_booster"):
                    try:
                        model.get_booster().set_param({"device": "cpu", "nthread": 1})
                    except Exception:
                        pass

        priors_path = os.path.join(ARTIFACT_DIR, "input_priors.json")
        priors = None
        if os.path.exists(priors_path):
            with open(priors_path, encoding="utf-8") as f:
                priors = json.load(f)

        state.mlp = mlp
        state.xgb_models = xgb_models
        state.blend_weights = blend_weights
        state.feature_scaler = feature_scaler
        state.target_scalers = target_scalers
        state.label_encoders = label_encoders
        state.feature_cols = feature_cols
        state.target_cols = target_cols
        state.geo_indices = geo_indices
        state.cost_indices = cost_indices
        state.is_decoupled = is_decoupled
        state.model_version = str(ckpt.get("version") or schema.get("version") or ("4.4" if is_decoupled else "4.3"))
        state.priors = priors
        state.stacking_factor = float(schema.get("stacking_factor", CORE_STACKING_FACTOR))
        state.std_cd_al = float(schema.get("std_cd_al", 2.0))
        state.std_cd_cu = float(schema.get("std_cd_cu", 3.0))
        state.device = device
        state.ready = True

        print(
            f"[Startup] Ready | v{state.model_version} | arch={'decoupled_v4.4' if is_decoupled else 'coupled'} | "
            f"device={device} | n_in={n_in} | n_out={n_out} | "
            f"priors={'loaded' if priors else 'missing'} | active_xgb={list(xgb_models.keys())}",
            flush=True,
        )
    except Exception as exc:
        state.error = str(exc)
        print(f"[Startup ERROR] {exc}", flush=True)
    finally:
        state.ready_event.set()


def _prepare_row_and_predict(spec: "TransformerSpec") -> tuple[dict[str, Any], dict[str, float], dict[str, float], dict[str, Any], list[str]]:
    row_dict = spec.model_dump(exclude={"Customer", "Work_Order", "Designed_By", "Company_Name"})
    band_priors = (
        interpolate_priors(spec.Rating, state.priors.get("rating_curve", []))
        if state.priors else None
    )

    auto_filled: list[str] = []
    if band_priors:
        for col in (
            "Core_Area_min", "Core_Area_max",
            "Window_Height_min", "Window_Height_max",
            "Window_Width_min", "Window_Width_max",
            "LV_Strip_Al_SE",
        ):
            if row_dict.get(col) is None and col in band_priors["medians"]:
                row_dict[col] = band_priors["medians"][col]
                auto_filled.append(col)

    if row_dict.get("LV_Strip_Al_SE") is None:
        row_dict["LV_Strip_Al_SE"] = round(row_dict["LV_Strip_Cu_SE"] * 0.55, 2)

    missing_bounds = [
        c for c in (
            "Core_Area_min", "Core_Area_max",
            "Window_Height_min", "Window_Height_max",
            "Window_Width_min", "Window_Width_max",
        )
        if row_dict.get(c) is None
    ]
    if missing_bounds:
        raise HTTPException(status_code=422, detail=f"Missing geometry bounds: {missing_bounds}")

    for lo_c, hi_c in (
        ("Core_Area_min", "Core_Area_max"),
        ("Window_Height_min", "Window_Height_max"),
        ("Window_Width_min", "Window_Width_max"),
    ):
        if row_dict[lo_c] > row_dict[hi_c]:
            row_dict[lo_c], row_dict[hi_c] = row_dict[hi_c], row_dict[lo_c]

    specs_df = pd.DataFrame([row_dict])
    df_eng = add_engineered_features(
        specs_df,
        stacking_factor=state.stacking_factor,
        std_cd_al=state.std_cd_al,
        std_cd_cu=state.std_cd_cu,
    )
    X_sc = _encode(df_eng, state.feature_cols, state.feature_scaler, state.label_encoders)
    X_t = torch.from_numpy(X_sc).to(state.device)

    state.mlp.eval()
    with torch.no_grad():
        mlp_out_sc, hidden_features = state.mlp(X_t)

    mlp_sc_np = mlp_out_sc.cpu().numpy()
    hidden_np = hidden_features.cpu().numpy()

    X_xgb_cost = np.hstack([X_sc, hidden_np])
    X_xgb_geo = (
        np.hstack([X_sc[:, state.geo_indices], hidden_np])
        if state.is_decoupled and state.geo_indices is not None
        else X_xgb_cost
    )

    blended_sc = mlp_sc_np.copy()
    cost_source = "XGB (100%)"
    for i, col in enumerate(state.target_cols):
        cfg = state.blend_weights.get(col, {"mlp_w": 1.0, "xgb_w": 0.0})
        if cfg["xgb_w"] > 0.0 and col in state.xgb_models:
            is_cost_target = (cfg.get("xgb_kind") == "cost") or (col == "Total_Cost")
            X_in = X_xgb_cost if is_cost_target else X_xgb_geo
            xgb_pred = _xgb_predict_one(state.xgb_models[col], X_in)
            blended_sc[:, i] = cfg["mlp_w"] * mlp_sc_np[:, i] + cfg["xgb_w"] * xgb_pred
            if col == "Total_Cost":
                cost_source = (
                    "XGB (100%)"
                    if cfg["mlp_w"] == 0.0
                    else f"Blend ({int(round(cfg['mlp_w'] * 100))}% MLP / {int(round(cfg['xgb_w'] * 100))}% XGB)"
                )

    mlp_out = _inverse_transform_targets(mlp_sc_np, state.target_cols, state.target_scalers, df_eng)
    hybrid_out = _inverse_transform_targets(blended_sc, state.target_cols, state.target_scalers, df_eng)

    lv_v = float(df_eng["LV_Line_Voltage"].iloc[0])
    hv_v = float(df_eng["HV_Line_Voltage"].iloc[0])
    freq = _parse_frequency(df_eng["Frequency"].iloc[0])
    vg = str(df_eng["Vector_Group"].iloc[0])
    hv_conn, lv_conn = _parse_connections(vg)
    sqrt3 = float(np.sqrt(3.0))

    mlp_out["LV_Turns"] = float(
        _derive_lv_turns(mlp_out["Core_Width"], mlp_out["Flux_Density"], lv_v, freq, vg, state.stacking_factor)
    )
    hybrid_out["LV_Turns"] = float(
        _derive_lv_turns(hybrid_out["Core_Width"], hybrid_out["Flux_Density"], lv_v, freq, vg, state.stacking_factor)
    )

    lv_turns_rnd = max(1, int(round(hybrid_out["LV_Turns"])))
    lv_ph_v = lv_v if lv_conn == "Delta" else lv_v / sqrt3
    hv_ph_v = hv_v if hv_conn == "Delta" else hv_v / sqrt3
    volts_per_turn = lv_ph_v / max(hybrid_out["LV_Turns"], 1e-6)
    hv_turns_derived = max(1, int(round(lv_turns_rnd * (hv_ph_v / max(lv_ph_v, 1e-6)))))

    lv_line_a = float(df_eng["LV_Current_Amps"].iloc[0])
    hv_line_a = float(df_eng["HV_Current_Amps"].iloc[0])
    lv_phase_a = lv_line_a / sqrt3 if lv_conn == "Delta" else lv_line_a
    hv_phase_a = hv_line_a / sqrt3 if hv_conn == "Delta" else hv_line_a

    core_area_mm2 = (hybrid_out["Core_Width"] ** 2) * state.stacking_factor
    core_area_cm2 = core_area_mm2 / 100.0
    lv_area_mm2 = hybrid_out["LV_Width_Dia"] * hybrid_out["LV_Thickness"]
    j_lv = lv_phase_a / max(lv_area_mm2, 1e-3)

    nll = float(row_dict["No_Load_Loss"])
    ll = float(row_dict["Load_Loss"])
    total_loss_100 = nll + ll
    total_loss_50 = nll + 0.25 * ll
    rating_va = float(row_dict["Rating"]) * 1000.0
    eff_100 = (rating_va / (rating_va + total_loss_100)) * 100.0

    cost_div_pct = abs(hybrid_out["Total_Cost"] - mlp_out["Total_Cost"]) / max(mlp_out["Total_Cost"], 1.0) * 100.0

    meta = {
        "model_version": state.model_version,
        "architecture": "decoupled_v4.4" if state.is_decoupled else "coupled",
        "cost_source": cost_source,
        "cost_divergence_pct": round(cost_div_pct, 1),
        "hv_conn": hv_conn,
        "lv_conn": lv_conn,
        "hv_line_current_a": round(hv_line_a, 2),
        "hv_phase_current_a": round(hv_phase_a, 2),
        "lv_line_current_a": round(lv_line_a, 2),
        "lv_phase_current_a": round(lv_phase_a, 2),
        "volts_per_turn": round(volts_per_turn, 3),
        "lv_turns_rounded": lv_turns_rnd,
        "hv_turns_derived": hv_turns_derived,
        "core_area_mm2": round(core_area_mm2, 1),
        "core_area_cm2": round(core_area_cm2, 2),
        "stacking_factor": state.stacking_factor,
        "lv_conductor_area_mm2": round(lv_area_mm2, 2),
        "lv_current_density_a_mm2": round(j_lv, 2),
        "total_loss_100_w": round(total_loss_100, 2),
        "total_loss_50_w": round(total_loss_50, 2),
        "efficiency_100_pct": round(eff_100, 3),
        "auto_filled_fields": auto_filled,
    }

    warnings_out: list[str] = []
    if band_priors:
        for col, (lo, hi) in band_priors["input_p5_p95"].items():
            val = float(row_dict[col])
            if val < lo * 0.75 or val > hi * 1.35:
                warnings_out.append(
                    f"Input {col} = {val:,.1f} is outside typical {spec.Rating:g} kVA training bounds "
                    f"({lo:,.1f} - {hi:,.1f}) - click 'Auto-fill' to align"
                )
        for col, val in hybrid_out.items():
            bounds = band_priors["output_p5_p95"].get(col)
            if bounds is not None:
                lo, hi = bounds
                pad = max(abs(hi) * 0.08, 0.5) if lo == hi else 0.0
                if val < (lo - pad) or val > (hi + pad):
                    warnings_out.append(
                        f"{col} = {val:.3g} is outside the {spec.Rating:g} kVA p5-p95 range ({lo:.3g} - {hi:.3g})"
                    )
    else:
        for col, val in hybrid_out.items():
            lo, hi = _GLOBAL_TYPICAL.get(col, (None, None))
            if lo is not None and (val < lo or val > hi):
                warnings_out.append(
                    f"{col} = {val:.3g} is outside the global p5-p95 training range ({lo:.3g} - {hi:.3g})"
                )

    if hybrid_out.get("HV_Width_Dia", 1.0) <= 0:
        warnings_out.append("HV_Width_Dia predicted <= 0 mm (out-of-distribution input).")
    if hybrid_out.get("Flux_Density", 0.0) > spec.Max_Flux_Density_max:
        warnings_out.append(
            f"Flux_Density ({hybrid_out['Flux_Density']:.3f} T) exceeds Max_Flux_Density_max ({spec.Max_Flux_Density_max:.3f} T)"
        )
    if j_lv < 1.0 or j_lv > 4.5:
        warnings_out.append(
            f"Implied LV current density ({j_lv:.2f} A/mm2) is outside typical range (1.2 - 4.0 A/mm2)"
        )
    if cost_div_pct > 30.0:
        warnings_out.append(
            f"Large MLP vs. XGB cost divergence ({cost_div_pct:.1f}%) - verify before quoting"
        )

    return row_dict, mlp_out, hybrid_out, meta, warnings_out


# ---------------------------------------------------------------------------
# FASTAPI APP & ROUTES
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    thread = threading.Thread(target=load_artifacts, daemon=True)
    thread.start()
    yield


app = FastAPI(
    title=BRAND_TITLE,
    description="Predicts optimal design parameters, cost, 3D CAD visualization, and downloadable PDF design sheets (v4.4).",
    version="4.4.0",
    lifespan=lifespan,
)


class TransformerSpec(BaseModel):
    Customer:             Optional[str] = Field("Standard Customer")
    Work_Order:           Optional[str] = Field("DRAFT-EST")
    Designed_By:          Optional[str] = Field("Optimus Prime AI")
    Company_Name:         Optional[str] = Field(BRAND_TITLE)
    Rating:               float = Field(..., gt=0)
    HV_Line_Voltage:      float = Field(..., gt=0)
    LV_Line_Voltage:      float = Field(..., gt=0)
    Frequency:            float = Field(50)
    Vector_Group:         str   = Field(...)
    Target_Pct_Impedance: float = Field(..., gt=0)
    Cooling_Type:         str   = Field(...)
    Standard_BIL:         float = Field(..., gt=0)
    Conductor_Material:   str   = Field(...)
    Core_Grade:           str   = Field(...)
    Max_Flux_Density_max: float = Field(..., gt=0)
    No_Load_Loss:         float = Field(..., gt=0)
    Load_Loss:            float = Field(..., gt=0)
    Capitalization:       int   = Field(0)
    AMTSA1:               float = Field(..., gt=0)
    LV_Strip_Al_SE:       Optional[float] = Field(None, gt=0)
    LV_Strip_Cu_SE:       float = Field(..., gt=0)
    HV_Wire_Cu_SE:        float = Field(..., gt=0)
    Oil_Cost:             float = Field(..., gt=0)
    MS_Cost:              float = Field(..., gt=0)
    PS_Radiator_Cost:     float = Field(..., gt=0)
    Insulation_Cost:      float = Field(..., gt=0)
    Other_Material_Cost:  float = Field(..., ge=0)
    Core_Area_min:        Optional[float] = Field(None, gt=0)
    Core_Area_max:        Optional[float] = Field(None, gt=0)
    Window_Height_min:    Optional[float] = Field(None, gt=0)
    Window_Height_max:    Optional[float] = Field(None, gt=0)
    Window_Width_min:     Optional[float] = Field(None, gt=0)
    Window_Width_max:     Optional[float] = Field(None, gt=0)

class DxfExportSpec(BaseModel):
    """Validated payload for /export-dxf. Accepts both camelCase and snake_case keys."""
    model_config = ConfigDict(populate_by_name=True)

    # Required electrical & predicted geometry fields (typos now return HTTP 422)
    rating: float = Field(..., gt=0, validation_alias=AliasChoices("rating", "Rating"))
    hv_volt: float = Field(..., gt=0, validation_alias=AliasChoices("hvVolt", "HV_Line_Voltage"))
    lv_volt: float = Field(..., gt=0, validation_alias=AliasChoices("lvVolt", "LV_Line_Voltage"))
    core_width: float = Field(..., gt=0, validation_alias=AliasChoices("coreWidth", "Core_Width"))
    lv_thickness: float = Field(..., gt=0, validation_alias=AliasChoices("lvThickness", "LV_Thickness"))
    hv_dia: float = Field(..., gt=0, validation_alias=AliasChoices("hvDia", "HV_Width_Dia"))
    lv_hv_gap: float = Field(..., gt=0, validation_alias=AliasChoices("lvHvGap", "LV_to_HV_Gap"))

    # Optional metadata & secondary parameters with safe defaults
    bil: float = Field(95.0, gt=0, validation_alias=AliasChoices("bil", "Standard_BIL"))
    vector_group: str = Field("Dyn11", min_length=1, validation_alias=AliasChoices("vectorGroup", "Vector_Group"))
    cooling: str = Field("ONAN", min_length=1, validation_alias=AliasChoices("cooling", "Cooling_Type"))
    conductor: str = Field("Cu", min_length=1, validation_alias=AliasChoices("conductor", "Conductor_Material"))
    core_grade: str = Field("M4", min_length=1, validation_alias=AliasChoices("coreGrade", "Core_Grade"))
    work_order: str = Field("DRAFT", validation_alias=AliasChoices("workOrder", "Work_Order"))
    customer: str = Field("Standard Customer", validation_alias=AliasChoices("customer", "Customer"))
    window_height: Optional[float] = Field(
        None, gt=0, validation_alias=AliasChoices("windowHeight", "Window_Height", "Window_Height_max")
    )
    manufacturing: Optional[dict[str, Any]] = Field(None)
    thermal_tank: Optional[dict[str, Any]] = Field(None)


def _ensure_ready() -> None:
    if not state.ready:
        state.ready_event.wait(timeout=15.0)
    if state.error:
        raise HTTPException(status_code=500, detail=f"Model load failed: {state.error}")
    if not state.ready:
        raise HTTPException(status_code=503, detail="Model is still loading. Retry in a few seconds.")
@app.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse)
def index():
    with open(_HTML_FILE, encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.api_route("/viewer3d", methods=["GET", "HEAD"], response_class=HTMLResponse)
def viewer3d():
    if not os.path.exists(_VIEWER_FILE):
        raise HTTPException(status_code=404, detail="templates/viewer3d.html not found.")
    with open(_VIEWER_FILE, encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/health")
async def health():
    return {
        "status": "ready" if state.ready else ("error" if state.error else "loading"),
        "version": state.model_version,
        "architecture": "decoupled_v4.4" if state.is_decoupled else "coupled",
        "error": state.error,
        "device": str(state.device) if state.device else None,
        "n_in": len(state.feature_cols) if state.feature_cols else None,
        "n_geo": len(state.geo_indices) if state.geo_indices else None,
        "n_cost": len(state.cost_indices) if state.cost_indices else None,
        "n_out": len(state.target_cols) if state.target_cols else None,
        "priors_loaded": state.priors is not None,
        "viewer3d_available": os.path.exists(_VIEWER_FILE),
        "active_xgb": list(state.xgb_models.keys()) if state.xgb_models else [],
    }


@app.get("/priors")
def get_priors():
    if not state.ready:
        state.ready_event.wait(timeout=15.0)
    if state.priors is None:
        return {"presets": {}, "anchors_kva": []}
    return {
        "presets": state.priors.get("presets", {}),
        "anchors_kva": [row["rating_kva"] for row in state.priors.get("rating_curve", [])],
    }


@app.get("/defaults")
def get_defaults(rating: float = Query(..., gt=0, le=250000)):
    if not state.ready:
        state.ready_event.wait(timeout=15.0)
    if state.priors is None or not state.priors.get("rating_curve"):
        raise HTTPException(status_code=404, detail="input_priors.json not found in artifacts/.")
    result = interpolate_priors(rating, state.priors["rating_curve"])
    if result is None:
        raise HTTPException(status_code=404, detail="No rating anchors available.")
    return result


@app.post("/predict")
def predict(spec: TransformerSpec):
    _ensure_ready()
    try:
        row_dict, mlp_out, hybrid_out, meta, warnings_out = _prepare_row_and_predict(spec)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Prediction failed: {exc}")

    formatted_hybrid, formatted_mlp = {}, {}
    for col in _DISPLAY_COLS:
        unit = TARGET_UNITS.get(col, "")
        h = hybrid_out.get(col, 0.0)
        m = mlp_out.get(col, 0.0)
        if col == "Total_Cost":
            formatted_hybrid[col] = {
                "value": round(h, 0),
                "display": _format_inr(h),
                "unit": unit,
                "lakh": _format_lakhs_crores(h, short=False),
                "short": _format_lakhs_crores(h, short=True),
            }
            formatted_mlp[col] = {
                "value": round(m, 0),
                "display": _format_inr(m),
                "unit": unit,
                "lakh": _format_lakhs_crores(m, short=False),
                "short": _format_lakhs_crores(m, short=True),
            }
        else:
            formatted_hybrid[col] = {"value": round(h, 3), "display": f"{h:.3f}", "unit": unit}
            formatted_mlp[col] = {"value": round(m, 3), "display": f"{m:.3f}", "unit": unit}

    manufacturing = compute_active_part_manufacturing(row_dict, hybrid_out, meta)
    thermal_tank = compute_thermal_and_tank(row_dict, hybrid_out, meta, manufacturing)

    return {
        "spec": row_dict,
        "hybrid": formatted_hybrid,
        "mlp": formatted_mlp,
        "warnings": warnings_out,
        "meta": meta,
        "manufacturing": manufacturing,
        "thermal_tank": thermal_tank,
    }


@app.post("/export-pdf")
def export_pdf(spec: TransformerSpec):
    _ensure_ready()
    try:
        row_dict, mlp_out, hybrid_out, meta, warnings_out = _prepare_row_and_predict(spec)
        manufacturing = compute_active_part_manufacturing(row_dict, hybrid_out, meta)
        thermal_tank = compute_thermal_and_tank(row_dict, hybrid_out, meta, manufacturing)
        project_info = {
            "customer": (spec.Customer or "Standard Customer").strip(),
            "work_order": (spec.Work_Order or "DRAFT-EST").strip(),
            "designed_by": (spec.Designed_By or "Optimus Prime AI").strip(),
            "company_name": (spec.Company_Name or BRAND_TITLE).strip(),
        }
        pdf_bytes = build_design_sheet_pdf(
            spec=row_dict,
            hybrid=hybrid_out,
            mlp=mlp_out,
            meta=meta,
            warnings_out=warnings_out,
            project_info=project_info,
            manufacturing=manufacturing,
            thermal_tank=thermal_tank,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"PDF generation failed: {exc}")

    safe_wo = re.sub(r"[^A-Za-z0-9_-]+", "_", project_info["work_order"])
    filename = (
        f"Optimus_Prime_Design_Sheet_{int(round(row_dict['Rating']))}kVA_"
        f"{row_dict['Core_Grade']}_{safe_wo}.pdf"
    )
    return StreamingResponse(
        BytesIO(pdf_bytes),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/export-dxf")
def export_dxf(payload: DxfExportSpec):
    """Generates & downloads a multi-layer AutoCAD GA & CNC Tank Cutout DXF."""
    try:
        dxf_bytes = build_transformer_dxf(
            payload.model_dump(exclude={"manufacturing", "thermal_tank"}),
            manufacturing=payload.manufacturing,
            thermal_tank=payload.thermal_tank,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"DXF generation failed: {exc}")

    safe_wo = re.sub(r"[^A-Za-z0-9_-]+", "_", payload.work_order or "DRAFT")
    rating_val = int(round(payload.rating))
    filename = f"Optimus_Prime_Tank_GA_{rating_val}kVA_{safe_wo}.dxf"

    return StreamingResponse(
        BytesIO(dxf_bytes),
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/export-dxf-full")
def export_dxf_full(spec: TransformerSpec):
    """Runs ML prediction + Phase 1 + Phase 2 and downloads the fabrication DXF."""
    _ensure_ready()
    try:
        row_dict, _, hybrid_out, meta, _ = _prepare_row_and_predict(spec)
        manufacturing = compute_active_part_manufacturing(row_dict, hybrid_out, meta)
        thermal_tank = compute_thermal_and_tank(row_dict, hybrid_out, meta, manufacturing)
        dxf_spec = {
            **row_dict,
            "Core_Width": hybrid_out["Core_Width"],
            "LV_Thickness": hybrid_out["LV_Thickness"],
            "HV_Width_Dia": hybrid_out["HV_Width_Dia"],
            "LV_to_HV_Gap": hybrid_out["LV_to_HV_Gap"],
            "Work_Order": (spec.Work_Order or "DRAFT-EST").strip(),
            "Customer": (spec.Customer or "Standard Customer").strip(),
        }
        dxf_bytes = build_transformer_dxf(
            dxf_spec,
            manufacturing=manufacturing,
            thermal_tank=thermal_tank,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Full DXF generation failed: {exc}")

    safe_wo = re.sub(r"[^A-Za-z0-9_-]+", "_", (spec.Work_Order or "DRAFT-EST").strip())
    rating_val = int(round(row_dict["Rating"]))
    filename = f"Optimus_Prime_Mfg_GA_{rating_val}kVA_{safe_wo}.dxf"

    return StreamingResponse(
        BytesIO(dxf_bytes),
        media_type="application/dxf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False)