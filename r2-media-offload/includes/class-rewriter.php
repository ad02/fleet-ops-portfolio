<?php
namespace R2MediaOffload;

if (!defined('ABSPATH')) exit;

/**
 * Rewriter — runtime URL rewriting from /wp-content/uploads/ to R2 public URL.
 *
 * Three layers:
 *   1. WP filters (wp_get_attachment_url, srcset, image_src) — covers normal usage
 *   2. the_content filter — catches Divi inline background-image in post body
 *   3. Output buffer (template_redirect) — patches <head> + style attrs ONLY
 *      → preload <link>, JSON-LD schema, OG meta tags
 *      → SCOPED — never touches <script> or <style> blocks (per QA #3)
 *
 * Extra: filters Rank Math + Yoast schema graph + OG image filters.
 */
class Rewriter
{
    private array $config;
    private string $upload_baseurl;
    private string $r2_baseurl;
    private bool $tx_enabled;
    private string $tx_options;
    private static array $offloaded_meta_cache = [];

    /** Image extensions that benefit from CF Image Transformations */
    private const TX_IMAGE_EXTS = ['jpg', 'jpeg', 'png', 'gif', 'webp', 'avif'];

    public function __construct(array $config)
    {
        $this->config = $config;
        $upload = wp_upload_dir();
        $this->upload_baseurl = trailingslashit($upload['baseurl']);
        $this->r2_baseurl = trailingslashit($config['public_url']);
        $this->tx_enabled = !empty($config['enable_transformations']);
        $this->tx_options = (string) ($config['transformations_options'] ?? 'format=auto');
    }

    public function register_hooks(): void
    {
        // Layer 1: WP filter chain (runtime resolution per attachment)
        add_filter('wp_get_attachment_url', [$this, 'filter_attachment_url'], 20, 2);
        add_filter('wp_get_attachment_image_src', [$this, 'filter_image_src'], 20, 4);
        add_filter('wp_calculate_image_srcset', [$this, 'filter_srcset'], 20, 5);

        // Layer 2: the_content (Divi/Elementor inline background-image)
        add_filter('the_content', [$this, 'filter_the_content'], 999);

        // Layer 3: output buffer for <head> + style attrs (preload + schema)
        add_action('template_redirect', [$this, 'start_buffer'], 1);

        // Schema-specific filters
        add_filter('rank_math/json_ld', [$this, 'filter_recursive']);
        add_filter('wpseo_schema_graph', [$this, 'filter_recursive']);
        add_filter('wpseo_opengraph_image', [$this, 'filter_url_string']);
        add_filter('wpseo_twitter_image', [$this, 'filter_url_string']);
    }

    public function filter_attachment_url(string $url, int $post_id): string
    {
        if (!get_post_meta($post_id, '_r2mo_offloaded', true)) return $url;
        $r2 = $this->local_to_r2($url);
        $mime = (string) (get_post_mime_type($post_id) ?: '');
        return $this->transform_url($r2, null, $mime);
    }

    public function filter_image_src($image, $attachment_id, $size, $icon)
    {
        if (!$image || !is_array($image)) return $image;
        if (!get_post_meta($attachment_id, '_r2mo_offloaded', true)) return $image;

        // v0.2: with Transformations, use the ORIGINAL URL + width param instead of variant
        if ($this->tx_enabled) {
            $original = $this->r2_original_url($attachment_id);
            if ($original) {
                $width = is_array($image) && isset($image[1]) && $image[1] > 0 ? (int) $image[1] : null;
                $mime = (string) (get_post_mime_type($attachment_id) ?: '');
                $image[0] = $this->transform_url($original, $width, $mime);
                return $image;
            }
        }

        // Plain R2 mode: use the variant URL as-is
        $image[0] = $this->local_to_r2($image[0]);
        return $image;
    }

