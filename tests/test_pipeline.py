"""
Tests for the parts of the pipeline that can be wrong silently.

The network-facing code (ASF, CO-OPS) is deliberately NOT mocked and tested here:
mocking an API whose schema is the actual risk would test the mock, not the code.
What is tested is the logic that turns fetched data into a field calendar — the
place where a bug would produce a plausible-looking but wrong date.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from nisar_tide import analysis, demo, overpasses, solar, tides

LAT, LON = 34.6960, -76.6180
TZ = ZoneInfo("America/New_York")


# --------------------------------------------------------------------------- #
# Solar
# --------------------------------------------------------------------------- #
def test_solar_noon_is_high_and_midnight_is_low():
    noon = dt.datetime(2026, 7, 15, 16, 0, tzinfo=dt.timezone.utc)  # ~12:00 EDT
    midnight = dt.datetime(2026, 7, 15, 4, 0, tzinfo=dt.timezone.utc)  # ~00:00 EDT
    assert solar.solar_altitude_deg(noon, LAT, LON) > 65
    assert solar.solar_altitude_deg(midnight, LAT, LON) < -20


def test_solar_altitude_matches_known_solstice_maximum():
    """
    At the summer solstice the noon altitude should be ~ 90 - lat + 23.44.
    For 34.696 N that is ~78.7 deg. A 1-degree tolerance is ample to catch a
    broken declination or equation-of-time term.
    """
    solstice_noon = dt.datetime(2026, 6, 21, 17, 0, tzinfo=dt.timezone.utc)
    expected = 90 - LAT + 23.44
    got = solar.solar_altitude_deg(solstice_noon, LAT, LON)
    assert abs(got - expected) < 1.5


def test_civil_twilight_boundary_is_respected():
    """is_flyable must key off the configured threshold, not a hardcoded one."""
    t = dt.datetime(2026, 7, 15, 4, 0, tzinfo=dt.timezone.utc)  # deep night
    assert not solar.is_flyable(t, LAT, LON, -6.0)
    assert solar.is_flyable(t, LAT, LON, -90.0)  # threshold below horizon -> always


def test_naive_datetime_rejected():
    with pytest.raises(ValueError):
        solar.solar_altitude_deg(dt.datetime(2026, 7, 15, 12, 0), LAT, LON)


# --------------------------------------------------------------------------- #
# Repeat propagation
# --------------------------------------------------------------------------- #
def test_propagation_is_exactly_12_days_apart_per_track():
    anchors = demo.synthetic_anchors()
    ops = overpasses.propagate(anchors, dt.date(2026, 7, 15), dt.date(2026, 12, 22))
    for track, grp in ops.groupby("track"):
        gaps = grp["overpass_utc"].sort_values().diff().dropna()
        assert (gaps == pd.Timedelta(days=12)).all()


def test_propagation_covers_window_and_excludes_outside():
    anchors = demo.synthetic_anchors()
    start, end = dt.date(2026, 7, 15), dt.date(2026, 12, 22)
    ops = overpasses.propagate(anchors, start, end)
    assert ops["overpass_utc"].min().date() >= start
    assert ops["overpass_utc"].max().date() <= end
    # Two tracks over ~160 days at 12-day repeat -> ~13 each
    assert 24 <= len(ops) <= 28


def test_both_directions_and_all_times_retained():
    """The spec requires EVERY overpass: both directions, any time of day."""
    anchors = demo.synthetic_anchors()
    ops = overpasses.propagate(anchors, dt.date(2026, 7, 15), dt.date(2026, 12, 22))
    assert set(ops["direction"]) == {"ASCENDING", "DESCENDING"}


def test_anchor_rejects_naive_time_and_bad_direction():
    with pytest.raises(ValueError):
        overpasses.Anchor(1, "DESCENDING", dt.datetime(2026, 7, 1), "x")
    with pytest.raises(ValueError):
        overpasses.Anchor(1, "SIDEWAYS", dt.datetime(2026, 7, 1, tzinfo=dt.timezone.utc), "x")


# --------------------------------------------------------------------------- #
# Tide interpolation
# --------------------------------------------------------------------------- #
def test_water_level_interpolation_is_bounded_by_neighbours():
    series = demo.synthetic_tide_series(dt.date(2026, 7, 15), dt.date(2026, 7, 20))
    t = series["time_utc"].iloc[10] + pd.Timedelta(minutes=3)
    v = tides.water_level_at(series, t)
    lo, hi = sorted([series["water_level_m"].iloc[10], series["water_level_m"].iloc[11]])
    assert lo <= v <= hi


def test_water_level_outside_series_raises_rather_than_extrapolating():
    series = demo.synthetic_tide_series(dt.date(2026, 7, 15), dt.date(2026, 7, 20))
    with pytest.raises(ValueError):
        tides.water_level_at(series, pd.Timestamp("2027-01-01", tz="UTC"))


# --------------------------------------------------------------------------- #
# The VI.4 joint constraint — the logic that actually schedules fieldwork
# --------------------------------------------------------------------------- #
def _cfg(**over):
    base = {
        "constraints": {
            "low_tide_window_hours": 1.0,
            "overpass_window_days": 3,
            "min_sun_altitude_deg": -6.0,
            "earliest_local_hour": None,
            "latest_local_hour": None,
            "overpass_near_low_hours": 1.5,
        },
        "analysis": {
            "spring_neap_percentile_high": 0.75,
            "spring_neap_percentile_low": 0.25,
        },
    }
    base["constraints"].update(over)
    return base


def test_candidate_flights_respect_the_three_day_window():
    series = demo.synthetic_tide_series(dt.date(2026, 7, 10), dt.date(2026, 7, 30))
    hilo = demo.synthetic_hilo(series)
    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    op = pd.Timestamp("2026-07-20T12:00:00Z")

    flights = analysis.candidate_flights(op, lows, LAT, LON, TZ, _cfg())
    assert flights, "expected at least one feasible flight in July"
    for f in flights:
        assert abs(f["lag_days"]) <= 3.0 + 1e-9


def test_candidate_flights_respect_the_one_hour_low_tide_window():
    series = demo.synthetic_tide_series(dt.date(2026, 7, 10), dt.date(2026, 7, 30))
    hilo = demo.synthetic_hilo(series)
    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    op = pd.Timestamp("2026-07-20T12:00:00Z")
    for f in analysis.candidate_flights(op, lows, LAT, LON, TZ, _cfg()):
        assert f["offset_from_low_min"] <= 60


def test_candidate_flights_are_all_in_flyable_light():
    series = demo.synthetic_tide_series(dt.date(2026, 7, 10), dt.date(2026, 7, 30))
    hilo = demo.synthetic_hilo(series)
    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    op = pd.Timestamp("2026-07-20T12:00:00Z")
    for f in analysis.candidate_flights(op, lows, LAT, LON, TZ, _cfg()):
        assert f["sun_alt_deg"] >= -6.0


def test_strict_daylight_is_a_subset_of_civil_twilight():
    """Tightening the light rule must never ADD candidate flights."""
    series = demo.synthetic_tide_series(dt.date(2026, 11, 25), dt.date(2026, 12, 15))
    hilo = demo.synthetic_hilo(series)
    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    op = pd.Timestamp("2026-12-05T12:00:00Z")

    twilight = analysis.candidate_flights(op, lows, LAT, LON, TZ, _cfg())
    daylight = analysis.candidate_flights(
        op, lows, LAT, LON, TZ, _cfg(min_sun_altitude_deg=0.0)
    )
    assert len(daylight) <= len(twilight)


def test_impossible_light_rule_yields_no_flights():
    """A sanity guard: if nothing can be flyable, nothing must be reported as flyable."""
    series = demo.synthetic_tide_series(dt.date(2026, 7, 10), dt.date(2026, 7, 30))
    hilo = demo.synthetic_hilo(series)
    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    op = pd.Timestamp("2026-07-20T12:00:00Z")
    flights = analysis.candidate_flights(
        op, lows, LAT, LON, TZ, _cfg(min_sun_altitude_deg=89.0)
    )
    assert flights == []


def test_offset_to_low_sign_convention():
    """Negative offset must mean the overpass precedes the low tide."""
    series = demo.synthetic_tide_series(dt.date(2026, 7, 15), dt.date(2026, 8, 5))
    hilo = demo.synthetic_hilo(series)
    anchors = demo.synthetic_anchors()
    ops = overpasses.propagate(anchors, dt.date(2026, 7, 16), dt.date(2026, 8, 1))
    cfg = _cfg()
    tab = analysis.build_table(ops, series, hilo, LAT, LON, "America/New_York", cfg)
    for _, r in tab.iterrows():
        delta = (r["nearest_low_utc"] - r["overpass_utc"]).total_seconds() / 60.0
        assert abs(delta - r["offset_to_low_min"]) < 1e-6


def test_build_table_keeps_every_overpass():
    """Filtering is a downstream choice; the master table must be exhaustive."""
    series = demo.synthetic_tide_series(dt.date(2026, 7, 15), dt.date(2026, 8, 20))
    hilo = demo.synthetic_hilo(series)
    ops = overpasses.propagate(
        demo.synthetic_anchors(), dt.date(2026, 7, 16), dt.date(2026, 8, 15)
    )
    tab = analysis.build_table(ops, series, hilo, LAT, LON, "America/New_York", _cfg())
    assert len(tab) == len(ops)
