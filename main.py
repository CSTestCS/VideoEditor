"""Launcher used by PyInstaller and for running from source: python main.py"""
import multiprocessing
import sys

from videoeditor.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
