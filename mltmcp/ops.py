"""Tool implementations. Each takes the project file path as its first argument and returns JSON-able data."""
from __future__ import annotations

import os
import subprocess

from . import model as M
from . import render as R
from . import mltxml
from .effects import EFFECTS, TRANSITIONS, validate_effect

Project = str  # path to a .mltmcp.json project file


def _mut(path: str):
    return M.load(path)


def _clip_check(proj: dict, track: dict) -> None:
    if track["lock"]:
        raise M.ProjectError(f"track {track['id']} is locked")


# ------------------------------------------------------------------ project

def create_project(path: Project, preset: str = "16:9", name: str = "untitled") -> dict:
    """Create a new project file. preset: 9:16, 1:1, 4:5, 16:9, 16:9-720p, 4k (social-ready sizes at 30 fps)."""
    if os.path.exists(path):
        raise M.ProjectError(f"{path} already exists")
    proj = M.new_project(preset, name)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    M.save(path, proj)
    return {"created": path, "profile": proj["profile"]}


def project_info(path: Project) -> dict:
    """Full summary: profile, media, tracks, clips, transitions, texts, subtitles, markers, duration."""
    return M.summary(M.load(path))


def list_presets() -> dict:
    """Canvas presets and render presets available."""
    return {"canvas": M.PRESETS, "render": M.RENDER_PRESETS}


def set_profile(path: Project, preset: str | None = None, width: int | None = None,
                height: int | None = None, fps: float | None = None) -> dict:
    """Change canvas size/fps, by preset or explicit values (even numbers recommended)."""
    proj = _mut(path)
    if preset:
        if preset not in M.PRESETS:
            raise M.ProjectError(f"unknown preset {preset!r}")
        proj["profile"].update(M.PRESETS[preset], preset=preset)
    if width:
        proj["profile"]["width"] = width; proj["profile"]["preset"] = "custom"
    if height:
        proj["profile"]["height"] = height; proj["profile"]["preset"] = "custom"
    if fps:
        proj["profile"]["fps"] = fps; proj["profile"]["preset"] = "custom"
    M.save(path, proj)
    return proj["profile"]


def validate_project(path: Project) -> dict:
    """Check overlaps, transition consistency, missing media files, and what the ffmpeg fallback cannot render."""
    proj = M.load(path)
    problems: list[str] = []
    for t in proj["tracks"]:
        try:
            M.check_overlap(proj, t)
        except M.ProjectError as e:
            problems.append(str(e))
    for m_id, m in proj["media"].items():
        if not os.path.exists(m["path"]):
            problems.append(f"media {m_id} missing on disk: {m['path']}")
    for tx in proj["transitions"]:
        try:
            _, a = M.find_clip(proj, tx["from_clip"]); _, b = M.find_clip(proj, tx["to_clip"])
            if abs(b["start"] - (M.clip_end(a) - tx["duration"])) > 0.02:
                problems.append(f"transition {tx['id']} no longer matches clip positions; re-add it")
        except M.ProjectError as e:
            problems.append(f"transition {tx['id']}: {e}")
    return {"ok": not problems, "problems": problems, "fallback_gaps": R.fallback_gaps(proj),
            "duration": round(M.project_duration(proj), 3)}


def export_mlt_xml(path: Project, out_path: str) -> dict:
    """Write the project as MLT XML (opens in melt; Shotcut/Kdenlive can import MLT XML)."""
    proj = M.load(path)
    xml = mltxml.build(proj, out_path)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(xml)
    return {"written": out_path, "bytes": len(xml)}


# ------------------------------------------------------------------ media

def import_media(path: Project, file: str) -> dict:
    """Probe a video/audio/image file and register it. Returns the media id."""
    proj = _mut(path)
    file = os.path.abspath(file)
    for k, v in proj["media"].items():
        if v["path"] == file:
            return {"media_id": k, "info": v["info"], "note": "already imported"}
    info = M.probe(file)
    mid = M.next_id(proj, "m")
    proj["media"][mid] = {"path": file, "info": info}
    M.save(path, proj)
    return {"media_id": mid, "info": info}


