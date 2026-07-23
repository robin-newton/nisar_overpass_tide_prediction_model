"""
Command-line entry point.

    python -m nisar_tide run            # live: ASF + NOAA CO-OPS
    python -m nisar_tide run --demo     # synthetic fixtures, no network
    python -m nisar_tide run --config other.yaml
"""

from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import sys

import pandas as pd

from . import analysis, config, dashboard, demo, overpasses, tides


def run(cfg_path: str, use_demo: bool) -> int:
    cfg = config.load(cfg_path)
    site = cfg["site"]
    win = cfg["window"]
    out_dir = pathlib.Path(cfg["output"]["dir"])
    cache = pathlib.Path(cfg["output"]["cache_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    notes: list[str] = []
    if use_demo:
        notes.append(
            "<b>SYNTHETIC RUN.</b> Overpasses and tides are fabricated by demo.py "
            "to exercise the pipeline. Nothing here is real."
        )

    # ---- 1. Overpasses ------------------------------------------------------
    print("[1/5] Overpasses …")
    if use_demo:
        anchors = demo.synthetic_anchors()
        plan = pd.DataFrame()
    else:
        src = cfg["overpasses"]["anchor_source"]
        if src == "asf":
            anchors = overpasses.anchors_from_asf(
                site["lat"], site["lon"],
                cfg["overpasses"]["search_radius_km"], cache,
            )
        elif src == "config":
            anchors = overpasses.anchors_from_config(cfg["overpasses"]["manual_anchors"])
        else:
            raise ValueError(f"unknown anchor_source: {src}")
        plan = overpasses.observation_plan_tracks(site["lat"], site["lon"], cache)

    for a in anchors:
        print(f"      anchor: track {a.track:>4} {a.direction:<10} "
              f"{a.time_utc:%Y-%m-%d %H:%M} UTC  ({a.provenance})")

    ops = overpasses.propagate(
        anchors, win["start"], win["end"], cfg["overpasses"]["repeat_days"]
    )
    print(f"      {len(ops)} overpasses in window")

    notes += overpasses.verify_against_archive(ops, anchors, plan)

    # ---- 2. Tides -----------------------------------------------------------
    print("[2/5] Tides …")
    if use_demo:
        series = demo.synthetic_tide_series(
            win["start"], win["end"], cfg["tides"]["interval_minutes"]
        )
        hilo = demo.synthetic_hilo(series)
    else:
        series = tides.fetch_predictions(
            cfg["tides"]["station_id"], win["start"], win["end"],
            cfg["tides"]["datum"], cfg["tides"]["units"],
            cfg["tides"]["interval_minutes"], cache,
        )
        hilo = tides.fetch_hilo(
            cfg["tides"]["station_id"], win["start"], win["end"],
            cfg["tides"]["datum"], cfg["tides"]["units"], cache,
        )
        notes.append(
            "Tides are astronomical <b>predictions</b> (NOAA CO-OPS station "
            f"{cfg['tides']['station_id']}). They exclude wind setup and storm "
            "surge, which on this coast can offset water level by tens of "
            "centimetres. Verify observed water level before and after each flight."
        )
    print(f"      {len(series)} water-level points, {len(hilo)} hi/lo events")

    # ---- 3. Join & constrain ------------------------------------------------
    print("[3/5] Joining and testing the VI.4 joint constraint …")
    table = analysis.build_table(
        ops, series, hilo, site["lat"], site["lon"], site["timezone"], cfg
    )

    n_met = int(table["joint_constraint_met"].sum())
    n_near = int(table["overpass_near_low"].sum())
    print(f"      {n_met}/{len(table)} overpasses have a feasible drone flight")
    print(f"      {n_near}/{len(table)} overpasses fall near low tide")

    if n_met == 0:
        notes.append(
            "<b>NO overpass in this window admits a legal, near-low-tide drone "
            "flight within ±3 days.</b> The joint constraint as written in the "
            "proposal is unsatisfiable here — relax a parameter and document it."
        )

    # ---- 4. Write tables ----------------------------------------------------
    print("[4/5] Writing tables …")
    stamp = "SYNTHETIC_" if use_demo else ""
    main_csv = out_dir / f"{stamp}overpass_tide_table.csv"
    table.to_csv(main_csv, index=False)

    prio = table[table["joint_constraint_met"]].sort_values("priority_rank")
    prio_csv = out_dir / f"{stamp}priority_overpasses.csv"
    prio.to_csv(prio_csv, index=False)

    tide_csv = out_dir / f"{stamp}tide_series.csv"
    series.to_csv(tide_csv, index=False)   # consumed by the R plotting script
    hilo_csv = out_dir / f"{stamp}tide_hilo.csv"
    hilo.to_csv(hilo_csv, index=False)

    # ---- 5. Dashboard -------------------------------------------------------
    print("[5/5] Dashboard …")
    dash = dashboard.render(
        table, series, hilo, cfg, notes,
        out_dir / f"{stamp}dashboard.html", synthetic=use_demo,
    )

    print("\nOutputs:")
    for p in (main_csv, prio_csv, tide_csv, hilo_csv, dash):
        print(f"  {p}")
    print("\nStatic plots:  Rscript R/plots.R")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="nisar_tide")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="build the overpass × tide calendar")
    r.add_argument("--config", default="config.yaml")
    r.add_argument(
        "--demo",
        action="store_true",
        help="use SYNTHETIC fixtures (no network); outputs are NOT real",
    )
    args = ap.parse_args(argv)
    if args.cmd == "run":
        return run(args.config, args.demo)
    return 1


if __name__ == "__main__":
    sys.exit(main())
