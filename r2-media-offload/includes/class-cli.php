<?php
namespace R2MediaOffload;

if (!defined('ABSPATH')) exit;
if (!defined('WP_CLI') || !WP_CLI) return;

/**
 * WP-CLI commands for r2-media-offload.
 *
 *   wp r2mo status
 *   wp r2mo migrate [--batch=50] [--limit=N] [--dry-run]
 *   wp r2mo verify [--limit=20]
 *   wp r2mo rollback --yes
 *   wp r2mo enable
 *   wp r2mo disable
 */
class CLI
{
    public static function register(): void
    {
        \WP_CLI::add_command('r2mo', __CLASS__);
    }

    /**
     * Show migration status.
     */
    public function status($args, $assoc): void
    {
        $plugin = Plugin::instance();
        if (!$plugin->is_configured()) {
            \WP_CLI::error('Not configured. Set credentials via wp-admin or wp-config.php constants.');
            return;
        }

        $config = $plugin->get_config();
        global $wpdb;
        $total = (int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type='attachment'");
        $offloaded = (int) $wpdb->get_var(
            "SELECT COUNT(DISTINCT post_id) FROM {$wpdb->postmeta} WHERE meta_key='_r2mo_offloaded' AND meta_value='1'"
        );

        \WP_CLI::log('R2 Media Offload status: ' . ($plugin->is_enabled() ? 'ENABLED' : 'DISABLED'));
        \WP_CLI::log('  Bucket:    ' . $config['bucket']);
        \WP_CLI::log('  Public:    ' . $config['public_url']);
        \WP_CLI::log('  Total:     ' . $total . ' attachments');
        \WP_CLI::log('  Offloaded: ' . $offloaded);
        \WP_CLI::log('  Remaining: ' . max(0, $total - $offloaded));
    }

    /**
     * Bulk-migrate existing attachments to R2.
     *
     * ## OPTIONS
     *
     * [--batch=<n>]
     * : Attachments per batch (default 50).
     *
     * [--limit=<n>]
     * : Stop after N attachments.
     *
     * [--dry-run]
     * : Print what would happen, don't upload.
     */
    public function migrate($args, $assoc): void
    {
        $plugin = Plugin::instance();
        if (!$plugin->is_configured()) {
            \WP_CLI::error('Not configured.');
            return;
        }

        $batch = (int) ($assoc['batch'] ?? 50);
        $limit = isset($assoc['limit']) ? (int) $assoc['limit'] : PHP_INT_MAX;
        $dry_run = isset($assoc['dry-run']);

        global $wpdb;
        $total = (int) $wpdb->get_var("SELECT COUNT(*) FROM {$wpdb->posts} WHERE post_type='attachment'");
        $remaining = (int) $wpdb->get_var(
            "SELECT COUNT(*) FROM {$wpdb->posts} p
             LEFT JOIN {$wpdb->postmeta} pm
               ON pm.post_id = p.ID AND pm.meta_key = '_r2mo_offloaded'
             WHERE p.post_type='attachment' AND (pm.meta_value IS NULL OR pm.meta_value != '1')"
        );

        \WP_CLI::log('Total attachments: ' . $total);
        \WP_CLI::log('Already offloaded: ' . ($total - $remaining));
        \WP_CLI::log('Will migrate up to: ' . min($limit, $remaining));

        $progress = \WP_CLI\Utils\make_progress_bar('Offloading', min($limit, $remaining));
        $processed = 0;
        $files_uploaded = 0;
        $files_failed = 0;
        $attachments_failed = 0;

        while ($processed < $limit) {
            $take = min($batch, $limit - $processed);
            $sql = $wpdb->prepare(
                "SELECT p.ID FROM {$wpdb->posts} p
                 LEFT JOIN {$wpdb->postmeta} pm
                   ON pm.post_id = p.ID AND pm.meta_key = '_r2mo_offloaded'
                 WHERE p.post_type='attachment' AND (pm.meta_value IS NULL OR pm.meta_value != '1')
                 ORDER BY p.ID ASC
                 LIMIT %d",
                $take
            );
            $ids = array_map('intval', $wpdb->get_col($sql));
            if (empty($ids)) break;

            foreach ($ids as $id) {
                if ($dry_run) {
                    $file = get_attached_file($id);
                    \WP_CLI::log('  [dry-run] would migrate #' . $id . ': ' . $file);
                    $processed++;
                    $progress->tick();
                    if ($processed >= $limit) break;
                    continue;
                }

                $r = $this->migrate_attachment($plugin, $id);
                $files_uploaded += $r['uploaded'];
                $files_failed += $r['failed'];
                if (!$r['success']) {
                    $attachments_failed++;
                    \WP_CLI::warning('#' . $id . ' failed: ' . $r['error']);
                }
                $processed++;
                $progress->tick();
                if ($processed >= $limit) break;
            }
        }

        $progress->finish();
        \WP_CLI::success(sprintf(
            'Done. Attachments: %d processed, %d failed. Files: %d uploaded, %d failed.',
            $processed, $attachments_failed, $files_uploaded, $files_failed
        ));
    }

    /**
     * Migrate one attachment + all its variants.
     *
     * v0.1.1: tracks failed variants in `_r2mo_failed_variants` meta so the rewriter
     * can serve them locally instead of returning 404 from R2 (Bug #1).
     */
    private function migrate_attachment(Plugin $plugin, int $id): array
    {
        $file = get_attached_file($id);
        if (!$file || !file_exists($file)) {
            return ['success' => false, 'uploaded' => 0, 'failed' => 1, 'error' => 'file_missing'];
        }

        $upload_dir = wp_upload_dir();
        $base_dir = trailingslashit($upload_dir['basedir']);
        $original_key = ltrim(str_replace($base_dir, '', $file), '/');
        $mime = get_post_mime_type($id) ?: 'application/octet-stream';

        $uploaded = 0;
        $failed = 0;
        $failed_variants = [];

        // 1. Upload original — MUST succeed
        $r = $plugin->r2->put_object($original_key, $file, $mime);
        if (!$r['success']) {
            return ['success' => false, 'uploaded' => 0, 'failed' => 1, 'error' => 'original: ' . ($r['error'] ?? 'unknown')];
        }
        $uploaded++;

        // 2. Upload variants — track failures, don't abort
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
                // Bug #2 fix: elvis operator handles empty-string fallback
                $variant_mime = ($size_data['mime-type'] ?? '')
                    ?: (wp_check_filetype($variant_filename)['type'] ?? '')
                    ?: $mime;

                $rv = $plugin->r2->put_object($variant_key, $variant_path, $variant_mime);
                if ($rv['success']) {
                    $uploaded++;
                } else {
                    $failed++;
                    $failed_variants[] = $variant_filename;
                }
            }
        }

