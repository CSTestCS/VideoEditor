"""Preview canvas with direct manipulation of text, images and motion paths."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .. import bezier
from ..compositor import Compositor
from ..model import ImageOverlay, TextOverlay
from .state import EditorState

HANDLE_R = 7
HANDLE_COLORS = {"p0": QColor("#3ddc84"), "p3": QColor("#ff5c5c"),
                 "p1": QColor("#ffd54a"), "p2": QColor("#ffd54a")}


class PreviewWidget(QWidget):
    statusMessage = Signal(str)

    def __init__(self, state: EditorState, parent=None):
        super().__init__(parent)
        self.state = state
        self.comp = Compositor()
        self.frame: Optional[QImage] = None
        self.setMinimumSize(320, 180)
        self.setMouseTracking(True)
        self._drag = None  # (what, start_norm, orig)
        self._pending = False
        self.max_preview_h = 720
        state.projectChanged.connect(self.request_render)
        state.timeChanged.connect(lambda _t: self.request_render())
        state.selectionChanged.connect(self.update)
        state.projectReplaced.connect(self._reset_readers)

    def _reset_readers(self):
        self.comp.close()
        self.comp = Compositor()

    # ---- rendering -------------------------------------------------------
    def frame_rect(self) -> QRectF:
        p = self.state.project
        w, h = self.width() - 16, self.height() - 16
        s = min(w / p.width, h / p.height)
        fw, fh = p.width * s, p.height * s
        return QRectF((self.width() - fw) / 2, (self.height() - fh) / 2, fw, fh)

    def request_render(self):
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.render_now)

    def render_now(self):
        self._pending = False
        r = self.frame_rect()
        p = self.state.project
        dpr = self.devicePixelRatioF()
        h = int(min(r.height() * dpr, self.max_preview_h, p.height))
        h = max(2, h)
        w = max(2, int(round(h * p.width / p.height)))
        try:
            self.frame = self.comp.render(p, self.state.time, w, h)
        except Exception as ex:  # keep the UI alive on decode errors
            self.statusMessage.emit(f"Preview error: {ex}")
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.request_render()

    # ---- coordinate helpers ---------------------------------------------
    def to_norm(self, pos: QPointF) -> QPointF:
        r = self.frame_rect()
        return QPointF((pos.x() - r.left()) / r.width(), (pos.y() - r.top()) / r.height())

    def to_screen(self, x: float, y: float) -> QPointF:
        r = self.frame_rect()
        return QPointF(r.left() + x * r.width(), r.top() + y * r.height())

    def _item_rect(self, it) -> Optional[QRectF]:
        r = self.frame_rect()
        p = self.state.project
        t = self.state.time
        if isinstance(it, ImageOverlay):
            if it.animate and not (it.start <= t < it.end):
                t = min(max(t, it.start), it.end)
            rect = self.comp.image_rect(p, it, t, int(r.width()), int(r.height()))
        else:
            rect = self.comp.text_rect(p, it, t, int(r.width()), int(r.height()))
        return rect.translated(r.topLeft()) if rect is not None else None

    # ---- painting --------------------------------------------------------
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#101114"))
        r = self.frame_rect()
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if self.frame is not None:
            p.drawImage(r, self.frame)
        else:
            p.fillRect(r, QColor(self.state.project.background))
        p.setRenderHint(QPainter.Antialiasing)
        kind, it = self.state.selected_item()
        if kind in ("image", "text"):
            self._paint_selection(p, kind, it)
        if not self.state.project.video_clips and not self.state.project.image_overlays \
                and not self.state.project.text_overlays:
            p.setPen(QColor("#777a85"))
            f = QFont(self.font())
            f.setPointSize(11)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter,
                       "Import media (File › Import or drag files here),\n"
                       "then double-click items in the Media panel to add them to the timeline.")
        p.end()

    def _paint_selection(self, p: QPainter, kind, it):
        t = self.state.time
        active = it.start <= t < it.end
        if isinstance(it, ImageOverlay) and it.animate:
            pts = [it.p0, it.p1, it.p2, it.p3]
            path = QPainterPath()
            samples = bezier.sample(pts, 80)
            path.moveTo(self.to_screen(*samples[0]))
            for s in samples[1:]:
                path.lineTo(self.to_screen(*s))
            p.setPen(QPen(QColor(0, 0, 0, 160), 4))
            p.drawPath(path)
            p.setPen(QPen(QColor("#ffffff"), 2, Qt.DashLine))
            p.drawPath(path)
            p.setPen(QPen(QColor("#ffd54a"), 1))
            p.drawLine(self.to_screen(*it.p0), self.to_screen(*it.p1))
            p.drawLine(self.to_screen(*it.p3), self.to_screen(*it.p2))
            # ticks every 10% of the duration to show speed along the path
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 200))
            aspect = self.state.project.width / self.state.project.height
            for i in range(1, 10):
                x, y = bezier.position_on_path(pts, i / 10, it.easing, it.constant_speed, aspect)
                p.drawEllipse(self.to_screen(x, y), 2.5, 2.5)
            for name in ("p1", "p2", "p0", "p3"):
                c = self.to_screen(*getattr(it, name))
                p.setPen(QPen(QColor("#000000"), 1.5))
                p.setBrush(HANDLE_COLORS[name])
                if name in ("p1", "p2"):
                    p.drawEllipse(c, HANDLE_R - 1, HANDLE_R - 1)
                else:
                    p.drawRect(QRectF(c.x() - HANDLE_R, c.y() - HANDLE_R, 2 * HANDLE_R, 2 * HANDLE_R))
            p.setPen(QColor("#ffffff"))
            p0, p3 = self.to_screen(*it.p0), self.to_screen(*it.p3)
            p.drawText(p0 + QPointF(10, -10), "Start")
            p.drawText(p3 + QPointF(10, -10), "End")
        rect = self._item_rect(it)
        if rect is not None:
            pen = QPen(QColor("#4da3ff") if active else QColor(77, 163, 255, 90), 1.5, Qt.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(rect)

    # ---- interaction -----------------------------------------------------
    def _handle_at(self, it: ImageOverlay, pos: QPointF) -> Optional[str]:
        for name in ("p0", "p3", "p1", "p2"):
            c = self.to_screen(*getattr(it, name))
            if (c - pos).manhattanLength() <= HANDLE_R * 2:
                return name
        return None

    def _pick(self, pos: QPointF):
        """Topmost visible overlay under the cursor."""
        t = self.state.time
        p = self.state.project
        cands = [("text", o) for o in sorted(p.text_overlays, key=lambda o: -o.lane)] + \
                [("image", o) for o in sorted(p.image_overlays, key=lambda o: -o.lane)]
        for kind, o in cands:
            if o.start <= t < o.end:
                rect = self._item_rect(o)
                if rect is not None and rect.contains(pos):
                    return kind, o
        return None, None

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        kind, it = self.state.selected_item()
        if isinstance(it, ImageOverlay) and it.animate:
            h = self._handle_at(it, pos)
            if h:
                self._drag = (h, self.to_norm(pos), list(getattr(it, h)), it.id)
                return
        rect = self._item_rect(it) if kind in ("image", "text") else None
        if rect is None or not rect.contains(pos):
            kind, it = self._pick(pos)
            self.state.select(it.id if it else None)
        if it is not None and kind in ("image", "text"):
            if isinstance(it, ImageOverlay) and it.animate:
                orig = [list(it.p0), list(it.p1), list(it.p2), list(it.p3)]
            else:
                orig = [it.x, it.y]
            self._drag = ("body", self.to_norm(pos), orig, it.id)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if not self._drag:
            kind, it = self.state.selected_item()
            cur = Qt.ArrowCursor
            if isinstance(it, ImageOverlay) and it.animate and self._handle_at(it, pos):
                cur = Qt.CrossCursor
            elif kind in ("image", "text"):
                rect = self._item_rect(it)
                if rect is not None and rect.contains(pos):
                    cur = Qt.SizeAllCursor
            self.setCursor(QCursor(cur))
            return
        what, start, orig, item_id = self._drag
        kind, it = self.state.project.find(item_id)
        if it is None:
            return
        n = self.to_norm(pos)
        dx, dy = n.x() - start.x(), n.y() - start.y()
        if e.modifiers() & Qt.ShiftModifier:  # constrain to an axis
            if abs(dx) > abs(dy):
                dy = 0
            else:
                dx = 0
        self.state.checkpoint(f"preview-drag:{item_id}:{what}")
        if what == "body":
            if isinstance(it, ImageOverlay) and it.animate:
                for name, o in zip(("p0", "p1", "p2", "p3"), orig):
                    setattr(it, name, [o[0] + dx, o[1] + dy])
                it.x, it.y = it.p0
            else:
                nx, ny = orig[0] + dx, orig[1] + dy
                # snap to centre lines
                if abs(nx - 0.5) < 0.012:
                    nx = 0.5
                if abs(ny - 0.5) < 0.012:
                    ny = 0.5
                it.x, it.y = nx, ny
        else:
            setattr(it, what, [orig[0] + dx, orig[1] + dy])
            if what == "p0":
                it.x, it.y = it.p0
        self.state.changed()

    def mouseReleaseEvent(self, e):
        if self._drag:
            self._drag = None
            self.state.end_edit()

    def wheelEvent(self, e):
        kind, it = self.state.selected_item()
        rect = self._item_rect(it) if kind in ("image", "text") else None
        if rect is None or not rect.contains(e.position()):
            return super().wheelEvent(e)
        f = 1.05 if e.angleDelta().y() > 0 else 1 / 1.05
        self.state.checkpoint(f"wheel:{it.id}")
        if isinstance(it, ImageOverlay):
            it.scale = max(0.01, min(5.0, it.scale * f))
        else:
            it.font_size = max(6.0, min(600.0, it.font_size * f))
        self.state.changed()
