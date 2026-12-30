import unittest
from datetime import date, datetime, time, timedelta, timezone

from astro import JST, position, solar


class AstroTest(unittest.TestCase):
    def test_usno_reference_events(self):
        # USNO one-day ephemeris for (33.115, 139.782), UTC+9. Small differences
        # can occur due to rounding, the chosen ephemeris and limb convention.
        day = date(2026, 12, 30)
        first = solar(day)
        for actual, reference in [
            (first["sunset"], "16:43"),
            (first["rise"], "23:40"),
            (first["sunrise"], "06:44"),
            (solar(day + timedelta(days=1))["sunset"], "16:44"),
        ]:
            observed = datetime.combine(day, time.fromisoformat(actual), JST)
            expected = datetime.combine(day, time.fromisoformat(reference), JST)
            self.assertLessEqual(abs(observed - expected), timedelta(minutes=1))
        self.assertAlmostEqual(first["sunsetAz"], 242.7, delta=0.5)
        self.assertTrue(19 < first["age"] < 23)

    def test_midnight_and_new_year(self):
        # The civil date Dec 31 has no moonrise. Its observing night includes
        # the rise early on January 1 and excludes the preceding morning's set.
        day = date(2026, 12, 31)
        data = solar(day)
        self.assertLess(data["rise"], data["dawn"])
        instant = datetime.combine(
            day + timedelta(days=1), time.fromisoformat(data["rise"]), JST
        )
        self.assertAlmostEqual(position(instant)["moon"], -0.83, delta=0.2)

    def test_events_outside_observing_window_are_absent(self):
        self.assertIsNone(solar(date(2027, 1, 1))["set"])
        self.assertIsNone(solar(date(2027, 1, 17))["rise"])

    def test_twilight_and_illumination(self):
        for day in (date(2026, 6, 21), date(2026, 12, 21)):
            data = solar(day)
            self.assertLess(data["sunset"], data["dusk"])
            self.assertLess(data["dawn"], data["sunrise"])
            for key, offset in (("dusk", 0), ("dawn", 1)):
                dt = datetime.combine(
                    day + timedelta(days=offset), time.fromisoformat(data[key]), JST
                )
                self.assertAlmostEqual(position(dt)["sun"], -18, delta=0.15)
            dt = datetime.combine(day, time(21), JST)
            values = position(dt)
            self.assertEqual(values, position(dt.astimezone(timezone.utc)))
            self.assertEqual(values["illum"], data["illum"])
            self.assertTrue(0 <= values["moonAz"] < 360)

    def test_reject_naive_datetimes(self):
        with self.assertRaises(ValueError):
            position(datetime(2026, 12, 30, 21))  # noqa: DTZ001
