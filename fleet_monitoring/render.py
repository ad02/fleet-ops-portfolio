# fleet_monitoring/render.py
"""Render stage — latest snapshot + alerts -> a single self-contained dashboard.html.

Four tabs (Overview, Sites, Trends, Changelog). Plain string formatting, an inline
<style> design system, and one inline <script> for tab switching, table sort, and
site search. No template engine, no external assets — the file opens anywhere.
"""
from __future__ import annotations
import argparse
import html as html_mod
import json
import sys
from datetime import datetime, timezone

from .models import SNAPSHOTS_DIR, DASHBOARD_FILE, SEVERITY_ORDER
from .timeseries import read_all

_STALE_HOURS = 36


def _esc(v) -> str:
    return html_mod.escape(str(v))


def _freshness(captured_at: str) -> tuple[str, str]:
    """Returns (label, css_class). css_class is 'fresh' or 'stale'."""
    try:
        when = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return "freshness unknown", "stale"
    age_h = (datetime.now(timezone.utc) - when).total_seconds() / 3600
    if age_h <= _STALE_HOURS:
        return "fresh", "fresh"
    return f"stale - {age_h:.0f}h old", "stale"


def _account_bandwidth(snapshot: dict) -> dict[str, float]:
    acct: dict[str, float] = {}
    for s in snapshot.get("sites", []):
        wpe = s.get("wpe") or {}
        # Prefer the friendly account name (e.g. 'account-1'); fall back to
        # the UUID for older snapshots written before account_name was added.
        a = wpe.get("account_name") or wpe.get("account")
        if a and wpe.get("bandwidth_gb_30d") is not None:
            acct[a] = acct.get(a, 0) + wpe["bandwidth_gb_30d"]
    return acct


def _stat_cards(snapshot: dict) -> str:
    alerts = snapshot.get("alerts", [])
    new_count = sum(1 for a in alerts if a["state"] == "new")
    total_bw = sum(_account_bandwidth(snapshot).values())
    cov = snapshot.get("run", {}).get("coverage", {})
    total_sites = snapshot.get("roster_summary", {}).get("total", 0)
    cards = [
        ("Total fleet bandwidth", f"{total_bw:,.0f} GB", "30-day rollup", ""),
        ("Sites monitored", f"{total_sites:,}", "WPE installs + CF zones", ""),
        ("New alerts", str(new_count), "since last run",
         "danger" if new_count else "ok"),
        ("Collection coverage", f"WPE {cov.get('wpe', '?')}",
         f"CF {cov.get('cf_config', '?')}", ""),     # _esc applied uniformly below
    ]
    out = []
    for label, value, sub, cls in cards:
        out.append(
            f'<div class="stat-card {cls}">'
            f'<div class="stat-label">{_esc(label)}</div>'
            f'<div class="stat-value">{_esc(value)}</div>'
            f'<div class="stat-sub">{_esc(sub)}</div></div>')
    return f'<div class="stat-grid">{"".join(out)}</div>'


def _needs_attention(snapshot: dict) -> str:
    alerts = snapshot.get("alerts", [])
    new_alerts = sorted([a for a in alerts if a["state"] == "new"],
                        key=lambda a: SEVERITY_ORDER.get(a["severity"], 9))
    ongoing = sum(1 for a in alerts if a["state"] == "ongoing")
    resolved = sum(1 for a in alerts if a["state"] == "resolved")
    muted = sum(1 for a in alerts if a["state"] == "muted")

    if new_alerts:
        items = []
        for a in new_alerts:
            items.append(
                f'<li class="alert sev-{_esc(a["severity"])}">'
                f'<span class="sev-pill sev-{_esc(a["severity"])}">{_esc(a["severity"])}</span>'
                f'<span class="alert-site">{_esc(a["site_key"])}</span>'
                f'<span class="alert-rule">{_esc(a["rule"])}</span>'
                f'<span class="alert-summary">{_esc(a["summary"])}</span></li>')
        body = f'<ul class="alert-list">{"".join(items)}</ul>'
    else:
        total = snapshot.get("roster_summary", {}).get("total", 0)
        body = ('<div class="all-clear"><span class="all-clear-mark">&#10003;</span>'
                f'<div><strong>All clear</strong><br>'
                f'<span class="muted">{total} sites checked, last run '
                f'{_esc(snapshot.get("date", "?"))}, nothing new.</span></div></div>')

    badge_cls = "danger" if new_alerts else "ok"
    return f"""
    <section class="panel attention">
      <div class="panel-head">
        <h2>Needs Attention</h2>
        <span class="count-badge {badge_cls}">{len(new_alerts)} NEW</span>
      </div>
      {body}
      <div class="lifecycle-line">
        <span>{ongoing} ongoing</span><span>{resolved} resolved this run</span>
        <span>{muted} muted</span>
      </div>
    </section>"""


