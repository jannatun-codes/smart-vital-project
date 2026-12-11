from __future__ import annotations

import csv
import json
import random
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.vitals_core import VitalReading, rule_based_label


def generate_dataset(
    output_csv: Path,
    num_patients: int = 30,
    readings_per_patient: int = 60,
    seed: int = 42,
    inject_faults: bool = True,
) -> None:
    rng = random.Random(seed)
    start_time = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    risk_groups = ["Low", "Medium", "High"]

    rows = []
    for p_idx in range(num_patients):
        patient_id = f"PAT-{p_idx + 1:03d}"
        clinician_id = f"CLN-{(p_idx % 3) + 1:02d}"
        risk_group = risk_groups[p_idx % 3]
        is_diabetic = (p_idx % 4 == 0)

        base_hr = {"Low": 72.0, "Medium": 84.0, "High": 96.0}[risk_group] + rng.uniform(-5, 5)
        base_spo2 = {"Low": 98.0, "Medium": 96.0, "High": 94.5}[risk_group]
        base_sbp = {"Low": 118.0, "Medium": 128.0, "High": 138.0}[risk_group]
        base_temp = 36.7 + rng.uniform(-0.2, 0.2)
        base_glucose = 6.2 if is_diabetic else 5.2

        frozen_hr = None
        frozen_left = 0

        for step in range(readings_per_patient):
            ts = start_time + timedelta(minutes=step)
            event_id = str(uuid.uuid4())

            # Occasional deterioration episode
            deteriorating = rng.random() < {"Low": 0.03, "Medium": 0.08, "High": 0.16}[risk_group]
            hr = base_hr + rng.gauss(0, 4) + (42.0 if deteriorating else 0.0)
            spo2 = base_spo2 + rng.gauss(0, 0.8) - (8.5 if deteriorating else 0.0)
            sbp = base_sbp + rng.gauss(0, 6) + (45.0 if deteriorating else 0.0)
            dbp = max(45.0, sbp * 0.62 + rng.gauss(0, 3))
            temp_c = base_temp + rng.gauss(0, 0.15) + (2.6 if deteriorating else 0.0)
            glucose_mmol = (base_glucose + rng.gauss(0, 0.6) + (12.0 if deteriorating else 0.0)) if is_diabetic else 5.2

            fault_type = "none"
            arrived_at = ts

            if inject_faults:
                roll = rng.random()
                if roll < 0.03:
                    fault_type = "missing"
                    hr = None
                    spo2 = None
                elif roll < 0.05:
                    fault_type = "impossible"
                    spo2 = 182.0
                    hr = -15.0
                elif roll < 0.07:
                    fault_type = "delayed"
                    arrived_at = ts + timedelta(minutes=6)
                elif roll < 0.09 and rows:
                    fault_type = "duplicate"
                    dup = dict(rows[-1])
                    dup["fault_type"] = "duplicate"
                    rows.append(dup)
                    continue
                elif roll < 0.11:
                    fault_type = "frozen"
                    frozen_hr = 77.0
                    frozen_left = 6

            if frozen_left > 0 and frozen_hr is not None:
                hr = frozen_hr
                frozen_left -= 1
                if fault_type == "none":
                    fault_type = "frozen_continuation"

            reading = VitalReading(
                event_id=event_id,
                patient_id=patient_id,
                clinician_id=clinician_id,
                risk_group=risk_group,
                is_diabetic=is_diabetic,
                timestamp=ts,
                hr=hr,
                spo2=spo2,
                sbp=sbp,
                dbp=dbp,
                temp_c=temp_c,
                glucose_mmol=glucose_mmol,
                arrived_at=arrived_at,
            )
            label, reasons = rule_based_label(reading)

            rows.append({
                "event_id": event_id,
                "patient_id": patient_id,
                "clinician_id": clinician_id,
                "risk_group": risk_group,
                "is_diabetic": int(is_diabetic),
                "timestamp": ts.isoformat(),
                "arrived_at": arrived_at.isoformat(),
                "hr": "" if hr is None else round(hr, 2),
                "spo2": "" if spo2 is None else round(spo2, 2),
                "sbp": round(sbp, 2),
                "dbp": round(dbp, 2),
                "temp_c": round(temp_c, 2),
                "glucose_mmol": round(glucose_mmol, 2),
                "fault_type": fault_type,
                "label": label,
                "reasons": json.dumps(reasons),
            })

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    generate_dataset(ROOT / "data" / "simulated_vitals.csv")
    print("Generated data/simulated_vitals.csv")