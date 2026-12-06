"""Choosing an H.264 encoder: graphics card (NVIDIA/Intel/AMD) when present, else x264."""
from __future__ import annotations

import os
import subprocess
from typing import List, Optional

from .ffmpeg_util import ffmpeg_exe, popen_kwargs

HW_ENCODERS = ["h264_nvenc", "h264_qsv", "h264_amf"]
ENCODER_NAMES = {
    "h264_nvenc": "NVIDIA graphics card (NVENC)",
    "h264_qsv": "Intel graphics (Quick Sync)",
    "h264_amf": "AMD graphics card (AMF)",
    "libx264": "CPU (x264)",
}
_detected: Optional[str] = None
_probed = False


def _works(encoder: str) -> bool:
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-f", "lavfi",
           "-i", "color=c=black:s=320x240:r=30:d=0.2", "-pix_fmt", "yuv420p",
           "-c:v", encoder, "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=20, **popen_kwargs())
        return r.returncode == 0
    except Exception:
        return False


def detect_hw_encoder() -> Optional[str]:
    """First hardware H.264 encoder that actually works on this PC (cached)."""
    global _detected, _probed
    if not _probed:
        _probed = True
        if os.environ.get("CLIPCRAFT_NO_GPU"):
            return None
        for enc in HW_ENCODERS:
            if _works(enc):
                _detected = enc
                break
    return _detected


def video_args(encoder: str, crf: int, preset: str, threads: int = 0) -> List[str]:
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", str(crf + 2),
                "-b:v", "0", "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "faster", "-global_quality", str(crf + 2),
                "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp",
                "-qp_i", str(crf), "-qp_p", str(crf + 2), "-pix_fmt", "yuv420p"]
    args = ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    if threads:
        args += ["-threads", str(threads)]
    return args
