# Fleet Ops — Build Log

Track every phase, skill, and feature built. Newest entries first.

---

## 2026-05-15 — Fleet Monitoring Dashboard

Built `projects/fleet_monitoring/` — fleet-wide monitoring pipeline (collect →
analyze → render) producing a local tabbed `dashboard.html`. Covers all WPE
installs + CF zones. Per-site rolling baselines (14-snapshot trailing median),
9-rule alert registry with new/ongoing/resolved/muted lifecycle, CF config-drift
detection with us/external attribution, timeseries rollup for fast history.
Scheduled daily 06:00 via Windows Task Scheduler; on-demand via `run.py`.
Spec + plan under `docs/superpowers/`.

---

## 2026-05-06 (overnight) — client-m PILOT COMPLETE — 100% R2 coverage on 5 pages

**Result:** 470 attachments offloaded to R2, 100% R2 URL coverage on home/about/services/contact/before-after-gallery. 0 WPE refs in any surface (img, srcset, background, preload, schema). Pilot success.

**Plugin shipped 8 versions in one session as bugs surfaced via real-site testing:**

| Ver | Bug fixed |
|---|---|
| v0.1.0 | Initial scaffold (had QA-known issues, never installed) |
| v0.1.1 | QA-fix pass — 12 critical issues addressed pre-install |
| v0.1.2 | Added in-browser migration UI + AJAX endpoints (no SSH needed) |
| v0.1.3 | **PowerShell `Compress-Archive` writes Windows backslashes in zip paths → WP can't extract on Linux.** Switched to Python `zipfile` for forward slashes. |
| v0.1.4 | **`CURLOPT_CUSTOMREQUEST='PUT'` + `CURLOPT_UPLOAD=true` conflict caused empty body PUTs.** Switched all PUTs to wp_remote_request (proven path). |
| v0.1.5 | **HEAD verify failed — `(array)` cast on `wp_remote_retrieve_headers()` doesn't yield key/value pairs.** Switched to `wp_remote_retrieve_header()` for specific headers. |
| v0.1.6 | Reduced HEAD verify retries 3→1 (faster). Stop button stays visible after AJAX errors. Default batch size 10→3 (better for image-heavy Divi sites). |
| v0.1.7 | Output buffer didn't catch `<img src>` in body — only `<head>` + style attrs. Comprehensive scoped rewriter: `src`/`href`/`srcset`/`style`/`<meta content>`. |
| v0.1.8 | JSON-LD schema scripts (Rank Math) had `"url"` and `"contentUrl"` not rewritten. `<style>` tag content (Divi cached CSS) had inline `background-image` URLs not rewritten. Added Pattern 5 (JSON-LD) + Pattern 6 (`<style>` content). **100% coverage achieved.** |

**Lessons captured for fleet rollout:**

1. **Always build zips with Python's zipfile** (not PowerShell Compress-Archive) — backslash path bug breaks every install on Linux.
2. **CF API "usage" endpoint stats lag 5-15 minutes** — never trust as authoritative; always check the bucket browser directly.
3. **wp_remote_request beats raw cURL for R2 PUTs** — eliminates `CURLOPT_*` flag conflicts. Body in memory is fine for files <50MB. For larger, plugin returns explicit `file_too_large_for_mvp_50mb` error.
4. **Output buffer must scan full HTML body** — not just `<head>`. Hardcoded URLs in post content (Divi modules) bypass `wp_get_attachment_url` filters.
5. **JSON-LD schema needs explicit handling** — `rank_math/json_ld` filter exists but doesn't catch all field paths. Output buffer fallback necessary.
6. **`<style>` tag content (Divi cached inline CSS)** is a real bandwidth surface — add explicit pattern.
7. **Default batch size 3** for image-heavy Divi sites (~25 variants per attachment). Larger sites can use 10-25.

**Performance numbers (final):**
```
470 attachments × ~25 variants each = ~12,000 R2 PUTs
Total migration time: ~90 minutes (browser-driven, batch=3)
R2 storage used: ~150 MB
WPE bandwidth saved: TBD — measuring 24-48hr window now
```

**CF setup proven sequence (for next site):**
1. CF dashboard → R2 → Create bucket: `<install>-media`
2. Bucket Settings → Public Access → Allow Access (or via API: `PUT /accounts/{id}/r2/buckets/{bucket}/domains/managed` with `enabled: true`)
3. Manage R2 API Tokens → Create → Object Read & Write scoped to bucket
4. Copy Access Key ID + Secret + Account ID + public URL (`pub-XXXX.r2.dev`)
5. WP-admin → install plugin via zip upload, configure, save
6. Test connection → migrate (batch=3 for image-heavy, batch=10 for typical)
7. Enable URL rewriting → purge WP Rocket + WPE caches
8. Run `verify_coverage` skill → expect ≥95% CF, 0 WPE

**Skills updated:**
- `project:media_offload.deploy_plugin` — now installs `r2-offload` from local zip via SCP+unzip+activate
- `project:media_offload.migrate_site` — calls `wp r2-offload migrate`
- `project:media_offload.rollback_site` — uses plugin's `wp r2-offload rollback --yes` (or DB fallback for legacy plugins)
- `project:media_offload.verify_coverage` — accepts `offload_pattern` arg, recognizes `r2.dev` + `imagedelivery.net` by default. Verdict logic now uses WPE-ref count (not CF %), so sites with data: URIs or 3rd-party CDN refs don't get false "fail" verdicts.

