<?php
/**
 * Fires when the plugin is deleted via wp-admin (Plugins → Delete).
 *
 * Cleans up:
 *   - Plugin options (r2mo_settings, r2mo_enabled)
 *   - Attachment meta (_r2mo_offloaded, _r2mo_key, _r2mo_url, _r2mo_timestamp)
 *
 * Does NOT delete:
 *   - R2 stored files (manage via Cloudflare dashboard or API)
 *   - WP media library files (those are separate)
 */

if (!defined('WP_UNINSTALL_PLUGIN')) exit;

delete_option('r2mo_settings');
delete_option('r2mo_enabled');

global $wpdb;
$wpdb->query(
    "DELETE FROM {$wpdb->postmeta}
     WHERE meta_key IN ('_r2mo_offloaded', '_r2mo_key', '_r2mo_url', '_r2mo_timestamp', '_r2mo_failed_variants')"
);
