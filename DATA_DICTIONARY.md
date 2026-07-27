# Data dictionary — `overpass_tide_table.csv`

One row per NISAR overpass of the Rachel Carson Reserve within the configured
window. **Every** overpass is retained — both flight directions, all times of day.
Filtering is a downstream, reversible decision; the master table is exhaustive by
design, so the raw geometry always remains inspectable.

Units: metres (water level), minutes or hours (time offsets), degrees (solar
altitude). All internal computation is UTC; local columns use `America/New_York`
(EDT→EST transition **1 Nov 2026**, inside the window).


## Identity and geometry

| Column 		| Type 			| Description 										|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `overpass_id` 	| str 			| stable label (`OP001`…), assigned in chronological order 				|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `overpass_utc` 	| datetime (UTC) 	| acquisition instant. Anchor + *n* × 12 d 						|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `overpass_local` 	| datetime 		| same instant, local time 								|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `local_tz` 		| str 			| `EDT` or `EST` — makes the DST transition explicit rather than implicit 		|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `track` 		| int 			| NISAR track (path) number 								|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `direction` 		| str 			| `ASCENDING` (~18:00 local solar) or `DESCENDING` (~06:00) 				|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `cycle_n` 		| int 			| repeat cycles elapsed since the anchor. `0` = the anchor itself 			|
|----------------------	|----------------------	|--------------------------------------------------------------------------------------	|
| `anchor_provenance` 	| str 			| where the anchor came from; carried into every row so no date is ever untraceable	|


## Tide at the overpass

| Column 			| Type		| Description 										|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `water_level_m_mllw` 		| float 	| predicted water level at the acquisition instant, interpolated from the 6-min series	|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `tide_stage` 			| str 		| `flood` or `ebb`, from the bracketing high/low events					|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `offset_to_low_min` 		| float 	| **Signed** minutes to the nearest predicted low tide; **Negative = overpass precedes	| 
|				|		| the low** 										|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `abs_offset_to_low_h` 	| float 	| absolute value of the above, in hours 						|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `nearest_low_utc` 		| datetime 	| time of that low tide 								|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `nearest_low_m` 		| float 	| that low tide's predicted height							|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `spring_neap` 		| str 		| `spring` / `intermediate` / `neap`, by percentile of the daily tidal range across	| 
|				|		| the window; range — not lunar phase — is used because range is what governs exposed	| 
|				|		| intertidal area, which is what the inundation validation depends on 			|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `daily_tidal_range_m` 	| float 	| range of the local calendar day containing the overpass 				|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `overpass_near_low`		| bool 		| `\|offset\| ≤ constraints.overpass_near_low_hours` (default 1.5 h) 			|
|-------------------------------|---------------|---------------------------------------------------------------------------------------|
| `sun_alt_at_overpass_deg'	| float 	| Solar altitude at the acquisition. **Informational only** — SAR is active and		| 
|				|		| indifferent to illumination. Included because the dawn–dusk orbit makes 		|
|				|		| this counter-intuitive 								|


## Drone flight

A **candidate flight** satisfies all three of the proposal's conditions at once:
(1) within **±1 h of a low tide**
(2) within **±3 days of the overpass**, 
(3) and in legal flying light (sun ≥ −6°, civil twilight per 14 CFR 107.29; set
    'min_sun_altitude_deg: 0.0` for strict daylight)

The band around each low tide is scanned at 6-minute steps; if the slack itself is not flyable, 
a flyable instant *within the hour* still qualifies, which is faithful to the proposal as written.


| Column 				| Type 		| Description 									|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `n_candidate_flights` 		| int 		| number of qualifying flight opportunities 					|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `joint_constraint_met` 		| bool 		| `n_candidate_flights > 0` **the verdict for this overpass** 			|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `best_flight_local` 			| datetime 	| best candidate: closest to true low water, ties broken by proximity to the	| 
|					|		| overpass; empty if none							|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `best_flight_low_offset_min` 		| float 	| how far that flight sits from the low-tide slack 				|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `best_flight_lag_from_overpass_d` 	| float 	| signed days from overpass to that flight					|
|---------------------------------------|---------------|-------------------------------------------------------------------------------|
| `priority_rank` 			| int 		| ranking for the inundation work: ascending in `abs_offset_to_low_h`, with 	|
|					|		| overpasses failing the joint constraint forced to the bottom **1 = best** 	|

## Interpreting `priority_rank`

Rank rewards overpasses the satellite caught **near low water** — those maximise
exposed-intertidal contrast, so detection skill is genuinely tested rather than the
analysis degenerating into "quantifying near-uniform flooding" (VI.4). Overpasses
without a feasible flight are demoted regardless of how good their tide was, because
an acquisition with no reference data cannot validate anything.

**High-tide overpasses are not worthless.** VI.6 notes that per-habitat inundation F1
requires the *inundated* state to actually be sampled in the habitats that flood.
A deliberate subset of high-water acquisitions is needed to populate that cell. Sort
by `water_level_m_mllw` descending to select them; do not simply discard everything
with a poor `priority_rank`.