**Plugin stable at v0.1.8.** Bundled at `projects/media_offload/wp-plugin/r2-offload.zip` (20KB). Auto-deploy ready via skill.

**Pending:**
- 24-48hr stability monitor on client-m before declaring "production ready"
- Measure WPE bandwidth drop (CF dashboard analytics)
- Decide on v0.2 (CF Image Transformations URL pattern — adds /cdn-cgi/image/format=auto/ prefix for images)
- Pick site #2 from bandwidth audit's top-10

---

## 2026-05-06 (late evening) — Plugin v0.1.1 — QA round 2 fixes

After self-QA of v0.1.0 found 7 critical + 9 important bugs, committed v0.1.1 with all critical fixes applied.

**Fixed in v0.1.1:**
- Bug #1: variant tracking — `_r2_failed_variants` meta lets rewriter serve failed thumbnails locally instead of causing 404s on R2
- Bug #2: MIME type fallback uses `?:` (elvis) instead of `??` — `wp_check_filetype()['type']` returns empty string on unknown extensions, not null
- Bug #3: removed duplicate dead-code line in `handle_save`
- Bug #4: `is_enabled()` casts to string before strict comparison (WP can return int 1)
- Bug #5: replaced deprecated `CURLOPT_PUT` with `CURLOPT_CUSTOMREQUEST` + `CURLOPT_UPLOAD`
- Bug #6: ALL PUTs (any size) now use cURL streaming — drops `wp_remote_request` Content-Length header conflict that could break SigV4
- Bug #7: HEAD verify retries 3× with 200ms delay — handles R2 eventual consistency
- Bug #14: JSON-LD scripts not protected by output-buffer's `<script>` shield (negative lookahead in regex) — schema URLs get rewritten as fallback
- Bug #16: `Plugin::instance()` return type changed `?Plugin` → `Plugin` (always returns instance)

**Code consolidation:**
- Dropped `put_body()` and `put_stream()` — single `put_via_curl()` handles all sizes
- All PUTs use `UNSIGNED-PAYLOAD` (no body sha256 needed) — works for any size

**Package:** `r2-offload-0.1.1.zip` (16KB, 1,173 LOC across 5 PHP files)

