import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from lunii_maker import audio, pack
from lunii_maker.util import safe_filename

from . import fixtures
from .fixtures import CFG, FF


@unittest.skipUnless(FF, "ffmpeg not installed")
class UpgradeTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.lib = self.root / "library"
        self.lib.mkdir()
        self.pack_dir = fixtures.make_pack(self.root / "packs", title="Peppa")
        # make it look like a schema-1 pack: only the old keys
        meta = pack.load(self.pack_dir)
        self.uuid = meta["uuid"]
        old = {k: meta[k] for k in ("title", "description", "cover_text", "menu_text", "uuid", "cover_image_source", "stories")}
        (self.pack_dir / "pack.json").write_text(json.dumps(old), encoding="utf-8")
        self.old_zip = self.lib / "Peppa.zip"
        self.old_zip.write_bytes(b"PK")

    def tearDown(self):
        self._t.cleanup()

    def test_dry_run_changes_nothing(self):
        before = (self.pack_dir / "pack.json").read_text(encoding="utf-8")
        rep = pack.upgrade(self.pack_dir, CFG, author="X", dry_run=True, library=self.lib)
        self.assertTrue(rep["dry_run"])
        self.assertEqual((self.pack_dir / "pack.json").read_text(encoding="utf-8"), before)

    def test_upgrade_then_build_bumps_version(self):
        rep = pack.upgrade(self.pack_dir, CFG, author="France Inter", age_min=4, library=self.lib)
        raw = json.loads((self.pack_dir / "pack.json").read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 2)
        self.assertEqual(raw["uuid"], self.uuid)
        self.assertEqual((raw["author"], raw["age_min"], raw["version"], raw["content_hash"]), ("France Inter", 4, 1, "legacy"))
        self.assertEqual(raw["last_zip"], str(self.old_zip))
        self.assertIn("schema -> 2", rep["changes"])
        out = pack.build(self.pack_dir, self.lib, cfg=CFG)
        self.assertEqual(out.name, "Peppa - France Inter - 4+ - v2.zip")
        self.assertFalse(self.old_zip.exists())
        self.assertEqual(pack.load(self.pack_dir)["uuid"], self.uuid)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(json.loads(z.read("story.json"))["version"], 2)

    def test_fix_audio_only_failing_files_originals_once(self):
        story = self.pack_dir / pack.load(self.pack_dir)["stories"][0]["dir"] / "story.mp3"
        good_title = self.pack_dir / pack.load(self.pack_dir)["stories"][0]["dir"] / "title.mp3"
        good_before = good_title.read_bytes()
        story.unlink()
        fixtures.bad_clip(story)
        bad_bytes = story.read_bytes()
        self.assertTrue(audio.analyze(story)["lufs"] < -19)
        rep = pack.upgrade(self.pack_dir, CFG, fix_audio=True, library=self.lib)
        self.assertEqual(rep["audio_fixed"], [str(story.relative_to(self.pack_dir))])
        orig = self.pack_dir / "_orig" / story.parent.name / "story.mp3"
        self.assertEqual(orig.read_bytes(), bad_bytes)
        self.assertEqual(good_title.read_bytes(), good_before)
        info = audio.analyze(story)
        self.assertLess(abs(info["lufs"] - CFG["loudness_target"]), 1.5)
        self.assertGreaterEqual(info["lead_silence"], 0.45)
        # second run: nothing left to fix, original untouched
        rep2 = pack.upgrade(self.pack_dir, CFG, fix_audio=True, library=self.lib)
        self.assertEqual(rep2["audio_fixed"], [])
        self.assertEqual(orig.read_bytes(), bad_bytes)

    def test_fix_audio_dry_run(self):
        story = self.pack_dir / pack.load(self.pack_dir)["stories"][0]["dir"] / "story.mp3"
        story.unlink()
        fixtures.bad_clip(story)
        before = story.read_bytes()
        rep = pack.upgrade(self.pack_dir, CFG, fix_audio=True, dry_run=True, library=self.lib)
        self.assertEqual(len(rep["audio_to_fix"]), 1)
        self.assertEqual(story.read_bytes(), before)
        self.assertFalse((self.pack_dir / "_orig").exists())


if __name__ == "__main__":
    unittest.main()