def probe_media(file: str) -> dict:
    """ffprobe a file without importing it."""
    return M.probe(os.path.abspath(file))


def remove_media(path: Project, media_id: str) -> dict:
    """Remove unused media. Refuses if any clip still uses it."""
    proj = _mut(path)
    if media_id not in proj["media"]:
        raise M.ProjectError(f"no such media {media_id!r}")
    users = [c["id"] for t in proj["tracks"] for c in t["clips"] if c["media"] == media_id]
    if users:
        raise M.ProjectError(f"media {media_id} used by clips {users}")
    del proj["media"][media_id]
    M.save(path, proj)
    return {"removed": media_id}


def extract_frame(path: Project, media_id: str, time: float, out_path: str) -> dict:
    """Save one frame of a media file as an image (thumbnail/poster)."""
    proj = M.load(path)
    m = proj["media"][media_id]
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(time), "-i", m["path"],
                        "-frames:v", "1", out_path], capture_output=True, text=True)
    if r.returncode:
        raise M.ProjectError(r.stderr[-400:])
    return {"written": out_path}


def waveform_image(path: Project, media_id: str, out_path: str, width: int = 1200, height: int = 200) -> dict:
    """Render the audio waveform of a media file to a PNG."""
    m = M.load(path)["media"][media_id]
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", m["path"], "-filter_complex",
                        f"showwavespic=s={width}x{height}", "-frames:v", "1", out_path], capture_output=True, text=True)
    if r.returncode:
        raise M.ProjectError(r.stderr[-400:])
    return {"written": out_path}


# ------------------------------------------------------------------ tracks

def add_track(path: Project, kind: str = "video", name: str | None = None) -> dict:
    """Add a track. kind: video (later video tracks composite above earlier ones) or audio."""
    if kind not in ("video", "audio"):
        raise M.ProjectError("kind must be video or audio")
    proj = _mut(path)
    tid = M.next_id(proj, "V" if kind == "video" else "A")
    proj["tracks"].append({"id": tid, "kind": kind, "name": name or tid, "mute": False, "hide": False,
                           "lock": False, "clips": []})
    M.save(path, proj)
    return {"track_id": tid}


def remove_track(path: Project, track_id: str) -> dict:
    """Remove a track and its clips (and transitions on them)."""
    proj = _mut(path)
    t = M.get_track(proj, track_id)
    ids = {c["id"] for c in t["clips"]}
    proj["tracks"].remove(t)
    proj["transitions"] = [x for x in proj["transitions"] if x["from_clip"] not in ids and x["to_clip"] not in ids]
    M.save(path, proj)
    return {"removed": track_id, "clips_removed": sorted(ids)}


def set_track(path: Project, track_id: str, name: str | None = None, mute: bool | None = None,
              hide: bool | None = None, lock: bool | None = None) -> dict:
    """Rename a track or set mute/hide/lock."""
    proj = _mut(path)
    t = M.get_track(proj, track_id)
    for k, v in (("name", name), ("mute", mute), ("hide", hide), ("lock", lock)):
        if v is not None:
            t[k] = v
    M.save(path, proj)
    return {k: t[k] for k in ("id", "name", "mute", "hide", "lock")}


# ------------------------------------------------------------------ clips

