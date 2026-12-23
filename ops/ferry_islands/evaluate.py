"""Offline study. Run in the same directory as waves.csv and records/outcomes.csv."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

P = Path(__file__).resolve().parent
HOURS = {"miyake_am": 5, "miyake_pm": 14, "mikura_am": 6, "mikura_pm": 13}
SPLIT = "2026-09-01"
FEATURES = {
    "height": ["height"],
    "period": ["height", "period"],
    "route": ["height", "period", "peak"],
    "pressure": ["height", "period", "peak", "pressure"],
    "angle": ["height", "period", "east", "north"],
    "direction": ["height", "period", "peak", "east", "north"],
    "all": ["height", "period", "peak", "pressure", "east", "north"],
    "morning": ["w5", "peak", "pressure"],
}


def load():
    src = pd.read_csv(P / "waves.csv", parse_dates=["date"])
    y = pd.read_csv(P / "records/outcomes.csv", parse_dates=["date"])
    if not y.date.is_unique or not y[list(HOURS)].isin([0, 1, np.nan]).all().all():
        raise ValueError("Expected a unique date and binary or missing outcomes")
    if src.duplicated(["date", "lead"]).any() or not src.lead.between(1, 11).all():
        raise ValueError("Invalid date or horizon")
    src = src.merge(y, on="date", validate="many_to_one")
    src["peak"] = src[["w5", "w6", "w9", "w13", "w14"]].max(axis=1, skipna=False)
    src["asof"] = src.date - pd.to_timedelta(src.lead, unit="D")
    dated = src[src.source != "previous_day1"]
    runs = (
        pd.to_datetime(dated.source, utc=True)
        .dt.tz_convert("Asia/Tokyo")
        .dt.tz_localize(None)
    )
    if not (runs < dated["asof"]).all():
        raise ValueError("Forecast cycle must predate the prediction day in Japan")
    return src.sort_values(["asof", "date"])


def prepare(src, name):
    h = HOURS[name]
    f = src.dropna(subset=[name]).copy()
    f["height"] = f["w" + str(h)]
    f["period"] = f["t" + str(h)]
    theta = np.deg2rad(f["d" + str(h)])
    f["east"] = f.height * np.sin(theta)
    f["north"] = f.height * np.cos(theta)
    f["miss"] = 1 - f[name]
    return f


def fit(tr, cols):
    use = tr.dropna(subset=cols)
    model = make_pipeline(
        StandardScaler(), LogisticRegression(C=0.5, tol=1e-9, max_iter=1000)
    )
    model.fit(use[cols], use.miss)
    return model


def walk(src, name):
    frame = prepare(src, name)
    archive = frame[frame.lead == 1]
    test = frame[frame.source != "previous_day1"]
    folds = []
    for m, group in test.groupby(test["asof"].dt.to_period("M")):
        tr = archive[archive.date < m.start_time]
        assert tr.date.max() < group["asof"].min() and tr.date.is_unique
        block = group[["date", "lead", "asof", "miss"]].copy()
        block["series"] = name
        block["mean"] = tr.miss.mean()
        for key, cols in FEATURES.items():
            known = group[cols].notna().all(axis=1)
            if not known.any():
                continue
            model = fit(tr, cols)
            block.loc[known, key] = model.predict_proba(group.loc[known, cols])[:, 1]
        folds.append(block)
    return pd.concat(folds)


def errors(df):
    return df[["mean", *FEATURES]].sub(df.miss, axis="index").pow(2)


def choose(dev):
    """Compare Mikura models with a common feature set across both calls."""
    one = dev[dev.lead == 1]

    # Use the same complexity per island, but distinct fitted coefficients per call.
    # Simpler variant wins if within .002 of the lowest development loss.
    def select(g, fields):
        bs = errors(g)[fields].mean()
        return next(k for k in fields if bs[k] <= bs.min() + 0.002)

    near = select(one, [k for k in FEATURES if k != "morning"])
    long = select(dev[dev.lead.isin([2, 3])], list(FEATURES)[:4])
    return near, long


def selections(df):
    d = df[df.date <= SPLIT]
    # Follow-up candidate evaluated after initial run; not an untouched test.
    return {
        "miyake": ("morning", "morning"),
        "mikura": choose(d[d.series.str.startswith("mikura")]),
    }


def coefficients(frame, cols):
    tr = frame.dropna(subset=cols)
    model = fit(tr, cols)
    weights = model[1].coef_[0] / model[0].scale_
    return {
        "n": len(tr),
        "miss": int(tr.miss.sum()),
        "through": str(tr.date.max().date()),
        "intercept": float(model[1].intercept_[0]),
        "features": {
            k: [float(mu), float(w)] for k, mu, w in zip(cols, model[0].mean_, weights)
        },
        "bounds": {
            k: [float(tr[k].min()), float(tr[k].max())]
            for k in cols
            if k not in ("east", "north", "am_east", "am_north")
        },
    }


def mikura_trial(src, predictions):
    """Compare the two forecasts for tomorrow's noon call. Never use morning outcomes."""
    archive = prepare(src[src.lead == 1], "mikura_pm")
    archive["am_height"] = archive.w6
    archive["am_period"] = archive.t6
    archive["am_east"] = archive.w6 * np.sin(np.deg2rad(archive.d6))
    archive["am_north"] = archive.w6 * np.cos(np.deg2rad(archive.d6))
    cols = FEATURES["angle"] + ["am_height", "am_period", "am_east", "am_north"]

    pm = predictions[(predictions.series == "mikura_pm") & (predictions.lead == 1)]
    trial = pm[["date", "asof", "miss", "selected"]].merge(
        archive[["date", "d6", "d13", *cols]], on="date", validate="one_to_one"
    )
    # Compare raw probabilities before applying the public display rules.
    trial["dual"] = np.nan
    for month, group in trial.groupby(trial["asof"].dt.to_period("M")):
        tr = archive[archive.date < month.start_time]
        valid = group.dropna(subset=cols)
        if not valid.empty:
            model = fit(tr, cols)
            trial.loc[valid.index, "dual"] = model.predict_proba(valid[cols])[:, 1]
    gap = abs((trial.d6 - trial.d13 + 180) % 360 - 180)
    trial["eligible"] = (trial.am_height >= trial.height) & (gap <= 90)
    increase = trial.eligible & (trial.dual > trial.selected)
    trial["conditional"] = trial.selected.where(~increase, trial.dual)
    trial.to_csv(P / "mikura_trial.csv", index=False)
    for start in ("2026-04-14", "2026-09-02", "2026-11-01"):
        sample = trial[trial.date >= start]
        for key in ("selected", "dual", "conditional"):
            p = sample[key].dropna()
            y = sample.loc[p.index, "miss"]
            print(
                "Mikura PM",
                start,
                key,
                len(p),
                "Brier",
                round(((p - y) ** 2).mean(), 5),
                "missed",
                ((p < 0.5) & (y == 1)).sum(),
                "false alerts",
                ((p >= 0.5) & (y == 0)).sum(),
            )

    (P / "ferry_mikura_trial.json").write_text(
        json.dumps(coefficients(archive, cols), indent=2, allow_nan=False) + "\n"
    )


