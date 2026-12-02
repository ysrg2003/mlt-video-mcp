"""Compile a project dict to MLT XML (consumed by melt, Shotcut, Kdenlive-compatible tooling).

Generated from the MLT XML documentation. It is exercised by the CI workflow with a real melt;
it has not been rendered in the author's sandbox (no melt installed there).
"""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from fractions import Fraction

from .model import clip_duration, clip_end, project_duration, to_srt

FFMPEG_EQ = {"brightness": "av.brightness", "contrast": "av.contrast", "saturation": "av.saturation", "gamma": "av.gamma"}


def frames(sec: float, fps: float) -> int:
    return int(round(sec * fps))


def _prop(parent: ET.Element, name: str, value) -> None:
    e = ET.SubElement(parent, "property", name=name)
    e.text = str(value)


def _hex_to_mlt(c: str) -> str:
    c = c.strip()
    if c.startswith("#") and len(c) == 7:
        return c + "ff"
    return c


def _effect_filters(c: dict, fps: float) -> list[ET.Element]:
    """Build <filter> elements for one clip's effects."""
    out: list[ET.Element] = []
    n = max(frames(clip_duration(c), fps), 1)
    for f in c["filters"]:
        s, p = f["service"], f["params"]

        def mk(service: str, **props) -> ET.Element:
            el = ET.Element("filter", mlt_service=service)
            for k, v in props.items():
                _prop(el, k.replace("__", "."), v)
            return el

        if s in FFMPEG_EQ:
            val = p["level"]
            out.append(mk("avfilter.eq", **{FFMPEG_EQ[s].replace(".", "__"): val}))
        elif s == "grayscale":
            out.append(mk("greyscale"))
        elif s == "blur":
            out.append(mk("avfilter.gblur", av__sigma=p["sigma"]))
        elif s == "sharpen":
            out.append(mk("avfilter.unsharp", av__luma_amount=p["amount"]))
        elif s == "vignette":
            out.append(mk("avfilter.vignette"))
        elif s == "flip":
            out.append(mk("avfilter.hflip" if p["axis"] == "h" else "avfilter.vflip"))
        elif s == "rotate":
            import math
            out.append(mk("avfilter.rotate", av__angle=math.radians(float(p["degrees"]))))
        elif s == "crop":
            out.append(mk("crop", left=p["left"], right=p["right"], top=p["top"], bottom=p["bottom"]))
        elif s == "chroma_key":
            out.append(mk("avfilter.colorkey", av__color=p["color"].replace("#", "0x"), av__similarity=p["similarity"]))
        elif s == "volume":
            out.append(mk("volume", gain=p["gain"]))
        elif s in ("fade_in", "fade_out"):
            d = max(frames(float(p["duration"]), fps), 1)
            fin = s == "fade_in"
            a, b = (0, d - 1) if fin else (max(n - d, 0), n - 1)
            for svc, prop_s, prop_e in (("brightness", "start", "end"), ("volume", "gain", "end")):
                el = mk(svc)
                el.set("in", str(a)); el.set("out", str(b))
                _prop(el, prop_s, 0 if fin else 1)
                _prop(el, prop_e, 1 if fin else 0)
                out.append(el)
        elif s == "raw":
            el = ET.Element("filter", mlt_service=p["service"])
            for k, v in (p.get("properties") or {}).items():
                _prop(el, k, v)
            out.append(el)
    return out