def add_clip(path: Project, track_id: str, media_id: str, start: float | None = None,
             in_point: float = 0.0, out_point: float | None = None, speed: float = 1.0) -> dict:
    """Place media on a track. start defaults to the end of the track. Times in seconds of source media.
    Still images need out_point (their length). speed 0.1..16."""
    proj = _mut(path)
    t = M.get_track(proj, track_id)
    _clip_check(proj, t)
    m = proj["media"].get(media_id)
    if not m:
        raise M.ProjectError(f"no such media {media_id!r}")
    info = m["info"]
    if t["kind"] == "video" and not info["has_video"]:
        raise M.ProjectError("audio-only media cannot go on a video track")
    if t["kind"] == "audio" and not info["has_audio"]:
        raise M.ProjectError("media has no audio stream")
    if not 0.1 <= speed <= 16:
        raise M.ProjectError("speed must be between 0.1 and 16")
    if out_point is None:
        if info.get("is_image"):
            raise M.ProjectError("still images need out_point (duration in seconds)")
        out_point = info["duration"]
    if not info.get("is_image") and out_point > info["duration"] + 0.05:
        raise M.ProjectError(f"out_point {out_point} beyond media duration {info['duration']}")
    if out_point <= in_point:
        raise M.ProjectError("out_point must be greater than in_point")
    if start is None:
        start = max((M.clip_end(c) for c in t["clips"]), default=0.0)
    cid = M.next_id(proj, "c")
    t["clips"].append({"id": cid, "media": media_id, "start": round(start, 4), "in": in_point,
                       "out": out_point, "speed": speed, "filters": []})
    M.check_overlap(proj, t)
    M.save(path, proj)
    return {"clip_id": cid, "start": start, "end": round(M.clip_end(t["clips"][-1]), 4)}


def remove_clip(path: Project, clip_id: str, ripple: bool = False) -> dict:
    """Delete a clip. ripple=True closes the gap by shifting later clips on that track."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    d = M.clip_duration(c)
    t["clips"].remove(c)
    proj["transitions"] = [x for x in proj["transitions"] if clip_id not in (x["from_clip"], x["to_clip"])]
    if ripple:
        for o in t["clips"]:
            if o["start"] >= c["start"]:
                o["start"] = round(o["start"] - d, 4)
    M.save(path, proj)
    return {"removed": clip_id, "rippled": ripple}


def move_clip(path: Project, clip_id: str, start: float, track_id: str | None = None) -> dict:
    """Move a clip to a new start time, optionally onto another track of the same kind."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    if track_id and track_id != t["id"]:
        nt = M.get_track(proj, track_id)
        if nt["kind"] != t["kind"]:
            raise M.ProjectError("cannot move between track kinds")
        _clip_check(proj, nt)
        t["clips"].remove(c); nt["clips"].append(c); t = nt
    c["start"] = round(max(start, 0), 4)
    M.check_overlap(proj, t)
    M.save(path, proj)
    return {"clip_id": clip_id, "track": t["id"], "start": c["start"]}


def trim_clip(path: Project, clip_id: str, in_point: float | None = None, out_point: float | None = None) -> dict:
    """Change the source in/out points (seconds of source media). Start time is kept."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    info = proj["media"][c["media"]]["info"]
    ni = c["in"] if in_point is None else in_point
    no = c["out"] if out_point is None else out_point
    if ni < 0 or no <= ni:
        raise M.ProjectError("need 0 <= in_point < out_point")
    if not info.get("is_image") and no > info["duration"] + 0.05:
        raise M.ProjectError("out_point beyond media duration")
    c["in"], c["out"] = ni, no
    M.check_overlap(proj, t)
    M.save(path, proj)
    return {"clip_id": clip_id, "in": ni, "out": no, "end": round(M.clip_end(c), 4)}


def split_clip(path: Project, clip_id: str, at: float) -> dict:
    """Split a clip at timeline time `at` (seconds). Effects are copied to both halves."""
    import copy
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    if not c["start"] < at < M.clip_end(c):
        raise M.ProjectError("split point must fall inside the clip")
    sp = c.get("speed", 1.0)
    src_cut = c["in"] + (at - c["start"]) * sp
    nid = M.next_id(proj, "c")
    right = copy.deepcopy(c)
    right.update(id=nid, start=round(at, 4), **{"in": src_cut})
    c["out"] = src_cut
    t["clips"].append(right)
    for x in proj["transitions"]:
        if x["from_clip"] == clip_id:
            x["from_clip"] = nid
    M.save(path, proj)
    return {"left": clip_id, "right": nid}


def duplicate_clip(path: Project, clip_id: str, start: float | None = None) -> dict:
    """Copy a clip (default: right after the original)."""
    import copy
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    n = copy.deepcopy(c)
    n["id"] = M.next_id(proj, "c")
    n["start"] = round(M.clip_end(c) if start is None else start, 4)
    t["clips"].append(n)
    M.check_overlap(proj, t)
    M.save(path, proj)
    return {"clip_id": n["id"], "start": n["start"]}


def set_clip_speed(path: Project, clip_id: str, speed: float) -> dict:
    """Change playback speed (0.1..16). The clip's timeline length changes; later clips are not moved."""
    if not 0.1 <= speed <= 16:
        raise M.ProjectError("speed must be between 0.1 and 16")
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    c["speed"] = speed
    M.check_overlap(proj, t)
    M.save(path, proj)
    return {"clip_id": clip_id, "speed": speed, "end": round(M.clip_end(c), 4)}


