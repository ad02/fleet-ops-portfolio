# Fleet Monitoring Dashboard — Design Spec

**Date:** 2026-05-15
**Status:** Design — awaiting review
**Project workspace:** `projects/fleet-monitoring/`
**Author:** Roland Dalaguit (brainstormed with Claude)

---

## 1. Problem

The bandwidth audit produced real monitoring infrastructure — dated JSON snapshots,
a markdown report, a Google Sheet sync, a self-heal pass — but it covers only the
**26 sites fixed under the audit**, tracked via a hand-maintained `fixed-sites.yml`.

There is no fleet-wide view. We cannot see, in one place:

- bandwidth trends across all sites over time
- when a Cloudflare config changes — **especially changes we did not make**
- which sites are under bot pressure or showing a bandwidth spike
- new high-bandwidth offenders before they become a billing problem

This spec designs a **fleet-wide monitoring dashboard** that is explicitly built to
**stay useful over months and years**, not rot into ignored wallpaper.

## 2. Locked decisions

| Decision | Choice | Rationale |
|---|---|---|
| **Scope** | Whole fleet — the WP installs, 268 CF zones | Catch *new* offenders, not just watch known ones |
| **Changelog** | External drift detection — snapshot each zone's CF config, diff vs last run | "If someone changes it" includes clients, colleagues, WPE — not just us |
| **Alerts** | Inside the dashboard ("Needs Attention" panel) | No Slack/email push wiring; alerts live where you look |
| **Audience** | Just Roland | Local generated HTML — no hosting, no auth, no client-safe redaction |
| **Cadence** | Scheduled daily + on-demand | Daily keeps it fresh; on-demand refreshes now |
| **Architecture** | Approach B — `collect → analyze → render` staged pipeline | Clean boundaries, testable, matches repo's skill pattern |
| **Layout** | Tabbed sections (Overview · Sites · Trends · Changelog) | Tidier per-screen than one long scroll |

## 3. Architecture

A three-stage pipeline under `projects/fleet-monitoring/`:

```
collect.py  →  snapshot JSON  →  analyze.py  →  + alerts  →  render.py  →  dashboard.html
```

Each stage runs standalone (`--collect`, `--analyze`, `--render`) or chained via
`run.py`. The daily scheduler runs all three in sequence. The pipeline reuses the
existing async Cloudflare client (`skills/cloudflare/client.py`) and the WP Engine
API auth pattern from `scripts/monitor_fixed_sites.py`.

**Proposed file layout:**

```
projects/fleet-monitoring/
  README.md
  run.py                 # orchestrator: --collect --analyze --render (any subset)
  collect.py             # fleet roster discovery + WPE/CF/analytics pull
  analyze.py             # baselines, alert rule registry, alert lifecycle
  render.py              # snapshot + alerts → dashboard.html
  rules/                 # one module per alert rule (registry)
  config/
    alerts-mute.yml      # hand-edited mute list (same pattern as fixed-sites.yml)
  data/
    snapshots/           # dated raw JSON snapshots (audit trail, kept indefinitely)
    timeseries.jsonl     # compact append-only per-site daily rollup (chart source)
    roster.json          # last fleet roster (for churn diff)
    alerts-latest.json   # last run's alerts (for lifecycle diff)
    run-log.jsonl        # one line per run: timestamp, duration, coverage
  dashboard.html         # the generated dashboard (the thing you open)
```

> Open detail for review: whether the pipeline is also registered for `fleet run`
> (skills auto-discover only from top-level `.py` in `skills/<name>/`). Default
> assumption: invoked via `python projects/fleet-monitoring/run.py`; a thin skill
> wrapper can be added if `fleet run fleet-monitor` is wanted.

### Relationship to existing scripts

| Script | Fate |
|---|---|
| `scripts/monitor_fixed_sites.py` | **Superseded** — its 26-site snapshot becomes a subset of the fleet collect. Kept until the new pipeline is proven, then retired. |
| `scripts/self_heal_fixed_sites.py` | **Untouched** — it *remediates* drift for the 26 managed sites. The new system *detects and shows* drift fleet-wide; it does not auto-fix (per the "alerts inside the dashboard" decision). |
| `scripts/sync_fixed_sites_to_sheet.py` | **Untouched** — orthogonal Google Sheet sync, kept. |
| `data/reports/cf-rule-changes-*.jsonl` | **Consumed** — cross-referenced by the drift detector to tag changes "us" vs "external". |

