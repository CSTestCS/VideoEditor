"""Background generation of audio waveforms and video thumbnails for the UI."""
from __future__ import annotations

from typing import Dict, Optional

import av
from array import array
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QImage

from ..media import VideoReader

PEAKS_PER_SEC = 50


class _Notifier(QObject):
    ready = Signal(str)


class _WaveJob(QRunnable):
    def __init__(self, path: str, store: Dict[str, list], notifier: _Notifier):
        super().__init__()
        self.path, self.store, self.notifier = path, store, notifier

    def run(self):
        peaks: list = []
        try:
            rate = 8000
            hop = rate // PEAKS_PER_SEC
            samples = array("h")
            with av.open(self.path) as c:
                if c.streams.audio:
                    res = av.AudioResampler(format="s16", layout="mono", rate=rate)

                    def add(frames):
                        for f in frames:
                            samples.frombytes(bytes(f.planes[0])[: f.samples * 2])
                    for frame in c.decode(c.streams.audio[0]):
                        add(res.resample(frame))
                    add(res.resample(None))
            n = len(samples) // hop
            for i in range(n):
                chunk = samples[i * hop:(i + 1) * hop]
                peaks.append(max(max(chunk), -min(chunk)) / 32768.0)
            m = max(peaks) if peaks else 0
            if m > 0:
                peaks = [p / m for p in peaks]
        except Exception:
            pass
        self.store[self.path] = peaks
        self.notifier.ready.emit(self.path)


class ThumbnailService(QObject):
    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._waves: Dict[str, list] = {}
        self._pending = set()
        self._thumbs: Dict[tuple, QImage] = {}
        self._readers: Dict[str, VideoReader] = {}
        self._notifier = _Notifier()
        self._notifier.ready.connect(self._on_ready, Qt.QueuedConnection)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

    def close(self):
        """Stop background work and close every open video file."""
        self._pool.clear()
        self._pool.waitForDone(5000)
        for r in self._readers.values():
            r.close()
        self._readers.clear()
        self._thumbs.clear()

    def _on_ready(self, path):
        self._pending.discard(path)
        self.updated.emit()

    def waveform(self, path: str) -> Optional[list]:
        w = self._waves.get(path)
        if w is None and path not in self._pending:
            self._pending.add(path)
            self._pool.start(_WaveJob(path, self._waves, self._notifier))
        return w

    def thumbnail(self, path: str, t: float, h: int = 48) -> Optional[QImage]:
        key = (path, round(t, 0), h)
        img = self._thumbs.get(key)
        if img is None:
            r = self._readers.get(path)
            if r is None:
                try:
                    r = VideoReader(path)
                except Exception:
                    return None
                self._readers[path] = r
            try:
                img = r.image_at(t, h * 4, h)
            except Exception:
                img = None
            if img is None:
                return None
            if len(self._thumbs) > 300:
                self._thumbs.clear()
            self._thumbs[key] = img
        return img
