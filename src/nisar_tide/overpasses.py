"""
NISAR overpass times over the Rachel Carson Reserve.

METHOD, AND WHY IT IS NOT A TLE PROPAGATOR
------------------------------------------
The naive approach -- take a TLE, run SGP4, and record when the satellite is
overhead (this is what N2YO does) -- answers the wrong question. Two reasons:

1. NISAR is a LEFT-LOOKING side-looking radar with a ~240 km swath offset to one
   side of the ground track. The site is imaged from a ground track that may lie
   100-200 km away, and a track passing directly over the reserve on the wrong
   side images nothing there. A zenith-based predictor therefore produces both
   false positives (platform overhead, site outside the swath) and false
   negatives (site imaged from a distant track). For a field calendar that is
   disqualifying, not cosmetic.

2. A single TLE propagated five months forward accumulates large along-track
   error, is invalidated by orbit-maintenance manoeuvres, and encodes nothing
   about whether a given track/frame is *commanded to acquire* on a given cycle.

The method used here instead exploits the mission's own exact-repeat design:

  anchor  -- a REAL acquisition over the site, from the ASF archive: gives the
             true UTC datetime, track (path) number, and flight direction.
  confirm -- the NISAR Reference Observation Plan (gridded by track/frame on the
             12-day repeat) states which tracks actually cover the site and in
             which direction. This is the authoritative statement of coverage.
  project -- because the 12-day repeat is *exact* and the orbit is
             sun-synchronous, a given track re-images the site at essentially the
             same UTC time every cycle. Overpass_n = anchor + n * 12 days.

Residual drift within a cycle is seconds, i.e. immaterial against a tide that
moves ~1 cm/min near mid-flood. The dominant uncertainty is not orbital: it is
whether the plan is executed (manoeuvres, instrument events, plan revisions).
The observation plan is revised roughly every six months, so the anchors should
be refreshed -- see `verify_against_archive`.

CAVEAT ON THE ANCHOR EPOCH
--------------------------
Forward processing of calibrated products begins ~July 2026. A pre-calibration
anchor (e.g. the January 2026 granule already identified over the site) is still
a valid *timing* anchor, because timing derives from the orbit, not from
calibration. But re-anchoring on the first post-July granule once available is
cheap insurance and is what `verify_against_archive` is for.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import pathlib
from typing import Iterable

import pandas as pd
import requests

# Authoritative NISAR Reference Observation Plan (track/frame polygons).
OBS_PLAN_FEATURESERVER = (
    "https://services7.arcgis.com/WSiUmUhlFx4CtMBB/arcgis/rest/services/"
    "nisar_merged_observation_plans/FeatureServer"
)

REPEAT_DAYS_DEFAULT = 12

__all__ = [
    "Anchor",
    "anchors_from_asf",
    "anchors_from_config",
    "observation_plan_tracks",
    "propagate",
    "verify_against_archive",
]


@dataclasses.dataclass(frozen=True)
class Anchor:
    """One real acquisition, used as the phase reference for a repeat track."""

    track: int
    direction: str  # 'ASCENDING' | 'DESCENDING'
    time_utc: dt.datetime
    provenance: str  # how this anchor was obtained -- carried into the outputs

    def __post_init__(self) -> None:
        if self.time_utc.tzinfo is None:
            raise ValueError("Anchor.time_utc must be timezone-aware (UTC)")
        if self.direction not in {"ASCENDING", "DESCENDING"}:
            raise ValueError(f"unexpected flight direction: {self.direction}")


# ---------------------------------------------------------------------------
# 1. Anchors from the ASF archive
# ---------------------------------------------------------------------------
def anchors_from_asf(
    lat: float,
    lon: float,
    radius_km: float = 30.0,
    cache_dir: pathlib.Path = pathlib.Path("data/raw"),
) -> list[Anchor]:
    """
    Find real NISAR granules over the site and derive one anchor per
    (track, direction) pair -- the most recent granule on each.

    Requires `asf_search`. Network access to asf.alaska.edu is needed on first
    run; results are cached to disk thereafter.

    NISAR is a young mission and ASF's metadata schema is still settling, so this
    function is deliberately defensive: it tries the NISAR dataset, and if the
    installed asf_search build does not know that dataset name it raises a clear
    error telling the operator to fall back to `anchor_source: config` with
    anchors read manually from ASF Vertex. Silent wrong answers are worse than a
    loud failure.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"asf_anchors_{lat:.4f}_{lon:.4f}_{radius_km:.0f}.json"

    if cache_file.exists():
        raw = json.loads(cache_file.read_text())
    else:
        try:
            import asf_search as asf
        except ImportError as exc:  # pragma: no cover
            raise ImportError(
                "asf_search is required for anchor_source: asf. "
                "Install it, or set anchor_source: config in config.yaml."
            ) from exc

        # A small circle around the centroid, as WKT. Degree padding is crude but
        # only needs to be large enough to intersect the covering frames.
        pad = radius_km / 111.0
        wkt = (
            f"POLYGON(({lon - pad} {lat - pad}, {lon + pad} {lat - pad}, "
            f"{lon + pad} {lat + pad}, {lon - pad} {lat + pad}, "
            f"{lon - pad} {lat - pad}))"
        )

        try:
            results = asf.search(dataset="NISAR", intersectsWith=wkt, maxResults=2000)
        except Exception as exc:
            raise RuntimeError(
                "ASF search for the NISAR dataset failed. The asf_search build may "
                "predate NISAR support, or the schema may have changed. Fall back to "
                "anchor_source: config and enter anchors from ASF Vertex by hand. "
                f"Underlying error: {exc}"
            ) from exc

        raw = [r.geojson()["properties"] for r in results]
        cache_file.write_text(json.dumps(raw, default=str))

    if not raw:
        raise RuntimeError(
            "No NISAR granules intersect the site in the ASF archive. Confirm the "
            "site coordinates, then use anchor_source: config with anchors read "
            "from the NISAR Reference Observation Plan."
        )

    df = pd.DataFrame(raw)
    # asf_search property names vary by version; probe for the ones we need.
    track_col = _first_present(df, ["pathNumber", "track", "relativeOrbit"])
    dir_col = _first_present(df, ["flightDirection", "flight_direction"])
    time_col = _first_present(df, ["startTime", "sceneDate", "processingDate"])

    df = df[[track_col, dir_col, time_col]].dropna()
    df[time_col] = pd.to_datetime(df[time_col], utc=True, format="mixed")
    df[dir_col] = df[dir_col].str.upper()

    anchors: list[Anchor] = []
    for (track, direction), grp in df.groupby([track_col, dir_col]):
        latest = grp.sort_values(time_col).iloc[-1]
        anchors.append(
            Anchor(
                track=int(track),
                direction=str(direction),
                time_utc=latest[time_col].to_pydatetime(),
                provenance=f"ASF archive granule {latest[time_col].date()}",
            )
        )
    return sorted(anchors, key=lambda a: (a.direction, a.track))


