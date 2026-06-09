"""Collect stage — discover the fleet roster and pull WPE + CF metrics into a snapshot.

Public surface:
  assemble_snapshot(...)  pure — merges already-fetched data into the snapshot dict
  collect()               async — does the network I/O, then calls assemble_snapshot
"""
from __future__ import annotations
import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timezone

from skills.cloudflare.client import get_cf_client
from . import wpe_api, cf_api, roster as roster_mod, overlay as overlay_mod, probes as probes_mod
from .models import SCHEMA_VERSION, SNAPSHOTS_DIR

# Pipeline launch date — anchor for the probe-rotation index (days-since-launch).
_PROBE_ROTATION_EPOCH = date(2026, 5, 16)

# Max simultaneous WPE /usage calls. 248 unbounded thread requests overwhelmed
# the WPE API (every call 500'd). 8 is plenty for the 10-minute run budget.
_WPE_CONCURRENCY = 8


def assemble_snapshot(today: str, roster: list[dict], wpe_metrics: dict[str, dict],
                      cf_configs: dict[str, dict], cf_analytics: dict[str, dict],
                      overlay_idx: dict[str, dict], probes: dict[str, dict],
                      duration_s: int = 0,
                      accounts: dict[str, str] | None = None) -> dict:
    """Merge already-fetched data into the snapshot structure. Pure — no I/O.

    `accounts` is an optional {uuid: name} map used to enrich each site's wpe
    block with the friendly account name (e.g. 'account-1') alongside the UUID.
    """
    accounts = accounts or {}
    sites = []
    wpe_ok = wpe_total = 0
    cfg_ok = cfg_total = 0
    for r in roster:
        entry = {
            "key": r["key"], "apex": r["apex"], "join_state": r["join_state"],
            "wpe": None, "cf": None, "probe": None, "overlay": None,
        }
        if r.get("wpe_install_id"):
            wpe_total += 1
            m = wpe_metrics.get(r["wpe_install_id"])
            if m:
                wpe_ok += 1
                entry["wpe"] = {
                    "install": r["wpe_install"],
                    "account": r["wpe_account"],
                    "account_name": accounts.get(r["wpe_account"]),
                    **m,
                }
            else:
                entry["wpe"] = None
        if r.get("cf_zone_id"):
            cfg_total += 1
            cfg = cf_configs.get(r["cf_zone_id"]) or {}
            an = cf_analytics.get(r["cf_zone_id"]) or {}
            if cfg and "error" not in cfg:
                cfg_ok += 1
            entry["cf"] = {"zone_id": r["cf_zone_id"], "config": cfg, "analytics": an}
        entry["overlay"] = overlay_idx.get(r["key"])
        entry["probe"] = probes.get(r["key"])
        sites.append(entry)

    return {
        "schema_version": SCHEMA_VERSION,
        "date": today,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "run": {
            "duration_s": duration_s,
            "coverage": {
                "wpe": f"{wpe_ok}/{wpe_total}",
                "cf_config": f"{cfg_ok}/{cfg_total}",
            },
        },
        "roster_summary": {
            "total": len(roster),
            "wpe+cf": sum(1 for r in roster if r["join_state"] == "wpe+cf"),
            "wpe-only": sum(1 for r in roster if r["join_state"] == "wpe-only"),
            "cf-only": sum(1 for r in roster if r["join_state"] == "cf-only"),
        },
        "sites": sites,
    }


def write_snapshot(snapshot: dict) -> "Path":
    """Write the dated snapshot JSON. Returns the path."""
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = SNAPSHOTS_DIR / f"{snapshot['date']}.json"
    out.write_text(json.dumps(snapshot, indent=2, default=str), encoding="utf-8")
    return out