        // 3. Mark offloaded — original is up, variants tracked separately
        update_post_meta($id, '_r2mo_offloaded', '1');
        update_post_meta($id, '_r2mo_key', $original_key);
        update_post_meta($id, '_r2mo_url', $plugin->get_config()['public_url'] . '/' . $original_key);
        update_post_meta($id, '_r2mo_timestamp', time());

        if (!empty($failed_variants)) {
            update_post_meta($id, '_r2mo_failed_variants', $failed_variants);
        } else {
            delete_post_meta($id, '_r2mo_failed_variants');
        }

        return ['success' => true, 'uploaded' => $uploaded, 'failed' => $failed, 'failed_variants' => $failed_variants, 'error' => null];
    }

    /**
     * HEAD-check most-recent migrations against R2.
     *
     * ## OPTIONS
     *
     * [--limit=<n>]
     * : How many recent attachments to verify (default 20).
     */
    public function verify($args, $assoc): void
    {
        $plugin = Plugin::instance();
        if (!$plugin->is_configured()) {
            \WP_CLI::error('Not configured.');
            return;
        }

        $limit = (int) ($assoc['limit'] ?? 20);
        global $wpdb;
        $rows = $wpdb->get_results($wpdb->prepare(
            "SELECT post_id, meta_value AS r2_key
             FROM {$wpdb->postmeta}
             WHERE meta_key='_r2mo_key'
             ORDER BY post_id DESC
             LIMIT %d",
            $limit
        ));

        $ok = 0;
        $bad = 0;
        foreach ($rows as $row) {
            if ($plugin->r2->exists($row->r2_key)) {
                $ok++;
            } else {
                $bad++;
                \WP_CLI::warning('#' . $row->post_id . ' missing from R2: ' . $row->r2_key);
            }
        }
        \WP_CLI::log("Verified $limit: $ok ok, $bad missing");
    }

    /**
     * Rollback — strip offload meta + disable URL rewriting.
     * R2 storage is NOT deleted. Originals are still on local disk (mirror mode).
     *
     * ## OPTIONS
     *
     * [--yes]
     * : Skip confirmation prompt (required for automation).
     */
    public function rollback($args, $assoc): void
    {
        if (empty($assoc['yes'])) {
            \WP_CLI::confirm('Strip _r2mo_* meta + disable plugin? Site reverts to local serving (R2 copies retained).');
        }
        $plugin = Plugin::instance();

        global $wpdb;
        $count = (int) $wpdb->query(
            "DELETE FROM {$wpdb->postmeta}
             WHERE meta_key IN ('_r2mo_offloaded','_r2mo_key','_r2mo_url','_r2mo_timestamp','_r2mo_failed_variants')"
        );
        update_option('r2mo_enabled', '0');
        \WP_CLI::success("Stripped $count meta entries. URL rewriting disabled.");
    }

    public function enable($args, $assoc): void
    {
        $plugin = Plugin::instance();
        if (!$plugin->is_configured()) {
            \WP_CLI::error('Cannot enable — not configured.');
            return;
        }
        update_option('r2mo_enabled', '1');
        \WP_CLI::success('URL rewriting ENABLED.');
    }

    public function disable($args, $assoc): void
    {
        update_option('r2mo_enabled', '0');
        \WP_CLI::success('URL rewriting DISABLED (offload meta retained — re-enable any time).');
    }
}

CLI::register();
