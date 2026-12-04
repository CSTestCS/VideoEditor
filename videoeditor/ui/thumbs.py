"""Background generation of audio waveforms and video thumbnails for the UI."""
from __future__ import annotations

from typing import Dict, Optional

import av
import numpy as np
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from ..media import VideoReader

PEAKS_PER_SEC = 50


class _Notifier(QObject):
    ready = Signal(str)


class _WaveJob(QRunnable):
    def __init__(self, path: str, store: Dict[str, np.ndarray], notifier: _Notifier):
        super().__init__()
        self.path, self.store, self.notifier = path, store, notifier

    def run(self):
        peaks = np.zeros(0, dtype=np.float32)
        try:
            rate = 8000
            hop = rate // PEAKS_PER_SEC
            chunks = []
            with av.open(self.path) as c:
                if c.streams.audio:
                    res = av.AudioResampler(format="s16", layout="mono", rate=rate)
                    for frame in c.decode(c.streams.audio[0]):
                        for f in res.resample(frame):
                            chunks.append(f.to_ndarray().reshape(-1))
                    for f in res.resample(None):
                        chunks.append(f.to_ndarray().reshape(-1))
            if chunks:
                data = np.abs(np.concatenate(chunks).astype(np.float32)) / 32768.0
                n = len(data) // hop
                if n:
                    peaks = data[: n * hop].reshape(n, hop).max(axis=1)
                    m = float(peaks.max())
                    if m > 0:
                        peaks = peaks / m
        except Exception:
            pass
        self.store[self.path] = peaks
        self.notifier.ready.emit(self.path)


class ThumbnailService(QObject):
    updated = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._waves: Dict[str, np.ndarray] = {}
        self._pending = set()
        self._thumbs: Dict[tuple, QImage] = {}
        self._readers: Dict[str, VideoReader] = {}
        self._notifier = _Notifier()
        self._notifier.ready.connect(self._on_ready)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)

    def _on_ready(self, path):
        self._pending.discard(path)
        self.updated.emit()

    def waveform(self, path: str) -> Optional[np.ndarray]:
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
