import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lunii_maker import audio, config

CFG = dict(config.DEFAULTS)


class AdvertTests(unittest.TestCase):
    """Network and ffmpeg are replaced: resolve() 'downloads' files whose length is read from a table."""

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = Path(self._t.name)
        self.durations = {}        # file name -> seconds
        self.queue = []
        self.normalized = []

    def tearDown(self):
        self._t.cleanup()

    def run_fetch(self, lengths, expected, **kw):
        self.queue = list(lengths)
        calls = []

        def fake_resolve(source, dest_dir, index=0, allow_any_license=False):
            n = len(calls)
            calls.append(source)
            f = Path(dest_dir) / f"dl{n}.mp3"
            f.write_bytes(b"x")
            self.durations[f.name] = self.queue[min(n, len(self.queue) - 1)]
            return f

        def fake_probe(path):
            return self.durations[Path(path).name]

        def fake_normalize(src, out, trim_start=0, trim_end=0, loudnorm=True, duration=None, cfg=None):
            self.normalized.append((Path(src).name, trim_start, trim_end))
            return Path(out).with_suffix(".mp3")

        with mock.patch.object(audio, "resolve", fake_resolve), \
             mock.patch.object(audio, "probe_duration", fake_probe), \
             mock.patch.object(audio, "normalize", fake_normalize), \
             mock.patch("sys.stderr"):
            path, info = audio.fetch_checked("http://example.invalid/ep.mp3", self.d / "story.mp3", expected,
                                             cfg=CFG, **kw)
        return info, len(calls)

    def test_clean_download_first_try(self):
        info, n = self.run_fetch([600], 600)
        self.assertEqual(n, 1)
        self.assertIsNone(info["advert_trim"])
        self.assertTrue(info["matched"])
        self.assertEqual(self.normalized, [("dl0.mp3", 0, 0)])

    def test_advert_then_clean(self):
        # 40, 40, 10 vs expected 10: the third download has no advert
        info, n = self.run_fetch([50, 50, 10], 10)
        self.assertEqual(n, 3)
        self.assertIsNone(info["advert_trim"])
        self.assertEqual(self.normalized, [("dl2.mp3", 0, 0)])

    def test_always_advert_is_cut(self):
        info, n = self.run_fetch([40, 40, 40, 40], 10)
        self.assertEqual(n, 4)
        self.assertEqual(info["advert_trim"], 30.0)
        self.assertIn("publicité", info["warning"])
        self.assertEqual(self.normalized[0][1], 30.0)   # cut at the start

    def test_smallest_advert_is_kept(self):
        info, _ = self.run_fetch([70, 45, 60, 80], 10)
        self.assertEqual(info["advert_trim"], 35.0)
        self.assertEqual(self.normalized[0][0], "dl1.mp3")

    def test_trims_count_in_the_diff(self):
        info, n = self.run_fetch([615], 600, trim_start=10, trim_end=5)
        self.assertEqual(n, 1)
        self.assertIsNone(info["advert_trim"])
        self.assertEqual(self.normalized, [("dl0.mp3", 10, 5)])

    def test_advert_cut_adds_to_user_trim(self):
        info, _ = self.run_fetch([650, 650, 650, 650], 600, trim_start=5)
        self.assertEqual(info["advert_trim"], 45.0)
        self.assertEqual(self.normalized[0][1], 50.0)

    def test_truncated_is_retried(self):
        info, n = self.run_fetch([300, 600], 600)
        self.assertEqual(n, 2)
        self.assertTrue(info["matched"])
        self.assertEqual(self.normalized[0][0], "dl1.mp3")

    def test_truncated_forever_is_not_cut(self):
        info, n = self.run_fetch([300], 600)
        self.assertEqual(n, 4)
        self.assertFalse(info["matched"])
        self.assertIsNone(info["advert_trim"])
        self.assertIn("tronqué", info["warning"])

    def test_excess_over_180_is_not_an_advert(self):
        info, _ = self.run_fetch([900], 600)
        self.assertFalse(info["matched"])
        self.assertIsNone(info["advert_trim"])

    def test_local_file_is_downloaded_once(self):
        local = self.d / "local.mp3"
        local.write_bytes(b"x")
        self.durations["local.mp3"] = 100
        calls = []

        def fake_resolve(source, dest_dir, index=0, allow=False):
            calls.append(1)
            return Path(source)
        with mock.patch.object(audio, "resolve", fake_resolve), \
             mock.patch.object(audio, "probe_duration", lambda p: 100.0), \
             mock.patch.object(audio, "normalize", lambda *a, **k: Path(a[1])), \
             mock.patch("sys.stderr"):
            _, info = audio.fetch_checked(str(local), self.d / "o.mp3", 10, cfg=CFG)
        self.assertEqual(len(calls), 1)
        self.assertEqual(info["advert_trim"], 90.0)
