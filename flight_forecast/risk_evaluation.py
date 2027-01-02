"""Paired, evaluation-only JMA replays. No forecast writes or fitting."""
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from statistics import fmean

from flight_forecast import app_config as cfg
from flight_forecast.flight_metadata import (
    FLIGHT_DISPLAY_NAMES,
    OPERATED_STATUSES,
    VALID_STORED_STATUSES,
    normalize_status,
)
from flight_forecast.history_selection import valid_number, valid_wind
from flight_forecast.wind_factors import combine_wind_factors, gust_transition

DIRECTIONAL = ("southerly", "northeast_gust")
WET = ("visibility", "low_cloud", "precipitation")
FACTORS = (*DIRECTIONAL, "wind", "gust", *WET)
# Last target date in the analysis that motivated this trial. Keep the
# proposed raw multipliers fixed, even if the production settings change.
TRIAL_CUTOFF = date(2026, 12, 16)
TRIAL_SCENARIOS = ("previous", "visibility_2_to_5", "southerly_small_medium", "visibility_southerly", "current")
# Ordered least to most severe. Use the production configuration, not the
# historical effective products (which may already include a second penalty).
BANDS = {
    "wind": ("wind_speed", (
        (cfg.WIND_RISK_MS, cfg.WIND_PROBABILITY_MULTIPLIER),
        (cfg.MODERATE_WIND_RISK_MS, cfg.MODERATE_WIND_PROBABILITY_MULTIPLIER),
        (cfg.STRONG_WIND_RISK_MS, cfg.STRONG_WIND_PROBABILITY_MULTIPLIER),
    )),
    "gust": ("wind_gusts", tuple((limit, factor) for limit, factor, _ in cfg.GUST_TIERS)),
    "visibility": ("visibility", (
        (cfg.VISIBILITY_RISK_KM, cfg.VISIBILITY_PROBABILITY_MULTIPLIER),
        (cfg.MODERATE_VISIBILITY_RISK_KM, cfg.MODERATE_VISIBILITY_PROBABILITY_MULTIPLIER),
        (cfg.SEVERE_VISIBILITY_RISK_KM, cfg.SEVERE_VISIBILITY_PROBABILITY_MULTIPLIER),
        (cfg.EXTREME_VISIBILITY_RISK_KM, cfg.EXTREME_VISIBILITY_PROBABILITY_MULTIPLIER),
    )),
    "low_cloud": ("cloud_cover_low", (
        (cfg.LOW_CLOUD_RISK_PERCENT, cfg.LOW_CLOUD_PROBABILITY_MULTIPLIER),
        (cfg.SEVERE_LOW_CLOUD_RISK_PERCENT, cfg.SEVERE_LOW_CLOUD_PROBABILITY_MULTIPLIER),
    )),
    "precipitation": ("precipitation", (
        (cfg.PRECIPITATION_RISK_MM, cfg.PRECIPITATION_PROBABILITY_MULTIPLIER),
        (cfg.SEVERE_PRECIPITATION_RISK_MM, cfg.SEVERE_PRECIPITATION_PROBABILITY_MULTIPLIER),
    )),
}