def build(proj: dict, xml_path: str | None = None) -> str:
    pr = proj["profile"]
    fps = float(pr["fps"])
    fr = Fraction(fps).limit_denominator(1001)
    total = max(frames(project_duration(proj), fps), 1)
    root = ET.Element("mlt", LC_NUMERIC="C", version="7.0.0", title=proj["name"], producer="main_tractor")
    ET.SubElement(root, "profile", description=pr.get("preset", "custom"), width=str(pr["width"]),
                  height=str(pr["height"]), progressive="1", sample_aspect_num="1", sample_aspect_den="1",
                  display_aspect_num=str(pr["width"]), display_aspect_den=str(pr["height"]),
                  frame_rate_num=str(fr.numerator), frame_rate_den=str(fr.denominator), colorspace="709")

    bg = ET.SubElement(root, "producer", id="bg", **{"in": "0", "out": str(total - 1)})
    _prop(bg, "mlt_service", "color"); _prop(bg, "resource", "black"); _prop(bg, "length", total)

    # one producer per (media, speed) pair
    prods: dict[tuple, str] = {}

    def producer_for(c: dict) -> str:
        key = (c["media"], c.get("speed", 1.0))
        if key in prods:
            return prods[key]
        pid = f"prod{len(prods)}"
        path = os.path.abspath(proj["media"][c["media"]]["path"])
        el = ET.SubElement(root, "producer", id=pid)
        sp = c.get("speed", 1.0)
        if abs(sp - 1.0) > 1e-9:
            _prop(el, "mlt_service", "timewarp")
            _prop(el, "resource", f"{sp}:{path}")
        else:
            _prop(el, "resource", path)
        prods[key] = pid
        return pid

    mlt_tracks: list[tuple[str, str, dict]] = [("bg", "both", {"kind": "video"})]  # (producer id, hide, meta)
    transitions: list[ET.Element] = []
    composites: list[ET.Element] = []
    mixes: list[ET.Element] = []

    def tr(service: str, a: int, b: int, i: int, o: int, **props) -> ET.Element:
        el = ET.Element("transition", mlt_service=service, a_track=str(a), b_track=str(b))
        el.set("in", str(i)); el.set("out", str(o))
        for k, v in props.items():
            _prop(el, k.replace("__", "."), v)
        return el

    by_to = {t["to_clip"]: t for t in proj["transitions"]}
    for t in proj["tracks"]:
        clips = sorted(t["clips"], key=lambda c: c["start"])
        lanes: list[list[tuple[dict, str]]] = [[], []]
        lane_of: dict[str, int] = {}
        for c in clips:
            tx = by_to.get(c["id"])
            lane_of[c["id"]] = (1 - lane_of[tx["from_clip"]]) if tx and tx["from_clip"] in lane_of else 0
            lanes[lane_of[c["id"]]].append(c)
        used = [i for i in (0, 1) if lanes[i]] or [0]
        base_idx: dict[int, int] = {}
        for li in used:
            pid = f"{t['id']}_lane{li}"
            pl = ET.SubElement(root, "playlist", id=pid)
            cursor = 0
            for c in lanes[li]:
                s = frames(c["start"], fps)
                if s > cursor:
                    ET.SubElement(pl, "blank", length=str(s - cursor))
                dur = max(frames(clip_duration(c), fps), 1)
                e = ET.SubElement(pl, "entry", producer=producer_for(c))
                sp = c.get("speed", 1.0)
                e.set("in", str(frames(c["in"] / sp, fps)))
                e.set("out", str(frames(c["in"] / sp, fps) + dur - 1))
                for f in _effect_filters(c, fps):
                    e.append(f)
                cursor = s + dur
            h = "no"
            if t["kind"] == "audio":
                h = "video"
                if t["mute"]:
                    h = "both"
            else:
                if t["hide"] and t["mute"]:
                    h = "both"
                elif t["hide"]:
                    h = "video"
                elif t["mute"]:
                    h = "audio"
            mlt_tracks.append((pid, h, t))
            base_idx[li] = len(mlt_tracks) - 1
        # audio mix and video composite onto the background (track 0)
        for li, idx in base_idx.items():
            if not t["mute"]:
                mixes.append(tr("mix", 0, idx, 0, total - 1, sum=1))
            if t["kind"] == "video" and not t["hide"]:
                if li == 0 or not any(by_to.get(c["id"]) for c in lanes[1]):
                    composites.append(tr("qtblend", 0, idx, 0, total - 1))
        # transitions between lanes
        if len(base_idx) == 2:
            for c in lanes[1]:
                tx = by_to.get(c["id"])
                if not tx:
                    composites.append(tr("qtblend", 0, base_idx[1], frames(c["start"], fps), frames(clip_end(c), fps) - 1))
                    continue
                a = next(x for x in clips if x["id"] == tx["from_clip"])
                i, o = frames(c["start"], fps), max(frames(clip_end(a), fps) - 1, frames(c["start"], fps))
                svc = "luma"
                transitions.append(tr(svc, base_idx[0], base_idx[1], i, o))
                transitions.append(tr("mix", base_idx[0], base_idx[1], i, o, sum=1))
                composites.append(tr("qtblend", 0, base_idx[1], o + 1, frames(clip_end(c), fps) - 1))

    # text overlays (own track each)
    for tx in proj["texts"]:
        pid = f"text_{tx['id']}"
        el = ET.SubElement(root, "producer", id=f"{pid}_p", **{"in": "0", "out": str(max(frames(tx["end"] - tx["start"], fps), 1) - 1)})
        for k, v in (("mlt_service", "qtext"), ("text", tx["text"]), ("family", tx["font"]), ("size", tx["size"]),
                     ("fgcolour", _hex_to_mlt(tx["color"])), ("bgcolour", _hex_to_mlt(tx["bg"]) if tx["bg"] else "#00000000"),
                     ("halign", tx["align"]), ("valign", tx["valign"]), ("weight", 700 if tx["bold"] else 400),
                     ("geometry", f"{tx['x']} {tx['y']} {pr['width']-tx['x']} {pr['height']-tx['y']} 1")):
            _prop(el, k, v)
        pl = ET.SubElement(root, "playlist", id=pid)
        s = frames(tx["start"], fps)
        if s:
            ET.SubElement(pl, "blank", length=str(s))
        ent = ET.SubElement(pl, "entry", producer=f"{pid}_p")
        ent.set("in", "0"); ent.set("out", str(max(frames(tx["end"] - tx["start"], fps), 1) - 1))
        mlt_tracks.append((pid, "audio", {}))
        composites.append(tr("qtblend", 0, len(mlt_tracks) - 1, s, frames(tx["end"], fps) - 1))

    tractor = ET.SubElement(root, "tractor", id="main_tractor", **{"in": "0", "out": str(total - 1)})
    mt = ET.SubElement(tractor, "multitrack")
    for pid, hide, _ in mlt_tracks:
        e = ET.SubElement(mt, "track", producer=pid)
        if hide != "no":
            e.set("hide", hide)
    for el in transitions + composites + mixes:
        tractor.append(el)

    if proj["subtitles"]:
        srt = (xml_path or "project.mlt") + ".srt"
        with open(srt, "w", encoding="utf-8") as f:
            f.write(to_srt(proj["subtitles"]))
        flt = ET.SubElement(tractor, "filter", mlt_service="subtitle")
        _prop(flt, "resource", os.path.abspath(srt))
        _prop(flt, "feed", "0")
        _prop(flt, "size", max(pr["height"] // 20, 18))
        _prop(flt, "fgcolour", "#ffffffff"); _prop(flt, "olcolour", "#000000ff")
        _prop(flt, "geometry", f"0 {int(pr['height']*0.8)} {pr['width']} {int(pr['height']*0.18)} 1")

    ET.indent(root)
    return ET.tostring(root, encoding="unicode", xml_declaration=False)
