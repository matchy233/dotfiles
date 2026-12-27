#!/usr/bin/env python3
from __future__ import annotations

import argparse
import collections
import json
import os
import pathlib
import platform
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Any

DEFAULT_RULES = "cmu: []\neth: []\nproton: []\n"
PROFILE_UID = "personal_proxy"
PROTON_PROVIDER_FILENAME = "proton_wg_provider.yaml"
TRANSOCKS_PROVIDER_FILENAME = "transocks.yaml"
SWISS_LIST = "proton-ch.list"
QUICK_PROTON_COUNTRIES = (
    "US",
    "CH",
    "JP",
    "SG",
    "UK",
    "DE",
    "HK",
    "TW",
    "CA",
    "NL",
    "CN",
)


@dataclass(frozen=True)
class WireGuardClient:
    private_key: str
    ip: str
    dns: list[str]
    port: int


@dataclass(frozen=True)
class ProtonNode:
    country: str
    name: str
    server: str
    public_key: str


def clash_verge_dir(
    home: pathlib.Path, system: str, appdata: str | None
) -> pathlib.Path:
    if system == "Windows":
        if not appdata:
            raise RuntimeError("APPDATA environment variable is not set")
        root = pathlib.Path(appdata)
    elif system == "Darwin":
        root = home / "Library/Application Support"
    else:
        root = home / ".local/share"
    return root / "io.github.clash-verge-rev.clash-verge-rev"


def load_token(home: pathlib.Path, campus_vpn_bin: pathlib.Path | None) -> str:
    token_path = home / ".campus-vpn" / "proxy-token"
    if token_path.exists():
        tok = token_path.read_text(encoding="utf-8").strip()
        if len(tok) >= 16:
            return tok
    if campus_vpn_bin and campus_vpn_bin.exists():
        return subprocess.check_output(
            [str(campus_vpn_bin), "token"],
            text=True,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        ).strip()
    raise RuntimeError(
        f"proxy-token not found at {token_path}; start campus-vpn proxy first"
    )


@dataclass
class Rules:
    ports: dict[str, int]
    targets: dict[str, list[str]]
    gateways: list[str]


def parse_rules(path: pathlib.Path) -> Rules:
    ports: dict[str, int] = {}
    groups: dict[str, list[str]] = {
        name: [] for name in ("cmu", "eth", "proton", "gateways", "transocks")
    }
    section = ""
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        if line.startswith("- "):
            groups[section].append(line[2:].strip())
            continue
        key, _, value = line.partition(":")
        section = key
        if key in ("cmu-port", "eth-port"):
            ports[key.removesuffix("-port")] = int(value)
        elif key == "cn" and value.strip() in ("", "[]"):
            groups["cn"] = []
        elif key not in groups or value.strip() not in ("", "[]"):
            raise ValueError(f"Invalid rule section: {key}")
    for school in ("cmu", "eth"):
        if groups[school] and school not in ports:
            raise ValueError(f"Missing {school}-port in {path}")
    gateways = groups.pop("gateways")
    return Rules(ports, groups, gateways)


def parse_wireguard_conf(conf_path: pathlib.Path) -> WireGuardClient:
    fields: dict[str, str] = {}
    for raw in conf_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if "=" not in line or line.startswith(("#", "[")):
            continue
        k, v = line.split("=", 1)
        fields[k.strip()] = v.strip()

    private_key = fields.get("PrivateKey", "")
    address = fields.get("Address", "10.2.0.2/32").split(",")[0].strip().split("/")[0]
    dns_raw = fields.get("DNS", "10.2.0.1")
    dns = [d.strip() for d in dns_raw.split(",") if d.strip()]
    endpoint = fields.get("Endpoint", "")
    port = 51820
    if ":" in endpoint:
        port = int(endpoint.rsplit(":", 1)[1])
    if not private_key:
        raise RuntimeError(f"PrivateKey missing in {conf_path}")
    return WireGuardClient(private_key=private_key, ip=address, dns=dns, port=port)


def country_flag(code: str) -> str:
    iso = "GB" if code.upper() == "UK" else code.upper()
    if len(iso) != 2 or not iso.isalpha():
        return code.upper()
    return "".join(chr(0x1F1E6 + ord(ch) - ord("A")) for ch in iso)


def format_proton_node_name(country: str, server_name: str, city: str) -> str:
    flag = country_flag(country)
    label = (
        server_name if server_name.startswith(country) else f"{country} {server_name}"
    )
    return f"{flag} {label} ({city})" if city else f"{flag} {label}"


