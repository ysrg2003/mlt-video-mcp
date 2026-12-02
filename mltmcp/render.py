"""Renderers: melt (full MLT feature set) and an ffmpeg fallback (documented subset)."""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile

from . import mltxml
from .effects import EFFECTS, STATIC_MLT_FILTERS, STATIC_MLT_PRODUCERS, STATIC_MLT_TRANSITIONS, TRANSITIONS
from .model import (RENDER_PRESETS, ProjectError, clip_duration, clip_end, project_duration, to_srt)


def have_melt() -> str | None:
    return shutil.which("melt") or shutil.which("melt-7")


def have_ffmpeg() -> str | None:
    return shutil.which("ffmpeg")


def _preset(name: str) -> dict:
    if name not in RENDER_PRESETS:
        raise ProjectError(f"unknown render preset {name!r}; choose from {sorted(RENDER_PRESETS)}")
    return RENDER_PRESETS[name]


# ---------------------------------------------------------------- melt

def render_melt(proj: dict, out_path: str, preset: str, workdir: str, timeout: int = 3600) -> dict:
    melt = have_melt()
    if not melt:
        raise ProjectError("melt is not installed (apt install melt / brew install mlt). Use renderer='ffmpeg' for the basic subset.")
    ps = _preset(preset)
    xml_path = os.path.join(workdir, "render.mlt")
    with open(xml_path, "w", encoding="utf-8") as f:
        f.write(mltxml.build(proj, xml_path))
    # melt otherwise adopts the first clip's profile (e.g. 25 fps), which rescales the timeline
    from fractions import Fraction
    pr = proj["profile"]
    fr = Fraction(float(pr["fps"])).limit_denominator(1001)
    prof_path = os.path.join(workdir, "profile")
    with open(prof_path, "w") as f:
        f.write(f"description=mltmcp\nframe_rate_num={fr.numerator}\nframe_rate_den={fr.denominator}\n"
                f"width={pr['width']}\nheight={pr['height']}\nprogressive=1\nsample_aspect_num=1\n"
                f"sample_aspect_den=1\ndisplay_aspect_num={pr['width']}\ndisplay_aspect_den={pr['height']}\ncolorspace=709\n")
    cmd = [melt, "-profile", prof_path, xml_path, "-consumer", f"avformat:{out_path}", f"vcodec={ps['vcodec']}", f"crf={ps['crf']}",
           f"width={proj['profile']['width']}", f"height={proj['profile']['height']}", "pix_fmt=yuv420p"]
    cmd += ["an=1"] if ps["acodec"] == "none" else [f"acodec={ps['acodec']}", f"ab={ps['ab']}"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 or not os.path.exists(out_path):
        raise ProjectError(f"melt failed (exit {r.returncode}): {r.stderr[-800:]}")
    return {"renderer": "melt", "output": out_path}


def melt_query(kind: str, name: str | None = None) -> dict:
    """kind: filters|transitions|producers|consumers. Introspects the installed melt."""
    melt = have_melt()
    if not melt:
        static = {"filters": STATIC_MLT_FILTERS, "transitions": STATIC_MLT_TRANSITIONS, "producers": STATIC_MLT_PRODUCERS}
        if name:
            return {"source": "none", "note": "melt not installed; parameter introspection needs it"}
        return {"source": "static-catalog", "note": "melt not installed; this is a curated subset, not the full list",
                "services": static.get(kind, [])}
    args = [melt, "-query", f"{kind[:-1]}={name}" if name else kind]
    r = subprocess.run(args, capture_output=True, text=True, timeout=60)
    text = r.stdout
    if name:
        return {"source": "melt", "name": name, "yaml": text}
    items = [ln.strip("- ").strip() for ln in text.splitlines() if ln.strip().startswith("- ")]
    return {"source": "melt", "services": items}


# ---------------------------------------------------------------- ffmpeg fallback

def fallback_gaps(proj: dict) -> list[str]:
    """Features in this project the ffmpeg fallback cannot render."""
    gaps = []
    for t in proj["tracks"]:
        for c in t["clips"]:
            for f in c["filters"]:
                if not EFFECTS[f["service"]]["fallback"]:
                    gaps.append(f"clip {c['id']}: effect '{f['service']}' needs melt")
    for tx in proj["transitions"]:
        if not TRANSITIONS[tx["type"]]["fallback"]:
            gaps.append(f"transition {tx['id']}: type '{tx['type']}' needs melt (fallback supports: dissolve)")
    return gaps


def _esc_filter_path(p: str) -> str:
    return p.replace("\\", "/").replace(":", r"\:").replace("'", r"\'")


def _atempo(speed: float) -> str:
    parts = []
    s = speed
    while s > 2.0:
        parts.append("atempo=2.0"); s /= 2.0
    while s < 0.5:
        parts.append("atempo=0.5"); s /= 0.5
    parts.append(f"atempo={s:.6f}")
    return ",".join(parts)


def _vfx(c: dict) -> list[str]:
    eq: dict[str, float] = {}
    out: list[str] = []
    dur = clip_duration(c)
    for f in c["filters"]:
        s, p = f["service"], f["params"]
        if s in ("brightness", "contrast", "saturation", "gamma"):
            eq[s] = float(p["level"])
        elif s == "grayscale":
            out.append("hue=s=0")
        elif s == "blur":
            out.append(f"gblur=sigma={float(p['sigma'])}")
        elif s == "sharpen":
            out.append(f"unsharp=5:5:{float(p['amount'])}")
        elif s == "vignette":
            out.append("vignette")
        elif s == "flip":
            out.append("hflip" if p["axis"] == "h" else "vflip")
        elif s == "rotate":
            out.append(f"rotate={math.radians(float(p['degrees']))}:ow=iw:oh=ih:fillcolor=black")
        elif s == "crop":
            out.append(f"crop=iw-{int(p['left'])}-{int(p['right'])}:ih-{int(p['top'])}-{int(p['bottom'])}:{int(p['left'])}:{int(p['top'])}")
        elif s == "chroma_key":
            out.append(f"colorkey={p['color'].replace('#', '0x')}:{float(p['similarity'])}:0.1")
        elif s == "fade_in":
            out.append(f"fade=t=in:st=0:d={float(p['duration'])}")
        elif s == "fade_out":
            out.append(f"fade=t=out:st={max(dur - float(p['duration']), 0):.3f}:d={float(p['duration'])}")
    if eq:
        out.insert(0, "eq=" + ":".join(f"{k}={v}" for k, v in eq.items()))
    return out


def _afx(c: dict) -> list[str]:
    out = []
    dur = clip_duration(c)
    for f in c["filters"]:
        s, p = f["service"], f["params"]
        if s == "volume":
            out.append(f"volume={float(p['gain'])}")
        elif s == "fade_in":
            out.append(f"afade=t=in:st=0:d={float(p['duration'])}")
        elif s == "fade_out":
            out.append(f"afade=t=out:st={max(dur - float(p['duration']), 0):.3f}:d={float(p['duration'])}")
    return out


def build_ffmpeg(proj: dict, out_path: str, preset: str, workdir: str) -> list[str]:
    gaps = fallback_gaps(proj)
    if gaps:
        raise ProjectError("ffmpeg fallback cannot render this project: " + "; ".join(gaps))
    ps = _preset(preset)
    pr = proj["profile"]
    W, H, fps = pr["width"], pr["height"], pr["fps"]
    total = project_duration(proj)
    if total <= 0:
        raise ProjectError("project is empty")
    by_to = {t["to_clip"]: t for t in proj["transitions"]}
    by_from = {t["from_clip"]: t for t in proj["transitions"]}

    inputs: list[str] = []
    fc: list[str] = []
    fc.append(f"color=c=black:s={W}x{H}:r={fps}:d={total:.3f}[v0]")
    vlabel = "v0"
    alabels: list[str] = []
    n_in = 0

    for t in proj["tracks"]:
        for c in sorted(t["clips"], key=lambda c: c["start"]):
            media = proj["media"][c["media"]]
            info = media["info"]
            idx = n_in
            n_in += 1
            sp = c.get("speed", 1.0)
            dur = clip_duration(c)
            if info.get("is_image"):
                inputs += ["-loop", "1", "-framerate", str(fps), "-t", f"{c['out']:.3f}", "-i", media["path"]]
            else:
                inputs += ["-i", media["path"]]
            st_ms = int(round(c["start"] * 1000))
            tin = by_to.get(c["id"])
            tout = by_from.get(c["id"])
            if t["kind"] == "video" and not t["hide"] and info["has_video"]:
                chain = [f"trim=start={c['in']:.3f}:end={c['out']:.3f}", f"setpts=(PTS-STARTPTS)/{sp}", f"fps={fps}"]
                chain += _vfx(c)
                chain.append(f"scale={W}:{H}:force_original_aspect_ratio=decrease")
                if tin:
                    chain += ["format=yuva420p", f"fade=t=in:st=0:d={tin['duration']}:alpha=1"]
                chain.append(f"setpts=PTS+{c['start']:.3f}/TB")
                lab = f"cv{idx}"
                fc.append(f"[{idx}:v]{','.join(chain)}[{lab}]")
                out_l = f"v{idx + 1}"
                fc.append(f"[{vlabel}][{lab}]overlay=x=(W-w)/2:y=(H-h)/2:eof_action=pass:format=auto:"
                          f"enable='between(t,{c['start']:.3f},{clip_end(c):.3f})'[{out_l}]")
                vlabel = out_l
            if not t["mute"] and info["has_audio"]:
                ch = [f"atrim=start={c['in']:.3f}:end={c['out']:.3f}", "asetpts=PTS-STARTPTS"]
                if abs(sp - 1.0) > 1e-9:
                    ch.append(_atempo(sp))
                ch += _afx(c)
                if tin:
                    ch.append(f"afade=t=in:st=0:d={tin['duration']}")
                if tout:
                    ch.append(f"afade=t=out:st={max(dur - tout['duration'], 0):.3f}:d={tout['duration']}")
                ch += ["aformat=sample_rates=48000:channel_layouts=stereo", f"adelay={st_ms}|{st_ms}"]
                lab = f"ca{idx}"
                fc.append(f"[{idx}:a]{','.join(ch)}[{lab}]")
                alabels.append(lab)

    # text overlays
    for tx in proj["texts"]:
        tf = os.path.join(workdir, f"{tx['id']}.txt")
        with open(tf, "w", encoding="utf-8") as f:
            f.write(tx["text"])
        x = {"left": f"{tx['x']}", "center": "(w-text_w)/2", "right": f"w-text_w-{tx['x']}"}[tx["align"]]
        y = {"top": f"{tx['y']}", "middle": "(h-text_h)/2", "bottom": f"h-text_h-{tx['y']}"}[tx["valign"]]
        box = f":box=1:boxcolor={tx['bg'].replace('#', '0x')}@0.6:boxborderw=12" if tx["bg"] else ""
        out_l = f"t_{tx['id']}"
        fc.append(f"[{vlabel}]drawtext=textfile='{_esc_filter_path(tf)}':fontsize={tx['size']}:"
                  f"fontcolor={tx['color'].replace('#', '0x')}:x={x}:y={y}{box}:"
                  f"enable='between(t,{tx['start']:.3f},{tx['end']:.3f})'[{out_l}]")
        vlabel = out_l

    if proj["subtitles"]:
        sf = os.path.join(workdir, "subs.srt")
        with open(sf, "w", encoding="utf-8") as f:
            f.write(to_srt(proj["subtitles"]))
        # libass scales ASS from SRT onto a 288-line virtual canvas
        style = "FontSize=10,Outline=1,MarginV=22"
        fc.append(f"[{vlabel}]subtitles='{_esc_filter_path(sf)}':force_style='{style}'[vsub]")
        vlabel = "vsub"

    fc.append(f"[{vlabel}]format=yuv420p[vout]")
    want_audio = ps["acodec"] != "none"
    if want_audio:
        inputs += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        sil = n_in
        mix_in = "".join(f"[{a}]" for a in alabels) + f"[{sil}:a]"
        fc.append(f"{mix_in}amix=inputs={len(alabels) + 1}:normalize=0:duration=first[aout]")

    cmd = [have_ffmpeg() or "ffmpeg", "-y", "-hide_banner", "-loglevel", "error"] + inputs
    cmd += ["-filter_complex", ";".join(fc), "-map", "[vout]"]
    if want_audio:
        cmd += ["-map", "[aout]", "-c:a", ps["acodec"], "-b:a", ps["ab"]]
    else:
        cmd += ["-an"]
    cmd += ["-c:v", ps["vcodec"], "-crf", str(ps["crf"]), "-pix_fmt", "yuv420p", "-t", f"{total:.3f}"]
    if ps["ext"] == "mp4":
        cmd += ["-movflags", "+faststart"]
    cmd.append(out_path)
    return cmd


def render_ffmpeg(proj: dict, out_path: str, preset: str, workdir: str, timeout: int = 3600) -> dict:
    if not have_ffmpeg():
        raise ProjectError("ffmpeg not found on PATH")
    cmd = build_ffmpeg(proj, out_path, preset, workdir)
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0 or not os.path.exists(out_path):
        raise ProjectError(f"ffmpeg failed (exit {r.returncode}): {r.stderr[-1000:]}")
    return {"renderer": "ffmpeg-fallback", "output": out_path}


def render(proj: dict, out_path: str, preset: str = "social-h264", renderer: str = "auto") -> dict:
    out_path = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mltmcp-") as wd:
        if renderer == "melt" or (renderer == "auto" and have_melt()):
            return render_melt(proj, out_path, preset, wd)
        if renderer in ("ffmpeg", "auto"):
            res = render_ffmpeg(proj, out_path, preset, wd)
            if renderer == "auto":
                res["note"] = "melt not installed; used the ffmpeg fallback (subset)."
            return res
    raise ProjectError("renderer must be auto, melt or ffmpeg")
