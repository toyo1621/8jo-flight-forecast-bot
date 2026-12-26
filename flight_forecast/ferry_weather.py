"""Open-Meteo inputs for eleven departures, sampled on each arrival day in JST."""

import logging
from datetime import date, datetime, time, timedelta
from math import pi

import requests

from flight_forecast.clients.http import request_with_retries

MARINE = "https://marine-api.open-meteo.com/v1/marine"
FORECAST = "https://api.open-meteo.com/v1/forecast"
ISLANDS = ("八丈島", "三宅島", "御蔵島", "大島", "新島")
OFFSHORE = (
    (33.15, 139.87),
    (34.08, 139.48),
    (33.89, 139.56),
    (34.75, 139.65),
    (34.37, 139.55),
)
HACHIJO = (33.115, 139.78)
# Hours and island indices. Oshima and Niijima are approximate passages, not calls.
PASSAGES = ((3, 3), (4, 4), (5, 1), (6, 2), (9, 0), (13, 2), (14, 1), (15, 4), (16, 3))
PRESSURE_SOURCES = {
    "jma_msm": "気象庁 MSM",
    "jma_gsm": "気象庁 GSM",
    "ecmwf_ifs025": "ECMWF IFS",
}
WAVES = {
    "hs": ("wave_height", "m"),
    "t": ("wave_period", "s"),
    "d": ("wave_direction", "°"),
}
EXTRAS = {
    **WAVES,
    "ww": ("wind_wave_height", "m"),
    "wt": ("wind_wave_period", "s"),
    "wd": ("wind_wave_direction", "°"),
    "sw": ("swell_wave_height", "m"),
    "st": ("swell_wave_period", "s"),
    "sd": ("swell_wave_direction", "°"),
    "u": ("ocean_current_velocity", "m/s"),
    "ud": ("ocean_current_direction", "°"),
}
LIMITS = {"m": (0, 40), "s": (0, 60), "°": (0, 360), "m/s": (0, 10), "hPa": (800, 1100)}


def _number(value, low, high):
    return type(value) in (float, int) and low <= value <= high


def _sites(client, url, locations, times, *, tolerance=0.08, connect_timeout=8, **query):
    params = {
        "latitude": ",".join(str(lat) for lat, _ in locations),
        "longitude": ",".join(str(lon) for _, lon in locations),
        **query,
        "forecast_days": 12,
        "timezone": "Asia/Tokyo",
    }
    # The connection timeout covers TLS handshakes on GitHub-hosted runners.
    response = request_with_retries(client.get, url, params, timeout=(connect_timeout, 10))
    payload = response.json()
    sites = [payload] if isinstance(payload, dict) else payload
    if not isinstance(sites, list) or len(sites) != len(locations):
        raise ValueError("船の予報地点数が一致しません。")
    for site, (lat, lon) in zip(sites, locations, strict=True):
        # Marine grids snap to neighboring cells. Check order before indexing.
        if not (
            isinstance(site, dict)
            and _number(site.get("latitude"), lat - tolerance, lat + tolerance)
            and _number(site.get("longitude"), lon - tolerance, lon + tolerance)
            and site.get("timezone") == "Asia/Tokyo"
            and site.get("utc_offset_seconds") == 32400
            and isinstance(site.get("hourly"), dict)
            and isinstance(site.get("hourly_units"), dict)
            and site["hourly"].get("time") == times
        ):
            raise ValueError("船の予報地点または日本時間の時系列が一致しません。")
    return sites


def _value(site, index, key, unit, limits=None):
    if site is None or site["hourly_units"].get(key) != unit:
        return None
    series = site["hourly"].get(key)
    if not isinstance(series, list) or len(series) != len(site["hourly"]["time"]):
        return None
    value = series[index]
    return value if _number(value, *(limits or LIMITS[unit])) else None


