"""
Self-contained interactive HTML dashboard.

Design constraints, in order of priority:
  1. It must be a SINGLE file with no external assets or CDN calls, so it can be
     committed to the repo, opened from disk in ten years, and still work.
  2. It must never silently hide a failed constraint. Overpasses that fail the
     VI.4 joint test are shown, flagged, and filterable -- not dropped.
  3. It must carry its own provenance: source of anchors, station, datum, and
     the SYNTHETIC banner when applicable, so a figure cannot escape into a
     manuscript without its caveats attached.

Plotly is inlined (~3 MB) rather than linked, in service of (1).
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd
import plotly.graph_objects as go
from plotly.offline import get_plotlyjs

__all__ = ["render"]


def render(
    table: pd.DataFrame,
    series: pd.DataFrame,
    hilo: pd.DataFrame,
    cfg: dict,
    notes: list[str],
    out_path: pathlib.Path,
    synthetic: bool = False,
) -> pathlib.Path:
    tz = cfg["site"]["timezone"]
    con = cfg["constraints"]

    ser = series.copy()
    ser["t_local"] = ser["time_utc"].dt.tz_convert(tz)
    tab = table.copy()

    # ---------------- Figure 1: tide curve with overpasses overlaid -----------
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=ser["t_local"],
            y=ser["water_level_m"],
            mode="lines",
            name="Predicted tide",
            line=dict(width=1, color="#3b7ea1"),
            hovertemplate="%{x|%Y-%m-%d %H:%M}<br>%{y:.2f} m<extra></extra>",
        )
    )

    for met, colour, label in [
        (True, "#1a9850", "Overpass — joint constraint MET"),
        (False, "#d73027", "Overpass — joint constraint FAILED"),
    ]:
        sub = tab[tab["joint_constraint_met"] == met]
        if sub.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sub["overpass_local"],
                y=sub["water_level_m_mllw"],
                mode="markers",
                name=label,
                marker=dict(
                    size=9,
                    color=colour,
                    symbol=[
                        "triangle-up" if d == "ASCENDING" else "triangle-down"
                        for d in sub["direction"]
                    ],
                    line=dict(width=1, color="white"),
                ),
                customdata=sub[
                    [
                        "overpass_id",
                        "track",
                        "direction",
                        "offset_to_low_min",
                        "tide_stage",
                        "spring_neap",
                        "n_candidate_flights",
                    ]
                ].values,
                hovertemplate=(
                    "<b>%{customdata[0]}</b> · track %{customdata[1]} "
                    "(%{customdata[2]})<br>"
                    "%{x|%Y-%m-%d %H:%M} local<br>"
                    "Water level: %{y:.2f} m MLLW<br>"
                    "Offset to nearest low: %{customdata[3]:.0f} min<br>"
                    "Stage: %{customdata[4]} · %{customdata[5]}<br>"
                    "Candidate flights: %{customdata[6]}<extra></extra>"
                ),
            )
        )

    fig.update_layout(
        title="Predicted tide at Beaufort (Duke Marine Lab, 8656483) with NISAR overpasses",
        xaxis_title=f"Local time ({tz})",
        yaxis_title="Water level (m, MLLW)",
        hovermode="closest",
        height=460,
        margin=dict(l=60, r=20, t=60, b=50),
        legend=dict(orientation="h", y=-0.2),
        plot_bgcolor="#fbfbfa",
    )

    # ---------------- Figure 2: the VI.4 scatter ------------------------------
    # x = how far the OVERPASS fell from low tide (what we cannot control)
    # y = how far the best candidate FLIGHT falls from low tide (what we can)
    fig2 = go.Figure()
    ok = tab[tab["joint_constraint_met"]]
    bad = tab[~tab["joint_constraint_met"]]

    if not ok.empty:
        fig2.add_trace(
            go.Scatter(
                x=ok["offset_to_low_min"] / 60.0,
                y=ok["best_flight_low_offset_min"],
                mode="markers",
                name="Joint constraint met",
                marker=dict(size=10, color="#1a9850"),
                customdata=ok[["overpass_id", "best_flight_lag_from_overpass_d"]].values,
                hovertemplate=(
                    "<b>%{customdata[0]}</b><br>"
                    "Overpass offset from low: %{x:.1f} h<br>"
                    "Best flight offset from low: %{y:.0f} min<br>"
                    "Flight lag from overpass: %{customdata[1]:.1f} d<extra></extra>"
                ),
            )
        )
    if not bad.empty:
        fig2.add_trace(
            go.Scatter(
                x=bad["offset_to_low_min"] / 60.0,
                y=[0] * len(bad),
                mode="markers",
                name="No feasible flight",
                marker=dict(size=10, color="#d73027", symbol="x"),
                customdata=bad[["overpass_id"]].values,
                hovertemplate="<b>%{customdata[0]}</b><br>No feasible flight<extra></extra>",
            )
        )
    fig2.add_vrect(
        x0=-con["overpass_near_low_hours"],
        x1=con["overpass_near_low_hours"],
        fillcolor="#1a9850",
        opacity=0.07,
        line_width=0,
        annotation_text="overpass near low tide",
        annotation_position="top left",
    )
    fig2.update_layout(
        title="What the satellite saw (x) vs. what we can fly (y)",
        xaxis_title="Overpass offset from nearest low tide (h; negative = before low)",
        yaxis_title="Best candidate flight: offset from low tide (min)",
        height=420,
        margin=dict(l=60, r=20, t=60, b=50),
        legend=dict(orientation="h", y=-0.25),
        plot_bgcolor="#fbfbfa",
    )

    # ---------------- Table -----------------------------------------------------
    cols = [
        "overpass_id",
        "overpass_local",
        "track",
        "direction",
        "water_level_m_mllw",
        "tide_stage",
        "offset_to_low_min",
        "spring_neap",
        "overpass_near_low",
        "joint_constraint_met",
        "best_flight_local",
        "best_flight_low_offset_min",
        "best_flight_lag_from_overpass_d",
        "priority_rank",
    ]
    disp = tab[cols].copy()
    disp["overpass_local"] = disp["overpass_local"].dt.strftime("%Y-%m-%d %H:%M")
    disp["best_flight_local"] = disp["best_flight_local"].apply(
        lambda v: v.strftime("%Y-%m-%d %H:%M") if pd.notna(v) else "—"
    )
    rows_json = json.dumps(disp.astype(object).where(pd.notna(disp), None).values.tolist())
    cols_json = json.dumps(cols)

    # ---------------- Summary stats --------------------------------------------
    n = len(tab)
    n_met = int(tab["joint_constraint_met"].sum())
    n_near = int(tab["overpass_near_low"].sum())
    n_both = int((tab["joint_constraint_met"] & tab["overpass_near_low"]).sum())
    n_asc = int((tab["direction"] == "ASCENDING").sum())
    n_desc = int((tab["direction"] == "DESCENDING").sum())

    banner = ""
    if synthetic:
        banner = (
            '<div class="synthetic">SYNTHETIC DEMONSTRATION DATA — '
            'these values are fabricated by demo.py to exercise the layout. '
            'They are NOT NISAR overpasses and NOT NOAA tide predictions. '
            'Do not plan fieldwork or cite anything from this page.</div>'
        )

    notes_html = "".join(f"<li>{n_}</li>" for n_ in notes) or "<li>None.</li>"
    fig1_json = fig.to_json()
    fig2_json = fig2.to_json()

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>NISAR × Tide Coordination — Rachel Carson Reserve</title>
<script>{get_plotlyjs()}</script>
<style>
  :root {{ --ink:#1c1c1a; --muted:#6b6a66; --rule:#dcdad4; --accent:#3b7ea1; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; padding:32px 28px 64px; background:#f6f5f2; color:var(--ink);
         font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif; }}
  .wrap {{ max-width:1180px; margin:0 auto; }}
  h1 {{ font-size:24px; margin:0 0 4px; letter-spacing:-0.01em; }}
  .sub {{ color:var(--muted); font-size:14px; margin-bottom:22px; }}
  .synthetic {{ background:#7c1d1d; color:#fff; padding:12px 16px; border-radius:6px;
                font-weight:600; margin-bottom:20px; letter-spacing:0.01em; }}
  .cards {{ display:flex; gap:12px; flex-wrap:wrap; margin-bottom:22px; }}
  .card {{ background:#fff; border:1px solid var(--rule); border-radius:8px;
           padding:14px 18px; min-width:150px; flex:1; }}
  .card .n {{ font-size:26px; font-weight:650; letter-spacing:-0.02em; }}
  .card .l {{ font-size:12px; color:var(--muted); text-transform:uppercase;
              letter-spacing:0.06em; margin-top:2px; }}
  .panel {{ background:#fff; border:1px solid var(--rule); border-radius:8px;
            padding:8px 8px 4px; margin-bottom:22px; }}
  .controls {{ background:#fff; border:1px solid var(--rule); border-radius:8px;
               padding:14px 18px; margin-bottom:14px; display:flex; gap:20px;
               flex-wrap:wrap; align-items:center; }}
  label {{ font-size:13px; color:var(--muted); }}
  select, input {{ font:inherit; font-size:13px; padding:4px 8px;
                   border:1px solid var(--rule); border-radius:5px; background:#fff; }}
  table {{ width:100%; border-collapse:collapse; background:#fff; font-size:13px; }}
  th {{ text-align:left; padding:9px 10px; border-bottom:2px solid var(--rule);
        font-size:11px; text-transform:uppercase; letter-spacing:0.05em;
        color:var(--muted); cursor:pointer; white-space:nowrap; }}
  th:hover {{ color:var(--accent); }}
  td {{ padding:8px 10px; border-bottom:1px solid #f0eeea; white-space:nowrap; }}
  tr:hover td {{ background:#fafaf8; }}
  .met {{ color:#1a7a42; font-weight:600; }}
  .fail {{ color:#c0392b; font-weight:600; }}
  .notes {{ background:#fffdf4; border:1px solid #e8dfae; border-radius:8px;
            padding:14px 18px 14px 34px; font-size:13.5px; margin-bottom:22px; }}
  .notes h3 {{ margin:0 0 6px -16px; font-size:12px; text-transform:uppercase;
               letter-spacing:0.06em; color:#8a7420; }}
  footer {{ color:var(--muted); font-size:12px; margin-top:28px;
            border-top:1px solid var(--rule); padding-top:14px; }}
  code {{ background:#efeee9; padding:1px 5px; border-radius:3px; font-size:12px; }}
</style>
</head>
<body>
<div class="wrap">
  {banner}
  <h1>NISAR overpass × tide coordination</h1>
  <div class="sub">
    {cfg['site']['name']} · {cfg['window']['start']} to {cfg['window']['end']} ·
    tides from NOAA CO-OPS station {cfg['tides']['station_id']}
    (Beaufort, Duke Marine Lab), datum {cfg['tides']['datum']} ·
    implements Research Blueprint Part VI.4
  </div>

  <div class="cards">
    <div class="card"><div class="n">{n}</div><div class="l">Overpasses</div></div>
    <div class="card"><div class="n">{n_asc} / {n_desc}</div><div class="l">Asc / Desc</div></div>
    <div class="card"><div class="n">{n_near}</div><div class="l">Near low tide</div></div>
    <div class="card"><div class="n">{n_met}</div><div class="l">Flight feasible</div></div>
    <div class="card"><div class="n">{n_both}</div><div class="l">Both — priority</div></div>
  </div>

  <div class="notes">
    <h3>Provenance &amp; warnings</h3>
    <ul style="margin:0; padding-left:16px;">{notes_html}</ul>
  </div>

  <div class="panel" id="fig1"></div>
  <div class="panel" id="fig2"></div>

  <div class="controls">
    <span><label>Direction</label>
      <select id="fdir">
        <option value="">all</option>
        <option value="ASCENDING">ascending</option>
        <option value="DESCENDING">descending</option>
      </select></span>
    <span><label>Joint constraint</label>
      <select id="fmet">
        <option value="">all</option>
        <option value="true">met only</option>
        <option value="false">failed only</option>
      </select></span>
    <span><label>Overpass near low tide</label>
      <select id="fnear">
        <option value="">all</option>
        <option value="true">near-low only</option>
      </select></span>
    <span><label>Max |offset to low| (min)</label>
      <input type="number" id="fmax" placeholder="e.g. 90" style="width:90px"></span>
    <span id="count" style="color:var(--muted); font-size:13px;"></span>
  </div>

  <table id="tbl"><thead><tr id="hdr"></tr></thead><tbody id="tb"></tbody></table>

  <footer>
    Overpass times derived by exact 12-day repeat propagation from real archive
    anchors, cross-checked against the NISAR Reference Observation Plan — not by
    TLE/SGP4 zenith prediction, which cannot represent a left-looking 240 km
    offset swath. Tides are astronomical <em>predictions</em> and exclude wind
    setup and storm surge. Re-run <code>python -m nisar_tide run</code> after each
    observation-plan revision.
  </footer>
</div>

<script>
const COLS = {cols_json};
const ROWS = {rows_json};
const IDX = Object.fromEntries(COLS.map((c,i)=>[c,i]));
let sortCol = IDX['overpass_local'], sortAsc = true;

const hdr = document.getElementById('hdr');
COLS.forEach((c,i) => {{
  const th = document.createElement('th');
  th.textContent = c.replace(/_/g,' ');
  th.onclick = () => {{ if (sortCol===i) sortAsc=!sortAsc; else {{sortCol=i; sortAsc=true;}} draw(); }};
  hdr.appendChild(th);
}});

function passes(r) {{
  const d = document.getElementById('fdir').value;
  const m = document.getElementById('fmet').value;
  const nr = document.getElementById('fnear').value;
  const mx = document.getElementById('fmax').value;
  if (d && r[IDX['direction']] !== d) return false;
  if (m && String(r[IDX['joint_constraint_met']]) !== m) return false;
  if (nr && String(r[IDX['overpass_near_low']]) !== nr) return false;
  if (mx && Math.abs(r[IDX['offset_to_low_min']]) > Number(mx)) return false;
  return true;
}}

function draw() {{
  const rows = ROWS.filter(passes).sort((a,b) => {{
    let x=a[sortCol], y=b[sortCol];
    if (x===null) return 1; if (y===null) return -1;
    if (typeof x === 'number' && typeof y === 'number') return sortAsc ? x-y : y-x;
    x=String(x); y=String(y);
    return sortAsc ? x.localeCompare(y) : y.localeCompare(x);
  }});
  const tb = document.getElementById('tb');
  tb.innerHTML = '';
  rows.forEach(r => {{
    const tr = document.createElement('tr');
    r.forEach((v,i) => {{
      const td = document.createElement('td');
      if (COLS[i]==='joint_constraint_met') {{
        td.textContent = v ? 'met' : 'failed';
        td.className = v ? 'met' : 'fail';
      }} else if (COLS[i]==='overpass_near_low') {{
        td.textContent = v ? 'yes' : 'no';
      }} else {{
        td.textContent = (v===null||v===undefined) ? '—' : v;
      }}
      tr.appendChild(td);
    }});
    tb.appendChild(tr);
  }});
  document.getElementById('count').textContent =
    rows.length + ' of ' + ROWS.length + ' overpasses shown';
}}

['fdir','fmet','fnear','fmax'].forEach(id =>
  document.getElementById(id).addEventListener('input', draw));

const F1 = {fig1_json};
Plotly.newPlot('fig1', F1.data, F1.layout, {{responsive:true}});
const F2 = {fig2_json};
Plotly.newPlot('fig2', F2.data, F2.layout, {{responsive:true}});
draw();
</script>
</body>
</html>"""

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    return out_path
