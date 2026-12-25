#!/usr/bin/env python3
"""Render ~/.config/campus-vpn/rules.yaml + local proxy-token into Clash Verge Rev."""

from __future__ import annotations

import argparse
import os
import pathlib
import platform
import subprocess
import sys
import time

DEFAULT_RULES = """# Editable Campus VPN split-tunnel rules (CMU & ETH)
# Add DOMAIN, DOMAIN-SUFFIX, or IP-CIDR entries under cmu: or eth:,
# then re-run sync-clash-verge.py.

cmu: []

eth: []
"""

PROFILE_UID = "campus_vpn_local"


def clash_verge_dir() -> pathlib.Path:
    if platform.system() == "Darwin":
        return (
            pathlib.Path.home()
            / "Library"
            / "Application Support"
            / "io.github.clash-verge-rev.clash-verge-rev"
        )
    if platform.system() == "Windows":
        appdata = os.environ.get("APPDATA")
        if not appdata:
            raise RuntimeError("APPDATA environment variable is not set")
        return pathlib.Path(appdata) / "io.github.clash-verge-rev.clash-verge-rev"
    return pathlib.Path.home() / ".local" / "share" / "io.github.clash-verge-rev.clash-verge-rev"


def load_token(campus_vpn_bin: pathlib.Path | None) -> str:
    token_path = pathlib.Path.home() / ".campus-vpn" / "proxy-token"
    if token_path.exists():
        tok = token_path.read_text(encoding="utf-8").strip()
        if len(tok) >= 16:
            return tok
    if campus_vpn_bin and campus_vpn_bin.exists():
        return subprocess.check_output([str(campus_vpn_bin), "token"], text=True).strip()
    raise RuntimeError(f"proxy-token not found at {token_path}; start campus-vpn proxy first")


def parse_rules(rules_path: pathlib.Path) -> tuple[list[str], list[str]]:
    section: str | None = None
    cmu_rules: list[str] = []
    eth_rules: list[str] = []
    for raw in rules_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line == "cmu:":
            section = "cmu"
        elif line == "eth:":
            section = "eth"
        elif line.startswith("- "):
            item = line[2:].strip()
            if section == "cmu":
                cmu_rules.append(item)
            elif section == "eth":
                eth_rules.append(item)
    return cmu_rules, eth_rules


def format_rule(rule: str, target: str) -> str:
    parts = [p.strip() for p in rule.split(",")]
    if len(parts) >= 2 and parts[-1] == "no-resolve":
        return f"  - {','.join(parts[:-1])},{target},no-resolve"
    return f"  - {','.join(parts)},{target}"


def render_profile(token: str, cmu_rules: list[str], eth_rules: list[str]) -> str:
    lines = [
        "proxies:",
        "  - name: CMU-VPN",
        "    type: socks5",
        "    server: 127.0.0.1",
        "    port: 17891",
        "    username: campus",
        f"    password: {token}",
        "    udp: false",
        "  - name: ETH-VPN",
        "    type: socks5",
        "    server: 127.0.0.1",
        "    port: 17892",
        "    username: campus",
        f"    password: {token}",
        "    udp: false",
        "",
        "proxy-groups:",
        "  - name: CMU",
        "    type: select",
        "    proxies:",
        "      - CMU-VPN",
        "      - DIRECT",
        "  - name: ETH",
        "    type: select",
        "    proxies:",
        "      - ETH-VPN",
        "      - DIRECT",
        "",
        "rules:",
        "  - DOMAIN-SUFFIX,vpn.cmu.edu,DIRECT",
        "  - DOMAIN-SUFFIX,sslvpn.ethz.ch,DIRECT",
        "  - DOMAIN-SUFFIX,ts.net,DIRECT",
        "  - IP-CIDR,100.64.0.0/10,DIRECT,no-resolve",
        "  - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
    ]
    for r in cmu_rules:
        lines.append(format_rule(r, "CMU"))
    for r in eth_rules:
        lines.append(format_rule(r, "ETH"))
    lines.append("  - MATCH,DIRECT")
    return "\n".join(lines) + "\n"


def update_verge_yaml(verge_path: pathlib.Path) -> None:
    if not verge_path.exists():
        return
    text = verge_path.read_text(encoding="utf-8")
    if platform.system() == "Windows":
        bypass = ";".join(
            [
                "localhost",
                "127.*",
                "10.*",
                "192.168.*",
                "*.ts.net",
                "vpn.cmu.edu",
                "sslvpn.ethz.ch",
                "<local>",
            ]
        )
    else:
        bypass = ",".join(
            [
                "100.64.0.0/10",
                "*.ts.net",
                "vpn.cmu.edu",
                "sslvpn.ethz.ch",
                "localhost",
                "127.0.0.1",
                "::1",
            ]
        )
    desired = {
        "enable_auto_launch:": "enable_auto_launch: true",
        "enable_silent_start:": "enable_silent_start: true",
        "enable_system_proxy:": "enable_system_proxy: true",
        "enable_auto_light_weight_mode:": "enable_auto_light_weight_mode: true",
        "system_proxy_bypass:": f"system_proxy_bypass: '{bypass}'",
    }
    out_lines: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        replaced = False
        for key, new_line in desired.items():
            if line.startswith(key):
                out_lines.append(new_line)
                seen.add(key)
                replaced = True
                break
        if not replaced:
            out_lines.append(line)
    for key, new_line in desired.items():
        if key not in seen:
            out_lines.append(new_line)
    verge_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--campus-vpn-bin", type=pathlib.Path, default=None)
    args = parser.parse_args()

    cfg_dir = pathlib.Path.home() / ".config" / "campus-vpn"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    rules_path = cfg_dir / "rules.yaml"
    if not rules_path.exists():
        rules_path.write_text(DEFAULT_RULES, encoding="utf-8", newline="\n")

    token = load_token(args.campus_vpn_bin)
    cmu_rules, eth_rules = parse_rules(rules_path)

    cv_dir = clash_verge_dir()
    profiles_dir = cv_dir / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)

    profile_file = profiles_dir / f"{PROFILE_UID}.yaml"
    profile_file.write_text(
        render_profile(token, cmu_rules, eth_rules), encoding="utf-8", newline="\n"
    )
    if platform.system() != "Windows":
        os.chmod(profile_file, 0o600)

    now_ts = int(time.time())
    profiles_yaml = (
        "# Clash Verge\n\n"
        f"current: {PROFILE_UID}\n"
        "items:\n"
        f"- uid: {PROFILE_UID}\n"
        "  type: local\n"
        "  name: Campus VPN (CMU & ETH)\n"
        "  desc: Editable rules from ~/.config/campus-vpn/rules.yaml\n"
        f"  file: {PROFILE_UID}.yaml\n"
        f"  updated: {now_ts}\n"
    )
    (cv_dir / "profiles.yaml").write_text(profiles_yaml, encoding="utf-8", newline="\n")
    update_verge_yaml(cv_dir / "verge.yaml")
    print(f"Synced Clash Verge Rev profile at {profile_file} ({len(cmu_rules)} CMU, {len(eth_rules)} ETH rules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
