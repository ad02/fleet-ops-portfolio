# Cloudflare / WP Engine Automation

Async API clients and a set of operational skills for managing ~268 Cloudflare zones
and WP Engine installs at fleet scale.

**Skills included:** `audit_config`, `bot_analysis`, `check_traffic_geography`,
`check_waf`, `dns_check`, `o2o_verify`, `purge_cache`, `push_country_challenge`,
`push_validator_allowlist`, `security_headers`, `setup_ai_search`, `setup_o2o_waf`,
`wpe_crossref`, and `zone_inventory`.

**What's interesting:** all HTTP is async (`httpx`) with a shared rate limiter; the WAF
and bot-management skills encode hard-won rules (e.g. AI-scraper blocking that still
allows citation crawlers, last-match-wins cache-rule ordering, country-challenge
allowlisting) learned operating a real fleet.

**Run a skill directly:**
```bash
python -m cf_automation.audit_config --target example.com
```
