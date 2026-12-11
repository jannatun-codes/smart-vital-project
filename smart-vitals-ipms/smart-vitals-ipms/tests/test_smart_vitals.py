from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from simulator.generate_vitals import generate_dataset
from src.service import SmartVitalsService
from src.train_models import train_and_evaluate
from src.vitals_core import VitalReading


def test_dedup_and_clinician_isolation():
    svc = SmartVitalsService()
    ts = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    r1 = VitalReading("evt-1", "PAT-001", "CLN-01", "High", False, ts, hr=155.0, spo2=84.0, sbp=125.0, temp_c=37.0)
    res1 = svc.ingest_reading(r1)
    assert res1["processed_count"] == 1
    assert len(svc.get_alerts("CLN-01")) == 1

    # Duplicate should not raise a second alert
    r1_dup = VitalReading("evt-1", "PAT-001", "CLN-01", "High", False, ts, hr=155.0, spo2=84.0, sbp=125.0, temp_c=37.0)
    res_dup = svc.ingest_reading(r1_dup)
    assert "duplicate_dropped" in res_dup["ingested_notes"]
    assert len(svc.get_alerts("CLN-01")) == 1

    # Unauthorized clinician cannot access PAT-001
    r_other = VitalReading("evt-2", "PAT-001", "CLN-02", "High", False, ts + timedelta(minutes=1), hr=80.0, spo2=98.0)
    try:
        svc.ingest_reading(r_other)
        assert False, "Expected PermissionError"
    except PermissionError:
        pass


def test_end_to_end_simulation_and_training(tmp_path: Path):
    csv_path = tmp_path / "sim.csv"
    generate_dataset(csv_path, num_patients=12, readings_per_patient=20, seed=7)
    summary = train_and_evaluate(csv_path, tmp_path / "models")
    assert "random_forest" in summary["results"]
    assert "critical_recall" in summary["results"]["random_forest"]