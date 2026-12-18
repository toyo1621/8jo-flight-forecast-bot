import logging
import math
from datetime import datetime

import requests

from flight_forecast.clients.http import request_with_retries


def _validate_times(times):
    if not isinstance(times, list) or not times:
        raise ValueError("気象データの時刻配列が正しくありません。")
    parsed = []
    for value in times:
        if not isinstance(value, str):
            raise TypeError("気象データの時刻型が正しくありません。")
        try:
            parsed.append(datetime.fromisoformat(value))
        except ValueError as exc:
            raise ValueError("気象データの時刻形式が正しくありません。") from exc
    if len(set(parsed)) != len(parsed):
        raise ValueError("気象データに重複時刻があります。")


def _valid_number(value, minimum=None, maximum=None):
    if value is None:
        return True
    if isinstance(value, bool):
        return False
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    if not math.isfinite(number):
        return False
    return not (
        (minimum is not None and number < minimum)
        or (maximum is not None and number > maximum)
    )


def _validate_weather_value(key, value):
    ranges = {
        "wind_speed_10m": (0, None),
        "wind_direction_10m": (0, 360),
        "wind_gusts_10m": (0, None),
        "cloud_cover_low": (0, 100),
        "visibility": (0, None),
        "precipitation": (0, None),
        "pressure_msl": (0, None),
        "surface_pressure": (0, None),
    }
    minimum, maximum = ranges.get(key, (None, None))
    if not _valid_number(value, minimum, maximum):
        raise ValueError(f"気象データの数値範囲が正しくありません: {key}")


def select_evenly(values, limit):
    if limit is None or len(values) <= limit:
        return values
    if limit <= 1:
        return values[:limit]
    indices = [round(index * (len(values) - 1) / (limit - 1)) for index in range(limit)]
    return [values[index] for index in indices]


def meters_to_km(value):
    return round(value / 1000, 1) if value is not None else None


def _optional_hourly_value(hourly, key, index):
    values = hourly.get(key)
    if not isinstance(values, list) or index >= len(values):
        return None
    return values[index]


def parse_deterministic_response(payload):
    hourly = payload.get("hourly", {}) if isinstance(payload, dict) else {}
    if not isinstance(hourly, dict):
        raise ValueError("気象データの構造が正しくありません。")  # noqa: TRY004
    times = hourly.get("time", [])
    required = {
        "wind_speed_10m",
        "wind_direction_10m",
        "cloud_cover_low",
        "precipitation",
    }
    _validate_times(times)
    if any(
        not isinstance(hourly.get(key), list) or len(hourly[key]) != len(times)
        for key in required
    ):
        raise ValueError("気象データの構造が正しくありません。")

    # Open-Meteo may return a negative hourly total (e.g. -0.02 mm).
    # Keep that reading missing to distinguish it from a dry hour.
    precipitation = hourly["precipitation"].copy()
    missing = 0
    for index, value in enumerate(precipitation):
        if isinstance(value, (int, float)) and math.isfinite(value) and value < 0:
            precipitation[index] = None
            missing += 1
    if missing:
        logging.getLogger(__name__).warning("Negative precipitation marked missing for %d hour(s)", missing)
        hourly = {**hourly, "precipitation": precipitation}

    weather_by_time = {}
    for index, timestamp in enumerate(times):
        for key in required | {"wind_gusts_10m", "visibility", "pressure_msl", "surface_pressure"}:
            _validate_weather_value(key, _optional_hourly_value(hourly, key, index))
        weather_by_time[timestamp] = {
            "wind_speed": hourly["wind_speed_10m"][index],
            "wind_direction": hourly["wind_direction_10m"][index],
            "wind_gusts": _optional_hourly_value(hourly, "wind_gusts_10m", index),
            "cloud_cover_low": hourly["cloud_cover_low"][index],
            "visibility": meters_to_km(_optional_hourly_value(hourly, "visibility", index)),
            "precipitation": hourly["precipitation"][index],
            "pressure_msl": _optional_hourly_value(hourly, "pressure_msl", index),
            "surface_pressure": _optional_hourly_value(hourly, "surface_pressure", index),
        }
    return weather_by_time


def fetch_deterministic_forecast(
    model,
    latitude,
    longitude,
    endpoint,
    forecast_days,
    request_get=None,
    timeout=10,
):
    params = {
        "latitude": latitude,
        "longitude": longitude,
        "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m,cloud_cover_low,visibility,precipitation,pressure_msl,surface_pressure",
        "wind_speed_unit": "ms",
        "timezone": "Asia/Tokyo",
        "forecast_days": forecast_days,
    }
    if model:
        params["models"] = model
    request_get = request_get or requests.get
    response = request_with_retries(request_get, endpoint, params, timeout)
    return parse_deterministic_response(response.json())


def _member_id(model, suffix):
    member_number = suffix.removeprefix("_member") or "base"
    return f"{model}:{member_number}"


def parse_ensemble_response(payload, model, variables, max_members=None):
    hourly = payload.get("hourly", {}) if isinstance(payload, dict) else {}
    if not isinstance(hourly, dict):
        raise ValueError("アンサンブル予報の構造が正しくありません。")  # noqa: TRY004
    times = hourly.get("time", [])
    if not variables:
        raise ValueError("アンサンブル予報の変数がありません。")
    member_key = variables[0]
    suffixes = [
        key.removeprefix(member_key)
        for key in hourly
        if key == member_key or key.startswith(f"{member_key}_member")
    ]
    suffixes = select_evenly(suffixes, max_members)
    _validate_times(times)
    if not suffixes:
        raise ValueError("アンサンブル予報の構造が正しくありません。")

    ensembles_by_time = {}
    for index, timestamp in enumerate(times):
        members = []
        for suffix in suffixes:
            keys = [f"{variable}{suffix}" for variable in variables]
            if any(
                not isinstance(hourly.get(key), list) or index >= len(hourly[key])
                for key in keys
            ):
                continue
            values = [hourly[key][index] for key in keys]
            if any(value is None for value in values):
                continue
            try:
                for variable, value in zip(variables, values):
                    _validate_weather_value(variable, value)
            except ValueError:
                continue
            weather = {
                variable.removesuffix("_10m"): value
                for variable, value in zip(variables, values)
            }
            weather["_model"] = model
            weather["_member_id"] = _member_id(model, suffix)
            if "visibility" in weather:
                weather["visibility"] = meters_to_km(weather["visibility"])
            members.append(weather)
        ensembles_by_time[timestamp] = members
    return ensembles_by_time


def fetch_ensemble_model(
    model,
    variables,
    max_members,
    latitude,
    longitude,
    endpoint,
    forecast_days,
    request_get=None,
    timeout=20,
):
    response = request_with_retries(
        request_get or requests.get,
        endpoint,
        params={
            "latitude": latitude,
            "longitude": longitude,
            "hourly": ",".join(variables),
            "models": model,
            "wind_speed_unit": "ms",
            "timezone": "Asia/Tokyo",
            "forecast_days": forecast_days,
        },
        timeout=timeout,
    )
    return parse_ensemble_response(response.json(), model, variables, max_members)
