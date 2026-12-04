"""Media probing and frame-accurate video decoding (PyAV)."""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Dict, Optional

import av
import numpy as np
from PySide6.QtGui import QImage, QImageReader, QTransform

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".mpg", ".mpeg", ".3gp", ".ts", ".mts"}
AUDIO_EXTS = {".mp3", ".wav", ".aac", ".m4a", ".ogg", ".flac", ".wma", ".opus"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}


def media_kind(path: str) -> Optional[str]:
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in AUDIO_EXTS:
        return "audio"
    if ext in IMAGE_EXTS:
        return "image"
    return None


@dataclass
class MediaInfo:
    path: str
    kind: str
    duration: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    has_video: bool = False


def probe(path: str) -> MediaInfo:
    kind = media_kind(path)
    if kind == "image":
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        if not size.isValid():
            img = QImage(path)
            if img.isNull():
                raise ValueError(f"Cannot read image: {path}")
            size = img.size()
        return MediaInfo(path, "image", 0.0, size.width(), size.height())

    with av.open(path) as c:
        info = MediaInfo(path, kind or "video")
        vstreams = c.streams.video
        astreams = c.streams.audio
        info.has_video = bool(vstreams)
        info.has_audio = bool(astreams)
        dur = 0.0
        if c.duration:
            dur = c.duration / av.time_base
        if vstreams:
            vs = vstreams[0]
            info.width, info.height = vs.codec_context.width, vs.codec_context.height
            if vs.average_rate:
                info.fps = float(vs.average_rate)
            if vs.duration and vs.time_base:
                dur = max(dur, float(vs.duration * vs.time_base))
        elif astreams:
            a = astreams[0]
            if a.duration and a.time_base:
                dur = max(dur, float(a.duration * a.time_base))
        if dur <= 0:
            # Fall back to decoding to the end (rare: some raw streams).
            last = 0.0
            stream = vstreams[0] if vstreams else astreams[0]
            for frame in c.decode(stream):
                if frame.time is not None:
                    last = frame.time
            dur = last
        info.duration = float(dur)
        if not vstreams and kind != "audio":
            info.kind = "audio"
        if vstreams and kind == "audio":
            info.kind = "audio"
        return info


class VideoReader:
    """Returns the frame showing at a given source time.

    Sequential requests (playback/export) decode forward; jumps seek.
    """

    def __init__(self, path: str):
        self.path = path
        self.container = av.open(path)
        self.stream = self.container.streams.video[0]
        self.stream.thread_type = "AUTO"
        self.tb = float(self.stream.time_base)
        self.offset = float(self.stream.start_time * self.stream.time_base) if self.stream.start_time else 0.0
        rate = float(self.stream.average_rate) if self.stream.average_rate else 30.0
        self.frame_dur = 1.0 / rate if rate > 0 else 1 / 30
        try:
            sar = self.stream.sample_aspect_ratio or self.stream.codec_context.sample_aspect_ratio
            self.sar = float(sar) if sar and float(sar) > 0 else 1.0
        except Exception:
            self.sar = 1.0
        self._gen = None
        self._cur = None
        self._cur_t = -1e9
        self._next = None
        self._eof = False
        self._cache_key = None
        self._cache_img = None

    def close(self):
        try:
            self.container.close()
        except Exception:
            pass

    def _frame_time(self, frame) -> float:
        if frame.pts is not None:
            return frame.pts * self.tb - self.offset
        return frame.time - self.offset if frame.time is not None else self._cur_t + self.frame_dur

    def _decode_next(self):
        if self._eof:
            return None
        if self._gen is None:
            self._gen = self.container.decode(self.stream)
        try:
            while True:
                f = next(self._gen)
                if f is not None:
                    return f
        except (StopIteration, av.error.EOFError):
            self._eof = True
            return None
        except av.error.FFmpegError:
            self._eof = True
            return None

    def _seek(self, t: float):
        target = int(max(0.0, t + self.offset) / self.tb)
        try:
            self.container.seek(target, stream=self.stream, backward=True, any_frame=False)
        except av.error.FFmpegError:
            self.container.seek(0, stream=self.stream)
        self._gen = None
        self._cur = None
        self._cur_t = -1e9
        self._next = None
        self._eof = False

    def frame_at(self, t: float):
        eps = self.frame_dur * 0.5
        if not (self._cur is not None and self._cur_t <= t + eps and t - self._cur_t < 2.5):
            self._seek(t)
        while True:
            if self._next is None:
                f = self._decode_next()
                if f is None:
                    break
                self._next = (f, self._frame_time(f))
            f, ft = self._next
            if ft <= t + eps or self._cur is None:
                self._cur, self._cur_t = f, ft
                self._next = None
                if ft > t + eps:  # first frame after a seek lands past t
                    break
            else:
                break
        return self._cur

    def image_at(self, t: float, max_w: int, max_h: int) -> Optional[QImage]:
        """Frame at t, scaled to fit in max_w x max_h (aspect preserved)."""
        frame = self.frame_at(t)
        if frame is None:
            return None
        key = (id(frame), frame.pts, max_w, max_h)
        if key == self._cache_key and self._cache_img is not None:
            return self._cache_img
        rot = int(getattr(frame, "rotation", 0) or 0) % 360
        fw, fh = frame.width, frame.height
        if self.sar != 1.0:
            fw = int(round(fw * self.sar))
        dw, dh = (fh, fw) if rot in (90, 270) else (fw, fh)
        s = min(max_w / dw, max_h / dh)
        ow, oh = max(2, int(round(dw * s))), max(2, int(round(dh * s)))
        tw, th = (oh, ow) if rot in (90, 270) else (ow, oh)
        arr = frame.to_ndarray(format="rgb24", width=tw, height=th)
        arr = np.ascontiguousarray(arr)
        img = QImage(arr.data, tw, th, arr.strides[0], QImage.Format_RGB888).copy()
        if rot:
            # PyAV reports the counter-clockwise display rotation.
            img = img.transformed(QTransform().rotate(-rot))
        self._cache_key, self._cache_img = key, img
        return img


class ReaderPool:
    """Keeps one VideoReader per source path (per thread of use)."""

    def __init__(self):
        self._readers: Dict[str, VideoReader] = {}
        self._lock = threading.Lock()

    def get(self, path: str) -> Optional[VideoReader]:
        with self._lock:
            r = self._readers.get(path)
            if r is None:
                try:
                    r = VideoReader(path)
                except Exception:
                    return None
                self._readers[path] = r
            return r

    def close(self):
        with self._lock:
            for r in self._readers.values():
                r.close()
            self._readers.clear()


class ImageCache:
    def __init__(self):
        self._src: Dict[str, QImage] = {}
        self._scaled: Dict[tuple, QImage] = {}

    def source(self, path: str) -> Optional[QImage]:
        img = self._src.get(path)
        if img is None:
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            img = reader.read()
            if img.isNull():
                return None
            img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
            self._src[path] = img
        return img

    def scaled(self, path: str, w: int, h: int) -> Optional[QImage]:
        key = (path, w, h)
        img = self._scaled.get(key)
        if img is None:
            src = self.source(path)
            if src is None:
                return None
            from PySide6.QtCore import Qt
            img = src.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            if len(self._scaled) > 64:
                self._scaled.clear()
            self._scaled[key] = img
        return img