def _fleet_rollup(snapshot: dict) -> str:
    acct = _account_bandwidth(snapshot)
    if not acct:
        return ('<section class="panel"><div class="panel-head"><h2>Fleet Rollup</h2></div>'
                '<p class="muted">No WPE bandwidth data in this snapshot.</p></section>')
    peak = max(acct.values()) or 1
    bars = []
    for a, gb in sorted(acct.items(), key=lambda kv: -kv[1]):
        pct = gb / peak * 100
        bars.append(
            f'<div class="bar-row"><span class="bar-label">{_esc(a)}</span>'
            f'<span class="bar-track"><span class="bar-fill" style="width:{pct:.1f}%">'
            f'</span></span><span class="bar-value">{gb:,.0f} GB</span></div>')
    rs = snapshot.get("roster_summary", {})
    return f"""
    <section class="panel">
      <div class="panel-head"><h2>Fleet Rollup &mdash; bandwidth by WPE account</h2></div>
      <div class="bars">{"".join(bars)}</div>
      <p class="muted rollup-foot">{rs.get('wpe+cf', 0)} WPE+CF &middot;
        {rs.get('wpe-only', 0)} WPE-only &middot; {rs.get('cf-only', 0)} CF-only</p>
    </section>"""


def _overview_tab(snapshot: dict) -> str:
    return (_stat_cards(snapshot) + _needs_attention(snapshot)
            + _fleet_rollup(snapshot))


def _sites_tab(snapshot: dict) -> str:
    rows = []
    for s in sorted(snapshot.get("sites", []),
                    key=lambda s: -((s.get("wpe") or {}).get("bandwidth_gb_30d") or 0)):
        wpe = s.get("wpe") or {}
        cf_an = (s.get("cf") or {}).get("analytics") or {}
        ac = s.get("alerts_count", 0)
        badge = (f'<span class="count-badge danger">{ac}</span>' if ac
                 else '<span class="count-badge ok">0</span>')
        rows.append(
            f'<tr><td class="site">{_esc(s["key"])}</td>'
            f'<td>{_esc(wpe.get("account") or "&mdash;")}</td>'
            f'<td class="num">{_esc(wpe.get("bandwidth_gb_30d", "&mdash;"))}</td>'
            f'<td class="num">{_esc(wpe.get("mb_per_visit", "&mdash;"))}</td>'
            f'<td class="num">{_esc(wpe.get("billable_visits_30d", "&mdash;"))}</td>'
            f'<td class="num">{_esc(cf_an.get("cache_hit_rate", "&mdash;"))}</td>'
            f'<td class="num">{_esc(cf_an.get("threats", "&mdash;"))}</td>'
            f'<td class="join">{_esc(s.get("join_state", "&mdash;"))}</td>'
            f'<td class="num">{badge}</td></tr>')
    return f"""
    <section class="panel">
      <div class="panel-head">
        <h2>Sites</h2>
        <input id="site-search" type="search" placeholder="Filter sites..."
               oninput="filterSites()">
      </div>
      <div class="table-wrap">
      <table id="sites-table"><thead><tr>
        <th>Site</th><th>Account</th><th class="num">BW GB</th><th class="num">MB/v</th>
        <th class="num">Visits</th><th class="num">Cache %</th><th class="num">Threats</th>
        <th>Join</th><th class="num">Alerts</th>
      </tr></thead><tbody>{"".join(rows)}</tbody></table>
      </div>
      <p class="muted">{len(rows)} sites &middot; click a column header to sort &middot;
        type to filter</p>
    </section>"""


