<?php
/**
 * Plugin Name:       R2 Media Offload
 * Plugin URI:        https://github.com/ad02/fleet-ops-portfolio
 * Description:       Offloads WordPress media (images, PDFs, videos, any file type) to Cloudflare R2. Page-builder-aware and SEO-schema-aware, serving plain R2 URLs. Single-site MVP.
 * Version:           0.2.2
 * Requires at least: 6.0
 * Requires PHP:      8.0
 * Author:            Roland Dalaguit
 * License:           MIT
 * Text Domain:       r2-media-offload
 *
 * @package R2MediaOffload
 *
 * Configuration: prefer wp-config.php constants (secure):
 *   define('R2MO_ACCOUNT_ID',        '...');
 *   define('R2MO_ACCESS_KEY_ID',     '...');
 *   define('R2MO_SECRET_ACCESS_KEY', '...');  // CRITICAL - never commit
 *   define('R2MO_BUCKET',            'mysite-media');
 *   define('R2MO_PUBLIC_URL',        'https://media.example.com');  // or https://pub-xxx.r2.dev
 *
 * Anything not defined falls back to the wp_options-stored value from the admin UI.
 * Secret access key is intentionally NEVER exposed back through the admin UI.
 *
 * v0.2 - optional CF Image Transformations:
 *   define('R2MO_ENABLE_TRANSFORMATIONS',   true);
 *   define('R2MO_TRANSFORMATIONS_OPTIONS',  'format=auto,quality=85');
 */

namespace R2MediaOffload;

if (!defined('ABSPATH')) exit;

define('R2MO_VERSION', '0.2.1');
define('R2MO_PATH', plugin_dir_path(__FILE__));
define('R2MO_URL',  plugin_dir_url(__FILE__));

require_once R2MO_PATH . 'includes/class-r2-client.php';
require_once R2MO_PATH . 'includes/class-rewriter.php';

if (defined('WP_CLI') && WP_CLI) {
    require_once R2MO_PATH . 'includes/class-cli.php';
}

class Plugin
{
    private static ?Plugin $instance = null;
    public R2Client $r2;
    public Rewriter $rewriter;
    private array $config;

    public static function instance(): Plugin
    {
        if (self::$instance === null) self::$instance = new self();
        return self::$instance;
    }

    public function __construct()
    {
        $this->config = $this->load_config();

        if ($this->is_configured()) {
            $this->r2 = new R2Client($this->config);

            // Hook media library: push originals + thumbnails on upload
            add_action('add_attachment', [$this, 'on_add_attachment'], 20);
            add_filter('wp_generate_attachment_metadata', [$this, 'on_generate_metadata'], 20, 2);

            if ($this->is_enabled()) {
                $this->rewriter = new Rewriter($this->config);
                $this->rewriter->register_hooks();
            }
        }

        if (is_admin()) {
            add_action('admin_menu', [$this, 'add_menu']);
            add_action('admin_post_r2mo_save', [$this, 'handle_save']);
            add_action('admin_post_r2mo_test', [$this, 'handle_test']);
            // v0.1.2: AJAX endpoints for in-browser bulk migration (no SSH needed)
            add_action('wp_ajax_r2mo_migrate_batch', [$this, 'ajax_migrate_batch']);
            add_action('wp_ajax_r2mo_rollback', [$this, 'ajax_rollback']);
        }
    }

