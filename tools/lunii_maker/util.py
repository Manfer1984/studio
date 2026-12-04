import hashlib
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

import requests

from .config import USER_AGENT

AUDIO_EXTS = (".mp3", ".ogg", ".oga", ".wav")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp")


def http() -> requests.Session:
    s = requests.Session()
    s.headers["User-Agent"] = USER_AGENT
    return s


def slugify(text: str, max_len: int = 40) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].strip("-") or "story"


def safe_filename(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip().rstrip(".") or "pack"


def sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_file(folder: Path, stem: str, exts) -> Path | None:
    for ext in exts:
        p = folder / f"{stem}{ext}"
        if p.exists():
            return p
    return None


def ffmpeg() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    # winget installs ffmpeg under the user's packages folder and only updates PATH for new shells
    base = Path.home() / "AppData" / "Local" / "Microsoft" / "WinGet" / "Packages"
    if base.exists():
        for p in base.glob("Gyan.FFmpeg*/**/bin/ffmpeg.exe"):
            return str(p)
    return None


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace", **kw)


def parse_duration(value) -> int | None:
    """Return seconds from '01:02:03', '62:03', '3723' or None."""
    if value in (None, ""):
        return None
    try:
        parts = [float(p) for p in str(value).split(":")]
    except ValueError:
        return None
    secs = 0.0
    for p in parts:
        secs = secs * 60 + p
    return int(secs)