    public function filter_srcset($sources, $size_array, $image_src, $image_meta, $attachment_id)
    {
        if (!is_array($sources)) return $sources;
        if (!get_post_meta($attachment_id, '_r2mo_offloaded', true)) return $sources;

        // v0.2: with Transformations, point ALL srcset entries at the ORIGINAL R2 URL with width=N
        // → 1 source file in R2, virtual variants generated at edge. Skips the WP-generated thumbs.
        if ($this->tx_enabled) {
            $original = $this->r2_original_url($attachment_id);
            if ($original) {
                $mime = (string) (get_post_mime_type($attachment_id) ?: '');
                foreach ($sources as $width => $source) {
                    $sources[$width]['url'] = $this->transform_url($original, (int) $width, $mime);
                }
                return $sources;
            }
        }

        // Plain R2 mode: rewrite each variant URL, skip ones we know failed to upload
        $failed = get_post_meta($attachment_id, '_r2mo_failed_variants', true);
        $failed = is_array($failed) ? $failed : [];

        foreach ($sources as $width => $source) {
            $variant_filename = basename(parse_url($source['url'], PHP_URL_PATH) ?: $source['url']);
            if (in_array($variant_filename, $failed, true)) {
                continue; // leave URL pointing to local — R2 doesn't have this variant
            }
            $sources[$width]['url'] = $this->local_to_r2($source['url']);
        }
        return $sources;
    }

    /**
     * the_content: rewrite inline style="background-image:url(...)" + data-bg attrs.
     * Targeted regex on attribute values only — does NOT touch <script>/<style> blocks.
     */
    public function filter_the_content(string $content): string
    {
        if (!str_contains($content, $this->upload_baseurl)) return $content;
        return preg_replace_callback(
            '/(\s(?:style|data-bg|data-background|data-bg-image|data-mobile-background-image)=)(["\'])([^"\']*?wp-content\/uploads[^"\']*?)\2/i',
            function ($m) { return $m[1] . $m[2] . $this->rewrite_urls_in_string($m[3]) . $m[2]; },
            $content
        );
    }

    /**
     * Output buffer — scoped rewriting on rendered HTML.
     * v0.1.6+: scans full HTML body in 6 patterns, protecting <script> tags
     * (except JSON-LD which IS rewritten). See rewrite_buffer() for details.
     */
    public function start_buffer(): void
    {
        if (is_admin() || is_feed() || (defined('DOING_AJAX') && DOING_AJAX)) return;
        if (defined('REST_REQUEST') && REST_REQUEST) return;
        ob_start([$this, 'rewrite_buffer']);
    }

