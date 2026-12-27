// Minimal non-breaking Thunderbird user.js (verified on Thunderbird 162)
// Preserves IMAP/SMTP accounts, OpenPGP, and auto-updates.

// 1. Telemetry and crash reporting
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.usage.uploadEnabled", false);
user_pref("toolkit.telemetry.unified", false);
user_pref("toolkit.telemetry.archive.enabled", false);
user_pref("toolkit.telemetry.server", "data:,");
user_pref("toolkit.telemetry.newProfilePing.enabled", false);
user_pref("toolkit.telemetry.shutdownPingSender.enabled", false);
user_pref("toolkit.telemetry.updatePing.enabled", false);
user_pref("toolkit.telemetry.bhrPing.enabled", false);
user_pref("toolkit.telemetry.firstShutdownPing.enabled", false);
user_pref("breakpad.reportURL", "");

// 2. Privacy and UI defaults
user_pref("mailnews.message_display.disable_remote_image", true);
user_pref("mail.pane_config.dynamic", 2);
user_pref("mail.appearance.accentColor", "purple");
user_pref("mail.shell.checkDefaultClient", false);
user_pref("mailnews.start_page.enabled", false);

// 3. Server-side filters can deliver mail outside the Inbox.
user_pref("mail.server.default.check_all_folders_for_new", true);
user_pref("mail.server.default.check_time", 2);
user_pref("mail.server.default.use_idle", true);
