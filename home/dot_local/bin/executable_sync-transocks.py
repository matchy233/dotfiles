#!/usr/bin/env python3
import base64
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlsplit

MAX_RENDERED_BYTES = 10 << 20

WINDOWS_UPDATE = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$folder = Join-Path $env:APPDATA 'io.github.clash-verge-rev.clash-verge-rev\profiles'
$file = Join-Path $folder 'transocks.yaml'
$data = [Console]::In.ReadToEnd()
if ([IO.File]::Exists($file)) {
    if ((Get-Item -LiteralPath $file).LinkType) { throw 'unexpected link' }
    $old = [Convert]::ToBase64String([IO.File]::ReadAllBytes($file))
    if ($old -ceq $data) { 'unchanged'; exit 0 }
}
$tmp = Join-Path $folder ([IO.Path]::GetRandomFileName())
[IO.File]::Open($tmp, 'CreateNew', 'Write', 'None').Dispose()
try {
    $acl = [Security.AccessControl.FileSecurity]::new()
    $acl.SetAccessRuleProtection($true, $false)
    $me = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $system = [Security.Principal.SecurityIdentifier]::new('S-1-5-18')
    foreach ($sid in @($me, $system)) {
        $rule = [Security.AccessControl.FileSystemAccessRule]::new(
            $sid, 'FullControl', 'Allow')
        $acl.AddAccessRule($rule)
    }
    Set-Acl -LiteralPath $tmp -AclObject $acl
    [IO.File]::WriteAllBytes($tmp, [Convert]::FromBase64String($data))
    [IO.File]::Move($tmp, $file, $true)
    'updated'
} finally {
    [IO.File]::Delete($tmp)
}
"""


POSIX_UPDATE = """
import base64, os, sys, tempfile
from pathlib import Path
root = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
folder = root / "io.github.clash-verge-rev.clash-verge-rev/profiles"
folder.mkdir(parents=True, exist_ok=True)
dest = folder / "transocks.yaml"
data = base64.b64decode(sys.stdin.read().strip(), validate=True)
if dest.is_symlink():
    raise ValueError("unexpected link")
if dest.exists() and dest.read_bytes() == data:
    print("unchanged")
    raise SystemExit(0)
fd, name = tempfile.mkstemp(dir=folder)
temp = Path(name)
try:
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
    os.chmod(temp, 0o600)
    temp.replace(dest)
finally:
    temp.unlink(missing_ok=True)
print("updated")
""".strip()


def read_subscription(url: str) -> bytes:
    origin = urlsplit(url)
    if (
        origin.scheme != "http"
        or origin.hostname != "127.0.0.1"
        or not origin.port
        or not origin.path.startswith("/sub/")
    ):
        raise ValueError("expected a local subscription")
    with closing(
        http.client.HTTPConnection("127.0.0.1", origin.port, timeout=10)
    ) as conn:
        conn.request("GET", f"{origin.path}?provider=transocks")
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("subscription unavailable")
        payload = response.read(MAX_RENDERED_BYTES + 1)
        if len(payload) > MAX_RENDERED_BYTES:
            raise ValueError("subscription too large")
        return base64.b64decode(payload.strip(), validate=True)


def decode_route(line: str) -> dict:
    link = urlsplit(line)
    if link.scheme != "socks5" or link.hostname != "127.0.0.1" or not link.port:
        raise ValueError("invalid local SOCKS endpoint")
    name, user, password = (
        unquote(value or "", errors="strict")
        for value in (link.fragment, link.username, link.password)
    )
    if not all(v.strip() and v.isprintable() for v in (name, user, password)):
        raise ValueError("invalid route fields")
    return {
        "name": name,
        "type": "socks5",
        "server": "127.0.0.1",
        "port": link.port,
        "username": user,
        "password": password,
        "udp": False,
    }


def catalog(raw: bytes, preferred: str) -> list[dict]:
    nodes = [decode_route(line) for line in raw.decode().splitlines()]
    if len({node["port"] for node in nodes}) != 1:
        raise ValueError("expected one SOCKS endpoint")
    if len({node["name"] for node in nodes}) != len(nodes):
        raise ValueError("duplicate route names")
    return sorted(nodes, key=lambda node: not node["name"].endswith(preferred))


def render(nodes: list[dict], port: int | None = None) -> bytes:
    if port is not None:
        if not 1 <= port <= 65535:
            raise ValueError("invalid forward port")
        nodes = [dict(route, port=port) for route in nodes]
    return json.dumps({"proxies": nodes}, ensure_ascii=False).encode()


def update(path: Path, data: bytes) -> bool:
    if path.is_symlink():
        raise ValueError("unexpected provider link")
    if path.exists() and path.read_bytes() == data:
        return False
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return True


def remote_command(target: str) -> str:
    if target == "windows":
        encoded = base64.b64encode(WINDOWS_UPDATE.encode("utf-16-le")).decode()
        return f"pwsh -NoProfile -NonInteractive -EncodedCommand {encoded}"
    if target == "linux":
        encoded = base64.b64encode(POSIX_UPDATE.encode("utf-8")).decode()
        return f'python3 -c "import base64; exec(base64.b64decode(\'{encoded}\'))"'
    raise ValueError("unsupported target")


def push(host: str, data: bytes, target: str = "windows") -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", host):
        raise ValueError("invalid SSH host")
    command = remote_command(target)
    result = subprocess.run(
        [
            "ssh",
            "-T",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=yes",
            "-o",
            "ClearAllForwardings=yes",
            "-o",
            "ConnectTimeout=8",
            host,
            command,
        ],
        input=base64.b64encode(data),
        capture_output=True,
        check=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    status = result.stdout.strip()
    if status not in (b"unchanged", b"updated"):
        raise ValueError("missing confirmation")
    return status.decode()


def sync(config: dict) -> None:
    raw = read_subscription(config["subscription"])
    nodes = catalog(raw, config["preferred"])
    changed = update(Path(config["provider"]), render(nodes))
    print(f"Routes {len(nodes)}, local {'updated' if changed else 'unchanged'}")
    failed = False
    for target, label in (("windows", "Windows"), ("linux", "Linux")):
        for index, (host, port) in enumerate(config.get(target, {}).items(), start=1):
            try:
                result = push(host, render(nodes, port), target)
            except (OSError, subprocess.SubprocessError, ValueError) as error:
                result = f"retry next cycle ({type(error).__name__})"
                failed = True
            print(f"{label} {index} {result}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    try:
        sync(json.loads(Path(sys.argv[1]).read_bytes()))
    except Exception as error:
        sys.exit(f"Transocks sync failed ({type(error).__name__})")