def _fleet_total_by_date(timeseries_rows: list[dict]) -> dict[str, float]:
    """Sum each site's 30d-rolling bandwidth into a fleet total per snapshot date."""
    by_date: dict[str, float] = {}
    for r in timeseries_rows:
        if r.get("bandwidth_gb") is not None:
            by_date[r["date"]] = by_date.get(r["date"], 0) + r["bandwidth_gb"]
    return by_date


def _period_delta(by_date: dict[str, float], period_days: int) -> dict | None:
    """Compare today's fleet total to the snapshot ~`period_days` ago.

    Returns {period_days, current_date, prev_date, current_gb, prev_gb,
    delta_gb, delta_pct} or None when there's no qualifying earlier snapshot.

    Since each `bandwidth_gb` is a 30-day rolling total, two snapshots taken
    N days apart give a clean "how has 30d usage moved" comparison.
    """
    if not by_date:
        return None
    from datetime import date, timedelta
    dates = sorted(by_date.keys())
    current_date = dates[-1]
    cur = date.fromisoformat(current_date)
    target = (cur - timedelta(days=period_days)).isoformat()
    prev_candidates = [d for d in dates if d <= target]
    if not prev_candidates:
        return None
    prev_date = prev_candidates[-1]
    current_gb = by_date[current_date]
    prev_gb = by_date[prev_date]
    delta_gb = current_gb - prev_gb
    delta_pct = (delta_gb / prev_gb * 100) if prev_gb > 0 else 0.0
    return {
        "period_days": period_days, "current_date": current_date,
        "prev_date": prev_date, "current_gb": current_gb, "prev_gb": prev_gb,
        "delta_gb": delta_gb, "delta_pct": delta_pct,
    }


def _period_comparison_html(by_date: dict[str, float]) -> str:
    """Period-over-period table for fleet bandwidth: 7d / 15d / 30d windows.

    Each row compares today's 30d-rolling total against the same metric N days
    ago. Color: green for an improvement (bandwidth went down), red for a rise,
    gray when there's no qualifying earlier snapshot yet (history still building).
    """
    if not by_date:
        return ""
    today_str = sorted(by_date.keys())[-1]
    rows = []
    for days in (7, 15, 30):
        d = _period_delta(by_date, days)
        if d is None:
            rows.append(
                f'<tr><td>{days} days</td><td colspan="3" class="muted">'
                f'history building &mdash; need a snapshot from ~{days} days ago'
                f'</td></tr>')
            continue
        delta = d["delta_gb"]
        arrow = "&darr;" if delta < 0 else ("&uarr;" if delta > 0 else "&middot;")
        cls = "delta-good" if delta < 0 else ("delta-bad" if delta > 0 else "delta-flat")
        rows.append(
            f'<tr><td>{days} days '
            f'<span class="muted">({_esc(d["prev_date"])} &rarr; {_esc(d["current_date"])})</span></td>'
            f'<td class="num">{d["prev_gb"]:,.0f} GB</td>'
            f'<td class="num">{d["current_gb"]:,.0f} GB</td>'
            f'<td class="num {cls}">{arrow} {abs(delta):,.0f} GB '
            f'({d["delta_pct"]:+.1f}%)</td></tr>')
    return f"""
    <section class="panel">
      <div class="panel-head"><h2>Improving? &mdash; period comparison</h2></div>
      <table class="periods"><thead><tr>
        <th>Window</th><th class="num">Then</th><th class="num">Now</th>
        <th class="num">Change</th>
      </tr></thead><tbody>{"".join(rows)}</tbody></table>
      <p class="muted">Each row: today&#39;s fleet 30d-rolling total vs the same
        metric N days ago. Down (green) = improving, up (red) = regressing.
        Snapshot for {_esc(today_str)}.</p>
    </section>"""


