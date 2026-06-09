# Fleet Monitoring

A whole-fleet monitoring pipeline for ~200 WordPress sites on WP Engine behind Cloudflare.

**Pipeline:** collect (WPE + CF APIs) -> per-site rolling baselines -> a 9-rule alert
registry with a new/ongoing/resolved/muted lifecycle -> Cloudflare config-drift detection
-> timeseries rollup -> a tabbed HTML dashboard.

**Run it:**
```bash
python -m fleet_monitoring.run        # full daily pipeline -> dashboard.html
```

**What's interesting:** every alert value traces back to a real API response or a
user-supplied threshold (no extrapolation); alerts and panels share one denominator;
baselines are per-site and rolling so a noisy site doesn't drown a quiet one.

---

Fleet-wide monitoring — bandwidth trends, Cloudflare config-drift detection, and
bot-attack alerting across all WP installs and CF zones. Produces a local tabbed
`dashboard.html`.

**Spec:** `docs/superpowers/specs/2026-05-15-fleet-monitoring-dashboard-design.md`
**Plan:** `docs/superpowers/plans/2026-05-15-fleet-monitoring-dashboard.md`

## Running it

From the repo root (`d:\wp-fleet-toolkit`):

    python fleet_monitoring/run.py                # collect + analyze + render
    python fleet_monitoring/run.py --no-probes    # faster — skip bot probes
    python fleet_monitoring/run.py --render        # just rebuild dashboard.html

Then open `fleet_monitoring/dashboard.html` in a browser.

A full run takes ~10–20 minutes (the WP installs installs + 268 CF zones). Requires
`WPE_API_USER`, `WPE_API_PASSWORD`, and `CF_API_TOKEN` in `.env`.

## Pipeline

| Stage | Module | Output |
|-------|--------|--------|
| collect | `collect.py` | `data/snapshots/YYYY-MM-DD.json` + `data/roster.json` |
| analyze | `analyze.py` | alerts written into the snapshot + `data/alerts-latest.json` |
| render  | `render.py`  | `dashboard.html` |
| orchestrate | `run.py` | chains all three, appends `data/timeseries.jsonl`, writes `data/run-log.jsonl` |

## Files you hand-edit

- `config/alerts-mute.yml` — mute known/accepted alerts (permanent or with an expiry date)

## Data files

- `data/snapshots/*.json` — raw dated snapshots (committed — audit trail)
- `data/timeseries.jsonl` — compact per-site daily rollup, chart source (committed)
- `data/roster.json`, `data/alerts-latest.json`, `data/run-log.jsonl` — run state (gitignored)
- `dashboard.html` — generated (gitignored)

## Daily scheduled run (Windows Task Scheduler)

Create a daily task that fires at 06:00:

    schtasks /create /tn "FleetMonitoring" /tr "python d:\fleet-ops-portfolio\fleet_monitoring\run.py" /sc daily /st 06:00 /rl LIMITED

The run appends to `data/run-log.jsonl` — check that file to confirm the task fired.
On-demand runs use the same command. If a whole API source is unreachable the run
aborts cleanly and the previous `dashboard.html` is left in place with a staleness banner.
