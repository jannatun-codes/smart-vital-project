from __future__ import annotations

from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional
import uuid
import joblib
import pandas as pd

from src.vitals_core import (
    AlertRecord,
    PatientThresholds,
    StreamDeduplicatorAndBuffer,
    VitalReading,
    rule_based_label,
    sanitize_reading,
)


class SmartVitalsService:
    def __init__(self, model_path: Optional[Path] = None) -> None:
        self.model = joblib.load(model_path) if model_path and model_path.exists() else None
        self.buffer = StreamDeduplicatorAndBuffer()
        self.last_good: Dict[str, Dict[str, float]] = {}
        self.frozen_streaks: Dict[str, Dict[str, int]] = {}
        self.thresholds: Dict[str, PatientThresholds] = {}
        self.history: List[Dict] = []
        self.alerts: List[AlertRecord] = []

    def set_thresholds(self, clinician_id: str, patient_id: str, thresholds: PatientThresholds) -> None:
        self._authorize_patient(clinician_id, patient_id)
        self.thresholds[patient_id] = thresholds

    def _authorize_patient(self, clinician_id: str, patient_id: str) -> None:
        known_owners = {row["patient_id"]: row["clinician_id"] for row in self.history}
        if patient_id in known_owners and known_owners[patient_id] != clinician_id:
            raise PermissionError(f"Clinician {clinician_id} is not assigned to {patient_id}")

    def ingest_reading(self, reading: VitalReading) -> Dict:
        self._authorize_patient(reading.clinician_id, reading.patient_id)
        ready, stream_notes = self.buffer.ingest(reading)
        processed = []

        for item in ready + ([reading] if not ready and "duplicate_dropped" not in stream_notes else []):
            cleaned, hygiene_notes = sanitize_reading(item, self.last_good, self.frozen_streaks)
            t = self.thresholds.get(cleaned.patient_id, PatientThresholds())
            rule_label, reasons = rule_based_label(cleaned, t)

            model_label = rule_label
            if self.model is not None:
                row = pd.DataFrame([{
                    "is_diabetic": int(cleaned.is_diabetic),
                    "hr": cleaned.hr,
                    "spo2": cleaned.spo2,
                    "sbp": cleaned.sbp,
                    "dbp": cleaned.dbp,
                    "temp_c": cleaned.temp_c,
                    "glucose_mmol": cleaned.glucose_mmol,
                }])
                model_label = str(self.model.predict(row)[0])

            final_label = "Critical" if (rule_label == "Critical" or model_label == "Critical") else model_label
            record = {
                "event_id": cleaned.event_id,
                "patient_id": cleaned.patient_id,
                "clinician_id": cleaned.clinician_id,
                "risk_group": cleaned.risk_group,
                "timestamp": cleaned.timestamp.isoformat(),
                "hr": cleaned.hr,
                "spo2": cleaned.spo2,
                "sbp": cleaned.sbp,
                "temp_c": cleaned.temp_c,
                "glucose_mmol": cleaned.glucose_mmol,
                "rule_label": rule_label,
                "model_label": model_label,
                "final_label": final_label,
                "notes": stream_notes + hygiene_notes,
            }
            self.history.append(record)
            processed.append(record)

            if final_label == "Critical":
                alert = AlertRecord(
                    alert_id=str(uuid.uuid4()),
                    patient_id=cleaned.patient_id,
                    clinician_id=cleaned.clinician_id,
                    timestamp=cleaned.timestamp,
                    label=final_label,
                    reasons=reasons or ["model_critical"],
                    vitals={"hr": cleaned.hr, "spo2": cleaned.spo2, "sbp": cleaned.sbp, "temp_c": cleaned.temp_c},
                )
                self.alerts.append(alert)

        return {"ingested_notes": stream_notes, "processed_count": len(processed), "records": processed}

    def get_history(self, clinician_id: str, patient_id: Optional[str] = None) -> List[Dict]:
        rows = [r for r in self.history if r["clinician_id"] == clinician_id]
        if patient_id:
            rows = [r for r in rows if r["patient_id"] == patient_id]
        return rows

    def get_alerts(self, clinician_id: str) -> List[Dict]:
        return [asdict(a) for a in self.alerts if a.clinician_id == clinician_id]