    /**
     * Load config — wp-config.php constants take precedence over wp_options.
     */
    public function load_config(): array
    {
        $opts = get_option('r2mo_settings', []);
        return [
            'account_id'        => defined('R2MO_ACCOUNT_ID')        ? R2MO_ACCOUNT_ID        : ($opts['account_id'] ?? ''),
            'access_key_id'     => defined('R2MO_ACCESS_KEY_ID')     ? R2MO_ACCESS_KEY_ID     : ($opts['access_key_id'] ?? ''),
            'secret_access_key' => defined('R2MO_SECRET_ACCESS_KEY') ? R2MO_SECRET_ACCESS_KEY : ($opts['secret_access_key'] ?? ''),
            'bucket'            => defined('R2MO_BUCKET')            ? R2MO_BUCKET            : ($opts['bucket'] ?? ''),
            'public_url'        => defined('R2MO_PUBLIC_URL')        ? rtrim(R2MO_PUBLIC_URL, '/') : rtrim(($opts['public_url'] ?? ''), '/'),
            'region'            => 'auto',
            // v0.2: CF Image Transformations (optional). Requires custom domain on a CF zone with Transformations enabled.
            'enable_transformations' => defined('R2MO_ENABLE_TRANSFORMATIONS')
                ? (bool) R2MO_ENABLE_TRANSFORMATIONS
                : (bool) ($opts['enable_transformations'] ?? false),
            'transformations_options' => defined('R2MO_TRANSFORMATIONS_OPTIONS')
                ? R2MO_TRANSFORMATIONS_OPTIONS
                : ($opts['transformations_options'] ?? 'format=auto,quality=85'),
        ];
    }

    public function is_configured(): bool
    {
        return !empty($this->config['account_id'])
            && !empty($this->config['access_key_id'])
            && !empty($this->config['secret_access_key'])
            && !empty($this->config['bucket'])
            && !empty($this->config['public_url']);
    }

    public function is_enabled(): bool
    {
        // Bug #4: cast to string before strict comparison — WP can return int 1 in some flows
        return (string) get_option('r2mo_enabled', '0') === '1' && $this->is_configured();
    }

    public function get_config(): array
    {
        return $this->config;
    }

    /**
     * On new attachment — upload original to R2 with retry + verify.
     */
    public function on_add_attachment(int $attachment_id): void
    {
        $file = get_attached_file($attachment_id);
        if (!$file || !file_exists($file)) return;

        $key = $this->key_for_file($file);
        $mime = get_post_mime_type($attachment_id) ?: 'application/octet-stream';

        $result = $this->r2->put_object($key, $file, $mime);
        if (!$result['success']) {
            error_log("[r2-media-offload] PUT failed for #{$attachment_id}: {$result['error']}");
            return;
        }

        update_post_meta($attachment_id, '_r2mo_offloaded', '1');
        update_post_meta($attachment_id, '_r2mo_key', $key);
        update_post_meta($attachment_id, '_r2mo_url', $this->config['public_url'] . '/' . ltrim($key, '/'));
        update_post_meta($attachment_id, '_r2mo_timestamp', time());
    }

    public function on_generate_metadata(array $metadata, int $attachment_id): array
    {
        if (empty($metadata['sizes']) || !is_array($metadata['sizes'])) return $metadata;

        $original = get_attached_file($attachment_id);
        if (!$original) return $metadata;

        $upload_dir = wp_upload_dir();
        $base_dir = trailingslashit($upload_dir['basedir']);
        $relative_dir = trailingslashit(dirname(str_replace($base_dir, '', $original)));

        foreach ($metadata['sizes'] as $size_data) {
            $variant_filename = $size_data['file'] ?? null;
            if (!$variant_filename) continue;

            $variant_path = $base_dir . $relative_dir . $variant_filename;
            if (!file_exists($variant_path)) continue;

            $variant_key = ltrim($relative_dir, '/') . $variant_filename;
            // Bug #2: elvis operator handles empty-string fallback (?? only catches null)
            $mime = ($size_data['mime-type'] ?? '')
                ?: (wp_check_filetype($variant_filename)['type'] ?? '')
                ?: 'application/octet-stream';

            $r = $this->r2->put_object($variant_key, $variant_path, $mime);
            if (!$r['success']) {
                error_log("[r2-media-offload] variant PUT failed: {$variant_key}: {$r['error']}");
            }
        }

        return $metadata;
    }

