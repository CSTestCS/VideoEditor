"""Application entry point."""
from __future__ import annotations

import os
import sys


def _dark_palette(app):
    from PySide6.QtGui import QColor, QPalette
    pal = QPalette()
    base, alt, text = QColor("#2b2c31"), QColor("#232428"), QColor("#e6e7eb")
    pal.setColor(QPalette.Window, QColor("#2b2c31"))
    pal.setColor(QPalette.WindowText, text)
    pal.setColor(QPalette.Base, alt)
    pal.setColor(QPalette.AlternateBase, base)
    pal.setColor(QPalette.ToolTipBase, QColor("#3a3b42"))
    pal.setColor(QPalette.ToolTipText, text)
    pal.setColor(QPalette.Text, text)
    pal.setColor(QPalette.Button, QColor("#3a3b42"))
    pal.setColor(QPalette.ButtonText, text)
    pal.setColor(QPalette.BrightText, QColor("#ff5c5c"))
    pal.setColor(QPalette.Highlight, QColor("#3b6fd1"))
    pal.setColor(QPalette.HighlightedText, QColor("#ffffff"))
    pal.setColor(QPalette.Link, QColor("#6ea8ff"))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#777a85"))
    app.setPalette(pal)


def main() -> int:
    if "--ui-self-test" in sys.argv:
        from .selftest import run_ui_self_test
        return run_ui_self_test()
    if "--self-test" in sys.argv:
        from .selftest import run_self_test
        return run_self_test()

    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Clipcraft")
    app.setStyle("Fusion")
    _dark_palette(app)
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    icon = os.path.join(here, "assets", "icon.ico")
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    win = MainWindow()
    win.show()
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args and os.path.exists(args[0]):
        if args[0].lower().endswith(".ccproj"):
            win.open_project(args[0])
        else:
            win.import_files(args)
    return app.exec()
