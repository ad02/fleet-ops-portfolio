=== R2 Media Offload ===
Contributors: rolanddalaguit
Tags: media, offload, cloudflare, r2, storage, divi, rankmath
Requires at least: 6.0
Requires PHP: 8.0
Tested up to: 6.7
Stable tag: 0.2.2
License: Proprietary

Offload all WordPress media (images + PDFs + videos + any file) to Cloudflare R2.
Single-site MVP — Divi-aware, RankMath/Yoast schema-aware. Plain R2 URLs (no CF
Image Transformations in this version).

== Description ==

Custom plugin for offloading WordPress media to Cloudflare R2. Designed to address gaps
documented in the cf-images plugin eval (2026-05-06):

* Divi inline `style="background-image: url(...)"`
* `<link rel="preload" as="image">` (Rank Math, WP Rocket LCP hints)
* JSON-LD schema image fields (Rank Math, Yoast)
* OpenGraph + Twitter image meta tags

All file types supported (images, PDFs, videos, audio, ZIPs — any MIME).

== Configuration ==

Two ways to configure:

**Recommended (secure):** define in `wp-config.php` BEFORE WP loads:

    define('R2MO_ACCOUNT_ID',        '...your CF account ID...');
    define('R2MO_ACCESS_KEY_ID',     '...');
    define('R2MO_SECRET_ACCESS_KEY', '...keep secret...');
    define('R2MO_BUCKET',            'mysite-media');
    define('R2MO_PUBLIC_URL',        'https://media.mysite.com'); // or pub-XXX.r2.dev

**Or via WP Admin:** Settings → R2 Offload (less secure — secret stored in DB).

After setup:

1. Click "Test R2 Connection" in admin (verifies credentials).
2. Check "Enable URL rewriting" — kill switch.
3. Run bulk migration via WP-CLI: `wp r2mo migrate`

== R2 Setup (Cloudflare side) ==

1. Create R2 bucket in Cloudflare dashboard.
2. Enable Public Access on the bucket.
3. (Optional) Add custom domain (CNAME on a CF zone).
4. Generate R2 API token (Account → R2 → Manage API Tokens):
   - Permission: Object Read & Write
   - Scope to your bucket
   - Save Access Key ID + Secret somewhere safe.

== WP-CLI ==

  wp r2mo status                   # show config + offload counts
  wp r2mo migrate                  # bulk offload all attachments
  wp r2mo migrate --batch=50       # batch size
  wp r2mo migrate --limit=10       # try a small batch first
  wp r2mo migrate --dry-run        # preview
  wp r2mo verify --limit=20        # HEAD-check most-recent migrations
  wp r2mo rollback --yes           # strip meta + disable (R2 files retained)
  wp r2mo enable | disable         # toggle URL rewriting

== Architecture ==

* R2Client: minimal AWS Signature V4 implementation (~200 lines, no SDK)
  - Streaming PUT for files >2MB (no OOM on videos)
  - Retry logic on 5xx + network errors (3 attempts, exponential backoff)
  - Cache-Control: public, max-age=31536000, immutable
  - Content-length verification post-upload
* Hooks: `add_attachment` + `wp_generate_attachment_metadata` for new uploads
* Rewriter: 3-layer URL rewriting strategy
  1. WP filter chain (wp_get_attachment_url, srcset, image_src)
  2. the_content filter (Divi inline background-image)
  3. Output buffer scoped to <head> + style attrs (preload + schema)
     - Protects <script> blocks from rewriting (no JS breakage)
* Schema filters: rank_math/json_ld, wpseo_schema_graph, OG/Twitter image

== Rollback ==

  wp r2mo rollback --yes

Strips _r2mo_* attachment meta + disables URL rewriting. Local files in
/wp-content/uploads/ are unchanged. R2 storage retained (manage via CF dashboard).

== Changelog ==

= 0.2.2 (2026-05-08) =
* **FIX: rewriter now handles relative-path URLs** in addition to absolute URLs.
  WP Rocket lazy-load (and similar) emits `data-lazy-src="/wp-content/uploads/..."`
  with no domain prefix to save HTML bytes. Pre-0.2.2 the rewriter only matched
  absolute URLs, causing a 5-10% leak rate on Divi service pages with lazy-loaded
  inline content images. Confirmed on papillionaesthetics.com production test
  (66/1207 leak rate before fix).
  - Modified: `Rewriter::rewrite_urls_in_string()` — two-pass approach. Pass 1
    matches absolute URLs (existing behavior). Pass 2 matches relative paths with
    a negative lookbehind to avoid double-rewriting URLs that already have a domain.
  - No config changes required. Existing installs just need the new plugin file.