# ------------------------------------------------------------------ effects

def list_effects() -> dict:
    """The effect vocabulary: parameters, defaults, and whether the ffmpeg fallback can render each."""
    return {k: {"doc": v["doc"], "params": v["params"], "ffmpeg_fallback": v["fallback"]} for k, v in EFFECTS.items()}


def add_effect(path: Project, clip_id: str, effect: str, params: dict | None = None) -> dict:
    """Attach an effect to a clip (see list_effects). Effects apply in the order added."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    _clip_check(proj, t)
    p = validate_effect(effect, params or {})
    c["filters"].append({"service": effect, "params": p})
    M.save(path, proj)
    return {"clip_id": clip_id, "effect_index": len(c["filters"]) - 1, "params": p}


def update_effect(path: Project, clip_id: str, effect_index: int, params: dict) -> dict:
    """Change parameters of an effect already on a clip."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    f = c["filters"][effect_index]
    f["params"] = validate_effect(f["service"], {**f["params"], **params})
    M.save(path, proj)
    return {"effect": f}


def remove_effect(path: Project, clip_id: str, effect_index: int) -> dict:
    """Remove one effect by index (see project_info)."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    removed = c["filters"].pop(effect_index)
    M.save(path, proj)
    return {"removed": removed["service"]}


def clear_effects(path: Project, clip_id: str) -> dict:
    """Remove all effects from a clip."""
    proj = _mut(path)
    t, c = M.find_clip(proj, clip_id)
    c["filters"] = []
    M.save(path, proj)
    return {"clip_id": clip_id, "cleared": True}


# ------------------------------------------------------------------ transitions

def list_transition_types() -> dict:
    """Transition types and whether the ffmpeg fallback supports them."""
    return {k: {"doc": v["doc"], "ffmpeg_fallback": v["fallback"]} for k, v in TRANSITIONS.items()}


def add_transition(path: Project, from_clip: str, to_clip: str, type: str = "dissolve", duration: float = 1.0) -> dict:
    """Join two adjacent clips on the same track with an overlap transition.
    to_clip moves earlier by `duration`, and later clips on the track shift with it (total length shrinks)."""
    if type not in TRANSITIONS:
        raise M.ProjectError(f"unknown type {type!r}; choose from {sorted(TRANSITIONS)}")
    proj = _mut(path)
    ta, a = M.find_clip(proj, from_clip)
    tb, b = M.find_clip(proj, to_clip)
    if ta is not tb:
        raise M.ProjectError("clips must be on the same track")
    if ta["kind"] != "video":
        raise M.ProjectError("transitions apply to video tracks")
    _clip_check(proj, ta)
    if duration <= 0 or duration >= min(M.clip_duration(a), M.clip_duration(b)):
        raise M.ProjectError("duration must be positive and shorter than both clips")
    if any(x["to_clip"] == to_clip or x["from_clip"] == from_clip for x in proj["transitions"]):
        raise M.ProjectError("one of these clips already has a transition on that side")
    if abs(b["start"] - M.clip_end(a)) > 0.05:
        raise M.ProjectError(f"clips are not adjacent (gap {b['start'] - M.clip_end(a):.2f}s); move to_clip to the end of from_clip first")
    for o in ta["clips"]:
        if o["start"] >= b["start"] - 1e-6:
            o["start"] = round(o["start"] - duration, 4)
    tid = M.next_id(proj, "x")
    proj["transitions"].append({"id": tid, "from_clip": from_clip, "to_clip": to_clip, "type": type, "duration": duration})
    M.check_overlap(proj, ta)
    M.save(path, proj)
    return {"transition_id": tid, "to_clip_start": b["start"]}


def remove_transition(path: Project, transition_id: str) -> dict:
    """Remove a transition and restore the gap-free cut (later clips shift back)."""
    proj = _mut(path)
    tx = next((x for x in proj["transitions"] if x["id"] == transition_id), None)
    if not tx:
        raise M.ProjectError(f"no such transition {transition_id!r}")
    t, b = M.find_clip(proj, tx["to_clip"])
    for o in t["clips"]:
        if o["start"] >= b["start"] - 1e-6:
            o["start"] = round(o["start"] + tx["duration"], 4)
    proj["transitions"].remove(tx)
    M.save(path, proj)
    return {"removed": transition_id}


# ------------------------------------------------------------------ text, subtitles, markers

def add_text(path: Project, text: str, start: float, end: float, x: int = 40, y: int = 80, size: int = 64,
             color: str = "#ffffff", bg: str | None = None, font: str = "Sans", align: str = "center",
             valign: str = "bottom", bold: bool = True) -> dict:
    """Add a text overlay (title, caption, lower third). align: left|center|right, valign: top|middle|bottom.
    x,y are margins in pixels. bg is an optional box colour like #000000."""
    if end <= start:
        raise M.ProjectError("end must be after start")
    if align not in ("left", "center", "right") or valign not in ("top", "middle", "bottom"):
        raise M.ProjectError("bad align/valign")
    proj = _mut(path)
    tid = M.next_id(proj, "t")
    proj["texts"].append({"id": tid, "text": text, "start": start, "end": end, "x": x, "y": y, "size": size,
                          "color": color, "bg": bg, "font": font, "align": align, "valign": valign, "bold": bold})
    M.save(path, proj)
    return {"text_id": tid}


