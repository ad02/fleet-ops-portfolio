# WPE Account Decommission Plan

**Date:** 2026-04-27
**Owner:** the toolkit DevOps
**Status:** Design — pending implementation plan

## Goal

Safely remove 1 of multiple WP Engine accounts (`account-1` through `account-6`) to cut hosting cost, without causing 504s, downtime, or data loss on the five surviving accounts.

## Non-Goals

- No automation in this iteration. Deliverable is a written runbook a human ops engineer executes.
- No plan-tier downsizing on surviving accounts (separate future project).
- No site cancellations beyond what Monday.com already marks as cancelled.

## Constraints

- **Headroom:** Every surviving account must end the migration at ≤80% of its install-count cap and ≤80% of its plan visit cap.
- **Risk isolation:** No surviving account's count of high-risk (504-prone) installs may increase by more than 1 per migration batch. High-risk = present in `data/reports/wpe-504-risk-scan.json` with `risk >= 4`.
- **Migration scope:** Spread installs across all 4 survivors based on free capacity; do not consolidate onto 1-2 accounts.
- **Skip cancelled:** Installs marked cancelled in Monday.com are not migrated; they are confirmed decommissioned on the source account before shutdown.

## Inputs

| Input | Source |
| --- | --- |
| Account list, plan tiers, install counts | WP Engine API (existing `skills/wpengine/`) |
| Per-install 30-day visits | WP Engine API |
| Per-install DB size, autoload size | WP Engine API + 504 risk scan |
| 504-risk score per install | `data/reports/wpe-504-risk-scan.json` |
| Active vs cancelled status | Monday.com (existing `scripts/monday_vs_mainwp.py` pattern) |
| Plan monthly cost per account | WP Engine billing (manual lookup) |

## Phase 1 — Inventory

Produce a single table covering every install on every account with these columns:

- `account` (account-1..5)
- `install`
- `monday_status` (active / cancelling / cancelled / unknown)
- `visits_30d`
- `db_gb`
- `autoloaded_kb`
- `risk_score` (from 504 risk scan; 0 if not flagged)

Aggregate per-account rollups:

- Active install count
- Total 30-day visits
- High-risk install count (`risk >= 4`)
- Total DB GB
- Plan tier + monthly cost
- Plan install cap, plan visit cap
- Current utilization: `installs / install_cap`, `visits / visit_cap`

## Phase 2 — "Safest to Remove" Scoring

Rank the 5 accounts on the criteria below. Each column is normalized 0-1 (lower = safer to empty); the account with the **lowest sum** is the decommission target.

| Criterion | Weight | Direction |
| --- | --- | --- |
| Active install count | 0.30 | lower is safer |
| Total 30-day visits | 0.25 | lower is safer |
| High-risk install count | 0.20 | lower is safer |
| Total DB GB | 0.15 | lower is safer |
| Plan monthly cost (tiebreaker) | 0.10 | higher is *better* (bigger savings) — invert so higher cost lowers score |

Output: a ranked table written to the runbook. The top-ranked account becomes the **decommission target**. Document the second-place account as the fallback in case Phase 3 capacity check fails.

## Phase 3 — Migration Assignment

Bin-pack the decommission target's active installs onto the 5 survivors using these rules, applied in order per install:

1. **Capacity gate:** Target survivor must stay at `installs ≤ 0.80 × install_cap` AND `projected_visits ≤ 0.80 × visit_cap` after the move. Skip survivors that fail.
2. **Risk-isolation gate:** If the install is high-risk (`risk >= 4`), the target survivor's high-risk count must increase by at most 1 per batch (a batch = installs migrated in one calendar week). Skip survivors that would exceed this.
3. **Tie-break by free CPU headroom:** Among survivors that pass gates 1 and 2, pick the one with the most free visit-cap headroom (largest `visit_cap - projected_visits`).

If any install cannot be placed on any survivor, **stop and escalate** — the decommission is not feasible without a plan-tier upgrade on a survivor or further site cancellations. Re-run after the constraint is resolved.

Output: a per-install assignment table in the runbook with these columns:

- `install`
- `source_account` (= decommission target)
- `target_account` (1 of 5 survivors)
- `target_installs_after` / `target_install_cap`
- `target_visits_after` / `target_visit_cap`
- `risk_score`
- `migration_batch` (week 1, week 2, ...)

Group migrations into batches of ≤10 installs/week to keep blast radius small and let post-migration monitoring complete before the next batch.

## Phase 1.5 — Calibration & Validation (REQUIRED before any cutover)

The Phase 3 load simulation uses heuristics (Divi multiplier, autoload multiplier, +25% growth cap, origin extrapolation). These are defensible for *ranking* accounts but not validated against real WPE behavior. Phase 1.5 replaces heuristics with measured data and is a hard gate before any install is migrated.

### Calibration steps

