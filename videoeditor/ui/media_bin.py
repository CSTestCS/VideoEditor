"""Media panel listing imported files."""
from __future__ import annotations

import os

from PySide6.QtCore import QMimeData, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QListWidget, QListWidgetItem,
                               QPushButton, QStyle, QVBoxLayout, QWidget)

from ..media import VideoReader
from .state import EditorState


class _List(QListWidget):
    def mimeData(self, items):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(i.data(Qt.UserRole)) for i in items])
        return md

    def mimeTypes(self):
        return ["text/uri-list"]


class MediaBin(QWidget):
    addRequested = Signal(str)
    importRequested = Signal()

    def __init__(self, state: EditorState, parent=None):
        super().__init__(parent)
        self.state = state
        self.list = _List()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(112, 63))
        self.list.setGridSize(QSize(128, 96))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setWordWrap(True)
        self.list.setDragEnabled(True)
        self.list.setDragDropMode(QAbstractItemView.DragOnly)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.itemDoubleClicked.connect(lambda i: self.addRequested.emit(i.data(Qt.UserRole)))
        b_import = QPushButton("Import…")
        b_import.clicked.connect(self.importRequested.emit)
        b_add = QPushButton("Add to timeline")
        b_add.clicked.connect(self._add_selected)
        b_remove = QPushButton("Remove")
        b_remove.clicked.connect(self._remove_selected)
        row = QHBoxLayout()
        row.addWidget(b_import)
        row.addWidget(b_add)
        row.addWidget(b_remove)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(row)
        lay.addWidget(self.list, 1)
        self._icons = {}
        state.mediaBinChanged.connect(self.rebuild)

    def _add_selected(self):
        for i in self.list.selectedItems():
            self.addRequested.emit(i.data(Qt.UserRole))

    def _remove_selected(self):
        paths = {i.data(Qt.UserRole) for i in self.list.selectedItems()}
        if paths:
            self.state.checkpoint()
            self.state.project.media_bin = [p for p in self.state.project.media_bin if p not in paths]
            self.state.changed()
            self.rebuild()

    def _icon(self, path: str) -> QIcon:
        icon = self._icons.get(path)
        if icon is not None:
            return icon
        info = self.state.media_info(path)
        pm = QPixmap(112, 63)
        pm.fill(QColor("#202126"))
        p = QPainter(pm)
        img = None
        try:
            if info is not None and info.kind == "image":
                img = QImage(path)
            elif info is not None and info.kind == "video":
                r = VideoReader(path)
                img = r.image_at(min(1.0, info.duration / 3), 112, 63)
                r.close()
        except Exception:
            img = None
        if img is not None and not img.isNull():
            img = img.scaled(112, 63, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            p.drawImage((112 - img.width()) // 2, (63 - img.height()) // 2, img)
        else:
            std = self.style().standardIcon(QStyle.SP_MediaVolume if info and info.kind == "audio"
                                            else QStyle.SP_FileIcon)
            std.paint(p, 40, 15, 32, 32)
        if info is not None and info.kind in ("audio", "video"):
            p.setPen(QColor("#ffffff"))
            p.fillRect(0, 49, 112, 14, QColor(0, 0, 0, 150))
            m, s = divmod(info.duration, 60)
            p.drawText(4, 60, f"{info.kind.upper()}  {int(m)}:{s:04.1f}")
        p.end()
        icon = QIcon(pm)
        self._icons[path] = icon
        return icon

    def rebuild(self):
        self.list.clear()
        for path in self.state.project.media_bin:
            item = QListWidgetItem(self._icon(path), os.path.basename(path))
            item.setData(Qt.UserRole, path)
            item.setToolTip(path + ("" if os.path.exists(path) else "\n(missing)"))
            if not os.path.exists(path):
                item.setForeground(QColor("#ff6b6b"))
            self.list.addItem(item)
