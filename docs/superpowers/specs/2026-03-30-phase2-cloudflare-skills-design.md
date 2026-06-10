# Phase 2: Cloudflare Skills — Design Spec

> **Date:** 2026-03-30
> **Status:** Approved
> **Depends on:** Phase 1 (Foundation) — complete
> **Purpose:** Build 10 skills for Cloudflare zone management, O2O verification, security, analytics, and cross-referencing with Monday.com and WP Engine.

---

## 1. Overview

Build the Cloudflare skill domain: a shared async API client + 8 CF skills + 1 Monday status skill + 1 WPE-CF cross-reference skill. These are the foundation for the DevOps agent (Priority 1) to manage 200+ WordPress sites behind Cloudflare O2O.

**Approach:** Port + Upgrade — take proven patterns from `builds-reference/cloudflare-project/` (production code managing 40+ sites), convert to async httpx, add retry/pagination abstractions, restructure as wp-fleet-toolkit skills.

---

## 2. Shared Client (skills/cloudflare/client.py)

Single async client used by all CF skills. **Must be a singleton** — multiple skills in one agent run share the same client instance, which shares the rate limiter and zone cache.

### Auth
- Bearer token from `CF_API_TOKEN` env var
- Single token with permissions across all zones
- Token validated on first API call (not on init — fail fast with clear error)

### Core Methods

```
CloudflareClient
├── __init__(api_token: str)
├── REST methods:
│   ├── get(path, params) -> dict
│   ├── post(path, json) -> dict
│   ├── patch(path, json) -> dict
│   ├── delete(path) -> dict
│   └── get_paginated(path, params) -> list  # auto-pagination
├── GraphQL:
│   └── graphql(query, variables) -> dict
├── Zone helpers:
│   ├── get_zone_id(domain) -> str  # cached
│   ├── get_all_zones() -> list[dict]  # paginated, populates cache
│   ├── get_zone_settings(zone_id) -> dict  # bulk GET /settings
│   └── get_ruleset(zone_id, phase) -> dict | None
├── Batched operations:
│   └── graphql_batch_zones(zone_ids, query_template, batch_size=10) -> dict
└── Factory:
    └── get_client() -> CloudflareClient  # singleton, lazy-init from env
```

### Rate Limiting — Global Shared Limiter
- **Critical:** Rate limits are per-account, NOT per-skill. If the DevOps agent runs bot_analysis + audit_config concurrently, they share the same 1,200 REST/5min and 300 GraphQL/5min budget.
- Implementation: asyncio.Semaphore + token bucket pattern inside the client
- REST: asyncio.Semaphore(4) — max 4 concurrent requests, 250ms delay between
- GraphQL: asyncio.Semaphore(1) — max 1 concurrent, 1s delay between
- 429 handling: read `Retry-After` header, sleep, retry (all other requests also pause)
- Implemented via tenacity for retries + internal pacing for throughput

### Zone ID Cache — Bulk Pre-population
- In-memory dict: `{domain: zone_id}`
- **First bulk operation** (audit_config --target all, zone_inventory) triggers `get_all_zones()` which populates the entire cache in 5 paginated calls (~250 zones / 50 per page)
- Single-site operations (o2o_verify --target drjones.com) do a single `GET /zones?name=drjones.com` and cache the result
- No persistence between sessions (zones rarely change)
- No cache invalidation needed — session-scoped

### Error Handling
- All methods return structured dicts or raise specific exceptions
- 401/403 → `ConfigError("CF API token invalid or missing permissions")`
- 404 → return None (zone/record not found)
- 429 → automatic retry with Retry-After, pause all concurrent requests
- 5xx → retry 3 times with exponential backoff via tenacity
- Network errors (timeout, connection refused) → `ToolkitError` subclass with clear message
- **NOT** reusing `LLMError` — adding `APIError(ToolkitError)` to core/errors.py for external API failures (distinct from Claude API failures)

