"""Project model: a JSON timeline that compiles to MLT XML or to an ffmpeg graph."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import Any

PRESETS = {
    "9:16": {"width": 1080, "height": 1920, "fps": 30},   # TikTok, Reels, Shorts
    "1:1": {"width": 1080, "height": 1080, "fps": 30},
    "4:5": {"width": 1080, "height": 1350, "fps": 30},
    "16:9": {"width": 1920, "height": 1080, "fps": 30},
    "16:9-720p": {"width": 1280, "height": 720, "fps": 30},
    "4k": {"width": 3840, "height": 2160, "fps": 30},
}

# Render presets: container/codec settings used by both renderers.
RENDER_PRESETS = {
    "social-h264": {"vcodec": "libx264", "acodec": "aac", "crf": 20, "ab": "192k", "ext": "mp4"},
    "high-quality": {"vcodec": "libx264", "acodec": "aac", "crf": 16, "ab": "256k", "ext": "mp4"},
    "small": {"vcodec": "libx264", "acodec": "aac", "crf": 28, "ab": "128k", "ext": "mp4"},
    "webm-vp9": {"vcodec": "libvpx-vp9", "acodec": "libopus", "crf": 32, "ab": "128k", "ext": "webm"},
    "gif-like-mp4": {"vcodec": "libx264", "acodec": "none", "crf": 24, "ab": "0", "ext": "mp4"},
}


class ProjectError(ValueError):
    pass


def new_project(preset: str = "16:9", name: str = "untitled") -> dict:
    if preset not in PRESETS:
        raise ProjectError(f"unknown preset {preset!r}; choose from {sorted(PRESETS)}")
    p = PRESETS[preset]
    return {
        "version": 1, "name": name, "profile": dict(p, preset=preset),
        "media": {}, "tracks": [], "transitions": [], "texts": [],
        "subtitles": [], "markers": [], "counters": {},
    }


def load(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save(path: str, proj: dict) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(proj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def next_id(proj: dict, prefix: str) -> str:
    c = proj["counters"].get(prefix, 0) + 1
    proj["counters"][prefix] = c
    return f"{prefix}{c}"


def find_ffprobe() -> str | None:
    return shutil.which("ffprobe")


def probe(path: str) -> dict:
    """Return duration/streams for a media file via ffprobe."""
    if not os.path.exists(path):
        raise ProjectError(f"file not found: {path}")
    ff = find_ffprobe()
    if not ff:
        raise ProjectError("ffprobe not found on PATH")
    out = subprocess.run(
        [ff, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
        capture_output=True, text=True)
    if out.returncode != 0:
        raise ProjectError(f"ffprobe failed: {out.stderr.strip()[:300]}")
    data = json.loads(out.stdout)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    dur = float(data.get("format", {}).get("duration") or 0)
    info: dict[str, Any] = {"duration": dur, "has_video": v is not None, "has_audio": a is not None}
    if v:
        info.update(width=v.get("width"), height=v.get("height"), vcodec=v.get("codec_name"))
        if v.get("avg_frame_rate", "0/0") not in ("0/0", "0"):
            n, d = v["avg_frame_rate"].split("/")
            info["fps"] = round(float(n) / float(d), 3)
        # still images report tiny/zero duration; mark them
        if v.get("codec_name") in ("png", "mjpeg", "bmp", "webp") and dur < 1:
            info["is_image"] = True
    if a:
        info.update(acodec=a.get("codec_name"), sample_rate=a.get("sample_rate"), channels=a.get("channels"))
    return info


def get_track(proj: dict, track_id: str) -> dict:
    for t in proj["tracks"]:
        if t["id"] == track_id:
            return t
    raise ProjectError(f"no such track {track_id!r}")


def find_clip(proj: dict, clip_id: str) -> tuple[dict, dict]:
    for t in proj["tracks"]:
        for c in t["clips"]:
            if c["id"] == clip_id:
                return t, c
    raise ProjectError(f"no such clip {clip_id!r}")


def clip_duration(c: dict) -> float:
    """Timeline duration of a clip (source length divided by speed)."""
    return (c["out"] - c["in"]) / c.get("speed", 1.0)


def clip_end(c: dict) -> float:
    return c["start"] + clip_duration(c)


def check_overlap(proj: dict, track: dict) -> None:
    """Clips on one track may only overlap where a transition joins them."""
    joined = {(t["from_clip"], t["to_clip"]) for t in proj["transitions"]}
    clips = sorted(track["clips"], key=lambda c: c["start"])
    for a, b in zip(clips, clips[1:]):
        if clip_end(a) > b["start"] + 1e-6 and (a["id"], b["id"]) not in joined:
            raise ProjectError(
                f"clips {a['id']} and {b['id']} overlap on track {track['id']}; move one, "
                "add a transition between them, or use another track")


def project_duration(proj: dict) -> float:
    end = 0.0
    for t in proj["tracks"]:
        for c in t["clips"]:
            end = max(end, clip_end(c))
    for t in proj["texts"]:
        end = max(end, t["end"])
    return end


def summary(proj: dict) -> dict:
    return {
        "name": proj["name"], "profile": proj["profile"], "duration": round(project_duration(proj), 3),
        "media": {k: {"path": v["path"], "duration": v["info"].get("duration")} for k, v in proj["media"].items()},
        "tracks": [{"id": t["id"], "kind": t["kind"], "name": t["name"], "mute": t["mute"], "hide": t["hide"],
                    "lock": t["lock"], "clips": [{"id": c["id"], "media": c["media"], "start": c["start"],
                    "in": c["in"], "out": c["out"], "speed": c.get("speed", 1.0),
                    "filters": [f["service"] for f in c["filters"]]} for c in sorted(t["clips"], key=lambda c: c["start"])]}
                   for t in proj["tracks"]],
        "transitions": proj["transitions"], "texts": proj["texts"],
        "subtitle_cues": len(proj["subtitles"]), "markers": proj["markers"],
    }


def parse_srt(text: str) -> list[dict]:
    """Parse SRT or simple VTT into [{start,end,text}]."""
    import re
    cues = []
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip())
    ts = r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})"
    for b in blocks:
        m = re.search(ts + r"\s*-->\s*" + ts, b)
        if not m:
            continue
        g = [int(x) if i % 4 != 3 else int(x.ljust(3, "0")) for i, x in enumerate(m.groups())]
        s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        body = b[m.end():].strip().split("\n")
        cues.append({"start": s, "end": e, "text": "\n".join(body).strip()})
    return cues


def to_srt(cues: list[dict]) -> str:
    def f(t: float) -> str:
        ms = int(round(t * 1000))
        return f"{ms//3600000:02d}:{ms//60000%60:02d}:{ms//1000%60:02d},{ms%1000:03d}"
    return "\n".join(f"{i}\n{f(c['start'])} --> {f(c['end'])}\n{c['text']}\n" for i, c in enumerate(cues, 1))
