import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/dot_local/bin/executable_sync-clash-verge.py"
sync = load_script(SCRIPT)


def server(name: str, number: int, load: int = 2, online: bool = True) -> dict:
    return {
        "country": name[:2],
        "name": name,
        "city": "Example",
        "load": load,
        "endpoints": [
            {
                "entry_ip": f"100.64.0.{number}",
                "public_key": "example",
                "online": online,
            }
        ],
    }


class ProxyTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.config = self.home / ".config/proxy"
        self.config.mkdir(parents=True)
        self.verge = self.home / "Clash Verge"
        self.profiles = self.verge / "profiles"
        self.profiles.mkdir(parents=True)
        self.registry = self.verge / "profiles.yaml"
        self.profile = self.profiles / "personal_proxy.yaml"
        self.provider = self.profiles / "proton_wg_provider.yaml"

    def generate(self) -> str:
        sync.sync_profile(self.home, self.verge, top_n=2)
        return self.profile.read_text(encoding="utf-8")

    def test_personal_profile_can_run_without_campus_or_proton(self) -> None:
        profile = self.generate()
        self.assertIn("MATCH,DIRECT", profile)
        self.assertNotIn("password:", profile)
        self.assertNotIn("proxy-providers:", profile)
        self.assertFalse((self.home / ".config/campus-vpn").exists())
        registry = self.registry.read_text(encoding="utf-8")
        self.assertIn("current: personal_proxy", registry)
        self.assertIn("name: Personal Proxy", registry)
        self.assertEqual(profile, self.generate())
        self.assertEqual(self.registry.read_text().count("uid: personal_proxy"), 1)

    def test_migration_preserves_other_profiles_and_campus_authentication(self) -> None:
        other = "- uid: other\n  type: local\n  name: Example\n  file: other.yaml\n"
        self.registry.write_text(
            "current: campus_vpn_local\nitems:\n- uid: campus_vpn_local\n"
            "  name: Campus VPN\n  file: campus_vpn_local.yaml\n" + other
        )
        self.verge.joinpath("verge.yaml").write_text("enable_system_proxy: false\n")
        (self.config / "rules.yaml").write_text(
            "# Routing\n\ngateways:\n  - gateway.example\ncmu-port: 10001\neth-port: 10002\n"
            "cmu:\n  - DOMAIN,one.example\neth:\n  - IP-CIDR,100.64.0.0/24,no-resolve\n"
        )
        with self.assertRaises(RuntimeError):
            self.generate()
        self.assertFalse(self.profile.exists())
        token = self.home / ".campus-vpn/proxy-token"
        token.parent.mkdir()
        token.write_text("example-token-16")
        profile = self.generate()
        self.assertIn("DOMAIN-SUFFIX,gateway.example,DIRECT", profile)
        self.assertIn("DOMAIN,one.example,CMU", profile)
        self.assertIn("IP-CIDR,100.64.0.0/24,ETH,no-resolve", profile)
        self.assertIn("port: 10001", profile)
        self.assertIn("port: 10002", profile)
        self.assertEqual(profile.count("password: example-token-16"), 2)
        self.assertIn("MATCH,DIRECT", profile)
        registry = self.registry.read_text()
        self.assertIn(other, registry)
        self.assertNotIn("campus_vpn_local", registry)
        settings = (self.verge / "verge.yaml").read_text()
        self.assertIn("enable_system_proxy: false", settings)
        separator = ";" if os.name == "nt" else ","
        self.assertIn(f"*.ts.net{separator}gateway.example{separator}", settings)
        self.assertNotIn("gateway.example", SCRIPT.read_text())
        unquoted = settings.replace("'", "")
        (self.verge / "verge.yaml").write_text(unquoted)
        self.generate()
        self.assertEqual((self.verge / "verge.yaml").read_text(), unquoted)

    def test_proton_nodes_and_routing_with_and_without_china(self) -> None:
        (self.config / "proton.conf").write_text(
            "[Interface]\nPrivateKey = example\nAddress = 100.64.0.6/32\n"
            "DNS = 100.64.0.7\n\n# DNS = unused\n[Peer]\nEndpoint = 100.64.0.8:20000\n"
        )
        (self.config / "rules.yaml").write_text("proton:\n  - DOMAIN,custom.example\n")
        servers = [
            dict(server("IS-CH#1", 1), features=["SecureCore"]),
            server("CH#1", 2, online=False),
            server("CH#2", 3),
            server("CH#3", 3, load=3),
            server("CH#4", 4, load=1),
            server("CH#5", 5, load=4),
            server("UK#1", 6),
        ]
        nodes = self.config / "proton-servers.json"
        nodes.write_text(json.dumps(servers))
        first = self.generate()
        self.assertIn("path: ./profiles/proton_wg_provider.yaml", first)
        self.assertIn("health-check:\n      enable: false", first)
        self.assertIn(
            "name: Default\n    type: select\n    proxies:\n      - DIRECT", first
        )
        self.assertIn("name: All-Proton", first)
        self.assertIn("rules:\n  - RULE-SET,proton-ch,CH\n", first)
        swiss = first.split("  - name: CH\n")[1].split("  - name: ")[0]
        self.assertIn("    empty-fallback: REJECT\n", swiss)
        self.assertIn('filter: "^🇨🇭 CH', swiss)
        self.assertNotIn("DIRECT", swiss)
        self.assertNotIn("name: US", first)
        self.assertNotIn("name: CN", first)
        self.assertNotIn("GEOIP,CN", first)
        self.assertIn("IP-CIDR,192.168.0.0/16,DIRECT,no-resolve", first)
        self.assertTrue(
            first.endswith("  - DOMAIN,custom.example,Proton\n  - MATCH,Default\n")
        )
        provider = self.provider.read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r'- name: "([^"]+)"', provider),
            [
                "🇨🇭 CH#4 (Example)",
                "🇨🇭 CH#2 (Example)",
                "🇬🇧 UK#1 (Example)",
            ],
        )
        for field in (
            "type: wireguard",
            'private-key: "example"',
            'public-key: "example"',
            'ip: "100.64.0.6"',
            'dns: ["100.64.0.7"]',
            "port: 20000",
            "mtu: 1280",
            "udp: true",
            "remote-dns-resolve: true",
        ):
            self.assertEqual(provider.count(field), 3)
        self.assertNotIn("private-key", first)
        if os.name != "nt":
            for path in (self.profile, self.provider):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        nodes.write_text(json.dumps([*servers, server("CN#1", 7)]))
        second = self.generate()
        self.assertIn("name: CN\n    type: select\n    use:\n      - proton", second)
        self.assertIn('filter: "^🇨🇳 CN', second)
        self.assertIn("rules:\n  - RULE-SET,proton-ch,CH\n", second)
        self.assertTrue(
            second.endswith(
                "  - DOMAIN,custom.example,Proton\n  - GEOSITE,cn,CN\n"
                "  - GEOIP,CN,CN\n  - MATCH,Default\n"
            )
        )

        nodes.write_text(json.dumps([server("CN#1", 7)]))
        third = self.generate()
        self.assertNotIn("name: CH", third)
        self.assertIn("rules:\n  - RULE-SET,proton-ch,REJECT\n", third)
        self.assertIn("DOMAIN,custom.example,Proton", third)

    def test_domain_routes_keep_transocks_separate_from_proton(self) -> None:
        (self.config / "rules.yaml").write_text(
            "transocks:\n  - social.example\n  - images.example\n"
            "cn:\n  - DOMAIN-SUFFIX,cn\n"
        )
        (self.config / "proton.conf").write_text("[Interface]\nPrivateKey = example\n")
        (self.config / "proton-servers.json").write_text(
            json.dumps([server("CN#1", 1)])
        )
        missing = self.generate()
        self.assertIn("DOMAIN-SUFFIX,social.example,REJECT", missing)
        self.assertNotIn("GEOSITE,cn", missing)
        self.assertNotIn("GEOIP,CN", missing)
        provider = self.profiles / "transocks.yaml"
        provider.write_text("proxies: []\n")
        profile = self.generate()
        self.assertEqual(profile.count("proxy-providers:"), 1)
        self.assertIn("path: ./profiles/transocks.yaml", profile)
        self.assertIn("      - transocks\n    empty-fallback: REJECT", profile)
        for domain in ("social.example", "images.example"):
            suffix = f"DOMAIN-SUFFIX,{domain}"
            block = f"AND,((NETWORK,UDP),({suffix})),REJECT"
            self.assertLess(profile.index(block), profile.index(suffix + ",Transocks"))
        self.assertTrue(
            profile.endswith("  - DOMAIN-SUFFIX,cn,CN\n  - MATCH,Default\n")
        )
        self.assertNotIn("GEOIP,CN", profile)
        self.assertEqual(provider.read_text(), "proxies: []\n")
        (self.config / "proton-servers.json").unlink()
        offline = self.generate()
        self.assertIn("DOMAIN-SUFFIX,social.example,Transocks", offline)
        self.assertIn("DOMAIN-SUFFIX,cn,REJECT", offline)
        self.assertTrue(offline.endswith("MATCH,DIRECT\n"))

    def test_cannot_replace_unrecognized_registry_or_misroute_campus_traffic(
        self,
    ) -> None:
        self.registry.write_text("current: other\n")
        with self.assertRaises(ValueError):
            self.generate()
        self.assertEqual(self.registry.read_text(), "current: other\n")
        self.registry.unlink()
        for invalid in (
            "cmu:\n  - DOMAIN,one.example",
            "campuz: []",
            "eth: broken",
            "cn: broken",
            "transocks:\n  - https://example.org/path",
        ):
            with self.subTest(invalid=invalid):
                (self.config / "rules.yaml").write_text(invalid)
                with self.assertRaises(ValueError):
                    self.generate()
                self.assertFalse(self.registry.exists())

    def test_first_run_and_restore_without_the_node_catalog(self) -> None:
        self.config.rmdir()
        (self.home / ".config").rmdir()
        self.profiles.rmdir()
        self.verge.rmdir()
        self.generate()
        self.assertTrue((self.config / "rules.yaml").is_file())
        (self.config / "proton.conf").write_text("[Interface]\nPrivateKey = example\n")
        self.assertNotIn("proxy-providers", self.generate())
        self.assertNotIn("WireGuard", self.registry.read_text())
        self.assertFalse(self.provider.exists())

    def test_swiss_list_stays_local_and_rejects_without_proton(self) -> None:
        profile = self.generate()
        domains = self.verge / "proton-ch.list"
        self.assertEqual(
            domains.read_text(), "# Proton CH: example.org or +.example.org\n"
        )
        if os.name != "nt":
            self.assertEqual(domains.stat().st_mode & 0o777, 0o600)
        self.assertIn("rule-providers:\n  proton-ch:\n    type: file", profile)
        self.assertIn("    behavior: domain\n    format: text", profile)
        self.assertIn("    path: ./proton-ch.list", profile)
        shortcut = self.config / "proton-ch.list"
        shortcut.write_text("+.private.example\n")
        refreshed = self.generate()
        self.assertEqual(domains.read_text(), "+.private.example\n")
        self.assertNotIn("private.example", refreshed)
        self.assertIn("rules:\n  - RULE-SET,proton-ch,REJECT\n", refreshed)
        self.assertTrue(refreshed.endswith("  - MATCH,DIRECT\n"))

        domains.unlink()
        with self.assertRaises(FileExistsError):
            self.generate()
        self.assertFalse(domains.exists())
        domains.write_text("+.private.example\n")
        shortcut.unlink()
        shortcut.write_text("local.example\n")
        with self.assertRaises(FileExistsError):
            self.generate()
        self.assertEqual(domains.read_text(), "+.private.example\n")
        self.assertEqual(shortcut.read_text(), "local.example\n")

    def test_swiss_list_never_follows_a_missing_target_outside_verge(self) -> None:
        missing = self.home / "unrelated"
        (self.verge / "proton-ch.list").symlink_to(missing)
        with self.assertRaises(FileExistsError):
            self.generate()
        self.assertFalse(missing.exists())
        self.assertFalse(self.profile.exists())

    def test_score_bucket_precedes_load_and_offline_nodes_are_excluded(self) -> None:
        nodes = sync.select_proton_nodes(
            [
                dict(server("CH#1", 1, load=1), score=1.4),
                dict(server("CH#2", 2, load=2), score=1.13),
                dict(server("CH#3", 3, load=3), score=1.11),
                dict(server("CH#4", 4), name=""),
                dict(server("CH#5", 5), country=""),
                server("CH#6", 6, online=False),
            ]
        )
        self.assertEqual(
            [n.server for n in nodes], ["100.64.0.2", "100.64.0.3", "100.64.0.1"]
        )
        self.assertEqual(sync.country_flag("unknown"), "UNKNOWN")

    def test_platform_paths(self) -> None:
        name = "io.github.clash-verge-rev.clash-verge-rev"
        for system, base in [
            ("Windows", self.home / "Roaming"),
            ("Darwin", self.home / "Library/Application Support"),
            ("Linux", self.home / ".local/share"),
        ]:
            self.assertEqual(
                sync.clash_verge_dir(self.home, system, str(self.home / "Roaming")),
                base / name,
            )

    def test_private_browser_requires_the_active_rule_and_one_fixed_proxy(self) -> None:
        launcher = load_script(SCRIPT.with_name("executable_private-proxy.py"))
        domains = self.config / "proton-ch.list"
        profile = self.home / "separate browser data"
        with self.assertRaises(FileNotFoundError):
            launcher.browser_args(domains, profile)
        self.generate()
        runtime = self.verge / "clash-verge.yaml"
        base = "mode: rule\nmixed-port: 10001\nrules:\n"
        protected = base + "- RULE-SET,proton-ch,CH\n- MATCH,DIRECT\n"
        for config in (
            base,
            protected.replace("mode: rule", "mode: direct"),
            protected.replace("10001", "off"),
            protected.replace("10001", "65536"),
        ):
            runtime.write_text(config)
            with self.assertRaises(ValueError):
                launcher.browser_args(domains, profile)
        runtime.write_text(protected)
        args = launcher.browser_args(domains, profile)
        self.assertIn("--incognito", args)
        self.assertIn(f"--user-data-dir={profile}", args)
        self.assertEqual(
            [s for s in args if s.startswith("--proxy-server=")],
            ["--proxy-server=http://localhost:10001"],
        )
        domains.resolve().unlink()
        with self.assertRaises(FileNotFoundError):
            launcher.browser_args(domains, profile)
