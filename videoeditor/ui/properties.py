"""Inspector panel that edits the currently selected item."""
from __future__ import annotations

from typing import Callable, List

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFontComboBox,
                               QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from ..model import MIN_CLIP, AudioClip, ImageOverlay, TextOverlay, VideoClip
from .state import EditorState


class ColorButton(QPushButton):
    def __init__(self, alpha=False):
        super().__init__()
        self.alpha = alpha
        self._color = "#ffffff"
        self.on_change: Callable[[str], None] = lambda c: None
        self.clicked.connect(self._pick)
        self.setFixedHeight(24)

    def set_color(self, c: str):
        self._color = c
        q = QColor(c)
        txt = "#000" if q.lightness() > 140 else "#fff"
        self.setText(q.name(QColor.HexArgb if self.alpha else QColor.HexRgb).upper())
        self.setStyleSheet(f"background:{q.name()}; color:{txt}; border:1px solid #555; border-radius:3px;")

    def _pick(self):
        opts = QColorDialog.ShowAlphaChannel if self.alpha else QColorDialog.ColorDialogOption(0)
        c = QColorDialog.getColor(QColor(self._color), self, "Choose colour", opts)
        if c.isValid():
            name = c.name(QColor.HexArgb if self.alpha else QColor.HexRgb)
            self.set_color(name)
            self.on_change(name)


