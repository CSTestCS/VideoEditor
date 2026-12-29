"""Main application window."""
from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import threading
import time

from PySide6.QtCore import QObject, QSettings, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QProgressDialog, QPushButton, QSplitter, QStyle, QToolBar,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, APP_VERSION, PROJECT_EXT
from ..audio import render_audio_pcm
from ..encoders import ENCODER_NAMES
from ..media import AUDIO_EXTS, IMAGE_EXTS, VIDEO_EXTS
from ..model import MIN_CLIP, AudioClip, ImageOverlay, Project, TextOverlay, VideoClip, new_id
from .dialogs import ExportDialog, ExportWorker, ProjectSettingsDialog, start_export_thread
from .media_bin import MediaBin
from .preview import PreviewWidget
from .properties import PropertiesPanel
from .state import EditorState
from .thumbs import ThumbnailService
from .timeline import TimelineWidget, fmt_time

from .audio_player import PcmPlayer

MEDIA_FILTER = ("Media files (" + " ".join("*" + e for e in sorted(VIDEO_EXTS | AUDIO_EXTS | IMAGE_EXTS)) + ");;"
                "Video (" + " ".join("*" + e for e in sorted(VIDEO_EXTS)) + ");;"
                "Audio (" + " ".join("*" + e for e in sorted(AUDIO_EXTS)) + ");;"
                "Images (" + " ".join("*" + e for e in sorted(IMAGE_EXTS)) + ");;All files (*)")
PROJECT_FILTER = f"Clipcraft project (*{PROJECT_EXT})"


