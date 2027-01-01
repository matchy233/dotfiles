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
        with self.assertRaises(ValueError):
            sync.push("example", b"test", "bsd")

    def test_posix_update_writes_private_file_skips_unchanged_and_rejects_links(
        self,
    ) -> None:
        sync = load_script(SCRIPT)
        target_home = self.home / "linux-home"
        target_home.mkdir()
        payload = json.dumps({"proxies": [{"name": "上海-T984", "port": 17897}]}).encode()
        cmd = sync.remote_command("linux")

        def run_remote(data: bytes) -> subprocess.CompletedProcess[bytes]:
            env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(target_home),
            }
            return subprocess.run(
                cmd,
                shell=True,
                input=base64.b64encode(data),
                capture_output=True,
                env=env,
                timeout=8,
            )

        first = run_remote(payload)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout.strip(), b"updated")
        dest = (
            target_home
            / ".local/share/io.github.clash-verge-rev.clash-verge-rev/profiles/transocks.yaml"
        )
        self.assertEqual(dest.read_bytes(), payload)
        if os.name != "nt":
            self.assertEqual(dest.stat().st_mode & 0o777, 0o600)

        old_mtime = dest.stat().st_mtime_ns
        second = run_remote(payload)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(second.stdout.strip(), b"unchanged")
        self.assertEqual(dest.stat().st_mtime_ns, old_mtime)

        outside = target_home / "outside.yaml"
        outside.write_text("keep")
        dest.unlink()
        dest.symlink_to(outside)
        blocked = run_remote(payload)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(outside.read_text(), "keep")

    def test_sync_pushes_to_linux_host_and_reports_retry_on_failure(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX ssh shim test")
        sync = load_script(SCRIPT)
        target_home = self.home / "remote-linux"
        target_home.mkdir()
        bin_dir = self.home / "bin"
        bin_dir.mkdir()
        ssh_shim = bin_dir / "ssh"
        ssh_shim.write_text(
            "#!/bin/sh\n"
            'host=""\n'
            'cmd=""\n'
            'while [ "$#" -gt 0 ]; do\n'
            '  case "$1" in\n'
            '    -o) shift 2 ;;\n'
            '    -*) shift ;;\n'
            '    *) host="$1"; shift; cmd="$*"; break ;;\n'
            "  esac\n"
            "done\n"
            '[ "$host" = "offline-box" ] && exit 255\n'
            f'HOME="{target_home}" exec /bin/sh -c "$cmd"\n',
            encoding="utf-8",
        )
        ssh_shim.chmod(0o755)
        env = dict(os.environ, PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

        settings = json.loads(self.config.read_bytes())
        settings["linux"] = {"linux-box": 17897}
        self.config.write_text(json.dumps(settings))

        first = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.config)],
            capture_output=True,
            text=True,
            env=env,
            timeout=8,
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Linux 1 updated", first.stdout)
        dest = (
            target_home
            / ".local/share/io.github.clash-verge-rev.clash-verge-rev/profiles/transocks.yaml"
        )
        nodes = json.loads(dest.read_bytes())["proxies"]
        self.assertEqual([n["port"] for n in nodes], [17897, 17897])

        second = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.config)],
            capture_output=True,
            text=True,
            env=env,
            timeout=8,
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Linux 1 unchanged", second.stdout)

        settings["linux"]["offline-box"] = 17897
        self.config.write_text(json.dumps(settings))
        partial = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), str(self.config)],
            capture_output=True,
            text=True,
            env=env,
            timeout=8,
        )
        self.assertEqual(partial.returncode, 1)
        self.assertIn("Linux 1 unchanged", partial.stdout)
        self.assertIn("Linux 2 retry next cycle", partial.stdout)
        # Verify host regex rejects invalid hostnames before invoking ssh.
        with self.assertRaisesRegex(ValueError, "invalid SSH host"):
            sync.push("-V", b"test")
