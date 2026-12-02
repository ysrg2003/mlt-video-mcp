import shutil
import subprocess

import pytest


@pytest.fixture(scope="session")
def samples(tmp_path_factory):
    d = tmp_path_factory.mktemp("media")
    a, b, m = d / "a.mp4", d / "b.mp4", d / "music.wav"
    for out, src in ((a, "testsrc=s=640x360:r=25:d=4"), (b, "smptebars=s=640x360:r=25:d=4")):
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", src, "-f", "lavfi",
                        "-i", "sine=f=440:d=4", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        "-shortest", str(out)], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=220:d=10", str(m)], check=True)
    return {"a": str(a), "b": str(b), "music": str(m)}