def _terms(weather, *, typhoon_penalty=False):
    """Return raw multipliers and overlapping exposure groups."""
    factors, groups = {}, set()
    for name, (field, bands) in BANDS.items():
        value = weather.get(field)
        if not valid_number(value, 100 if name == "low_cloud" else None):
            continue
        groups.add("known_" + name)
        for tier, (limit, multiplier) in reversed(list(enumerate(bands, 1))):
            if name == "visibility":
                applies = value < limit
            elif name == "low_cloud" and tier == 1:
                applies = value > limit
            else:
                applies = value >= limit
            if applies:
                factors[name] = multiplier
                groups.add(f"{name}_{tier}")
                break

    direction = weather.get("wind_direction")
    speed = weather.get("wind_speed")
    gust = weather.get("wind_gusts")
    level = cfg.directional_wind_level(speed) if valid_number(speed) else None
    if valid_number(direction, 360):
        if valid_number(gust) and cfg.is_northeast_gust(direction, gust):
            groups.add("ne_gust20")
            if level is not None:
                factors["northeast_gust"] = cfg.NORTHEAST_GUST_MULTIPLIERS[level]
                groups.add(f"northeast_gust_{level + 1}")
        elif level is not None and cfg.SOUTHERLY_WIND_MIN_DEGREES <= direction <= cfg.SOUTHERLY_WIND_MAX_DEGREES:
            level += int(direction <= cfg.SOUTHERLY_UPGRADE_MAX_DEGREES)
            if "visibility" in factors and cfg.southerly_visibility_overlap(weather["visibility"], level):
                factors["southerly"] = cfg.OVERLAP_SOUTHERLY_MULTIPLIERS[level]
                if "visibility_1" in groups:
                    factors["visibility"] = cfg.OVERLAP_MILD_VISIBILITY_MULTIPLIER
            else:
                factors["southerly"] = cfg.SOUTHERLY_MULTIPLIERS[level]
            groups.add(f"southerly_{level + 1}")
    if "gust" in factors:
        factors["gust"] = cfg.gust_factor(factors["gust"], gust)
        if valid_wind(weather):
            adjusted = cfg.adjusted_gust_factor(
                factors["gust"], direction, speed, gust,
                other_risk=typhoon_penalty or bool(factors.keys() - {"gust", "wind"}),
            )
            if adjusted != factors["gust"]:
                groups.add("gust_relief")
                factors["gust"] = adjusted
    groups.update(factors)
    if len(set(WET).intersection(factors)) >= 2:
        groups.add("wet_overlap")
    return factors, groups


def _multiplier(terms, strongest_wet=False, *, transition=None):
    wet = [terms.get(name, 1.0) for name in ("visibility", "precipitation", "low_cloud")]
    factor = min(wet) if strongest_wet else math.prod(wet)
    effective, combined = combine_wind_factors(terms, transition)
    if transition is not None:
        return factor * combined
    # Match forecast_engine's multiplication order at six-decimal rounding ties.
    return math.prod(effective.values(), start=factor)