    public function rewrite_buffer(string $html): string
    {
        if (empty($this->upload_baseurl) || empty($this->r2_baseurl)) return $html;
        if (!str_contains($html, $this->upload_baseurl)) return $html;

        // v0.1.6: comprehensive scoped rewrite — entire HTML in one pass.
        // Protects <script> blocks (except JSON-LD schema) globally to avoid breaking inline JS.

        $tokens = [];
        $html = preg_replace_callback(
            '/<script\b(?![^>]*type=["\']application\/ld\+json["\'])[^>]*>.*?<\/script>/is',
            function ($m) use (&$tokens) {
                $key = '__R2MO_SCRIPT_' . count($tokens) . '__';
                $tokens[$key] = $m[0];
                return $key;
            },
            $html
        );

        // Pattern 1: src= and href= attributes (catches <img>, <a>, <video>, <audio>, <link>)
        $html = preg_replace_callback(
            '/(\s(?:src|href|data-src|data-lazy-src|data-rocket-lazy-src|poster)=)(["\'])([^"\']*?wp-content\/uploads\/[^"\']*?)\2/i',
            function ($m) { return $m[1] . $m[2] . $this->rewrite_urls_in_string($m[3]) . $m[2]; },
            $html
        );

        // Pattern 2: srcset attributes (responsive images)
        $html = preg_replace_callback(
            '/(\s(?:srcset|data-srcset|data-lazy-srcset)=)(["\'])([^"\']*?wp-content\/uploads\/[^"\']*?)\2/i',
            function ($m) { return $m[1] . $m[2] . $this->rewrite_urls_in_string($m[3]) . $m[2]; },
            $html
        );

        // Pattern 3: style= and data-bg* attributes (Divi/Elementor inline backgrounds)
        $html = preg_replace_callback(
            '/(\s(?:style|data-style|data-bg|data-bg-image|data-background|data-mobile-background-image)=)(["\'])([^"\']*?wp-content\/uploads[^"\']*?)\2/i',
            function ($m) { return $m[1] . $m[2] . $this->rewrite_urls_in_string($m[3]) . $m[2]; },
            $html
        );

        // Pattern 4: meta tags (OG image, Twitter image)
        $html = preg_replace_callback(
            '/(<meta\b[^>]+content=)(["\'])([^"\']*?wp-content\/uploads\/[^"\']*?)\2/i',
            function ($m) { return $m[1] . $m[2] . $this->rewrite_urls_in_string($m[3]) . $m[2]; },
            $html
        );

        // Pattern 5: JSON-LD schema scripts — rewrite URLs inside <script type="application/ld+json">
        // (Rank Math + Yoast often emit "url"/"contentUrl"/"image" pointing to wp-content/uploads)
        $html = preg_replace_callback(
            '/<script\b([^>]*type=["\']application\/ld\+json["\'][^>]*)>(.*?)<\/script>/is',
            function ($m) { return '<script' . $m[1] . '>' . $this->rewrite_urls_in_string($m[2]) . '</script>'; },
            $html
        );

        // Pattern 6: <style> tag content — Divi/WP cached inline CSS often emits
        // background-image: url(https://.../wp-content/uploads/...). Style attrs (Pattern 3)
        // catch inline style="..." but not <style>...</style> blocks.
        $html = preg_replace_callback(
            '/<style\b([^>]*)>(.*?)<\/style>/is',
            function ($m) { return '<style' . $m[1] . '>' . $this->rewrite_urls_in_string($m[2]) . '</style>'; },
            $html
        );

        // Restore script tokens
        foreach ($tokens as $key => $original) {
            $html = str_replace($key, $original, $html);
        }

        return $html;
    }

    /**
     * Rewrite all /wp-content/uploads/ URLs in a string.
     * v0.1.9: handles BOTH absolute URLs and relative paths.
     *
     * Why relative paths matter: WP Rocket's lazy-load (and similar)
     * emits `data-lazy-src="/wp-content/uploads/foo.jpg"` with no domain
     * prefix to save HTML bytes. Pre-v0.1.9 we missed these → 5-10%
     * leak rate on Divi service pages.
     *
     * v0.2: also wraps image URLs in CF Image Transformations if enabled.
     */
    public function rewrite_urls_in_string(string $input): string
    {
        // Derive the path component once (e.g., "/wp-content/uploads/")
        $upload_path = parse_url($this->upload_baseurl, PHP_URL_PATH) ?: '/wp-content/uploads/';

        // Fast reject if neither form is present
        if (!str_contains($input, $this->upload_baseurl) && !str_contains($input, $upload_path)) {
            return $input;
        }

        // Pass 1: absolute URLs (https://site.com/wp-content/uploads/...)
        $upload_pattern = preg_quote($this->upload_baseurl, '#');
        $input = preg_replace_callback(
            '#' . $upload_pattern . '([^\s"\'<>)]+)#',
            function ($m) {
                $r2_url = $this->r2_baseurl . $m[1];
                return $this->transform_url($r2_url);
            },
            $input
        );

        // Pass 2: relative paths (/wp-content/uploads/...)
        // Negative lookbehind ensures we don't match URLs that already
        // have a domain prefix (which would mean the absolute pass already handled
        // them, OR they belong to a different domain we shouldn't touch).
        $rel_pattern = preg_quote($upload_path, '#');
        $input = preg_replace_callback(
            '#(?<![A-Za-z0-9./])' . $rel_pattern . '([^\s"\'<>)]+)#',
            function ($m) {
                $r2_url = $this->r2_baseurl . ltrim($m[1], '/');
                return $this->transform_url($r2_url);
            },
            $input
        );

        return $input;
    }