async def collect(run_probes: bool = True) -> dict:
    """Full network collect. Returns the snapshot dict (also written to disk)."""
    started = datetime.now(timezone.utc)
    today = date.today().isoformat()
    print("Discovering fleet roster...")
    installs = await asyncio.to_thread(wpe_api.list_installs)
    accounts_list = await asyncio.to_thread(wpe_api.list_accounts)
    accounts_by_id = {a["id"]: a["name"] for a in accounts_list if a.get("id")}
    client = get_cf_client()
    zones = await client.get_all_zones()
    roster = roster_mod.join_roster(installs, zones)
    print(f"  {len(roster)} sites ({len(installs)} WPE installs, "
          f"{len(zones)} CF zones, {len(accounts_by_id)} WPE accounts)")

    # WPE usage — sync calls in threads, bounded by a semaphore to avoid the
    # WPE API 500ing under a thundering herd. 248 unbounded threads overwhelmed
    # it on first try; 8 concurrent is plenty.
    print("Pulling WPE usage...")
    wpe_metrics: dict[str, dict] = {}
    wpe_sem = asyncio.Semaphore(_WPE_CONCURRENCY)

    def _pull_one(install_id: str) -> tuple[str, dict | None]:
        return install_id, wpe_api.parse_usage_rollup(wpe_api.get_install_usage(install_id))

    async def _bounded_pull(install_id: str) -> tuple[str, dict | None]:
        async with wpe_sem:
            return await asyncio.to_thread(_pull_one, install_id)

    install_ids = [r["wpe_install_id"] for r in roster if r.get("wpe_install_id")]
    results = await asyncio.gather(*(_bounded_pull(iid) for iid in install_ids))
    for iid, m in results:
        if m:
            wpe_metrics[iid] = m
    print(f"  WPE usage: {len(wpe_metrics)}/{len(install_ids)} ok")

    # CF config + analytics — async, client semaphore bounds concurrency
    print("Pulling CF config + analytics...")
    cf_configs: dict[str, dict] = {}
    cf_analytics: dict[str, dict] = {}
    zone_jobs = [(r["cf_zone_id"], r["apex"]) for r in roster if r.get("cf_zone_id")]
    cfg_results = await asyncio.gather(
        *(cf_api.fetch_zone_config(client, zid, apex) for zid, apex in zone_jobs))
    an_results = await asyncio.gather(
        *(cf_api.fetch_zone_analytics(client, zid) for zid, _ in zone_jobs))
    for (zid, _), cfg, an in zip(zone_jobs, cfg_results, an_results):
        cf_configs[zid] = cfg
        cf_analytics[zid] = an

    # Overlay
    overlay_idx = overlay_mod.build_overlay_index(overlay_mod.load_tracker())

    # Probes — managed set + rotating sample
    probes: dict[str, dict] = {}
    if run_probes:
        managed = set(overlay_idx.keys())
        # Rotation index = days since pipeline launch. Monotonic counter into
        # probes.select_probe_targets, which mods by the unmanaged-roster size.
        day_index = (date.today() - _PROBE_ROTATION_EPOCH).days
        targets = probes_mod.select_probe_targets(roster, managed, day_index)
        print(f"Probing {len(targets)} sites...")
        for key in targets:
            probes[key] = await asyncio.to_thread(probes_mod.probe_site, key)

    duration_s = int((datetime.now(timezone.utc) - started).total_seconds())
    snapshot = assemble_snapshot(today, roster, wpe_metrics, cf_configs,
                                 cf_analytics, overlay_idx, probes, duration_s,
                                 accounts=accounts_by_id)
    out = write_snapshot(snapshot)
    roster_mod.save_roster(roster)
    print(f"Snapshot written: {out}")
    return snapshot


def main():
    p = argparse.ArgumentParser(description="Fleet monitoring — collect stage")
    p.add_argument("--no-probes", action="store_true", help="Skip bot probes")
    args = p.parse_args()
    try:
        asyncio.run(collect(run_probes=not args.no_probes))
    except Exception as e:
        print(f"COLLECT FAILED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
