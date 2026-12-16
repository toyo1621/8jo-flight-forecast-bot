"""Public, read-only scores derived from the same three days as the home board."""

from datetime import datetime, timedelta

from flight_forecast.app_config import (
    JST,
    MAX_PROBABILITY,
    flights_on,
    probability_symbol,
)
from flight_forecast.presentation import flight_display_end

STATUS_LABELS = {
    "available": "予測表示中",
    "expired": "予測表示終了",
    "cancelled": "欠航発表あり",
    "unavailable": "算出不可",
    "stale": "更新待ち",
}
DISCLAIMER = "独自の参考指標です。運航可否は最終的に機長・航空会社の判断に従ってください。"


def _valid_score(value):
    return type(value) in (float, int) and 0 <= value <= MAX_PROBABILITY


def _forecast_time(value):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return stamp.astimezone(JST) if stamp.tzinfo else None


def _short_risk(warning):
    # Only the short label shown on the card, never the forecast measurements.
    if not warning or warning in ("なし", "特になし"):
        return None
    first, more, _ = warning.partition("、")
    label = first.split("(")[0].split("（")[0].strip()
    return label + (" ほか" if more else "")


def _status(flight, score, generated, expires, end):
    if (flight.get("service_announcement") or {}).get("status") == "cancelled":
        return "cancelled"
    if flight.get("calculation_status") == "expired" or generated >= end:
        return "expired"
    if not expires or generated >= expires:
        return "stale"
    if flight.get("calculation_status") != "available" or not _valid_score(score):
        return "unavailable"
    return "available"


def build_score_feed(board, *, updated_at, generated_at, artifact_id, site_url):
    generated = datetime.fromisoformat(generated_at).astimezone(JST)
    updated = _forecast_time(updated_at)
    if updated and updated > generated:
        updated = None
    # Tie freshness to the weather fetch, including during cache fallback.
    expires = None
    if updated:
        expires = updated + timedelta(minutes=150 if 6 <= updated.hour < 21 else 270)

    rows = []
    for day in board["near"]:
        date = day["date"]
        by_number = {f["raw_number"]: f for f in day["flights"]}
        for spec in flights_on(date):
            number = spec["number"]
            flight = by_number.get(number, {})
            end = flight_display_end(date, spec["time"])
            score = flight.get("probability")
            status = _status(flight, score, generated, expires, end)
            available = status == "available"
            comparisons = {}
            for model in ("GFS", "ECMWF"):
                value = flight.get(f"{model.lower()}_probability")
                comparisons[model] = value if available and _valid_score(value) else None
            rows.append(
                {
                    "date": date,
                    "flight": number,
                    "status": status,
                    "status_label": STATUS_LABELS[status],
                    "score": score if available else None,
                    "model_scores": comparisons,
                    "grade": probability_symbol(score) if available else None,
                    "risk": _short_risk(flight.get("warning_msg"))
                    if available
                    else None,
                    "display_until": min(end, expires).isoformat()
                    if available
                    else None,
                    "detail_url": f"{site_url}forecast/{date}/#flight-{date}-{number}"
                    if available
                    else None,
                }
            )
    return {
        "version": 1,
        "route": "HND-HAC",
        "reference_date": board["reference_date"],
        "artifact_id": artifact_id,
        "generated_at": generated_at,
        "updated_at": updated.isoformat() if updated else None,
        "expires_at": expires.isoformat() if expires else None,
        "source": {
            "name": "八丈島便 運航の目安",
            "url": site_url,
            "guide_url": f"{site_url}api/v1/",
            "weather": "気象庁・GFS・ECMWF等の予報をOpen-Meteo経由で取得し、当サイトで加工",
            "weather_url": "https://open-meteo.com/",
            "weather_license": "https://creativecommons.org/licenses/by/4.0/",
            "history": "公共交通オープンデータセンター提供の運航実績等を利用",
            "history_url": "https://www.odpt.org/",
        },
        "disclaimer": DISCLAIMER,
        "flights": rows,
    }