    public function key_for_file(string $file_path): string
    {
        $upload_dir = wp_upload_dir();
        $base_dir = trailingslashit($upload_dir['basedir']);
        return ltrim(str_replace($base_dir, '', $file_path), '/');
    }

    /**
     * Admin menu.
     */
    public function add_menu(): void
    {
        add_menu_page(
            'R2 Media Offload',
            'R2 Offload',
            'manage_options',
            'r2-media-offload',
            [$this, 'render_page'],
            'dashicons-cloud-upload',
            81
        );
    }

    public function render_page(): void
    {
        if (!current_user_can('manage_options')) wp_die('Insufficient permissions');

        $configured = $this->is_configured();
        $enabled = $this->is_enabled();

        // Stats
        global $wpdb;
        $total = (int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type='attachment'");
        $offloaded = (int) $wpdb->get_var(
            "SELECT COUNT(DISTINCT post_id) FROM {$wpdb->postmeta} WHERE meta_key='_r2mo_offloaded' AND meta_value='1'"
        );

        $opts = get_option('r2mo_settings', []);
        $secret_via_constant = defined('R2MO_SECRET_ACCESS_KEY');

        ?>
        <div class="wrap">
            <h1>R2 Media Offload</h1>

            <?php if (isset($_GET['saved'])): ?><div class="notice notice-success"><p>Settings saved.</p></div><?php endif; ?>
            <?php if (isset($_GET['test_result'])):
                $ok = $_GET['test_result'] === 'ok';
                ?>
                <div class="notice notice-<?php echo $ok ? 'success' : 'error'; ?>">
                    <p><?php echo esc_html($ok ? 'R2 connection: OK ✅' : 'R2 connection FAILED: ' . urldecode($_GET['err'] ?? '')); ?></p>
                </div>
            <?php endif; ?>

            <h2>Status</h2>
            <table class="widefat striped" style="max-width:700px;">
                <tr><th>Configured</th><td><?php echo $configured ? '✅ yes' : '❌ no'; ?></td></tr>
                <tr><th>Rewriting URLs</th><td><?php echo $enabled ? '✅ ENABLED' : '⚪ off'; ?></td></tr>
                <tr><th>Total attachments</th><td><?php echo $total; ?></td></tr>
                <tr><th>Offloaded</th><td><?php echo $offloaded; ?></td></tr>
                <tr><th>Remaining</th><td><?php echo max(0, $total - $offloaded); ?></td></tr>
                <tr><th>Secret storage</th><td><?php echo $secret_via_constant ? '✅ wp-config.php (secure)' : '⚠️ wp_options (less secure — move to wp-config.php)'; ?></td></tr>
                <tr><th>Transformations</th><td><?php
                    $tx_on = !empty($this->config['enable_transformations']);
                    if ($tx_on) {
                        echo '✅ ENABLED — options: <code>' . esc_html($this->config['transformations_options'] ?? '') . '</code>';
                    } else {
                        echo '⚪ off (plain R2 URLs)';
                    }
                ?></td></tr>
            </table>

            <?php if ($configured): ?>
                <p><a class="button" href="<?php echo esc_url(wp_nonce_url(admin_url('admin-post.php?action=r2mo_test'), 'r2mo_test')); ?>">Test R2 Connection</a></p>
            <?php endif; ?>

            <h2>Settings</h2>
            <p><em>Tip: define credentials in <code>wp-config.php</code> for security. UI fields below are fallbacks if constants not set.</em></p>
            <form method="post" action="<?php echo esc_url(admin_url('admin-post.php')); ?>">
                <input type="hidden" name="action" value="r2mo_save">
                <?php wp_nonce_field('r2mo_save'); ?>
                <table class="form-table">
                    <tr><th>CF Account ID</th><td><input type="text" name="account_id" class="regular-text" value="<?php echo esc_attr($opts['account_id'] ?? ''); ?>" <?php echo defined('R2MO_ACCOUNT_ID') ? 'disabled' : ''; ?>></td></tr>
                    <tr><th>R2 Access Key ID</th><td><input type="text" name="access_key_id" class="regular-text" value="<?php echo esc_attr($opts['access_key_id'] ?? ''); ?>" <?php echo defined('R2MO_ACCESS_KEY_ID') ? 'disabled' : ''; ?>></td></tr>
                    <tr><th>R2 Secret Access Key</th><td>
                        <?php if ($secret_via_constant): ?>
                            <em>(Set via <code>R2MO_SECRET_ACCESS_KEY</code> constant — secure)</em>
                        <?php else: ?>
                            <input type="password" name="secret_access_key" class="regular-text" value="<?php echo esc_attr($opts['secret_access_key'] ?? ''); ?>" autocomplete="new-password">
                            <p class="description"><strong>Recommended:</strong> move to <code>wp-config.php</code> as <code>R2MO_SECRET_ACCESS_KEY</code>.</p>
                        <?php endif; ?>
                    </td></tr>
                    <tr><th>Bucket Name</th><td><input type="text" name="bucket" class="regular-text" value="<?php echo esc_attr($opts['bucket'] ?? ''); ?>" placeholder="mysite-media" <?php echo defined('R2MO_BUCKET') ? 'disabled' : ''; ?>></td></tr>
                    <tr><th>Public URL</th><td><input type="url" name="public_url" class="regular-text" value="<?php echo esc_attr($opts['public_url'] ?? ''); ?>" placeholder="https://pub-xxx.r2.dev or https://media.mysite.com" <?php echo defined('R2MO_PUBLIC_URL') ? 'disabled' : ''; ?>></td></tr>
                    <tr><th>Enable URL rewriting</th><td><label><input type="checkbox" name="enabled" value="1" <?php checked($enabled); ?>> Active (kill switch — uncheck to revert to local serving)</label></td></tr>
                </table>

                <h3 style="margin-top:2em;">CF Image Transformations (optional)</h3>
                <p class="description">Pipes image URLs through Cloudflare's <code>/cdn-cgi/image/...</code> endpoint to resize/optimize on the fly (auto WebP/AVIF, smart compression). Requires the Public URL to be on a Cloudflare zone with Image Transformations enabled. Does <strong>not</strong> work with the <code>pub-XXX.r2.dev</code> public URL — needs a real custom domain.</p>
                <table class="form-table">
                    <tr>
                        <th>Enable Transformations</th>
                        <td>
                            <?php
                            // Bug #28 fix: when constant is defined, its actual value (not just "defined") drives the checkbox
                            $tx_via_constant = defined('R2MO_ENABLE_TRANSFORMATIONS');
                            $tx_actual_state = $tx_via_constant
                                ? (bool) R2MO_ENABLE_TRANSFORMATIONS
                                : !empty($opts['enable_transformations']);
                            ?>
                            <label><input type="checkbox" name="enable_transformations" value="1" <?php checked($tx_actual_state); ?>
                                <?php echo $tx_via_constant ? 'disabled' : ''; ?>>
                                Wrap image URLs with <code>/cdn-cgi/image/&lt;options&gt;/</code> prefix</label>
                            <?php if ($tx_via_constant): ?>
                                <p class="description"><em>Locked via <code>R2MO_ENABLE_TRANSFORMATIONS</code> constant in wp-config.php (currently <strong><?php echo $tx_actual_state ? 'true' : 'false'; ?></strong>)</em></p>
                            <?php else: ?>
                                <p class="description">Only applied to image MIME types (JPG/PNG/WebP/AVIF/GIF). PDFs, videos, SVGs served as-is.</p>
                            <?php endif; ?>
                        </td>
                    </tr>
                    <tr>
                        <th>Default options</th>
                        <td>
                            <input type="text" name="transformations_options" class="regular-text"
                                value="<?php echo esc_attr($opts['transformations_options'] ?? 'format=auto,quality=85'); ?>"
                                placeholder="format=auto,quality=85"
                                <?php echo defined('R2MO_TRANSFORMATIONS_OPTIONS') ? 'disabled' : ''; ?>>
                            <p class="description">Comma-separated CF Transformation options. Common: <code>format=auto,quality=85</code> — auto-converts to WebP/AVIF based on browser. <a href="https://developers.cloudflare.com/images/transform-images/transform-via-url/" target="_blank">Full options reference</a>. <strong>Note:</strong> srcset entries automatically inject <code>width=N</code> on top of these defaults.</p>
                        </td>
                    </tr>
                </table>

                <p><button class="button button-primary" type="submit">Save Settings</button></p>
            </form>

            <?php if ($configured): ?>
                <h2>Bulk Migration (browser-driven)</h2>
                <p>Run migration from this page — no SSH/WP-CLI needed. Status table refreshes automatically.</p>
                <p>
                    <button type="button" id="r2mo-migrate-btn" class="button button-primary">Start Migration</button>
                    <button type="button" id="r2mo-stop-btn" class="button" style="display:none;">Stop</button>
                    <button type="button" id="r2mo-refresh-btn" class="button">Refresh Status</button>
                    <label style="margin-left:1em;">Batch size:
                        <input type="number" id="r2mo-batch" value="3" min="1" max="100" style="width:70px;">
                    </label>
                </p>
                <p class="description"><strong>Tip:</strong> if your site has many image variants (Divi/Imagify), use batch size 1-3 to stay under timeouts. Larger sites can use 10+. Migration is idempotent — interruptions are safe.</p>
                <div id="r2mo-progress-wrap" style="display:none; margin-top:1em;">
                    <div style="background:#eee; border-radius:3px; padding:2px; max-width:600px;">
                        <div id="r2mo-progress-bar" style="background:#2271b1; color:#fff; padding:6px 10px; border-radius:2px; width:0%; transition:width .3s;">0%</div>
                    </div>
                    <p id="r2mo-progress-text" style="margin-top:.5em;"></p>
                    <textarea id="r2mo-log" readonly style="width:100%; max-width:800px; height:200px; font-family:monospace; font-size:12px; margin-top:.5em;"></textarea>
                </div>

                <h2>Rollback</h2>
                <p>Strips offload meta from all attachments + disables URL rewriting. R2 files retained.</p>
                <p><button type="button" id="r2mo-rollback-btn" class="button button-secondary">Rollback All</button></p>

                <script>
                (function () {
                    const btnMigrate = document.getElementById('r2mo-migrate-btn');
                    const btnStop    = document.getElementById('r2mo-stop-btn');
                    const btnRoll    = document.getElementById('r2mo-rollback-btn');
                    const wrap       = document.getElementById('r2mo-progress-wrap');
                    const bar        = document.getElementById('r2mo-progress-bar');
                    const txt        = document.getElementById('r2mo-progress-text');
                    const log        = document.getElementById('r2mo-log');
                    const batchInput = document.getElementById('r2mo-batch');

                    let stopRequested = false;
                    let total = 0, processed = 0, uploaded = 0, failed = 0;
                    const nonce = '<?php echo esc_js(wp_create_nonce("r2mo_ajax")); ?>';

                    function appendLog(msg) {
                        log.value += msg + '\n';
                        log.scrollTop = log.scrollHeight;
                    }

                    function updateBar() {
                        if (total === 0) return;
                        const pct = Math.round((processed / total) * 100);
                        bar.style.width = pct + '%';
                        bar.textContent = pct + '%';
                        txt.textContent = `Processed ${processed}/${total} • Files uploaded: ${uploaded} • Failed: ${failed}`;
                    }

                    async function runBatch() {
                        const batch = Math.max(1, Math.min(100, parseInt(batchInput.value) || 10));
                        try {
                            const fd = new FormData();
                            fd.append('action', 'r2mo_migrate_batch');
                            fd.append('_ajax_nonce', nonce);
                            fd.append('batch', batch);
                            const r = await fetch(ajaxurl, { method: 'POST', body: fd, credentials: 'same-origin' });
                            if (!r.ok) throw new Error('HTTP ' + r.status);
                            const data = await r.json();
                            if (!data.success) throw new Error(data.data || 'unknown');
                            const d = data.data;
                            if (total === 0) total = d.total;
                            processed += d.processed;
                            uploaded  += d.uploaded;
                            failed    += d.failed;
                            if (d.errors && d.errors.length) {
                                d.errors.forEach(e => appendLog('  ⚠️ ' + e));
                            } else if (d.processed > 0) {
                                appendLog(`Batch: +${d.processed} attachments, +${d.uploaded} files uploaded`);
                            }
                            updateBar();
                            if (d.remaining > 0 && !stopRequested) {
                                setTimeout(runBatch, 500);
                            } else {
                                btnMigrate.disabled = false;
                                btnStop.style.display = 'none';
                                btnMigrate.textContent = 'Start Migration';
                                if (stopRequested) {
                                    appendLog('— Stopped by user —');
                                } else {
                                    appendLog(`✅ Migration complete. ${processed} attachments, ${uploaded} files uploaded, ${failed} failed.`);
                                }
                            }
                        } catch (e) {
                            appendLog('❌ Error: ' + e.message + ' — server may still be processing. Wait 30s, then reload page to see actual state.');
                            btnMigrate.disabled = false;
                            btnMigrate.textContent = 'Start Migration';
                            // Keep Stop button visible — user may want to abort retry attempts
                        }
                    }

                    btnMigrate.addEventListener('click', () => {
                        if (!confirm('Start migration? Files will be uploaded to R2.')) return;
                        stopRequested = false;
                        total = 0; processed = 0; uploaded = 0; failed = 0;
                        log.value = '';
                        appendLog('Starting migration…');
                        wrap.style.display = 'block';
                        btnMigrate.disabled = true;
                        btnMigrate.textContent = 'Migrating…';
                        btnStop.style.display = 'inline-block';
                        runBatch();
                    });

                    btnStop.addEventListener('click', () => {
                        stopRequested = true;
                        btnStop.disabled = true;
                        appendLog('Stopping after current batch…');
                    });

                    var btnRefresh = document.getElementById('r2mo-refresh-btn');
                    if (btnRefresh) {
                        btnRefresh.addEventListener('click', () => location.reload());
                    }

                    btnRoll.addEventListener('click', async () => {
                        if (!confirm('Strip ALL R2 offload meta and disable URL rewriting? (R2 files are retained, can re-migrate later.)')) return;
                        btnRoll.disabled = true;
                        btnRoll.textContent = 'Rolling back…';
                        try {
                            const fd = new FormData();
                            fd.append('action', 'r2mo_rollback');
                            fd.append('_ajax_nonce', nonce);
                            const r = await fetch(ajaxurl, { method: 'POST', body: fd, credentials: 'same-origin' });
                            const data = await r.json();
                            alert(data.success ? `Rollback OK: stripped ${data.data.count} meta entries.` : 'Rollback failed: ' + (data.data || 'unknown'));
                            location.reload();
                        } catch (e) {
                            alert('Rollback error: ' + e.message);
                        } finally {
                            btnRoll.disabled = false;
                            btnRoll.textContent = 'Rollback All';
                        }
                    });
                })();
                </script>
            <?php endif; ?>

            <h2>WP-CLI (alternative — for SSH access)</h2>
            <pre><code>wp r2mo status
wp r2mo migrate --batch=50
wp r2mo migrate --limit=10            # try a small batch first
wp r2mo verify --limit=20
wp r2mo rollback --yes                # strips meta + disables (R2 files retained)</code></pre>
        </div>
        <?php
    }

    /**
     * AJAX: process a single batch of attachments. Returns JSON progress.
     * Designed to be called repeatedly by the admin UI.
     */
    public function ajax_migrate_batch(): void
    {
        if (!current_user_can('manage_options')) {
            wp_send_json_error('insufficient_permissions', 403);
        }
        check_ajax_referer('r2mo_ajax');

        if (!$this->is_configured()) {
            wp_send_json_error('not_configured');
        }

        $batch = (int) ($_POST['batch'] ?? 10);
        $batch = max(1, min(100, $batch));

        global $wpdb;
        $total = (int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type='attachment'");

        $sql = $wpdb->prepare(
            "SELECT p.ID FROM {$wpdb->posts} p
             LEFT JOIN {$wpdb->postmeta} pm ON pm.post_id = p.ID AND pm.meta_key = '_r2mo_offloaded'
             WHERE p.post_type='attachment' AND (pm.meta_value IS NULL OR pm.meta_value != '1')
             ORDER BY p.ID ASC
             LIMIT %d",
            $batch
        );
        $ids = array_map('intval', $wpdb->get_col($sql));

        $processed = 0;
        $uploaded = 0;
        $failed = 0;
        $errors = [];

        @set_time_limit(300);

        foreach ($ids as $id) {
            $r = $this->migrate_one_attachment($id);
            $processed++;
            $uploaded += $r['uploaded'];
            $failed += $r['failed'];
            if (!$r['success']) {
                $errors[] = "#{$id}: " . $r['error'];
            }
        }

        $remaining = (int) $wpdb->get_var(
            "SELECT COUNT(*) FROM {$wpdb->posts} p
             LEFT JOIN {$wpdb->postmeta} pm ON pm.post_id = p.ID AND pm.meta_key = '_r2mo_offloaded'
             WHERE p.post_type='attachment' AND (pm.meta_value IS NULL OR pm.meta_value != '1')"
        );

        wp_send_json_success([
            'total' => $total,
            'processed' => $processed,
            'uploaded' => $uploaded,
            'failed' => $failed,
            'remaining' => $remaining,
            'errors' => $errors,
        ]);
    }

    /**
     * Migrate a single attachment. Returns success/failed counts.
     */
    private function migrate_one_attachment(int $id): array
    {
        $file = get_attached_file($id);
        if (!$file || !file_exists($file)) {
            return ['success' => false, 'uploaded' => 0, 'failed' => 1, 'error' => 'file_missing'];
        }

        $upload_dir = wp_upload_dir();
        $base_dir = trailingslashit($upload_dir['basedir']);
        $original_key = ltrim(str_replace($base_dir, '', $file), '/');
        $mime = get_post_mime_type($id) ?: 'application/octet-stream';

        $r = $this->r2->put_object($original_key, $file, $mime);
        if (!$r['success']) {
            return ['success' => false, 'uploaded' => 0, 'failed' => 1, 'error' => 'original: ' . ($r['error'] ?? 'unknown')];
        }

        $uploaded = 1;
        $failed = 0;
        $failed_variants = [];

        $metadata = wp_get_attachment_metadata($id);
        if (is_array($metadata) && !empty($metadata['sizes'])) {
            $original_dir = trailingslashit(dirname($file));
            $relative_dir = trailingslashit(dirname($original_key));
            foreach ($metadata['sizes'] as $size_data) {
                $variant_filename = $size_data['file'] ?? null;
                if (!$variant_filename) continue;
                $variant_path = $original_dir . $variant_filename;
                if (!file_exists($variant_path)) continue;

                $variant_key = ltrim($relative_dir, '/') . $variant_filename;
                $variant_mime = ($size_data['mime-type'] ?? '')
                    ?: (wp_check_filetype($variant_filename)['type'] ?? '')
                    ?: $mime;

                $rv = $this->r2->put_object($variant_key, $variant_path, $variant_mime);
                if ($rv['success']) {
                    $uploaded++;
                } else {
                    $failed++;
                    $failed_variants[] = $variant_filename;
                }
            }
        }

        update_post_meta($id, '_r2mo_offloaded', '1');
        update_post_meta($id, '_r2mo_key', $original_key);
        update_post_meta($id, '_r2mo_url', $this->config['public_url'] . '/' . $original_key);
        update_post_meta($id, '_r2mo_timestamp', time());
        if (!empty($failed_variants)) {
            update_post_meta($id, '_r2mo_failed_variants', $failed_variants);
        }

        return ['success' => true, 'uploaded' => $uploaded, 'failed' => $failed, 'error' => null];
    }

    /**
     * AJAX: rollback all offload meta + disable.
     */
    public function ajax_rollback(): void
    {
        if (!current_user_can('manage_options')) {
            wp_send_json_error('insufficient_permissions', 403);
        }
        check_ajax_referer('r2mo_ajax');

        global $wpdb;
        $count = (int) $wpdb->query(
            "DELETE FROM {$wpdb->postmeta}
             WHERE meta_key IN ('_r2mo_offloaded','_r2mo_key','_r2mo_url','_r2mo_timestamp','_r2mo_failed_variants')"
        );
        update_option('r2mo_enabled', '0');
        wp_send_json_success(['count' => $count]);
    }

    public function handle_save(): void
    {
        if (!current_user_can('manage_options')) wp_die('Insufficient permissions');
        check_admin_referer('r2mo_save');

        $opts = get_option('r2mo_settings', []);
        // Only update fields not locked by wp-config constants
        $fields_via_post = ['account_id', 'access_key_id', 'secret_access_key', 'bucket', 'public_url'];
        foreach ($fields_via_post as $f) {
            $constant = 'R2MO_' . strtoupper($f);
            if (defined($constant)) continue;
            if (isset($_POST[$f])) {
                $val = $_POST[$f];
                if ($f === 'public_url') $val = esc_url_raw($val);
                else $val = sanitize_text_field($val);
                $opts[$f] = $val;
            }
        }

        // v0.2: Transformations settings
        if (!defined('R2MO_ENABLE_TRANSFORMATIONS')) {
            $opts['enable_transformations'] = !empty($_POST['enable_transformations']);
        }
        if (!defined('R2MO_TRANSFORMATIONS_OPTIONS') && isset($_POST['transformations_options'])) {
            // Sanitize: allow alphanumeric, comma, equals, dash, period, underscore, semicolon
            $tx = sanitize_text_field($_POST['transformations_options']);
            $tx = preg_replace('/[^A-Za-z0-9_,=\-\.:;]/', '', $tx);
            $opts['transformations_options'] = $tx ?: 'format=auto,quality=85';
        }

        update_option('r2mo_settings', $opts);
        update_option('r2mo_enabled', !empty($_POST['enabled']) ? '1' : '0');

        wp_safe_redirect(add_query_arg(['page' => 'r2-media-offload', 'saved' => '1'], admin_url('admin.php')));
        exit;
    }

    public function handle_test(): void
    {
        if (!current_user_can('manage_options')) wp_die('Insufficient permissions');
        check_admin_referer('r2mo_test');

        if (!$this->is_configured()) {
            wp_safe_redirect(add_query_arg(['page' => 'r2-media-offload', 'test_result' => 'fail', 'err' => urlencode('Not configured')], admin_url('admin.php')));
            exit;
        }

        // Test by listing the bucket (HEAD) — minimal cost, no upload
        $result = $this->r2->test_connection();
        $args = ['page' => 'r2-media-offload', 'test_result' => $result['success'] ? 'ok' : 'fail'];
        if (!$result['success']) $args['err'] = urlencode($result['error']);
        wp_safe_redirect(add_query_arg($args, admin_url('admin.php')));
        exit;
    }
}

add_action('plugins_loaded', [Plugin::class, 'instance']);

register_activation_hook(__FILE__, function () {
    add_option('r2mo_enabled', '0');
    add_option('r2mo_settings', []);
});

register_deactivation_hook(__FILE__, function () {
    update_option('r2mo_enabled', '0');
});
