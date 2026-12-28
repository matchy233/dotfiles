#!/usr/bin/env python3

import json
import subprocess
import sys
from pathlib import Path


def remove_hostdeck(home: Path) -> None:
    config = home / ".paseo/config.json"
    if not config.is_file():
        return
    if "hostdeck" not in json.loads(config.read_text(encoding="utf-8-sig")).get("plugins", {}):
        return

    cli = home / ".local/bin" / ("paseo.cmd" if sys.platform == "win32" else "paseo")
    subprocess.run(
        [str(cli), "plugin", "remove", "hostdeck", "--json"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        check=True,
    )
    data = home / ".paseo/plugin-data/hostdeck"
    if data.is_dir() and not any(data.iterdir()):
        data.rmdir()


if __name__ == "__main__":
    remove_hostdeck(Path.home())