**Still deferred to v0.2:**
- Async upload queue (Action Scheduler) — currently sync
- Multipart upload for >5GB files — current single-PUT works to ~5GB
- N+1 `get_post_meta` per page render (Bug #9) — perf only
- 301 redirect helper for `/wp-content/uploads/` post-stable (SEO best practice)
- CF Image Transformations URL pattern (hybrid path) — needs CF-zoned domain

**Important bugs deferred (8/9 from QA report):**
- #8: `$plugin->r2` defensive check (low risk — only fails on bad config)
- #9: N+1 query (perf only)
- #10: WP Rocket cache fight (operational — purge after migration)
- #11: Old attachments missing thumbnails (operational — run wp media regenerate)
- #12: Test connection should be POST form (UX, low risk)
- #13: Comment-only fix (already done)
- #15: Clock drift not auto-detected (operational — synced servers expected)
- #17-23: Documented limitations or nice-to-haves

---

## 2026-05-06 (evening) — Plugin MVP shipped: r2-offload v0.1.0

After deep QA review + multiple plan pivots, settled on **plain R2 (no Transformations)** for MVP per Chester's argument that managed-variant-as-a-service is unnecessary when WP already generates 5 variants on upload. Stripped scaffold from 8 classes (1,500+ lines, 12 known issues) to 4 files (~1,100 lines, all 12 fixes baked in).

**Plugin shipped:** `projects/media_offload/wp-plugin/r2-offload-0.1.0.zip` (15KB)

**Files:**
- `r2-offload.php` — main + admin UI + hooks + secret-via-constant config (320 LOC)
- `includes/class-r2-client.php` — AWS SigV4 + streaming PUT + retry + content-length verify (322 LOC)
- `includes/class-rewriter.php` — 3-layer URL rewriting (WP filters + the_content + scoped output buffer) (197 LOC)
- `includes/class-cli.php` — `wp r2-offload status/migrate/verify/rollback/enable/disable` with `--yes` (281 LOC)
- `uninstall.php` — clean removal (23 LOC)

**Critical QA fixes applied:**
1. ✅ Streaming PUT for files >2MB (no OOM)
2. ✅ Secret via `wp-config.php` constant (`R2_SECRET_ACCESS_KEY`) preferred over DB
3. ✅ Output buffer SCOPED to `<head>` + style attrs (skips `<script>`/`<style>`/REST/JSON contexts)
4. ✅ No `x-amz-acl` header (R2 ignores)
5. ✅ Retry on 5xx + network errors (3 attempts, exponential backoff)
6. ✅ Cache-Control: public, max-age=31536000, immutable on PUT
7. ✅ Content-length HEAD verification post-upload
8. ✅ `--yes` flag on rollback CLI
9. ✅ `uninstall.php` for clean removal
10. ✅ Idempotent migration (resumable, safe to re-run)
11. ✅ Test connection button in admin UI
12. ✅ Constant-locked fields disabled in admin UI when set via wp-config

**Pilot path (next):** restore client-m, manual R2 bucket setup in CF dashboard, install plugin, run migration, validate. NO fleet automation yet — per-site manual until pattern proves out.

**Decisions locked in 2026-05-06:**
- Pure R2 only for MVP (no CF Image Transformations yet — defer to v0.2)
- Per-site manual setup (no fleet skills built yet — defer until 3-5 sites done manually)
- Same staging site (client-m) for fair A/B vs CF Images result
- Mirror upload mode (file in BOTH WP and R2) until 90+ days stability per site

---

## 2026-05-06 (afternoon) — Pivoted to R2 + custom WP plugin (media_offload)

**Architecture pivot during pilot.** CF Images eval on client-m revealed 3 plugin gaps (Divi BG, Rank Math preload, JSON-LD schema) limiting delivery offload to ~55%. Plus CF Images can't store non-image media (PDFs, videos). Switched approach to **Cloudflare R2 + custom WP plugin** built in-repo.

**New custom WP plugin:** `projects/media_offload/wp-plugin/media-offload/`

8 PHP classes (`includes/`):
- `Settings` — WP options for R2 creds, kill switch, bucket, public URL
- `R2Client` — minimal S3-compatible client with raw AWS Signature V4 (no SDK; ~80 lines)
- `Uploader` — hooks `add_attachment` + `wp_generate_attachment_metadata` for new uploads + thumbnails
- `Rewriter` — filters `wp_get_attachment_url`, srcset, image_src
- `ContentRewriter` — output buffer + `the_content` + `rank_math/json_ld` + `wpseo_schema_*` + OG/Twitter image filters → patches the 3 documented CF Images gaps
- `Migrator` — bulk migration of existing `/uploads/` (idempotent, batched)
- `Admin` — wp-admin Media Offload menu with settings UI + status
- `CLI` — `wp media-offload status / migrate / verify / rollback / enable / disable`

**Project renamed:** `projects/cf_images_offload/` → `projects/media_offload/`. Skills re-register under `project:media_offload.<name>` namespace.

**ADR added:** `projects/media_offload/decisions/0001-r2-over-cf-images.md` — formal record of why R2 over CF Images, why custom over WP Offload Media, fallback paths.

**CF Images eval preserved:** `projects/media_offload/data/eval-results/cf-images-yo-mateo-2026-05-06.md` — PASS-WITH-CAVEATS verdict (image-only fallback path).

**Cost projection (full fleet):**
- R2 storage: $19/mo
- R2 reads: $7/mo
- R2 egress: $0 (free)
- Optional Transformations: $15/mo
- **Total: ~$42/mo (~$500/yr)** vs CF Images $1,800/yr or WP Offload Media $24,500/yr
- Custom plugin payback: ~30 days at fleet scale

**Pilot:** restore client-m → R2 pilot on same site for fair A/B comparison vs CF Images result.

**Memory entries updated:** `project_cf_images_offload.md` renamed to `project_media_offload.md`, content rewritten to reflect R2 architecture.

---

## 2026-05-06 — CF Images offload project scaffolded

**New project:** [projects/cf_images_offload/](../projects/cf_images_offload/) — fleet-wide WP image storage offload to Cloudflare Images. Goal: cut WPE bandwidth/storage, unblock `account-2` consolidation.

**Plugin decision:** evaluating `CF Images` by Anton Vlasenko (free, WordPress.org) on a Divi sandbox first. Fallback: WP Offload Media (WPE owns Delicious Brains — partner pricing TBD). Custom MU-plugin = last resort, NOT recommended.

**Skills shipped (5):**
- `project:cf_images_offload.verify_coverage` — crawls N pages, parses `<img>`, srcset, AND CSS `background-image`, reports % CF vs WPE coverage. Verdict: pass / pass-with-caveats / partial / fail. Drift-classification surfaces (Divi background-image gap is a known plugin-blind spot).
- `project:cf_images_offload.deploy_plugin` — installs + configures plugin via WP-CLI over SSH. Dry-run by default. Plugin-agnostic catalog supports cf-images and WP Offload Media.
- `project:cf_images_offload.migrate_site` — wraps plugin's `wp cf-images offload` bulk command. Records to `data/per-site-status/<site>.jsonl`. Optional `auto_verify=true` runs verify_coverage after.
- `project:cf_images_offload.rollback_site` — quick mode (kill switch only, non-destructive) and full mode (also strips `_cloudflare_image_id` meta).
- `project:cf_images_offload.self_heal` — drift detector + auto-retry. Runs verify_coverage on migrated sites, classifies cause (`new_uploads_not_offloaded` / `plugin_disabled_or_meta_stripped` / `background_image_gap` / `unknown`), auto-fixes only safe cases (catch-up migration). Skips sites with 3+ consecutive failures (manual review). Mirrors bandwidth-audit's self-heal pattern.

**Folder structure follows `projects/_template/` convention:** `PROJECT.md`, `plan.md`, `runbooks/`, `skills/`, `agents/`, `data/`, `outputs/`. Auto-discovered by `core/registry.py` as `project:cf_images_offload.<skill>`.

**Smoke-tested verify_coverage on example.com:** 285 image refs detected across 5 pages, 0% CF (expected — no offload yet), all 3 surfaces parsed correctly. Confirms the skill is ready to baseline a Divi sandbox before plugin install.

**Runbooks:**
- [runbooks/eval.md](../projects/cf_images_offload/runbooks/eval.md) — Phase 0 plugin evaluation (8-block test matrix incl. Divi-specific tests)
- [runbooks/pilot.md](../projects/cf_images_offload/runbooks/pilot.md) — Phase 1 single-site pilot procedure
- [runbooks/migrate.md](../projects/cf_images_offload/runbooks/migrate.md) — Phase 2-3 per-site migration
- [runbooks/rollback.md](../projects/cf_images_offload/runbooks/rollback.md) — emergency rollback

**Memory entry:** [project_cf_images_offload.md](../C:/Users/USER/.claude/projects/d--wp-fleet-toolkit/memory/project_cf_images_offload.md) (new)

**Open items:**
- Validate CF API token has `Cloudflare Images:Edit` scope (or generate one)
- Pick Divi sandbox site for Phase 0 plugin eval
- Ask WPE for partner pricing on WP Offload Media (fallback)
- Wire `self_heal --target <wpe-account>` to `wpengine.environment` for account-scoped scans

---

## 2026-05-01 — AI Search bot project: client-d.example.com applied + composer skill + standard

**Pattern saved as a reusable composer skill** so future zones can be done in one call.

**New skill:** [skills/cloudflare/setup_ai_search.py](skills/cloudflare/setup_ai_search.py) — `cloudflare.setup_ai_search`. Idempotent. Three steps:
1. Bootstrap empty `http_request_firewall_custom` ruleset if missing (CF doesn't auto-create)
2. Push validator + AI search allowlist via existing `push_validator_allowlist` skill
3. Enable Block AI Scrapers + Block Crawlers via `PUT /zones/{id}/bot_management`

**Standard added to** [data/standards/cf-config.yml](data/standards/cf-config.yml) under `ai_search:` key.

**Memory entry:** [project_ai_search_bots.md](memory/project_ai_search_bots.md)

**API gotchas captured for future use:**
- `bot_management` endpoint uses **PUT** (not POST/PATCH — POST returned bad JSON, PATCH returned 405)
- `ai_bots_protection` enum: `block` | `disabled`
- `crawler_protection` enum: `enabled` | `disabled` (NOT `block` — CF rejects with "invalid Super Bot Fight Mode settings")
- PUT body must include `enable_js` + `fight_mode` (read first, echo back) or 400

**Applied: client-d.example.com** (zone `2fad988ca100d5cc17b32e24ab71ddaa`)
- Bootstrap: created
- Allowlist: rule added at position 0, smoke test 200
- Bot block: `ai_bots_protection: block`, `crawler_protection: enabled`

**Verification probes:**
- `curl -A "ClaudeBot/1.0" https://www.client-d.example.com/` → **200 OK** ✅
- `curl -A "GPTBot/1.0" https://www.client-d.example.com/` → **200 OK** ✅
- `curl -A "Bytespider" https://www.client-d.example.com/` → **403 Forbidden** ✅

Idempotency re-run: `bootstrap=already_exists, allowlist=already_present, ai_bot_block=already_enabled` ✅

---

## 2026-05-01 — client-w.example.com: full O2O activation

**Domain:** client-w.example.com (WPE `account-6` / `revitalizeprd`)
**Zone:** `48b4b0324f086cc3facf0fb37f8c02de`
**Result:** o2o_verify 10/10 pass, level=full. check_waf OK, dns_check OK.

**Pre-state:** Zone in the toolkit CF + NS pointing to the toolkit CF, but all records gray-cloud (fleet CF DNS-only, traffic flowing direct to WPE-GES). 2/9 o2o_verify checks passing.

**Phase 1 — zone settings + DNS proxy flip:**
- SSL/TLS: `full` → `strict`
- Always Use HTTPS: off → on
- HSTS: enabled, max-age 31536000 (1 yr)
- Early Hints: off → on
- Smart Tiered Cache: off → on
- Cache rule "Cache HTML for O2O" created (excludes /wp-admin, /wp-login, /wp-json, /wp-cron, logged-in cookie, Divi preview/builder query strings)
- Proxied: 2× root A (141.193.213.10/11) + www CNAME (wp.wpenginepowered.com)

**Phase 2 — WAF (`cloudflare.setup_o2o_waf`):**
- Bootstrapped empty `http_request_firewall_custom` ruleset
- Validator/crawler allowlist (skip rule, position 0)
- Country challenge: `(ip.src.country ne "US" and not cf.client.bot)` → managed_challenge
- Pre-check geography skipped (only 36 reqs in 7d window — gray-cloud history not informative)

**Phase 3 — security headers transform ruleset:**
- X-Frame-Options: SAMEORIGIN
- X-Content-Type-Options: nosniff
- Referrer-Policy: strict-origin-when-cross-origin
- Permissions-Policy: camera=(), microphone=(), geolocation=(self), interest-cohort=()
- CSP omitted (needs site-specific policy work for medical sites with embeds)

**Bug fix in skill:** [skills/cloudflare/check_traffic_geography.py](skills/cloudflare/check_traffic_geography.py) — GraphQL query was using `sum_requests_DESC` (invalid enum) and `sum { requests }` (invalid field). CF httpRequestsAdaptiveGroups uses `count_DESC` orderBy and a top-level `count` metric. Skill now works.

**Verification:** US-IP curl returns 200; non-US-IP curl returns 403 with `Cf-Mitigated: challenge` (expected, country rule firing). All 4 new response headers visible in challenge page; HSTS header confirmed at edge.

---

## 2026-04-17 — Oaks PHP→Cloudflare test conversion: deploy, verify, fix-forward + migration skills MVP

**✱ Resumption checkpoint (end of 2026-04-17 session) ✱**
- **Live:** https://client-p.roland-ff9.workers.dev version `bdd68921-0ab1-423e-9958-8f07f7ecf994`
- **State:** 84 routes all 200, admin CRUD parity with old PHP hmf/Admin (gallery + forum + users). 0 HIGH verify findings. Admin login works end-to-end.
- **Memory entry:** `~/.claude/projects/d--wp-fleet-toolkit/memory/project_oaks_php_to_cf_conversion.md` has the full resumption context.
- **Next up, in priority order:**
  1. ~~`/gallery/[id]` detail page~~ — **DONE** 2026-04-17 Batch 5
  2. SendGrid secret (`wrangler secret put SENDGRID_API_KEY`) + NOTIFICATION_EMAIL + FROM_EMAIL → contact form email delivery
  3. ~~Blog backfill from `oaks_site/localhost.sql`~~ — **DONE** Batch 6. True count was 20 posts (not ~500 — subagent had miscounted `wp_popularpostssummary`). 13 imported via `scripts/extract-wp-posts.py`. All 20 live.
  4. ~~Schema-drift detector~~ — **DONE** Batch 7. New A11 detector in `verify_conversion.py` takes `d1_db_name` input, diffs SQL strings in src/ against `PRAGMA table_info`. Caught a real missed-in-Batch-4 `time_created` → `created_at` drift in `/forum/index.astro`.
  5. ~~Admin sign-up flow~~ — **DONE** Batch 8. Sign-in/Register toggle on `/admin/login`. New registrations get `role='user'` and need admin promotion.
  - **Batch 9 — full old-PHP-admin parity (DONE):**
    - 9A: drag-to-reorder gallery list + image sets, instant image preview before R2 upload completes
    - 9B: services + attributes moved into D1 (`settings` table), live editor at `/admin/settings/services` + `/admin/settings/attributes`, GalleryForm + ForumForm SSR-read from D1
    - 9C: full Role + Permission CRUD (`/admin/roles`), Project + nested Project-Services CRUD (`/admin/projects`)
    - 9D: password-reset endpoint with auto-generated 16-char password, optional SendGrid email, manual fallback
    - Detector tweak: A11 now skips JOIN queries (single-letter alias false positives fixed)
  6. R2 migration execution per R2-Migration-Plan.md (after entry criteria met)


**Context:** Rolando's personal-account dev/test conversion of theoaksplasticsurgery.com (custom PHP/MariaDB CMS + WordPress blog + before/after gallery + Q&A forum) to Astro 6 on Cloudflare Workers with D1/R2/KV. Worker: `client-p` at `client-p.roland-ff9.workers.dev`. NOT production, NOT on the live domain. Target of this session was to deploy the current codebase, prove the site works end-to-end, capture every gotcha so the reusable pipeline improves, and promote the verification work to skills.

**What shipped:**
- Deployed four iterations (`066be67c` → `9087f011` → `fec44a5a` → `13a2f6b8`).
- Fixed a silent JS load-order bug that killed three overlay sub-menus on every page (missing `jarallax.min.js` caused a top-level throw in `app.js` that aborted the `$(window).on('load')` handler-binding block).
- Copied ~438MB of missing assets: `public/img/` (68MB, 302 files), `public/seo/images/` (350MB, 1693 files), `public/blog/images/` (20MB, 98 files).
- Cleaned a double-JSON-escape bug in `gallery_cases.images` (294 rows fixed via D1 `REPLACE(images, CHAR(92)||'/', '/')`).
- Repaired two unmigrated `<?= $par_img_url ?>` bindings that left empty `<img src="">` in `virtual-consult.astro`.
- Promoted verification scripts to first-class skills under `skills/migration/` (see "Skills added" below).

**Found and fixed in a follow-up pass (same session):**
- ~~`POST /api/auth/sign-in/email` returns 503~~ — **RESOLVED**. Replaced Better Auth's default scrypt with a PBKDF2-SHA256 WebCrypto adapter (100k iterations) in `src/lib/auth.ts`. Sign-in now returns 200 with session token. Old admin user wiped and re-signed-up (new hash format).
- ~~Three missing admin sub-pages~~ — **BUILT**. SSR pages at `/admin/contacts`, `/admin/gallery`, `/admin/forum` query D1 directly in the frontmatter (middleware-protected, no extra API round-trip).
- ~~`trustedOrigins` missing `*.workers.dev`~~ — **FIXED** in the same commit.
- Dashboard binding drift: `SESSION` (singular) KV still in dashboard, not in `wrangler.toml` — requires manual dashboard delete. Tracked by the A8 detector.

**Additional deliverables (same session):**
- `builds-reference/convert to CF/R2-Migration-Plan.md` — full spec + cost model for migrating `/seo/images/` (350MB) and `/blog/images/` (20MB) off Worker Assets to R2. Deferred execution until entry criteria met.
- `skills/migration/verify_conversion.py` extended with A1 (top-level jQuery plugin-call audit with plugin→provider mapping) and A8 (wrangler.toml binding drift via CF API) detectors.
- Final verify run: **0 HIGH, 1 MEDIUM (known SESSION drift), 1 LOW**. Deployed version `db8be0dd-3b63-4b2e-95fa-32f720914d8f`.

**Batch 4 (same day — continued): full admin CRUD parity**
- Admin brought to Tier-2 parity with the old PHP admin. What used to be the `hmf/Admin` MVC framework is now a stack of Astro SSR pages + typed `/api/admin/*` endpoints.
- New: `/api/admin/upload` (R2), `/api/admin/gallery`, `/api/admin/forum`, `/api/admin/users`.
- New R2-first proxy at `/seo/images/[...path]` — tries R2 MEDIA, falls back to bundled ASSETS. Admin uploads land in R2; legacy images keep serving from the `public/` bundle.
- New admin pages: `/admin/gallery/new`, `/admin/gallery/[id]`, `/admin/forum/new`, `/admin/forum/[id]`, `/admin/users`. Existing list pages got add/edit/delete actions + Users nav link.
- Services (70 items, 7 categories) and Attributes (Doctor/Gender/etc.) JSON configs copied from the old PHP into `src/lib/config/` and imported by both form components.
- **Schema-drift bug caught and fixed:** subagent's report used the PHP source's column names (`mtitle`, `mdescription`, `dservice`, `time_created`). D1 uses Drizzle-renamed columns (`meta_title`, `meta_description`, `display_service`, `created_at`). First deploy returned 500s across all writes; fix was to diff against `PRAGMA table_info` and re-map. Documented in Gotchas Bible as **Appendix A11**.
- Patterns added as **Appendix E** (SSR D1-direct for reads + fetch-to-API for writes + R2 upload flow).
- E2E admin CRUD verified via `scripts/verify-admin-crud.cjs` — sign-in, all 7 admin pages, gallery/forum/users CRUD all 200, zero JS errors.
- Final `migration.verify_conversion` run: 84 routes, **0 HIGH**, same known state (SESSION drift MEDIUM, asset-prefix map LOW). No regressions.
- Deployed version `c7f347be-7c25-4e91-b661-896628e2e725`.

**Batch 3 (same day — continued):**
- Built public-facing `/gallery` and `/forum` index pages (SSR, D1-backed, replace old `/coming-soon` placeholders). Updated Nav.astro.
- Extended `migration.verify_conversion` with authenticated admin nav crawl (needs `admin_email` + `admin_password`). Now catches A7 admin 404s for real — previously the unauthenticated probe always returned redirect, hiding the issue.
- Extended `migration.heal_conversion_gaps` A4 self-heal to auto-patch empty `src=""` / `href=""` attributes when the PHP source has unambiguous `<?= $var ?>` → literal assignment mapping.
- Added new skill `migration.verify_performance` — Core Web Vitals check via Google PageSpeed Insights (LCP / CLS / INP / FCP / TTFB). Graceful 429-handling; documents the anonymous quota limit.
- Secrets audit: 2 of 5 expected set (`BETTER_AUTH_SECRET`, `TURNSTILE_SECRET`). `SENDGRID_API_KEY` + `NOTIFICATION_EMAIL` + `FROM_EMAIL` missing — contact form still saves to D1 but email delivery disabled until set.
- Contact form E2E introspect script added at `oaks-astro/scripts/verify-contact-form.cjs`. Full submission requires Turnstile test sitekey configured in dev env.
- Final verify run: **84 routes, 0 HIGH, 1 MEDIUM (SESSION drift), 1 LOW** — authenticated admin crawl confirms all 4 admin pages render. Deployed version `b221ef0f-6abc-4679-bea9-8c0cfaf8599c`.

**Verification:** `skills/migration/verify_conversion.py` (new) crawls all routes, checks status/JS errors/broken images/SEO tags/admin guard/auth API. Today's run: 83 routes all 200, zero JS page errors, sitemap 82 URLs, SEO tags present on all public pages. Broken images per page went from 4–41 to 0–1.

**Skills added:** `migration.verify_conversion`, `migration.heal_conversion_gaps`. Both Python. Both designed to be re-run on every PHP→CF conversion.

**Skills extended:** none

**Docs updated:**
- `builds-reference/convert to CF/Pipeline-v2-Gotchas-Bible.md` — appended Phase 3/4 gotchas from today's findings
- `builds-reference/convert to CF/QA-Findings-Report.md` — addendum with discovered-during-verification issues
- `builds-reference/convert to CF/oaks-astro/CHANGELOG.md` — detailed per-fix log
- `skills/migration/SKILL.md` — new

**Reusable scripts left in-repo** (companions to the new skills; useful when a repo clone needs one-off browser-level checks):
- `oaks-astro/scripts/verify-full-site.cjs` — full-site crawler + SEO tag audit + mobile spot-check
- `oaks-astro/scripts/verify-final.cjs` — menu/overlay/scroll/collapse interaction test
- `oaks-astro/scripts/verify-admin.cjs` — admin flow + auth API probe
- `oaks-astro/scripts/find-seo-bug.cjs` / `find-remaining-broken.cjs` — broken-image source classifiers

---

## 2026-04-14 — CF Validator Allowlist (skill + batch + O2O standard)
**Tests:** 449 total (10 new skill tests + 2 new check_waf tests)
**Skills added:** `cloudflare.push_validator_allowlist`
**Skills extended:** `cloudflare.check_waf` (now checks validator allowlist presence + ordering)
**What was built:**
- `skills/cloudflare/push_validator_allowlist.py` — idempotent push/remove/dry_run with built-in curl verify and JSONL changelog writes to `data/reports/cf-rule-changes-YYYY-MM-DD.jsonl`.
- `scripts/cf_push_validator_allowlist_batch.py` — batch driver reading domain list, concurrency-capped, writes summary JSON.
- Extended `check_waf.py` — flags missing or mis-ordered validator allowlist as WARNING. Fixture updated so compliant sites still pass.
- Added `waf_validator_allowlist` standard to `data/standards/cf-config.yml` with full rule definition referenced by future audit skills.
- Plan doc `docs/superpowers/plans/2026-04-14-validator-allowlist-o2o-integration.md` with 5-phase rollout + risks.

**Production change:** `client-v.example.com` — narrow allowlist rule live. Logged in `data/reports/cf-rule-changes-2026-04-14.jsonl` (3 entries: broad add → remove → narrow add).

**Fleet rollout 2026-04-15:**
- `scripts/cf_list_o2o_full_zones.py` surveyed 269 zones → 153 active (per Monday) → 77 full-O2O (challenge rule present), 11 lite, 65 no custom ruleset.
- Batch-applied to **76 zones** (1 already had the rule). All 76 succeeded; 59 initial WARNs were CF rule-propagation lag (manual re-curl 30s later returned 200 on every sampled site).
- Skill verify hardened: now retries with backoff (5/10/15s) to absorb propagation lag instead of false-warning.
- 76 changelog entries auto-written to `data/reports/cf-rule-changes-2026-04-15.jsonl`.

**Pipeline integration (same day):**
- New skill `cloudflare.push_country_challenge` — pushes the standard `(ip.src.country ne "US" and not cf.client.bot)` managed_challenge rule. Idempotent. 6 tests, then 9 after geography pre-check added.
- New composer skill `cloudflare.setup_o2o_waf` — orchestrates country challenge + validator allowlist + audit in correct order. Single entry point for any O2O setup pipeline. 6 tests.
- Future O2O setup pipelines call `SetupO2oWafSkill().run(target=domain, mode="apply")` instead of duplicating rule-push logic.

**Safety rail — geography pre-check (added same day after stakeholder review):**
- New skill `cloudflare.check_traffic_geography` — uses CF GraphQL `httpRequestsAdaptiveGroups` to compute US-traffic percentage over a configurable window. Returns top countries + US-dominance verdict. 5 tests.
- `push_country_challenge` now runs this pre-check by default before applying. If the site has < 90% US traffic over last 7 days, the apply is **SKIPPED** with reasoning. Composer (`setup_o2o_waf`) honors the skip and still pushes the validator allowlist.
- Reason: plastic surgery / medical sites can have international medical-tourism patients (UAE, SA, GB common). Country challenge would lock them out. Configurable via `pre_check_geography`, `min_us_pct`, `geography_days` kwargs.
- Default `pre_check_geography=True` is a breaking change for existing scripts, but the 76 zones rolled out earlier this day are unaffected (only the validator allowlist was pushed; the country challenge was already there from prior manual setup).
- Tests: **459 total**, 0 failures (20 new this session: 5 traffic-geography + 4 expanded country-challenge + 1 expanded composer + 10 from earlier waves).

**Lessons captured:**
- First API push used overly broad skip scope — narrow to `ruleset=current, phases=[http_request_sbfm]` (no `products`). Validator works, managed WAF preserved.
- Memory: `feedback_document_everything.md` — every production CF change needs JSONL changelog + skill promotion when reusable.

**Next:**
- Retire `scripts/cf_add_validator_allowlist.py` (superseded by skill + batch driver)
- Pilot batch on 10 sites, then fleet backfill (~265 active O2O)
- Wire `PushValidatorAllowlistSkill` into `scripts/o2o_lib/configure.py` for new O2O setup

---

## 2026-03-31 — Phase 7: Reporting Skills
**Tests:** 238 total (13 new)
**Skills added:** reporting.monthly_report, reporting.performance_report, reporting.audit_report, reporting.executive_summary
**What was built:**
- Jinja2 template engine with company branding (Deep Teal, Gold accents, Montserrat/Open Sans)
- Base HTML template + 4 component macros (KPI cards, tables, badges, action items)
- 4 reporting skills that render branded HTML reports (PDF via weasyprint optional)
- Sample monthly report generated with real data

---

## 2026-03-31 — Phase 4: Domain Agents
**Tests:** 225 total (16 new)
**What was built:**
- Agent factory with 8 agent configs (devops, qa_auditor, qa_migration, skill_builder, site_doctor, reporter, investigator, seo_auditor)
- Dispatcher upgraded to execute agents via factory + Claude API
- CLI `fleet ask` wired to real agent execution
- CLI `fleet pipeline` wired to real pipeline execution
- Error handling tests (invalid JSON, bad skill, max iterations)

---

## 2026-03-31 — System Goes Live
**What happened:**
- Created `.env` with real credentials (CF, WPE, MainWP)
- Fixed CLI to load `.env` at startup
- Populated `data/sites.json` from live CF zones (273) + WPE installs (509 production)
- 197 sites cross-matched between CF and WPE
- First real skill run: `cloudflare.o2o_verify --target agemanagementcenter.com` → 10/10 passed
- First real issue found: `aesthetics.com` www record not proxied (grey cloud)

---

## 2026-03-30 — Phase 3B: WPE + WordPress Domain Skills
**Tests:** 209 total (~42 new)
**Skills added:** wpengine.install_info, wpengine.site_health, wpengine.cpu_monitor, wpengine.backup, wpengine.cache_manage, wpengine.plugin_audit, wpengine.environment, wordpress.php_check, wordpress.security_scan
**What was built:**
- 7 WP Engine skills (install management, health, CPU detection, backups, cache, plugins, environments)
- 2 WordPress skills (PHP error log analysis via SSH, security scanning via WP-CLI)
- `data/standards/required-plugins.yml` — required + banned plugin standards

---

## 2026-03-30 — Phase 3A: WPE + MainWP + SSH Clients
**Tests:** 167 total (30 new)
**What was built:**
- WPEngineClient — REST API with Basic auth, limit/offset pagination, install cache, 60 req/min rate limiting
- WPESSHClient — paramiko SSH via asyncio.to_thread, WP-CLI wrapper, log tailing
- MainWPClient — REST API with Bearer auth, v2→v1 fallback, graceful None if not configured
- 11 test fixtures (WPE, MainWP, SSH responses)

---

## 2026-03-30 — Phase 2B: Cloudflare Domain Skills
**Tests:** 137 total (~58 new)
**Skills added:** cloudflare.zone_inventory, cloudflare.dns_check, cloudflare.audit_config, cloudflare.o2o_verify, cloudflare.check_waf, cloudflare.purge_cache, cloudflare.bot_analysis, cloudflare.security_headers, cloudflare.wpe_crossref
**What was built:**
- 9 Cloudflare skills covering zone management, O2O verification (10-point check), DNS validation, WAF auditing, cache purge, bot traffic analysis (24hr-stitched GraphQL), security headers, WPE cross-reference
- O2O standards config (cf-config.yml with YAML anchors for lite/full)

---

## 2026-03-30 — Phase 2A: CF + Monday Clients
**Tests:** 79 total (29 new)
**What was built:**
- CloudflareClient — singleton async client with rate limiting (4 REST/1 GraphQL concurrent), zone ID cache, auto-pagination, tenacity retries
- Target resolver (_resolve.py) — maps domain/account/"all" to zone IDs via sites.json
- MondayClient — direct GraphQL API (not MCP), graceful None if token not set
- monday.site_status skill — site status with fallback to "unknown"
- APIError exception class added to core/errors.py
- 15 test fixtures (CF API responses)
- monday-config.yml for board/column mappings

---

## 2026-03-30 — Phase 1: Foundation + Agent Core
**Tests:** 50 total
**What was built:**
- Project scaffold (pyproject.toml, dependencies, directory structure)
- Core: config.py, llm.py (Claude API), registry.py (skill discovery + namespacing), logger.py, errors.py, output.py (Rich)
- Skill interface: BaseSkill, SkillResult, SkillStatus
- 2 example skills: ping, echo
- Agent loop: plan → act → observe → decide cycle
- Dispatcher: keyword-based routing to 8 agent types
- Pipeline system: 3 predefined pipelines (migration-validate, deploy-and-verify, full-site-audit)
- CLI: `fleet run`, `fleet ask`, `fleet skills`, `fleet status`, `fleet pipeline`, `fleet project`
- Project template system

---

## Architecture Decisions

| Decision | Date | Rationale |
|----------|------|-----------|
| No scheduler/cron — all on-demand | 2026-03-30 | User drives everything via CLI or Claude Code |
| Claude Code IS the agent (no separate API key) | 2026-03-31 | User uses Claude Code as reasoning engine, skills run via `fleet run` |
| Monday.com via direct API, not MCP | 2026-03-30 | Skills are Python async, can't call MCP tools. Direct API works in both CLI and Claude Code |
| Singleton clients with shared rate limiter | 2026-03-30 | Multiple skills in one session share API rate limits |
| YAML anchors for O2O config inheritance | 2026-03-30 | Native YAML feature, no custom merge code needed |
| Port + Upgrade from builds-reference | 2026-03-30 | Proven patterns from production code, converted to async + structured |
| paramiko wrapped in asyncio.to_thread | 2026-03-30 | SSH is sync, agent loop is async. to_thread avoids blocking |
| HTML + PDF reporting with Jinja2 | 2026-03-31 | company branding via inline CSS, weasyprint for PDF, no external deps |
