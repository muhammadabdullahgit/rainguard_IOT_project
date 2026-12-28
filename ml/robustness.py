"""Two extra studies on the unseen test episodes.

    python -m ml.robustness       # writes ml/artifacts/robustness.json (a few minutes)

1. Ablation: retrain without a feature group to see what each group contributes.
2. Sensor stress: run the shipped int8 pipeline on degraded sensors, without retraining.
"""
from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
from sklearn.metrics import f1_score
from sklearn.neural_network import MLPClassifier

from ml.train import CLIP, HIDDEN, SEEDS, dataset
from ml.weather import KINDS, RAIN, RAINY, Scenario
from services.common.core import Detector, Features

ABLATIONS = {
    "all features": [],
    "without roughness": [2],
    "without humidity group": [3, 4, 5],
    "without light group": [6, 7],
    "wetness features only": [3, 4, 5, 6, 7],
}
STRESS = {
    "nominal": {},
    "plate at 60% sensitivity": {"gain": 0.6},
    "plate at 30% sensitivity": {"gain": 0.3},
    "plate noise +3 points": {"noise": 3.0},
    "humidity reads 8 points high": {"hum": 8.0},
    "humidity reads 8 points low": {"hum": -8.0},
    "DHT22 failed": {"dht_ok": False},
}


def ablation():
    rng = np.random.default_rng(7)
    (X, y), (Xt, yt) = (dataset(SEEDS[k], Features) for k in ("train", "test"))
    mean, std = X.mean(0), X.std(0) + 1e-6
    n = np.bincount(y).max()
    idx = np.concatenate([rng.choice(np.where(y == c)[0], n) for c in range(3)])
    out = {}
    for name, drop in ABLATIONS.items():
        A, B = (np.clip((v - mean) / std, -CLIP, CLIP) for v in (X, Xt))
        A[:, drop] = B[:, drop] = 0
        clf = MLPClassifier(HIDDEN, alpha=1e-3, batch_size=512, learning_rate_init=2e-3, max_iter=25, random_state=2)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            clf.fit(A[idx], y[idx])
        p = clf.predict(B)
        out[name] = {"macro_f1": round(float(f1_score(yt, p, average="macro")), 3),
                     "rain_f1": round(float(f1_score(yt, p, labels=[RAIN], average="macro")), 3)}
        print(name, out[name])
    return out


def stress():
    out = {}
    for name, s in STRESS.items():
        rng, lat, false, missed = np.random.default_rng(3), [], 0, 0
        for kind in KINDS:
            for seed in SEEDS["test"]:
                sc, det, first = Scenario(kind, seed), Detector(), None
                for r in sc:
                    wet = np.clip(r.wet * s.get("gain", 1) + rng.normal(0, s.get("noise", 0)), 0, 100)
                    hum = np.clip(r.hum + s.get("hum", 0), 0, 100)
                    d = det.update(round(r.t * 1000), float(wet), r.temp, float(hum), r.light,
                                   True, s.get("dht_ok", True))
                    if d.raining and r.t >= min(sc.onset, sc.duration if kind in RAINY else 0):
                        first = r.t
                        break
                    if kind in RAINY and r.t > sc.end:
                        break
                if kind not in RAINY:
                    false += first is not None
                elif first is None:
                    missed += 1
                else:
                    lat.append(first - sc.onset)
        dry = (len(KINDS) - len(RAINY)) * len(SEEDS["test"])
        out[name] = {"false_activation_rate": round(false / dry, 4), "missed": missed,
                     "median_s": round(float(np.median(lat)), 1), "p95_s": round(float(np.percentile(lat, 95)), 1)}
        print(name, out[name])
    return out


if __name__ == "__main__":
    result = {"stress": stress(), "ablation": ablation()}
    path = Path(__file__).resolve().parent / "artifacts/robustness.json"
    path.write_text(json.dumps(result, indent=2) + "\n")