def mikura_v2(src):
    """Train the four optional components from pre-departure forecasts only."""
    hourly = pd.read_csv(P / "mikura_morning.csv", parse_dates=["date"])
    hours = range(3, 10)
    keys = ["date", "source", "w6", "t6", "d6"]
    fields = [f"{p}{h}" for h in hours for p in "wtd"]
    # Require a single run and an exact match with the route's 06:00 sample.
    data = src.loc[
        src.lead == 1, [*keys, "w13", "t13", "d13", "mikura_am", "mikura_pm"]
    ].merge(
        hourly[["date", "source", *fields]],
        on=keys,
        how="left",
        validate="one_to_one",
    )
    for h in hours:
        if not (
            data[f"w{h}"].between(0, 40)
            & data[f"t{h}"].between(0, 60, inclusive="right")
            & data[f"d{h}"].between(0, 360)
        ).all():
            raise ValueError("Missing or inconsistent 03:00–09:00 forecast")
    am = prepare(data, "mikura_am")
    pm = prepare(data, "mikura_pm")
    angle = FEATURES["angle"]
    window = am.copy()
    window["height"] = am[[f"w{h}" for h in hours]].mean(axis=1)
    window["period"] = am[[f"t{h}" for h in hours]].mean(axis=1)
    for k, func in (("east", np.sin), ("north", np.cos)):
        window[k] = sum(am[f"w{h}"] * func(np.deg2rad(am[f"d{h}"])) for h in hours) / 7

    earlier = src[src.lead == 2].set_index("date").w6
    am["decrease"] = (am.date.map(earlier) - am.w6).clip(lower=0)
    if am.decrease.count() < 70:
        raise ValueError("Insufficient paired Mikura morning forecasts")
    pm["turn"] = np.hypot(
        pm.east - pm.w6 * np.sin(np.deg2rad(pm.d6)),
        pm.north - pm.w6 * np.cos(np.deg2rad(pm.d6)),
    )
    joint = pd.concat(
        [am.assign(pm=0, direction=am.d6), pm.assign(pm=1, direction=pm.d13)]
    )
    joint["sin2"] = joint.height * np.sin(2 * np.deg2rad(joint.direction))
    joint["cos2"] = joint.height * np.cos(2 * np.deg2rad(joint.direction))
    models = {
        "window": coefficients(window, angle),
        "revision": coefficients(am, angle + ["decrease"]),
        "change": coefficients(pm, angle + ["turn"]),
        "joint": coefficients(joint, angle + ["pm", "sin2", "cos2"]),
    }
    for k in ("sin2", "cos2"):
        del models["joint"]["bounds"][k]
    (P / "ferry_mikura_v2.json").write_text(
        json.dumps(models, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def miyake_trial(src):
    """Reproduce the next-day comparison with the same archived hourly wave run."""
    hours = ["w22", "w23", "w0", "w1", "w2", "w3", "w4", "w5"]
    night = pd.read_csv(P / "miyake_night.csv", parse_dates=["date"])
    if (
        night.date.duplicated().any()
        or not night[hours].apply(lambda values: values.between(0, 40)).all().all()
    ):
        raise ValueError("Expected one complete 22:00–05:00 forecast per arrival")
    archive = src[src.lead == 1].merge(
        night[["date", "source", *hours]],
        on=["date", "source", "w5"],
        validate="one_to_one",
        how="left",
    )
    if archive[hours].isna().any().any():
        raise ValueError(
            "Night and route forecasts must match in date, run and 05:00 height"
        )
    archive["night_drop"] = (archive[hours].max(axis=1) - archive.w5).round(6)
    archive["day_drop"] = (archive.w5 - archive.w14).clip(lower=0).round(6)
    fields = FEATURES["morning"]
    variants = {"night": fields + ["night_drop"], "daytime": fields + ["day_drop"]}
    params, folds = {}, []
    for leg in ("am", "pm"):
        frame = prepare(archive, "miyake_" + leg)
        params[leg] = {k: coefficients(frame, v) for k, v in variants.items()}
        test = frame[frame.source != "previous_day1"]
        for month, group in test.groupby(test["asof"].dt.to_period("M")):
            tr = frame[frame.date < month.start_time]
            out = group[["date", "asof", "miss"]].copy()
            out["leg"] = leg
            for key, cols in {"base": fields, **variants}.items():
                use = tr.dropna(subset=cols)
                out[key] = fit(use, cols).predict_proba(group[cols])[:, 1]
                out[key + "_ok"] = (
                    (group[cols] >= use[cols].min()) & (group[cols] <= use[cols].max())
                ).all(axis=1)
            out["max3"] = out[["base", *variants]].max(axis=1)
            candidates = [out[k].where(out[k + "_ok"]) for k in variants]
            out["use_if_valid"] = (
                pd.concat([out.base, *candidates], axis=1)
                .max(axis=1)
                .where(out.base_ok)
            )
            folds.append(out)
    pd.concat(folds).to_csv(P / "miyake_trial.csv", index=False)
    (P / "ferry_miyake_trial.json").write_text(
        json.dumps(params, indent=2, allow_nan=False) + "\n"
    )


def export(src, sels):
    obj = {}
    for name in HOURS:
        s = prepare(src[src.lead == 1], name)
        models = {}
        for stage, key in zip(["next", "later"], sels[name.split("_")[0]]):
            if stage == "later" and key == sels[name.split("_")[0]][0]:
                continue
            models[stage] = coefficients(s, FEATURES[key])
        obj[name] = models
    (P / "island_models.json").write_text(
        json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + chr(10)
    )


if __name__ == "__main__":
    src = load()
    df = pd.concat([walk(src, name) for name in HOURS])
    sels = selections(df)
    print("Exploratory Miyake and development-selected Mikura", sels)
    df["selected"] = df.apply(
        lambda r: r[sels[r.series.split("_")[0]][int(r.lead > 1)]], axis=1
    )
    assert df.selected.notna().all()
    test = df.loc[(df["asof"] >= SPLIT) & (df.lead == 1)]
    print(errors(test).groupby(test.series).mean().round(5))
    stats = test.assign(
        brier=(test.selected - test.miss) ** 2,
        missed=(test.selected < 0.5) & (test.miss == 1),
        false_alerts=(test.selected >= 0.5) & (test.miss == 0),
        correct=(test.selected >= 0.5) == test.miss,
        baseline=(test.miss - test["mean"]) ** 2,
    )
    print(
        stats.groupby("series")
        .agg(
            n=("miss", "size"),
            cancel=("miss", "sum"),
            missed=("missed", "sum"),
            false_alerts=("false_alerts", "sum"),
            accuracy=("correct", "mean"),
            brier=("brier", "mean"),
            baseline=("baseline", "mean"),
        )
        .round(5)
        .to_string()
    )
    df.to_csv(P / "predictions.csv", index=False)
    export(src, sels)
    mikura_trial(src, df)
    if (P / "miyake_night.csv").is_file():
        miyake_trial(src)
    if (P / "mikura_morning.csv").is_file():
        mikura_v2(src)
