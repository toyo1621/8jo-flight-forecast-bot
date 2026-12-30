"""Hourly Open-Meteo weather around Hachijojima, by source model and distance."""

import json
import math
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

JST = timezone(timedelta(hours=9))
ORIGIN = (33.115, 139.782)
OFFSETS = (0, 20, 50, 100)
MODELS = {"JMA": "jma_seamless", "GFS": "gfs_seamless", "ECMWF": "ecmwf_ifs025"}
FIELDS = {
    "low": ("cloud_cover_low", "%"),
    "mid": ("cloud_cover_mid", "%"),
    "high": ("cloud_cover_high", "%"),
    "cover": ("cloud_cover", "%"),
    "rain": ("precipitation", "mm"),
    "temp": ("temperature_2m", "°C"),
    "rh": ("relative_humidity_2m", "%"),
    "dew": ("dew_point_2m", "°C"),
    "vis": ("visibility", "m"),
    "wind": ("wind_speed_10m", "m/s"),
}
ENDPOINT = "https://api.open-meteo.com/v1/forecast"
CACHE = Path(__file__).resolve().parent / "data"


def _locations(az):
    """Great-circle destinations, in order from the island toward sunset."""
    phi, lam = map(math.radians, ORIGIN)
    theta = math.radians(az)
    sites = []
    for distance in OFFSETS:
        arc = distance / 6371.0
        lat = math.asin(
            math.sin(phi) * math.cos(arc)
            + math.cos(phi) * math.sin(arc) * math.cos(theta)
        )
        lon = lam + math.atan2(
            math.sin(theta) * math.sin(arc) * math.cos(phi),
            math.cos(arc) - math.sin(phi) * math.sin(lat),
        )
        sites.append(
            {"lat": round(math.degrees(lat), 5), "lon": round(math.degrees(lon), 5)}
        )
    return sites


def _download(start, sites):
    query = urlencode(
        {
            "latitude": ",".join(str(p["lat"]) for p in sites),
            "longitude": ",".join(str(p["lon"]) for p in sites),
            "cell_selection": "nearest",
            "elevation": ",".join("nan" for _ in sites),
            "hourly": ",".join(v[0] for v in FIELDS.values()),
            "models": ",".join(MODELS.values()),
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=7)).isoformat(),
            "timezone": "Asia/Tokyo",
            "wind_speed_unit": "ms",
        }
    )
    request = Request(
        ENDPOINT + "?" + query, headers={"User-Agent": "8jo-sky-prototype/1.0"}
    )
    try:
        with urlopen(request, timeout=35) as response:
            return json.load(response)
    except HTTPError as exc:
        if exc.code == 400:
            raise ValueError(exc.read(512).decode("utf-8", "replace")) from exc
        raise


def _value(field, number):
    if not isinstance(number, (int, float)) or not math.isfinite(number):
        return None
    if field in ("low", "mid", "high", "cover", "rh") and not 0 <= number <= 100:
        return None
    if field in ("rain", "wind", "vis") and number < 0:
        return None
    return number / 1000 if field == "vis" else float(number)


def _decode(start, sites, retrieved, rows):
    if len(rows) != len(sites):
        raise ValueError("Open-Meteo did not return all sites")
    origin = datetime.combine(start, datetime.min.time())
    times = [
        (origin + timedelta(hours=h)).isoformat(timespec="minutes")
        for h in range(8 * 24)
    ]
    models = {name: [] for name in MODELS}
    for index, row in enumerate(rows):
        hourly = row["hourly"]
        if row.get("location_id", 0) != index:
            raise ValueError("Open-Meteo site order changed")
        if row["utc_offset_seconds"] != 9 * 3600 or hourly["time"] != times:
            raise ValueError("Expected eight full days in JST")
        for name, model in MODELS.items():
            site = {stamp: {} for stamp in times}
            for field, (param, unit) in FIELDS.items():
                key = f"{param}_{model}"
                values = hourly[key]
                # Unsupported visibility is explicitly null with "undefined" units.
                if row["hourly_units"][key] != unit and any(
                    v is not None for v in values
                ):
                    raise ValueError(f"Unexpected unit for {key}")
                for entry, val in zip(site.values(), values, strict=True):
                    entry[field] = _value(field, val)
            models[name].append(site)
    return {"retrieved": retrieved, "locations": sites, "models": models}


def forecasts(start: date, az: float, refresh=False) -> dict:
    """Return eight JST days at 0, 20, 50, 100 km, reusing the dated snapshot.

    Distances follow a single true-north bearing for all days. Sites are query
    coordinates, not precise observing stations. Wind in m/s, visibility in km,
    rain in mm for the preceding hour. Unknown or invalid observations are None.
    Explicit refresh preserves the old file if download or validation fails.
    """
    if not math.isfinite(az):
        raise ValueError("Expected a finite azimuth")
    az = round(az, 2) % 360
    sites = _locations(az)
    path = CACHE / f"weather-{start.isoformat()}-{az:.2f}.json"
    if not refresh and path.exists():
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        return _decode(start, sites, snapshot["retrieved"], snapshot["response"])

    rows = _download(start, sites)
    stamp = datetime.now(JST).isoformat(timespec="seconds")
    result = _decode(start, sites, stamp, rows)
    CACHE.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=CACHE, encoding="utf-8", delete=False) as f:
        json.dump(
            {"retrieved": stamp, "response": rows},
            f,
            allow_nan=False,
            ensure_ascii=False,
        )
    Path(f.name).replace(path)
    return result
