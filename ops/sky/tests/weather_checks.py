"""Offline checks for the island and seaward weather input."""

import io
import json
import math
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import weather

START = date(2026, 12, 30)
FIRST = "2026-12-30T00:00"


def _sample():
    times = [
        (datetime(2026, 12, 30, tzinfo=weather.JST) + timedelta(hours=h)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        for h in range(192)
    ]
    rows = []
    for i in range(4):
        row = {
            "hourly": {"time": times},
            "hourly_units": {"time": "iso8601"},
            "utc_offset_seconds": 32400,
        }
        if i:
            row["location_id"] = i
        for name, model in weather.MODELS.items():
            for field, (param, unit) in weather.FIELDS.items():
                value = i + 2
                if field == "vis":
                    value = 14200 if name == "GFS" else None
                    if value is None:
                        unit = "undefined"
                key = f"{param}_{model}"
                row["hourly_units"][key] = unit
                row["hourly"][key] = [value] * len(times)
        rows.append(row)
    return rows


class WeatherTests(unittest.TestCase):
    def test_offshore_distance_and_bearing(self):
        points = weather._locations(243)
        self.assertEqual(points[0], {"lat": 33.115, "lon": 139.782})
        lat1, lon1 = map(math.radians, weather.ORIGIN)
        for p, expected in zip(points[1:], [20, 50, 100], strict=True):
            lat, lon = math.radians(p["lat"]), math.radians(p["lon"])
            self.assertLess(lat, lat1)
            self.assertLess(lon, lon1)
            angle = math.acos(
                math.sin(lat1) * math.sin(lat)
                + math.cos(lat1) * math.cos(lat) * math.cos(lon1 - lon)
            )
            self.assertAlmostEqual(angle * 6371, expected, delta=0.001)

    def test_one_request_then_offline_read_and_safe_refresh(self):
        payload = _sample()
        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(weather, "CACHE", Path(d)),
            patch.object(weather, "urlopen") as fetch,
        ):
            fetch.return_value = io.BytesIO(json.dumps(payload).encode())
            snapshot = weather.forecasts(START, 243)
            self.assertEqual(weather.forecasts(START, 243.0), snapshot)
            fetch.assert_called_once()
            query = parse_qs(urlsplit(fetch.call_args.args[0].full_url).query)
            self.assertEqual(query["end_date"], ["2027-01-06"])
            self.assertEqual(query["cell_selection"], ["nearest"])
            self.assertEqual(query["wind_speed_unit"], ["ms"])
            self.assertEqual(len(query["longitude"][0].split(",")), 4)
            self.assertEqual(set(snapshot["models"]), {"JMA", "GFS", "ECMWF"})
            self.assertEqual(snapshot["models"]["GFS"][3][FIRST]["vis"], 14.2)
            self.assertIsNone(snapshot["models"]["JMA"][0][FIRST]["vis"])
            self.assertEqual(snapshot["models"]["ECMWF"][1][FIRST]["wind"], 3)
            self.assertEqual(len(snapshot["models"]["GFS"][0]), 192)
            fetch.return_value = io.BytesIO(b"[]")
            with self.assertRaises(ValueError):
                weather.forecasts(START, 243, refresh=True)
            self.assertEqual(weather.forecasts(START, 243), snapshot)
            self.assertEqual(fetch.call_count, 2)

    def test_invalid_measurement_is_not_treated_as_clear(self):
        self.assertIsNone(weather._value("rain", -0.03))
        self.assertIsNone(weather._value("low", None))
        self.assertIsNone(weather._value("wind", float("inf")))
        self.assertIsNone(weather._value("mid", 101))
        self.assertEqual(weather._value("dew", -10), -10)
        self.assertEqual(weather._value("rain", 0), 0)

    def test_reject_wrong_units_clock_and_location(self):
        rows = _sample()
        for data, key, bad in (
            (rows[2]["hourly_units"], "wind_speed_10m_gfs_seamless", "km/h"),
            (rows[0], "utc_offset_seconds", 0),
            (rows[3], "location_id", 2),
            (rows[1]["hourly"], "time", [FIRST]),
        ):
            with (
                self.subTest(key=key),
                patch.dict(data, {key: bad}),
                self.assertRaises(ValueError),
            ):
                weather._decode(START, weather._locations(243), "stamp", rows)
