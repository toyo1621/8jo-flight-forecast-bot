"""Keep one pre-departure forecast for today's and tomorrow's island calls."""

import json
import logging
from datetime import date, datetime, time, timedelta
from math import isfinite
from pathlib import Path

from flight_forecast.app_config import JST
from flight_forecast.ferry_trial import (
    MIKURA_V2_KEY,
    MIYAKE_KEY,
    TRIAL_KEY,
    trial_history,
)

CACHE = Path(__file__).resolve().parents[1] / ".cache" / "ferry_departures.json"
DEPARTURE = time(22, 30)


def _valid(record, arrival, now):
    try:
        trip = record["trip"]
        departure = arrival - timedelta(days=1)
        captured = datetime.fromisoformat(record["captured"])
        return (
            captured.tzinfo is not None
            and captured <= now
            and captured.astimezone(JST).date() == departure
            and captured.astimezone(JST).time() < DEPARTURE
            and trip["lead"] == 0
            and trip["arr"] == arrival.isoformat()
            and trip["dep"] == departure.isoformat()
            and trip["air_source"]
            and len(trip["route"]) == 9
            and all(
                isfinite(p["ec_t"])
                and p["ec_t"] > 0
                and (p["change"] is None or isfinite(p["change"]))
                and p["leg"]
                and p["island"]
                and isinstance(p["north"], bool)
                for p in trip["route"]
            )
        )
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def load_departures(now: datetime, path: Path | None) -> dict[date, dict]:
    if path is None or not path.is_file():
        return {}
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(stored, dict):
            return {}
        days = (now.date(), now.date() + timedelta(days=1))
        return {
            day: stored[day.isoformat()]
            for day in days
            if _valid(stored.get(day.isoformat()), day, now)
        }
    except (OSError, ValueError):
        logging.getLogger(__name__).warning(
            "船の出港前予報の保存記録を読み取れません。"
        )
        return {}


def save_departure(now, records, trip, path):
    """Never overwrite yesterday's prediction with a forecast made after sailing."""
    if path is None or now.time() >= DEPARTURE or not trip["route"]:
        return
    arrival = now.date() + timedelta(days=1)
    new = {"trip": trip, "captured": now.isoformat()}
    if not _valid(new, arrival, now):
        return
    payload = {key.isoformat(): value for key, value in records.items()}
    payload[arrival.isoformat()] = new
    previous = records.get(now.date())
    earlier = None
    if previous and _valid(previous, now.date(), now):
        earlier = previous["trip"].get("mikura_lead2")
    for key in (MIYAKE_KEY, TRIAL_KEY, MIKURA_V2_KEY):
        try:
            payload[key] = trial_history(path, now, trip, key, earlier=earlier)
        except Exception:
            logging.getLogger(__name__).exception(
                "%s の並行試算をスキップします。", key
            )
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
        temporary.replace(path)
    except (OSError, ValueError):
        logging.getLogger(__name__).warning("船の出港前予報を保存できませんでした。")
