"""Multi-track timeline widget."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (QBrush, QColor, QCursor, QFont, QPainter, QPainterPath, QPen,
                           QPolygonF)
from PySide6.QtWidgets import QMenu, QScrollBar, QVBoxLayout, QHBoxLayout, QWidget

from ..model import MIN_CLIP
from .state import EditorState
from .thumbs import PEAKS_PER_SEC, ThumbnailService

RULER_H = 28
HEADER_W = 92
EDGE = 7
SNAP_PX = 8

KIND_COLORS = {
    "video": QColor("#3b6fd1"),
    "image": QColor("#2f9e6a"),
    "text": QColor("#d08a26"),
    "audio": QColor("#8a4fc9"),
}
ROW_H = {"video": 58, "image": 36, "text": 36, "audio": 44}
KIND_LABEL = {"video": "Video", "image": "Images", "text": "Text", "audio": "Audio"}


@dataclass
class Row:
    kind: str
    lane: int
    y: float
    h: float


@dataclass
class Drag:
    item_id: str
    kind: str
    mode: str  # move | left | right
    press_x: float
    orig: dict
    started: bool = False
    drop_index: int = -1


def fmt_time(t: float, precise: bool = False) -> str:
    t = max(0.0, t)
    m, s = divmod(t, 60)
    if precise:
        return f"{int(m):02d}:{s:05.2f}"
    return f"{int(m):02d}:{int(s):02d}"


class TimelineCanvas(QWidget):
    filesDropped = Signal(list, float, str, int)  # paths, time, row kind, lane
    requestSplit = Signal()
    requestDelete = Signal()
    requestDuplicate = Signal()

    def __init__(self, state: EditorState, thumbs: ThumbnailService, parent=None):
        super().__init__(parent)
        self.state = state
        self.thumbs = thumbs
        self.pps = 60.0  # pixels per second
        self.scroll_x = 0.0
        self.scroll_y = 0.0
        self.drag: Optional[Drag] = None
        self.scrubbing = False
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumHeight(180)
        self.hbar: Optional[QScrollBar] = None
        self.vbar: Optional[QScrollBar] = None
        self._drop_hint: Optional[Tuple[float, str, int]] = None
        thumbs.updated.connect(self.update)

    # ---- geometry --------------------------------------------------------
    def lanes(self, kind: str) -> int:
        items = self.state.project.list_for(kind)
        return (max((i.lane for i in items), default=-1) + 2) if items else 1

    def rows(self) -> List[Row]:
        rows = []
        y = RULER_H - self.scroll_y
        for kind in ("video", "image", "text", "audio"):
            n = 1 if kind == "video" else self.lanes(kind)
            for lane in range(n):
                rows.append(Row(kind, lane, y, ROW_H[kind]))
                y += ROW_H[kind]
        return rows

    def content_height(self) -> float:
        return sum(r.h for r in self.rows()) + RULER_H

    def t2x(self, t: float) -> float:
        return HEADER_W + t * self.pps - self.scroll_x

    def x2t(self, x: float) -> float:
        return max(0.0, (x - HEADER_W + self.scroll_x) / self.pps)

    def row_at(self, y: float) -> Optional[Row]:
        for r in self.rows():
            if r.y <= y < r.y + r.h:
                return r
        return None

    def item_rects(self):
        """Yield (kind, item, QRectF) for every item on the timeline."""
        rows = {(r.kind, r.lane): r for r in self.rows()}
        p = self.state.project
        vr = rows[("video", 0)]
        t = 0.0
        for c in p.video_clips:
            yield "video", c, QRectF(self.t2x(t), vr.y + 3, c.duration * self.pps, vr.h - 6)
            t += c.duration
        for kind in ("image", "text", "audio"):
            for it in p.list_for(kind):
                r = rows.get((kind, it.lane))
                if r is None:
                    continue
                yield kind, it, QRectF(self.t2x(it.start), r.y + 3, it.duration * self.pps, r.h - 6)

    def hit(self, pos: QPointF):
        found = None
        for kind, it, rect in self.item_rects():
            if rect.adjusted(-2, 0, 2, 0).contains(pos):
                found = (kind, it, rect)
        return found

    def update_scrollbars(self):
        p = self.state.project
        total = max(p.duration() + 10, 30) * self.pps
        vis = max(1, self.width() - HEADER_W)
        if self.hbar:
            self.hbar.blockSignals(True)
            self.hbar.setRange(0, int(max(0, total - vis)))
            self.hbar.setPageStep(int(vis))
            self.hbar.setSingleStep(20)
            self.hbar.setValue(int(self.scroll_x))
            self.hbar.blockSignals(False)
        if self.vbar:
            ch = self.content_height() + self.scroll_y
            self.vbar.blockSignals(True)
            self.vbar.setRange(0, int(max(0, ch - self.height())))
            self.vbar.setPageStep(self.height())
            self.vbar.setValue(int(self.scroll_y))
            self.vbar.setVisible(ch > self.height() + 1)
            self.vbar.blockSignals(False)

    def set_scroll_x(self, v):
        self.scroll_x = max(0.0, float(v))
        self.update()

    def set_scroll_y(self, v):
        self.scroll_y = max(0.0, float(v))
        self.update()

    def zoom(self, factor: float, anchor_x: Optional[float] = None):
        if anchor_x is None:
            anchor_x = self.t2x(self.state.time)
        t = self.x2t(anchor_x)
        self.pps = max(4.0, min(800.0, self.pps * factor))
        self.scroll_x = max(0.0, HEADER_W + t * self.pps - anchor_x)
        self.update_scrollbars()
        self.update()

    def zoom_to_fit(self):
        d = max(5.0, self.state.project.duration())
        self.pps = max(4.0, min(800.0, (self.width() - HEADER_W - 30) / d))
        self.scroll_x = 0
        self.update_scrollbars()
        self.update()

    def ensure_visible(self, t: float):
        x = self.t2x(t)
        if x > self.width() - 30:
            self.scroll_x += x - HEADER_W - 40
        elif x < HEADER_W:
            self.scroll_x = max(0.0, t * self.pps - 40)
        else:
            return
        self.update_scrollbars()

    # ---- painting --------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#1e1f24"))
        rows = self.rows()

        for i, r in enumerate(rows):
            col = QColor("#26272d") if i % 2 == 0 else QColor("#2a2b32")
            p.fillRect(QRectF(HEADER_W, r.y, w - HEADER_W, r.h), col)
            p.setPen(QColor("#1a1a1e"))
            p.drawLine(QPointF(0, r.y + r.h), QPointF(w, r.y + r.h))

        if self._drop_hint:
            t, kind, lane = self._drop_hint
            for r in rows:
                if r.kind == kind and (kind == "video" or r.lane == lane):
                    p.fillRect(QRectF(HEADER_W, r.y, w - HEADER_W, r.h), QColor(255, 255, 255, 18))
            x = self.t2x(t)
            p.setPen(QPen(QColor("#ffffff"), 2, Qt.DashLine))
            p.drawLine(QPointF(x, RULER_H), QPointF(x, h))

        p.setClipRect(QRectF(HEADER_W, RULER_H, w - HEADER_W, h - RULER_H))
        for kind, it, rect in self.item_rects():
            if rect.right() < HEADER_W or rect.left() > w:
                continue
            self._paint_item(p, kind, it, rect)
        if self.drag and self.drag.kind == "video" and self.drag.mode == "move" and self.drag.drop_index >= 0:
            t = sum(c.duration for c in self.state.project.video_clips[: self.drag.drop_index])
            vr = rows[0]
            x = self.t2x(t)
            p.setPen(QPen(QColor("#ffd54a"), 3))
            p.drawLine(QPointF(x, vr.y), QPointF(x, vr.y + vr.h))
        p.setClipping(False)

        # track headers
        p.fillRect(QRectF(0, RULER_H, HEADER_W, h), QColor("#18191d"))
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        for r in rows:
            if r.y + r.h < RULER_H:
                continue
            p.fillRect(QRectF(0, r.y + 2, 4, r.h - 4), KIND_COLORS[r.kind])
            p.setPen(QColor("#c9cbd3"))
            label = KIND_LABEL[r.kind] + ("" if r.kind == "video" else f" {r.lane + 1}")
            p.drawText(QRectF(10, r.y, HEADER_W - 12, r.h), Qt.AlignVCenter | Qt.AlignLeft, label)
        p.setPen(QColor("#33343b"))
        p.drawLine(QPointF(HEADER_W, RULER_H), QPointF(HEADER_W, h))

        self._paint_ruler(p, w)

        x = self.t2x(self.state.time)
        if x >= HEADER_W:
            p.setPen(QPen(QColor("#ff4d4d"), 2))
            p.drawLine(QPointF(x, 12), QPointF(x, h))
            p.setBrush(QColor("#ff4d4d"))
            p.setPen(Qt.NoPen)
            p.drawPolygon(QPolygonF([QPointF(x - 6, 4), QPointF(x + 6, 4), QPointF(x + 6, 12),
                                     QPointF(x, 18), QPointF(x - 6, 12)]))
        p.end()

    def _paint_ruler(self, p: QPainter, w: int):
        p.fillRect(QRectF(0, 0, w, RULER_H), QColor("#141519"))
        steps = [0.1, 0.25, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600]
        major = next((s for s in steps if s * self.pps >= 70), 600)
        minor = major / 5
        t0 = self.x2t(HEADER_W)
        t1 = self.x2t(w)
        p.setPen(QColor("#5c5e68"))
        k = math.floor(t0 / minor)
        while k * minor <= t1:
            t = k * minor
            x = self.t2x(t)
            if x >= HEADER_W:
                is_major = abs(t / major - round(t / major)) < 1e-6
                p.setPen(QColor("#8a8c96") if is_major else QColor("#4a4c55"))
                p.drawLine(QPointF(x, RULER_H - (12 if is_major else 5)), QPointF(x, RULER_H))
                if is_major:
                    p.setPen(QColor("#c9cbd3"))
                    label = fmt_time(t, precise=major < 1)
                    p.drawText(QPointF(x + 3, 12), label)
            k += 1
        p.fillRect(QRectF(0, 0, HEADER_W, RULER_H), QColor("#141519"))
        p.setPen(QColor("#ff8a8a"))
        p.drawText(QRectF(6, 0, HEADER_W - 8, RULER_H), Qt.AlignVCenter, fmt_time(self.state.time, True))

    def _paint_item(self, p: QPainter, kind: str, it, rect: QRectF):
        selected = it.id == self.state.selected
        base = KIND_COLORS[kind]
        p.save()
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        p.fillPath(path, base.darker(140) if not selected else base)
        p.setClipPath(path, Qt.IntersectClip)

        if kind == "video":
            th = rect.height() - 16
            img = self.thumbs.thumbnail(it.path, it.in_point, int(th))
            if img is not None and rect.width() > 30:
                x = rect.left()
                step = max(img.width(), 1)
                while x < rect.right():
                    if x + step > HEADER_W:
                        p.setOpacity(0.55 if not selected else 0.8)
                        p.drawImage(QPointF(x, rect.top() + 14), img)
                    x += step
                p.setOpacity(1.0)
        elif kind == "audio":
            self._paint_wave(p, it, rect)

        # fades
        fi = getattr(it, "fade_in", 0) * self.pps
        fo = getattr(it, "fade_out", 0) * self.pps
        p.setPen(QPen(QColor(255, 255, 255, 140), 1))
        if fi > 1:
            p.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.left() + fi, rect.top()))
        if fo > 1:
            p.drawLine(QPointF(rect.right() - fo, rect.top()), QPointF(rect.right(), rect.bottom()))

        p.setPen(QColor("#ffffff"))
        f = QFont(self.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        label = it.name
        if kind == "image" and it.animate:
            label = "➿ " + label
        if kind == "video" and it.muted:
            label = "\U0001F507 " + label
        tx = max(rect.left(), HEADER_W) + 5
        p.drawText(QRectF(tx, rect.top() + 1, max(0, rect.right() - tx - 4), 14),
                   Qt.AlignLeft | Qt.AlignVCenter, label)
        p.restore()
        p.setPen(QPen(QColor("#ffffff") if selected else base.lighter(130), 2 if selected else 1))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect, 4, 4)
        if selected and rect.width() > 16:
            p.fillRect(QRectF(rect.left(), rect.top() + 6, 3, rect.height() - 12), QColor("#ffffff"))
            p.fillRect(QRectF(rect.right() - 3, rect.top() + 6, 3, rect.height() - 12), QColor("#ffffff"))

    def _paint_wave(self, p: QPainter, it, rect: QRectF):
        peaks = self.thumbs.waveform(it.path)
        if peaks is None or len(peaks) == 0:
            return
        mid = rect.top() + 14 + (rect.height() - 14) / 2
        amp = (rect.height() - 18) / 2
        p.setPen(QPen(QColor(255, 255, 255, 110), 1))
        x0 = max(rect.left(), HEADER_W)
        x1 = min(rect.right(), self.width())
        x = x0
        while x < x1:
            t = it.in_point + (x - rect.left()) / self.pps
            i = int(t * PEAKS_PER_SEC)
            j = max(i + 1, int((t + 1.0 / self.pps) * PEAKS_PER_SEC))
            if 0 <= i < len(peaks):
                v = float(peaks[i:j].max()) * amp * min(1.5, it.volume)
                p.drawLine(QPointF(x, mid - v), QPointF(x, mid + v))
            x += 1

    # ---- interaction -----------------------------------------------------
    def _snap(self, t: float, exclude_id: str) -> float:
        p = self.state.project
        cands = [0.0, self.state.time]
        acc = 0.0
        for c in p.video_clips:
            acc += c.duration
            cands.append(acc)
        for kind in ("image", "text", "audio"):
            for it in p.list_for(kind):
                if it.id != exclude_id:
                    cands += [it.start, it.end]
        best, bd = t, SNAP_PX / self.pps
        for c in cands:
            if abs(c - t) < bd:
                best, bd = c, abs(c - t)
        return best

    def mousePressEvent(self, e):
        self.setFocus()
        pos = e.position()
        if e.button() == Qt.RightButton:
            h = self.hit(pos)
            if h:
                self.state.select(h[1].id)
                self._context_menu(e.globalPosition().toPoint())
            return
        if e.button() != Qt.LeftButton:
            return
        if pos.y() < RULER_H or pos.x() < HEADER_W:
            self.scrubbing = True
            self.state.set_time(self.x2t(pos.x()))
            return
        h = self.hit(pos)
        if not h:
            self.state.select(None)
            self.scrubbing = True
            self.state.set_time(self.x2t(pos.x()))
            return
        kind, it, rect = h
        self.state.select(it.id)
        mode = "move"
        if rect.width() > 3 * EDGE:
            if abs(pos.x() - rect.left()) <= EDGE:
                mode = "left"
            elif abs(pos.x() - rect.right()) <= EDGE:
                mode = "right"
        orig = {k: getattr(it, k) for k in ("start", "duration", "in_point", "out_point", "lane")
                if hasattr(it, k)}
        self.drag = Drag(it.id, kind, mode, pos.x(), orig)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.scrubbing:
            self.state.set_time(self.x2t(pos.x()))
            return
        if not self.drag:
            h = self.hit(pos)
            cur = Qt.ArrowCursor
            if h and h[2].width() > 3 * EDGE and (abs(pos.x() - h[2].left()) <= EDGE or
                                                  abs(pos.x() - h[2].right()) <= EDGE):
                cur = Qt.SizeHorCursor
            elif h:
                cur = Qt.OpenHandCursor
            self.setCursor(QCursor(cur))
            return
        d = self.drag
        if not d.started:
            if abs(pos.x() - d.press_x) < 3:
                return
            self.state.checkpoint()
            d.started = True
        kind, it = self.state.project.find(d.item_id)
        if it is None:
            return
        dt = (pos.x() - d.press_x) / self.pps
        o = d.orig
        if kind == "video":
            if d.mode == "move":
                mt = self.x2t(pos.x())
                acc, idx = 0.0, len(self.state.project.video_clips)
                for i, c in enumerate(self.state.project.video_clips):
                    if mt < acc + c.duration / 2:
                        idx = i
                        break
                    acc += c.duration
                d.drop_index = idx
            elif d.mode == "left":
                it.in_point = min(max(0.0, o["in_point"] + dt), it.out_point - MIN_CLIP)
            else:
                it.out_point = max(min(it.source_duration, o["out_point"] + dt), it.in_point + MIN_CLIP)
        else:
            if d.mode == "move":
                start = max(0.0, o["start"] + dt)
                s1 = self._snap(start, it.id)
                s2 = self._snap(start + it.duration, it.id) - it.duration
                start = s1 if abs(s1 - start) <= abs(s2 - start) else max(0.0, s2)
                it.start = start
                row = self.row_at(pos.y())
                if row and row.kind == kind:
                    it.lane = row.lane
            elif d.mode == "left":
                lo = -o["start"]
                if kind == "audio":
                    lo = max(lo, -o["in_point"])
                hi = o["duration"] - MIN_CLIP if kind != "audio" else (o["out_point"] - o["in_point"]) - MIN_CLIP
                new_start = self._snap(o["start"] + dt, it.id)
                delta = min(max(new_start - o["start"], lo), hi)
                it.start = o["start"] + delta
                if kind == "audio":
                    it.in_point = o["in_point"] + delta
                else:
                    it.duration = o["duration"] - delta
            else:
                if kind == "audio":
                    end = self._snap(o["start"] + (o["out_point"] - o["in_point"]) + dt, it.id)
                    it.out_point = min(it.source_duration, max(it.in_point + MIN_CLIP,
                                                               it.in_point + end - it.start))
                else:
                    end = self._snap(o["start"] + o["duration"] + dt, it.id)
                    it.duration = max(MIN_CLIP, end - it.start)
        self.state.changed()

    def mouseReleaseEvent(self, e):
        if self.scrubbing:
            self.scrubbing = False
            return
        d, self.drag = self.drag, None
        if d and d.started:
            if d.kind == "video" and d.mode == "move" and d.drop_index >= 0:
                clips = self.state.project.video_clips
                kind, it = self.state.project.find(d.item_id)
                if it is not None:
                    old = clips.index(it)
                    new = d.drop_index - (1 if d.drop_index > old else 0)
                    if new != old:
                        clips.pop(old)
                        clips.insert(new, it)
            self.state.end_edit()
            self.state.changed()
        self.update()

    def mouseDoubleClickEvent(self, e):
        h = self.hit(e.position())
        if h:
            kind, it, rect = h
            self.state.set_time(self.x2t(e.position().x()))

    def wheelEvent(self, e):
        dy = e.angleDelta().y() or e.angleDelta().x()
        if e.modifiers() & Qt.ControlModifier:
            self.zoom(1.15 if dy > 0 else 1 / 1.15, e.position().x())
        elif e.modifiers() & Qt.ShiftModifier:
            self.scroll_y = max(0.0, self.scroll_y - dy / 2)
            self.update_scrollbars()
            self.update()
        else:
            self.scroll_x = max(0.0, self.scroll_x - dy)
            self.update_scrollbars()
            self.update()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.requestDelete.emit()
        elif e.key() == Qt.Key_Left:
            self.state.set_time(self.state.time - 1.0 / self.state.project.fps)
        elif e.key() == Qt.Key_Right:
            self.state.set_time(self.state.time + 1.0 / self.state.project.fps)
        else:
            super().keyPressEvent(e)

    def _context_menu(self, gpos):
        m = QMenu(self)
        m.addAction("Split at playhead", self.requestSplit.emit)
        m.addAction("Duplicate", self.requestDuplicate.emit)
        m.addSeparator()
        m.addAction("Delete", self.requestDelete.emit)
        m.exec(gpos)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.update_scrollbars()

    # ---- drag & drop of files -------------------------------------------
    def _drop_target(self, pos: QPointF):
        row = self.row_at(pos.y())
        t = self.x2t(pos.x())
        return t, (row.kind if row else ""), (row.lane if row else 0)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasUrls():
            self._drop_hint = self._drop_target(e.position())
            self.update()
            e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._drop_hint = None
        self.update()

    def dropEvent(self, e):
        self._drop_hint = None
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            t, kind, lane = self._drop_target(e.position())
            self.filesDropped.emit(paths, t, kind, lane)
            e.acceptProposedAction()
        self.update()


class TimelineWidget(QWidget):
    """Timeline canvas with scrollbars."""

    def __init__(self, state: EditorState, thumbs: ThumbnailService, parent=None):
        super().__init__(parent)
        self.canvas = TimelineCanvas(state, thumbs)
        self.hbar = QScrollBar(Qt.Horizontal)
        self.vbar = QScrollBar(Qt.Vertical)
        self.canvas.hbar, self.canvas.vbar = self.hbar, self.vbar
        self.hbar.valueChanged.connect(self.canvas.set_scroll_x)
        self.vbar.valueChanged.connect(self.canvas.set_scroll_y)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(0)
        top.addWidget(self.canvas, 1)
        top.addWidget(self.vbar)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addLayout(top, 1)
        lay.addWidget(self.hbar)
        state.projectChanged.connect(self._refresh)
        state.selectionChanged.connect(self.canvas.update)
        state.timeChanged.connect(lambda _t: self.canvas.update())

    def _refresh(self):
        self.canvas.update_scrollbars()
        self.canvas.update()