def parse_proton_server(
    srv: dict[str, Any],
) -> tuple[float, int, str, ProtonNode] | None:
    if "SecureCore" in (srv.get("features") or ()):
        return None
    ep = next(
        (
            e
            for e in (srv.get("endpoints") or ())
            if e.get("online", True) and e.get("entry_ip") and e.get("public_key")
        ),
        None,
    )
    country = str(srv.get("country", "")).upper()
    name = str(srv.get("name", ""))
    if not all((ep, country, name)):
        return None
    node = ProtonNode(
        country=country,
        name=format_proton_node_name(country, name, str(srv.get("city", "") or "")),
        server=str(ep["entry_ip"]),
        public_key=str(ep["public_key"]),
    )
    return (
        round(float(srv.get("score", 999.0)), 1),
        int(srv.get("load", 100)),
        name,
        node,
    )


def select_proton_nodes(
    servers: list[dict[str, Any]], top_n: int = 5
) -> list[ProtonNode]:
    by_country: dict[str, list[tuple[float, int, str, ProtonNode]]] = (
        collections.defaultdict(list)
    )
    for srv in servers:
        parsed = parse_proton_server(srv)
        if parsed is not None:
            by_country[parsed[3].country].append(parsed)

    selected: list[ProtonNode] = []
    for country in sorted(by_country):
        ranked = sorted(
            by_country[country], key=lambda item: (item[0], item[1], item[2])
        )
        seen_ips: set[str] = set()
        for _, _, _, node in ranked:
            if node.server in seen_ips:
                continue
            seen_ips.add(node.server)
            selected.append(node)
            if len(seen_ips) >= top_n:
                break
    return selected


def render_proton_provider(wg: WireGuardClient, nodes: list[ProtonNode]) -> str:
    lines = ["proxies:"]
    dns_items = ", ".join(json.dumps(d) for d in wg.dns)
    for node in nodes:
        lines.extend(
            [
                f"  - name: {json.dumps(node.name, ensure_ascii=False)}",
                "    type: wireguard",
                f"    server: {json.dumps(node.server)}",
                f"    port: {wg.port}",
                f"    ip: {json.dumps(wg.ip)}",
                f"    public-key: {json.dumps(node.public_key)}",
                f"    private-key: {json.dumps(wg.private_key)}",
                # Userspace gVisor WireGuard lacks PMTU discovery; 1280 avoids TLS ServerHello drops.
                "    mtu: 1280",
                "    udp: true",
                "    remote-dns-resolve: true",
                f"    dns: [{dns_items}]",
            ]
        )
    return "\n".join(lines) + "\n"


def format_rule(rule: str, target: str) -> str:
    parts = [p.strip() for p in rule.split(",")]
    if parts[-1] == "no-resolve":
        return f"  - {','.join(parts[:-1])},{target},no-resolve"
    return f"  - {','.join(parts)},{target}"


def render_proton_sections(proton_countries: set[str]) -> tuple[list[str], list[str]]:
    quick = [cc for cc in QUICK_PROTON_COUNTRIES if cc in proton_countries]
    # Proton enforces a 10 simultaneous connection cap; disable background health checks so Mihomo
    # never opens hundreds of concurrent WireGuard handshakes.
    provider_lines = [
        "  proton:",
        "    type: file",
        f"    path: ./profiles/{PROTON_PROVIDER_FILENAME}",
        "    health-check:",
        "      enable: false",
        "",
    ]
    group_lines = [
        "  - name: Default",
        "    type: select",
        "    proxies:",
        "      - DIRECT",
        "      - Proton",
        *(f"      - {cc}" for cc in quick),
        "      - All-Proton",
        "  - name: Proton",
        "    type: select",
        "    proxies:",
        *(f"      - {cc}" for cc in quick),
        "      - All-Proton",
        "      - DIRECT",
    ]
    for cc in quick:
        pattern = f"^{country_flag(cc)} {cc}(?:[-# ]|$)"
        group_lines.extend(
            [
                f"  - name: {cc}",
                "    type: select",
                "    use:",
                "      - proton",
                f"    filter: {json.dumps(pattern, ensure_ascii=False)}",
            ]
        )
        if cc == "CH":
            # Mihomo's default for an empty group is COMPATIBLE (direct).
            group_lines.append("    empty-fallback: REJECT")
    group_lines.extend(
        [
            "  - name: All-Proton",
            "    type: select",
            "    use:",
            "      - proton",
        ]
    )
    return provider_lines, group_lines


