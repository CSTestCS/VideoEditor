"""Project data model and (de)serialisation.

All times are in seconds. Positions on screen are normalised (0..1) relative
to the output frame so that they survive resolution changes.
"""
from __future__ import annotations

import copy
import json
import os
import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import List, Optional, Tuple

from . import APP_VERSION

FORMAT_VERSION = 1
MIN_CLIP = 0.1  # shortest allowed clip, seconds


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def fade_factor(local: float, duration: float, fade_in: float, fade_out: float) -> float:
    """Opacity multiplier for something that is `local` seconds into its life."""
    a = 1.0
    if fade_in > 0 and local < fade_in:
        a = max(0.0, local / fade_in)
    if fade_out > 0 and local > duration - fade_out:
        a = min(a, max(0.0, (duration - local) / fade_out))
    return max(0.0, min(1.0, a))


@dataclass
class VideoClip:
    path: str
    source_duration: float
    in_point: float = 0.0
    out_point: float = 0.0
    volume: float = 1.0
    muted: bool = False
    has_audio: bool = True
    fade_in: float = 0.0
    fade_out: float = 0.0
    id: str = field(default_factory=new_id)

    def __post_init__(self):
        if self.out_point <= 0:
            self.out_point = self.source_duration

    @property
    def duration(self) -> float:
        return max(0.0, self.out_point - self.in_point)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class AudioClip:
    path: str
    source_duration: float
    start: float = 0.0
    in_point: float = 0.0
    out_point: float = 0.0
    volume: float = 1.0
    fade_in: float = 0.0
    fade_out: float = 0.0
    lane: int = 0
    id: str = field(default_factory=new_id)

    def __post_init__(self):
        if self.out_point <= 0:
            self.out_point = self.source_duration

    @property
    def duration(self) -> float:
        return max(0.0, self.out_point - self.in_point)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class TextOverlay:
    text: str = "Your text"
    start: float = 0.0
    duration: float = 3.0
    lane: int = 0
    x: float = 0.5
    y: float = 0.5
    font_family: str = "Arial"
    font_size: float = 96.0  # pixels at project resolution
    bold: bool = True
    italic: bool = False
    color: str = "#ffffff"
    outline_color: str = "#000000"
    outline_width: float = 4.0
    background: bool = False
    background_color: str = "#80000000"  # #AARRGGBB
    fade_in: float = 0.3
    fade_out: float = 0.3
    animation: str = "none"  # none | pop | slide_up | zoom
    id: str = field(default_factory=new_id)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def name(self) -> str:
        first = self.text.strip().splitlines()[0] if self.text.strip() else "(empty)"
        return first


Point = Tuple[float, float]


@dataclass
class ImageOverlay:
    path: str
    start: float = 0.0
    duration: float = 3.0
    lane: int = 0
    x: float = 0.5
    y: float = 0.5
    scale: float = 0.3  # image width as a fraction of the frame width
    rotation: float = 0.0
    opacity: float = 1.0
    fade_in: float = 0.5
    fade_out: float = 0.5
    # Motion path (cubic Bezier). p0 = start, p3 = end, p1/p2 = curve handles.
    animate: bool = False
    p0: List[float] = field(default_factory=lambda: [0.2, 0.5])
    p1: List[float] = field(default_factory=lambda: [0.35, 0.2])
    p2: List[float] = field(default_factory=lambda: [0.65, 0.8])
    p3: List[float] = field(default_factory=lambda: [0.8, 0.5])
    easing: str = "linear"  # linear | ease_in | ease_out | ease_in_out
    constant_speed: bool = True
    id: str = field(default_factory=new_id)

    @property
    def end(self) -> float:
        return self.start + self.duration

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    def reset_path_around(self, x: float, y: float) -> None:
        """Create a sensible default curve that starts at (x, y)."""
        ex = min(0.9, x + 0.4) if x < 0.5 else max(0.1, x - 0.4)
        self.p0 = [x, y]
        self.p3 = [ex, y]
        self.p1 = [x + (ex - x) / 3.0, max(0.05, y - 0.25)]
        self.p2 = [x + 2 * (ex - x) / 3.0, min(0.95, y + 0.25)]