## 4. Data model

### 4.1 Fleet roster discovery

No hand-maintained 500-row list. Each run rediscovers the roster:

- **WPE installs** — enumerate via WPE API across all multiple accounts → `{install, account, primary_domain}`
- **CF zones** — enumerate via CF API → ~268 zones
- **Join** on apex domain, recording a `join_state` per site:
  - `wpe+cf` — full visibility (origin metrics + edge config)
  - `wpe-only` — CF is GES or client-managed, not in our token (e.g. client-a)
  - `cf-only` — CF zone with no matching WPE install (GCP-hosted sites, parked)

The roster is stored in `roster.json` each run for churn diffing (§7).

### 4.2 `fixed-sites.yml` as an overlay

`data/reports/fleet-bandwidth-audit-2026-04-30/monitoring/fixed-sites.yml` keeps its
**exact current format and role**. It is no longer the roster — it is an *overlay*
that annotates the managed/fixed subset with `fix_date`, pre-fix baselines,
`expected_config`, and `skip_country_challenge`. The collect stage reads it and
attaches an `overlay` block to matching sites. The fleet roster is the universe;
the overlay marks the known-managed subset.

### 4.3 Snapshot schema

One dated JSON per run (`data/snapshots/YYYY-MM-DD.json`), extending the existing
snapshot pattern:

```
{
  "schema_version": 1,
  "date": "2026-05-16",
  "captured_at": "...ISO8601...",
  "run": { "duration_s": 840, "coverage": { "wpe": "243/248", "cf": "266/268" } },
  "roster_summary": { "wpe_installs": 248, "cf_zones": 268, "joined": 231 },
  "sites": [
    {
      "key": "<apex or install>",
      "apex": "...",
      "join_state": "wpe+cf | wpe-only | cf-only",
      "wpe": {
        "install", "account",
        "bandwidth_gb_30d", "origin_gb", "cdn_gb",
        "billable_visits", "total_visits", "mb_per_visit", "storage_gb"
      } | null,
      "cf": {
        "zone_id",
        "analytics": { "requests_30d", "cache_hit_rate", "threats", "bandwidth_gb" },
        "config":    { "ssl", "min_tls", "ai_bots_protection", "crawler_protection",
                       "bot_fight_mode", "dns_proxy_apex", "dns_proxy_www",
                       "waf_rules": [...digest...], "cache_rules": [...digest...] }
      } | null,
      "probe": { ...per-UA status... } | null,   // sampled — see §5
      "overlay": { ...from fixed-sites.yml... } | null
    }
  ]
}
```

### 4.4 Config digest

`cf.config` is a **normalized digest**, not raw API output. WAF and cache rules are
reduced to `{description, expression, action, enabled}` with volatile IDs and
timestamps stripped. This makes two snapshots diff cleanly for drift detection — a
rule's position or ID changing is not drift; its expression or action changing is.

### 4.5 Timeseries rollup

`data/timeseries.jsonl` — compact, append-only, **one line per site per day**:
`{date, key, bandwidth_gb, billable_visits, mb_per_visit, cache_hit_rate, threats, alert_count}`.
365 days × the WP installs ≈ 90k lines — trivial to read. Charts read this, never the
365 raw snapshot files. This is the core mechanism that keeps history fast forever.

### 4.6 Alert state files

- `alerts-latest.json` — last run's alerts, for lifecycle diffing (new/ongoing/resolved).
- `config/alerts-mute.yml` — hand-edited mute list, same pattern as `fixed-sites.yml`:
  `{fingerprint, reason, muted_by, expires}`. Permanent mutes (intentional config)
  and temporary mutes (recovering site, with `expires`) both live here.

## 5. Collect stage

