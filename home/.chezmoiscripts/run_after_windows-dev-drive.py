#!/usr/bin/env python3
"""Give every Windows machine a Dev Drive at V: and keep the npm cache on it.

Defender scans a Dev Drive in performance mode instead of blocking every file
an install writes. The drive is a growing VHDX on the system drive, so machines
with a single disk get one too.
"""

from __future__ import annotations

import base64
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys

try:
    import winreg
except ImportError:
    winreg = None

# Sync: home/.chezmoitemplates/paseo-config.json points Paseo worktrees at V:.
LETTER = "V"
DRIVE = f"{LETTER}:\\"
LABEL = "DevDrive"
GIB = 1024**3
# A 2 TB system disk gets 256 GiB; smaller disks scale down to the nearest 8 GiB.
MAX_SIZE_GIB = 256
DEV_DRIVE_GIB_PER_TB = 128
SIZE_STEP_GIB = 8
TB = 1000**4
# Format-Volume -DevDrive refuses volumes under 50 GB.
MIN_SIZE_GIB = 50
HWND_BROADCAST = 0xFFFF
WM_SETTINGCHANGE = 0x001A
SMTO_ABORTIFHUNG = 0x0002

# A VHDX is not attached again after a reboot, so a startup task mounts it.
ADMIN_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Start-Transcript -Path '%(log)s' -Force | Out-Null
try {
  $vhd = '%(vhd)s'
  if (-not (Test-Path $vhd)) {
    New-Item -ItemType Directory -Force -Path (Split-Path $vhd) | Out-Null
    "create vdisk file=`"$vhd`" maximum=%(size_mb)d type=expandable" | diskpart | Out-Host
    if (-not (Test-Path $vhd)) { throw "diskpart did not create $vhd" }
  }
  if (-not (Get-DiskImage -ImagePath $vhd).Attached) { Mount-DiskImage -ImagePath $vhd | Out-Null }
  $disk = Get-DiskImage -ImagePath $vhd | Get-Disk
  if ($disk.PartitionStyle -eq 'RAW') { Initialize-Disk -Number $disk.Number -PartitionStyle GPT }
  $partition = Get-Partition -DiskNumber $disk.Number | Where-Object Type -eq 'Basic'
  if (-not $partition) {
    $partition = New-Partition -DiskNumber $disk.Number -UseMaximumSize -AssignDriveLetter:$false
  }
  if (($partition | Get-Volume).FileSystem -ne 'ReFS') {
    Format-Volume -Partition $partition -DevDrive -NewFileSystemLabel '%(label)s' -Confirm:$false | Out-Host
  }
  if ($partition.DriveLetter -ne '%(letter)s') { $partition | Set-Partition -NewDriveLetter %(letter)s }
  fsutil devdrv trust %(letter)s:
  if (Get-Command Set-MpPreference -ErrorAction SilentlyContinue) { Set-MpPreference -PerformanceModeStatus Enabled }
  $mount = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -Command Mount-DiskImage -ImagePath '$vhd'"
  Register-ScheduledTask -TaskName 'Mount Dev Drive' -Action $mount -Trigger (New-ScheduledTaskTrigger -AtStartup) -User 'SYSTEM' -RunLevel Highest -Force | Out-Host
  fsutil devdrv query %(letter)s:
} finally {
  Stop-Transcript | Out-Null
}
"""


def volume_info(root: str) -> tuple[str, str] | None:
    label = ctypes.create_unicode_buffer(261)
    file_system = ctypes.create_unicode_buffer(261)
    found = ctypes.windll.kernel32.GetVolumeInformationW(
        root, label, len(label), None, None, None, file_system, len(file_system)
    )
    return (label.value, file_system.value) if found else None


def broadcast_environment_change() -> None:
    ctypes.windll.user32.SendMessageTimeoutW(
        HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 5000, None
    )


def system_disk_bytes() -> int:
    letter = os.environ.get("SystemDrive", "C:")[0]
    result = subprocess.run(
        [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            f"(Get-Partition -DriveLetter {letter} | Get-Disk).Size",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return int(result.stdout.strip())
    except ValueError:
        return 0


def dev_drive_size_gib(free_gib: int) -> int:
    disk_bytes = system_disk_bytes()
    if disk_bytes:
        proportional = round(disk_bytes / TB * DEV_DRIVE_GIB_PER_TB / SIZE_STEP_GIB) * SIZE_STEP_GIB
    else:
        proportional = MAX_SIZE_GIB
    return min(MAX_SIZE_GIB, proportional, free_gib // 2)


def resolve_system_root(system_drive: str) -> Path:
    return Path(f"{system_drive}\\") if system_drive.endswith(":") else Path(system_drive)


def set_up_dev_drive() -> tuple[str, str] | None:
    system_root = resolve_system_root(os.environ.get("SystemDrive", "C:"))
    vhd = system_root / "DevDrive" / "DevDrive.vhdx"
    free_gib = shutil.disk_usage(system_root).free // GIB
    size_gib = dev_drive_size_gib(free_gib)
    if not vhd.exists() and size_gib < MIN_SIZE_GIB:
        print(f"[windows-dev-drive]: {system_root} has too little free space for a {MIN_SIZE_GIB} GB Dev Drive; skipped")
        return None
    log = Path(os.environ["TEMP"]) / "dev-drive-setup.log"
    script = ADMIN_SCRIPT % {
        "log": log,
        "vhd": vhd,
        "size_mb": size_gib * 1024,
        "label": LABEL,
        "letter": LETTER,
    }
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    # Without Stop, a declined UAC prompt leaves $p empty and the command exits 0.
    elevate = (
        "$ErrorActionPreference = 'Stop'; "
        "$p = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -WindowStyle Hidden "
        f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{encoded}'; "
        "exit $p.ExitCode"
    )
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", elevate], capture_output=True, check=False)
    if result.returncode != 0:
        print(f"[windows-dev-drive]: setup did not finish; see {log}, then run chezmoi apply again and approve the admin prompt")
    return volume_info(DRIVE)


def use_npm_cache(cache: Path) -> None:
    cache.mkdir(parents=True, exist_ok=True)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", access=winreg.KEY_READ | winreg.KEY_SET_VALUE) as key:
        try:
            current = winreg.QueryValueEx(key, "npm_config_cache")[0]
        except FileNotFoundError:
            current = None
        if current == str(cache):
            return
        winreg.SetValueEx(key, "npm_config_cache", 0, winreg.REG_SZ, str(cache))
    broadcast_environment_change()


def main() -> int:
    if sys.platform != "win32":
        return 0
    volume = volume_info(DRIVE)
    if volume is not None and volume != (LABEL, "ReFS"):
        print(f"[windows-dev-drive]: {LETTER}: already belongs to another volume; skipped")
        return 0
    if volume is None:
        volume = set_up_dev_drive()
    if volume is None:
        return 0
    use_npm_cache(Path(DRIVE) / "caches" / "npm")
    return 0


if __name__ == "__main__":
    sys.exit(main())
