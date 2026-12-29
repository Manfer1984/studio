import io
import json
import shutil
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from lunii_maker import __main__ as cli
from lunii_maker import audio, config, pack, quality
from .test_audio import speech_like

from . import fixtures
from .fixtures import CFG, FF


def run_cli(*argv) -> tuple[int, str]:
    buf = io.StringIO()
    code = 0
    with redirect_stdout(buf), mock.patch.object(config, "CONFIG_FILE", Path("nonexistent-config.json")):
        try:
            cli.main(list(argv))
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return code, buf.getvalue()


def codes(items):
    return [i["code"] for i in items]


@unittest.skipUnless(FF, "ffmpeg not installed")
class QualityTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.lib = self.root / "library"
        self.pack_dir = fixtures.make_pack(self.root / "packs")

    def tearDown(self):
        self._t.cleanup()

    def test_clean_pack(self):
        q = quality.check(self.pack_dir, CFG)
        self.assertEqual((q["ok"], q["errors"], q["warnings"]), (True, [], []))
        for k in ("criterion", "code", "msg", "fix"):
            self.assertIn(k, quality._item("C1", "X", "m", "f"))

    def test_metadata_errors(self):
        meta = pack.load(self.pack_dir)
        meta.update(author=None, description=meta["title"])
        pack.save(self.pack_dir, meta)
        q = quality.check(self.pack_dir, CFG)
        self.assertEqual(sorted(codes(q["errors"])), ["C1_DESCRIPTION_IS_TITLE", "C1_NO_AUTHOR"])
        meta["description"] = ""
        pack.save(self.pack_dir, meta)
        self.assertIn("C1_NO_DESCRIPTION", codes(quality.check(self.pack_dir, CFG)["errors"]))

    def test_age_default_is_not_an_error(self):
        meta = pack.load(self.pack_dir)
        meta["age_min"] = None
        pack.save(self.pack_dir, meta)
        self.assertTrue(quality.check(self.pack_dir, CFG)["ok"])

    def test_audio_errors(self):
        story = self.pack_dir / "01-histoire-1" / "story.mp3"
        story.unlink()
        fixtures.bad_clip(story)
        q = quality.check(self.pack_dir, CFG)
        self.assertIn("C2_LOUDNESS", codes(q["errors"]))
        self.assertIn("C2_LEAD_SILENCE", codes(q["errors"]))

    def test_advert_duration_error(self):
        meta = pack.load(self.pack_dir)
        meta["stories"][0]["expected_duration"] = 100.0
        meta["stories"][1]["expected_duration"] = 100.0
        pack.save(self.pack_dir, meta)
        self.assertNotIn("C2_ADVERT", codes(quality.check(self.pack_dir, CFG)["errors"]))  # shorter than expected: fine
        long = self.pack_dir / "01-histoire-1" / "story.mp3"
        raw = self.root / "long.wav"
        speech_like(raw, lead=0.0, body=12.0, tail=0.0, volume=0.2)
        audio.normalize(raw, long, cfg=CFG)
        meta["stories"][0]["expected_duration"] = 3.0   # 12.8 s measured: a 10 s advert
        pack.save(self.pack_dir, meta)
        self.assertIn("C2_ADVERT", codes(quality.check(self.pack_dir, CFG)["errors"]))

    def test_image_warnings(self):
        from PIL import Image
        Image.new("RGB", (320, 240), (255, 255, 255)).save(self.pack_dir / "01-histoire-1" / "image.png")
        q = quality.check(self.pack_dir, CFG)
        self.assertIn("C3_BACKGROUND_NOT_BLACK", codes(q["warnings"]))
        self.assertTrue(q["ok"])

    def test_cache_file(self):
        quality.check(self.pack_dir, CFG)
        cache = json.loads((self.pack_dir / ".quality-cache.json").read_text(encoding="utf-8"))
        self.assertTrue(cache)

    def test_zip_checks_and_c4(self):
        out = pack.build(self.pack_dir, self.lib, cfg=CFG)
        q = quality.check(out, CFG, pack_dir=self.pack_dir)
        self.assertEqual(q["errors"], [])
        # break the zip: night mode flag off, story 1 ok leads to itself, wrong image size
        broken = self.root / "broken.zip"
        with zipfile.ZipFile(out) as zin, zipfile.ZipFile(broken, "w") as zout:
            for n in zin.namelist():
                data = zin.read(n)
                if n == "story.json":
                    s = json.loads(data)
                    s["nightModeAvailable"] = False
                    data = json.dumps(s).encode()
                zout.writestr(n, data)
        q = quality.check(broken, CFG, pack_dir=self.pack_dir)
        self.assertIn("C4_NIGHT_FLAG", codes(q["errors"]))
        self.assertIn("C1_ZIP_NAME", codes(q["errors"]))   # file name != template
        # unshared story nodes (old graph: one action per story)
        old = self.root / "old.zip"
        with zipfile.ZipFile(out) as zin, zipfile.ZipFile(old, "w") as zout:
            for n in zin.namelist():
                data = zin.read(n)
                if n == "story.json":
                    s = json.loads(data)
                    stories = next(a for a in s["actionNodes"] if a["name"] == "Histoires")
                    stories["options"] = stories["options"][:1]
                    data = json.dumps(s).encode()
                zout.writestr(n, data)
        self.assertIn("C4_NOT_SHARED", codes(quality.check(old, CFG)["errors"]))

    def test_cli_build_blocked_then_forced(self):
        meta = pack.load(self.pack_dir)
        meta["author"] = None
        pack.save(self.pack_dir, meta)
        code, out = run_cli("build", str(self.pack_dir), "--library", str(self.lib))
        self.assertEqual(code, 1)
        self.assertIn("C1_NO_AUTHOR", out)
        self.assertFalse(self.lib.exists() and list(self.lib.glob("*.zip")))
        code, out = run_cli("build", str(self.pack_dir), "--library", str(self.lib), "--force")
        self.assertEqual(code, 0)
        self.assertEqual(len(list(self.lib.glob("*.zip"))), 1)

    def test_cli_build_verify_quality_meta(self):
        code, out = run_cli("meta", str(self.pack_dir), "--author", "Moi", "--age-min", "5", "--night-mode", "off")
        self.assertEqual(code, 0)
        self.assertIn("Toudou - Moi - 5+ - v1", out)
        code, out = run_cli("meta", str(self.pack_dir), "--zip-name", "{nope}")
        self.assertEqual(code, 1)
        code, out = run_cli("build", str(self.pack_dir), "--library", str(self.lib))
        self.assertEqual(code, 0, out)
        z = next(self.lib.glob("*.zip"))
        self.assertEqual(z.name, "Toudou - Moi - 5+ - v1.zip")
        code, out = run_cli("verify", str(z))
        self.assertEqual(code, 0, out)
        code, out = run_cli("quality", str(z), "--json")
        self.assertTrue(json.loads(out)["ok"])
        self.assertTrue((self.pack_dir / "Toudou - Moi - 5+ - v1.airtable.txt").exists())


if __name__ == "__main__":
    unittest.main()
