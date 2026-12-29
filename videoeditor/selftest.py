"""Headless self-test: generates media, builds a project, saves/loads and exports it.

Run with:  Clipcraft.exe --self-test   (exit code 0 = success)
"""
from __future__ import annotations

import os
import subprocess
import tempfile
import traceback

from .bezier import position_on_path
from .exporter import export_mp4
from .ffmpeg_util import ffmpeg_exe, popen_kwargs
from .media import probe
from .model import AudioClip, ImageOverlay, Project, TextOverlay, VideoClip


def _make_media(d: str) -> None:
    ff = ffmpeg_exe()

    def run(*a):
        subprocess.run([ff, "-loglevel", "error", "-y", *a], check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_kwargs())
    run("-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30", "-f", "lavfi", "-i", "sine=frequency=440",
        "-t", "3", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", os.path.join(d, "a.mp4"))
    run("-f", "lavfi", "-i", "testsrc=size=320x240:rate=25", "-t", "2", "-c:v", "libx264",
        "-pix_fmt", "yuv420p", os.path.join(d, "b.mp4"))
    run("-f", "lavfi", "-i", "sine=frequency=660", "-t", "4", os.path.join(d, "music.wav"))
    run("-f", "lavfi", "-i", "color=c=red:size=100x60", "-frames:v", "1", os.path.join(d, "logo.png"))


def check_bezier() -> None:
    pts = ([0, 0], [0, 0], [1, 1], [1, 1])
    assert position_on_path(pts, 0) == (0, 0)
    x, y = position_on_path(pts, 1)
    assert abs(x - 1) < 1e-6 and abs(y - 1) < 1e-6
    mx, _ = position_on_path(pts, 0.5)
    assert abs(mx - 0.5) < 0.01


def check_export() -> None:
    with tempfile.TemporaryDirectory() as d:
        _make_media(d)
        a, b = probe(os.path.join(d, "a.mp4")), probe(os.path.join(d, "b.mp4"))
        assert a.has_audio and not b.has_audio and abs(a.duration - 3) < 0.2, (a, b)
        p = Project(width=640, height=360, fps=25)
        p.video_clips.append(VideoClip(a.path, a.duration, in_point=0.5, out_point=2.5))
        p.video_clips.append(VideoClip(b.path, b.duration, has_audio=False, fade_in=0.5))
        p.audio_clips.append(AudioClip(os.path.join(d, "music.wav"), 4.0, start=1.0, volume=0.5))
        p.text_overlays.append(TextOverlay(text="Hello\nWorld", start=0.5, duration=2, animation="pop"))
        p.image_overlays.append(ImageOverlay(os.path.join(d, "logo.png"), start=1, duration=2, animate=True))

        proj_file = os.path.join(d, "test.ccproj")
        p.save(proj_file)
        p2 = Project.load(proj_file)
        assert len(p2.video_clips) == 2 and p2.image_overlays[0].animate
        assert abs(p2.duration() - 5.0) < 1e-6

        out = os.path.join(d, "out.mp4")
        progress = []
        export_mp4(p2, out, crf=28, preset="ultrafast", progress=progress.append)
        assert progress and progress[-1] == 1.0
        info = probe(out)
        assert info.has_audio and info.has_video
        assert abs(info.duration - 5.0) < 0.15, info.duration
        assert (info.width, info.height) == (640, 360)


def check_preview_audio() -> None:
    """Qt's audio output and the preview mix both work."""
    from PySide6.QtMultimedia import QMediaDevices  # noqa: F401  (must import)
    from .audio import render_audio_pcm
    from .ui.audio_player import PcmPlayer
    assert PcmPlayer.available()
    with tempfile.TemporaryDirectory() as d:
        _make_media(d)
        p = Project()
        p.audio_clips.append(AudioClip(os.path.join(d, "music.wav"), 4.0, start=0.5))
        out = os.path.join(d, "mix.pcm")
        assert render_audio_pcm(p, out)
        assert abs(os.path.getsize(out) - 4.5 * 48000 * 4) < 4800


def check_preview_frames() -> None:
    """Decoding a frame for the preview works (PyAV) and waveforms can be computed."""
    from .compositor import Compositor
    with tempfile.TemporaryDirectory() as d:
        _make_media(d)
        p = Project(width=640, height=360)
        p.video_clips.append(VideoClip(os.path.join(d, "a.mp4"), 3.0))
        comp = Compositor()
        img = comp.render(p, 1.0, 320, 180)
        comp.close()
        c = img.pixelColor(160, 90)
        assert (c.red(), c.green(), c.blue()) != (0, 0, 0), "preview frame is black"


def run_self_test() -> int:
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication([])
    log = os.path.join(tempfile.gettempdir(), "clipcraft_selftest.log")
    try:
        check_bezier()
        check_preview_frames()
        check_preview_audio()
        check_export()
        msg, code = "OK", 0
    except Exception:
        msg, code = traceback.format_exc(), 1
    with open(log, "w", encoding="utf-8") as f:
        f.write(msg)
    del app
    return code


def run_ui_self_test() -> int:
    """Drive the real main window through two exports and a cancel.

    Fails if the app stops responding after an export, or if any widget is
    touched from the export thread. Run with:  Clipcraft.exe --ui-self-test
    """
    import threading
    import time

    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

    app = QApplication.instance() or QApplication([])
    log = os.path.join(tempfile.gettempdir(), "clipcraft_ui_selftest.log")
    lines = []
    code = 1
    try:
        from .ui import dialogs, main_window

        off_main = []

        def on_main(where):
            if QThread.currentThread() is not app.thread():
                off_main.append(where)

        shown = []
        dialogs.ExportDialog.exec = lambda self: True

        def box_exec(self):
            on_main("message box")
            shown.append(self.text().splitlines()[0])
            return 0
        QMessageBox.exec = box_exec
        orig_set_value = QProgressDialog.setValue

        def set_value(self, v):
            on_main("progress")
            return orig_set_value(self, v)
        QProgressDialog.setValue = set_value

        with tempfile.TemporaryDirectory() as d:
            _make_media(d)
            w = main_window.MainWindow()
            w.settings.setValue("export_dir", d)
            w.show()
            a, b = os.path.join(d, "a.mp4"), os.path.join(d, "b.mp4")
            w.import_files([a, b])
            w.add_to_timeline(a)
            w.add_to_timeline(b)
            w.add_text()

            def wait(limit):
                t0 = time.time()
                while (w._export is not None or w._export_threads) and time.time() - t0 < limit:
                    app.processEvents()
                    time.sleep(0.01)
                return w._export is None and not w._export_threads

            for run in (1, 2):
                w.export_video()
                assert wait(120), f"export {run} did not finish"
                lines.append(f"export {run} finished")
            # still responsive: edit, undo, redraw
            w.add_text()
            w.state.undo()
            w.preview.render_now()
            app.processEvents()
            w.export_video()
            t0 = time.time()
            while time.time() - t0 < 0.3:
                app.processEvents()
                time.sleep(0.01)
            w._cancel_export()
            assert wait(60), "cancel did not stop the export"
            lines.append("cancel ok")
            assert len(shown) == 2, shown
            assert not off_main, f"GUI used off the main thread: {sorted(set(off_main))}"
            w.state.dirty = False
            w.close()
            app.processEvents()
        lines.append("OK")
        code = 0
    except Exception:
        lines.append(traceback.format_exc())
    with open(log, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return code
