"""
SYNTHETIC fixtures for testing and layout preview ONLY.

>>> THE NUMBERS THIS MODULE PRODUCES ARE NOT REAL AND MUST NEVER BE USED TO <<<
>>> PLAN A FIELD CAMPAIGN OR TO SUPPORT ANY CLAIM IN THE PROPOSAL.          <<<

Its purpose is narrow and legitimate:
  * unit-test the joint-constraint logic deterministically, with no network;
  * render the dashboard so its layout can be reviewed before real data exist.

The tide model here is a crude two-constituent harmonic (M2 + S2). It reproduces
the *structure* of a semi-diurnal tide with a spring/neap beat, which is all the
logic tests need. It is not a substitute for NOAA CO-OPS predictions, which
incorporate dozens of constituents fitted to the actual Beaufort gauge record.

Every output produced in demo mode is stamped `SYNTHETIC` so it cannot be
mistaken for a real product downstream.
"""

from __future__ import annotations

import datetime as dt
import math

import pandas as pd

from .overpasses import Anchor

M2_PERIOD_H = 12.4206012  # principal lunar semi-diurnal
S2_PERIOD_H = 12.0        # principal solar semi-diurnal -> beats with M2 (spring/neap)


def synthetic_tide_series(
    start: dt.date, end: dt.date, interval_minutes: int = 6
) -> pd.DataFrame:
    """Synthetic 6-min water-level series (M2 + S2). NOT REAL."""
    t0 = dt.datetime.combine(start - dt.timedelta(days=1), dt.time(0, 0), tzinfo=dt.timezone.utc)
    t1 = dt.datetime.combine(end + dt.timedelta(days=1), dt.time(23, 54), tzinfo=dt.timezone.utc)
    times = pd.date_range(t0, t1, freq=f"{interval_minutes}min", tz="UTC")

    epoch = pd.Timestamp("2026-01-01", tz="UTC")
    hours = (times - epoch).total_seconds() / 3600.0

    # Mean range at Beaufort is roughly 1 m; amplitudes chosen to look plausible.
    m2 = 0.45 * pd.Series(
        [math.cos(2 * math.pi * h / M2_PERIOD_H) for h in hours], index=times
    )
    s2 = 0.12 * pd.Series(
        [math.cos(2 * math.pi * h / S2_PERIOD_H) for h in hours], index=times
    )
    level = 0.55 + m2 + s2  # offset so MLLW-like values stay positive

    return pd.DataFrame(
        {"time_utc": times, "water_level_m": level.values.round(3)}
    ).reset_index(drop=True)


def synthetic_hilo(series: pd.DataFrame) -> pd.DataFrame:
    """Extract turning points from the synthetic series to mimic the hilo product."""
    v = series["water_level_m"].values
    rows = []
    for i in range(1, len(v) - 1):
        if v[i] > v[i - 1] and v[i] >= v[i + 1]:
            rows.append({"time_utc": series["time_utc"].iloc[i], "water_level_m": v[i], "tide_type": "H"})
        elif v[i] < v[i - 1] and v[i] <= v[i + 1]:
            rows.append({"time_utc": series["time_utc"].iloc[i], "water_level_m": v[i], "tide_type": "L"})
    return pd.DataFrame(rows).reset_index(drop=True)


def synthetic_anchors() -> list[Anchor]:
    """
    Two plausible anchors -- one ascending, one descending -- with local solar
    times consistent with NISAR's 18:00 LTAN dawn-dusk orbit at ~34.7 N.
    Track numbers are placeholders. NOT REAL.
    """
    return [
        Anchor(
            track=999,
            direction="DESCENDING",
            time_utc=dt.datetime(2026, 7, 16, 11, 4, 0, tzinfo=dt.timezone.utc),
            provenance="SYNTHETIC demo anchor -- NOT REAL",
        ),
        Anchor(
            track=998,
            direction="ASCENDING",
            time_utc=dt.datetime(2026, 7, 19, 23, 1, 0, tzinfo=dt.timezone.utc),
            provenance="SYNTHETIC demo anchor -- NOT REAL",
        ),
    ]
