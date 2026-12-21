"""Paired, aggregate-only gust-ratio experiment for Hachijo flight forecasts.

Uses the exact publication, outcome and window selection in risk_evaluation.
No training, table writes, publication, row-level output or file exports.
"""

import json
from collections import defaultdict
from datetime import date, timedelta
from random import Random
from unittest.mock import patch

from flight_forecast import app_config as cfg
from flight_forecast import forecast_evaluation as fe
from flight_forecast import risk_evaluation as risk

TODAY = date(2026, 12, 21)
START = fe._six_month_start(TODAY)
RECENT = TODAY - timedelta(days=30)
# Multipliers on the *size of the gust deduction* before wind overlap.
# low is the primary rule. Other variants and thresholds are sensitivity checks.
RULES = {
    "half": lambda r: 0.5,
    "low": lambda r: 0.5 if r < 2 else 1.0,
    "low25": lambda r: 0.5 if r < 2.5 else 1.0,
    "high": lambda r: 1.5 if r >= 2.5 else 1.0,
    "both": lambda r: 0.5 if r < 2 else 1.5 if r >= 2.5 else 1.0,
    "reverse": lambda r: 0.5 if r >= 2.5 else 1.0,
}
NAMES = ("current", *RULES, "same_budget")


def replay(row):
    reference = risk._replay(row)
    if reference is None:
        return None
    w = risk._object(row["weather_json"])
    w = risk._object(w.get("weather", w))
    detail = risk._object(row["factor_breakdown_json"])
    base = detail["base_probability"]
    storm = (
        detail["typhoon_factor"]
        if detail.get("typhoon_adjustment_status") == "applied"
        else 1
    )
    terms, _ = risk._terms(w)

    def score(k):
        factors = terms.copy()
        if "gust" in terms:
            factors["gust"] = round(1 - (1 - terms["gust"]) * k, 6)
        value = base * round(risk._multiplier(factors), 6) * storm
        return round(min(cfg.MAX_PROBABILITY, value), 1)

    existing = reference["scores"]["current"]
    assert score(1) == existing
    v, g = w["wind_speed"], w["wind_gusts"]
    ratio = g / v if v >= 4 and 10 <= g < 20 and g >= v else None
    zone = (
        "guard"
        if ratio is None
        else "lt2"
        if ratio < 2
        else "2to25"
        if ratio < 2.5
        else "ge25"
    )
    band = (
        "under10" if g < 10 else "10to15" if g < 15 else "15to20" if g < 20 else "ge20"
    )
    for name, rule in RULES.items():
        reference["scores"][name] = (
            score(rule(ratio)) if ratio is not None else existing
        )
    # Control: match the total score increase for 'low', within each gust band.
    # No outcomes used. Diagnostic only, not an implementable future rule.
    reference.update(zone=zone, band=band, weak=v < 4, unit=score)
    return reference


def control(rows):
    for row in rows:
        row["scores"]["same_budget"] = row["scores"]["current"]
    for band in ("10to15", "15to20"):
        subset = [r for r in rows if r["zone"] != "guard" and r["band"] == band]
        if not subset:
            continue
        target = sum(r["scores"]["low"] for r in subset)
        lo, hi = 0.5, 1
        for _ in range(16):
            k = (lo + hi) / 2
            if sum(r["unit"](k) for r in subset) > target:
                lo = k
            else:
                hi = k
        k = min(
            (lo, hi, 0.5, 1),
            key=lambda n: abs(sum(r["unit"](n) for r in subset) - target),
        )
        for row in subset:
            row["scores"]["same_budget"] = row["unit"](k)


def block_intervals(rows):
    # Resample paired losses, keeping all flights from one week together.
    weeks = defaultdict(list)
    for row in rows:
        weeks[row["date"].isocalendar()[:2]].append(row)
    if len(weeks) < 3:
        return {}
    blocks = list(weeks.values())
    rng = Random(20261221)
    counts = [len(b) for b in blocks]
    draws = [rng.choices(range(len(blocks)), k=len(blocks)) for _ in range(5000)]
    sizes = [sum(counts[i] for i in d) for d in draws]

    def loss(r, name):
        return (r["scores"][name] / 100 - r["outcome"]) ** 2

    estimates = {}
    for model, baseline in [
        *[(k, "current") for k in NAMES[1:]],
        ("low", "same_budget"),
    ]:
        sums = [sum(loss(r, model) - loss(r, baseline) for r in b) for b in blocks]
        deltas = sorted(
            sum(sums[i] for i in d) / size for d, size in zip(draws, sizes, strict=True)
        )
        estimates[model + "-" + baseline] = [round(deltas[i], 7) for i in (124, 4874)]
    return estimates


def stats(rows, full=False):
    control(rows)
    out = risk._comparison(rows, NAMES)
    if full and rows:
        out.update(
            first=min(r["date"] for r in rows).isoformat(),
            last=max(r["date"] for r in rows).isoformat(),
            intervals=block_intervals(rows),
        )
    return out


def per_window(candidates, end):
    rows = [s for r in candidates if (s := replay(r)) is not None]
    assert len({(r["date"], r["flight"]) for r in rows}) == len(rows)
    out = {
        "all": stats(rows, True),
        "earlier": stats([r for r in rows if r["date"] < RECENT]),
        "recent": stats([r for r in rows if r["date"] >= RECENT]),
    }
    # Report conditional cancellation frequencies only in aggregate.
    counts = {
        "weak": risk._counts([r for r in rows if r["weak"]]),
        "unscorable": len(candidates) - len(rows),
    }
    for band in ("10to15", "15to20", "combined"):
        for zone in ("lt2", "2to25", "ge25"):
            subset = [
                r
                for r in rows
                if (band == "combined" or band == r["band"]) and r["zone"] == zone
            ]
            counts[f"{band}-{zone}"] = risk._counts(subset)
    out["strata"] = counts
    return out


def evaluate(data, history):
    rows, _ = fe.partition_evaluable_predictions(data)
    times = (
        "prediction_generated_at",
        "published_at",
        "weather_valid_at",
        "weather_retrieved_at",
        "result_recorded_at",
    )
    typed = (
        {**r, **{k: fe._parse_timestamp(r.get(k)) for k in times}}
        for r in rows
        if r.get("model") == cfg.JMA_MODEL_NAME
    )
    # Reuse selection exactly; only the summarizer is replaced in memory.
    with patch.object(risk, "_window_summary", per_window):
        report = risk.review(typed, history, START, TODAY - timedelta(days=1))
    return report["windows"]


def main():
    if cfg.FORECAST_CONFIG_VERSION != "2026-12-19-visibility-southerly":
        raise ValueError("Unexpected reference version")
    history = fe.fetch_risk_history(TODAY)
    rows = fe.fetch_prediction_outcomes((TODAY - START).days + 1)
    windows = evaluate(rows, history)
    for window, sections in windows.items():
        for section, values in sections.items():
            print(
                "GUST_METRICS "
                + json.dumps(
                    [window, section, values], allow_nan=False, separators=(",", ":")
                )
            )
    if not windows["before_flight"]["all"]["flights"]:
        raise ValueError("No matched forecasts")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:  # noqa: BLE001 - no sensitive exception data
        # The public job must never emit exceptions containing query or row data.
        print("Evaluation unavailable:", type(error).__name__)
        raise SystemExit(1) from None