@dataclass
class Project:
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    background: str = "#000000"
    video_clips: List[VideoClip] = field(default_factory=list)
    audio_clips: List[AudioClip] = field(default_factory=list)
    text_overlays: List[TextOverlay] = field(default_factory=list)
    image_overlays: List[ImageOverlay] = field(default_factory=list)
    media_bin: List[str] = field(default_factory=list)

    # ---- timeline helpers -------------------------------------------------
    def video_start(self, clip: VideoClip) -> float:
        t = 0.0
        for c in self.video_clips:
            if c is clip or c.id == clip.id:
                return t
            t += c.duration
        return t

    def video_track_duration(self) -> float:
        return sum(c.duration for c in self.video_clips)

    def video_clip_at(self, t: float) -> Tuple[Optional[VideoClip], float]:
        """Return (clip, start_of_clip_on_timeline) covering time t."""
        start = 0.0
        for c in self.video_clips:
            if start <= t < start + c.duration:
                return c, start
            start += c.duration
        return None, 0.0

    def duration(self) -> float:
        d = self.video_track_duration()
        for item in self.audio_clips + self.text_overlays + self.image_overlays:
            d = max(d, item.end)
        return d

    def find(self, item_id: str):
        """Return (kind, item) for an id, or (None, None)."""
        for kind, items in (("video", self.video_clips), ("audio", self.audio_clips),
                            ("text", self.text_overlays), ("image", self.image_overlays)):
            for it in items:
                if it.id == item_id:
                    return kind, it
        return None, None

    def list_for(self, kind: str) -> list:
        return {"video": self.video_clips, "audio": self.audio_clips,
                "text": self.text_overlays, "image": self.image_overlays}[kind]

    def remove(self, item_id: str) -> bool:
        kind, item = self.find(item_id)
        if item is None:
            return False
        self.list_for(kind).remove(item)
        return True

    # ---- serialisation ----------------------------------------------------
    def to_dict(self, base_dir: Optional[str] = None) -> dict:
        d = asdict(self)
        d["format_version"] = FORMAT_VERSION
        d["app_version"] = APP_VERSION
        if base_dir:
            for key in ("video_clips", "audio_clips", "image_overlays"):
                for entry in d[key]:
                    try:
                        entry["rel_path"] = os.path.relpath(entry["path"], base_dir)
                    except ValueError:  # different drive on Windows
                        pass
            rel_bin = []
            for path in d["media_bin"]:
                try:
                    rel_bin.append(os.path.relpath(path, base_dir))
                except ValueError:
                    rel_bin.append("")
            d["media_bin_rel"] = rel_bin
        return d

    @classmethod
    def from_dict(cls, d: dict, base_dir: Optional[str] = None) -> "Project":
        def build(dc, entries):
            names = {f.name for f in fields(dc)}
            out = []
            for e in entries or []:
                e = dict(e)
                rel = e.pop("rel_path", None)
                if base_dir and rel and "path" in e and not os.path.exists(e["path"]):
                    candidate = os.path.normpath(os.path.join(base_dir, rel))
                    if os.path.exists(candidate):
                        e["path"] = candidate
                out.append(dc(**{k: v for k, v in e.items() if k in names}))
            return out

        p = cls(
            width=int(d.get("width", 1920)),
            height=int(d.get("height", 1080)),
            fps=float(d.get("fps", 30.0)),
            background=d.get("background", "#000000"),
        )
        p.video_clips = build(VideoClip, d.get("video_clips"))
        p.audio_clips = build(AudioClip, d.get("audio_clips"))
        p.text_overlays = build(TextOverlay, d.get("text_overlays"))
        p.image_overlays = build(ImageOverlay, d.get("image_overlays"))
        bin_paths = []
        rel_bin = d.get("media_bin_rel") or []
        for i, path in enumerate(d.get("media_bin") or []):
            if base_dir and not os.path.exists(path) and i < len(rel_bin) and rel_bin[i]:
                candidate = os.path.normpath(os.path.join(base_dir, rel_bin[i]))
                if os.path.exists(candidate):
                    path = candidate
            bin_paths.append(path)
        p.media_bin = bin_paths
        return p

    def clone(self) -> "Project":
        return copy.deepcopy(self)

    def save(self, filename: str) -> None:
        base = os.path.dirname(os.path.abspath(filename))
        tmp = filename + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(base), f, indent=2)
        os.replace(tmp, filename)

    @classmethod
    def load(cls, filename: str) -> "Project":
        with open(filename, "r", encoding="utf-8") as f:
            d = json.load(f)
        return cls.from_dict(d, os.path.dirname(os.path.abspath(filename)))

    def missing_files(self) -> List[str]:
        paths = list(self.media_bin) + [c.path for c in self.video_clips] + [c.path for c in self.audio_clips] + \
                [c.path for c in self.image_overlays]
        return sorted({p for p in paths if not os.path.exists(p)})
