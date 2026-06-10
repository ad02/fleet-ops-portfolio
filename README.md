# fleet-ops-portfolio

> A curated portfolio of production tooling built solo while operating a fleet of ~200
> WordPress sites across multiple WP Engine accounts behind Cloudflare. Four self-contained
> flagships spanning backend, data engineering, infrastructure automation, and WordPress/PHP.

This is a **sanitized extract** of a private operations workspace. Real client names,
account IDs, domains, and internal endpoints are replaced with generic placeholders
(`example.com`, `account-1`, etc.) - the engineering, architecture, and patterns are real.

## The four flagships

| Project | Stack | What it shows |
|---|---|---|
| [Fleet Monitoring](fleet_monitoring/) | Python, httpx, Jinja2 | A whole-fleet monitoring pipeline: APIs -> rolling baselines -> a 9-rule alert lifecycle -> config-drift detection -> a tabbed HTML dashboard. **Backend + data + frontend.** |
| [CF / WPE Automation](cf_automation/) | Python (async), httpx | Async Cloudflare/WP Engine API clients + operational skills (WAF, AI-bot blocking, O2O, config audit, geo analysis). **Infrastructure / DevOps.** |
| [Analytics Lake](analytics_lake/) | Python, DuckDB, Parquet, Streamlit | GA4 + GSC pulled into a columnar local lake with auto-discovery and a Streamlit dashboard. **Data engineering.** |
| [R2 Media Offload](r2-media-offload/) | PHP 8, WordPress, WP-CLI | A WordPress plugin offloading media to Cloudflare R2 with builder/schema-aware URL rewriting and a full CLI surface. **WP / PHP + cloud storage.** |

## Architecture in 30 seconds

- The three Python flagships share one small `core/` (config, logging, HTTP, errors) and
  install together via `pip install -e .`.
- All fleet HTTP is async (`httpx`) behind a shared rate limiter.
- Tests live under `tests/`, one folder per flagship.
- `docs/` holds the design specs written before the code - the repo is built spec-first.
- The R2 plugin is standalone PHP and ships as a drop-in WordPress plugin.

## Running locally

```bash
git clone https://github.com/ad02/fleet-ops-portfolio
cd fleet-ops-portfolio
python -m venv .venv && . .venv/Scripts/activate   # or: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # fill in your own API tokens
pytest -q
```

## Not included in this extract

- Real `accounts`/`sites` rosters, per-client investigation folders, generated reports/PDFs.
- Any real credentials (`.env` is never committed) or analytics data.

## License

MIT - see [LICENSE](LICENSE).

## Contact

Roland Dalaguit - built solo while operating a WordPress fleet at scale. Open to questions.
