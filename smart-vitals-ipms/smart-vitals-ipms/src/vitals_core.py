from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
import math


LABELS = ("Normal", "Warning", "Critical")


@dataclass
class VitalReading:
    event_id: str
    patient_id: str
    clinician_id: str
    risk_group: str  # Low | Medium | High
    is_diabetic: bool
    timestamp: datetime
    hr: Optional[float] = None
    spo2: Optional[float] = None
    sbp: Optional[float] = None
    dbp: Optional[float] = None
    temp_c: Optional[float] = None
    glucose_mmol: Optional[float] = None
    arrived_at: Optional[datetime] = None


@dataclass
class PatientThresholds:
    hr_warn_high: float = 110.0
    hr_crit_high: float = 130.0
    hr_crit_low: float = 40.0
    spo2_warn_low: float = 94.0
    spo2_crit_low: float = 90.0
    sbp_crit_high: float = 180.0
    sbp_crit_low: float = 90.0
    temp_crit_high: float = 39.0
    temp_crit_low: float = 35.0
    glucose_crit_low: float = 3.9
    glucose_crit_high: float = 16.7


@dataclass
class AlertRecord:
    alert_id: str
    patient_id: str
    clinician_id: str
    timestamp: datetime
    label: str
    reasons: List[str]
    vitals: Dict[str, Any]


def _is_valid_number(value: Optional[float]) -> bool:
    return value is not None and not (isinstance(value, float) and (math.isnan(value) or math.isinf(value)))


def sanitize_reading(
    reading: VitalReading,
    last_good_by_patient: Dict[str, Dict[str, float]],
    frozen_streak_by_patient: Dict[str, Dict[str, int]],
    frozen_limit: int = 5,
) -> Tuple[VitalReading, List[str]]:
    """Sanitizes impossible values, imputes missing values, and flags frozen sensors (R9)."""
    notes: List[str] = []
    prev_vals = last_good_by_patient.setdefault(reading.patient_id, {})
    streaks = frozen_streak_by_patient.setdefault(reading.patient_id, {})

    bounds = {
        "hr": (20.0, 240.0),
        "spo2": (50.0, 100.0),
        "sbp": (50.0, 260.0),
        "dbp": (30.0, 160.0),
        "temp_c": (30.0, 43.0),
        "glucose_mmol": (1.0, 35.0),
    }

    for field_name, (low, high) in bounds.items():
        raw = getattr(reading, field_name)
        if not _is_valid_number(raw) or raw < low or raw > high:
            notes.append(f"invalid_or_missing:{field_name}")
            fallback = prev_vals.get(field_name, {
                "hr": 75.0,
                "spo2": 97.0,
                "sbp": 120.0,
                "dbp": 78.0,
                "temp_c": 36.8,
                "glucose_mmol": 5.5,
            }[field_name])
            setattr(reading, field_name, fallback)
            streaks[field_name] = 0
        else:
            if prev_vals.get(field_name) == raw:
                streaks[field_name] = streaks.get(field_name, 0) + 1
            else:
                streaks[field_name] = 0
            prev_vals[field_name] = float(raw)
            if streaks[field_name] >= frozen_limit:
                notes.append(f"frozen_sensor:{field_name}")

    return reading, notes


def rule_based_label(reading: VitalReading, thresholds: Optional[PatientThresholds] = None) -> Tuple[str, List[str]]:
    """NEWS2-inspired deterministic rule labeler with optional per-patient thresholds (R10)."""
    t = thresholds or PatientThresholds()
    reasons: List[str] = []
    score = 0

    hr = reading.hr if reading.hr is not None else 75.0
    spo2 = reading.spo2 if reading.spo2 is not None else 97.0
    sbp = reading.sbp if reading.sbp is not None else 120.0
    temp = reading.temp_c if reading.temp_c is not None else 36.8

    if hr >= t.hr_crit_high or hr <= t.hr_crit_low:
        score += 3
        reasons.append(f"HR={hr:.1f}")
    elif hr >= t.hr_warn_high:
        score += 1
        reasons.append(f"HR_elevated={hr:.1f}")

    if spo2 <= t.spo2_crit_low:
        score += 3
        reasons.append(f"SpO2={spo2:.1f}")
    elif spo2 <= t.spo2_warn_low:
        score += 2
        reasons.append(f"SpO2_low={spo2:.1f}")

    if sbp >= t.sbp_crit_high or sbp <= t.sbp_crit_low:
        score += 3
        reasons.append(f"SBP={sbp:.1f}")

    if temp >= t.temp_crit_high or temp <= t.temp_crit_low:
        score += 2
        reasons.append(f"Temp={temp:.1f}")

    if reading.is_diabetic and reading.glucose_mmol is not None:
        if reading.glucose_mmol <= t.glucose_crit_low or reading.glucose_mmol >= t.glucose_crit_high:
            score += 3
            reasons.append(f"Glucose={reading.glucose_mmol:.1f}")

    if score >= 3:
        return "Critical", reasons
    if score >= 1:
        return "Warning", reasons
    return "Normal", reasons


class StreamDeduplicatorAndBuffer:
    """Handles duplicate event_ids and out-of-order/delayed readings (R9)."""

    def __init__(self, max_delay_seconds: int = 120) -> None:
        self.max_delay_seconds = max_delay_seconds
        self._seen_ids: set[str] = set()
        self._pending: List[VitalReading] = []

    def ingest(self, reading: VitalReading) -> Tuple[List[VitalReading], List[str]]:
        events: List[str] = []
        if reading.event_id in self._seen_ids:
            return [], ["duplicate_dropped"]
        self._seen_ids.add(reading.event_id)

        arrived = reading.arrived_at or reading.timestamp
        delay = (arrived - reading.timestamp).total_seconds()
        if delay > self.max_delay_seconds:
            events.append(f"delayed_arrival:{int(delay)}s")

        self._pending.append(reading)
        self._pending.sort(key=lambda r: r.timestamp)

        watermark = max(r.arrived_at or r.timestamp for r in self._pending)
        ready: List[VitalReading] = []
        remaining: List[VitalReading] = []
        for item in self._pending:
            if (watermark - item.timestamp).total_seconds() >= 30:
                ready.append(item)
            else:
                remaining.append(item)
        self._pending = remaining
        return ready, events

    def flush(self) -> List[VitalReading]:
        ready = sorted(self._pending, key=lambda r: r.timestamp)
        self._pending = []
        return ready