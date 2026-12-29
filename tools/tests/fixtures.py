"""Generated fixtures shared by the pack / upgrade / quality tests (ffmpeg lavfi audio, PIL images)."""
import shutil
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from lunii_maker import audio, config, pack
from lunii_maker.util import ffmpeg

from .test_audio import speech_like

FF = ffmpeg()
CFG = dict(config.DEFAULTS)
_clip_dir = None


def good_clip() -> Path:
    """A mono 44.1 kHz MP3 that passes every C2 criterion (made once per test run)."""
    global _clip_dir
    if _clip_dir is None:
        _clip_dir = tempfile.TemporaryDirectory()
        d = Path(_clip_dir.name)
        speech_like(d / "raw.wav", lead=0.0, body=2.0, tail=0.0, volume=0.2)
        audio.normalize(d / "raw.wav", d / "good.mp3", cfg=CFG)
    return Path(_clip_dir.name) / "good.mp3"


def bad_clip(path: Path) -> Path:
    """Too quiet, no lead silence: fails C2."""
    speech_like(path.with_suffix(".wav"), lead=0.0, body=2.0, tail=0.0, volume=1.0)
    audio_mp3 = path.with_suffix(".mp3")
    from lunii_maker.util import run
    run([FF, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path.with_suffix(".wav")), "-ac", "1", "-ar", "44100", str(audio_mp3)])
    path.with_suffix(".wav").unlink()
    return audio_mp3


def circle(path: Path, size=(320, 240)) -> Path:
    img = Image.new("RGB", size, (0, 0, 0))
    w, h = size
    ImageDraw.Draw(img).ellipse((w * .3, h * .25, w * .7, h * .75), fill=(255, 255, 255))
    img.save(path)
    return path


def make_pack(root: Path, title="Toudou", n=2, author="Radio France", description="Les aventures de Toudou.",
              meta_extra: dict | None = None, audio_ok=True) -> Path:
    """A complete pack folder with n stories (schema 2 metadata)."""
    pack_dir = pack.scaffold(root, title, [f"Histoire {i}" for i in range(1, n + 1)], description, CFG)
    meta = pack.load(pack_dir)
    meta.update(author=author, age_min=3, description=description, **(meta_extra or {}))
    pack.save(pack_dir, meta)
    clip = good_clip()
    circle(pack_dir / "cover.png")
    shutil.copy(clip, pack_dir / "cover.mp3")
    shutil.copy(clip, pack_dir / "menu.mp3")
    for s in meta["stories"]:
        d = pack_dir / s["dir"]
        circle(d / "image.png")
        shutil.copy(clip, d / "title.mp3")
        shutil.copy(clip, d / "story.mp3")
    return pack_dir
