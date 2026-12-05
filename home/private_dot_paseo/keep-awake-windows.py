#!/usr/bin/env python3
"""Hold the Windows host awake while the process given in argv[1] is alive, then linger (WSL only)."""

import os
import subprocess
import sys
import time

POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
# Resolved by Windows PowerShell: the Windows profile path is unknown on the Linux side.
RUN_LINGER = r"& (Join-Path $env:USERPROFILE '.paseo\keep-awake-linger.ps1') -Stdin"


def main() -> int:
    watched = f"/proc/{int(sys.argv[1])}"
    # A Windows process cannot watch a Linux pid and may outlive the signal sent to this script,
    # so -Stdin runs it until stdin reaches EOF, which happens however this script dies.
    child = subprocess.Popen(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
         "-Command", " ".join([RUN_LINGER, *sys.argv[2:]])],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
    )
    while os.path.exists(watched):
        if child.poll() is not None:
            return child.returncode or 1
        time.sleep(5)
    return 0


if __name__ == "__main__":
    sys.exit(main())
