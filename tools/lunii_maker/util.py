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


_ZIP_FIELDS = ("title", "author", "age", "age_min", "age_max", "version", "language")


def render_zip_name(meta: dict, cfg: dict) -> str:
    """File name stem (no .zip) of a pack zip, from meta["zip_name"] or cfg["zip_name_template"].
    Raises ValueError on an unknown placeholder or a malformed template."""
    template = meta.get("zip_name") or cfg.get("zip_name_template") or "{title}"
    age_min = meta.get("age_min")
    if age_min is None:
        age_min = cfg.get("age_min", 3)
    age_max = meta.get("age_max")
    values = {
        "title": meta.get("title") or "",
        "author": meta.get("author") or "",
        "age": age_min,
        "age_min": age_min,
        "age_max": "" if age_max is None else age_max,
        "version": meta.get("version", 1),
        "language": meta.get("language") or cfg.get("language", "fr"),
    }
    try:
        text = template.format(**values)
    except KeyError as e:
        raise ValueError(f"unknown placeholder {e} in zip name template '{template}'; "
                         f"use {', '.join('{' + f + '}' for f in _ZIP_FIELDS)}") from None
    except (IndexError, ValueError) as e:
        raise ValueError(f"bad zip name template '{template}': {e}") from None
    # an empty field (no author...) must not leave "-  -" behind
    text = re.sub(r"(?:\s*-\s*){2,}", " - ", text)
    text = re.sub(r"\s+", " ", text).strip(" -")
    return safe_filename(text)


def fmt_minutes(seconds: float) -> str:
    return f"{max(1, round(seconds / 60))} min"


def fmt_total(seconds: float) -> str:
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(1, minutes)} min"
    return f"{minutes // 60} h {minutes % 60:02d}"
