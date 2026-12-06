# PyInstaller spec - builds dist/Clipcraft/ (a folder with Clipcraft.exe, no console window).
# Usage (on Windows):  pyinstaller --noconfirm Clipcraft.spec
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas = [("assets/icon.ico", "assets"), ("assets/icon.png", "assets")]
binaries = []
hiddenimports = []

# Bundled ffmpeg executable used for export and audio mixing.
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")
# PyAV (video decoding) and its FFmpeg DLLs.
d, b, h = collect_all("av")
datas += d
binaries += b
hiddenimports += h

excludes = [
    "tkinter", "numpy", "matplotlib", "scipy", "pandas", "PIL", "IPython",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.Qt3DExtras", "PySide6.Qt3DInput", "PySide6.Qt3DLogic", "PySide6.Qt3DAnimation",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQml", "PySide6.QtCharts",
    "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtNfc", "PySide6.QtPositioning",
    "PySide6.QtLocation", "PySide6.QtSensors", "PySide6.QtSerialPort", "PySide6.QtSql",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtTextToSpeech",
    "PySide6.QtHelp", "PySide6.QtSpatialAudio", "PySide6.QtHttpServer",
]

a = Analysis(
    ["main.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports + ["PySide6.QtMultimedia"],
    excludes=excludes,
    noarchive=False,
)

# Drop things the app never uses, to keep the download small:
#  - Qt's media-player plugins and their FFmpeg copy (preview audio goes straight
#    to QAudioSink, and video decoding is done by PyAV)
#  - the software OpenGL fallback and Qt translations
import os
import re

_drop = re.compile(
    r"(^|[\\/])("
    r"[^\\/]*ffmpegmediaplugin[^\\/]*|"
    r"opengl32sw\.dll|"
    r"[^\\/]*Qt6FFmpegStub[^\\/]*|"
    r"[^\\/]*Qt6(Quick|Qml|Pdf|VirtualKeyboard|ShaderTools|Charts|DataVisualization|Graphs|"
    r"Labs|3D|WebEngine|WebChannel|Designer|Bluetooth|Positioning|Location|Sensors|Sql)"
    r"[^\\/]*"
    r")$", re.IGNORECASE)
_qt_ffmpeg = re.compile(r"^PySide6[\\/](Qt[\\/]lib[\\/])?(lib)?(av(codec|format|util|filter|device)|"
                        r"sw(scale|resample))[-.]", re.IGNORECASE)


def _keep(entry):
    dest = entry[0]
    if _drop.search(dest) or _qt_ffmpeg.search(dest):
        return False
    if re.search(r"PySide6[\\/](Qt[\\/])?(translations|plugins[\\/]multimedia)[\\/]", dest,
                 re.IGNORECASE):
        return False
    return True


a.binaries = [b for b in a.binaries if _keep(b)]
a.datas = [d for d in a.datas if _keep(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Clipcraft",
    icon="assets/icon.ico",
    console=False,
    upx=False,
    version="version_info.txt",
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Clipcraft")
