import tempfile
import unittest
from pathlib import Path

from lunii_maker import audio, config
from lunii_maker.util import ffmpeg, run

FF = ffmpeg()
CFG = dict(config.DEFAULTS)


def make(path: Path, expr: str, dur: float, *filters: str) -> Path:
    """ffmpeg-generated fixture. expr: a lavfi source, e.g. 'sine=frequency=440'."""
    cmd = [FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", f"{expr}:duration={dur}"]
    if filters:
        cmd += ["-af", ",".join(filters)]
    run(cmd + ["-ar", "44100", "-ac", "1", str(path)])
    return path


def speech_like(path: Path, lead: float, body: float, tail: float, volume: float = 0.1) -> Path:
    """lead s of silence, body s of tone, tail s of silence."""
    ms = int(lead * 1000)
    flt = [f"volume={volume}"]
    if lead:
        flt.append(f"adelay={ms}:all=1")
    if tail:
        flt.append(f"apad=pad_dur={tail}")
    return make(path, "sine=frequency=440", body, *flt)


@unittest.skipUnless(FF, "ffmpeg not installed")
class AnalyzeTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def test_parsing(self):
        f = speech_like(self.d / "a.wav", lead=1.0, body=3.0, tail=0.8)
        info = audio.analyze(f)
        self.assertAlmostEqual(info["duration"], 4.8, delta=0.1)
        self.assertAlmostEqual(info["lead_silence"], 1.0, delta=0.1)
        self.assertAlmostEqual(info["tail_silence"], 0.8, delta=0.1)
        self.assertEqual(info["sample_rate"], 44100)
        self.assertLess(info["lufs"], -10)
        self.assertLess(info["true_peak"], 0)
        self.assertLess(info["sample_peak"], 0)

    def test_no_silence(self):
        f = make(self.d / "a.wav", "sine=frequency=440", 2, "volume=0.2")
        info = audio.analyze(f)
        self.assertEqual(info["lead_silence"], 0)
        self.assertEqual(info["tail_silence"], 0)

    def test_cache(self):
        f = speech_like(self.d / "a.wav", 0.6, 1.0, 0.4)
        cache = self.d / "cache.json"
        first = audio.analyze(f, cache)
        self.assertTrue(cache.exists())
        self.assertEqual(audio.analyze(f, cache), first)


@unittest.skipUnless(FF, "ffmpeg not installed")
class NormalizeTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def norm(self, src, name="out.mp3", **kw):
        return audio.normalize(src, self.d / name, cfg=CFG, **kw)

    def test_loudness_and_peak(self):
        src = speech_like(self.d / "q.wav", 0.6, 4.0, 0.5, volume=0.03)   # quiet
        info = audio.analyze(self.norm(src))
        self.assertAlmostEqual(info["lufs"], -16, delta=1.0)
        self.assertLessEqual(info["true_peak"], -0.5)
        self.assertEqual(info["sample_rate"], 44100)

    def test_peak_limited_clip_still_reaches_target(self):
        # sparse clicks: very peaky, so linear loudnorm alone cannot reach -16 LUFS without clipping
        src = self.d / "p.wav"
        run([FF, "-y", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
             "aevalsrc='if(lt(mod(t,0.2),0.002),0.8*sin(2*PI*1000*t),0.05*sin(2*PI*300*t))':d=3:s=44100",
             "-ac", "1", str(src)])
        info = audio.analyze(self.norm(src))
        self.assertGreaterEqual(info["lufs"], -17.6)
        self.assertLessEqual(info["true_peak"], -0.5)

    def test_loud_source_is_brought_down(self):
        src = speech_like(self.d / "l.wav", 0.6, 4.0, 0.5, volume=0.9)
        self.assertAlmostEqual(audio.analyze(self.norm(src))["lufs"], -16, delta=1.0)

    def test_pads_only_what_is_missing(self):
        # enough silence both sides: nothing added
        ok = speech_like(self.d / "ok.wav", 0.8, 3.0, 0.6)
        out = self.norm(ok, "ok.mp3")
        before, after = audio.analyze(ok), audio.analyze(out)
        self.assertAlmostEqual(after["duration"], before["duration"], delta=0.12)
        # no silence at all: both ends padded to the minimum
        bare = make(self.d / "bare.wav", "sine=frequency=440", 3, "volume=0.1")
        a = audio.analyze(self.norm(bare, "bare.mp3"))
        self.assertGreaterEqual(a["lead_silence"], 0.5)
        self.assertLess(a["lead_silence"], 0.7)
        self.assertGreaterEqual(a["tail_silence"], 0.3)
        self.assertLess(a["tail_silence"], 0.55)
        # only the lead is short
        half = speech_like(self.d / "half.wav", 0.2, 3.0, 0.7)
        h = audio.analyze(self.norm(half, "half.mp3"))
        self.assertGreaterEqual(h["lead_silence"], 0.5)
        self.assertAlmostEqual(h["duration"], audio.analyze(half)["duration"] + 0.32, delta=0.15)

    def test_idempotent(self):
        bare = make(self.d / "bare.wav", "sine=frequency=440", 3, "volume=0.1")
        once = self.norm(bare, "once.mp3")
        twice = audio.normalize(once, self.d / "twice.mp3", cfg=CFG)
        a, b = audio.analyze(once), audio.analyze(twice)
        self.assertAlmostEqual(a["duration"], b["duration"], delta=0.1)
        self.assertAlmostEqual(a["lead_silence"], b["lead_silence"], delta=0.05)
        self.assertAlmostEqual(a["tail_silence"], b["tail_silence"], delta=0.1)
        self.assertAlmostEqual(a["lufs"], b["lufs"], delta=0.5)

    def test_trims(self):
        src = speech_like(self.d / "t.wav", 1.6, 6.0, 1.6)  # 9.2 s; the cuts leave 0.6 s of silence, no padding
        full = audio.analyze(self.norm(src, "full.mp3"))["duration"]
        cut = audio.analyze(self.norm(src, "cut.mp3", trim_start=1.0, trim_end=1.0))["duration"]
        self.assertAlmostEqual(full - cut, 2.0, delta=0.15)

    def test_silent_input_does_not_crash(self):
        src = make(self.d / "s.wav", "anullsrc=r=44100:cl=mono", 2)
        out = self.norm(src, "s.mp3")
        self.assertTrue(out.exists())


if __name__ == "__main__":
    unittest.main()