    /**
     * Recursively walk arrays/objects and rewrite URL strings.
     * Used by Rank Math + Yoast schema filters.
     * v0.2.1: depth-limited to prevent infinite loop on circular references (Bug #31).
     */
    public function filter_recursive($data, int $depth = 0)
    {
        if ($depth > 10) return $data; // safety: never recurse deeper than 10 levels
        if (is_array($data)) {
            foreach ($data as $k => $v) $data[$k] = $this->filter_recursive($v, $depth + 1);
            return $data;
        }
        if (is_object($data)) {
            foreach ($data as $k => $v) $data->$k = $this->filter_recursive($v, $depth + 1);
            return $data;
        }
        if (is_string($data)) return $this->rewrite_urls_in_string($data);
        return $data;
    }

    /**
     * Filter for OG/Twitter image URL filters (single URL string).
     */
    public function filter_url_string($url): string
    {
        if (!is_string($url)) return $url;
        return $this->rewrite_urls_in_string($url);
    }

    /**
     * Direct local→R2 URL substitution.
     */
    private function local_to_r2(string $url): string
    {
        if (str_contains($url, $this->upload_baseurl)) {
            return str_replace($this->upload_baseurl, $this->r2_baseurl, $url);
        }
        return $url;
    }

    /**
     * v0.2: Wrap an R2 URL in a CF Image Transformations URL.
     * Returns the URL unchanged if Transformations disabled or URL isn't a transformable image.
     *
     * Pattern:
     *   https://media.site.com/2025/04/photo.jpg
     *   →
     *   https://media.site.com/cdn-cgi/image/format=auto,quality=85/2025/04/photo.jpg
     *
     * @param string $r2_url    The fully-qualified R2 URL (already passed through local_to_r2)
     * @param ?int   $width     Optional width to inject (used for srcset variants)
     * @param string $mime      Optional MIME type. If empty, falls back to extension check.
     */
    private function transform_url(string $r2_url, ?int $width = null, string $mime = ''): string
    {
        if (!$this->tx_enabled) return $r2_url;
        // Only transform URLs that point at our R2 domain
        if (!str_contains($r2_url, $this->r2_baseurl)) return $r2_url;
        // Don't double-wrap an already-transformed URL
        if (strpos($r2_url, '/cdn-cgi/image/') !== false) return $r2_url;

        // Decide whether this is an image worth transforming
        $is_image = false;
        if ($mime !== '') {
            $is_image = strpos($mime, 'image/') === 0
                && strpos($mime, 'image/svg') !== 0; // SVG passes through; transforms don't help
        } else {
            $path = parse_url($r2_url, PHP_URL_PATH) ?? '';
            $ext = strtolower(pathinfo($path, PATHINFO_EXTENSION));
            $is_image = in_array($ext, self::TX_IMAGE_EXTS, true);
        }
        if (!$is_image) return $r2_url;

        $opts = $this->tx_options ?: 'format=auto';
        if ($width !== null && $width > 0) {
            $opts = "width={$width}," . $opts;
        }

        $parsed = parse_url($r2_url);
        if (!$parsed || empty($parsed['scheme']) || empty($parsed['host'])) return $r2_url;

        $base = $parsed['scheme'] . '://' . $parsed['host'];
        if (!empty($parsed['port'])) $base .= ':' . $parsed['port'];
        $path = $parsed['path'] ?? '';
        return $base . '/cdn-cgi/image/' . $opts . $path;
    }

    /**
     * Get the original R2 URL for an attachment (without going through filters).
     * Used by srcset to bypass variant URLs and use Transformations on the source.
     */
    private function r2_original_url(int $attachment_id): ?string
    {
        $key = get_post_meta($attachment_id, '_r2mo_key', true);
        if (!is_string($key) || $key === '') return null;
        return $this->r2_baseurl . ltrim($key, '/');
    }
}
