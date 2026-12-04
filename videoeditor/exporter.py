"""MP4 export: renders frames with the compositor and pipes them to ffmpeg."""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
from typing import Callable, Optional

from PySide6.QtGui import QImage

from .audio import build_audio_graph
from .compositor import Compositor
from .ffmpeg_util import ffmpeg_exe, popen_kwargs
from .model import Project

QUALITY_PRESETS = {
    "High (larger file)": 18,
    "Standard": 21,
    "Small file": 26,
}
SPEED_PRESETS = ["ultrafast", "veryfast", "fast", "medium", "slow"]


class ExportCancelled(Exception):
    pass


def export_mp4(project: Project, out_path: str, crf: int = 21, preset: str = "fast",
               progress: Optional[Callable[[float], None]] = None,
               is_cancelled: Optional[Callable[[], bool]] = None) -> None:
    project = project.clone()
    w, h = project.width - project.width % 2, project.height - project.height % 2
    fps = project.fps
    total = project.duration()
    if total <= 0:
        raise ValueError("The timeline is empty - add some clips first.")
    n_frames = max(1, int(math.ceil(total * fps - 1e-6)))

    audio_inputs, graph = build_audio_graph(project, total, first_input=1)
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb0", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-",
           *audio_inputs,
           "-filter_complex", graph,
           "-map", "0:v", "-map", "[aout]",
           "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k",
           "-movflags", "+faststart", "-t", f"{total:.4f}", out_path]

    log = tempfile.TemporaryFile()
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log,
                            **popen_kwargs())
    comp = Compositor()
    cancelled = False
    try:
        for i in range(n_frames):
            if is_cancelled and is_cancelled():
                cancelled = True
                break
            img = comp.render(project, i / fps, w, h, QImage.Format_RGBX8888)
            if img.bytesPerLine() != w * 4:
                img = img.copy()
            try:
                proc.stdin.write(img.constBits())
            except (BrokenPipeError, OSError):
                break
            if progress and (i % 5 == 0 or i == n_frames - 1):
                progress((i + 1) / n_frames)
        try:
            proc.stdin.close()
        except OSError:
            pass
        if cancelled:
            proc.kill()
        rc = proc.wait()
    finally:
        comp.close()
    if cancelled:
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise ExportCancelled()
    if rc != 0:
        log.seek(0)
        msg = log.read().decode("utf-8", "replace")[-3000:]
        raise RuntimeError(f"ffmpeg failed (code {rc}):\n{msg}")
    log.close()
