"""
Solar geometry for flyability testing.

Implements the NOAA Solar Calculator algorithm (Meeus, *Astronomical Algorithms*,
2nd ed., as adapted by NOAA GML). Pure Python: no ephemeris kernel download, so
the repository remains runnable offline and fully reproducible.

Accuracy is ~0.01 deg in solar altitude for the years and latitudes of interest,
which is far finer than the decision boundary it feeds (a -6 deg twilight cut).

Rationale for using solar altitude rather than tabulated sunrise/sunset:
altitude is a continuous field that can be evaluated at any instant, so the same
function serves both the "is this candidate flight time flyable?" test and the
per-overpass solar context reported in the outputs.
"""

from __future__ import annotations

import datetime as dt
import math
from typing import Iterable

__all__ = ["solar_altitude_deg", "is_flyable", "daily_solar_window"]


def _julian_day(when_utc: dt.datetime) -> float:
    """Julian Day for a timezone-aware UTC datetime."""
    when = when_utc.astimezone(dt.timezone.utc)
    y, m = when.year, when.month
    day = (
        when.day
        + (when.hour + (when.minute + (when.second / 60.0)) / 60.0) / 24.0
    )
    if m <= 2:
        y -= 1
        m += 12
    a = y // 100
    b = 2 - a + (a // 4)
    return (
        math.floor(365.25 * (y + 4716))
        + math.floor(30.6001 * (m + 1))
        + day
        + b
        - 1524.5
    )


def solar_altitude_deg(when_utc: dt.datetime, lat: float, lon: float) -> float:
    """
    Solar altitude (degrees above the horizon) at an instant and location.

    Positive = sun above horizon. Values between 0 and -6 are civil twilight.
    Includes the standard atmospheric-refraction correction, so the returned
    altitude is the *apparent* altitude, consistent with how sunrise/sunset and
    civil twilight are conventionally defined.

    Parameters
    ----------
    when_utc : timezone-aware datetime (converted to UTC internally)
    lat, lon : decimal degrees, east-positive longitude
    """
    if when_utc.tzinfo is None:
        raise ValueError("when_utc must be timezone-aware")

    jd = _julian_day(when_utc)
    t = (jd - 2451545.0) / 36525.0  # Julian centuries since J2000.0

    # Geometric mean longitude and anomaly of the sun
    l0 = (280.46646 + t * (36000.76983 + t * 0.0003032)) % 360.0
    m = 357.52911 + t * (35999.05029 - 0.0001537 * t)
    m_rad = math.radians(m)

    # Equation of centre -> true longitude -> apparent longitude
    c = (
        math.sin(m_rad) * (1.914602 - t * (0.004817 + 0.000014 * t))
        + math.sin(2 * m_rad) * (0.019993 - 0.000101 * t)
        + math.sin(3 * m_rad) * 0.000289
    )
    true_long = l0 + c
    omega = 125.04 - 1934.136 * t
    app_long = true_long - 0.00569 - 0.00478 * math.sin(math.radians(omega))

    # Obliquity of the ecliptic (with nutation correction)
    seconds = 21.448 - t * (46.8150 + t * (0.00059 - t * 0.001813))
    eps0 = 23.0 + (26.0 + seconds / 60.0) / 60.0
    eps = eps0 + 0.00256 * math.cos(math.radians(omega))

    # Solar declination
    decl = math.degrees(
        math.asin(
            math.sin(math.radians(eps)) * math.sin(math.radians(app_long))
        )
    )

    # Equation of time (minutes)
    y = math.tan(math.radians(eps / 2.0)) ** 2
    e = 0.016708634 - t * (0.000042037 + 0.0000001267 * t)
    l0_rad = math.radians(l0)
    eq_time = 4.0 * math.degrees(
        y * math.sin(2 * l0_rad)
        - 2.0 * e * math.sin(m_rad)
        + 4.0 * e * y * math.sin(m_rad) * math.cos(2 * l0_rad)
        - 0.5 * y * y * math.sin(4 * l0_rad)
        - 1.25 * e * e * math.sin(2 * m_rad)
    )

    # True solar time -> hour angle
    utc = when_utc.astimezone(dt.timezone.utc)
    minutes_utc = utc.hour * 60.0 + utc.minute + utc.second / 60.0
    true_solar_minutes = (minutes_utc + eq_time + 4.0 * lon) % 1440.0
    hour_angle = true_solar_minutes / 4.0 - 180.0

    lat_rad = math.radians(lat)
    decl_rad = math.radians(decl)
    ha_rad = math.radians(hour_angle)

    cos_zenith = math.sin(lat_rad) * math.sin(decl_rad) + math.cos(
        lat_rad
    ) * math.cos(decl_rad) * math.cos(ha_rad)
    cos_zenith = max(-1.0, min(1.0, cos_zenith))
    zenith = math.degrees(math.acos(cos_zenith))
    elevation = 90.0 - zenith

    # Atmospheric refraction (NOAA piecewise approximation), in degrees
    if elevation > 85.0:
        refraction = 0.0
    else:
        te = math.tan(math.radians(elevation))
        if elevation > 5.0:
            refraction = (
                58.1 / te - 0.07 / te**3 + 0.000086 / te**5
            )
        elif elevation > -0.575:
            refraction = 1735.0 + elevation * (
                -518.2
                + elevation * (103.4 + elevation * (-12.79 + elevation * 0.711))
            )
        else:
            refraction = -20.772 / te
        refraction /= 3600.0

    return elevation + refraction


def is_flyable(
    when_utc: dt.datetime,
    lat: float,
    lon: float,
    min_sun_altitude_deg: float = -6.0,
) -> bool:
    """
    True if the sun is high enough for legal drone operation at this instant.

    Default threshold -6 deg = civil twilight, matching 14 CFR 107.29, which
    permits daylight and civil-twilight operation with anti-collision lighting.
    Pass 0.0 to enforce strict daylight only.
    """
    return solar_altitude_deg(when_utc, lat, lon) >= min_sun_altitude_deg


def daily_solar_window(
    day: dt.date,
    lat: float,
    lon: float,
    tz: dt.tzinfo,
    min_sun_altitude_deg: float = -6.0,
    step_minutes: int = 2,
) -> tuple[dt.datetime | None, dt.datetime | None]:
    """
    First and last instant of a local calendar day at which the sun is at or
    above `min_sun_altitude_deg` -- i.e. the flyable window for that day.

    Found by scanning at `step_minutes` rather than solving analytically: it is
    trivially cheap at this scale, has no edge cases at high latitude or across
    DST transitions, and its precision (2 min) is far below the resolution at
    which a field day is actually planned.
    """
    start_local = dt.datetime.combine(day, dt.time(0, 0), tzinfo=tz)
    flyable: list[dt.datetime] = []
    steps = (24 * 60) // step_minutes
    for i in range(steps + 1):
        t_local = start_local + dt.timedelta(minutes=i * step_minutes)
        if t_local.date() != day and i != 0:
            break
        if is_flyable(t_local, lat, lon, min_sun_altitude_deg):
            flyable.append(t_local)
    if not flyable:
        return None, None
    return flyable[0], flyable[-1]