class _AudioDone(QObject):
    done = Signal(str, str, bool)  # signature, file, ok


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.state = EditorState()
        self.settings = QSettings("Clipcraft", "VideoEditor")
        self.thumbs = ThumbnailService(self)
        self.resize(1500, 900)

        actions = {"split": self.split_selected, "delete": self.delete_selected,
                   "duplicate": self.duplicate_selected, "settings": self.project_settings,
                   "add_text": self.add_text}
        self.preview = PreviewWidget(self.state)
        self.preview.statusMessage.connect(lambda m: self.statusBar().showMessage(m, 4000))
        self.props = PropertiesPanel(self.state, actions)
        self.bin = MediaBin(self.state)
        self.bin.addRequested.connect(lambda p: self.add_to_timeline(p))
        self.bin.importRequested.connect(self.import_media)
        self.timeline = TimelineWidget(self.state, self.thumbs)
        tc = self.timeline.canvas
        tc.filesDropped.connect(self.on_files_dropped)
        tc.requestDelete.connect(self.delete_selected)
        tc.requestSplit.connect(self.split_selected)
        tc.requestDuplicate.connect(self.duplicate_selected)

        # transport bar under the preview
        self.btn_play = QPushButton()
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.btn_play.clicked.connect(self.toggle_play)
        b_start = QPushButton()
        b_start.setIcon(self.style().standardIcon(QStyle.SP_MediaSkipBackward))
        b_start.clicked.connect(lambda: self.state.set_time(0))
        b_end = QPushButton()
        b_end.setIcon(self.style().standardIcon(QStyle.SP_MediaSkipForward))
        b_end.clicked.connect(lambda: self.state.set_time(self.state.project.duration()))
        self.time_label = QLabel()
        self.time_label.setStyleSheet("font-family: Consolas, monospace; font-size: 13px;")
        trow = QHBoxLayout()
        trow.addStretch(1)
        for b in (b_start, self.btn_play, b_end):
            b.setFixedWidth(44)
            trow.addWidget(b)
        trow.addSpacing(12)
        trow.addWidget(self.time_label)
        trow.addStretch(1)
        pv = QWidget()
        pvl = QVBoxLayout(pv)
        pvl.setContentsMargins(0, 0, 0, 4)
        pvl.addWidget(self.preview, 1)
        pvl.addLayout(trow)

        top = QSplitter(Qt.Horizontal)
        top.addWidget(self.bin)
        top.addWidget(pv)
        top.addWidget(self.props)
        top.setStretchFactor(0, 0)
        top.setStretchFactor(1, 1)
        top.setStretchFactor(2, 0)
        top.setSizes([300, 900, 320])
        main = QSplitter(Qt.Vertical)
        main.addWidget(top)
        main.addWidget(self.timeline)
        main.setStretchFactor(0, 3)
        main.setStretchFactor(1, 2)
        main.setSizes([560, 320])
        self.setCentralWidget(main)
        self.setAcceptDrops(True)

        self._export = None
        self._export_threads = {}  # QThread -> worker, kept alive until the thread stops
        self._build_actions()
        self.state.timeChanged.connect(self._update_time_label)
        self.state.projectChanged.connect(self._on_project_changed)
        self.state.projectChanged.connect(lambda: self._update_time_label(self.state.time))

        # playback
        self.playing = False
        self.play_timer = QTimer(self)
        self.play_timer.setInterval(15)
        self.play_timer.timeout.connect(self._tick)
        self._play_t0 = 0.0
        self._play_clock = 0.0
        self._tmpdir = tempfile.mkdtemp(prefix="clipcraft_")
        self._audio_sig = None
        self._audio_file = None
        self._audio_busy = False
        self._audio_done = _AudioDone()
        self._audio_done.done.connect(self._on_audio_ready, Qt.QueuedConnection)
        self.player = PcmPlayer(self) if PcmPlayer.available() else None

        self._update_title()
        self._update_time_label(0)
        self.statusBar().showMessage("Welcome! Import some media to get started.", 6000)

    # ---- actions & menus -------------------------------------------------
    def _act(self, text, slot, shortcut=None, icon=None, tip=None):
        a = QAction(text, self)
        if icon is not None:
            a.setIcon(self.style().standardIcon(icon))
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(tip)
        a.triggered.connect(slot)
        self.addAction(a)
        return a

    def _build_actions(self):
        A = self._act
        self.a_new = A("&New project", self.new_project, QKeySequence.New, QStyle.SP_FileIcon)
        self.a_open = A("&Open project…", self.open_project, QKeySequence.Open, QStyle.SP_DialogOpenButton)
        self.a_save = A("&Save project", self.save_project, QKeySequence.Save, QStyle.SP_DialogSaveButton)
        self.a_save_as = A("Save project &as…", self.save_project_as, QKeySequence("Ctrl+Shift+S"))
        self.a_import = A("&Import media…", self.import_media, QKeySequence("Ctrl+I"),
                          QStyle.SP_DirOpenIcon, "Import videos, audio and images")
        self.a_export = A("&Export MP4…", self.export_video, QKeySequence("Ctrl+E"),
                          QStyle.SP_DriveHDIcon, "Render the project to an .mp4 file")
        self.a_quit = A("E&xit", self.close, QKeySequence.Quit)
        self.a_undo = A("&Undo", self.state.undo, QKeySequence.Undo, QStyle.SP_ArrowBack)
        self.a_redo = A("&Redo", self.state.redo, QKeySequence("Ctrl+Y"), QStyle.SP_ArrowForward)
        self.a_split = A("&Split at playhead", self.split_selected, QKeySequence("S"),
                         tip="Split the selected clip (or the video clip under the playhead)")
        self.a_dup = A("D&uplicate", self.duplicate_selected, QKeySequence("Ctrl+D"))
        self.a_del = A("&Delete", self.delete_selected, QKeySequence.Delete, QStyle.SP_TrashIcon)
        self.a_text = A("Add &text", self.add_text, QKeySequence("T"), tip="Add splash text at the playhead")
        self.a_settings = A("&Project settings…", self.project_settings)
        self.a_play = A("Play / Pause", self.toggle_play, QKeySequence(Qt.Key_Space))
        self.a_home = A("Go to start", lambda: self.state.set_time(0), QKeySequence(Qt.Key_Home))
        self.a_end = A("Go to end", lambda: self.state.set_time(self.state.project.duration()),
                       QKeySequence(Qt.Key_End))
        self.a_zin = A("Zoom in", lambda: self.timeline.canvas.zoom(1.3), QKeySequence("Ctrl+="))
        self.a_zout = A("Zoom out", lambda: self.timeline.canvas.zoom(1 / 1.3), QKeySequence("Ctrl+-"))
        self.a_zfit = A("Zoom to fit", self.timeline.canvas.zoom_to_fit, QKeySequence("Ctrl+0"))
        self.a_about = A("&About", self.about)

        mb = self.menuBar()
        m = mb.addMenu("&File")
        for a in (self.a_new, self.a_open, self.a_save, self.a_save_as, None, self.a_import,
                  self.a_export, None, self.a_quit):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Edit")
        for a in (self.a_undo, self.a_redo, None, self.a_split, self.a_dup, self.a_del):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Insert")
        m.addAction(self.a_text)
        m.addAction(self.a_import)
        m = mb.addMenu("&View")
        for a in (self.a_play, self.a_home, self.a_end, None, self.a_zin, self.a_zout, self.a_zfit):
            m.addSeparator() if a is None else m.addAction(a)
        m = mb.addMenu("&Project")
        m.addAction(self.a_settings)
        m.addAction(self.a_export)
        m = mb.addMenu("&Help")
        m.addAction(self.a_about)

        tb = QToolBar("Main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.addToolBar(tb)
        for a in (self.a_new, self.a_open, self.a_save, None, self.a_import, self.a_text, None,
                  self.a_undo, self.a_redo, self.a_split, self.a_del, None, self.a_export):
            tb.addSeparator() if a is None else tb.addAction(a)

    # ---- titles & labels -------------------------------------------------
    def _update_title(self):
        name = os.path.basename(self.state.filename) if self.state.filename else "Untitled"
        self.setWindowTitle(f"{name}{'*' if self.state.dirty else ''} - {APP_NAME}")

    def _on_project_changed(self):
        self._update_title()
        self.a_undo.setEnabled(self.state.can_undo())
        self.a_redo.setEnabled(self.state.can_redo())

    def _update_time_label(self, t):
        self.time_label.setText(f"{fmt_time(t, True)} / {fmt_time(self.state.project.duration(), True)}")

    # ---- project files ---------------------------------------------------
    def _confirm_discard(self) -> bool:
        if not self.state.dirty:
            return True
        r = QMessageBox.question(self, APP_NAME, "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save_project()
        return r == QMessageBox.Discard

    def new_project(self):
        if not self._confirm_discard():
            return
        self.stop()
        self.state.replace_project(Project(), None)
        self._update_title()

    def open_project(self, filename: str = None):
        if not self._confirm_discard():
            return
        if not filename:
            filename, _ = QFileDialog.getOpenFileName(self, "Open project", self._last_dir(), PROJECT_FILTER)
            if not filename:
                return
        try:
            project = Project.load(filename)
        except Exception as ex:
            QMessageBox.critical(self, APP_NAME, f"Could not open project:\n{ex}")
            return
        self.stop()
        self._remember_dir(filename)
        self.state.replace_project(project, filename)
        self.timeline.canvas.zoom_to_fit()
        self._update_title()
        missing = project.missing_files()
        if missing:
            QMessageBox.warning(self, APP_NAME, "These media files could not be found and will be "
                                "missing from the preview/export:\n\n" + "\n".join(missing[:20]))

    def save_project(self) -> bool:
        if not self.state.filename:
            return self.save_project_as()
        try:
            self.state.project.save(self.state.filename)
        except Exception as ex:
            QMessageBox.critical(self, APP_NAME, f"Could not save project:\n{ex}")
            return False
        self.state.dirty = False
        self._update_title()
        self.statusBar().showMessage(f"Saved {self.state.filename}", 4000)
        return True

    def save_project_as(self) -> bool:
        start = self.state.filename or os.path.join(self._last_dir(), "My project" + PROJECT_EXT)
        f, _ = QFileDialog.getSaveFileName(self, "Save project", start, PROJECT_FILTER)
        if not f:
            return False
        if not f.lower().endswith(PROJECT_EXT):
            f += PROJECT_EXT
        self.state.filename = f
        self._remember_dir(f)
        return self.save_project()

    def _last_dir(self) -> str:
        return self.settings.value("last_dir", os.path.expanduser("~"))

    def _remember_dir(self, path):
        self.settings.setValue("last_dir", os.path.dirname(os.path.abspath(path)))

    # ---- importing -------------------------------------------------------
    def import_media(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Import media", self._last_dir(), MEDIA_FILTER)
        if files:
            self._remember_dir(files[0])
            self.import_files(files)

    def import_files(self, files) -> list:
        ok, bad = [], []
        for f in files:
            f = os.path.abspath(f)
            if os.path.splitext(f)[1].lower() == PROJECT_EXT:
                self.open_project(f)
                continue
            info = self.state.media_info(f)
            if info is None or (info.kind in ("video", "audio") and info.duration <= 0):
                bad.append(f)
                continue
            ok.append(f)
        new = [f for f in ok if f not in self.state.project.media_bin]
        if new:
            self.state.checkpoint()
            self.state.project.media_bin.extend(new)
            self.state.changed()
            self.state.mediaBinChanged.emit()
        if bad:
            QMessageBox.warning(self, APP_NAME, "These files could not be read:\n\n" + "\n".join(bad))
        if ok:
            self.statusBar().showMessage(f"Imported {len(ok)} file(s). Double-click or drag them onto the timeline.", 5000)
        return ok

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if files:
            self.import_files(files)

    def on_files_dropped(self, paths, t, row_kind, lane):
        ok = self.import_files([p for p in paths])
        for p in ok:
            item = self.add_to_timeline(p, t, row_kind, lane)
            if item is not None and hasattr(item, "end"):
                t = item.end if row_kind != "video" else t

    def add_to_timeline(self, path, at=None, row_kind=None, lane=None):
        info = self.state.media_info(path)
        if info is None:
            QMessageBox.warning(self, APP_NAME, f"Cannot read {path}")
            return None
        p = self.state.project
        start = self.state.time if at is None else at
        self.state.checkpoint()
        item = None
        if info.kind == "video":
            if not p.video_clips and not p.image_overlays and not p.text_overlays and info.width > 0 \
                    and (p.width, p.height) == (1920, 1080):
                rot = self._rotation(path)
                w, h = (info.height, info.width) if rot in (90, 270) else (info.width, info.height)
                capped = min(w, h) > 1080
                if capped:  # 4K and up: default to 1080p so editing and export stay fast
                    k = 1080 / min(w, h)
                    w, h = int(round(w * k)), int(round(h * k))
                p.width, p.height = w - w % 2, h - h % 2
                if info.fps and 10 <= info.fps <= 120:
                    p.fps = round(info.fps, 3)
                msg = f"Project set to {p.width}×{p.height} @ {p.fps:g} fps to match the first clip"
                if capped:
                    msg += " (scaled down to 1080p for speed; choose 4K in Project settings if needed)"
                self.statusBar().showMessage(msg + ".", 8000)
            item = VideoClip(path, info.duration, has_audio=info.has_audio)
            if at is not None and row_kind == "video":
                acc, idx = 0.0, len(p.video_clips)
                for i, c in enumerate(p.video_clips):
                    if at < acc + c.duration / 2:
                        idx = i
                        break
                    acc += c.duration
                p.video_clips.insert(idx, item)
            else:
                p.video_clips.append(item)
        elif info.kind == "image":
            dur = 5.0
            pref = lane if row_kind == "image" and lane is not None else 0
            item = ImageOverlay(path, start=start, duration=dur,
                                lane=self.state.free_lane("image", start, start + dur, pref))
            if info.width and info.height:
                frame_aspect = p.width / p.height
                img_aspect = info.width / info.height
                item.scale = round(min(0.4, 0.6 * frame_aspect / img_aspect), 3)
            p.image_overlays.append(item)
        elif info.kind == "audio":
            pref = lane if row_kind == "audio" and lane is not None else 0
            item = AudioClip(path, info.duration, start=start)
            item.lane = self.state.free_lane("audio", start, item.end, pref)
            p.audio_clips.append(item)
        if item is not None:
            self.state.selected = item.id
            self.state.changed()
            self.state.selectionChanged.emit()
            self.timeline.canvas.update_scrollbars()
        return item

    @staticmethod
    def _rotation(path) -> int:
        try:
            import av
            with av.open(path) as c:
                for f in c.decode(video=0):
                    return int(getattr(f, "rotation", 0) or 0) % 360
        except Exception:
            pass
        return 0

    # ---- editing ---------------------------------------------------------
    def add_text(self):
        t = self.state.time
        ov = TextOverlay(start=t, duration=3.0, lane=self.state.free_lane("text", t, t + 3.0))
        ov.font_size = round(self.state.project.height * 0.09)
        self.state.checkpoint()
        self.state.project.text_overlays.append(ov)
        self.state.selected = ov.id
        self.state.changed()
        self.state.selectionChanged.emit()

    def _target_item(self):
        kind, it = self.state.selected_item()
        if it is None:
            clip, _ = self.state.project.video_clip_at(self.state.time)
            if clip is not None:
                return "video", clip
        return kind, it

    def split_selected(self):
        kind, it = self._target_item()
        if it is None:
            return
        p = self.state.project
        t = self.state.time
        start = p.video_start(it) if kind == "video" else it.start
        local = t - start
        dur = it.duration
        if not (MIN_CLIP <= local <= dur - MIN_CLIP):
            self.statusBar().showMessage("Move the playhead inside the clip to split it.", 4000)
            return
        if kind == "image" and it.animate:
            QMessageBox.information(self, APP_NAME, "Animated images can't be split. "
                                    "Duplicate it instead and adjust each copy's path.")
            return
        self.state.checkpoint()
        new = copy.deepcopy(it)
        new.id = new_id()
        if kind in ("video", "audio"):
            cut = it.in_point + local
            it.out_point = cut
            new.in_point = cut
            if kind == "audio":
                new.start = t
        else:
            it.duration = local
            new.start = t
            new.duration = dur - local
        it.fade_out = 0.0
        new.fade_in = 0.0
        lst = p.list_for(kind)
        lst.insert(lst.index(it) + 1, new)
        self.state.selected = new.id
        self.state.changed()
        self.state.selectionChanged.emit()

    def duplicate_selected(self):
        kind, it = self.state.selected_item()
        if it is None:
            return
        self.state.checkpoint()
        new = copy.deepcopy(it)
        new.id = new_id()
        lst = self.state.project.list_for(kind)
        if kind == "video":
            lst.insert(lst.index(it) + 1, new)
        else:
            new.start = it.end
            new.lane = self.state.free_lane(kind, new.start, new.end, it.lane)
            lst.append(new)
        self.state.selected = new.id
        self.state.changed()
        self.state.selectionChanged.emit()

    def delete_selected(self):
        if not self.state.selected:
            return
        self.state.checkpoint()
        self.state.project.remove(self.state.selected)
        self.state.selected = None
        self.state.changed()
        self.state.selectionChanged.emit()

    def project_settings(self):
        first = None
        for c in self.state.project.video_clips:
            first = self.state.media_info(c.path)
            if first:
                break
        dlg = ProjectSettingsDialog(self.state.project, first, self)
        if dlg.exec():
            self.state.checkpoint()
            dlg.apply_to(self.state.project)
            self.state.changed()

    # ---- playback --------------------------------------------------------
    def toggle_play(self):
        if self.playing:
            self.stop()
        else:
            self.play()

    def play(self):
        dur = self.state.project.duration()
        if dur <= 0:
            return
        if self.state.time >= dur - 0.05:
            self.state.set_time(0)
        self.playing = True
        self._play_t0 = self.state.time
        self._play_clock = time.perf_counter()
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
        self.preview.max_preview_h = 540  # lighter rendering while playing
        self.play_timer.start()
        self._start_audio()

    def stop(self):
        if not self.playing:
            return
        self.playing = False
        self.play_timer.stop()
        self.btn_play.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.preview.max_preview_h = 720
        self.preview.request_render()
        if self.player is not None:
            self.player.stop()

    def _tick(self):
        t = self._play_t0 + (time.perf_counter() - self._play_clock)
        dur = self.state.project.duration()
        if t >= dur:
            self.state.set_time(dur)
            self.stop()
            return
        self.state.set_time(t)
        self.timeline.canvas.ensure_visible(t)

    def _audio_signature(self) -> str:
        p = self.state.project
        data = {
            "v": [(c.path, c.in_point, c.out_point, c.volume, c.muted, c.has_audio, c.fade_in, c.fade_out)
                  for c in p.video_clips],
            "a": [(c.path, c.start, c.in_point, c.out_point, c.volume, c.fade_in, c.fade_out)
                  for c in p.audio_clips],
            "d": round(p.duration(), 3),
        }
        return json.dumps(data)

    def _start_audio(self):
        if self.player is None:
            return
        sig = self._audio_signature()
        if sig == self._audio_sig and self._audio_file:
            self._play_audio_from(self.state.time)
            return
        if self._audio_busy:
            return
        self._audio_busy = True
        self.statusBar().showMessage("Preparing audio preview…", 2000)
        project = self.state.project.clone()
        out = os.path.join(self._tmpdir, f"preview_{new_id()}.pcm")

        def work():
            ok = render_audio_pcm(project, out)
            self._audio_done.done.emit(sig, out, ok)
        threading.Thread(target=work, daemon=True).start()

    def _on_audio_ready(self, sig, path, ok):
        self._audio_busy = False
        if not ok:
            self.statusBar().showMessage("Audio preview unavailable.", 3000)
            return
        old = self._audio_file
        self._audio_sig, self._audio_file = sig, path
        if old and old != path:
            self.player.stop()
            try:
                os.remove(old)
            except OSError:
                pass
        if self.playing:
            if sig != self._audio_signature():
                self._start_audio()
            else:
                self._play_audio_from(self.state.time)

    def _play_audio_from(self, t):
        if self.player is None:
            return
        if not self.player.play_from(self._audio_file, t):
            self.statusBar().showMessage("No audio output device found - previewing without sound.", 3000)
        # re-anchor the video clock to the audio start for good sync
        self._play_t0 = t
        self._play_clock = time.perf_counter()

    # ---- export ----------------------------------------------------------
    def export_video(self):
        p = self.state.project
        if p.duration() <= 0:
            QMessageBox.information(self, APP_NAME, "The timeline is empty - add some clips first.")
            return
        missing = p.missing_files()
        if missing:
            QMessageBox.warning(self, APP_NAME, "Some media files are missing:\n\n" + "\n".join(missing[:20]))
        self.stop()
        base = os.path.splitext(os.path.basename(self.state.filename))[0] if self.state.filename else "export"
        default = os.path.join(self.settings.value("export_dir", self._last_dir()), base + ".mp4")
        dlg = ExportDialog(p, default, self)
        if not dlg.exec():
            return
        out = dlg.output_path()
        self.settings.setValue("export_dir", os.path.dirname(os.path.abspath(out)))
        opts = dlg.options()

        prog = QProgressDialog("Preparing export\u2026", "Cancel", 0, 1000, self)
        prog.setWindowTitle("Export")
        prog.setWindowModality(Qt.WindowModal)
        prog.setMinimumDuration(0)
        prog.setAutoClose(False)
        prog.setAutoReset(False)
        prog.setMinimumWidth(420)
        prog.setValue(0)
        worker = ExportWorker(p.clone(), out, opts)
        self._export = {"worker": worker, "thread": None, "prog": prog, "out": out,
                        "started": time.perf_counter(), "phase": "Preparing export\u2026"}
        # The worker emits from its own thread. These slots are methods of this
        # window and connected as queued, so they always run on the GUI thread:
        # touching widgets from the export thread freezes the app on Windows.
        worker.status.connect(self._on_export_status, Qt.QueuedConnection)
        worker.progress.connect(self._on_export_progress, Qt.QueuedConnection)
        worker.finished.connect(self._on_export_finished, Qt.QueuedConnection)
        prog.canceled.connect(self._cancel_export)
        thread = start_export_thread(worker)
        thread.finished.connect(self._on_export_thread_done, Qt.QueuedConnection)
        self._export["thread"] = thread
        self._export_threads[thread] = worker

    @Slot()
    def _cancel_export(self):
        if self._export:
            self._export["worker"].cancel = True
            self._export["prog"].setLabelText("Cancelling\u2026")

    @Slot(str)
    def _on_export_status(self, text):
        if self._export:
            self._export["phase"] = text
            self._export["prog"].setLabelText(text)

    @Slot(float)
    def _on_export_progress(self, f):
        e = self._export
        if not e:
            return
        e["prog"].setValue(int(f * 1000))
        el = time.perf_counter() - e["started"]
        if f > 0.03 and el > 2:
            remain = el / f - el
            e["prog"].setLabelText(f"{e['phase']} {f * 100:.0f}%  (about {fmt_time(remain)} left)")

    @Slot(str, str)
    def _on_export_finished(self, err, encoder):
        e, self._export = self._export, None
        if not e:
            return
        e["prog"].close()
        e["prog"].setParent(None)  # Python now owns it and frees it with `e`
        out = e["out"]
        if err == "cancelled":
            self.statusBar().showMessage("Export cancelled.", 4000)
        elif err:
            QMessageBox.critical(self, APP_NAME, f"Export failed:\n{err}")
        else:
            took = time.perf_counter() - e["started"]
            self.statusBar().showMessage(f"Exported {out}", 8000)
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setText(f"Export finished in {fmt_time(took)}:\n{out}\n\n"
                        f"Encoder: {ENCODER_NAMES.get(encoder, encoder)}")
            open_btn = box.addButton("Open folder", QMessageBox.ActionRole)
            play_btn = box.addButton("Play video", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Close)
            box.exec()
            if box.clickedButton() is open_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(out))))
            elif box.clickedButton() is play_btn:
                QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.abspath(out)))

    @Slot()
    def _on_export_thread_done(self):
        # Keep each QThread (and its worker) referenced until the thread has
        # really stopped; then dropping the reference lets Python free both.
        # (No deleteLater: these objects are owned by Python, and deleting them
        # from both sides would free them twice.)
        for th in [t for t in self._export_threads if t.isFinished()]:
            del self._export_threads[th]

    # ---- misc ------------------------------------------------------------
    def about(self):
        QMessageBox.about(self, APP_NAME, f"<h3>{APP_NAME} {APP_VERSION}</h3>"
                          "<p>Import, trim and stitch videos, add music, splash text and animated "
                          "images, then export to MP4.</p>"
                          "<p>Video encoding by FFmpeg (LGPL/GPL). UI by Qt (LGPL).</p>")

    def closeEvent(self, e):
        if self._export:
            if QMessageBox.question(self, APP_NAME, "An export is running. Cancel it and quit?") != QMessageBox.Yes:
                e.ignore()
                return
            self._export["worker"].cancel = True
        for th in list(self._export_threads):
            th.quit()
            th.wait(15000)
        if not self._confirm_discard():
            e.ignore()
            return
        self.stop()
        if self.player is not None:
            self.player.stop()
        # Release every open media file so Windows lets the user move or delete them.
        self.preview.comp.close()
        self.thumbs.close()
        shutil.rmtree(self._tmpdir, ignore_errors=True)
        e.accept()
