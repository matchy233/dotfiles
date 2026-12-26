// Minimal non-breaking Firefox user.js (verified on Firefox 162, merged with safe Betterfox entries)
// Preserves Cookies, Sync, DRM, WebGL, timezone, Tailscale DNS, and auto-updates.

// 1. Telemetry, studies, and crash reporting
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("datareporting.usage.uploadEnabled", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("toolkit.telemetry.unified", false);
user_pref("toolkit.telemetry.archive.enabled", false);
user_pref("toolkit.telemetry.server", "data:,");
user_pref("toolkit.telemetry.newProfilePing.enabled", false);
user_pref("toolkit.telemetry.shutdownPingSender.enabled", false);
user_pref("toolkit.telemetry.updatePing.enabled", false);
user_pref("toolkit.telemetry.bhrPing.enabled", false);
user_pref("toolkit.telemetry.firstShutdownPing.enabled", false);
user_pref("app.shield.optoutstudies.enabled", false);
user_pref("app.normandy.enabled", false);
user_pref("app.normandy.api_url", "");
user_pref("nimbus.rollouts.enabled", false);
user_pref("breakpad.reportURL", "");
user_pref("browser.tabs.crashReporting.sendReport", false);
user_pref("browser.crashReports.unsubmittedCheck.enabled", false);
user_pref("browser.crashReports.unsubmittedCheck.autoSubmit2", false);

// 2. Privacy and security (Betterfox Securefox safe subset + PPA)
user_pref("dom.private-attribution.submission.enabled", false);
user_pref("browser.contentblocking.category", "strict");
user_pref("privacy.globalprivacycontrol.enabled", true);
user_pref("dom.security.https_only_mode", true);
user_pref("dom.security.https_only_mode_error_page_user_suggestions", true);
user_pref("network.http.referer.XOriginTrimmingPolicy", 2);
user_pref("security.ssl.treat_unsafe_negotiation_as_broken", true);
user_pref("security.tls.enable_0rtt_data", false);
user_pref("browser.safebrowsing.downloads.remote.enabled", false);
user_pref("pdfjs.enableScripting", false);
user_pref("network.IDN_show_punycode", true);
user_pref("browser.download.start_downloads_in_tmp_dir", true);
user_pref("network.auth.subresource-http-auth-allow", 1);

// 3. Disable built-in AI / ML features
user_pref("browser.ai.control.default", "blocked");
user_pref("browser.ml.enable", false);
user_pref("browser.ml.chat.enabled", false);
user_pref("browser.ml.chat.sidebar", false);
user_pref("browser.ml.chat.shortcuts", false);
user_pref("browser.ml.chat.menu", false);
user_pref("browser.ml.linkPreview.enabled", false);
user_pref("browser.tabs.groups.smart.enabled", false);

// 4. Disable built-in password manager and form autofill (yield to 1Password)
user_pref("signon.rememberSignons", false);
user_pref("signon.autofillForms", false);
user_pref("signon.generation.enabled", false);
user_pref("signon.formlessCapture.enabled", false);
user_pref("signon.privateBrowsingCapture.enabled", false);
user_pref("extensions.formautofill.addresses.enabled", false);
user_pref("extensions.formautofill.creditCards.enabled", false);

// 5. Clean New Tab, URL bar, recommendations, and UI (Betterfox Peskyfox safe subset)
user_pref("extensions.pocket.enabled", false);
user_pref("browser.newtabpage.activity-stream.feeds.section.topstories", false);
user_pref("browser.newtabpage.activity-stream.showSponsored", false);
user_pref("browser.newtabpage.activity-stream.showSponsoredTopSites", false);
user_pref("browser.newtabpage.activity-stream.showSponsoredCheckboxes", false);
user_pref("browser.newtabpage.activity-stream.default.sites", "");
user_pref("extensions.htmlaboutaddons.recommendations.enabled", false);
user_pref("browser.discovery.enabled", false);
user_pref("browser.preferences.moreFromMozilla", false);
user_pref("browser.newtabpage.activity-stream.asrouter.userprefs.cfr.addons", false);
user_pref("browser.newtabpage.activity-stream.asrouter.userprefs.cfr.features", false);
user_pref("browser.uitour.enabled", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.urlbar.quicksuggest.enabled", false);
user_pref("browser.urlbar.suggest.engines", false);
user_pref("browser.urlbar.trending.featureGate", false);
user_pref("browser.download.open_pdf_attachments_inline", true);
user_pref("findbar.highlightAll", true);
user_pref("browser.bookmarks.openInTabClosesMenu", false);
user_pref("full-screen-api.transition-duration.enter", "0 0");
user_pref("full-screen-api.transition-duration.leave", "0 0");

// 6. Native profile switcher and profile-scoped extension auto-enable
user_pref("browser.profiles.enabled", true);
user_pref("extensions.autoDisableScopes", 14);

// 7. Disable built-in Firefox VPN (IP Protection) button and VPN promos
user_pref("browser.ipProtection.enabled", false);
user_pref("browser.ipProtection.optedOut", true);
user_pref("browser.ipProtection.blockIPProtectionCallouts", true);
user_pref("browser.vpn_promo.enabled", false);
user_pref("browser.contentblocking.report.hide_vpn_banner", true);
user_pref("identity.fxaccounts.toolbar.pxiToolbarEnabled.vpnEnabled", false);

// 8. Sync sidebar layout and enabled tools/extensions via Firefox Sync
user_pref("services.sync.prefs.sync.sidebar.main.tools", true);
user_pref("services.sync.prefs.sync.sidebar.verticalTabs", true);
user_pref("services.sync.prefs.sync.sidebar.position_start", true);
user_pref("services.sync.prefs.sync.sidebar.visibility", true);
user_pref("services.sync.prefs.sync.sidebar.expandOnHover", true);
user_pref("services.sync.prefs.sync.sidebar.revamp", true);

// 9. Use Sarasa UI/Mono for sans/mono and Charter/Source Han Serif SC for serif; enable userContent.css
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true);
user_pref("font.name.sans-serif.x-western", "Sarasa UI SC");
user_pref("font.name.sans-serif.x-unicode", "Sarasa UI SC");
user_pref("font.name.sans-serif.zh-CN", "Sarasa UI SC");
user_pref("font.name.sans-serif.zh-TW", "Sarasa UI TC");
user_pref("font.name.sans-serif.zh-HK", "Sarasa UI HC");
user_pref("font.name.sans-serif.ja", "Sarasa UI J");
user_pref("font.name.sans-serif.ko", "Sarasa UI K");
user_pref("font.name.monospace.x-western", "Sarasa Mono SC");
user_pref("font.name.monospace.x-unicode", "Sarasa Mono SC");
user_pref("font.name.monospace.zh-CN", "Sarasa Mono SC");
user_pref("font.name.monospace.zh-TW", "Sarasa Mono TC");
user_pref("font.name.monospace.zh-HK", "Sarasa Mono HC");
user_pref("font.name.monospace.ja", "Sarasa Mono J");
user_pref("font.name.monospace.ko", "Sarasa Mono K");
user_pref("font.name-list.sans-serif.x-western", "Sarasa UI SC, Sarasa UI TC, Sarasa UI HC, Sarasa UI J, Sarasa UI K");
user_pref("font.name-list.sans-serif.x-unicode", "Sarasa UI SC, Sarasa UI TC, Sarasa UI HC, Sarasa UI J, Sarasa UI K");
user_pref("font.name-list.sans-serif.zh-CN", "Sarasa UI SC, Sarasa UI TC, Sarasa UI HC, Sarasa UI J, Sarasa UI K");
user_pref("font.name-list.sans-serif.zh-TW", "Sarasa UI TC, Sarasa UI HC, Sarasa UI SC, Sarasa UI J, Sarasa UI K");
user_pref("font.name-list.sans-serif.zh-HK", "Sarasa UI HC, Sarasa UI TC, Sarasa UI SC, Sarasa UI J, Sarasa UI K");
user_pref("font.name-list.sans-serif.ja", "Sarasa UI J, Sarasa UI SC, Sarasa UI TC, Sarasa UI K");
user_pref("font.name-list.sans-serif.ko", "Sarasa UI K, Sarasa UI SC, Sarasa UI TC, Sarasa UI J");
user_pref("font.name-list.monospace.x-western", "Sarasa Mono SC, Sarasa Mono TC, Sarasa Mono HC, Sarasa Mono J, Sarasa Mono K");
user_pref("font.name-list.monospace.x-unicode", "Sarasa Mono SC, Sarasa Mono TC, Sarasa Mono HC, Sarasa Mono J, Sarasa Mono K");
user_pref("font.name-list.monospace.zh-CN", "Sarasa Mono SC, Sarasa Mono TC, Sarasa Mono HC, Sarasa Mono J, Sarasa Mono K");
user_pref("font.name-list.monospace.zh-TW", "Sarasa Mono TC, Sarasa Mono HC, Sarasa Mono SC, Sarasa Mono J, Sarasa Mono K");
user_pref("font.name-list.monospace.zh-HK", "Sarasa Mono HC, Sarasa Mono TC, Sarasa Mono SC, Sarasa Mono J, Sarasa Mono K");
user_pref("font.name-list.monospace.ja", "Sarasa Mono J, Sarasa Mono SC, Sarasa Mono TC, Sarasa Mono K");
user_pref("font.name-list.monospace.ko", "Sarasa Mono K, Sarasa Mono SC, Sarasa Mono TC, Sarasa Mono J");
user_pref("font.name.serif.x-western", "Charter");
user_pref("font.name.serif.x-unicode", "Charter");
user_pref("font.name.serif.zh-CN", "Source Han Serif SC");
user_pref("font.name-list.serif.x-western", "Charter, Source Han Serif SC");
user_pref("font.name-list.serif.x-unicode", "Charter, Source Han Serif SC");
user_pref("font.name-list.serif.zh-CN", "Source Han Serif SC, Charter");
