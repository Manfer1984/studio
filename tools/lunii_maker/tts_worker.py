"""Chatterbox Multilingual voice cloning worker.

Runs inside the separate TTS venv (tools/.venv-tts), never imported by the main tool:
    python tts_worker.py jobs.json
jobs.json = {"language": "fr", "reference": "ref.wav", "jobs": [{"text": "...", "out": "x.wav"}, ...]}
The model is loaded once for the whole batch. Long texts are split into sentences, synthesized
chunk by chunk and joined with short pauses.
"""
import json
import re
import sys
import time

MAX_CHARS = 250
PAUSE_S = 0.35


def chunks(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    sentences = re.split(r"(?<=[.!?…»])\s+", text)
    out, cur = [], ""
    for s in sentences:
        while len(s) > MAX_CHARS:  # very long sentence: cut at a comma or space
            cut = max(s.rfind(",", 0, MAX_CHARS), s.rfind(" ", 0, MAX_CHARS))
            cut = cut if cut > 50 else MAX_CHARS
            out.append(s[:cut + 1].strip())
            s = s[cut + 1:].strip()
        if cur and len(cur) + len(s) + 1 > MAX_CHARS:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return [c for c in out if c]


def main(job_file: str):
    import torch
    import torchaudio as ta
    from chatterbox.mtl_tts import ChatterboxMultilingualTTS

    spec = json.load(open(job_file, encoding="utf-8"))
    device = "cuda" if torch.cuda.is_available() else "cpu"
    t0 = time.time()
    print(f"[chatterbox] loading model on {device}...", file=sys.stderr, flush=True)
    model = ChatterboxMultilingualTTS.from_pretrained(device=device)
    print(f"[chatterbox] model ready in {time.time() - t0:.0f}s", file=sys.stderr, flush=True)
    silence = torch.zeros(1, int(model.sr * PAUSE_S))
    for i, job in enumerate(spec["jobs"], 1):
        parts = chunks(job["text"])
        pieces = []
        for j, part in enumerate(parts, 1):
            t = time.time()
            wav = model.generate(part, language_id=spec.get("language", "fr"),
                                 audio_prompt_path=spec["reference"])
            pieces += [wav.cpu(), silence]
            print(f"[chatterbox] clip {i}/{len(spec['jobs'])} part {j}/{len(parts)} ({time.time() - t:.0f}s)",
                  file=sys.stderr, flush=True)
        ta.save(job["out"], torch.cat(pieces[:-1], dim=1), model.sr)


if __name__ == "__main__":
    main(sys.argv[1])