def destination_rules(rules: Rules, countries: set[str], transocks: bool) -> list[str]:
    lines = []
    for school in rules.ports:
        lines.extend(
            format_rule(rule, school.upper()) for rule in rules.targets[school]
        )
    if countries:
        lines.extend(format_rule(rule, "Proton") for rule in rules.targets["proton"])
    for domain in rules.targets["transocks"]:
        if not re.fullmatch(r"[a-zA-Z0-9.-]+", domain):
            raise ValueError("Expected a domain in transocks")
        suffix = f"DOMAIN-SUFFIX,{domain}"
        if transocks:
            # Mihomo can skip TCP-only proxies for UDP and continue to the default.
            lines.append(f"  - AND,((NETWORK,UDP),({suffix})),REJECT")
        lines.append(format_rule(suffix, "Transocks" if transocks else "REJECT"))
    cn = "CN" if "CN" in countries else "REJECT"
    if "cn" in rules.targets:
        lines.extend(format_rule(rule, cn) for rule in rules.targets["cn"])
    elif "CN" in countries:
        lines.extend(["  - GEOSITE,cn,CN", "  - GEOIP,CN,CN"])
    lines.append("  - MATCH,Default" if countries else "  - MATCH,DIRECT")
    return lines


def render_profile(
    token: str, rules: Rules, countries: set[str], transocks: bool
) -> str:
    lines: list[str] = []
    groups: list[str] = []
    for school, port in rules.ports.items():
        name = school.upper()
        lines.extend(
            [
                f"  - name: {name}-VPN",
                "    type: socks5",
                "    server: 127.0.0.1",
                f"    port: {port}",
                "    username: campus",
                f"    password: {token}",
                "    udp: false",
            ]
        )
        groups.extend(
            [
                f"  - name: {name}",
                "    type: select",
                "    proxies:",
                f"      - {name}-VPN",
                "      - DIRECT",
            ]
        )
    if lines:
        lines = ["proxies:", *lines, ""]
    if countries or transocks:
        lines.append("proxy-providers:")
    if countries:
        provider, proton_groups = render_proton_sections(countries)
        lines.extend(provider)
        groups.extend(proton_groups)
    if transocks:
        lines.extend(
            [
                "  transocks:",
                "    type: file",
                f"    path: ./profiles/{TRANSOCKS_PROVIDER_FILENAME}",
                "    health-check:",
                "      enable: false",
                "",
            ]
        )
        groups.extend(
            [
                "  - name: Transocks",
                "    type: select",
                "    use:",
                "      - transocks",
                "    empty-fallback: REJECT",
            ]
        )
    if groups:
        lines.extend(["proxy-groups:", *groups, ""])
    lines.extend(
        [
            "rule-providers:",
            "  proton-ch:",
            "    type: file",
            "    behavior: domain",
            "    format: text",
            f"    path: ./{SWISS_LIST}",
            "",
            "rules:",
            f"  - RULE-SET,proton-ch,{'CH' if 'CH' in countries else 'REJECT'}",
            *(f"  - DOMAIN-SUFFIX,{domain},DIRECT" for domain in rules.gateways),
            "  - DOMAIN-SUFFIX,ts.net,DIRECT",
            "  - IP-CIDR,100.64.0.0/10,DIRECT,no-resolve",
            "  - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve",
        ]
    )
    if countries:
        lines.extend(
            [
                "  - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve",
                "  - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve",
                "  - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve",
            ]
        )
    lines.extend(destination_rules(rules, countries, transocks))
    return "\n".join(lines) + "\n"


def update_verge_yaml(verge_path: pathlib.Path, gateways: list[str]) -> None:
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
                *gateways,
                "<local>",
            ]
        )
    else:
        bypass = ",".join(
            [
                "100.64.0.0/10",
                "*.ts.net",
                *gateways,
                "localhost",
                "127.0.0.1",
                "::1",
            ]
        )
    if f"system_proxy_bypass: {bypass}" in text.splitlines():
        return
    setting = f"system_proxy_bypass: '{bypass}'"
    updated, count = re.subn(r"(?m)^system_proxy_bypass:.*$", lambda _: setting, text)
    if not count:
        updated = f"{text.rstrip()}\n{setting}\n"
    if updated != text:
        write_secure_file(verge_path, updated)


