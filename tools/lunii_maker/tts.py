"""Text-to-speech engines.

chatterbox  : local voice cloning (Chatterbox Multilingual, MIT). Runs in the separate .venv-tts via tts_worker.py.
edge        : Microsoft Edge online neural voices (free, no cloning).
sapi        : Windows built-in voice (offline, no cloning).
elevenlabs  : ElevenLabs API with your cloned voice (paid; ELEVENLABS_API_KEY + ELEVENLABS_VOICE_ID).
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import audio, config
from .util import ffmpeg, http

ENGINES = ("chatterbox", "edge", "sapi", "elevenlabs")
WORKER = Path(__file__).resolve().parent / "tts_worker.py"


def _finish(raw: Path, out: Path, cfg: dict | None = None) -> Path:
    """Normalize the engine output to mono 44.1k mp3 when ffmpeg is there, else keep the raw format.
    Loudness is normalized too: cloned voices follow the reference recording, which is often quiet."""
    if ffmpeg():
        return audio.normalize(raw, out.with_suffix(".mp3"), loudnorm=True, cfg=cfg, clean_voice=True)
    target = out.with_suffix(raw.suffix)
    raw.replace(target)
    return target


def _edge(jobs, cfg):
    import edge_tts

    async def go():
        for text, out in jobs:
            await edge_tts.Communicate(text, cfg["edge_voice"]).save(str(out))
    asyncio.run(go())


def _sapi(jobs, cfg):
    for text, out in jobs:
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            f"try {{ $s.SelectVoice('{cfg['sapi_voice']}') }} catch {{}};"
            f"$s.SetOutputToWaveFile('{out}');"
            "$s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", script], input=text,
                       text=True, encoding="utf-8", check=True)


def _elevenlabs(jobs, cfg):
    key, voice = os.environ.get("ELEVENLABS_API_KEY"), os.environ.get("ELEVENLABS_VOICE_ID")
    if not key or not voice:
        raise RuntimeError("Set ELEVENLABS_API_KEY and ELEVENLABS_VOICE_ID (see `clone-voice`).")
    s = http()
    for text, out in jobs:
        r = s.post(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                   params={"output_format": "mp3_44100_128"},
                   headers={"xi-api-key": key},
                   json={"text": text, "model_id": "eleven_multilingual_v2"}, timeout=300)
        r.raise_for_status()
        out.write_bytes(r.content)


def _chatterbox(jobs, cfg):
    py = Path(cfg["tts_python"])
    if not py.exists():
        raise RuntimeError(f"TTS venv not found ({py}). Run tools/setup_tts.ps1 first, or use --engine edge.")
    ref = Path(cfg["voice_reference"])
    if not ref.exists():
        raise RuntimeError(f"Voice reference {ref} missing. Record 10-30 s of your voice, then `set-voice <file>`.")
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"language": cfg["language"], "reference": str(ref),
                   "jobs": [{"text": t, "out": str(o)} for t, o in jobs]}, f, ensure_ascii=False)
        job_file = f.name
    try:
        # model loading is slow: one worker process synthesizes the whole batch
        subprocess.run([str(py), str(WORKER), job_file], check=True)
    finally:
        os.unlink(job_file)


RAW_EXT = {"chatterbox": ".wav", "edge": ".mp3", "sapi": ".wav", "elevenlabs": ".mp3"}
IMPL = {"chatterbox": _chatterbox, "edge": _edge, "sapi": _sapi, "elevenlabs": _elevenlabs}


# Clips are normalized to cfg loudness_target (-16 LUFS). More than 5 LU below means a glitch (e.g. a click when
# chatterbox forces the end of a clip) took the whole peak budget, so the voice itself stayed quiet.
QUIET_LUFS = config.DEFAULTS["loudness_target"] - 5


def _quiet_lufs(cfg: dict | None) -> float:
    return float(cfg["loudness_target"]) - 5 if cfg else QUIET_LUFS


def _too_quiet(path: Path, cfg: dict | None = None) -> bool:
    level = audio.loudness(path)
    return level is not None and level < _quiet_lufs(cfg)


def synthesize(items: list[tuple[str, Path]], cfg: dict, engine: str | None = None, retries: int = 2) -> list[Path]:
    """items: [(text, output path without caring about extension)] -> final files.
    With chatterbox (random sampling), clips that come out too quiet are generated again and the loudest take kept."""
    engine = engine or cfg["tts_engine"]
    if engine not in IMPL:
        raise ValueError(f"unknown TTS engine {engine}; choose from {', '.join(ENGINES)}")
    if not items:
        return []
    results = _synthesize_once(items, cfg, engine)
    for _ in range(retries if engine == "chatterbox" else 0):
        quiet = [i for i, p in enumerate(results) if _too_quiet(p, cfg)]
        if not quiet:
            break
        print(f"{len(quiet)} clip(s) too quiet (audio glitch), generating them again...", file=sys.stderr)
        redo = _synthesize_once([(items[i][0], items[i][1].with_name(items[i][1].stem + "-retry")) for i in quiet],
                                cfg, engine)
        for i, new in zip(quiet, redo):
            if (audio.loudness(new) or -99) > (audio.loudness(results[i]) or -99):
                new.replace(results[i])
            else:
                new.unlink()
    for p in results:
        if _too_quiet(p, cfg):
            print(f"warning: {p} is still quiet ({audio.loudness(p):.1f} LUFS, target {cfg['loudness_target']}): listen to it", file=sys.stderr)
    return results


def _synthesize_once(items: list[tuple[str, Path]], cfg: dict, engine: str) -> list[Path]:
    with tempfile.TemporaryDirectory(prefix="lunii-tts-") as tmp:
        jobs = [(text, Path(tmp) / f"{i}{RAW_EXT[engine]}") for i, (text, _) in enumerate(items)]
        print(f"Synthesizing {len(jobs)} clip(s) with {engine}...", file=sys.stderr)
        IMPL[engine](jobs, cfg)
        results = []
        for (_, raw), (_, out) in zip(jobs, items):
            out.parent.mkdir(parents=True, exist_ok=True)
            results.append(_finish(raw, out, cfg))
        return results


def clone_elevenlabs(samples: list[Path], name: str = "Lunii voice") -> str:
    key = os.environ.get("ELEVENLABS_API_KEY")
    if not key:
        raise RuntimeError("Set ELEVENLABS_API_KEY first.")
    files = [("files", (p.name, open(p, "rb"))) for p in samples]
    try:
        r = http().post("https://api.elevenlabs.io/v1/voices/add", headers={"xi-api-key": key},
                        data={"name": name}, files=files, timeout=300)
        r.raise_for_status()
    finally:
        for _, (_, fh) in files:
            fh.close()
    return r.json()["voice_id"]
