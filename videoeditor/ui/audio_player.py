"""Preview audio: plays a raw PCM mix through QAudioSink (no media plugins needed)."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QFile, QIODevice, QObject

from ..audio import CHANNELS, SAMPLE_RATE

try:
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
except Exception:  # pragma: no cover
    QAudioSink = None


class PcmPlayer(QObject):
    BYTES_PER_FRAME = 2 * CHANNELS

    def __init__(self, parent=None):
        super().__init__(parent)
        self.sink: Optional["QAudioSink"] = None
        self.file: Optional[QFile] = None

    @staticmethod
    def available() -> bool:
        return QAudioSink is not None

    def play_from(self, path: str, t: float) -> bool:
        self.stop()
        if QAudioSink is None:
            return False
        try:
            device = QMediaDevices.defaultAudioOutput()
            if device.isNull():
                return False
            fmt = QAudioFormat()
            fmt.setSampleRate(SAMPLE_RATE)
            fmt.setChannelCount(CHANNELS)
            fmt.setSampleFormat(QAudioFormat.Int16)
            if not device.isFormatSupported(fmt):
                return False
            self.file = QFile(path)
            if not self.file.open(QIODevice.ReadOnly):
                return False
            self.file.seek(int(max(0.0, t) * SAMPLE_RATE) * self.BYTES_PER_FRAME)
            self.sink = QAudioSink(device, fmt, self)
            self.sink.setBufferSize(SAMPLE_RATE * self.BYTES_PER_FRAME // 5)  # 200 ms
            self.sink.start(self.file)
            return True
        except Exception:
            self.stop()
            return False

    def stop(self):
        if self.sink is not None:
            try:
                self.sink.stop()
            except Exception:
                pass
            self.sink.deleteLater()
            self.sink = None
        if self.file is not None:
            self.file.close()
            self.file = None