= 0.2.1 (2026-05-06) =
* QA round 3 fixes:
  - Bug #28: checkbox correctly reflects R2MO_ENABLE_TRANSFORMATIONS constant value
    (previously showed "checked" even when constant was defined as false)
  - Bug #31: filter_recursive() now depth-limited (max 10) to prevent infinite loop
    on theoretical circular references in schema graph
  - Removed dead code (rewrite_protecting_scripts method unused since v0.1.6)
  - Updated stale comment on start_buffer

= 0.2.0 (2026-05-06) =
* **NEW: optional CF Image Transformations support** — wraps image URLs with
  /cdn-cgi/image/format=auto,quality=85/... when enabled. Auto WebP/AVIF, smart
  compression, on-the-fly resize from a single source file in R2.
* New settings UI fields: "Enable Transformations" toggle + "Default options" string.
* New wp-config.php constants: R2MO_ENABLE_TRANSFORMATIONS, R2MO_TRANSFORMATIONS_OPTIONS.
* srcset now uses ONE source URL with width=N variants when Transformations enabled
  (instead of pointing at WP-generated thumbnail variants).
* Image MIME / extension detection — only image types get the transformation prefix;
  PDFs, videos, SVGs, etc. served as plain R2 URLs.
* Status table shows current Transformations state.
* Backwards-compatible: defaults OFF, existing installs continue plain-R2 behavior.
* Requires custom CF-zoned domain in Public URL (not pub-XXX.r2.dev) when enabled.

= 0.1.8 (2026-05-06) =
* Output buffer Pattern 6: rewrites URLs inside <style>...</style> tag content
  (catches Divi's cached inline CSS background-image URLs).
* georgousaesstg pilot reaches 100% R2 coverage on all tested pages.

= 0.1.7 (2026-05-06) =
* Output buffer Pattern 5: rewrites URLs inside <script type="application/ld+json">
  (catches Rank Math + Yoast schema "url"/"contentUrl" fields).

= 0.1.6 (2026-05-06) =
* Comprehensive output buffer rewrite covering full HTML body (not just <head>).
* Patterns: src/href/data-*-src, srcset, style/data-bg, <meta content>.
* Protects <script> tags (except JSON-LD) from rewriting.

= 0.1.5 (2026-05-06) =
* Stop button stays visible after AJAX errors.
* Default batch size 3 (was 10) — better for image-heavy Divi sites.
* HEAD verify retries reduced 3 → 1 (faster).
* Refresh Status button + better error messages.

= 0.1.4 (2026-05-06) =
* HEAD content-length read via wp_remote_retrieve_header() (not (array) cast).
* PUT switched to wp_remote_request entirely (drops cURL streaming complexity).

= 0.1.3 (2026-05-06) =
* PUT cURL fix — removed CURLOPT_CUSTOMREQUEST conflict that sent empty bodies.
* Re-zipped via Python zipfile (not PowerShell — fixes Linux extraction).

= 0.1.2 (2026-05-06) =
* Added in-browser bulk migration (no SSH/WP-CLI needed)
  - "Start Migration" button on R2 Offload settings page
  - Processes attachments in batches via AJAX (default 10/batch)
  - Progress bar + live log + stop button
* Added "Rollback All" button to admin UI
* New AJAX endpoints: r2mo_migrate_batch, r2mo_rollback (manage_options + nonce protected)

= 0.1.1 (2026-05-06) =
* QA round 2 — fixed 8 issues found in code review of 0.1.0:
  - Bug #1: variant tracking — failed thumbnails no longer cause broken srcset URLs
    (rewriter respects new `_r2mo_failed_variants` meta)
  - Bug #2: MIME type fallback uses elvis operator (?:) instead of ?? for empty strings
  - Bug #3: removed dead/duplicate code in handle_save
  - Bug #4: is_enabled() now casts option to string before strict comparison
  - Bug #5: switched from deprecated CURLOPT_PUT to CURLOPT_CUSTOMREQUEST + CURLOPT_UPLOAD
  - Bug #6: ALL PUTs now via cURL (avoids wp_remote_request Content-Length conflict)
  - Bug #7: HEAD verify retries 3× with 200ms delay (handles R2 eventual consistency)
  - Bug #14: JSON-LD scripts NOT protected from rewrite (negative lookahead in regex)
  - Bug #16: Plugin::instance() return type Plugin (not nullable)

= 0.1.0 (2026-05-06) =
* Initial MVP for fleet pilot
* Single-site testing focus
* All 12 issues from internal QA review addressed
