"""
Join overpasses to tides, and test the Part VI.4 joint constraint.

The proposal commits to (1) drone operations within 1 h of low tide AND (2) within
3 days of the nearest NISAR overpass, and to (3) selecting overpasses that bracket
low tide as closely as possible.

Inherently, these commitments introduce two risks to the research: 
(1) the NISAR overpasses are fixed--if the overpasses happen to fall mostly at high
tide, then detecting inundation is not feasible; and (2) the constraints of the
drone flight campaign can only be surmounted if low tide coincides within the 
± 3 day window and acceptable flying conditions.

Therefore, modeing the satellite's overpass schedule and including the 
predicted tide stages before establishing the field calendar will mitigate the risk.

Two distinct quantities are computed and must not be conflated:

  1. TIDE AT THE OVERPASS -- water level at the instant the SAR image is
     formed. This determines what the satellite actually saw, and hence whether
     the acquisition is scientifically useful for inundation work. Nothing can be
     done to change it; it can only be selected on.

  2. TIDE AT THE DRONE FLIGHT -- a separate event up to 3 days away, which must
     land near low tide and in legal flying light. This is fully under the 
     operator's control.

An overpass can be excellent on (1) and impossible on (2), or vice versa. The
output keeps them in separate columns for exactly this reason.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd

from . import solar, tides

__all__ = ["build_table", "candidate_flights"]


def _tide_stage(level: float, prev_ev: pd.Series, next_ev: pd.Series) -> str:
    """qualitative stage of the tide at an instant, from the bracketing events."""
    if prev_ev is None or next_ev is None:
        return "unknown"
    if prev_ev["tide_type"] == "L" and next_ev["tide_type"] == "H":
        return "flood"
    if prev_ev["tide_type"] == "H" and next_ev["tide_type"] == "L":
        return "ebb"
    return "unknown"


def build_table(
    overpasses: pd.DataFrame,
    series: pd.DataFrame,
    hilo: pd.DataFrame,
    lat: float,
    lon: float,
    tz_name: str,
    cfg: dict,
) -> pd.DataFrame:
    """
    master table: one row per overpass, with tidal, solar, and feasibility
    columns attached; the primary deliverable and will be cited in Methods
    """
    tz = ZoneInfo(tz_name)
    con = cfg["constraints"]
    ana = cfg["analysis"]

    lows = hilo[hilo["tide_type"] == "L"].reset_index(drop=True)
    if lows.empty:
        raise RuntimeError("No low tides in the fetched hi/lo series.")

    # spring/neap context: distribution of daily tidal ranges across the window
    day_local = hilo["time_utc"].dt.tz_convert(tz).dt.date
    daily_range = hilo.groupby(day_local)["water_level_m"].agg(lambda s: s.max() - s.min())
    hi_cut = daily_range.quantile(ana["spring_neap_percentile_high"])
    lo_cut = daily_range.quantile(ana["spring_neap_percentile_low"])

    rows = []
    for _, op in overpasses.iterrows():
        t = op["overpass_utc"]
        t_local = t.tz_convert(tz) if hasattr(t, "tz_convert") else t.astimezone(tz)

        wl = tides.water_level_at(series, t)

        # nearest low tide, signed: negative = overpass BEFORE the low
        deltas = (lows["time_utc"] - t).dt.total_seconds() / 60.0
        j = deltas.abs().idxmin()
        offset_min = float(deltas.loc[j])
        nearest_low_utc = lows.loc[j, "time_utc"]
        nearest_low_m = float(lows.loc[j, "water_level_m"])

        # bracketing hi/lo events -> flood or ebb
        before = hilo[hilo["time_utc"] <= t]
        after = hilo[hilo["time_utc"] > t]
        stage = _tide_stage(
            wl,
            before.iloc[-1] if len(before) else None,
            after.iloc[0] if len(after) else None,
        )

        d_local = t_local.date()
        rng = float(daily_range.get(d_local, float("nan")))
        if pd.isna(rng):
            sn = "unknown"
        elif rng >= hi_cut:
            sn = "spring"
        elif rng <= lo_cut:
            sn = "neap"
        else:
            sn = "intermediate"

        sun_alt = solar.solar_altitude_deg(t.to_pydatetime(), lat, lon)

        flights = candidate_flights(t, lows, lat, lon, tz, cfg)

        rows.append(
            {
                "overpass_id": op["overpass_id"],
                "overpass_utc": t,
                "overpass_local": t_local,
                "local_tz": t_local.tzname(),
                "track": op["track"],
                "direction": op["direction"],
                "cycle_n": op["cycle_n"],
                # --- tide at the overpass (what the satellite saw) ---
                "water_level_m_mllw": round(wl, 3),
                "tide_stage": stage,
                "offset_to_low_min": round(offset_min, 1),
                "abs_offset_to_low_h": round(abs(offset_min) / 60.0, 2),
                "nearest_low_utc": nearest_low_utc,
                "nearest_low_m": round(nearest_low_m, 3),
                "spring_neap": sn,
                "daily_tidal_range_m": round(rng, 3) if not pd.isna(rng) else None,
                "overpass_near_low": abs(offset_min) / 60.0
                <= con["overpass_near_low_hours"],
                # --- solar context of the overpass itself (informational) ---
                "sun_alt_at_overpass_deg": round(sun_alt, 1),
                # --- VI.4 joint constraint (what the operator controls) ---
                "n_candidate_flights": len(flights),
                "joint_constraint_met": len(flights) > 0,
                "best_flight_local": (
                    flights[0]["flight_local"] if flights else None
                ),
                "best_flight_low_offset_min": (
                    flights[0]["offset_from_low_min"] if flights else None
                ),
                "best_flight_lag_from_overpass_d": (
                    flights[0]["lag_days"] if flights else None
                ),
                "anchor_provenance": op["anchor_provenance"],
            }
        )

    df = pd.DataFrame(rows)

    # Priority score: rank overpasses for the inundation work. Lower is better.
    # Rationale: for Tier-2 inundation validation the single most valuable
    # acquisitions are those the satellite caught near LOW water (maximum exposed
    # intertidal contrast, so detection skill is actually tested) AND for which a
    # legal, near-low-tide drone flight exists inside the +/-3 d window. Overpasses
    # failing the joint constraint are pushed to the bottom regardless of tide.
    df["priority_rank"] = (
        df["abs_offset_to_low_h"] + (~df["joint_constraint_met"]) * 1000
    ).rank(method="min").astype(int)

    return df.sort_values("overpass_utc").reset_index(drop=True)


def candidate_flights(
    overpass_utc: pd.Timestamp,
    lows: pd.DataFrame,
    lat: float,
    lon: float,
    tz: ZoneInfo,
    cfg: dict,
) -> list[dict]:
    """
    Every drone flight time that simultaneously satisfies the VI.4 constraints
    for a given overpass, sorted best-first.

    A candidate is generated at the low-tide slack itself when that instant is
    flyable. If the slack is NOT flyable (which, on this dawn-dusk-adjacent
    coast, happens often in December), the function does not simply give up: it
    searches the +/- `low_tide_window_hours` band around the slack at 6-minute
    steps for any instant that IS flyable. That is faithful to the proposal,
    which requires the flight to be within an hour of low tide -- not exactly at
    it.

    Returned dicts are ordered by |offset from low tide|, so element 0 is the
    flight that best approximates true low-water conditions.
    """
    con = cfg["constraints"]
    win_d = con["overpass_window_days"]
    win_h = con["low_tide_window_hours"]
    min_alt = con["min_sun_altitude_deg"]
    earliest = con.get("earliest_local_hour")
    latest = con.get("latest_local_hour")

    t0 = overpass_utc - pd.Timedelta(days=win_d)
    t1 = overpass_utc + pd.Timedelta(days=win_d)
    in_window = lows[(lows["time_utc"] >= t0) & (lows["time_utc"] <= t1)]

    out: list[dict] = []
    for _, low in in_window.iterrows():
        low_t = low["time_utc"]
        # scan the +/- 1 h band around the low in 6-minute steps
        best = None
        steps = int(win_h * 60 // 6)
        for k in range(-steps, steps + 1):
            cand = low_t + pd.Timedelta(minutes=6 * k)
            cand_local = cand.tz_convert(tz)

            if earliest is not None and cand_local.hour < earliest:
                continue
            if latest is not None and cand_local.hour >= latest:
                continue
            if not solar.is_flyable(cand.to_pydatetime(), lat, lon, min_alt):
                continue

            off = abs(6 * k)
            if best is None or off < best["offset_from_low_min"]:
                best = {
                    "flight_utc": cand,
                    "flight_local": cand_local,
                    "offset_from_low_min": off,
                    "low_tide_utc": low_t,
                    "low_tide_m": round(float(low["water_level_m"]), 3),
                    "lag_days": round(
                        (low_t - overpass_utc).total_seconds() / 86400.0, 2
                    ),
                    "sun_alt_deg": round(
                        solar.solar_altitude_deg(cand.to_pydatetime(), lat, lon), 1
                    ),
                }
        if best is not None:
            out.append(best)

    # best = closest to true low water; ties broken by proximity to the overpass
    out.sort(key=lambda d: (d["offset_from_low_min"], abs(d["lag_days"])))
    return out
