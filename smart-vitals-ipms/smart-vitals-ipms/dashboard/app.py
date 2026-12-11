from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.vitals_core import PatientThresholds, VitalReading, rule_based_label, sanitize_reading

st.set_page_config(page_title="Smart Vitals Dashboard", layout="wide")
st.title("Smart Vitals — Clinician Trend & Alert View")

data_path = ROOT / "data" / "simulated_vitals.csv"
metrics_path = ROOT / "models" / "metrics.json"


def _to_optional_float(row: dict, *keys: str) -> float | None:
    for key in keys:
        if key in row:
            val = pd.to_numeric(row[key], errors="coerce")
            if pd.notna(val):
                return float(val)
    return None


def sanitize_patient_frame(df: pd.DataFrame) -> pd.DataFrame:
    last_good: dict[str, dict[str, float]] = {}
    streaks: dict[str, dict[str, int]] = {}
    cleaned_rows: list[dict] = []

    ordered = df.copy()
    ordered["_ts_sort"] = pd.to_datetime(ordered["timestamp"], errors="coerce")
    ordered = ordered.sort_values("_ts_sort")

    for row in ordered.to_dict(orient="records"):
        ts_raw = row.get("timestamp")
        ts_parsed = pd.to_datetime(ts_raw, errors="coerce")
        ts_dt = ts_parsed.to_pydatetime() if pd.notna(ts_parsed) else pd.Timestamp.utcnow().to_pydatetime()

        diabetic_raw = row.get("diabetic", row.get("is_diabetic", 0))
        diabetic_num = pd.to_numeric(diabetic_raw, errors="coerce")
        is_diabetic = bool(int(diabetic_num)) if pd.notna(diabetic_num) else False

        reading = VitalReading(
            event_id=str(row.get("event_id", "")),
            patient_id=str(row["patient_id"]),
            clinician_id=str(row["clinician_id"]),
            risk_group=str(row.get("risk_group", "Medium")),
            is_diabetic=is_diabetic,
            timestamp=ts_dt,
            hr=_to_optional_float(row, "hr", "heart_rate"),
            spo2=_to_optional_float(row, "spo2"),
            sbp=_to_optional_float(row, "sbp", "systolic_bp"),
            dbp=_to_optional_float(row, "dbp", "diastolic_bp"),
            temp_c=_to_optional_float(row, "temp_c", "temperature"),
            glucose_mmol=_to_optional_float(row, "glucose_mmol", "glucose"),
        )
        sanitized, notes = sanitize_reading(reading, last_good, streaks)
        sanitized_label, sanitized_reasons = rule_based_label(sanitized, PatientThresholds())

        out = dict(row)
        out["hr_clean"] = sanitized.hr
        out["spo2_clean"] = sanitized.spo2
        out["sbp_clean"] = sanitized.sbp
        out["temp_c_clean"] = sanitized.temp_c
        out["sanitizer_notes"] = ", ".join(notes) if notes else "clean"
        out["raw_reasons"] = row.get("reasons", "")
        out["sanitized_label"] = sanitized_label
        out["reasons"] = json.dumps(sanitized_reasons)
        cleaned_rows.append(out)

    return pd.DataFrame(cleaned_rows)


if data_path.exists():
    df = pd.read_csv(data_path)
    clinicians = sorted(df["clinician_id"].dropna().unique())
    selected_clinician = st.sidebar.selectbox("Clinician ID", clinicians)

    scoped = df[df["clinician_id"] == selected_clinician]
    patients = sorted(scoped["patient_id"].dropna().unique())
    selected_patient = st.sidebar.selectbox("Patient ID", patients)

    p_raw = scoped[scoped["patient_id"] == selected_patient].copy()
    p_df = sanitize_patient_frame(p_raw)

    risk_label = p_df["risk_group"].iloc[0] if not p_df.empty else "Unknown"
    st.subheader(f"Trends for {selected_patient} ({risk_label} Risk)")
    st.caption("Showing R9-sanitized vital streams (impossible/missing values clamped or imputed).")

    chart_df = p_df.set_index("timestamp")[["hr_clean", "spo2_clean", "sbp_clean", "temp_c_clean"]].rename(
        columns={
            "hr_clean": "hr",
            "spo2_clean": "spo2",
            "sbp_clean": "sbp",
            "temp_c_clean": "temp_c",
        }
    )
    st.line_chart(chart_df)

    st.subheader("Critical Readings (Rule-Derived Ground Truth — See Limitation)")
    crit_cols = [
        c
        for c in ["timestamp", "hr_clean", "spo2_clean", "sbp_clean", "temp_c_clean", "sanitized_label", "reasons"]
        if c in p_df.columns
    ]
    crit_df = p_df[p_df["label"] == "Critical"][crit_cols].rename(
        columns={
            "hr_clean": "hr",
            "spo2_clean": "spo2",
            "sbp_clean": "sbp",
            "temp_c_clean": "temp_c",
        }
    )
    st.dataframe(crit_df, use_container_width=True)

    with st.expander("Fault Injection & Sanitizer Audit (R9 Evidence)"):
        audit_cols = [
            c
            for c in [
                "timestamp",
                "fault_type",
                "sanitizer_notes",
                "hr",
                "spo2",
                "sbp",
                "temp_c",
                "raw_reasons",
            ]
            if c in p_df.columns
        ]
        fault_rows = p_df[p_df["sanitizer_notes"] != "clean"] if "sanitizer_notes" in p_df.columns else p_df
        st.write(f"Flagged/sanitized rows for {selected_patient}: {len(fault_rows)}")
        st.dataframe(fault_rows[audit_cols], use_container_width=True)
else:
    st.warning(f"Dataset not found at {data_path}. Run `simulator/generate_vitals.py` first.")

if metrics_path.exists():
    st.subheader("Model Evaluation Summary")
    st.json(json.loads(metrics_path.read_text(encoding="utf-8")))