"""
NOAA CO-OPS tide predictions for the Beaufort (Duke Marine Lab) station.

Two products are pulled, because they answer different questions:

  * `hilo`   -- discrete high/low slack times. These are the events the VI.4
                joint constraint is defined against ("within 1 h of low tide").
  * 6-minute -- the continuous predicted water-level series, used to interpolate
                the water level at the exact instant of each NISAR overpass.

Both are *predictions* (astronomical), not observations. They therefore exclude
meteorological forcing -- wind setup, storm surge, and the persistent
sub-tidal signal that matters on the North Carolina coast. That limitation is
recorded in the README and is a genuine caveat on the resulting calendar, not a
rounding error: sustained winds can offset water level in Back Sound by tens of
centimetres relative to prediction.

API reference: https://api.tidesandcurrents.noaa.gov/api/prod/
No API key is required. Requests are chunked (CO-OPS caps the span of a single
6-minute prediction request) and cached to disk so the pipeline is
re-runnable without network access and produces byte-identical outputs.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
from typing import Any

import pandas as pd
import requests

API = "https://api.tidesandcurrents.noaa.gov/api/prod/datagetter"
CHUNK_DAYS = 30  # conservative; CO-OPS limits 6-min prediction spans

__all__ = ["fetch_predictions", "fetch_hilo", "water_level_at", "tidal_day_range"]


def _get(params: dict[str, Any], cache_dir: pathlib.Path, tag: str) -> dict:
    """GET with a deterministic on-disk cache keyed by the request parameters."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = f"{tag}_{params['begin_date']}_{params['end_date']}_{params['station']}"
    if "interval" in params:
        key += f"_{params['interval']}"
    cache_file = cache_dir / f"{key}.json"

    if cache_file.exists():
        return json.loads(cache_file.read_text())

    resp = requests.get(API, params=params, timeout=60)
    resp.raise_for_status()
    payload = resp.json()
    if "error" in payload:
        raise RuntimeError(f"CO-OPS error for {key}: {payload['error']}")
    cache_file.write_text(json.dumps(payload))
    return payload


def _chunks(start: dt.date, end: dt.date, days: int):
    cur = start
    while cur <= end:
        stop = min(cur + dt.timedelta(days=days - 1), end)
        yield cur, stop
        cur = stop + dt.timedelta(days=1)


def _base_params(station: str, datum: str, units: str) -> dict[str, str]:
    return {
        "product": "predictions",
        "application": "NISAR_tide_coordination_RCR",
        "station": station,
        "datum": datum,
        "units": units,
        "time_zone": "gmt",  # everything internal is UTC; localise only for display
        "format": "json",
    }


def fetch_predictions(
    station: str,
    start: dt.date,
    end: dt.date,
    datum: str = "MLLW",
    units: str = "metric",
    interval_minutes: int = 6,
    cache_dir: pathlib.Path = pathlib.Path("data/raw"),
) -> pd.DataFrame:
    """
    Continuous predicted water-level series.

    Returns columns: time_utc (tz-aware), water_level_m.
    A one-day pad is added either side so that interpolation at an overpass
    near a window boundary is never an extrapolation.
    """
    params = _base_params(station, datum, units)
    if interval_minutes != 6:
        params["interval"] = str(interval_minutes)

    frames = []
    for c0, c1 in _chunks(
        start - dt.timedelta(days=1), end + dt.timedelta(days=1), CHUNK_DAYS
    ):
        p = dict(params)
        p["begin_date"] = c0.strftime("%Y%m%d")
        p["end_date"] = c1.strftime("%Y%m%d")
        payload = _get(p, cache_dir, "pred6")
        frames.append(pd.DataFrame(payload.get("predictions", [])))

    df = pd.concat(frames, ignore_index=True)
    df = df.rename(columns={"t": "time_utc", "v": "water_level_m"})
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
    df["water_level_m"] = pd.to_numeric(df["water_level_m"])
    return (
        df.drop_duplicates(subset="time_utc")
        .sort_values("time_utc")
        .reset_index(drop=True)
    )


def fetch_hilo(
    station: str,
    start: dt.date,
    end: dt.date,
    datum: str = "MLLW",
    units: str = "metric",
    cache_dir: pathlib.Path = pathlib.Path("data/raw"),
) -> pd.DataFrame:
    """
    Discrete high/low tide events.

    Returns columns: time_utc, water_level_m, tide_type ('H' or 'L').
    Padded by one day either side so the nearest-low-tide search is well-defined
    for overpasses at the very start or end of the window.
    """
    params = _base_params(station, datum, units)
    params["interval"] = "hilo"

    frames = []
    for c0, c1 in _chunks(
        start - dt.timedelta(days=1), end + dt.timedelta(days=1), 365
    ):
        p = dict(params)
        p["begin_date"] = c0.strftime("%Y%m%d")
        p["end_date"] = c1.strftime("%Y%m%d")
        payload = _get(p, cache_dir, "hilo")
        frames.append(pd.DataFrame(payload.get("predictions", [])))

    df = pd.concat(frames, ignore_index=True)
    df = df.rename(
        columns={"t": "time_utc", "v": "water_level_m", "type": "tide_type"}
    )
    df["time_utc"] = pd.to_datetime(df["time_utc"], utc=True)
    df["water_level_m"] = pd.to_numeric(df["water_level_m"])
    return (
        df.drop_duplicates(subset="time_utc")
        .sort_values("time_utc")
        .reset_index(drop=True)
    )


def water_level_at(series: pd.DataFrame, when_utc: dt.datetime) -> float:
    """
    Predicted water level (m, station datum) at an arbitrary instant, by linear
    interpolation of the 6-minute series.

    Linear interpolation across a 6-minute gap is defensible here: over 6 minutes
    a semi-diurnal curve is locally near-linear except within a minute or two of
    slack, where the curve is flat anyway and the error is smallest. Worst-case
    interpolation error is well under 1 cm -- an order of magnitude below the
    uncertainty introduced by omitting meteorological forcing.
    """
    t = pd.Timestamp(when_utc).tz_convert("UTC")
    s = series.set_index("time_utc")["water_level_m"]
    if t < s.index[0] or t > s.index[-1]:
        raise ValueError(f"{t} lies outside the fetched prediction series")
    if t in s.index:
        return float(s.loc[t])
    idx = s.index.searchsorted(t)
    t0, t1 = s.index[idx - 1], s.index[idx]
    v0, v1 = s.iloc[idx - 1], s.iloc[idx]
    frac = (t - t0) / (t1 - t0)
    return float(v0 + frac * (v1 - v0))


def tidal_day_range(hilo: pd.DataFrame, day: dt.date, tz: dt.tzinfo) -> float:
    """
    Tidal range (max high minus min low, m) for the local calendar day.

    Used as the spring/neap proxy. A simple daily range is preferred over a
    formal lunar-phase computation because range is the quantity that actually
    governs how much intertidal area is exposed at low water -- which is what the
    inundation validation cares about -- and it requires no additional
    astronomical assumptions.
    """
    local = hilo["time_utc"].dt.tz_convert(tz)
    mask = local.dt.date == day
    sub = hilo.loc[mask]
    if sub.empty:
        return float("nan")
    return float(sub["water_level_m"].max() - sub["water_level_m"].min())