def _first_present(df: pd.DataFrame, candidates: Iterable[str]) -> str:
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(
        f"None of {list(candidates)} present in ASF metadata. "
        f"Available: {sorted(df.columns)}"
    )


def anchors_from_config(manual: list[dict]) -> list[Anchor]:
    """Anchors supplied by hand in config.yaml (fallback / frozen reproducibility)."""
    out = []
    for m in manual:
        out.append(
            Anchor(
                track=int(m["track"]),
                direction=str(m["direction"]).upper(),
                time_utc=pd.Timestamp(m["time"]).tz_convert("UTC").to_pydatetime(),
                provenance="manual anchor (config.yaml)",
            )
        )
    if not out:
        raise ValueError(
            "anchor_source is 'config' but manual_anchors is empty. Populate it "
            "from ASF Vertex or the NISAR Reference Observation Plan."
        )
    return out


# ---------------------------------------------------------------------------
# 2. Cross-check against the Reference Observation Plan
# ---------------------------------------------------------------------------
def observation_plan_tracks(
    lat: float,
    lon: float,
    cache_dir: pathlib.Path = pathlib.Path("data/raw"),
    layer: int = 0,
) -> pd.DataFrame:
    """
    Track/frames in the NISAR Reference Observation Plan that contain the site.

    This is the authoritative statement of which tracks image the reserve, in
    which direction, and in which radar mode. It is the cross-check that catches
    the failure mode the archive alone cannot: a track that *will* acquire but
    has no granule in the archive yet (the pre-calibration release is a subset,
    and notably thin on ascending passes over the US east coast).

    Returns an empty DataFrame (with a warning) rather than raising if the
    service is unreachable, so a cached, archive-only run still completes.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"obsplan_{lat:.4f}_{lon:.4f}.json"

    if cache_file.exists():
        payload = json.loads(cache_file.read_text())
    else:
        url = f"{OBS_PLAN_FEATURESERVER}/{layer}/query"
        params = {
            "geometry": f"{lon},{lat}",
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "*",
            "returnGeometry": "false",
            "f": "json",
        }
        try:
            resp = requests.get(url, params=params, timeout=60)
            resp.raise_for_status()
            payload = resp.json()
            cache_file.write_text(json.dumps(payload))
        except Exception as exc:  # pragma: no cover
            print(
                f"  [warn] Observation Plan unreachable ({exc}). "
                "Proceeding on archive anchors alone -- coverage is UNVERIFIED."
            )
            return pd.DataFrame()

    feats = payload.get("features", [])
    if not feats:
        return pd.DataFrame()
    return pd.DataFrame([f["attributes"] for f in feats])


# ---------------------------------------------------------------------------
# 3. Propagate by exact repeat
# ---------------------------------------------------------------------------
def propagate(
    anchors: list[Anchor],
    start: dt.date,
    end: dt.date,
    repeat_days: int = REPEAT_DAYS_DEFAULT,
) -> pd.DataFrame:
    """
    Generate every overpass in [start, end] from the anchors, by exact repeat.

    Includes ALL overpasses -- both ascending and descending, at every time of
    day -- as specified. No filtering happens here; filtering is a downstream,
    reversible decision made in analysis.py, so that the raw geometry is always
    inspectable.

    Returns columns: overpass_utc, track, direction, cycle_n, anchor_provenance.
    """
    win_start = dt.datetime.combine(start, dt.time(0, 0), tzinfo=dt.timezone.utc)
    win_end = dt.datetime.combine(end, dt.time(23, 59, 59), tzinfo=dt.timezone.utc)
    step = dt.timedelta(days=repeat_days)

    rows = []
    for a in anchors:
        # Step from the anchor to the first overpass at or after win_start.
        n = -((a.time_utc - win_start) // step)  # ceil division for timedeltas
        t = a.time_utc + n * step
        while t < win_start:
            n += 1
            t = a.time_utc + n * step
        while t <= win_end:
            rows.append(
                {
                    "overpass_utc": t,
                    "track": a.track,
                    "direction": a.direction,
                    "cycle_n": int(n),
                    "anchor_provenance": a.provenance,
                }
            )
            n += 1
            t = a.time_utc + n * step

    if not rows:
        raise RuntimeError("No overpasses generated -- check anchors and window.")

    df = pd.DataFrame(rows).sort_values("overpass_utc").reset_index(drop=True)
    df["overpass_id"] = [f"OP{i + 1:03d}" for i in range(len(df))]
    return df


def verify_against_archive(
    overpasses: pd.DataFrame,
    anchors: list[Anchor],
    plan: pd.DataFrame,
) -> list[str]:
    """
    Consistency checks between the archive anchors and the observation plan.

    Returns a list of human-readable warnings. These are surfaced in the README
    and the dashboard rather than being silently swallowed, because each one is a
    reason a scheduled field day might not have a satellite behind it.
    """
    notes: list[str] = []
    anchor_tracks = {a.track for a in anchors}

    if plan.empty:
        notes.append(
            "Observation Plan was not consulted (service unreachable or cached "
            "empty). Track coverage is asserted from the archive alone."
        )
        return notes

    track_col = next(
        (c for c in plan.columns if c.lower() in {"track", "tracknumber", "path"}),
        None,
    )
    if track_col is None:
        notes.append(
            f"Could not identify a track column in the Observation Plan "
            f"(columns: {sorted(plan.columns)}). Cross-check skipped."
        )
        return notes

    plan_tracks = set(pd.to_numeric(plan[track_col], errors="coerce").dropna().astype(int))

    missing = plan_tracks - anchor_tracks
    if missing:
        notes.append(
            f"Tracks {sorted(missing)} are in the Observation Plan for this site "
            "but have NO anchoring granule in the archive. Their overpasses are "
            "therefore ABSENT from this calendar. This is the expected signature "
            "of the pre-calibration release being a subset (ascending passes over "
            "the US east coast are notably sparse). Re-run after July 2026 "
            "forward processing to capture them."
        )

    extra = anchor_tracks - plan_tracks
    if extra:
        notes.append(
            f"Tracks {sorted(extra)} have archive granules but do not appear in the "
            "Observation Plan for this site. Treat their future overpasses as "
            "unconfirmed -- the plan may have been revised."
        )

    if not missing and not extra:
        notes.append(
            f"Archive anchors and Observation Plan agree on covering tracks "
            f"{sorted(anchor_tracks)}."
        )
    return notes