def _trends_tab(timeseries_rows: list[dict]) -> str:
    by_date = _fleet_total_by_date(timeseries_rows)
    if not by_date:
        return ('<section class="panel"><div class="panel-head"><h2>Trends</h2></div>'
                '<p class="muted">No history yet &mdash; trends build as snapshots '
                'accumulate. Come back after a few daily runs.</p></section>')
    peak = max(by_date.values()) or 1
    cols = []
    for d, gb in sorted(by_date.items()):
        h = gb / peak * 100
        cols.append(
            f'<div class="chart-col" title="{_esc(d)}: {gb:,.0f} GB">'
            f'<span class="chart-bar" style="height:{h:.1f}%"></span>'
            f'<span class="chart-x">{_esc(d[5:])}</span></div>')
    chart_section = f"""
    <section class="panel">
      <div class="panel-head"><h2>Fleet bandwidth over time</h2></div>
      <div class="chart">{"".join(cols)}</div>
      <p class="muted">Total fleet bandwidth per snapshot. Hover a bar for the value.</p>
    </section>"""
    return _period_comparison_html(by_date) + chart_section


def _changelog_tab(snapshot: dict) -> str:
    drift = [a for a in snapshot.get("alerts", []) if a["rule"] == "config_drift"]
    if not drift:
        return ('<section class="panel"><div class="panel-head">'
                '<h2>Config Changelog</h2></div>'
                '<p class="muted">No Cloudflare config changes detected this run.</p>'
                '</section>')
    rows = []
    for a in drift:
        attr = a["detail"].get("attribution", "&mdash;")
        rows.append(
            f'<tr><td>{_esc(snapshot["date"])}</td>'
            f'<td class="site">{_esc(a["site_key"])}</td>'
            f'<td>{_esc(a["summary"])}</td>'
            f'<td><span class="sev-pill sev-{_esc(a["severity"])}">'
            f'{_esc(a["severity"])}</span></td>'
            f'<td><span class="attr-pill attr-{_esc(attr)}">{_esc(attr)}</span></td></tr>')
    return f"""
    <section class="panel">
      <div class="panel-head">
        <h2>Config Changelog &mdash; Cloudflare drift this run</h2>
      </div>
      <div class="table-wrap">
      <table><thead><tr>
        <th>Date</th><th>Site</th><th>Change</th><th>Severity</th><th>By</th>
      </tr></thead><tbody>{"".join(rows)}</tbody></table>
      </div>
    </section>"""