def _object(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def _replay(row, *, days_out=None):
    payload = _object(row.get("weather_json"))
    weather = _object(payload.get("weather", payload))
    if not valid_wind(weather):
        return None
    detail = _object(row.get("factor_breakdown_json"))
    base = detail.get("base_probability")
    if not valid_number(base, 100):
        return None
    storm = detail.get("typhoon_factor") if detail.get("typhoon_adjustment_status") == "applied" else 1
    if not valid_number(storm, 1):
        return None
    terms, groups = _terms(weather, typhoon_penalty=storm < 1)
    transition = gust_transition(
        weather["wind_direction"], weather["wind_speed"], weather["wind_gusts"], days_out,
        other_risk=storm < 1 or bool(terms.keys() - {"gust", "wind"}),
    )
    if transition is not None:
        groups.add("gust_transition")

    def score(factors, strongest_wet=False):
        value = base * round(_multiplier(factors, strongest_wet, transition=transition), 6) * storm
        return round(min(cfg.MAX_PROBABILITY, value), 1)

    scores = {
        "published": row["probability"],
        "current": score(terms),
        "no_weather": score({}),
        "strongest_wet": score(terms, strongest_wet=True),
    }
    # Hold gust handling fixed while comparing the pre-2026-12-19 visibility and southerly terms.
    previous = terms.copy()
    visibility, south = {}, {}
    if "visibility_1" in groups:
        previous["visibility"] = 0.90
        visibility["visibility"] = 0.95
    elif "visibility_2" in groups:
        previous["visibility"] = 0.80
        visibility["visibility"] = 0.90
    if "southerly_1" in groups:
        previous["southerly"] = 0.95
        south["southerly"] = 0.975
    elif "southerly_2" in groups:
        previous["southerly"] = 0.90
        south["southerly"] = 0.95
    if visibility and south:
        groups.add("trial_overlap")
    scores["previous"] = score(previous)
    scores["visibility_2_to_5"] = score(previous | visibility)
    scores["southerly_small_medium"] = score(previous | south)
    scores["visibility_southerly"] = score(previous | visibility | south)
    for name in FACTORS:
        # Recombine from scratch: removing a directional penalty can restore
        # ordinary wind, and can change which of wind and gust is secondary.
        without = {k: v for k, v in terms.items() if k != name}
        scores["omit_" + name] = score(without)
        scores["half_" + name] = score({**terms, name: (1 + terms.get(name, 1)) / 2})
    # Limited trial: leave strong signals and directional penalties intact.
    mild = {name for name in ("wind", "low_cloud", "precipitation")
            if name in terms and name + "_" + str(len(BANDS[name][1])) not in groups}
    if "gust" in terms and weather["wind_gusts"] < cfg.SEVERE_GUST_RISK_MS:
        mild.add("gust")
    softened = {name: (1 + v) / 2 if name in mild else v for name, v in terms.items()}
    scores["half_mild"] = score(softened)
    scores["half_mild_alone"] = score(softened if set(terms) == mild else terms)
    scores["half_all"] = score({name: (1 + v) / 2 for name, v in terms.items()})
    if storm < 1:
        groups.add("storm_applied")
    if row.get("config_version") == cfg.FORECAST_CONFIG_VERSION:
        groups.add("current_version")
    return {"date": row["target_date"], "flight": row["flight_number"], "outcome": row["outcome"],
            "groups": groups, "scores": scores}


def _counts(rows):
    return {
        "flights": len(rows),
        "days": len({r["date"] for r in rows}),
        "non_operated": sum(1 - r["outcome"] for r in rows),
        "non_operated_days": len({r["date"] for r in rows if not r["outcome"]}),
    }


def _grouped(rows):
    groups = defaultdict(list)
    for row in rows:
        for name in sorted(row["groups"]):
            groups[name].append(row)
    return groups


def history_summary(history, start, end):
    """Stored collection-time weather is for frequencies only, never replay input."""
    flights = defaultdict(list)
    for row in history:
        key = (row["date"], row["flight_number"])
        status = normalize_status(row["status"])
        if (start <= key[0] <= end and key[1] in FLIGHT_DISPLAY_NAMES
                and status in VALID_STORED_STATUSES and row.get("outcome_state") in (None, "confirmed")):
            flights[key].append((status, row))

    results = []
    statuses = Counter()
    legacy = 0
    for (day, _), records in flights.items():
        if len(records) != 1:
            continue
        status, weather = records[0]
        statuses[status] += 1
        legacy += int(weather.get("outcome_state") is None)
        _, groups = _terms(weather)
        results.append({"date": day, "groups": groups, "outcome": int(status in OPERATED_STATUSES)})
    return {
        **_counts(results), "statuses": dict(statuses), "legacy": legacy,
        "duplicate_flights_excluded": len(flights) - len(results),
        "groups": {name: _counts(items) for name, items in _grouped(results).items()},
    }


def _mean(numbers):
    return round(fmean(numbers), 6) if numbers else None


def _metrics(rows, name):
    loss = []
    missed, false_alerts = 0, 0
    by_class = {0: [], 1: []}
    weekly_differences = defaultdict(list)
    for row in rows:
        score = row["scores"][name]
        result = row["outcome"]
        loss.append((score / 100 - result) ** 2)
        by_class[result].append(loss[-1])
        week = row["date"].isocalendar()[:2]
        reference = (row["scores"]["current"] / 100 - result) ** 2
        weekly_differences[week].append(loss[-1] - reference)
        missed += int(score >= 75 and result == 0)
        false_alerts += int(score < cfg.LOW_PROBABILITY_THRESHOLD and result == 1)
    total = sum(sum(deltas) for deltas in weekly_differences.values())
    leave_out = [(total - sum(deltas)) / (len(rows) - len(deltas))
                 for deltas in weekly_differences.values() if len(deltas) < len(rows)]
    return {
        "leave_one_week_out_delta": [round(min(leave_out), 6), round(max(leave_out), 6)] if leave_out else None,
        "brier": _mean(loss), "non_operated_brier": _mean(by_class[0]),
        "operated_brier": _mean(by_class[1]), "non_operated_ge75": missed,
        "operated_lt60": false_alerts, "mean_score": _mean([r["scores"][name] for r in rows]),
        "changed": sum(r["scores"][name] != r["scores"]["current"] for r in rows),
        "new_non_operated_ge75": sum(not r["outcome"] and r["scores"]["current"] < 75 <= r["scores"][name]
                                     for r in rows),
    }


def _comparison(rows, scenarios=None):
    return {
        **_counts(rows),
        "always_operated_brier": _mean([1 - r["outcome"] for r in rows]),
        "scenarios": {name: _metrics(rows, name) for name in (scenarios or rows[0]["scores"])} if rows else {},
    }


def _trial_summary(rows):
    overlap = [r for r in rows if "trial_overlap" in r["groups"]]
    return {
        **_comparison(rows, TRIAL_SCENARIOS),
        "overlap": _comparison(overlap, TRIAL_SCENARIOS),
        "by_flight": {
            f: _comparison([r for r in rows if r["flight"] == f], TRIAL_SCENARIOS)
            for f in FLIGHT_DISPLAY_NAMES
        },
    }


def _window_summary(candidates, end):
    # Select before replay validation. Never backfill a missing input with
    # a different forecast or with weather recorded at collection time.
    rows = []
    for row in candidates:
        generated = row["prediction_generated_at"].astimezone(cfg.JST).date()
        result = _replay(row, days_out=(row["target_date"] - generated).days)
        if result is not None:
            rows.append(result)
    recent_start = end - timedelta(days=29)
    groups = {}
    for name, items in _grouped(rows).items():
        factor = name.rsplit("_", 1)[0] if name[-1].isdigit() else name
        scenarios = ["published", "current", "no_weather"]
        if factor in FACTORS:
            scenarios.extend(["omit_" + factor, "half_" + factor])
        if name == "wet_overlap":
            scenarios.append("strongest_wet")
        groups[name] = {**_counts(items), **{key: _metrics(items, key) for key in scenarios}}
    return {
        **_comparison(rows),
        "trial": {
            "through_cutoff": _trial_summary([r for r in rows if r["date"] <= TRIAL_CUTOFF]),
            "after_cutoff": _trial_summary([r for r in rows if r["date"] > TRIAL_CUTOFF]),
        },
        "missing_inputs": len(candidates) - len(rows),
        "first_date": min(r["date"] for r in rows).isoformat() if rows else None,
        "last_date": max(r["date"] for r in rows).isoformat() if rows else None,
        "groups": groups,
        "earlier": _comparison([r for r in rows if r["date"] < recent_start]),
        "last_30_days": _comparison([r for r in rows if r["date"] >= recent_start]),
        "by_flight": {f: _comparison([r for r in rows if r["flight"] == f]) for f in FLIGHT_DISPLAY_NAMES},
    }


def review(eligible, history, start, end):
    """Use one eligible snapshot per date/flight/window. Inputs are typed UTC instants."""
    selected = {"morning": {}, "evening_before": {}, "before_flight": {}, "three_days_before": {}}
    duplicates = {key for key, count in Counter((r["date"], r["flight_number"]) for r in history).items()
                  if count > 1}
    for row in eligible:
        day, flight = row["target_date"], row["flight_number"]
        if (row["model"] != cfg.JMA_MODEL_NAME or not start <= day <= end
                or (day, flight) in duplicates or flight not in FLIGHT_DISPLAY_NAMES or row.get("publication_status") != "published"
                or row.get("outcome_state") not in (None, "confirmed")):
            continue
        generated, published = row["prediction_generated_at"], row["published_at"]
        valid, collected = row["weather_valid_at"], row.get("result_recorded_at")
        if (not published or not row["weather_retrieved_at"]
                or not row["weather_retrieved_at"] <= generated <= published < valid
                or (collected and published >= collected)):
            continue
        midnight = datetime.combine(day, time(), cfg.JST)
        windows = {
            "three_days_before": (midnight - timedelta(days=3), midnight - timedelta(days=3) + timedelta(hours=6, minutes=55)),
            "morning": (midnight, midnight + timedelta(hours=6, minutes=55)),
            "evening_before": (midnight - timedelta(hours=8), midnight - timedelta(hours=2)),
            "before_flight": (valid - timedelta(hours=6), valid - timedelta(minutes=90)),
        }
        for name, (lower, upper) in windows.items():
            if lower <= generated and published <= upper:
                slot = selected[name]
                key = (day, flight)
                order = (generated, row["snapshot_id"])
                if key not in slot or order > slot[key][0]:
                    slot[key] = (order, row)
    return {
        "config_version": cfg.FORECAST_CONFIG_VERSION,
        "trial_cutoff": TRIAL_CUTOFF.isoformat(),
        "history": history_summary(history, start, end),
        "windows": {name: _window_summary([item[1] for item in slot.values()], end)
                    for name, slot in selected.items()},
    }


def trial_markdown(risk):
    lines = [
        "", "### 視程2km以上5km未満と南風小・中の組み合わせ（JMA）", "",
        "突風の補正は全案で共通です。旧版からの試算は視程3〜5km未満で0.95、2〜3km未満で0.90、南風は小0.975、中0.95です。",
        "現行では視程2〜3km未満を0.80とし、視程2〜5km未満と南風小・中が重なれば両方の旧係数を使います。",
        "直近半年のうち、案の検討に使った" + risk["trial_cutoff"] + "までと、その後を分けます。",
        "末尾の2列は旧版から現行への件数の変化です。", "",
        "| 期間 | 時点 | 便数 | 両条件該当 | 旧版 | 視程のみ | 南風のみ | 一律併用 | 現行 | 75点以上で欠航等 | 60点未満で運航 |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for period, title in [("through_cutoff", "検討期間"), ("after_cutoff", "追加分")]:
        for name, label in WINDOWS:
            sample = risk["windows"][name]["trial"][period]
            metrics = sample["scenarios"]
            if not metrics:
                continue
            previous, current = metrics["previous"], metrics["current"]
            values = [title, label, str(sample["flights"]), str(sample["overlap"]["flights"])]
            values.extend(str(metrics[k]["brier"]) for k in TRIAL_SCENARIOS)
            values.extend(f"{previous[k]} → {current[k]}" for k in ("non_operated_ge75", "operated_lt60"))
            lines.append("| " + " | ".join(values) + " |")
    return lines


WINDOWS = (("three_days_before", "3日前6時55分"), ("evening_before", "前日22時"),
           ("morning", "当日6時55分"), ("before_flight", "予報対象の90分前"))


def markdown(risk):
    history = risk["history"]
    lines = [
        "", "## 気象リスク係数の比較（JMA・直近半年）", "",
        (f"運航結果は{history['flights']}便（うち従来形式の記録{history['legacy']}便）。"
        f"欠航・引き返しは{history['non_operated']}便。収集時の気象は件数の集計だけに使います。"),
        "", ("当時の基礎値と台風補正を固定し、当時の予報入力に現在の気象係数と比較案を適用した試算です。"
        "対象時刻までに公開確認できた予測を各便1件に絞ります。小さいほど誤差の少ない値です。"), "",
        "| 時点（日本時間） | 便数 | 欠航等 | 当時の公開値 | 現行係数の試算 | 軽い減点を半減 | 気象減点なし |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, label in WINDOWS:
        window = risk["windows"][name]
        metrics = window["scenarios"]
        if metrics:
            lines.append(
                f"| {label} | {window['flights']} | {window['non_operated']} | {metrics['published']['brier']} "
                f"| {metrics['current']['brier']} | {metrics['half_mild']['brier']} | {metrics['no_weather']['brier']} |"
            )
    lines.extend([
        "", "### 当日朝の条件別比較", "",
        ("条件に該当した同一便で、指定した係数だけを変えた場合を比較します。条件には重複があります。"
        "方向別の補正を外しても通常の風速・突風の補正は残ります。"), "",
        "| 条件 | 半年の収集時の該当便（欠航等） | 朝の予報の該当便（欠航等） | 現行 | 減点半減 | 係数を外す |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for name, label in [("visibility", "視程"), ("southerly", "南風"), ("northeast_gust", "北東風"),
                        ("wind", "平均風速"), ("gust", "突風"), ("low_cloud", "低層雲"), ("precipitation", "降水")]:
        stored = history["groups"].get(name)
        group = risk["windows"]["morning"]["groups"].get(name)
        counts = [f"{g['flights']}（{g['non_operated']}）" if g else "0" for g in (stored, group)]
        scores = [str(group[k]["brier"]) if group else "—" for k in ("current", "half_" + name, "omit_" + name)]
        lines.append("| " + " | ".join([label, *counts, *scores]) + " |")
    lines.append("\n少数例や係数の重複に注意。公開スコアの自動変更は行いません。")
    return lines