class PropertiesPanel(QScrollArea):
    def __init__(self, state: EditorState, actions: dict, parent=None):
        super().__init__(parent)
        self.state = state
        self.actions = actions  # name -> callable (split, delete, settings...)
        self.setWidgetResizable(True)
        self.setMinimumWidth(270)
        self._refreshers: List[Callable[[], None]] = []
        self._current = None
        state.selectionChanged.connect(self.rebuild)
        state.projectChanged.connect(self.refresh)
        self.rebuild()

    # ---- field factories -------------------------------------------------
    def _item(self):
        return self.state.project.find(self._current)[1] if self._current else None

    def _apply(self, field: str, fn):
        it = self._item()
        if it is None:
            return
        self.state.checkpoint(f"{it.id}:{field}")
        fn(it)
        self.state.changed()

    def spin(self, form, label, field, lo, hi, step=0.1, decimals=2, suffix=" s", factor=1.0,
             getter=None, setter=None):
        w = QDoubleSpinBox()
        w.setRange(lo, hi)
        w.setSingleStep(step)
        w.setDecimals(decimals)
        w.setSuffix(suffix)
        w.setKeyboardTracking(False)
        get = getter or (lambda it: getattr(it, field) * factor)
        put = setter or (lambda it, v: setattr(it, field, v / factor))

        def refresh():
            it = self._item()
            if it is not None:
                w.blockSignals(True)
                w.setValue(get(it))
                w.blockSignals(False)
        w.valueChanged.connect(lambda v: self._apply(field, lambda it: put(it, v)))
        self._refreshers.append(refresh)
        form.addRow(label, w)
        return w

    def check(self, form, label, field, on_set=None):
        w = QCheckBox(label)

        def refresh():
            it = self._item()
            if it is not None:
                w.blockSignals(True)
                w.setChecked(bool(getattr(it, field)))
                w.blockSignals(False)

        def setv(it, v):
            setattr(it, field, v)
            if on_set:
                on_set(it, v)
        w.toggled.connect(lambda v: self._apply(field, lambda it: setv(it, v)))
        self._refreshers.append(refresh)
        form.addRow("", w)
        return w

    def combo(self, form, label, field, options):
        w = QComboBox()
        for value, text in options:
            w.addItem(text, value)

        def refresh():
            it = self._item()
            if it is not None:
                w.blockSignals(True)
                idx = w.findData(getattr(it, field))
                w.setCurrentIndex(max(0, idx))
                w.blockSignals(False)
        w.currentIndexChanged.connect(
            lambda i: self._apply(field, lambda it: setattr(it, field, w.itemData(i))))
        self._refreshers.append(refresh)
        form.addRow(label, w)
        return w

    def color(self, form, label, field, alpha=False):
        w = ColorButton(alpha)
        w.on_change = lambda c: self._apply(field, lambda it: setattr(it, field, c))

        def refresh():
            it = self._item()
            if it is not None:
                w.set_color(getattr(it, field))
        self._refreshers.append(refresh)
        form.addRow(label, w)
        return w

    def buttons(self, layout, *items):
        row = QHBoxLayout()
        for text, fn in items:
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        layout.addLayout(row)

    def header(self, layout, title, subtitle=""):
        t = QLabel(title)
        f = QFont(self.font())
        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() + 2)
        t.setFont(f)
        layout.addWidget(t)
        if subtitle:
            s = QLabel(subtitle)
            s.setWordWrap(True)
            s.setStyleSheet("color:#9a9ca6;")
            layout.addWidget(s)

    def section(self, layout, title):
        l = QLabel(title.upper())
        l.setStyleSheet("color:#7f8aa3; font-weight:bold; margin-top:10px;")
        layout.addWidget(l)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        layout.addLayout(form)
        return form

    # ---- building --------------------------------------------------------
    def rebuild(self):
        self._refreshers = []
        self._current = self.state.selected
        root = QWidget()
        lay = QVBoxLayout(root)
        lay.setContentsMargins(10, 10, 10, 10)
        kind, it = self.state.selected_item()
        if kind == "video":
            self._build_video(lay, it)
        elif kind == "audio":
            self._build_audio(lay, it)
        elif kind == "text":
            self._build_text(lay, it)
        elif kind == "image":
            self._build_image(lay, it)
        else:
            self._build_project(lay)
        lay.addStretch(1)
        self.setWidget(root)
        self.refresh()

    def refresh(self):
        if self._current and self._item() is None:
            self.rebuild()
            return
        for r in self._refreshers:
            r()

    def _common_buttons(self, lay, split=False):
        items = []
        if split:
            items.append(("Split at playhead", self.actions["split"]))
        items += [("Duplicate", self.actions["duplicate"]), ("Delete", self.actions["delete"])]
        self.buttons(lay, *items)

    def _build_project(self, lay):
        p = self.state.project
        self.header(lay, "Project", "Select something on the timeline to edit it.")
        info = QLabel()
        info.setWordWrap(True)
        lay.addWidget(info)

        def refresh():
            pr = self.state.project
            info.setText(f"Resolution: {pr.width} × {pr.height}\nFrame rate: {pr.fps:g} fps\n"
                         f"Length: {pr.duration():.2f} s\n\n"
                         f"Video clips: {len(pr.video_clips)}   Audio: {len(pr.audio_clips)}\n"
                         f"Images: {len(pr.image_overlays)}   Text: {len(pr.text_overlays)}")
        self._refreshers.append(refresh)
        self.buttons(lay, ("Project settings…", self.actions["settings"]))
        self.buttons(lay, ("Add text", self.actions["add_text"]))
        tips = QLabel(
            "<b>Tips</b><br>"
            "• Drag clip edges on the timeline to trim.<br>"
            "• Drag video clips to reorder them.<br>"
            "• Drag text/images in the preview to position them; "
            "mouse-wheel over them to resize.<br>"
            "• Tick <i>Animate along path</i> on an image, then drag the green (start), "
            "red (end) and yellow (curve) handles in the preview. "
            "The clip's length on the timeline is the travel time.<br>"
            "• Ctrl+wheel zooms the timeline. Space plays/pauses.")
        tips.setWordWrap(True)
        tips.setStyleSheet("color:#9a9ca6; margin-top:12px;")
        lay.addWidget(tips)

    def _build_video(self, lay, it: VideoClip):
        self.header(lay, "Video clip", it.path)
        f = self.section(lay, "Trim")
        self.spin(f, "Start in source", "in_point", 0, it.source_duration, 0.04,
                  setter=lambda c, v: setattr(c, "in_point", min(v, c.out_point - MIN_CLIP)))
        self.spin(f, "End in source", "out_point", 0, it.source_duration, 0.04,
                  setter=lambda c, v: setattr(c, "out_point", max(v, c.in_point + MIN_CLIP)))
        dur = QLabel()
        self._refreshers.append(lambda: dur.setText(f"{self._item().duration:.2f} s  "
                                                    f"(source {self._item().source_duration:.2f} s)"))
        f.addRow("Length", dur)
        f = self.section(lay, "Fades (from/to black)")
        self.spin(f, "Fade in", "fade_in", 0, 30)
        self.spin(f, "Fade out", "fade_out", 0, 30)
        f = self.section(lay, "Audio")
        if it.has_audio:
            self.spin(f, "Volume", "volume", 0, 400, 5, 0, " %", factor=100)
            self.check(f, "Mute clip audio", "muted")
        else:
            f.addRow(QLabel("This clip has no audio."))
        self._common_buttons(lay, split=True)

    def _build_audio(self, lay, it: AudioClip):
        self.header(lay, "Audio clip", it.path)
        f = self.section(lay, "Timing")
        self.spin(f, "Starts at", "start", 0, 36000, 0.1)
        self.spin(f, "Start in source", "in_point", 0, it.source_duration, 0.1,
                  setter=lambda c, v: setattr(c, "in_point", min(v, c.out_point - MIN_CLIP)))
        self.spin(f, "End in source", "out_point", 0, it.source_duration, 0.1,
                  setter=lambda c, v: setattr(c, "out_point", max(v, c.in_point + MIN_CLIP)))
        f = self.section(lay, "Level")
        self.spin(f, "Volume", "volume", 0, 400, 5, 0, " %", factor=100)
        self.spin(f, "Fade in", "fade_in", 0, 60)
        self.spin(f, "Fade out", "fade_out", 0, 60)
        self._common_buttons(lay, split=True)

    def _build_text(self, lay, it: TextOverlay):
        self.header(lay, "Text")
        edit = QPlainTextEdit()
        edit.setFixedHeight(70)

        def refresh_text():
            obj = self._item()
            if obj is not None and edit.toPlainText() != obj.text:
                edit.blockSignals(True)
                edit.setPlainText(obj.text)
                edit.blockSignals(False)
        edit.textChanged.connect(
            lambda: self._apply("text", lambda o: setattr(o, "text", edit.toPlainText())))
        self._refreshers.append(refresh_text)
        lay.addWidget(edit)

        f = self.section(lay, "Timing")
        self.spin(f, "Appears at", "start", 0, 36000)
        self.spin(f, "Duration", "duration", MIN_CLIP, 36000)
        self.spin(f, "Fade in", "fade_in", 0, 30)
        self.spin(f, "Fade out", "fade_out", 0, 30)
        self.combo(f, "Entrance", "animation",
                   [("none", "None (fade only)"), ("pop", "Pop / bounce"),
                    ("slide_up", "Slide up"), ("zoom", "Slow zoom")])

        f = self.section(lay, "Style")
        fc = QFontComboBox()

        def refresh_font():
            obj = self._item()
            if obj is not None:
                fc.blockSignals(True)
                fc.setCurrentFont(QFont(obj.font_family))
                fc.blockSignals(False)
        fc.currentFontChanged.connect(
            lambda font: self._apply("font", lambda o: setattr(o, "font_family", font.family())))
        self._refreshers.append(refresh_font)
        f.addRow("Font", fc)
        self.spin(f, "Size", "font_size", 6, 600, 2, 0, " px")
        self.check(f, "Bold", "bold")
        self.check(f, "Italic", "italic")
        self.color(f, "Colour", "color")
        self.color(f, "Outline", "outline_color")
        self.spin(f, "Outline width", "outline_width", 0, 40, 0.5, 1, " px")
        self.check(f, "Background box", "background")
        self.color(f, "Box colour", "background_color", alpha=True)

        f = self.section(lay, "Position")
        self.spin(f, "X", "x", -50, 150, 1, 1, " %", factor=100)
        self.spin(f, "Y", "y", -50, 150, 1, 1, " %", factor=100)
        self.buttons(lay, ("Centre", lambda: self._apply("pos", lambda o: (setattr(o, "x", 0.5), setattr(o, "y", 0.5)))),
                     ("Lower third", lambda: self._apply("pos", lambda o: (setattr(o, "x", 0.5), setattr(o, "y", 0.82)))))
        self._common_buttons(lay)

    def _build_image(self, lay, it: ImageOverlay):
        self.header(lay, "Image", it.path)
        f = self.section(lay, "Timing")
        self.spin(f, "Appears at", "start", 0, 36000)
        self.spin(f, "Duration", "duration", MIN_CLIP, 36000)
        self.spin(f, "Fade in", "fade_in", 0, 30)
        self.spin(f, "Fade out", "fade_out", 0, 30)

        f = self.section(lay, "Look")
        self.spin(f, "Size (width)", "scale", 1, 500, 1, 1, " %", factor=100)
        self.spin(f, "Rotation", "rotation", -360, 360, 1, 1, "°")
        self.spin(f, "Opacity", "opacity", 0, 100, 5, 0, " %", factor=100)

        f = self.section(lay, "Position")
        sx = self.spin(f, "X", "x", -50, 150, 1, 1, " %", factor=100)
        sy = self.spin(f, "Y", "y", -50, 150, 1, 1, " %", factor=100)

        def on_animate(o, v):
            if v:
                o.reset_path_around(o.x, o.y)
        f = self.section(lay, "Motion path")
        self.check(f, "Animate along path", "animate", on_set=on_animate)
        hint = QLabel("Drag the handles in the preview: green = start, red = end, "
                      "yellow = curve shape. The image travels the path over its duration "
                      "on the timeline - stretch it to slow down, shorten it to speed up.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9a9ca6;")
        f.addRow(hint)
        ez = self.combo(f, "Easing", "easing", [("linear", "Linear"), ("ease_in", "Ease in"),
                                               ("ease_out", "Ease out"),
                                               ("ease_in_out", "Ease in & out")])
        cs = self.check(f, "Constant speed along curve", "constant_speed")
        pts = []
        for name, label in (("p0", "Start"), ("p3", "End")):
            for axis, ax in ((0, "X"), (1, "Y")):
                pts.append(self.spin(
                    f, f"{label} {ax}", f"{name}{ax}", -50, 150, 1, 1, " %",
                    getter=lambda o, n=name, a=axis: getattr(o, n)[a] * 100,
                    setter=lambda o, v, n=name, a=axis: self._set_pt(o, n, a, v / 100)))

        def straighten(o):
            o.p1 = [o.p0[0] + (o.p3[0] - o.p0[0]) / 3, o.p0[1] + (o.p3[1] - o.p0[1]) / 3]
            o.p2 = [o.p0[0] + 2 * (o.p3[0] - o.p0[0]) / 3, o.p0[1] + 2 * (o.p3[1] - o.p0[1]) / 3]
        btns = QWidget()
        bl = QHBoxLayout(btns)
        bl.setContentsMargins(0, 0, 0, 0)
        for text, fn in (("Straight line", straighten),
                         ("Reset curve", lambda o: o.reset_path_around(o.p0[0], o.p0[1]))):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, fn=fn: self._apply("path", fn))
            bl.addWidget(b)
        f.addRow(btns)

        def enable():
            o = self._item()
            if o is None:
                return
            for w in pts + [ez, cs, btns]:
                w.setEnabled(o.animate)
            sx.setEnabled(not o.animate)
            sy.setEnabled(not o.animate)
        self._refreshers.append(enable)
        self._common_buttons(lay)

    @staticmethod
    def _set_pt(o, name, axis, v):
        pt = list(getattr(o, name))
        pt[axis] = v
        setattr(o, name, pt)
        if name == "p0":
            o.x, o.y = o.p0
