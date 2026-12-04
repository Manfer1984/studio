"""Download audio from various places and normalize it for the Lunii (mono 44.1 kHz MP3)."""
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .util import AUDIO_EXTS, ffmpeg, http, run

AUDIO_LINK_RE = re.compile(r"""(?:href|src|data-src|data-url)\s*=\s*["']([^"']+?\.(?:mp3|ogg|oga|m4a|wav)(?:\?[^"']*)?)["']""", re.I)


def _is_youtube(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(h in host for h in ("youtube.com", "youtu.be"))


def _download(url: str, dest_dir: Path) -> Path:
    name = Path(urlparse(url).path).name or "audio.mp3"
    dest = dest_dir / re.sub(r"[^A-Za-z0-9._-]", "_", name)
    with http().get(url, stream=True, timeout=120, allow_redirects=True) as r:
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "text/html" in ctype:
            raise ValueError("html")
        if not dest.suffix:
            dest = dest.with_suffix(".mp3")
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 16):
                f.write(chunk)
    return dest


def audio_links_in_page(url: str) -> list[str]:
    r = http().get(url, timeout=60)
    r.raise_for_status()
    links = []
    for m in AUDIO_LINK_RE.finditer(r.text):
        link = urljoin(url, m.group(1).replace("&amp;", "&"))
        if link not in links:
            links.append(link)
    return links


def archive_files(identifier: str) -> list[dict]:
    r = http().get(f"https://archive.org/metadata/{identifier}", timeout=60)
    r.raise_for_status()
    files = []
    for f in r.json().get("files", []):
        name = f.get("name", "")
        # archive.org derives several copies; keep the VBR/original mp3s
        if name.lower().endswith(".mp3") and "_64kb" not in name:
            files.append({
                "name": name,
                "title": f.get("title") or name,
                "duration": f.get("length"),
                "url": f"https://archive.org/download/{identifier}/{name}",
            })
    return files


def youtube_info(url: str) -> dict:
    import yt_dlp
    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as ydl:
        return ydl.extract_info(url, download=False)


def _youtube_download(url: str, dest_dir: Path, allow_any_license: bool) -> Path:
    import yt_dlp
    info = youtube_info(url)
    lic = (info.get("license") or "").lower()
    if "creative commons" not in lic and not allow_any_license:
        raise PermissionError(
            f"YouTube video license is '{info.get('license') or 'standard YouTube license'}', not Creative Commons. "
            "Re-run with --allow-any-license only if you have the right to use it privately.")
    opts = {"quiet": True, "noplaylist": True, "format": "bestaudio/best",
            "outtmpl": str(dest_dir / "yt.%(ext)s")}
    ff = ffmpeg()
    if ff:
        opts["ffmpeg_location"] = str(Path(ff).parent)
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([url])
    return next(dest_dir.glob("yt.*"))


def resolve(source: str, dest_dir: Path, index: int = 0, allow_any_license: bool = False) -> Path:
    """Turn a path / URL / archive:ID[/file] / web page into a local audio file."""
    p = Path(source)
    if p.exists():
        return p
    if source.startswith("archive:"):
        ident, _, fname = source[len("archive:"):].partition("/")
        if not fname:
            files = archive_files(ident)
            if not files:
                raise ValueError(f"no mp3 in archive.org item {ident}")
            source = files[index]["url"]
        else:
            source = f"https://archive.org/download/{ident}/{fname}"
    if _is_youtube(source):
        return _youtube_download(source, dest_dir, allow_any_license)
    try:
        return _download(source, dest_dir)
    except ValueError as e:
        if str(e) != "html":
            raise
    # A web page: look for audio links in it
    links = audio_links_in_page(source)
    if not links:
        raise ValueError(f"no audio link found in page {source}")
    print(f"Found {len(links)} audio link(s) in page, using #{index}: {links[index]}", file=sys.stderr)
    return _download(links[index], dest_dir)


def normalize(src: Path, out: Path, trim_start: float = 0, trim_end: float = 0,
              loudnorm: bool = False, duration: float | None = None) -> Path:
    """Re-encode to mono 44.1 kHz MP3 without tags (what STUdio's fs writer expects)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    ff = ffmpeg()
    if not ff:
        if src.suffix.lower() not in AUDIO_EXTS:
            raise RuntimeError(f"{src.suffix} audio needs ffmpeg to be converted (winget install Gyan.FFmpeg)")
        if trim_start or trim_end or loudnorm or duration:
            print("warning: ffmpeg not found, trim/normalize skipped", file=sys.stderr)
        target = out.with_suffix(src.suffix.lower())
        if src.resolve() != target.resolve():
            shutil.copyfile(src, target)
        return target
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
    if trim_start:
        cmd += ["-ss", str(trim_start)]
    cmd += ["-i", str(src), "-vn", "-map_metadata", "-1", "-ac", "1", "-ar", "44100"]
    filters = []
    if trim_end:
        filters.append(f"areverse,atrim=start={trim_end},areverse")
    if loudnorm:
        filters.append("loudnorm=I=-16:TP=-1.5:LRA=11")
    if filters:
        cmd += ["-af", ",".join(filters)]
    if duration:
        cmd += ["-t", str(duration)]
    out = out.with_suffix(".mp3")
    tmp = out.with_name(out.stem + ".tmp.mp3")
    cmd += ["-codec:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", str(tmp)]
    run(cmd)
    tmp.replace(out)
    return out


def loudness(path: Path) -> float | None:
    """Integrated loudness in LUFS (EBU R128), or None without ffmpeg."""
    ff = ffmpeg()
    if not ff:
        return None
    r = run([ff, "-hide_banner", "-nostats", "-i", str(path), "-af", "ebur128=framelog=quiet", "-f", "null", "-"])
    found = re.findall(r"I:\s+(-?[\d.]+) LUFS", r.stderr)
    return float(found[-1]) if found else None


def fetch(source: str, out: Path, index: int = 0, allow_any_license: bool = False,
          trim_start: float = 0, trim_end: float = 0, loudnorm: bool = False,
          duration: float | None = None) -> Path:
    with tempfile.TemporaryDirectory(prefix="lunii-") as tmp:
        src = resolve(source, Path(tmp), index, allow_any_license)
        return normalize(src, out, trim_start, trim_end, loudnorm, duration)