def update_text(path: Project, text_id: str, changes: dict) -> dict:
    """Edit fields of a text overlay (text, start, end, x, y, size, color, bg, font, align, valign, bold)."""
    proj = _mut(path)
    tx = next((t for t in proj["texts"] if t["id"] == text_id), None)
    if not tx:
        raise M.ProjectError(f"no such text {text_id!r}")
    for k, v in changes.items():
        if k not in tx or k == "id":
            raise M.ProjectError(f"unknown text field {k!r}")
        tx[k] = v
    if tx["end"] <= tx["start"]:
        raise M.ProjectError("end must be after start")
    M.save(path, proj)
    return tx


def remove_text(path: Project, text_id: str) -> dict:
    """Delete a text overlay."""
    proj = _mut(path)
    n = len(proj["texts"])
    proj["texts"] = [t for t in proj["texts"] if t["id"] != text_id]
    if len(proj["texts"]) == n:
        raise M.ProjectError(f"no such text {text_id!r}")
    M.save(path, proj)
    return {"removed": text_id}


def import_subtitles(path: Project, subtitle_file: str, offset: float = 0.0, replace: bool = True) -> dict:
    """Load an SRT or VTT file as burned-in subtitles. offset shifts all cues (seconds)."""
    proj = _mut(path)
    with open(subtitle_file, encoding="utf-8-sig") as f:
        cues = M.parse_srt(f.read())
    if not cues:
        raise M.ProjectError("no cues found in subtitle file")
    for c in cues:
        c["start"] += offset; c["end"] += offset
    proj["subtitles"] = cues if replace else proj["subtitles"] + cues
    proj["subtitles"].sort(key=lambda c: c["start"])
    M.save(path, proj)
    return {"cues": len(proj["subtitles"])}