_CSS = """
:root{
  --bg:#f5f6f8;--card:#fff;--border:#e5e7eb;--ink:#111827;--muted:#6b7280;
  --accent:#2563eb;--crit:#dc2626;--crit-bg:#fef2f2;--warn:#d97706;--warn-bg:#fffbeb;
  --info:#2563eb;--info-bg:#eff6ff;--ok:#16a34a;--ok-bg:#f0fdf4;
}
*{box-sizing:border-box}
body{margin:0;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
  background:var(--bg);color:var(--ink);font-size:14px;line-height:1.5}
header{position:sticky;top:0;z-index:10;background:var(--ink);color:#fff;
  padding:12px 24px;display:flex;align-items:center;gap:14px;font-size:13px}
header .logo{font-weight:700;font-size:15px}
header .meta{color:#9ca3af}
header .pill{margin-left:auto;padding:3px 10px;border-radius:999px;font-weight:600;
  font-size:12px}
header .pill.fresh{background:var(--ok-bg);color:var(--ok)}
header .pill.stale{background:var(--crit-bg);color:var(--crit)}
nav{position:sticky;top:45px;z-index:9;background:var(--card);
  border-bottom:1px solid var(--border);padding:0 24px;display:flex;gap:2px}
nav button{padding:12px 18px;border:0;background:0;cursor:pointer;font-size:14px;
  color:var(--muted);border-bottom:2px solid transparent}
nav button:hover{color:var(--ink)}
nav button.active{color:var(--accent);border-bottom-color:var(--accent);font-weight:600}
main{padding:24px;max-width:1180px;margin:0 auto}
.tab{display:none}.tab.active{display:block}
.stat-grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-bottom:18px}
.stat-card{background:var(--card);border:1px solid var(--border);border-radius:10px;
  padding:16px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.stat-card.danger{border-color:var(--crit);background:var(--crit-bg)}
.stat-card.ok .stat-value{color:var(--ok)}
.stat-label{color:var(--muted);font-size:12px;text-transform:uppercase;
  letter-spacing:.03em}
.stat-value{font-size:26px;font-weight:700;margin:4px 0}
.stat-sub{color:var(--muted);font-size:12px}
.panel{background:var(--card);border:1px solid var(--border);border-radius:10px;
  padding:18px;margin-bottom:18px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.panel-head{display:flex;align-items:center;gap:12px;margin-bottom:12px}
.panel-head h2{font-size:15px;margin:0}
.panel.attention{border-left:4px solid var(--crit)}
.count-badge{padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700}
.count-badge.danger{background:var(--crit-bg);color:var(--crit)}
.count-badge.ok{background:var(--ok-bg);color:var(--ok)}
.alert-list{list-style:none;margin:0;padding:0}
.alert{display:flex;align-items:center;gap:10px;padding:9px 12px;border-radius:8px;
  margin:6px 0}
.alert.sev-critical{background:var(--crit-bg)}
.alert.sev-warning{background:var(--warn-bg)}
.alert.sev-info{background:var(--info-bg)}
.sev-pill{padding:2px 8px;border-radius:999px;font-size:11px;font-weight:700;
  text-transform:uppercase;color:#fff}
.sev-pill.sev-critical{background:var(--crit)}
.sev-pill.sev-warning{background:var(--warn)}
.sev-pill.sev-info{background:var(--info)}
.alert-site{font-weight:600}
.alert-rule{color:var(--muted);font-family:ui-monospace,monospace;font-size:12px}
.all-clear{display:flex;align-items:center;gap:14px;padding:14px;background:var(--ok-bg);
  border-radius:8px}
.all-clear-mark{font-size:28px;color:var(--ok);font-weight:700}
.lifecycle-line{display:flex;gap:18px;margin-top:10px;color:var(--muted);font-size:12px}
.muted{color:var(--muted)}
.bars{display:flex;flex-direction:column;gap:8px}
.bar-row{display:flex;align-items:center;gap:10px}
.bar-label{width:120px;font-size:13px}
.bar-track{flex:1;background:#f0f1f3;border-radius:6px;height:18px;overflow:hidden}
.bar-fill{display:block;height:100%;background:linear-gradient(90deg,#3b82f6,#2563eb)}
.bar-value{width:80px;text-align:right;font-family:ui-monospace,monospace;font-size:13px}
.rollup-foot{margin:12px 0 0}
.table-wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:7px 10px;border-bottom:1px solid var(--border)}
th{background:#fafbfc;cursor:pointer;user-select:none;white-space:nowrap;font-size:12px;
  text-transform:uppercase;letter-spacing:.02em;color:var(--muted)}
th:hover{color:var(--ink)}
td.num,th.num{text-align:right;font-family:ui-monospace,monospace}
td.site{font-weight:600}
td.join{color:var(--muted);font-size:12px}
tbody tr:nth-child(even){background:#fafbfc}
tbody tr:hover{background:var(--info-bg)}
#site-search{margin-left:auto;padding:6px 10px;border:1px solid var(--border);
  border-radius:7px;font-size:13px;width:220px}
.chart{display:flex;align-items:flex-end;gap:4px;height:200px;padding:10px 0;
  border-bottom:1px solid var(--border)}
.chart-col{flex:1;display:flex;flex-direction:column;align-items:center;
  justify-content:flex-end;height:100%}
.chart-bar{width:100%;background:linear-gradient(180deg,#3b82f6,#2563eb);
  border-radius:3px 3px 0 0;min-height:2px}
.chart-col:hover .chart-bar{background:#1d4ed8}
.chart-x{font-size:10px;color:var(--muted);margin-top:4px;white-space:nowrap}
.attr-pill{padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600}
.attr-us{background:var(--info-bg);color:var(--info)}
.attr-external{background:var(--crit-bg);color:var(--crit)}
.delta-good{color:var(--ok);font-weight:600}
.delta-bad{color:var(--crit);font-weight:600}
.delta-flat{color:var(--muted)}
table.periods th,table.periods td{padding:9px 12px}
@media(max-width:760px){.stat-grid{grid-template-columns:repeat(2,1fr)}}
"""