1. **Pull WPE billing + plan data** per account:
   - Plan tier, monthly cost
   - Install cap, billable-visits cap, CPU-minutes allowance (if exposed)
   - Replace the +25% relative-growth cap with absolute plan caps in the planner.
2. **Pull WPE `/sites/{site_id}/usage` hourly data** for the last 30 days, per install:
   - Identify peak hour per install.
   - Flag any survivor that would receive two or more installs whose peak hours overlap by >2h.
   - Add a "concurrent-peak" gate to the bin-packer.
3. **Validate Divi multiplier empirically** on 2-3 representative installs:
   - SSH + Query Monitor or `wp profile` to measure wall-time and DB queries per request.
   - Compare against a non-Divi baseline of similar visits and DB size.
   - Adjust the 1.35x / 1.10x multipliers to within ±0.10 of measured value.
4. **Refresh stale inputs** if older than 14 days at the time of re-run:
   - WPE install list
   - Monday.com status cache
   - Divi/MainWP scan
   - 504 risk scan
5. **Re-run the planner** with calibrated multipliers and absolute caps.
6. **Diff old vs new assignments.** Escalate if any install moves from GREEN to YELLOW/RED or if any unplaced count grows.

### Gate criteria (all must pass before Phase 4 cutover)

- Absolute plan caps known and applied per account (no relative-growth heuristic).
- Hourly peak analysis: no survivor receives 2+ installs with overlapping peak windows.
- Divi multiplier within ±0.10 of empirical measurement.
- All inputs ≤14 days old at re-run time.
- Zero simulation steps in YELLOW or RED after recalibration.

### Why this phase exists

The 2026-04-27 first-pass simulation reported all migrations as GREEN at +10.9% LU growth. That verdict is **relative to a +25% heuristic cap**, not absolute headroom. Without Phase 1.5, we cannot tell management "this is safe" — only "this ranks correctly under our model." Skipping Phase 1.5 means cutover decisions are based on plausible but unvalidated math.

## Phase 4 — Pre-Cutover Checklist (Per Install)

Run this checklist 24-48 hours before each install's cutover slot:

- [ ] WPE point-in-time backup taken on source account
- [ ] DNS TTL lowered to 300s on the public hostname
- [ ] Cloudflare zone DNS records inventoried (note current origin)
- [ ] Confirm Monday.com status is "active" (re-check; cancellations move fast)
- [ ] Plugin/theme update freeze in place 48h before cutover
- [ ] Stakeholder notified (the account manager + client if SLA requires)
- [ ] Maintenance window scheduled (off-hours per client timezone)

## Phase 5 — Cutover & Rollback Runbook

Per install, in order:

1. **Copy site** in WPE UI from source account → target account. Wait for completion.
2. **Verify on target staging URL:** homepage 200, one inner page 200, one form submission round-trips, no console errors.
3. **Update Cloudflare origin** to the new WPE IP/CNAME for the production hostname.
4. **Purge caches:** Cloudflare zone purge + WPE object cache flush on target.
5. **Smoke test on production hostname:** homepage, one inner page, one form, login if applicable.
6. **Rollback gate:** if any smoke test fails, revert Cloudflare DNS to the old origin (the source account install is still live and untouched). Investigate, re-attempt next batch.
7. **Hold period:** keep source install live for **7 days** after successful migration before deleting.
8. **Decommission:** after all installs are migrated and held 7 days clean, cancel the WPE account.

## Risks & Mitigations

| Risk | Mitigation |
| --- | --- |
| Hidden plan caps trigger mid-migration (CPU bursts, DB IOPS) | Phase 3 uses 80% headroom, not 100%. Batch size capped at 10/week so spikes are visible early. |
| Site copy succeeds but breaks post-cutover (plugin licenses, hardcoded URLs, IP allowlists) | Phase 5 step 2 catches breakage before DNS swap. Step 6 is the rollback gate. |
| Source account cancelled before survivors stabilize | Phase 5 step 7 enforces a 7-day hold *across all migrated installs* before account cancellation in step 8. |
| 504-prone install lands on a survivor that's already near CPU limits | Phase 3 risk-isolation gate caps high-risk additions at 1 per survivor per week. |
| Monday.com status is stale; we migrate a site that's actually cancelled | Phase 4 re-confirms status 24-48h before cutover. |

## Success Criteria

- One WPE account fully cancelled.
- Zero unplanned downtime on migrated sites (>1 minute outside the cutover window).
- Zero new 504 incidents on surviving accounts in the 14 days following the final cutover.
- Monthly WPE bill drops by the decommissioned account's plan cost.

## Open Questions for Implementation Plan

- Exact plan caps and monthly cost per account (need WPE billing pull).
- Whether any installs have IP allowlists / hardcoded WPE IPs that survive the copy (per-install spot check during Phase 1).
- Cutover window policy: per-client timezone vs. a single company-wide off-hours window.