def _extras(site, index):
    values = {}
    for alias, (name, unit) in EXTRAS.items():
        model = "meteofrance_currents" if alias in ("u", "ud") else "meteofrance_wave"
        values[alias] = _value(site, index, f"{name}_{model}", unit)
    # Match the original display at the boundary of the wave forecast. Some
    # series still include periods for hours with no corresponding wave heights.
    if values["hs"] is None:
        values = dict.fromkeys(EXTRAS)
    values.pop("d")
    values["flux"] = None
    if values["hs"] is not None and values["t"]:
        values["flux"] = (
            1025 * 9.81**2 / (64 * pi * 1000) * values["hs"] ** 2 * values["t"]
        )
    return values


def _trip(today, lead, wam, air, extras, winds, *, gfs=False):
    departure = today + timedelta(days=lead)
    arrival = departure + timedelta(days=1)
    start = 24 * (lead + 1)
    model = "jma_msm" if lead < 2 else "jma_gsm" if lead < 10 else "ecmwf_ifs025"
    pressure = _value(air, start + 9, "pressure_msl_" + model, "hPa")
    if gfs:
        model = "gfs_global"
        pressure = _value(air, start + 9, "pressure_msl", "hPa")
    elif pressure is None and model != "ecmwf_ifs025":
        # Some JMA runs do not extend to the required 09:00 JST. Never shift
        # the requested hour to compensate for the shorter forecast.
        model = "ecmwf_ifs025"
        pressure = _value(air, start + 9, "pressure_msl_" + model, "hPa")
    if pressure is None:
        raise ValueError(f"{arrival} 9時の八丈島の海面気圧がありません。")
    trip = {
        "arr": arrival.isoformat(),
        "dep": departure.isoformat(),
        "lead": lead,
        "hachijo_msl_hpa": pressure,
        "air_source": "GFS" if gfs else PRESSURE_SOURCES[model],
        "points": [],
        "route": [],
    }
    if lead == 0:
        # For the next-day Miyake model. Use the same hourly WAM response
        # as the route, from 22:00 JST on departure day through 05:00 on arrival.
        night = [
            _value(wam[1], index, "wave_height", "m")
            for index in range(start - 2, start + 6)
        ]
        trip["miyake_night_peak"] = max(night) if None not in night else None
        # Reuse the hourly response for next morning's Mikura trial and tomorrow's
        # forecast revision. Neither field is included in the site's public payload.
        trip["mikura_window"] = [
            {
                "hr": hour,
                **{
                    "ec_" + key: _value(wam[2], start + hour, name, unit)
                    for key, (name, unit) in WAVES.items()
                },
            }
            for hour in range(3, 10)
        ]
        trip["mikura_lead2"] = {
            "arr": (arrival + timedelta(days=1)).isoformat(),
            "height": _value(wam[2], start + 24 + 6, "wave_height", "m"),
        }
    outbound = {}
    for hour, site in PASSAGES:
        index = start + hour
        point = {"hr": hour}
        for alias, (name, unit) in WAVES.items():
            point["ec_" + alias] = _value(wam[site], index, name, unit)
        height = point["ec_hs"]
        if height is None or not point["ec_t"]:
            raise ValueError(
                f"{arrival} {hour}時の{ISLANDS[site]}沖の波高または周期がありません。"
            )
        if hour <= 9:
            outbound[site] = height
        if site < 3:
            point["gust"] = _value(
                winds[site], index, "wind_gusts_10m", "m/s", (0, 120)
            )
            point.update(_extras(extras[site], index))
            trip["points"].append(point)
            tag, key = (("h", "hachijo"), ("m", "miyake"), ("k", "mikura"))[site]
            trip[f"{tag}{hour}w"] = height
            trip[f"{tag}{hour}d"] = point["ec_d"]
            if hour <= 9:
                trip[key + "_m"] = height
                trip[key + "_s"] = point["ec_t"]
        trip["route"].append(
            {
                **point,
                "island": ISLANDS[site],
                "north": site >= 3,
                "leg": "往路" if hour <= 9 else "復路",
                "change": None if hour <= 9 else round(height - outbound[site], 3),
            }
        )
    # Only the original five passages enter the calibrated model.
    trip["r_k"], trip["r_m"] = trip["k13w"], trip["m14w"]
    trip["outmax"] = max(trip["m5w"], trip["k6w"], trip["h9w"])
    trip["retmax"] = max(trip["r_k"], trip["r_m"])
    trip["allmax"] = max(trip["outmax"], trip["retmax"])
    return trip