_JS = """
function showTab(i,btn){
  document.querySelectorAll('.tab').forEach(function(t,j){
    t.classList.toggle('active',i===j);});
  document.querySelectorAll('nav button').forEach(function(b){
    b.classList.remove('active');});
  btn.classList.add('active');
}
function filterSites(){
  var q=document.getElementById('site-search').value.toLowerCase();
  document.querySelectorAll('#sites-table tbody tr').forEach(function(r){
    r.style.display=r.textContent.toLowerCase().indexOf(q)>-1?'':'none';
  });
}
document.querySelectorAll('#sites-table th').forEach(function(th,idx){
  th.addEventListener('click',function(){
    var tb=th.closest('table').querySelector('tbody');
    var rows=[].slice.call(tb.rows).filter(function(r){
      return r.style.display!=='none';});
    var num=function(v){
      var n=parseFloat(v.replace(/[^0-9.\\-]/g,''));return isNaN(n)?null:n;};
    var asc=th.dataset.asc==='1';th.dataset.asc=asc?'0':'1';
    rows.sort(function(a,b){
      var x=a.cells[idx].textContent.trim(),y=b.cells[idx].textContent.trim();
      var nx=num(x),ny=num(y);
      var c=(nx!==null&&ny!==null)?nx-ny:x.localeCompare(y);
      return asc?c:-c;
    });
    rows.forEach(function(r){tb.appendChild(r);});
  });
});
"""


def render_html(snapshot: dict, timeseries_rows: list[dict]) -> str:
    """Build the full dashboard HTML string."""
    fresh_label, fresh_class = _freshness(snapshot.get("captured_at", ""))
    cov = snapshot.get("run", {}).get("coverage", {})
    dur = snapshot.get("run", {}).get("duration_s", 0)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Fleet Monitoring &mdash; {_esc(snapshot.get("date", "?"))}</title>
<style>{_CSS}</style></head><body>
<header>
  <span class="logo">Fleet Monitoring</span>
  <span class="meta">last run {_esc(snapshot.get("date", "?"))} &middot; {_esc(dur)}s
    &middot; coverage WPE {_esc(cov.get("wpe", "?"))}
    &middot; CF {_esc(cov.get("cf_config", "?"))}</span>
  <span class="pill {fresh_class}">{_esc(fresh_label)}</span>
</header>
<nav>
  <button class="active" onclick="showTab(0,this)">Overview</button>
  <button onclick="showTab(1,this)">Sites</button>
  <button onclick="showTab(2,this)">Trends</button>
  <button onclick="showTab(3,this)">Changelog</button>
</nav>
<main>
  <div class="tab active">{_overview_tab(snapshot)}</div>
  <div class="tab">{_sites_tab(snapshot)}</div>
  <div class="tab">{_trends_tab(timeseries_rows)}</div>
  <div class="tab">{_changelog_tab(snapshot)}</div>
</main>
<script>{_JS}</script>
</body></html>"""


def render() -> str:
    """Load the latest analyzed snapshot + timeseries, write dashboard.html. Returns its path."""
    snaps = sorted(SNAPSHOTS_DIR.glob("*.json"))
    if not snaps:
        raise SystemExit("No snapshots found. Run collect + analyze first.")
    snapshot = json.loads(snaps[-1].read_text(encoding="utf-8"))
    html = render_html(snapshot, read_all())
    DASHBOARD_FILE.write_text(html, encoding="utf-8")
    print(f"Dashboard written: {DASHBOARD_FILE}")
    return str(DASHBOARD_FILE)


def main():
    argparse.ArgumentParser(description="Fleet monitoring — render stage").parse_args()
    try:
        render()
    except Exception as e:
        print(f"RENDER FAILED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
