"""Download audio from various places and normalize it for the Lunii (mono 44.1 kHz MP3)."""
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urljoin, urlparse

from .util import AUDIO_EXTS, ffmpeg, http, run, sha1_file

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


def _cfg(cfg: dict | None) -> dict:
    if cfg is None:
        from . import config
        return config.load()
    return cfg


def _hms(text: str) -> float:
    h, m, sec = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(sec)


def probe_duration(path: Path) -> float | None:
    """Duration in seconds from the container header (needs ffmpeg)."""
    ff = ffmpeg()
    if not ff:
        return None
    r = subprocess.run([ff, "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    m = re.search(r"Duration:\s*(\d+:\d+:[\d.]+)", r.stderr)
    return _hms(m.group(1)) if m else None


def _parse_analysis(stderr: str) -> dict:
    times = re.findall(r"time=(\d+:\d+:[\d.]+)", stderr)
    duration = _hms(times[-1]) if times else None
    if duration is None:
        m = re.search(r"Duration:\s*(\d+:\d+:[\d.]+)", stderr)
        duration = _hms(m.group(1)) if m else 0.0
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*(-?[\d.]+)", stderr)]
    lead = tail = 0.0
    if starts and starts[0] <= 0.02:
        lead = ends[0] if ends else duration
    if starts:
        last_start = starts[-1]
        unmatched = len(ends) < len(starts)
        if unmatched or ends[-1] >= duration - 0.05:
            tail = max(0.0, duration - max(last_start, 0.0))
    summary = stderr[stderr.rfind("Integrated loudness"):] if "Integrated loudness" in stderr else stderr

    def num(pattern):
        m = re.search(pattern, summary)
        return float(m.group(1)) if m else None
    sr = re.search(r"Audio:[^\n]*?,\s*(\d+) Hz", stderr)
    return {
        "duration": round(duration, 3),
        "lufs": num(r"I:\s+(-?[\d.]+|-?inf) LUFS"),
        "true_peak": num(r"True peak:\s*Peak:\s+(-?[\d.]+|-?inf) dBFS"),
        "sample_peak": num(r"Sample peak:\s*Peak:\s+(-?[\d.]+|-?inf) dBFS"),
        "lead_silence": round(lead, 3),
        "tail_silence": round(tail, 3),
        "sample_rate": int(sr.group(1)) if sr else None,
    }


def analyze(path: Path, cache_file: Path | None = None) -> dict | None:
    """One ffmpeg pass: duration, integrated loudness (LUFS), true/sample peak (dBFS), silence at the start and
    end (seconds, below -50 dB), sample rate. None without ffmpeg. Cached by file sha1 in cache_file if given."""
    ff = ffmpeg()
    if not ff:
        return None
    key = None
    cache = {}
    if cache_file is not None:
        key = sha1_file(path)
        try:
            cache = json.loads(Path(cache_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
        if key in cache:
            return cache[key]
    r = subprocess.run([ff, "-hide_banner", "-i", str(path), "-vn", "-af",
                        "silencedetect=n=-50dB:d=0.1,ebur128=peak=true+sample:framelog=quiet", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg could not analyze {path}: {r.stderr.strip()[-300:]}")
    result = _parse_analysis(r.stderr)
    if cache_file is not None:
        cache[key] = result
        Path(cache_file).write_text(json.dumps(cache, indent=1), encoding="utf-8")
    return result


# --- breath / noise around synthetic speech -------------------------------------------------------------------
ENV_FRAME = 0.01          # envelope resolution (s)
ACTIVE_BELOW_REF = 30.0   # a frame is "active" when within this many dB of the clip's speech level (95th percentile)
WORD_GAP = 0.12           # gaps shorter than this stay inside one segment (between words)
NOISE_GAP = 0.20          # a segment this far (s) from the speech before/after it may be a breath ...
NOISE_BELOW_REF = 12.0    # ... when its peak is at least this many dB under the speech level
NOISE_MEAN_BELOW_REF = 16.0   # ... or when its mean level is at least this many dB under it
BLIP_MAX = 0.12           # a trailing blip this short (s) ...
BLIP_GAP = 0.08           # ... separated from the speech by this gap (s) ...
BLIP_BELOW_REF = 15.0     # ... and peaking this many dB under the speech level is a click/breath, not a word
TRIM_KEEP = 0.10          # seconds kept after the last (before the first) real segment
TRIM_FADE = 0.05          # fade out/in inside that margin


def speech_profile(path: Path, rate: int = 16000) -> dict | None:
    """Level envelope of a voice clip: speech level (dB), active segments [(start, end, peak_dB, mean_dB)] in seconds.
    Needs ffmpeg. Pure python (10 ms RMS frames), clips are a few seconds long."""
    import array
    ff = ffmpeg()
    if not ff:
        return None
    r = subprocess.run([ff, "-v", "error", "-i", str(path), "-vn", "-f", "s16le", "-ac", "1", "-ar", str(rate), "-"],
                       capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg could not decode {path}: {r.stderr.decode(errors='replace')[-300:]}")
    a = array.array("h")
    a.frombytes(r.stdout[:len(r.stdout) // 2 * 2])
    n = int(rate * ENV_FRAME)
    env = [10 * math.log10(sum(x * x for x in a[i:i + n]) / n / 1073741824 + 1e-12)
           for i in range(0, len(a) - n + 1, n)]
    if not env:
        return {"duration": 0.0, "ref": -99.0, "segments": []}
    ref = sorted(env)[int(len(env) * 0.95)]
    act = [i for i, v in enumerate(env) if v > ref - ACTIVE_BELOW_REF]
    runs: list[list[int]] = []
    for i in act:
        if runs and i - runs[-1][1] <= WORD_GAP / ENV_FRAME:
            runs[-1][1] = i
        else:
            runs.append([i, i])
    segs = []
    for x, y in runs:
        part = env[x:y + 1]
        mean = 10 * math.log10(sum(10 ** (v / 10) for v in part) / len(part))
        segs.append((x * ENV_FRAME, (y + 1) * ENV_FRAME, max(part), mean))
    return {"duration": len(env) * ENV_FRAME, "ref": ref, "segments": segs, "env": env}


def _quiet(seg, ref: float) -> bool:
    return seg[2] < ref - NOISE_BELOW_REF or seg[3] < ref - NOISE_MEAN_BELOW_REF


def _trim_tail_blips(profile: dict, end: float) -> float:
    """Chatterbox often ends a clip with a tiny quiet blip 80-120 ms after the last word (shorter than WORD_GAP, so
    the segments are merged). Look at the envelope with a finer gap and move `end` back before such blips."""
    env, ref = profile.get("env"), profile["ref"]
    if not env:
        return end
    thr, fine = ref - ACTIVE_BELOW_REF, int(0.05 / ENV_FRAME)
    runs: list[list[int]] = []
    last_frame = min(int(round(end / ENV_FRAME)), len(env)) - 1
    for i in range(last_frame + 1):
        if env[i] > thr:
            if runs and i - runs[-1][1] <= fine:
                runs[-1][1] = i
            else:
                runs.append([i, i])
    while len(runs) > 1:
        a, b = runs[-1]
        gap = (a - runs[-2][1] - 1) * ENV_FRAME
        if (b - a + 1) * ENV_FRAME <= BLIP_MAX and gap >= BLIP_GAP and max(env[a:b + 1]) < ref - BLIP_BELOW_REF:
            runs.pop()
        else:
            break
    return min(end, (runs[-1][1] + 1) * ENV_FRAME) if runs else end


def speech_span(profile: dict) -> tuple[float, float, list] | None:
    """(start, end, dropped) of the real speech. Segments are "solid" when close to the speech level. Quiet segments
    after the last solid one (or before the first) are breath/noise when a gap of NOISE_GAP separates the first of
    them from the solid speech; a soft word ending without that gap is kept. Chains of quiet bursts go together."""
    segs = list(profile["segments"])
    if not segs:
        return None
    ref = profile["ref"]
    solid = [i for i, g in enumerate(segs) if not _quiet(g, ref)]
    if not solid:
        return segs[0][0], segs[-1][1], []
    first, last = solid[0], solid[-1]
    dropped = []
    if last + 1 < len(segs) and segs[last + 1][0] - segs[last][1] >= NOISE_GAP:
        dropped += segs[last + 1:]
        segs = segs[:last + 1]
    if first > 0 and segs[first][0] - segs[first - 1][1] >= NOISE_GAP:
        dropped += segs[:first]
        segs = segs[first:]
    end = _trim_tail_blips(profile, segs[-1][1])
    return segs[0][0], max(end, segs[0][0]), dropped


def clean_speech(src: Path, out: Path) -> dict:
    """Cut breath/noise after the last (and before the first) real speech segment of a WAV, with a short fade.
    Copies the input when nothing needs cutting. Returns {"trimmed_end": s, "trimmed_start": s}."""
    ff = ffmpeg()
    prof = speech_profile(src) if ff else None
    span = speech_span(prof) if prof else None
    res = {"trimmed_start": 0.0, "trimmed_end": 0.0}
    if not span:
        if src != out:
            shutil.copyfile(src, out)
        return res
    start, end, _ = span
    t0 = max(start - TRIM_KEEP, 0.0) if start - TRIM_KEEP > 0.2 else 0.0
    t1 = min(end + TRIM_KEEP, prof["duration"])
    res["trimmed_start"] = t0
    res["trimmed_end"] = max(prof["duration"] - t1, 0.0)
    if res["trimmed_end"] < 0.03 and t0 == 0.0:
        if src != out:
            shutil.copyfile(src, out)
        res["trimmed_end"] = 0.0
        return res
    flt = []
    if t0 > 0:
        flt.append(f"afade=t=in:st={t0:.3f}:d={TRIM_FADE}")
    flt.append(f"afade=t=out:st={max(t1 - TRIM_FADE, 0):.3f}:d={TRIM_FADE}")
    run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src), "-af", ",".join(flt),
         "-ss", f"{t0:.3f}", "-t", f"{t1 - t0:.3f}", str(out)])
    return res


def _loudnorm_pass1(ff: str, wav: Path, target: float, tp: float) -> dict | None:
    r = subprocess.run([ff, "-hide_banner", "-nostats", "-i", str(wav), "-af",
                        f"loudnorm=I={target}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg loudnorm failed: {r.stderr.strip()[-300:]}")
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not m:
        return None
    data = json.loads(m.group(0))
    try:
        vals = {k: float(data[k]) for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")}
    except (KeyError, ValueError):
        return None
    if any(v in (float("inf"), float("-inf")) or v != v for v in vals.values()):
        return None  # silent input: nothing to measure
    return vals


def normalize(src: Path, out: Path, trim_start: float = 0, trim_end: float = 0,
              loudnorm: bool = True, duration: float | None = None, cfg: dict | None = None,
              clean_voice: bool = False) -> Path:
    """Re-encode to mono 44.1 kHz MP3 without tags (what STUdio's fs writer expects).

    With ffmpeg: decode (with trims) to a WAV, two-pass loudnorm to cfg loudness_target / true_peak, then encode
    adding silence only where the start (lead_silence) or end (tail_silence) is shorter than required, so running
    it again on its own output changes nothing."""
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
    cfg = _cfg(cfg)
    target_i, tp = float(cfg["loudness_target"]), float(cfg["true_peak"])
    lead_min, tail_min = float(cfg["lead_silence"]), float(cfg["tail_silence"])
    out = out.with_suffix(".mp3")
    # (a) decode + trims
    keep = None
    if trim_end:
        total = probe_duration(src)
        if total is not None:
            keep = max(total - trim_start - trim_end, 0.1)
    if duration:
        keep = min(keep, duration) if keep else duration
    with tempfile.TemporaryDirectory(prefix="lunii-norm-") as tmpd:
        tmp = Path(tmpd)
        raw = tmp / "raw.wav"
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
        if trim_start:
            cmd += ["-ss", str(trim_start)]
        cmd += ["-i", str(src), "-vn", "-map_metadata", "-1", "-ac", "1", "-ar", "44100"]
        if keep:
            cmd += ["-t", f"{keep:.3f}"]
        run(cmd + [str(raw)])
        if clean_voice:  # synthetic voice: cut breath/noise left after the last word (before the first)
            cleaned = tmp / "clean.wav"
            clean_speech(raw, cleaned)
            raw = cleaned
        # (b) two-pass loudnorm
        loud = raw
        stats = _loudnorm_pass1(ff, raw, target_i, tp) if loudnorm else None
        if stats:
            loud = tmp / "loud.wav"
            flt = (f"loudnorm=I={target_i}:TP={tp}:LRA=11:measured_I={stats['input_i']}:measured_TP={stats['input_tp']}"
                   f":measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}"
                   f":offset={stats['target_offset']}:linear=true")
            run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(raw), "-af", flt,
                 "-ar", "44100", "-ac", "1", str(loud)])
        elif loudnorm:
            print(f"warning: could not measure the loudness of {src.name}, left as is", file=sys.stderr)
        # (b2) short voice clips are often peak-limited: linear loudnorm cannot reach the target. Add the missing gain
        # and catch the peaks with a limiter instead of leaving the clip too quiet.
        info = analyze(loud)
        if loudnorm and info["lufs"] is not None and info["lufs"] < target_i - 1.0:
            gain = target_i - info["lufs"]
            limit = 10 ** ((tp - 0.5) / 20)
            boosted = tmp / "boost.wav"
            run([ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(loud), "-af",
                 f"volume={gain:.2f}dB,alimiter=limit={limit:.3f}:level=disabled:attack=2:release=50",
                 "-ar", "44100", "-ac", "1", str(boosted)])
            loud = boosted
            info = analyze(loud)
        # (c) silence at both ends
        filters = []
        if info["lead_silence"] < lead_min:
            filters.append(f"adelay={math.ceil((lead_min - info['lead_silence']) * 1000) + 20}:all=1")
        if info["tail_silence"] < tail_min:
            filters.append(f"apad=pad_dur={tail_min - info['tail_silence'] + 0.02:.3f}")
        # (d) encode
        enc = out.with_name(out.stem + ".tmp.mp3")
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(loud), "-vn", "-map_metadata", "-1"]
        if filters:
            cmd += ["-af", ",".join(filters)]
        cmd += ["-ac", "1", "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "128k", "-id3v2_version", "0", str(enc)]
        run(cmd)
        enc.replace(out)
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
          trim_start: float = 0, trim_end: float = 0, loudnorm: bool = True,
          duration: float | None = None, cfg: dict | None = None) -> Path:
    with tempfile.TemporaryDirectory(prefix="lunii-") as tmp:
        src = resolve(source, Path(tmp), index, allow_any_license)
        return normalize(src, out, trim_start, trim_end, loudnorm, duration, cfg)


# Advert handling (podcasts often glue a variable advert in front of the episode)
ADVERT_TOLERANCE = 1.5      # |measured - trims - expected| below this: the download is clean
ADVERT_MAX = 180.0          # a longer excess is not an advert, something else is wrong
MAX_DOWNLOADS = 4


def fetch_checked(source: str, out: Path, expected_duration: float, index: int = 0,
                  allow_any_license: bool = False, trim_start: float = 0, trim_end: float = 0,
                  loudnorm: bool = True, duration: float | None = None, cfg: dict | None = None) -> tuple[Path, dict]:
    """fetch() that compares the downloaded length with the feed's expected duration.

    diff = measured - trim_start - trim_end - expected. Up to MAX_DOWNLOADS downloads (adverts change between
    requests): the first with |diff| < 1.5 s wins; otherwise the smallest positive diff < 180 s is kept and that
    many seconds are cut at the start (advert_trim). diff < -1.5 s means a truncated download: try again.
    Returns (file, info) with info = {measured, diff, advert_trim, attempts, matched, warning}."""
    is_local = Path(source).exists()
    attempts = []   # (diff, measured, file)
    with tempfile.TemporaryDirectory(prefix="lunii-") as tmp:
        for i in range(1 if is_local else MAX_DOWNLOADS):
            sub = Path(tmp) / f"try{i}"
            sub.mkdir()
            src = resolve(source, sub, index, allow_any_license)
            measured = probe_duration(src)
            if measured is None:   # no ffmpeg: cannot check
                return normalize(src, out, trim_start, trim_end, loudnorm, duration, cfg), {
                    "measured": None, "diff": None, "advert_trim": None, "attempts": i + 1, "matched": None,
                    "warning": "durée non vérifiée (ffmpeg absent)"}
            diff = measured - trim_start - trim_end - expected_duration
            attempts.append((diff, measured, src))
            if abs(diff) < ADVERT_TOLERANCE:
                break
        info = {"attempts": len(attempts), "advert_trim": None, "warning": None}
        clean = next((a for a in attempts if abs(a[0]) < ADVERT_TOLERANCE), None)
        if clean:
            diff, measured, src = clean
            info.update(measured=round(measured, 2), diff=round(diff, 2), matched=True)
            advert = 0.0
        else:
            over = [a for a in attempts if ADVERT_TOLERANCE <= a[0] < ADVERT_MAX]
            if over:
                diff, measured, src = min(over, key=lambda a: a[0])
                advert = round(diff, 1)
                info.update(measured=round(measured, 2), diff=round(diff, 2), advert_trim=advert, matched=True,
                            warning=f"publicité probable: {advert:.1f} s coupées au début "
                                    f"(aucun des {len(attempts)} téléchargements n'a la durée attendue)")
            else:
                diff, measured, src = min(attempts, key=lambda a: abs(a[0]))
                advert = 0.0
                info.update(measured=round(measured, 2), diff=round(diff, 2), matched=False,
                            warning=f"durée mesurée {measured:.0f} s très différente de la durée attendue "
                                    f"{expected_duration:.0f} s (écart {diff:+.0f} s): fichier tronqué ou mauvais épisode ?")
        if info["warning"]:
            print(f"warning: {info['warning']}", file=sys.stderr)
        result = normalize(src, out, trim_start + advert, trim_end, loudnorm, duration, cfg)
    return result, info
