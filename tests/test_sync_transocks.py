import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import quote

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/dot_local/bin/executable_sync-transocks.py"


class SubscriptionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = self.home / "profiles/transocks.yaml"
        self.profile.parent.mkdir()
        self.profile.write_text("old catalog")
        self.links = [
            f"socks5://user{i}:test%2Bpass@127.0.0.1:8888#{quote(name)}"
            for i, name in enumerate(["Alternate", "上海-T984"])
        ]
        links = self.links

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path != "/sub/test?provider=transocks":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(base64.b64encode("\n".join(links).encode()))

            def log_message(self, *args: object) -> None:
                pass

        server = self.enterContext(HTTPServer(("127.0.0.1", 0), Handler))
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.config = self.home / "sync.json"
        self.config.write_text(
            json.dumps(
                {
                    "subscription": f"http://127.0.0.1:{server.server_port}/sub/test",
                    "provider": str(self.profile),
                    "windows": {},
                    "preferred": "T984",
                }
            )
        )

    def sync(self) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.config)],
            capture_output=True,
            timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )

    def test_sync_preserves_order_and_skips_unchanged_provider(self) -> None:
        result = self.sync()
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(self.profile.read_bytes())["proxies"]
        self.assertEqual([p["name"] for p in data], ["上海-T984", "Alternate"])
        self.assertEqual(data[0]["password"], "test+pass")
        self.assertEqual(data[1]["port"], 8888)
        self.assertFalse(data[0]["udp"])
        old = self.profile.stat().st_mtime_ns
        self.assertEqual(self.sync().returncode, 0)
        self.assertEqual(old, self.profile.stat().st_mtime_ns)

    def test_bad_catalog_keeps_last_working_routes_and_redacts_credentials(
        self,
    ) -> None:
        valid = self.links.copy()
        for changed in (
            [],
            valid + [valid[-1]],
            [valid[1], "socks5://user:private@outside.invalid:8888#Outside"],
            [valid[1], "socks5://127.0.0.1:8888#Missing"],
            [valid[1], "socks5://user:private@127.0.0.1:8888#%0A"],
        ):
            with self.subTest(size=len(changed)):
                self.links[:] = changed
                result = self.sync()
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.profile.read_text(), "old catalog")
                self.assertNotIn(b"private", result.stdout + result.stderr)
                self.assertNotIn(b"/sub/", result.stdout + result.stderr)

    def test_catalog_reconciles_renamed_and_removed_routes(self) -> None:
        self.assertEqual(self.sync().returncode, 0)
        self.links[0] = "socks5://user:new@127.0.0.1:8888#New"
        self.assertEqual(self.sync().returncode, 0)
        data = json.loads(self.profile.read_bytes())["proxies"]
        self.assertEqual([node["name"] for node in data], ["上海-T984", "New"])
        self.links.pop(0)
        self.assertEqual(self.sync().returncode, 0)
        self.assertEqual(len(json.loads(self.profile.read_bytes())["proxies"]), 1)

    def test_forwarded_catalog_uses_only_the_local_ssh_port(self) -> None:
        sync = load_script(SCRIPT)
        routes = sync.catalog("\n".join(self.links).encode(), "T984")
        local = sync.render(routes)
        remote = json.loads(sync.render(routes, 9999))["proxies"]
        self.assertEqual([p["port"] for p in remote], [9999, 9999])
        self.assertTrue(all(p["server"] == "127.0.0.1" for p in remote))
        self.assertEqual(sync.render(routes), local)

    def test_invalid_source_does_not_replace_a_working_catalog(self) -> None:
        settings = json.loads(self.config.read_bytes())
        settings["subscription"] = "https://example.invalid/sub/private-secret"
        self.config.write_text(json.dumps(settings))
        result = self.sync()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn(b"private-secret", result.stderr)
        self.assertEqual(self.profile.read_text(), "old catalog")

    def test_malformed_local_url_or_ssh_option_cannot_be_a_destination(self) -> None:
        sync = load_script(SCRIPT)
        for url in (
            "https://127.0.0.1:1/sub/test",
            "http://example.invalid:1/sub/test",
            "http://127.0.0.1/sub/test",
            "http://127.0.0.1:1/admin",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                sync.read_subscription(url)
        with self.assertRaises(ValueError):
            sync.push("-V", b"test")
