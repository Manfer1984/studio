import math
import random
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from lunii_maker import audio, config
from lunii_maker.util import ffmpeg

FF = ffmpeg()
CFG = dict(config.DEFAULTS)
SR = 16000


def tone(sec, amp=0.3, decay=0.0):
    out = []
    for i in range(int(sec * SR)):
        t = i / SR
        env = math.exp(-decay * t) if decay else 1.0
        out.append(amp * env * math.sin(2 * math.pi * 440 * t))
    return out


def noise(sec, amp):
    rnd = random.Random(1)
    return [amp * (rnd.random() * 2 - 1) for _ in range(int(sec * SR))]


def silence(sec):
    return [0.0] * int(sec * SR)


def write(path: Path, *parts) -> Path:
    samples = [x for p in parts for x in p]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(b"".join(struct.pack("<h", int(max(-1, min(1, x)) * 32767)) for x in samples))
    return path


@unittest.skipUnless(FF, "ffmpeg not installed")
class VoiceCleanTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def end_of_speech(self, wav):
        return audio.speech_span(audio.speech_profile(wav))[1]

    def test_trailing_noise_after_gap_is_removed(self):
        src = write(self.d / "a.wav", silence(0.3), tone(1.0), silence(0.4), noise(0.4, 0.02), silence(0.5))
        self.assertGreater(len(audio.speech_profile(src)["segments"]), 1)
        out = self.d / "b.wav"
        res = audio.clean_speech(src, out)
        self.assertGreater(res["trimmed_end"], 0.5)
        after = audio.speech_profile(out)
        self.assertEqual(len(after["segments"]), 1)
        self.assertLess(after["duration"], 1.6)
        self.assertAlmostEqual(self.end_of_speech(out), 1.3, delta=0.08)

    def test_short_blip_right_after_the_last_word_is_removed(self):
        # Chatterbox tail: ~60 ms blip, 100 ms after the word (closer than WORD_GAP)
        src = write(self.d / "a.wav", silence(0.3), tone(1.0), silence(0.1), noise(0.06, 0.02), silence(0.5))
        end = self.end_of_speech(src)
        self.assertLess(end, 1.4)
        self.assertGreater(end, 1.25)

    def test_short_soft_word_end_is_kept(self):
        # a soft ending only 12 dB under the speech and 40 ms away is part of the word
        src = write(self.d / "a.wav", silence(0.3), tone(1.0), silence(0.04), tone(0.08, 0.08), silence(0.5))
        self.assertGreater(self.end_of_speech(src), 1.4)

    def test_chain_of_noise_bursts_is_removed(self):
        # bursts closer to each other than the gap rule, but the first one is far from the speech
        src = write(self.d / "a.wav", silence(0.3), tone(1.0), silence(0.4), noise(0.1, 0.02), silence(0.1),
                    noise(0.2, 0.02), silence(0.5))
        out = self.d / "b.wav"
        audio.clean_speech(src, out)
        self.assertEqual(len(audio.speech_profile(out)["segments"]), 1)
        self.assertLess(audio.speech_profile(out)["duration"], 1.6)

    def test_leading_noise_is_removed(self):
        src = write(self.d / "a.wav", noise(0.3, 0.02), silence(0.5), tone(1.0), silence(0.3))
        out = self.d / "b.wav"
        res = audio.clean_speech(src, out)
        self.assertGreater(res["trimmed_start"], 0.3)
        self.assertEqual(len(audio.speech_profile(out)["segments"]), 1)

    def test_soft_decay_ending_is_kept(self):
        # a word ending that fades out softly (no gap): must not be cut
        src = write(self.d / "a.wav", silence(0.3), tone(0.8), tone(0.5, amp=0.3, decay=6), silence(0.5))
        before = self.end_of_speech(src)
        out = self.d / "b.wav"
        audio.clean_speech(src, out)
        self.assertGreaterEqual(self.end_of_speech(out), before - 0.05)

    def test_quiet_but_close_word_after_gap_is_kept(self):
        # a second phrase after a pause, only 6 dB under the first: real speech
        src = write(self.d / "a.wav", silence(0.2), tone(0.8), silence(0.4), tone(0.5, amp=0.15), silence(0.4))
        out = self.d / "b.wav"
        audio.clean_speech(src, out)
        self.assertEqual(len(audio.speech_profile(out)["segments"]), 2)

    def test_clean_clip_keeps_its_speech(self):
        # nothing to remove: only the silence after the speech is shortened
        src = write(self.d / "a.wav", silence(0.3), tone(1.0), silence(0.3))
        out = self.d / "b.wav"
        audio.clean_speech(src, out)
        after = audio.speech_profile(out)
        self.assertEqual(len(after["segments"]), 1)
        self.assertAlmostEqual(self.end_of_speech(out), self.end_of_speech(src), delta=0.06)

    def test_normalize_clean_voice_end_to_end(self):
        src = write(self.d / "a.wav", tone(1.0), silence(0.4), noise(0.4, 0.02), silence(0.5))
        out = audio.normalize(src, self.d / "o.mp3", cfg=CFG, clean_voice=True)
        info = audio.analyze(out)
        self.assertLess(info["duration"], 1.0 + 0.1 + CFG["lead_silence"] + CFG["tail_silence"] + 0.25)
        self.assertGreaterEqual(info["tail_silence"], CFG["tail_silence"] - 0.05)
        self.assertGreaterEqual(info["lead_silence"], CFG["lead_silence"] - 0.05)


if __name__ == "__main__":
    unittest.main()
