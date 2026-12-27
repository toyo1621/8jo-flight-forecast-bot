"""Build the two frozen next-day shadow models, offline.

Requires pandas, numpy, scipy, scikit-learn and the same waves.csv and
miyake_night.csv as ops/ferry_islands/evaluate.py. No public model changes.
Run from checkout root:
python ops/ferry_islands/fit_weighted.py --archive PATH_TO_CSVS --output weighted.json
"""

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.special import expit
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

DAY = pd.Timedelta(days=1)
A_START = pd.Timestamp("2026-09-01")
H_THROUGH = pd.Timestamp("2026-11-29")
M_THROUGH = pd.Timestamp("2026-12-20")


def weights(dates, through, variant):
    if variant == "A":
        return 1.0 + (dates >= A_START)
    if variant == "B":
        w = np.exp2(-np.asarray((through - dates).days) / 180)
        return w / w.mean()
    return None


def fit(data, cols, variant, strength):
    w = weights(data.index, data.index.max() + DAY, variant)
    scale = StandardScaler().fit(data[cols], sample_weight=w)
    lr = LogisticRegression(
        C=strength, tol=1e-8 if strength == 1 else 1e-9, max_iter=2000
    ).fit(scale.transform(data[cols]), data.cancel, sample_weight=w)
    coefs = lr.coef_[0] / scale.scale_
    model = {
        "intercept": float(lr.intercept_[0]),
        "features": {
            key: [float(mu), float(w)]
            for key, mu, w in zip(cols, scale.mean_, coefs, strict=True)
        },
        "bounds": {
            key: [float(data[key].min()), float(data[key].max())] for key in cols
        },
    }

    def logits(frame):
        return lr.decision_function(scale.transform(frame[cols]))

    return model, logits


def hachijo(path, variant="A"):
    df = pd.read_csv(path / "ferry_history.csv", index_col="arr", parse_dates=["arr"])
    df = df.sort_index().loc[:H_THROUGH]
    if not df.index.is_unique or len(df) != 371 or df.index.max() != H_THROUGH:
        raise ValueError("Expected the same 371 Hachijo arrivals as the public model")
    cols = df.columns.drop("cancel").tolist()
    prior = []
    # Calibration uses only scores from earlier out-of-time predictions.
    for month in pd.period_range("2026-03", "2026-11", freq="M"):
        train = df[df.index < month.start_time - DAY]
        held = df[df.index.to_period("M") == month]
        _, logits = fit(train, cols, variant, 1.0)
        prior.append(held[["cancel"]].assign(logit=logits(held)))
    hist = pd.concat(prior)
    w = weights(hist.index, H_THROUGH + DAY, variant)
    if w is None:
        w = 1.0
    shift = brentq(
        lambda offset: ((expit(hist.logit + offset) - hist.cancel) * w).sum() + offset,
        -40,
        40,
    )
    model, _ = fit(df, cols, variant, 1.0)
    model["intercept"] += shift
    print("Hachijo", variant, "calibration", shift, "n", len(df), "oof", len(hist))
    return {"through": str(H_THROUGH.date()), "model": model}


def miyake(path, archive, variant="B"):
    inputs = pd.read_csv(path / "ferry_island_history.csv", parse_dates=["date"])
    inputs = inputs[inputs.date <= M_THROUGH]
    waves = pd.read_csv(archive / "waves.csv", parse_dates=["date"])
    waves = waves[(waves.lead == 1) & (waves.date <= M_THROUGH)]
    hours = ["w22", "w23", "w0", "w1", "w2", "w3", "w4", "w5"]
    night = pd.read_csv(archive / "miyake_night.csv", parse_dates=["date"])
    night = night[night.date <= M_THROUGH]
    fields = ["date", "source", "w5"]
    extra = waves[fields + ["w14"]].merge(
        night[["date", "source", *hours]], on=fields, validate="one_to_one"
    )
    df = inputs.merge(extra, on=["date", "w5"], validate="one_to_one")
    if (
        len(df) != 398
        or not df.date.is_unique
        or df[hours + ["w14"]].isna().any().any()
    ):
        raise ValueError("Expected complete matched Miyake inputs")
    df = df.set_index("date").sort_index()
    df["night_drop"] = (df[hours].max(axis=1) - df.w5).round(6)
    df["day_drop"] = (df.w5 - df.w14).clip(lower=0).round(6)
    base = ["w5", "peak", "pressure"]
    features = {
        "base": base,
        "night": [*base, "night_drop"],
        "daytime": [*base, "day_drop"],
    }
    result = {}
    for leg, size in [("miyake_am", 393), ("miyake_pm", 390)]:
        train = df.dropna(subset=[*base, leg])
        if len(train) != size or train.index.max() != M_THROUGH:
            raise ValueError("Miyake training data differ from the public model")
        train = train.assign(cancel=1 - train[leg])
        result[leg] = {"through": str(M_THROUGH.date())}
        for name, cols in features.items():
            result[leg][name], _ = fit(train, cols, variant, 0.5)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path("flight_forecast"))
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        models = {"hachijo_am": hachijo(args.data), **miyake(args.data, args.archive)}
    args.output.write_text(
        json.dumps(models, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
