import math
from datetime import datetime, timedelta

from flight_forecast.app_config import (
    FORECAST_DAYS,
    JST,
    LOW_PROBABILITY_THRESHOLD,
    directional_wind_level,
    flights_on,
    is_northeast_gust,
    probability_symbol,
    winter_schedule,
)
from flight_forecast.history_selection import valid_wind

MODEL_PROBABILITY_DISPLAY = (
    ("gfs_probability", "gfs_risk", "GFS", "static/flags/us.svg", "US"),
    ("ecmwf_probability", "ecmwf_risk", "ECMWF", "static/flags/eu.svg", "EU"),
    ("jma_probability", "jma_risk", "JMA", "static/flags/jp.svg", "JP"),
)

WEATHER_FACTOR_LABELS = {
    "visibility": "視程", "southerly": "南風", "wind": "強風",
    "gust": "突風", "northeast_gust": "北東風",
    "low_cloud": "低層雲", "precipitation": "降水",
}


def score_factor_labels(weather_factors, typhoon_factor=None):
    factors = [(WEATHER_FACTOR_LABELS.get(k, k), v) for k, v in (weather_factors or {}).items()]
    return [
        f"{label} ×{value:g}" for label, value in [*factors, ("台風", typhoon_factor)]
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    ]


def build_forecast_board(days, today):
    near, week = [], []
    board = {"reference_date": today.isoformat(), "near": near, "week": week,
             "winter_schedule": winter_schedule(today)}
    by_date = {day["date"]: day for day in days}
    dates = [today + timedelta(days=offset) for offset in range(FORECAST_DAYS)]
    board["schedule"] = flights_on(dates[3])
    board["mixed_week"] = board["schedule"] != flights_on(dates[-1])
    if not any(date.isoformat() in by_date for date in dates):
        return board
    for offset, date in enumerate(dates):
        key = date.isoformat()
        day = by_date.get(key) or {
            "date": key, "date_label": f"{date.month}/{date.day}", "weekday": "月火水木金土日"[date.weekday()],
            "flights": [], "missing_day": True,
        }
        if offset <= 2:
            near.append({**day, "relative_label": ("今日", "明日", "明後日")[offset]})
        else:
            by_number = {f["raw_number"]: f for f in day["flights"]}
            slots = []
            for spec in flights_on(date):
                flight = by_number.get(spec["number"])
                labels = score_factor_labels(
                    flight.get("weather_factors"),
                    flight.get("typhoon_factor") if flight.get("typhoon_adjustment_status") == "applied" else None,
                ) if flight else []
                slots.append({"spec": spec, "flight": flight, "factors": labels})
            week.append({**day, "offset": offset, "slots": slots})
    return board


def probability_tone(value):
    if value is None:
        return "unavailable"
    return "ok" if value >= LOW_PROBABILITY_THRESHOLD else "low"


def decorate_flight_for_display(flight):
    decorated = dict(flight)
    probability = flight.get("probability")
    calculation_status = flight.get("calculation_status")
    if calculation_status is None:
        calculation_status = "available" if probability is not None else "unavailable"
    decorated["calculation_status"] = calculation_status
    decorated["probability_symbol"] = probability_symbol(probability)
    decorated["is_low_probability"] = (
        calculation_status == "available"
        and probability is not None
        and probability < LOW_PROBABILITY_THRESHOLD
    )
    if (
        calculation_status in {"available", "insufficient_history"}
        and (flight.get("service_announcement") or {}).get("status") != "cancelled"
        and valid_wind(flight)
        and is_northeast_gust(flight["wind_direction"], flight["wind_gusts"])
    ):
        level = directional_wind_level(flight["wind_speed"])
        decorated["northeast_gust_notice"] = (
            f"北東風リスク{('小', '中', '大')[level]}"
            if level is not None and calculation_status == "available"
            else "北東寄りの風に注意"
        )
    decorated["model_probabilities"] = []
    for field, risk_field, label, flag_path, flag_alt in MODEL_PROBABILITY_DISPLAY:
        value = flight.get(field)
        if value is None:
            continue
        risk = flight.get(risk_field) or "特になし"
        decorated["model_probabilities"].append(
            {
                "label": label,
                "probability": value,
                "symbol": probability_symbol(value),
                "tone": probability_tone(value),
                "risk": risk,
                "risk_tone": "ok" if risk == "特になし" else "alert",
                "flag_path": flag_path,
                "flag_alt": flag_alt,
            }
        )
    return decorated


def flight_display_end(date_string, arrival_time):
    arrival = datetime.strptime(f"{date_string}T{arrival_time}", "%Y-%m-%dT%H:%M").replace(tzinfo=JST)
    return arrival + timedelta(minutes=30)


def active_forecast_days(days):
    """Filter display-ended flights without changing the saved calculation."""
    result = []
    for day in days:
        flights = [f for f in day["flights"] if f.get("calculation_status") != "expired"]
        if flights or not day["flights"]:
            result.append({**day, "flights": flights})
    return result
