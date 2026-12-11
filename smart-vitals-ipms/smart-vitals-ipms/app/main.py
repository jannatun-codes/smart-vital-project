from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from src.service import SmartVitalsService
from src.vitals_core import PatientThresholds, VitalReading

ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="Smart Vitals IPMS API")
service = SmartVitalsService(model_path=ROOT / "models" / "triage_model.joblib")


class ReadingIn(BaseModel):
    event_id: str
    patient_id: str
    risk_group: str = "Medium"
    is_diabetic: bool = False
    timestamp: datetime
    hr: Optional[float] = None
    spo2: Optional[float] = None
    sbp: Optional[float] = None
    dbp: Optional[float] = None
    temp_c: Optional[float] = None
    glucose_mmol: Optional[float] = None


@app.post("/readings")
def post_reading(payload: ReadingIn, x_clinician_id: str = Header(...)) -> dict:
    reading = VitalReading(
        event_id=payload.event_id,
        patient_id=payload.patient_id,
        clinician_id=x_clinician_id,
        risk_group=payload.risk_group,
        is_diabetic=payload.is_diabetic,
        timestamp=payload.timestamp,
        hr=payload.hr,
        spo2=payload.spo2,
        sbp=payload.sbp,
        dbp=payload.dbp,
        temp_c=payload.temp_c,
        glucose_mmol=payload.glucose_mmol,
        arrived_at=datetime.now(timezone.utc),
    )
    try:
        return service.ingest_reading(reading)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.put("/patients/{patient_id}/thresholds")
def update_thresholds(patient_id: str, thresholds: PatientThresholds, x_clinician_id: str = Header(...)) -> dict:
    try:
        service.set_thresholds(x_clinician_id, patient_id, thresholds)
        return {"status": "updated", "patient_id": patient_id}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc


@app.get("/history")
def list_history(patient_id: Optional[str] = None, x_clinician_id: str = Header(...)) -> list[dict]:
    return service.get_history(x_clinician_id, patient_id=patient_id)


@app.get("/alerts")
def list_alerts(x_clinician_id: str = Header(...)) -> list[dict]:
    return service.get_alerts(x_clinician_id)