| Source | Per run | Data |
|---|---|---|
| WPE installs | ~248 calls + enumeration | bandwidth/origin/cdn split, billable + total visits, storage |
| CF config | ~3 calls × 268 zones | zone settings, WAF ruleset, cache ruleset |
| CF analytics | 1 GraphQL × 268 zones | requests, cache hit rate, threats, edge bandwidth |
| Bot probes | **sampled** | see below |

**Probe sampling** — probing 268 sites × 7 UAs every run (1,876 requests) is too
slow and noisy. Strategy:

- Probe the **overlay set** (managed/fixed sites) every run.
- Probe a **rotating daily sample** of ~20 unmanaged sites — every site gets probed
  roughly fortnightly.
- **Probe-on-alert** — any site that trips a bandwidth or threat alert this run gets
  probed immediately, regardless of rotation.

Concurrency plus the existing shared rate limiter keep the run under CF API limits.
Expected full-run duration: **10–20 minutes**.

## 6. Analyze stage

### 6.1 Baselines first

Every metric is scored against a **trailing 14-snapshot median** (median, not mean —
robust to the spikes being hunted). Below 7 snapshots, a site shows
*"baseline building (N/7)"* and only hard-threshold rules apply. Baselines are
stored so the definition of "normal" is itself visible over time.

### 6.2 Alert rule registry

Each rule is a pure function `(site, history) → Alert | None`, one module under
`rules/`. Adding a new thing to watch is a new module, never surgery.

| Rule | Fires when | Severity |
|---|---|---|
| `bandwidth_spike` | bandwidth > baseline×1.4 **and** > 20 GB absolute floor | scales with magnitude + account headroom |
| `mb_per_visit_high` | MB/visit > 30 (bot-impacted line from the audit playbook) | warning → critical |
| `bot_ratio` | billable/total visits collapses while bandwidth high, or CF threats spike | warning |
| `config_drift` | CF config digest changed vs last snapshot | sub-typed (see below) |
| `probe_failure` | allowlisted UA ≠ 200, or known-bad bot ≠ 403 | warning |
| `new_offender` | unmanaged site showing the bot signature | info — "audit candidate" |
| `fix_regression` | a managed site drifting back toward its pre-fix baseline | **critical** |
| `collection_gap` | a site/account/source we expected data from returned nothing | warning (self-monitoring) |
| `site_down` / `insecure_tls` | hard thresholds — fire regardless of baseline | critical |

**`config_drift` sub-types** carry their own severity:

- SSL downgrade, DNS proxy lost → **critical**
- bot toggle disabled, min_TLS downgrade, WAF rule removed → **warning**
- rule description tweak, rule added → **info**

Each drift records **old → new** and is cross-referenced against
`cf-rule-changes-*.jsonl` → tagged **"us"** or **"external/unknown"**.

### 6.3 Alert lifecycle

Every alert has a stable fingerprint: `site : rule : detail-hash`. Comparing this
run's alerts to `alerts-latest.json` assigns each a state:

- **NEW** — appeared this run. The thing you actually need to look at.
- **ONGOING** — still true, unchanged. Collapsed by default.
- **RESOLVED** — was alerting, now clear. Shown briefly as a win (confirms fixes worked).
- **MUTED** — matched an entry in `alerts-mute.yml`. Moved to a collapsed section.

Without the lifecycle and mute list, every alert re-fires daily and the dashboard
goes all-red within weeks. With them, the steady state is *"0 new, all clear."*

## 7. Longevity architecture

The explicit answer to "make sure this is useful over time." Each row is a known
way monitoring dashboards rot, and the defense built in against it.

| Rot risk | Defense |
|---|---|
| History gets slow / unusable | `timeseries.jsonl` rollup (§4.5) — charts never scan raw snapshots |
| Schema changes break old data | `schema_version` on every snapshot; analyze/render tolerate or skip old versions |
| Stale data you don't notice | Header always shows last-run time, duration, coverage; run >36h old → banner. The pipeline monitors itself. |
| Fleet churn — ghosts & missed newcomers | Roster diffed each run: added sites flagged "baseline building"; removed sites archived (history kept) and cross-referenced to the Monday.com cache → "cancelled per Monday" vs "vanished — investigate" |
| Alert fatigue | Lifecycle + `alerts-mute.yml` (§6.3) |
| Static thresholds wrong as fleet grows | Per-site rolling baselines self-adjust; absolute floors stop tiny sites crying wolf |
| It's not where you look | Daily scheduler keeps `dashboard.html` fresh; the run prints a one-line headline to the terminal so the signal lands even unopened |
| Can't extend without a rewrite | Rule registry + pluggable collectors — new metric source or alert is a new module |

