# R2 Media Offload (WordPress plugin)

A single-site WordPress plugin (PHP 8) that offloads media - images, PDFs, videos, any
file type - to Cloudflare R2 object storage and rewrites front-end URLs to serve from R2.

**What's interesting:**
- Page-builder-aware and SEO-schema-aware URL rewriting (handles builder-specific markup
  and RankMath/Yoast schema fields, not just the core `<img>` tag).
- Config via `wp-config.php` constants preferred over DB options; the R2 secret key is
  never exposed back through the admin UI.
- A full WP-CLI surface (`wp r2mo migrate|verify|rollback|status|enable|disable`) with
  dry-run, batching, failed-variant tracking, and a clean rollback that retains R2 copies.
- Optional Cloudflare Image Transformations when the public URL is a CF-zoned domain.

**Install:** drop the folder into `wp-content/plugins/`, define the `R2MO_*` constants in
`wp-config.php`, activate, then `wp r2mo migrate --dry-run`.

> Built and proven offloading a real production WordPress site to R2.