def fetch_ferry_weather(
    today: date, *, session=None, allow_partial=False
) -> list[dict]:
    """Return JST arrival dates today+1 through today+11. Lead counts days to departure."""
    if session is not None:
        return _fetch(today, session, allow_partial)
    # Reuse the marine connection for both wave models within this build.
    with requests.Session() as client:
        return _fetch(today, client, allow_partial)


def _fetch(today, client, allow_partial):
    start = datetime.combine(today, time.min)
    times = [
        (start + timedelta(hours=i)).isoformat(timespec="minutes")
        for i in range(12 * 24)
    ]
    wam = _sites(
        client,
        MARINE,
        OFFSHORE,
        times,
        connect_timeout=15,
        models="ecmwf_wam",
        hourly=",".join(k for k, _ in WAVES.values()),
        cell_selection="sea",
    )
    (air,) = _sites(
        client,
        FORECAST,
        [HACHIJO],
        times,
        connect_timeout=15,
        models=",".join(PRESSURE_SOURCES),
        hourly="pressure_msl",
    )
    try:
        extras = _sites(
            client,
            MARINE,
            OFFSHORE[:3],
            times,
            cell_selection="sea",
            models="meteofrance_wave,meteofrance_currents",
            hourly=",".join(k for k, _ in EXTRAS.values()),
            wind_speed_unit="ms",
        )
    except (requests.RequestException, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "風浪・うねり・海流の参考予報を取得できませんでした (%s)。",
            type(exc).__name__,
        )
        extras = [None] * 3
    try:
        winds = _sites(
            client,
            FORECAST,
            OFFSHORE[:3],
            times,
            models="ecmwf_ifs",
            hourly="wind_gusts_10m",
            wind_speed_unit="ms",
            cell_selection="nearest",
        )
    except (requests.RequestException, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "船の突風予報が取得できないため補正を省略します (%s)。", type(exc).__name__
        )
        winds = [None] * 3
    trips = []
    for lead in range(11):
        try:
            trips.append(_trip(today, lead, wam, air, extras, winds))
        except ValueError as exc:
            if not allow_partial:
                raise
            logging.getLogger(__name__).warning("この着便の海況を保留します。%s", exc)
            departure = today + timedelta(days=lead)
            trips.append(
                {
                    "lead": lead,
                    "arr": (departure + timedelta(days=1)).isoformat(),
                    "dep": departure.isoformat(),
                    "route": [],
                    "hachijo_msl_hpa": None,
                }
            )
    if not any(t["route"] for t in trips):
        raise ValueError("船の海況予報が全日欠測しています。")
    # Preserve the primary WAM + JMA forecast even if a comparison feed fails.
    for trip in trips:
        if trip["route"]:
            pressure = _value(
                air, 24 * (trip["lead"] + 1) + 9, "pressure_msl_ecmwf_ifs025", "hPa"
            )
            if pressure is not None:
                trip["_ec_pressure"] = pressure
    try:
        waves = _sites(
            client,
            MARINE,
            OFFSHORE,
            times,
            tolerance=0.09,
            models="ncep_gfswave016",
            cell_selection="sea",
            hourly="wave_height,wave_period,wave_direction",
        )
        sky = _sites(
            client,
            FORECAST,
            (*OFFSHORE[:3], HACHIJO),
            times,
            tolerance=0.13,
            models="gfs_global",
            hourly="pressure_msl,wind_gusts_10m",
            wind_speed_unit="ms",
            cell_selection="nearest",
        )
        for trip in trips:
            if not trip["route"]:
                continue
            try:
                trip["_gfs"] = _trip(
                    today, trip["lead"], waves, sky[3], [None] * 3, sky[:3], gfs=True
                )
            except ValueError:
                continue
    except (requests.RequestException, ValueError) as exc:
        logging.getLogger(__name__).warning(
            "GFSの比較予報を取得できません (%s)。", type(exc).__name__
        )
    return trips