### Partial Failure on Bulk Operations
- When auditing 248 zones and 3 fail (timeout, 5xx), the skill MUST:
  - Continue processing remaining zones (don't abort)
  - Collect errors per-zone in the result
  - Report partial results + error list in SkillResult
  - Set SkillStatus.WARNING (not FAILURE) if most succeeded
  - Set SkillStatus.FAILURE only if >50% failed

### Progress Reporting for Bulk Operations
- Skills that process many zones (audit_config, zone_inventory) log progress:
  - `log.info(f"Audited {i}/{total} zones...")` every 25 zones
- The CLI can read these logs for status (future: Rich progress bar integration)

### Ported Patterns from builds-reference/
- GraphQL query structure from `cloudflare_stats_sheet.py`
- Zone pagination from `cf_wpe_crossref.py` (per_page=50, page loop)
- WAF rule creation from `apply_challenge_rules.py`
- Bot analysis queries from `lite_sites_bot_report.py` (24hr window stitching)
- O2O settings automation from `setup_oralfacialsurg.py`
- Batch threading pattern from `cf_analytics_batch.py` (converted to asyncio.gather)

---

## 3. Skills

### 3.1 cloudflare.zone_inventory

**Purpose:** List all zones in the account, cross-ref with `data/sites.json`, find gaps.

**Inputs:** None required. Optional: `account` (filter by WPE account)

**What it does:**
1. `GET /zones` — paginated, get all zones
2. Cross-ref with `data/sites.json` — find sites in inventory but not in CF, and vice versa
3. Optionally call `monday.site_status` to annotate with active/cancelling status

**Output (SkillResult.data):**
```json
{
  "total_zones": 248,
  "in_inventory": 245,
  "not_in_inventory": 3,
  "missing_from_cf": 2,
  "zones": [{"domain": "...", "zone_id": "...", "status": "active", "in_inventory": true}]
}
```

### 3.2 cloudflare.audit_config

**Purpose:** Bulk audit zone settings against O2O standards from `data/standards/cf-config.yml`.

**Inputs:** `target` (domain, account name, or "all")

**Target resolution logic** (reused by multiple skills):
- If `target` looks like a domain (contains `.`): resolve to single zone via `client.get_zone_id(domain)`
- If `target` matches an account name (e.g., "account-3"): look up domains from `data/sites.json` where `wpe_account == target`, resolve each to zone IDs
- If `target` == "all": get all active sites from `data/sites.json`, resolve all to zone IDs
- Optionally filter by Monday.com status (skip cancelled sites)
- **This logic lives in a shared helper** (`skills/cloudflare/_resolve.py`) so all skills use the same resolution

**What it does:**
1. Resolve target to list of zone IDs (via shared resolver)
2. For each zone: `GET /zones/{id}/settings` (one call, all settings)
3. Compare each setting against `cf-config.yml` standards (load with `o2o_base` as the baseline)
4. Classify drift: compliant, non-compliant, unknown
5. On per-zone API failure: log error, continue to next zone, include in error list

**Output:**
```json
{
  "total_audited": 42,
  "compliant": 38,
  "non_compliant": 4,
  "drift": [
    {"domain": "drjones.com", "setting": "rocket_loader", "expected": "off", "actual": "on", "severity": "high"},
    {"domain": "smithderm.com", "setting": "ssl", "expected": "strict", "actual": "flexible", "severity": "critical"}
  ]
}
```

### 3.3 cloudflare.o2o_verify

**Purpose:** Full O2O verification for a single site — checks all 10 requirements.

**Inputs:** `target` (domain)

**What it does (10 checks):**
1. SSL = strict
2. Always HTTPS = on
3. HSTS enabled, max_age = 31536000
4. APO disabled
5. Rocket Loader = off
6. Early Hints = on
7. Smart Tiered Cache = on
8. Cache rule exists with correct expression (WP + Divi exclusions)
9. www DNS = CNAME to wp.wpenginepowered.com, proxied
10. Security rule exists (non-US challenge) — only for O2O Full sites

**O2O Level determination:** How does the skill know if a site should be Lite or Full?
- Check if a custom WAF challenge rule already exists on the zone
- If yes → treat as Full, verify rule expression matches standard
- If no → treat as Lite, skip check 10
- Future: add `o2o_level` field to `data/sites.json` per site for explicit mapping
- The skill reports the detected level, not a mandated one

**Output:**
```json
{
  "domain": "drjones.com",
  "o2o_level": "full",
  "checks_passed": 9,
  "checks_total": 10,
  "checks": [
    {"name": "ssl_strict", "passed": true, "actual": "strict"},
    {"name": "apo_disabled", "passed": false, "actual": {"enabled": true}, "fix": "Disable APO"}
  ]
}
```

### 3.4 cloudflare.check_waf

**Purpose:** Audit custom WAF rules. Check if non-US challenge rule exists, verify expression, list all custom rules.

**Inputs:** `target` (domain). Optional: `action` ("audit" | "list")

**What it does:**
1. `GET /rulesets/phases/http_request_firewall_custom/entrypoint`
2. Parse rules, check for standard non-US challenge rule
3. Verify expression matches expected pattern from `cf-config.yml`
4. Report any extra/unknown rules

**Output:**
```json
{
  "domain": "drjones.com",
  "challenge_rule_exists": true,
  "expression_matches": true,
  "total_custom_rules": 1,
  "rules": [{"description": "Challenge Non-US Traffic", "action": "managed_challenge", "enabled": true}]
}
```

### 3.5 cloudflare.purge_cache

**Purpose:** Purge cache for a zone (everything or by URLs).

**Inputs:** `target` (domain). Optional: `urls` (list of specific URLs, max 30)

**What it does:**
1. Resolve domain to zone ID
2. If urls provided: `POST /purge_cache {"files": [urls]}`
3. If no urls: `POST /purge_cache {"purge_everything": true}`

**Output:**
```json
{
  "domain": "drjones.com",
  "purge_type": "everything",
  "success": true
}
```

### 3.6 cloudflare.bot_analysis

**Purpose:** Analyze bot/threat traffic for a zone using GraphQL security events.

**Inputs:** `target` (domain). Optional: `days` (default 7)

**What it does:**
1. Query `firewallEventsAdaptiveGroups` — aggregated by action + country
   - **24hr window limitation:** CF GraphQL limits `firewallEventsAdaptive` to 24hr per query
   - For 7 days: issue 7 separate queries (one per day), aggregate results client-side
   - Each query: `filter: {datetime_geq: "2026-03-29T00:00:00Z", datetime_leq: "2026-03-30T00:00:00Z"}`
   - Stitch by summing counts per action/country across all days
2. Query `httpRequests1dGroups` — total traffic for same period (no 24hr limit, single query)
3. Calculate: threat %, top countries, top actions, cache hit rate
4. For zero-threat results: return SkillStatus.SUCCESS with `threat_percentage: 0` (not an error)

**Output:**
```json
{
  "domain": "drjones.com",
  "period_days": 7,
  "total_requests": 45000,
  "total_threats": 12000,
  "threat_percentage": 26.7,
  "top_countries": [{"country": "CN", "count": 5000}, {"country": "RU", "count": 3000}],
  "actions": {"managed_challenge": 10000, "block": 2000},
  "cache_hit_rate": 78.5
}
```

### 3.7 cloudflare.dns_check

**Purpose:** Verify DNS records for a domain — CNAME target, proxy status, record types.

**Inputs:** `target` (domain)

**What it does:**
1. `GET /dns_records` for the zone
2. Check www record: type, content, proxied status
3. Check @ record: type, content
4. Flag issues: wrong CNAME target, unproxied www, missing records

**Output:**
```json
{
  "domain": "drjones.com",
  "zone_id": "abc123",
  "records": [
    {"name": "www.drjones.com", "type": "CNAME", "content": "wp.wpenginepowered.com", "proxied": true, "ok": true},
    {"name": "drjones.com", "type": "A", "content": "1.2.3.4", "proxied": false, "ok": true}
  ],
  "issues": []
}
```

### 3.8 cloudflare.security_headers

**Purpose:** Check and report on security headers — HSTS via settings API, others via transform rules.

**Inputs:** `target` (domain)

**What it does:**
1. `GET /settings/security_header` — HSTS config
2. `GET /rulesets/phases/http_response_headers_transform/entrypoint` — custom headers
3. Report which headers are set, which are missing

**Output:**
```json
{
  "domain": "drjones.com",
  "hsts": {"enabled": true, "max_age": 31536000, "nosniff": true},
  "transform_headers": {
    "X-Frame-Options": "SAMEORIGIN",
    "X-Content-Type-Options": "nosniff"
  },
  "missing": ["Content-Security-Policy", "Permissions-Policy"]
}
```

### 3.9 monday.site_status

**Purpose:** Get site status from Monday.com boards — active, notice to cancel, cancelled.

**Inputs:** `target` (domain or "all")

**IMPORTANT — MCP vs Direct API:**
The Monday.com MCP server is available in Claude Code sessions, but skills are Python async functions — they can't call MCP tools directly. Two options:

1. **Direct Monday.com GraphQL API** (`skills/monday/client.py`) — call `https://api.monday.com/v2` with `MONDAY_API_TOKEN` env var. This works in both CLI and Claude Code modes.
2. **MCP-only** — only works in interactive Claude Code sessions.

**Decision: Use Direct API (option 1).** Consistent with how CF client works. Monday has a simple GraphQL API. Add `MONDAY_API_TOKEN` to `.env.example`.

**What it does:**
1. Query Monday.com GraphQL API for boards containing site/domain info
2. Search items by domain name
3. Read status column value
4. Return structured status

**Monday.com GraphQL query pattern:**
```graphql
query {
  boards(ids: [BOARD_ID]) {
    items_page(limit: 500) {
      items {
        name
        column_values {
          id
          text
          value
        }
      }
    }
  }
}
```

**Configuration:** Board ID and status column ID stored in `data/standards/monday-config.yml`:
```yaml
site_board_id: 123456789
status_column_id: "status"
domain_column_id: "text0"
client_name_column_id: "text1"
status_mapping:
  "Working on it": "active"
  "Done": "active"
  "Notice to Cancel": "cancelling"
  "Cancelled": "cancelled"
  "Stuck": "issue"
```

**Output:**
```json
{
  "domain": "drjones.com",
  "status": "active",
  "client_name": "Dr. Jones",
  "board_id": 123456789
}
```

**Fallback:** If Monday API is unavailable or token not set, return `{"status": "unknown"}` — never block operations because Monday is down. Log a warning.

### 3.10 cloudflare.wpe_crossref

**Purpose:** Cross-reference WP Engine installs against Cloudflare zones. Find sites on WPE but not on CF, and vice versa.

**Inputs:** Optional: `account` (WPE account name, or "all")

**What it does:**
1. Get all WPE sites from `data/sites.json` (NOT the WPE API — that's Phase 3. Uses the local inventory which is the source of truth for "what should be on WPE")
2. Get all CF zones via `cloudflare.zone_inventory` (or shared client.get_all_zones())
3. Cross-reference by domain
4. Categorize: on both, WPE only (not on CF), CF only (not on WPE)

**Note:** This skill uses sites.json as the WPE source, not the live WPE API. When Phase 3 (WP Engine skills) is built, this can be upgraded to cross-ref against live WPE install data.

**Output:**
```json
{
  "total_wpe": 248,
  "total_cf": 245,
  "on_both": 243,
  "wpe_only": 5,
  "cf_only": 2,
  "wpe_only_sites": [{"domain": "newsite.com", "wpe_account": "account-3"}],
  "cf_only_sites": [{"domain": "oldsite.com", "zone_id": "xyz"}]
}
```

---

## 4. O2O Standards Config

Centralized at `data/standards/cf-config.yml`:

```yaml
# Shared settings checked for ALL O2O sites (Lite and Full)
o2o_base: &o2o_base
  ssl: strict
  always_use_https: "on"
  security_header:
    enabled: true
    max_age: 31536000
  rocket_loader: "off"
  early_hints: "on"
  automatic_platform_optimization:
    enabled: false
  minify:
    css: "off"
    html: "off"
    js: "off"
  smart_tiered_cache: "on"
  cache_rule_required: true

# O2O Lite = base settings only (no WAF challenge rule)
o2o_lite:
  <<: *o2o_base
  waf_challenge_rule_required: false

# O2O Full = base settings + WAF challenge rule
o2o_full:
  <<: *o2o_base
  waf_challenge_rule_required: true
  challenge_expression: '(ip.src.country ne "US" and not cf.client.bot)'
  challenge_action: managed_challenge

dns_requirements:
  www_record:
    type: CNAME
    content: wp.wpenginepowered.com
    proxied: true

divi_cache_exclusions:
  - 'http.request.uri.query contains "et_fb"'
  - 'http.request.uri.query contains "et_bfb"'
  - 'http.request.uri.query contains "et_pb_preview"'

wp_cache_exclusions:
  - 'starts_with(http.request.uri.path, "/wp-")'
  - 'http.cookie contains "wordpress_logged_in"'
```

All CF skills read this config. When standards change, update one file.

---

## 5. QA Strategy

### What Can Break (API Client Skills)

| Risk | Test Approach |
|------|--------------|
| **Auth failure** (401/403) | Mock responses, verify SkillResult.FAILURE with clear message |
| **Rate limiting** (429) | Mock 429 + Retry-After, verify backoff + retry |
| **Zone not found** | Mock empty zone list, verify helpful error |
| **Pagination** | Mock 0, 1, 50 (exact page), 251 (multi-page) zones |
| **GraphQL errors** | Mock partial data, null zones, error responses |
| **O2O misconfiguration** | Mock each of 10 settings wrong individually |
| **Network failures** | Mock timeout, connection refused |
| **Zone ID cache** | Test cache hit, cache miss, multi-domain resolution |
| **Monday MCP down** | Mock timeout, verify graceful fallback to "unknown" |
| **WPE-CF mismatch** | Test all 3 states: on both, WPE only, CF only |
| **Malformed settings** | Mock unexpected values, missing keys in settings response |
| **Empty security events** | Mock zero threats, verify bot_analysis handles gracefully |

### Test Breakdown by Skill

| Skill | Tests | What specifically |
|-------|-------|-------------------|
| `client.py` | ~18 | Auth valid/invalid/missing, pagination (0/1/50/251 zones), rate limit 429 with Retry-After, GraphQL errors (partial data, null), zone cache (hit/miss/bulk populate), network timeout, connection refused, singleton behavior, concurrent request pacing |
| `_resolve.py` | ~5 | Domain resolution, account resolution (account-3→domains), "all" resolution, unknown account, empty sites.json |
| `zone_inventory` | ~5 | Paginated zones, cross-ref gaps both directions, account filter, monday status annotation |
| `audit_config` | ~10 | All compliant, each setting drifted individually, bulk with partial failure (3/42 zones timeout → WARNING), severity classification, unknown setting values, missing settings key in response |
| `o2o_verify` | ~14 | Each of 10 checks passing + failing individually, O2O lite vs full detection, zone with no rules (=lite), zone with wrong challenge expression |
| `check_waf` | ~6 | Rule exists/missing/wrong expression, multiple rules, disabled rule, empty ruleset |
| `purge_cache` | ~5 | Full purge, URL purge (30 URLs), URL purge exceeds 30 (error), zone not found, API error |
| `bot_analysis` | ~8 | Normal traffic, high bot %, zero threats, 7-day stitching (7 queries aggregated), single day, GraphQL error on day 3 of 7 (partial result), empty firewallEvents |
| `dns_check` | ~7 | Correct O2O DNS, wrong CNAME target, unproxied www, missing www record, A record instead of CNAME, multiple CNAME records, zone with only @ record |
| `security_headers` | ~6 | HSTS on/off, transform rules exist/missing, partial headers, nosniff via HSTS vs transform, empty transform ruleset |
| `monday.client` | ~4 | Auth, query success, API error, token not set (graceful skip) |
| `monday.site_status` | ~5 | Active/cancelling/cancelled mapping, domain not found in board, API timeout → "unknown", bulk "all" query, empty board |
| `wpe_crossref` | ~5 | All matched, WPE-only sites, CF-only sites, empty sites.json, empty CF zones |

**Total: ~98 tests**

### Tests That Catch Real-World Bugs
These tests are specifically designed from patterns seen in `builds-reference/cloudflare-project/CLAUDE.md` learnings:

| Bug pattern | Test |
|-------------|------|
| APO enabled conflicts with O2O cache rules | `test_o2o_verify_apo_enabled` — must detect and flag |
| NitroPack incompatible with O2O | Future: add to audit_config when NitroPack detection is built |
| Cache rules process bottom-to-top | `test_audit_config_cache_rule_order` — verify rule position matters |
| HSTS appears set but comes from origin not CF | `test_security_headers_origin_vs_cf` — distinguish CF-set vs origin-set |
| GraphQL 24hr window exceeded silently | `test_bot_analysis_stitching` — verify 7 separate queries issued for 7 days |
| Bulk audit aborts on first error | `test_audit_config_partial_failure` — must continue + report |

### Live Integration Tests (optional, run manually)
- `fleet run cloudflare.zone_inventory` — verify against real account
- `fleet run cloudflare.o2o_verify --target <known-good-site>` — verify passes
- `fleet run cloudflare.bot_analysis --target <site-with-traffic>` — verify data pulls

---

## 6. File Structure

```
skills/
├── cloudflare/
│   ├── __init__.py
│   ├── SKILL.md
│   ├── client.py           # Shared async CF API client (singleton, rate-limited)
│   ├── _resolve.py         # Shared target resolution (domain/account/all → zone IDs)
│   ├── zone_inventory.py   # List all zones, cross-ref sites.json
│   ├── audit_config.py     # Bulk settings audit against standards
│   ├── o2o_verify.py       # Full O2O verification (10 checks)
│   ├── check_waf.py        # WAF custom rules audit
│   ├── purge_cache.py      # Cache purge (full or by URL)
│   ├── bot_analysis.py     # Bot/threat traffic analysis (GraphQL)
│   ├── dns_check.py        # DNS record verification
│   ├── security_headers.py # HSTS + transform rules check
│   └── wpe_crossref.py     # WPE-CF cross-reference (uses sites.json, not WPE API)
├── monday/
│   ├── __init__.py
│   ├── SKILL.md
│   ├── client.py           # Monday.com GraphQL API client (direct, not MCP)
│   └── site_status.py      # Get site status from Monday.com
data/
└── standards/
    ├── cf-config.yml        # O2O standards config (YAML anchors for inheritance)
    └── monday-config.yml    # Monday board/column IDs, status mappings
tests/
├── test_skills/
│   ├── test_cf_client.py    # ~18 tests (auth, pagination, rate limit, cache, errors, singleton)
│   ├── test_cf_resolve.py   # ~5 tests (domain/account/all resolution)
│   ├── test_cf_zone_inventory.py
│   ├── test_cf_audit_config.py
│   ├── test_cf_o2o_verify.py
│   ├── test_cf_check_waf.py
│   ├── test_cf_purge_cache.py
│   ├── test_cf_bot_analysis.py
│   ├── test_cf_dns_check.py
│   ├── test_cf_security_headers.py
│   ├── test_cf_wpe_crossref.py
│   ├── test_monday_client.py
│   └── test_monday_site_status.py
└── fixtures/
    ├── cf_zone_response.json          # Real CF API response structure
    ├── cf_zone_list_page1.json        # First page of paginated zones
    ├── cf_zone_list_page2.json        # Second page (tests pagination)
    ├── cf_settings_compliant.json     # Zone with all O2O settings correct
    ├── cf_settings_drifted.json       # Zone with ssl=flexible, apo=enabled
    ├── cf_graphql_traffic.json        # httpRequests1dGroups response
    ├── cf_graphql_security.json       # firewallEventsAdaptiveGroups response
    ├── cf_graphql_empty.json          # Zero traffic/threats response
    ├── cf_waf_rules_full.json         # Zone with non-US challenge rule
    ├── cf_waf_rules_empty.json        # Zone with no custom rules
    ├── cf_dns_records_o2o.json        # Correct O2O DNS setup
    ├── cf_dns_records_wrong.json      # Wrong CNAME, unproxied
    ├── cf_cache_rule.json             # Cache ruleset with WP exclusions
    ├── cf_security_headers.json       # HSTS + transform rules
    └── monday_board_response.json     # Monday.com items with status
```

**Note on fixtures:** These MUST match real CF API v4 response structures. Extract examples from `builds-reference/cloudflare-project/` where possible — the existing scripts parse these formats, so we know they're accurate.

---

## 7. Build Order

0. `core/errors.py` — add `APIError(ToolkitError)` with service/status_code fields
1. `data/standards/cf-config.yml` — O2O standards config (YAML anchors)
2. `data/standards/monday-config.yml` — Monday board/column mappings
3. `tests/fixtures/*.json` — all mock response fixtures (build early, use everywhere)
4. `skills/cloudflare/client.py` + tests — shared CF API client (singleton, rate-limited, cached)
5. `skills/cloudflare/_resolve.py` + tests — shared target → zone ID resolver
6. `skills/monday/client.py` + tests — Monday.com GraphQL client (direct API)
7. `skills/monday/site_status.py` + tests — site status lookup
8. `skills/cloudflare/zone_inventory.py` + tests — zone listing + cross-ref
9. `skills/cloudflare/dns_check.py` + tests — DNS verification
10. `skills/cloudflare/audit_config.py` + tests — bulk settings audit
11. `skills/cloudflare/o2o_verify.py` + tests — full O2O verification (10 checks)
12. `skills/cloudflare/check_waf.py` + tests — WAF rules
13. `skills/cloudflare/purge_cache.py` + tests — cache purge
14. `skills/cloudflare/bot_analysis.py` + tests — GraphQL analytics (24hr stitching)
15. `skills/cloudflare/security_headers.py` + tests — headers check
16. `skills/cloudflare/wpe_crossref.py` + tests — WPE cross-reference (uses sites.json)
17. `skills/cloudflare/SKILL.md` + `skills/monday/SKILL.md` — documentation

**Milestone:** `fleet run cloudflare.audit_config --target account-1` audits all sites on that account and reports drift.
**Milestone:** `fleet run cloudflare.o2o_verify --target drjones.com` runs all 10 checks and reports pass/fail.

**Milestone:** `fleet run cloudflare.audit_config --target account-1` audits all sites on that account and reports drift.

---

## 8. Dependencies

```
# Already installed (Phase 1)
httpx>=0.27.0
tenacity>=8.0
pyyaml>=6.0

# New
# None — CF API is REST/GraphQL over httpx, no SDK needed
```

**Code changes to Phase 1 modules:**
- `core/errors.py`: Add `APIError(ToolkitError)` for external API failures (CF, WPE, Monday). Distinct from `LLMError` (Claude API). Fields: `service`, `status_code`, `message`.
- `.env.example`: Add `MONDAY_API_TOKEN=` and `MONDAY_BOARD_ID=`
- `data/sites.json`: Add optional `o2o_level` field per site (values: "lite" | "full" | null)

---

## 9. Usage Examples

```bash
# Single site
fleet run cloudflare.o2o_verify --target drjones.com
fleet run cloudflare.dns_check --target drjones.com
fleet run cloudflare.bot_analysis --target drjones.com
fleet run cloudflare.purge_cache --target drjones.com

# Bulk / account-wide
fleet run cloudflare.audit_config --target account-3
fleet run cloudflare.audit_config --target all
fleet run cloudflare.zone_inventory
fleet run cloudflare.wpe_crossref --target all

# Agent usage
fleet ask "check all account-3 sites for O2O compliance"
fleet ask "which sites have high bot traffic this week"
fleet ask "find sites on WP Engine that aren't on Cloudflare"
```