def write_secure_file(path: pathlib.Path, content: str) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = pathlib.Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content.encode("utf-8"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def sync_proton_provider(
    proton_conf: pathlib.Path,
    proton_servers: pathlib.Path,
    profiles_dir: pathlib.Path,
    top_n: int,
) -> tuple[int, set[str]]:
    if not (proton_conf.exists() and proton_servers.exists()):
        return 0, set()
    wg = parse_wireguard_conf(proton_conf)
    servers = json.loads(proton_servers.read_text(encoding="utf-8"))
    nodes = select_proton_nodes(servers, top_n=top_n)
    if not nodes:
        return 0, set()
    provider_file = profiles_dir / PROTON_PROVIDER_FILENAME
    write_secure_file(provider_file, render_proton_provider(wg, nodes))
    return len(nodes), {n.country for n in nodes}


def register_profile(registry: pathlib.Path, count: int) -> None:
    desc = "Editable rules from ~/.config/proxy/rules.yaml"
    if count:
        desc += f" + {count} Proton WireGuard nodes"
    item = (
        f"- uid: {PROFILE_UID}\n"
        "  type: local\n"
        "  name: Personal Proxy\n"
        f"  desc: {desc}\n"
        f"  file: {PROFILE_UID}.yaml\n"
        f"  updated: {int(time.time())}\n"
    )
    others = ""
    if registry.exists():
        text = registry.read_text(encoding="utf-8-sig")
        header, sep, items = text.partition("items:\n")
        if not sep or not re.fullmatch(r"(?:#.*\n|\s|current: [^\n]+\n)*", header):
            raise ValueError(f"Unrecognized profile registry: {registry}")
        others = "".join(
            block
            for block in re.split(r"(?m)(?=^- uid: )", items)
            if not block.startswith(
                (f"- uid: {PROFILE_UID}\n", "- uid: campus_vpn_local\n")
            )
        )
    write_secure_file(
        registry, f"# Clash Verge\n\ncurrent: {PROFILE_UID}\nitems:\n{item}{others}"
    )


def ensure_swiss_list(cfg_dir: pathlib.Path, cv_dir: pathlib.Path) -> None:
    # Mihomo watches files inside its own home. Keep the editable shortcut outside it.
    domains = cv_dir / SWISS_LIST
    shortcut = cfg_dir / SWISS_LIST
    if os.path.lexists(shortcut):
        if not domains.is_file() or not shortcut.samefile(domains):
            raise FileExistsError(f"Expected {shortcut} to point to {domains}")
        return
    if not domains.exists():
        # A truncate to zero bytes may not trigger Mihomo's file watcher.
        with domains.open("x", encoding="utf-8", newline="\n") as handle:
            domains.chmod(0o600)
            handle.write("# Proton CH: example.org or +.example.org\n")
    shortcut.symlink_to(domains)


def sync_profile(
    home: pathlib.Path,
    cv_dir: pathlib.Path,
    top_n: int = 5,
    campus_vpn_bin: pathlib.Path | None = None,
    proton_conf: pathlib.Path | None = None,
    proton_servers: pathlib.Path | None = None,
) -> None:
    cfg_dir = home / ".config" / "proxy"
    cfg_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    rules_path = cfg_dir / "rules.yaml"
    if not rules_path.exists():
        write_secure_file(rules_path, DEFAULT_RULES)
    rules = parse_rules(rules_path)
    token = load_token(home, campus_vpn_bin) if rules.ports else ""
    profiles_dir = cv_dir / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)
    ensure_swiss_list(cfg_dir, cv_dir)
    count, countries = sync_proton_provider(
        proton_conf or cfg_dir / "proton.conf",
        proton_servers or cfg_dir / "proton-servers.json",
        profiles_dir,
        top_n,
    )
    profile = profiles_dir / f"{PROFILE_UID}.yaml"
    transocks = (
        bool(rules.targets["transocks"])
        and (profiles_dir / TRANSOCKS_PROVIDER_FILENAME).is_file()
    )
    write_secure_file(profile, render_profile(token, rules, countries, transocks))
    register_profile(cv_dir / "profiles.yaml", count)
    update_verge_yaml(cv_dir / "verge.yaml", rules.gateways)
    print(f"Synced Personal Proxy ({count} Proton nodes, {len(countries)} countries)")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--campus-vpn-bin", type=pathlib.Path, default=None)
    parser.add_argument("--proton-conf", type=pathlib.Path, default=None)
    parser.add_argument("--proton-servers", type=pathlib.Path, default=None)
    parser.add_argument("--proton-top-n", type=int, default=5)
    args = parser.parse_args()

    home = pathlib.Path.home()
    sync_profile(
        home,
        clash_verge_dir(home, platform.system(), os.environ.get("APPDATA")),
        args.proton_top_n,
        args.campus_vpn_bin,
        args.proton_conf,
        args.proton_servers,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
