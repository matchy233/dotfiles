#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path


def browser_args(domains: Path, profile: Path) -> list[str]:
    runtime = domains.resolve(strict=True).with_name("clash-verge.yaml")
    config = runtime.read_text(encoding="utf-8-sig")
    port = re.search(r"(?m)^mixed-port: ([1-9][0-9]*)$", config)
    if not (
        port
        and int(port[1]) < 65536
        and re.search(r"(?m)^mode: rule$", config)
        and re.search(r"(?m)^rules:\n *- RULE-SET,proton-ch,(CH|REJECT)$", config)
    ):
        raise ValueError("Select Personal Proxy in Rule mode before opening Helium.")
    return [
        "--incognito",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-quic",
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
        f"--user-data-dir={profile}",
        f"--proxy-server=http://localhost:{port[1]}",
        "--proxy-bypass-list=<-loopback>",
    ]


def main() -> int:
    browser = (
        Path(os.environ["LOCALAPPDATA"]) / "imput/Helium/Application/chrome.exe"
        if os.name == "nt"
        else Path("/Applications/Helium.app/Contents/MacOS/Helium")
    )
    domains = Path.home() / ".config/proxy/proton-ch.list"
    with tempfile.TemporaryDirectory(prefix="private-proxy-") as folder:
        args = browser_args(domains, Path(folder))
        return subprocess.run(
            [browser, *args],
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