def add_subtitle(path: Project, text: str, start: float, end: float) -> dict:
    """Add one subtitle cue."""
    if end <= start:
        raise M.ProjectError("end must be after start")
    proj = _mut(path)
    proj["subtitles"].append({"start": start, "end": end, "text": text})
    proj["subtitles"].sort(key=lambda c: c["start"])
    M.save(path, proj)
    return {"cues": len(proj["subtitles"])}


def clear_subtitles(path: Project) -> dict:
    """Remove all subtitle cues."""
    proj = _mut(path)
    proj["subtitles"] = []
    M.save(path, proj)
    return {"cleared": True}


def export_subtitles(path: Project, out_path: str) -> dict:
    """Write the project's subtitle cues as an SRT file."""
    proj = M.load(path)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(M.to_srt(proj["subtitles"]))
    return {"written": out_path, "cues": len(proj["subtitles"])}


def add_marker(path: Project, time: float, label: str = "") -> dict:
    """Add a timeline marker (metadata, not rendered)."""
    proj = _mut(path)
    mid = M.next_id(proj, "k")
    proj["markers"].append({"id": mid, "time": time, "label": label})
    M.save(path, proj)
    return {"marker_id": mid}


def remove_marker(path: Project, marker_id: str) -> dict:
    """Remove a marker."""
    proj = _mut(path)
    proj["markers"] = [m for m in proj["markers"] if m["id"] != marker_id]
    M.save(path, proj)
    return {"removed": marker_id}


# ------------------------------------------------------------------ render and introspection

def check_renderers() -> dict:
    """Which renderers are available here, and the capability difference."""
    return {"melt": R.have_melt(), "ffmpeg": R.have_ffmpeg(),
            "fallback_supports": "cuts/trim/speed, multi-track overlay, text, subtitles, dissolve, "
                                 "color/blur/fade/volume/crop/rotate/chroma-key effects, audio mixing",
            "melt_only": "wipe/fade_black transitions, raw MLT services, keyframed filters"}


def fallback_report(path: Project) -> dict:
    """List anything in this project that only melt can render."""
    return {"gaps": R.fallback_gaps(M.load(path))}


def render_project(path: Project, out_path: str, preset: str = "social-h264", renderer: str = "auto") -> dict:
    """Render to a file. renderer: auto (melt if installed, else ffmpeg fallback), melt, or ffmpeg.
    preset: social-h264, high-quality, small, webm-vp9, gif-like-mp4 (no audio)."""
    proj = M.load(path)
    res = R.render(proj, out_path, preset, renderer)
    res["info"] = M.probe(res["output"])
    return res


def list_mlt_services(kind: str = "filters") -> dict:
    """List MLT services (filters, transitions, producers, consumers). Uses melt when installed, else a curated subset."""
    if kind not in ("filters", "transitions", "producers", "consumers"):
        raise M.ProjectError("kind must be filters, transitions, producers or consumers")
    return R.melt_query(kind)


def mlt_service_params(kind: str, name: str) -> dict:
    """Full parameter documentation for one MLT service (needs melt installed)."""
    if kind not in ("filters", "transitions", "producers", "consumers"):
        raise M.ProjectError("kind must be filters, transitions, producers or consumers")
    return R.melt_query(kind, name)


OPS = [
    create_project, project_info, list_presets, set_profile, validate_project, export_mlt_xml,
    import_media, probe_media, remove_media, extract_frame, waveform_image,
    add_track, remove_track, set_track,
    add_clip, remove_clip, move_clip, trim_clip, split_clip, duplicate_clip, set_clip_speed,
    list_effects, add_effect, update_effect, remove_effect, clear_effects,
    list_transition_types, add_transition, remove_transition,
    add_text, update_text, remove_text,
    import_subtitles, add_subtitle, clear_subtitles, export_subtitles,
    add_marker, remove_marker,
    check_renderers, fallback_report, render_project, list_mlt_services, mlt_service_params,
]
