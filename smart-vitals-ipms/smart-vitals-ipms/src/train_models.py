from __future__ import annotations

import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import Pipeline

ROOT = Path(__file__).resolve().parents[1]
FEATURE_COLS = ["is_diabetic", "hr", "spo2", "sbp", "dbp", "temp_c", "glucose_mmol"]


def clean_training_frame(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    for col in FEATURE_COLS:
        out[col] = pd.to_numeric(out[col], errors="coerce")
    out.loc[(out["spo2"] < 50) | (out["spo2"] > 100), "spo2"] = np.nan
    out.loc[(out["hr"] < 20) | (out["hr"] > 240), "hr"] = np.nan
    return out


def train_and_evaluate(data_csv: Path, artifacts_dir: Path) -> dict:
    df = clean_training_frame(pd.read_csv(data_csv))
    X = df[FEATURE_COLS]
    y = df["label"]
    groups = df["patient_id"]

    splitter = GroupShuffleSplit(n_splits=1, test_size=0.25, random_state=42)
    train_idx, test_idx = next(splitter.split(X, y, groups))

    X_train, y_train = X.iloc[train_idx], y.iloc[train_idx]
    X_test, y_test = X.iloc[test_idx], y.iloc[test_idx]

    candidates = {
        "baseline_most_frequent": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("clf", DummyClassifier(strategy="most_frequent")),
        ]),
        "random_forest": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("clf", RandomForestClassifier(n_estimators=150, class_weight="balanced", random_state=42)),
        ]),
        "hist_gradient_boosting": Pipeline([
            ("imputer", SimpleImputer(strategy="median")),
            ("clf", HistGradientBoostingClassifier(random_state=42)),
        ]),
    }

    results = {}
    best_name = "random_forest"
    best_critical_recall = -1.0

    for name, pipe in candidates.items():
        pipe.fit(X_train, y_train)
        preds = pipe.predict(X_test)
        labels_order = ["Normal", "Warning", "Critical"]
        cm = confusion_matrix(y_test, preds, labels=labels_order)
        report = classification_report(y_test, preds, labels=labels_order, output_dict=True, zero_division=0)
        crit_recall = float(report["Critical"]["recall"])

        results[name] = {
            "accuracy": float(accuracy_score(y_test, preds)),
            "precision_macro": float(precision_score(y_test, preds, average="macro", zero_division=0)),
            "recall_macro": float(recall_score(y_test, preds, average="macro", zero_division=0)),
            "f1_macro": float(f1_score(y_test, preds, average="macro", zero_division=0)),
            "critical_recall": crit_recall,
            "confusion_matrix_labels": labels_order,
            "confusion_matrix": cm.tolist(),
        }

        if name != "baseline_most_frequent" and crit_recall > best_critical_recall:
            best_critical_recall = crit_recall
            best_name = name

    artifacts_dir.mkdir(parents=True, exist_ok=True)
    best_pipeline = candidates[best_name]
    joblib.dump(best_pipeline, artifacts_dir / "triage_model.joblib")
    joblib.dump(best_pipeline, artifacts_dir / "first_model.joblib")

    example_row = {
        col: (None if pd.isna(val) else float(val))
        for col, val in X_test.iloc[0].items()
    }
    first_model_info = {
        "target": "label",
        "labels": ["Normal", "Warning", "Critical"],
        "features": FEATURE_COLS,
        "example_row": example_row,
    }
    (artifacts_dir / "first_model.json").write_text(
        json.dumps(first_model_info, indent=2),
        encoding="utf-8",
    )

    metrics_path = artifacts_dir / "metrics.json"
    metrics_path.write_text(json.dumps({"best_model": best_name, "results": results}, indent=2), encoding="utf-8")
    return {"best_model": best_name, "results": results}


if __name__ == "__main__":
    summary = train_and_evaluate(ROOT / "data" / "simulated_vitals.csv", ROOT / "models")
    print(json.dumps(summary, indent=2))