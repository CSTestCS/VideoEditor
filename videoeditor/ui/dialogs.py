"""Project settings and export dialogs."""
from __future__ import annotations

import os

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                               QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox,
                               QVBoxLayout)

from ..exporter import (CPU_MODES, QUALITY_PRESETS, SPEED_PRESETS, ExportOptions, export_mp4,
                        output_size)
from ..model import Project

RES_PRESETS = [
    ("1080p Landscape (1920×1080)", 1920, 1080),
    ("720p Landscape (1280×720)", 1280, 720),
    ("4K Landscape (3840×2160)", 3840, 2160),
    ("Vertical / Shorts (1080×1920)", 1080, 1920),
    ("Square (1080×1080)", 1080, 1080),
    ("Custom", 0, 0),
]


class ProjectSettingsDialog(QDialog):
    def __init__(self, project: Project, first_video=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project settings")
        self.first_video = first_video
        self.preset = QComboBox()
        for name, w, h in RES_PRESETS:
            self.preset.addItem(name, (w, h))
        self.w = QSpinBox()
        self.h = QSpinBox()
        for s in (self.w, self.h):
            s.setRange(16, 8192)
            s.setSingleStep(2)
        self.w.setValue(project.width)
        self.h.setValue(project.height)
        self.fps = QComboBox()
        self.fps.setEditable(True)
        for f in ("23.976", "24", "25", "29.97", "30", "50", "60"):
            self.fps.addItem(f)
        self.fps.setCurrentText(f"{project.fps:g}")
        self.bg = QPushButton()
        self._bg = project.background
        self._update_bg()
        self.bg.clicked.connect(self._pick_bg)
        self._sync_preset()
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self.w.valueChanged.connect(self._sync_preset)
        self.h.valueChanged.connect(self._sync_preset)

        form = QFormLayout()
        form.addRow("Preset", self.preset)
        size = QHBoxLayout()
        size.addWidget(self.w)
        size.addWidget(QLabel("×"))
        size.addWidget(self.h)
        form.addRow("Resolution", size)
        form.addRow("Frame rate", self.fps)
        form.addRow("Background", self.bg)
        if first_video is not None:
            b = QPushButton(f"Match first video ({first_video.width}×{first_video.height}, "
                            f"{first_video.fps:.3g} fps)")
            b.clicked.connect(self._match)
            form.addRow("", b)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)

    def _update_bg(self):
        self.bg.setText(self._bg)
        self.bg.setStyleSheet(f"background:{self._bg}; color:{'#000' if QColor(self._bg).lightness() > 140 else '#fff'}")

    def _pick_bg(self):
        c = QColorDialog.getColor(QColor(self._bg), self)
        if c.isValid():
            self._bg = c.name()
            self._update_bg()

    def _sync_preset(self):
        self.preset.blockSignals(True)
        idx = len(RES_PRESETS) - 1
        for i, (_, w, h) in enumerate(RES_PRESETS):
            if (w, h) == (self.w.value(), self.h.value()):
                idx = i
        self.preset.setCurrentIndex(idx)
        self.preset.blockSignals(False)

    def _apply_preset(self, i):
        w, h = self.preset.itemData(i)
        if w:
            self.w.setValue(w)
            self.h.setValue(h)

    def _match(self):
        v = self.first_video
        self.w.setValue(v.width - v.width % 2)
        self.h.setValue(v.height - v.height % 2)
        if v.fps:
            self.fps.setCurrentText(f"{v.fps:.3f}".rstrip("0").rstrip("."))

    def apply_to(self, project: Project):
        project.width = self.w.value() - self.w.value() % 2
        project.height = self.h.value() - self.h.value() % 2
        try:
            fps = float(self.fps.currentText())
            if 1 <= fps <= 240:
                project.fps = fps
        except ValueError:
            pass
        project.background = self._bg


class ExportDialog(QDialog):
    def __init__(self, project: Project, default_path: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export video")
        self.path = QLineEdit(default_path)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        prow = QHBoxLayout()
        prow.addWidget(self.path, 1)
        prow.addWidget(browse)
        self.project = project
        self.quality = QComboBox()
        for name, crf in QUALITY_PRESETS.items():
            self.quality.addItem(name, crf)
        self.quality.setCurrentIndex(1)
        self.resolution = QComboBox()
        self.resolution.addItem(f"Project ({project.width}\u00d7{project.height})", None)
        short = min(project.width, project.height)
        for hgt in (2160, 1440, 1080, 720, 480):
            if hgt < short:
                w, h = output_size(project, hgt)
                self.resolution.addItem(f"{hgt}p ({w}\u00d7{h})", hgt)
        self.encoder = QComboBox()
        self.encoder.addItem("Automatic - use the graphics card if possible (fastest)", "auto")
        self.encoder.addItem("CPU only (x264)", "cpu")
        self.speed = QComboBox()
        for sp in SPEED_PRESETS:
            self.speed.addItem(sp)
        self.speed.setCurrentText("veryfast")
        self.speed.setToolTip("Only used for CPU encoding. Faster presets make slightly larger files.")
        self.cpu = QComboBox()
        for key, text in CPU_MODES.items():
            self.cpu.addItem(text, key)
        form = QFormLayout()
        form.addRow("Save as", prow)
        form.addRow("Resolution", self.resolution)
        form.addRow("Quality", self.quality)
        form.addRow("Encoder", self.encoder)
        form.addRow("CPU encoding speed", self.speed)
        form.addRow("CPU usage", self.cpu)
        form.addRow("Output", QLabel(f"{project.fps:g} fps, {project.duration():.1f} s, "
                                     "H.264 + AAC (.mp4)"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Export")
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(bb)
        self.resize(560, self.sizeHint().height())

    def _browse(self):
        f, _ = QFileDialog.getSaveFileName(self, "Export video", self.path.text(), "MP4 video (*.mp4)")
        if f:
            self.path.setText(f)

    def _ok(self):
        p = self.path.text().strip()
        if not p:
            return
        if not p.lower().endswith(".mp4"):
            p += ".mp4"
            self.path.setText(p)
        self.accept()

    def output_path(self) -> str:
        return self.path.text().strip()

    def options(self) -> ExportOptions:
        return ExportOptions(crf=self.quality.currentData(), preset=self.speed.currentText(),
                             encoder=self.encoder.currentData(), cpu_mode=self.cpu.currentData(),
                             height=self.resolution.currentData())


class ExportWorker(QObject):
    progress = Signal(float)
    status = Signal(str)
    finished = Signal(str, str)  # error ("" on success, "cancelled"), encoder used

    def __init__(self, project: Project, path: str, options: ExportOptions):
        super().__init__()
        self.project, self.path, self.opts = project, path, options
        self.cancel = False

    def run(self):
        from ..exporter import ExportCancelled
        try:
            enc = export_mp4(self.project, self.path, progress=self.progress.emit,
                             is_cancelled=lambda: self.cancel, options=self.opts,
                             status=self.status.emit)
            self.finished.emit("", enc)
        except ExportCancelled:
            self.finished.emit("cancelled", "")
        except Exception as ex:
            self.finished.emit(str(ex) or ex.__class__.__name__, "")


def start_export_thread(worker: ExportWorker) -> QThread:
    th = QThread()
    worker.moveToThread(th)
    th.started.connect(worker.run)
    worker.finished.connect(th.quit)
    th.start()
    return th
