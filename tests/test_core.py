"""Headless tests: run with `python tests/test_core.py` (or pytest)."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from videoeditor.selftest import check_bezier, check_export  # noqa: E402

_app = QGuiApplication.instance() or QGuiApplication([])


def test_bezier():
    check_bezier()


def test_export_roundtrip():
    check_export()


if __name__ == "__main__":
    test_bezier()
    test_export_roundtrip()
    print("OK")
