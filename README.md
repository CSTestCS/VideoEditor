# Clipcraft Video Editor

A Windows desktop video editor (Python + Qt + FFmpeg) packaged as a single `Clipcraft.exe`.

## Features

- **Import** videos, audio and images (File › Import, the Media panel, or drag files from Explorer).
- **Trim**: drag the left/right edges of any clip on the timeline, or type exact in/out points.
- **Stitch**: video clips play back-to-back on the Video track. Drag a clip to reorder it.
  Press **S** to split the clip under the playhead.
- **Audio tracks**: add music or voice-over on as many audio lanes as you like, with volume,
  fade in/out and trimming. Each video clip's own audio can be muted or turned up or down.
- **Splash text** at any moment: font, size, colour, outline, background box, fades and
  entrance animations (pop, slide up, slow zoom). Drag the text in the preview to move it.
- **Images** at any moment for any length of time, with fade in/out, size, rotation and opacity.
- **Motion paths for images**: tick *Animate along path*, then drag the handles in the preview:
  - green square = start point, red square = end point
  - yellow circles = curve handles that shape the path (a cubic Bézier curve)
  - the image's **length on the timeline is the time it takes to travel the path**:
    stretch the clip to slow it down, shorten it to speed it up. Choose easing and
    constant speed in the Properties panel. Dots along the path mark every 10% of the time.
- **Export** to `.mp4` (H.264 + AAC) at any resolution and frame rate (Project › Project settings).
  Exports use your graphics card (NVIDIA, Intel or AMD) when one is available, run at lower
  priority so the PC stays usable, and can be scaled down (e.g. 1080p or 720p) in the Export window.
- **Save/Open projects** (`.ccproj`) to continue later. Media paths are stored both absolute
  and relative to the project, so you can move a project folder together with its media.
- Undo/redo, live preview with audio, timeline zoom (Ctrl + mouse wheel), snapping.

## Getting the .exe

### Prebuilt copy in `dist/`
`dist/Clipcraft.zip` holds a ready-to-run build. Extract it anywhere and run
`Clipcraft\Clipcraft.exe`; keep the `_internal` folder next to it. The zip is stored with Git LFS,
so if you cloned the repository, run `git lfs pull` to replace the small pointer file with the
real zip.

### Download from GitHub Actions
Every push runs the **Build Windows exe** workflow (`.github/workflows/build-windows.yml`) on a
Windows runner. Open the repository's **Actions** tab, select the latest run, and download the
**Clipcraft-windows** artifact. It contains `Clipcraft.zip`. No installation is needed: FFmpeg
and all libraries are bundled.

### Build it yourself on Windows
1. Install [Python 3.12 (64-bit)](https://www.python.org/downloads/windows/) and tick *Add to PATH*.
2. Double-click `build_windows.bat` (or run it from a terminal).
3. The program is written to `dist\Clipcraft\Clipcraft.exe`.

### Run from source (any OS)
```
pip install -r requirements.txt
python main.py
```

## Keyboard shortcuts

| Key | Action |
| --- | --- |
| Space | Play / pause |
| Home / End | Jump to start / end |
| ← / → (timeline focused) | Step one frame |
| S | Split at playhead |
| T | Add text at playhead |
| Delete | Delete selection |
| Ctrl+D | Duplicate |
| Ctrl+Z / Ctrl+Y | Undo / redo |
| Ctrl+I | Import media |
| Ctrl+E | Export MP4 |
| Ctrl+S / Ctrl+O | Save / open project |
| Ctrl + wheel, Ctrl+= / Ctrl+- / Ctrl+0 | Zoom timeline in / out / to fit |
| Shift + drag (preview) | Move along one axis only |
| Mouse wheel over text/image (preview) | Resize it |

## How it works

- `videoeditor/model.py`: the project data model and JSON save format.
- `videoeditor/compositor.py`: draws the preview frame at time *t* (video, images, text), and the
  text/image layer for the export with the same drawing code, so the export matches the preview.
- `videoeditor/bezier.py`: motion paths, with arc-length parameterisation for constant speed.
- `videoeditor/exporter.py`: export. FFmpeg decodes, trims, scales and joins the clips and mixes the
  audio natively; Python only draws the text/image layer, and only where and when it is visible.
- `videoeditor/encoders.py`: picks a working graphics-card H.264 encoder, falling back to x264.
- `videoeditor/ui/`: the Qt interface (timeline, preview, properties, media panel).

Run the tests with `python tests/test_core.py`. `Clipcraft.exe --self-test` runs the same
checks inside the packaged program and writes the result to `%TEMP%\clipcraft_selftest.log`.
