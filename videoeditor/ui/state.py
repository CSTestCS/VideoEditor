"""Shared editor state: the project, selection, playhead and undo history."""
from __future__ import annotations

import time
from typing import Dict, Optional

from PySide6.QtCore import QObject, Signal

from ..media import MediaInfo, probe
from ..model import Project

MAX_UNDO = 200


class EditorState(QObject):
    projectChanged = Signal()
    projectReplaced = Signal()
    selectionChanged = Signal()
    timeChanged = Signal(float)
    mediaBinChanged = Signal()

    def __init__(self):
        super().__init__()
        self.project = Project()
        self.selected: Optional[str] = None
        self.time = 0.0
        self.filename: Optional[str] = None
        self.dirty = False
        self.media: Dict[str, MediaInfo] = {}
        self._undo = []
        self._redo = []
        self._last_key = None
        self._last_t = 0.0

    # ---- media -----------------------------------------------------------
    def media_info(self, path: str) -> Optional[MediaInfo]:
        info = self.media.get(path)
        if info is None:
            try:
                info = probe(path)
            except Exception:
                return None
            self.media[path] = info
        return info

    # ---- undo ------------------------------------------------------------
    def checkpoint(self, key: Optional[str] = None) -> None:
        """Call before modifying the project. Rapid edits with the same key merge."""
        now = time.monotonic()
        if key is not None and key == self._last_key and now - self._last_t < 1.5:
            self._last_t = now
            return
        self._undo.append((self.project.clone(), self.selected))
        if len(self._undo) > MAX_UNDO:
            self._undo.pop(0)
        self._redo.clear()
        self._last_key, self._last_t = key, now

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if not self._undo:
            return
        self._redo.append((self.project.clone(), self.selected))
        self.project, sel = self._undo.pop()
        self._after_history(sel)

    def redo(self) -> None:
        if not self._redo:
            return
        self._undo.append((self.project.clone(), self.selected))
        self.project, sel = self._redo.pop()
        self._after_history(sel)

    def _after_history(self, sel):
        self._last_key = None
        self.selected = sel if sel and self.project.find(sel)[1] is not None else None
        self.dirty = True
        self.projectChanged.emit()
        self.mediaBinChanged.emit()
        self.selectionChanged.emit()

    # ---- notifications ---------------------------------------------------
    def changed(self) -> None:
        self.dirty = True
        self.projectChanged.emit()

    def end_edit(self) -> None:
        """Stop merging further edits into the previous undo step."""
        self._last_key = None

    def select(self, item_id: Optional[str]) -> None:
        if item_id != self.selected:
            self.selected = item_id
            self.selectionChanged.emit()

    def selected_item(self):
        if not self.selected:
            return None, None
        return self.project.find(self.selected)

    def set_time(self, t: float) -> None:
        t = max(0.0, t)
        if abs(t - self.time) > 1e-9:
            self.time = t
            self.timeChanged.emit(t)

    def replace_project(self, project: Project, filename: Optional[str]) -> None:
        self.project = project
        self.filename = filename
        self.selected = None
        self.time = 0.0
        self.dirty = False
        self._undo.clear()
        self._redo.clear()
        self._last_key = None
        self.projectReplaced.emit()
        self.projectChanged.emit()
        self.mediaBinChanged.emit()
        self.selectionChanged.emit()
        self.timeChanged.emit(0.0)

    # ---- editing helpers -------------------------------------------------
    def free_lane(self, kind: str, start: float, end: float, preferred: int = 0) -> int:
        items = self.project.list_for(kind)
        lane = max(0, preferred)
        while True:
            if not any(it.lane == lane and it.start < end and start < it.end for it in items):
                return lane
            lane += 1