**Retention:** raw snapshots kept indefinitely (small); optional yearly zip-archive
of snapshots older than 365 days. `timeseries.jsonl` stays hot forever. Nothing
auto-deletes — this is an audit trail.

## 8. Render stage — dashboard

`render.py` produces a single `dashboard.html` — no framework, no build step,
minimal vanilla JS for tab switching. Opens directly in a browser.

**Tabs:**

1. **Overview** — header (last run, duration, coverage, freshness banner) ·
   **Needs Attention** panel (NEW criticals + warnings, sorted by severity; empty
   state = "All clear — N sites, last run X, nothing new") · **Fleet Rollup**
   (total fleet bandwidth, per-WPE-account bandwidth bars — ties to the WPE
   consolidation project, alert counts by state).
2. **Sites** — full sortable/filterable table: site, account, bandwidth + Δ vs
   baseline, MB/visit, visits, cache %, threats, config status, probe status,
   alert badges. Filter by account / alert / managed.
3. **Trends** — fleet bandwidth over time, per-account bandwidth over time, top
   movers — all from `timeseries.jsonl`.
4. **Changelog** — config drift feed, last 14 days: date, site, what changed
   (old → new), us / external tag.

## 9. Scheduling & error handling

**Scheduling.** Windows Task Scheduler runs `run.py --collect --analyze --render`
daily, early morning. On-demand is the same entry point run by hand. Each run
appends to `run-log.jsonl` so a missed run is visible. The OS scheduler — not
`/schedule` (remote agent) — is the right tool for a local pipeline writing a
local file.

**Error handling — degrade, never die.**

- **Per-site isolation** — one install's WPE 500 or one zone's timeout is caught,
  recorded as a `collection_gap`, and the run continues.
- **Transient retries** — API calls retry with backoff; only persistent failures
  become gaps.
- **Partial runs still render** — the dashboard always generates, coverage
  indicator showing exactly what's missing; gaps become `collection_gap` alerts.
- **Stage-level abort** — if a whole source is unreachable (CF API fully down),
  the run aborts cleanly *before* overwriting anything. The previous
  `dashboard.html` stays and its staleness banner kicks in. No half-empty
  dashboard silently replaces a good one.

## 10. Testing

Tailored strategy (per the adaptive-QA preference), tests in `tests/fleet_monitoring/`:

- **Pure-function unit tests** — every alert rule is `(site, history) → Alert | None`,
  table-driven tested. Same for baseline math (median, 7-snapshot gate), config-digest
  normalization, drift diffing, alert fingerprinting + lifecycle, mute matching.
- **Fixture-based integration** — committed "before"/"after" snapshot pairs drive
  `analyze` end-to-end; assert the right alerts fire with the right states.
- **Render smoke test** — `render` produces valid HTML from a fixture snapshot
  without error.
- **No live API calls in tests** — WPE/CF responses are mocked/fixtured. Tests run
  offline, fast, deterministic.

## 11. Out of scope

- Slack / email push alerting (alerts live in the dashboard only)
- Auto-remediation fleet-wide (`self_heal_fixed_sites.py` continues to handle the
  managed subset)
- Hosting / multi-user access / client-facing views
- SQLite or other DB storage (JSON snapshots + `timeseries.jsonl` rollup; revisit
  only if snapshot volume ever becomes a real problem)
- Replacing the Google Sheet sync

## 12. Open questions for review

1. **`fleet run` registration** — register a `fleet-monitor` skill wrapper, or leave
   it as a direct `python run.py` invocation?
2. **Probe sample size** — is ~20 unmanaged sites/day (fortnightly full coverage)
   the right rotation, or wider/narrower?
3. **Baseline window** — 14-snapshot trailing median, 7-snapshot minimum. Reasonable,
   or tune given the daily cadence?
4. **Daily run time** — what hour should the Windows scheduled task fire?
