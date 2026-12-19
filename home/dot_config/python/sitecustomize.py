"""Default text-mode writes to LF on Windows, matching Git's eol=lf default."""

import builtins
import io
import os

if os.name == "nt":
    _open = io.open

    def _lf_open(
        file,
        mode="r",
        buffering=-1,
        encoding=None,
        errors=None,
        newline=None,
        closefd=True,
        opener=None,
    ):
        if (
            newline is None
            and isinstance(mode, str)
            and "b" not in mode
            and ("w" in mode or "a" in mode or "x" in mode)
        ):
            newline = "\n"
        return _open(file, mode, buffering, encoding, errors, newline, closefd, opener)

    builtins.open = _lf_open
    io.open = _lf_open
