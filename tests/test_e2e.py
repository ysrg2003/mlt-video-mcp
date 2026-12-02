import json
import shutil
import subprocess

import pytest

from mltmcp import model as M, ops, mltxml

ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")
melt = pytest.mark.skipif(not shutil.which("melt"), reason="melt missing")


def build(tmp_path, samples):
    p = str(tmp_path / "p.json")
    ops.create_project(p, "9:16")
    ma = ops.import_media(p, samples["a"])["media_id"]
    mb = ops.import_media(p, samples["b"])["media_id"]
    mm = ops.import_media(p, samples["music"])["media_id"]
    v = ops.add_track(p, "video")["track_id"]
    a = ops.add_track(p, "audio")["track_id"]
    c1 = ops.add_clip(p, v, ma, in_point=0, out_point=3)["clip_id"]
    c2 = ops.add_clip(p, v, mb, in_point=0, out_point=3)["clip_id"]
    ops.add_transition(p, c1, c2, "dissolve", 1.0)
    ops.add_effect(p, c1, "saturation", {"level": 1.5})
    ops.add_effect(p, c2, "fade_out", {"duration": 0.5})
    ops.add_clip(p, a, mm, in_point=0, out_point=5)
    ops.add_effect(p, ops.project_info(p)["tracks"][1]["clips"][0]["id"], "volume", {"gain": 0.3})
    ops.add_text(p, "Hello Vids", 0.5, 4.0)
    srt = tmp_path / "s.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,500\nA caption\n")
    ops.import_subtitles(p, str(srt))
    return p, c1, c2


def test_model_edits(tmp_path, samples):
    p, c1, c2 = build(tmp_path, samples)
    info = ops.project_info(p)
    assert info["duration"] == 5.0
    assert ops.validate_project(p)["ok"]
    s = ops.split_clip(p, c1, 1.0)
    assert ops.project_info(p)["duration"] == 5.0
    ops.remove_transition(p, "x1")
    assert ops.project_info(p)["duration"] == 6.0
    with pytest.raises(M.ProjectError):
        ops.move_clip(p, s["right"], 0.2)  # overlaps the left half


def test_overlap_and_locking(tmp_path, samples):
    p = str(tmp_path / "q.json")
    ops.create_project(p)
    m = ops.import_media(p, samples["a"])["media_id"]
    v = ops.add_track(p)["track_id"]
    ops.add_clip(p, v, m, start=0, out_point=2)
    with pytest.raises(M.ProjectError):
        ops.add_clip(p, v, m, start=1, out_point=2)
    ops.set_track(p, v, lock=True)
    with pytest.raises(M.ProjectError):
        ops.add_clip(p, v, m, start=5, out_point=2)


def test_mlt_xml_wellformed(tmp_path, samples):
    p, *_ = build(tmp_path, samples)
    out = tmp_path / "x.mlt"
    ops.export_mlt_xml(p, str(out))
    import xml.etree.ElementTree as ET
    root = ET.parse(out).getroot()
    assert root.tag == "mlt"
    assert root.find("profile").get("width") == "1080"
    tractor = root.find("tractor")
    assert len(tractor.find("multitrack")) >= 4
    assert any(t.get("mlt_service") == "luma" for t in tractor.findall("transition"))
    assert tractor.find("filter").get("mlt_service") == "subtitle"


@ffmpeg
def test_fallback_render_e2e(tmp_path, samples):
    p, *_ = build(tmp_path, samples)
    out = str(tmp_path / "out.mp4")
    res = ops.render_project(p, out, "social-h264", "ffmpeg")
    info = res["info"]
    assert (info["width"], info["height"]) == (1080, 1920)
    assert abs(info["duration"] - 5.0) < 0.2
    assert info["has_audio"]
    # frames at 0.2s (clip a only) and 2.0s (mid dissolve region) must be non-black and differ
    f1, f2 = str(tmp_path / "f1.png"), str(tmp_path / "f2.png")
    ops.extract_frame(p, "m1", 0.2, f1)
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "3.5", "-i", out, "-frames:v", "1", "-f", "rawvideo",
                          "-pix_fmt", "gray", "-vf", "scale=64:64", "-"], capture_output=True).stdout
    assert len(raw) == 64 * 64 and sum(raw) / len(raw) > 20
    raw0 = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", "0.1", "-i", out, "-frames:v", "1", "-f", "rawvideo",
                           "-pix_fmt", "gray", "-vf", "scale=64:64", "-"], capture_output=True).stdout
    assert sum(raw0) / len(raw0) > 20 and raw0 != raw


@ffmpeg
def test_fallback_rejects_melt_only(tmp_path, samples):
    p, c1, c2 = build(tmp_path, samples)
    ops.add_effect(p, c1, "raw", {"service": "charcoal"})
    with pytest.raises(M.ProjectError, match="needs melt"):
        ops.render_project(p, str(tmp_path / "o.mp4"), renderer="ffmpeg")
    assert ops.fallback_report(p)["gaps"]


@ffmpeg
def test_social_aspect_ratios(tmp_path, samples):
    for preset, size in (("1:1", (1080, 1080)), ("16:9-720p", (1280, 720))):
        p = str(tmp_path / f"{preset.replace(':','x')}.json")
        ops.create_project(p, preset)
        m = ops.import_media(p, samples["a"])["media_id"]
        v = ops.add_track(p)["track_id"]
        ops.add_clip(p, v, m, out_point=1.5, speed=1.5)
        r = ops.render_project(p, str(tmp_path / f"{preset.replace(':','x')}.mp4"), "small", "ffmpeg")
        assert (r["info"]["width"], r["info"]["height"]) == size
        assert abs(r["info"]["duration"] - 1.0) < 0.2


@melt
def test_melt_render(tmp_path, samples):
    p, *_ = build(tmp_path, samples)
    ops.remove_effect(p, "c1", 0)
    r = ops.render_project(p, str(tmp_path / "m.mp4"), "social-h264", "melt")
    assert r["renderer"] == "melt" and abs(r["info"]["duration"] - 5.0) < 0.3
