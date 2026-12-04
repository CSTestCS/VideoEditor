"""Locating and running the bundled ffmpeg binary."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys


def ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    raise RuntimeError("ffmpeg could not be found. Reinstall the application.")


def popen_kwargs() -> dict:
    """Keep ffmpeg from flashing a console window on Windows."""
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}
