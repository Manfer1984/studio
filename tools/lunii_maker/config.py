"""Settings for lunii_maker.

Values come from, in order of priority:
1. environment variables (LUNII_*),
2. the user config file ~/.lunii_maker.json,
3. built-in defaults (STUdio's default library ~/.studio/library).
"""
import json
import os
from pathlib import Path

USER_AGENT = "lunii-maker/0.1 (personal story pack builder)"
CONFIG_FILE = Path(os.environ.get("LUNII_CONFIG", Path.home() / ".lunii_maker.json"))

DEFAULTS = {
    # Where STUdio looks for packs. STUdio.bat bundles may override user.home: point this at <install>/.studio/library
    "library_dir": str(Path.home() / ".studio" / "library"),
    # Working folder: one sub-folder per pack
    "stories_dir": str(Path.home() / "lunii-stories"),
    # Folder searched by the "local" audio source
    "local_audio_dir": str(Path.home() / "lunii-stories" / "_audio"),
    # Voice settings
    "language": "fr",
    "tts_engine": "chatterbox",          # chatterbox | f5 | edge | sapi | elevenlabs
    "voice_reference": str(Path.home() / ".lunii_maker" / "voice" / "reference.wav"),
    "voice_reference_text": "",          # transcript of the reference clip (needed by f5)
    "edge_voice": "fr-FR-DeniseNeural",
    "sapi_voice": "Microsoft Hortense Desktop",
    # Python interpreter of the separate venv holding the heavy local TTS engines
    "tts_python": str(Path(__file__).resolve().parent.parent / ".venv-tts" / "Scripts" / "python.exe"),
    "menu_text": "Choisis une histoire avec la molette.",
    # Zip file name (without .zip). Placeholders: {title} {author} {age} {age_min} {age_max} {version} {language}
    "zip_name_template": "{title} - {author} - {age}+ - v{version}",
    # Default minimum age when a pack does not say
    "age_min": 3,
    # Audio: integrated loudness (LUFS), true peak ceiling (dBTP), silence guaranteed at start / end (seconds)
    "loudness_target": -16,
    "true_peak": -1.0,
    "lead_silence": 0.5,
    "tail_silence": 0.3,
}

ENV_MAP = {
    "library_dir": "LUNII_LIBRARY_DIR",
    "stories_dir": "LUNII_STORIES_DIR",
    "local_audio_dir": "LUNII_LOCAL_AUDIO_DIR",
    "tts_engine": "LUNII_TTS_ENGINE",
    "voice_reference": "LUNII_VOICE_REFERENCE",
    "tts_python": "LUNII_TTS_PYTHON",
}


def load() -> dict:
    cfg = dict(DEFAULTS)
    if CONFIG_FILE.exists():
        cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
    for key, env in ENV_MAP.items():
        if os.environ.get(env):
            cfg[key] = os.environ[env]
    return cfg


def save(updates: dict) -> Path:
    current = {}
    if CONFIG_FILE.exists():
        current = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    current.update(updates)
    CONFIG_FILE.write_text(json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8")
    return CONFIG_FILE
