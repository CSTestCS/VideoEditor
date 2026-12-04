"""Builds the ffmpeg audio mix for a project (used by export and preview)."""
from __future__ import annotations

import os
import subprocess
from typing import List, Tuple

from .ffmpeg_util import ffmpeg_exe, popen_kwargs
from .model import Project

SAMPLE_RATE = 48000


def _f(x: float) -> str:
    return f"{x:.4f}"


def build_audio_graph(project: Project, total: float, first_input: int = 0) -> Tuple[List[str], str]:
    """Return (ffmpeg input args, filter_complex string). Output label is [aout]."""
    sources = []  # (path, in_point, duration, timeline_start, volume, fade_in, fade_out)
    t = 0.0
    for c in project.video_clips:
        if c.has_audio and not c.muted and c.volume > 0 and c.duration > 0:
            sources.append((c.path, c.in_point, c.duration, t, c.volume, c.fade_in, c.fade_out))
        t += c.duration
    for a in project.audio_clips:
        if a.volume > 0 and a.duration > 0 and a.start < total:
            sources.append((a.path, a.in_point, a.duration, a.start, a.volume, a.fade_in, a.fade_out))

    args: List[str] = []
    chains: List[str] = []
    labels: List[str] = []
    for k, (path, inp, dur, start, vol, fi, fo) in enumerate(sources):
        idx = first_input + k
        args += ["-ss", _f(inp), "-t", _f(dur), "-i", path]
        chain = (f"[{idx}:a:0]asetpts=PTS-STARTPTS,aresample={SAMPLE_RATE},"
                 f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={_f(vol)}")
        if fi > 0:
            chain += f",afade=t=in:st=0:d={_f(min(fi, dur))}"
        if fo > 0:
            fo = min(fo, dur)
            chain += f",afade=t=out:st={_f(dur - fo)}:d={_f(fo)}"
        ms = int(round(start * 1000))
        if ms > 0:
            chain += f",adelay={ms}|{ms}"
        chain += f"[a{k}]"
        chains.append(chain)
        labels.append(f"[a{k}]")

    if not labels:
        chains.append(f"anullsrc=r={SAMPLE_RATE}:cl=stereo,atrim=0:{_f(total)}[aout]")
    elif len(labels) == 1:
        chains.append(f"{labels[0]}apad,atrim=0:{_f(total)}[aout]")
    else:
        chains.append("".join(labels) +
                      f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
                      f"apad,atrim=0:{_f(total)}[aout]")
    return args, ";".join(chains)


def render_audio_wav(project: Project, out_path: str) -> bool:
    """Mix the whole project's audio into a WAV file (for preview playback)."""
    total = max(0.1, project.duration())
    inputs, graph = build_audio_graph(project, total)
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", *inputs,
           "-filter_complex", graph, "-map", "[aout]", "-c:a", "pcm_s16le", out_path]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=600, **popen_kwargs())
        return r.returncode == 0 and os.path.exists(out_path)
    except Exception:
        return False
