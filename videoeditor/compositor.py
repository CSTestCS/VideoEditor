"""Renders a single frame of the project at a given time.

The same code is used for the on-screen preview and for the final export, so
what you see is what you get.
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from .bezier import position_on_path
from .media import ImageCache, ReaderPool
from .model import ImageOverlay, Project, TextOverlay, fade_factor


def _ease_out_back(u: float) -> float:
    c1, c3 = 1.70158, 2.70158
    u = max(0.0, min(1.0, u)) - 1
    return 1 + c3 * u ** 3 + c1 * u ** 2


class Compositor:
    def __init__(self):
        self.readers = ReaderPool()
        self.images = ImageCache()

    def close(self):
        self.readers.close()

    # ---- geometry helpers (used by the preview for hit-testing) -----------
    def image_center(self, project: Project, ov: ImageOverlay, t: float) -> Tuple[float, float]:
        if ov.animate:
            u = (t - ov.start) / ov.duration if ov.duration > 0 else 0.0
            return position_on_path((ov.p0, ov.p1, ov.p2, ov.p3), max(0.0, min(1.0, u)),
                                    ov.easing, ov.constant_speed, project.width / project.height)
        return ov.x, ov.y

    def image_rect(self, project: Project, ov: ImageOverlay, t: float, w: int, h: int) -> Optional[QRectF]:
        src = self.images.source(ov.path)
        if src is None or src.width() == 0:
            return None
        cx, cy = self.image_center(project, ov, t)
        iw = max(1.0, ov.scale * w)
        ih = iw * src.height() / src.width()
        return QRectF(cx * w - iw / 2, cy * h - ih / 2, iw, ih)

    def _text_font(self, ov: TextOverlay, scale: float) -> QFont:
        f = QFont(ov.font_family)
        f.setPixelSize(max(1, int(round(ov.font_size * scale))))
        f.setBold(ov.bold)
        f.setItalic(ov.italic)
        return f

    def _text_path(self, ov: TextOverlay, scale: float) -> Tuple[QPainterPath, QRectF]:
        font = self._text_font(ov, scale)
        fm = QFontMetricsF(font)
        lines = ov.text.split("\n") if ov.text else [""]
        line_h = fm.lineSpacing()
        path = QPainterPath()
        widths = [fm.horizontalAdvance(l) for l in lines]
        maxw = max(widths) if widths else 0
        total_h = line_h * len(lines)
        for i, (line, lw) in enumerate(zip(lines, widths)):
            x = -lw / 2
            y = -total_h / 2 + i * line_h + fm.ascent()
            path.addText(QPointF(x, y), font, line)
        box = QRectF(-maxw / 2, -total_h / 2, maxw, total_h)
        return path, box

    def text_rect(self, project: Project, ov: TextOverlay, t: float, w: int, h: int) -> QRectF:
        scale = h / project.height
        _, box = self._text_path(ov, scale)
        pad = (ov.outline_width + 12) * scale
        return box.translated(ov.x * w, ov.y * h).adjusted(-pad, -pad, pad, pad)

    # ---- rendering --------------------------------------------------------
    def render(self, project: Project, t: float, w: int, h: int,
               fmt: QImage.Format = QImage.Format_RGB32, skip_ids=()) -> QImage:
        img = QImage(w, h, fmt)
        img.fill(QColor(project.background))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        try:
            self._draw_video(p, project, t, w, h)
            for ov in sorted(project.image_overlays, key=lambda o: o.lane):
                if ov.start <= t < ov.end and ov.id not in skip_ids:
                    self._draw_image(p, project, ov, t, w, h)
            for ov in sorted(project.text_overlays, key=lambda o: o.lane):
                if ov.start <= t < ov.end and ov.id not in skip_ids:
                    self._draw_text(p, project, ov, t, w, h)
        finally:
            p.end()
        return img

    def _draw_video(self, p: QPainter, project: Project, t: float, w: int, h: int):
        clip, start = project.video_clip_at(t)
        if clip is None:
            return
        reader = self.readers.get(clip.path)
        if reader is None:
            return
        local = t - start
        src_t = clip.in_point + local
        frame = reader.image_at(src_t, w, h)
        if frame is None:
            return
        alpha = fade_factor(local, clip.duration, clip.fade_in, clip.fade_out)
        if alpha <= 0:
            return
        p.setOpacity(alpha)
        p.drawImage(QPointF((w - frame.width()) / 2, (h - frame.height()) / 2), frame)
        p.setOpacity(1.0)

    def _draw_image(self, p: QPainter, project: Project, ov: ImageOverlay, t: float, w: int, h: int):
        rect = self.image_rect(project, ov, t, w, h)
        if rect is None:
            return
        alpha = ov.opacity * fade_factor(t - ov.start, ov.duration, ov.fade_in, ov.fade_out)
        if alpha <= 0:
            return
        iw, ih = max(1, int(round(rect.width()))), max(1, int(round(rect.height())))
        src = self.images.scaled(ov.path, iw, ih)
        if src is None:
            return
        p.save()
        p.setOpacity(alpha)
        p.translate(rect.center())
        if ov.rotation:
            p.rotate(ov.rotation)
        p.drawImage(QPointF(-iw / 2, -ih / 2), src)
        p.restore()

    def text_anim(self, ov: TextOverlay, t: float, h: int):
        """(alpha, scale, dy) of a text overlay at time t."""
        local = t - ov.start
        alpha = fade_factor(local, ov.duration, ov.fade_in, ov.fade_out)
        intro = max(0.35, ov.fade_in)
        u = local / intro if intro > 0 else 1.0
        s, dy = 1.0, 0.0
        if ov.animation == "pop":
            s = 0.3 + 0.7 * _ease_out_back(u) if u < 1 else 1.0
        elif ov.animation == "slide_up":
            dy = (1 - min(1.0, u)) ** 3 * 0.08 * h if u < 1 else 0.0
        elif ov.animation == "zoom":
            s = 1.0 + 0.15 * (local / ov.duration if ov.duration > 0 else 0)
        return alpha, s, dy

    def _draw_text(self, p: QPainter, project: Project, ov: TextOverlay, t: float, w: int, h: int):
        alpha, s, dy = self.text_anim(ov, t, h)
        if alpha <= 0:
            return
        scale = h / project.height
        path, box = self._text_path(ov, scale)
        p.save()
        p.setOpacity(alpha)
        p.translate(ov.x * w, ov.y * h + dy)
        if s != 1.0:
            p.scale(max(0.01, s), max(0.01, s))
        if ov.background:
            pad = 16 * scale
            bg = QColor(ov.background_color)
            p.setPen(Qt.NoPen)
            p.setBrush(bg)
            p.drawRoundedRect(box.adjusted(-pad * 1.5, -pad, pad * 1.5, pad), pad, pad)
        if ov.outline_width > 0:
            pen = QPen(QColor(ov.outline_color), ov.outline_width * scale * 2)
            pen.setJoinStyle(Qt.RoundJoin)
            p.strokePath(path, pen)
        p.fillPath(path, QColor(ov.color))
        p.restore()

    # ---- overlay-only rendering (used by the export) ----------------------
    def _active(self, project: Project, t: float):
        imgs = [o for o in sorted(project.image_overlays, key=lambda o: o.lane) if o.start <= t < o.end]
        txts = [o for o in sorted(project.text_overlays, key=lambda o: o.lane) if o.start <= t < o.end]
        return imgs, txts

    def overlay_key(self, project: Project, t: float, w: int, h: int) -> tuple:
        """Changes whenever the overlay layer would look different at time t."""
        imgs, txts = self._active(project, t)
        key = []
        for o in imgs:
            a = o.opacity * fade_factor(t - o.start, o.duration, o.fade_in, o.fade_out)
            cx, cy = self.image_center(project, o, t)
            key.append((o.id, round(a * 255), round(cx * w * 4), round(cy * h * 4)))
        for o in txts:
            a, sc, dy = self.text_anim(o, t, h)
            key.append((o.id, round(a * 255), round(sc * 1000), round(dy * 4)))
        return tuple(key)

    def overlay_bounds(self, project: Project, items, w: int, h: int) -> QRectF:
        """Area of the frame that the given overlays can ever cover."""
        box = QRectF()
        for o in items:
            if isinstance(o, ImageOverlay):
                src = self.images.source(o.path)
                if src is None or src.width() == 0:
                    continue
                iw = max(1.0, o.scale * w)
                ih = iw * src.height() / src.width()
                if o.rotation % 180:
                    iw = ih = (iw * iw + ih * ih) ** 0.5
                n = 64 if o.animate else 0
                for i in range(n + 1):
                    t = o.start + (o.duration * i / n if n else 0)
                    cx, cy = self.image_center(project, o, t)
                    box = box.united(QRectF(cx * w - iw / 2, cy * h - ih / 2, iw, ih))
            else:
                r = self.text_rect(project, o, o.start, w, h)
                grow = 0.2 if o.animation in ("pop", "zoom") else 0.0
                r = r.adjusted(-r.width() * grow / 2, -r.height() * grow / 2,
                               r.width() * grow / 2, r.height() * grow / 2)
                if o.animation == "slide_up":
                    r = r.adjusted(0, 0, 0, 0.08 * h)
                box = box.united(r)
        return box.adjusted(-4, -4, 4, 4).intersected(QRectF(0, 0, w, h))

    def render_overlays(self, project: Project, t: float, w: int, h: int, bx: int, by: int,
                        bw: int, bh: int) -> QImage:
        """Transparent, premultiplied image of the text/image layer, cropped to a box."""
        img = QImage(bw, bh, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        imgs, txts = self._active(project, t)
        if imgs or txts:
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.setRenderHint(QPainter.TextAntialiasing, True)
            p.translate(-bx, -by)
            for o in imgs:
                self._draw_image(p, project, o, t, w, h)
            for o in txts:
                self._draw_text(p, project, o, t, w, h)
            p.end()
        return img
