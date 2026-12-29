"""MP4 export.

FFmpeg does the heavy work natively: it decodes, trims, scales and joins the
video clips and mixes all audio. Python only draws the text/image layer, and
only for the time ranges where text or images are on screen, cropped to the
area they cover. That layer is overlaid onto the video inside FFmpeg.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import queue
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from .audio import build_audio_graph
from .compositor import Compositor
from .encoders import detect_hw_encoder, video_args
from .ffmpeg_util import ffmpeg_exe
from .model import Project

QUALITY_PRESETS = {
    "High (larger file)": 18,
    "Standard": 21,
    "Small file": 26,
}
SPEED_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium"]
CPU_MODES = {
    "balanced": "Balanced - full speed, but other programs come first",
    "light": "Light - uses half the CPU cores (slower, keeps the PC cool)",
    "max": "Maximum speed",
}


class ExportCancelled(Exception):
    pass


@dataclass
class ExportOptions:
    crf: int = 21
    preset: str = "veryfast"
    encoder: str = "auto"  # auto | cpu
    cpu_mode: str = "balanced"
    height: Optional[int] = None  # output height (None = project resolution)


def output_size(project: Project, height: Optional[int]) -> Tuple[int, int]:
    w, h = project.width, project.height
    if height and height < min(w, h):
        if w >= h:
            w, h = w * height / h, height
        else:  # portrait: `height` means the short side
            w, h = height, h * height / w
    w, h = int(round(w)), int(round(h))
    return max(2, w - w % 2), max(2, h - h % 2)


def _popen_kwargs(cpu_mode: str) -> dict:
    if sys.platform == "win32":
        flags = 0x08000000  # CREATE_NO_WINDOW
        if cpu_mode != "max":
            flags |= 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
        return {"creationflags": flags}
    return {}


def _lower_priority(proc: subprocess.Popen, cpu_mode: str) -> None:
    """Non-Windows: lower the priority after start (preexec_fn can deadlock with threads)."""
    if sys.platform != "win32" and cpu_mode != "max":
        try:
            os.setpriority(os.PRIO_PROCESS, proc.pid, 10)
        except (AttributeError, OSError):
            pass


def _f(x: float) -> str:
    return f"{x:.4f}"


def _color(c: str) -> str:
    c = c.lstrip("#")
    return "0x" + (c[-6:] if len(c) >= 6 else "000000")


def _segments(project: Project, total: float) -> List[Tuple[float, float, list]]:
    """Merge the time ranges where text/images are visible."""
    items = sorted((o for o in project.image_overlays + project.text_overlays
                    if o.duration > 0 and o.start < total), key=lambda o: o.start)
    segs: List[Tuple[float, float, list]] = []
    for o in items:
        s, e = o.start, min(o.end, total)
        if segs and s <= segs[-1][1] + 0.25:
            ps, pe, its = segs[-1]
            segs[-1] = (ps, max(pe, e), its + [o])
        else:
            segs.append((s, e, [o]))
    return segs


class _Job:
    def __init__(self, progress, is_cancelled):
        self.progress = progress or (lambda f: None)
        self.is_cancelled = is_cancelled or (lambda: False)
        self.proc: Optional[subprocess.Popen] = None

    def check(self):
        if self.is_cancelled():
            if self.proc and self.proc.poll() is None:
                self.proc.kill()
            raise ExportCancelled()


def _render_overlay_segments(project, segs, w, h, fps, tmpdir, job, cpu_mode, p0, p1):
    """Render each overlay segment to a lossless file. Returns [(path, start, x, y)]."""
    comp = Compositor()
    out = []
    try:
        total_frames = sum(max(1, round(e * fps) - round(s * fps)) for s, e, _ in segs) or 1
        done = 0
        for i, (s, e, items) in enumerate(segs):
            f0, f1 = round(s * fps), round(e * fps)
            n = max(1, f1 - f0)
            box = comp.overlay_bounds(project, items, w, h)
            bx, by = int(box.left()) & ~1, int(box.top()) & ~1
            bw = min(w - bx, (int(math.ceil(box.right())) - bx + 1) & ~1)
            bh = min(h - by, (int(math.ceil(box.bottom())) - by + 1) & ~1)
            if bw < 2 or bh < 2:
                done += n
                continue
            path = os.path.join(tmpdir, f"overlay_{i}.mkv")
            cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
                   "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{bw}x{bh}", "-r", f"{fps:g}",
                   "-i", "-", "-c:v", "ffv1", "-pix_fmt", "bgra", path]
            log = tempfile.TemporaryFile()
            job.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                        stderr=log, **_popen_kwargs(cpu_mode))
            _lower_priority(job.proc, cpu_mode)
            last_key, last_bytes = None, None
            try:
                for k in range(n):
                    if k % 10 == 0:
                        job.check()
                    t = (f0 + k) / fps
                    key = comp.overlay_key(project, t, w, h)
                    if key != last_key:
                        img = comp.render_overlays(project, t, w, h, bx, by, bw, bh)
                        last_bytes = bytes(img.constBits())
                        last_key = key
                    job.proc.stdin.write(last_bytes)
                    done += 1
                    if k % 15 == 0:
                        job.progress(p0 + (p1 - p0) * done / total_frames)
                job.proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            rc = job.proc.wait()
            job.check()
            if rc != 0:
                log.seek(0)
                raise RuntimeError("Rendering text/images failed:\n" +
                                   log.read().decode("utf-8", "replace")[-2000:])
            out.append((path, f0 / fps, bx, by))
    finally:
        comp.close()
    return out


def _build_command(project, total, w, h, fps, overlays, encoder, opts, out_path, hwaccel, threads):
    bg = _color(project.background)
    inputs: List[str] = []
    chains: List[str] = []
    labels: List[str] = []
    clip_inputs = {}
    dec_threads = ["-threads", str(threads)] if threads else []
    t = 0.0
    idx = 0
    for c in project.video_clips:
        if c.duration <= 0:
            continue
        f_start, f_end = round(t * fps), round((t + c.duration) * fps)
        t += c.duration
        n = f_end - f_start
        if n <= 0:
            continue
        if hwaccel:
            inputs += ["-hwaccel", "auto"]
        inputs += dec_threads + ["-ss", _f(c.in_point), "-t", _f(c.duration + 1.0 / fps),
                                 "-i", c.path]
        if c.has_audio:
            clip_inputs[c.id] = idx
        chain = (f"[{idx}:v:0]setpts=PTS-STARTPTS,fps={fps:g},"
                 f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags=bicubic,"
                 f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color={bg},setsar=1,format=yuv420p,"
                 f"tpad=stop_mode=clone:stop_duration=1,trim=end_frame={n},setpts=PTS-STARTPTS")
        dur = n / fps
        if c.fade_in > 0:
            chain += f",fade=t=in:st=0:d={_f(min(c.fade_in, dur))}:color={bg}"
        if c.fade_out > 0:
            fo = min(c.fade_out, dur)
            chain += f",fade=t=out:st={_f(dur - fo)}:d={_f(fo)}:color={bg}"
        chains.append(chain + f"[v{idx}]")
        labels.append(f"[v{idx}]")
        idx += 1

    total_frames = max(1, round(total * fps))
    used = round(t * fps)
    if used < total_frames:
        chains.append(f"color=c={bg}:s={w}x{h}:r={fps:g},format=yuv420p,"
                      f"trim=end_frame={total_frames - used},setpts=PTS-STARTPTS[vgap]")
        labels.append("[vgap]")
    if len(labels) == 1:
        chains.append(f"{labels[0]}null[base]")
    else:
        chains.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0[base]")

    cur = "[base]"
    for k, (path, start, x, y) in enumerate(overlays):
        inputs += ["-i", path]
        chains.append(f"[{idx}:v:0]setpts=PTS-STARTPTS+{_f(start)}/TB[o{k}]")
        chains.append(f"{cur}[o{k}]overlay=x={x}:y={y}:alpha=premultiplied:eof_action=pass:"
                      f"format=auto[b{k}]")
        cur = f"[b{k}]"
        idx += 1
    chains.append(f"{cur}format=yuv420p[vout]")

    audio_inputs, audio_graph = build_audio_graph(project, total, first_input=idx,
                                                  clip_inputs=clip_inputs)
    graph = ";".join(chains) + ";" + audio_graph
    cmd = [ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error", "-nostats",
           "-progress", "pipe:1", "-stats_period", "0.5",
           *inputs, *audio_inputs, "-filter_complex", graph]
    if threads:
        cmd += ["-filter_threads", str(threads), "-filter_complex_threads", str(threads)]
    cmd += ["-map", "[vout]", "-map", "[aout]",
            *video_args(encoder, opts.crf, opts.preset, threads),
            "-r", f"{fps:g}", "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart", "-t", _f(total), out_path]
    return cmd


STALL_TIMEOUT = 120  # seconds without progress before giving up


def _run_main(cmd, total, job, p0, cpu_mode) -> Tuple[int, str]:
    log = tempfile.TemporaryFile()
    job.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=log, **_popen_kwargs(cpu_mode))
    _lower_priority(job.proc, cpu_mode)
    lines: "queue.Queue[Optional[bytes]]" = queue.Queue()

    def reader():
        for raw in job.proc.stdout:
            lines.put(raw)
        lines.put(None)
    threading.Thread(target=reader, daemon=True).start()

    last_us, last_change = -1, time.monotonic()
    stalled = False
    try:
        while True:
            job.check()
            try:
                raw = lines.get(timeout=0.5)
            except queue.Empty:
                raw = b""
            if raw is None:
                break
            line = raw.decode("ascii", "replace").strip()
            if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
                try:
                    us = int(line.split("=", 1)[1])
                except ValueError:
                    us = last_us
                if us != last_us:
                    last_us, last_change = us, time.monotonic()
                    job.progress(p0 + (1 - p0) * min(1.0, max(0, us) / 1e6 / total))
            if time.monotonic() - last_change > STALL_TIMEOUT:
                stalled = True
                job.proc.kill()
                break
        rc = job.proc.wait()
    except ExportCancelled:
        job.proc.wait()
        raise
    job.check()
    log.seek(0)
    err = log.read().decode("utf-8", "replace")[-3000:]
    if stalled:
        return 1, "FFmpeg stopped making progress.\n" + err
    return rc, err


def export_mp4(project: Project, out_path: str, crf: int = 21, preset: str = "veryfast",
               progress: Optional[Callable[[float], None]] = None,
               is_cancelled: Optional[Callable[[], bool]] = None,
               options: Optional[ExportOptions] = None,
               status: Optional[Callable[[str], None]] = None) -> str:
    """Export the project. Returns a short description of the encoder used."""
    opts = options or ExportOptions(crf=crf, preset=preset)
    status = status or (lambda s: None)
    project = project.clone()
    total = project.duration()
    if total <= 0:
        raise ValueError("The timeline is empty - add some clips first.")
    w, h = output_size(project, opts.height)
    fps = project.fps
    job = _Job(progress, is_cancelled)
    threads = max(1, (os.cpu_count() or 2) // 2) if opts.cpu_mode == "light" else 0

    encoder = "libx264"
    if opts.encoder == "auto":
        status("Looking for a graphics-card encoder…")
        encoder = detect_hw_encoder() or "libx264"
    job.check()

    tmpdir = tempfile.mkdtemp(prefix="clipcraft_export_")
    try:
        segs = _segments(project, total)
        overlay_frames = sum(e - s for s, e, _ in segs) * fps
        p0 = min(0.4, 0.4 * overlay_frames / max(1.0, total * fps)) if segs else 0.0
        overlays = []
        if segs:
            status("Drawing text and images…")
            overlays = _render_overlay_segments(project, segs, w, h, fps, tmpdir, job,
                                                opts.cpu_mode, 0.0, p0)
        attempts = [(encoder, encoder != "libx264")]
        if encoder != "libx264":
            attempts.append(("libx264", False))
        err = ""
        for enc, hwaccel in attempts:
            status("Encoding video…")
            cmd = _build_command(project, total, w, h, fps, overlays, enc, opts, out_path,
                                 hwaccel, threads)
            rc, err = _run_main(cmd, total, job, p0, opts.cpu_mode)
            if rc == 0:
                job.progress(1.0)
                return enc
        raise RuntimeError(f"ffmpeg failed:\n{err}")
    except ExportCancelled:
        try:
            os.remove(out_path)
        except OSError:
            pass
        raise
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
