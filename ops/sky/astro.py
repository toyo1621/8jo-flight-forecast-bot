"""Sun and Moon for Hachijojima, from local noon to the following noon.

The horizon is level at sea level. Mountain silhouettes and local refraction
variations are outside this model. All clock labels use Japan Standard Time.
"""

from datetime import date, datetime, time, timedelta, timezone
from math import degrees, radians

import ephem

JST = timezone(timedelta(hours=9))
LAT, LON = 33.115, 139.782


def _observer():
    observer = ephem.Observer()
    observer.lat = radians(LAT)
    observer.lon = radians(LON)
    observer.elevation = 0
    observer.pressure = 0  # Apply the rise/set refraction convention only once.
    return observer


def _utc(dt: datetime) -> ephem.Date:
    if dt.utcoffset() is None:
        raise ValueError("An observation time must include a time zone")
    return ephem.Date(dt.astimezone(timezone.utc).replace(tzinfo=None))


def _clock(event: ephem.Date) -> str:
    utc = event.datetime().replace(tzinfo=timezone.utc)
    return (utc.astimezone(JST) + timedelta(seconds=30)).strftime("%H:%M")


def position(dt: datetime) -> dict:
    """Geometric centre altitudes, clockwise azimuth from north, illumination %."""
    site = _observer()
    site.date = _utc(dt)
    sun, moon = ephem.Sun(site), ephem.Moon(site)
    return {
        "sun": round(degrees(sun.alt), 2),
        "moon": round(degrees(moon.alt), 2),
        "illum": round(moon.phase, 1),
        "moonAz": round(degrees(moon.az), 2) % 360,
    }


def solar(day: date) -> dict:
    """Night beginning on day. Lunar age (days) and illumination (%) at 21 JST."""
    site = _observer()
    start = _utc(datetime.combine(day, time(12), JST))
    evening = _utc(datetime.combine(day, time(21), JST))
    sun, moon = ephem.Sun(), ephem.Moon()

    # Standard 34 arcminutes of refraction and each body's apparent upper limb.
    site.horizon = radians(-34 / 60)
    sunset = site.next_setting(sun, start=start)
    sunrise = site.next_rising(sun, start=start)
    rise = site.next_rising(moon, start=start)
    setting = site.next_setting(moon, start=start)
    site.date = sunset
    sun.compute(site)
    sunset_azimuth = round(degrees(sun.az), 1) % 360

    # Astronomical twilight uses the geometric centre of the Sun.
    site.horizon = radians(-18)
    dusk = site.next_setting(sun, start=start, use_center=True)
    dawn = site.next_rising(sun, start=start, use_center=True)
    site.date = evening
    moon.compute(site)
    return {
        "sunset": _clock(sunset),
        "sunsetAz": sunset_azimuth,
        "dusk": _clock(dusk),
        "dawn": _clock(dawn),
        "sunrise": _clock(sunrise),
        "rise": _clock(rise) if rise < start + 1 else None,
        "set": _clock(setting) if setting < start + 1 else None,
        "illum": round(moon.phase, 1),
        "age": round(evening - ephem.previous_new_moon(evening), 2),
    }
