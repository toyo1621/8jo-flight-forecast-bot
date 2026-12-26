"""Short-lived marine inputs. Never cache rendered pages or operating notices."""

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path

from flight_forecast.app_config import JST
from flight_forecast.ferry_alerts import ORIGINAL
from flight_forecast.ferry_weather import ISLANDS, PASSAGES

MAX_AGE = timedelta(hours=2)
logger = logging.getLogger(__name__)


def _matching_trip(record, missing, now):
    captured = datetime.fromisoformat(record["captured"])
    if captured.tzinfo is None or not timedelta(0) <= now - captured <= MAX_AGE:
        return None
    captured = captured.astimezone(JST)
    trip = record["trip"]
    lead = (date.fromisoformat(missing["dep"]) - captured.date()).days
    if not (
        trip["arr"] == missing["arr"] and trip["dep"] == missing["dep"]
        and trip["lead"] == lead and 0 <= lead < 11
        and trip["air_source"] and 800 <= trip["hachijo_msl_hpa"] <= 1100
        and all(
            0 <= trip[name + "_m"] <= 40 and 0 < trip[name + "_s"] <= 60
            for name in ("miyake", "mikura", "hachijo")
        )
        and len(trip["route"]) == len(PASSAGES)
        and all(
            p["hr"] == hour and p["island"] == ISLANDS[site]
            and p["leg"] == ("往路" if hour <= 9 else "復路")
            and p["north"] is (site >= 3)
            and 0 <= p["ec_hs"] <= 40 and 0 < p["ec_t"] <= 60
            and (p["ec_d"] is None or 0 <= p["ec_d"] <= 360)
            and (p.get("gust") is None or 0 <= p["gust"] <= 120)
            for p, (hour, site) in zip(trip["route"], PASSAGES, strict=True)
        )
        and trip["allmax"] == max(p["ec_hs"] for p in trip["route"] if p["hr"] in ORIGINAL)
    ):
        return None
    # The page index shifts at midnight. The source model and caps must not.
    return {**trip, "lead": missing["lead"], "forecast_lead": lead, "cached_at": captured}


def fill_missing(now: datetime, weather: list[dict], path: Path | None):
    if path is None or all(t["route"] for t in weather):
        return
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return
    except (ValueError, OSError):
        logger.warning("船の直近予報を読み取れません。")
        return
    if not isinstance(rows, dict):
        return
    for idx, trip in enumerate(weather):
        if trip["route"] or trip["arr"] not in rows:
            continue
        try:
            previous = _matching_trip(rows[trip["arr"]], trip, now)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if previous:
            weather[idx] = previous


def save_weather(now: datetime, weather: list[dict], path: Path | None):
    """Write only after rendering. A partial refresh never renews an older entry."""
    if path is None or not any(t["route"] and "cached_at" not in t for t in weather):
        return
    rows = {}
    for row in weather:
        if row["route"]:
            trip = row.copy()
            captured = trip.pop("cached_at", now)
            trip["lead"] = trip.pop("forecast_lead", trip["lead"])
            trip.pop("port_scores", None)
            rows[trip["arr"]] = {"captured": captured.isoformat(), "trip": trip}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(rows, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        temporary.replace(path)
    except (OSError, ValueError, TypeError):
        logger.warning("船の直近予報を保存できませんでした。")
