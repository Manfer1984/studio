import json
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

from lunii_maker import pack, quality
from lunii_maker.util import render_zip_name

from . import fixtures
from .fixtures import CFG, FF


def story_json(zip_path: Path) -> dict:
    with zipfile.ZipFile(zip_path) as z:
        return json.loads(z.read("story.json"))


@unittest.skipUnless(FF, "ffmpeg not installed")
class PackBuildTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.root = Path(self._t.name)
        self.lib = self.root / "library"
        self.pack_dir = fixtures.make_pack(self.root / "packs")

    def tearDown(self):
        self._t.cleanup()

    def build(self):
        return pack.build(self.pack_dir, self.lib, cfg=CFG)

    def test_load_fills_defaults(self):
        (self.pack_dir / "pack.json").write_text(json.dumps({"title": "Old", "stories": [], "uuid": str(uuid.uuid4())}), encoding="utf-8")
        meta = pack.load(self.pack_dir)
        self.assertEqual((meta["version"], meta["night_mode"], meta["language"]), (1, True, "fr"))
        for k in ("author", "age_min", "age_max", "zip_name"):
            self.assertIn(k, meta)

    def test_zip_name_and_library(self):
        out = self.build()
        self.assertEqual(out.name, "Toudou - Radio France - 3+ - v1.zip")
        self.assertEqual(out.parent, self.lib)
        self.assertEqual(out.stem, render_zip_name(pack.load(self.pack_dir), CFG))

    def test_graph_one_shared_stories_node(self):
        story = story_json(self.build())
        self.assertTrue(story["nightModeAvailable"])
        actions = {a["id"]: a for a in story["actionNodes"]}
        stages = {s["uuid"]: s for s in story["stageNodes"]}
        self.assertEqual(len(actions), 3)           # start, menu, stories
        stories_node = [a for a in actions.values() if a["name"] == "Histoires"]
        self.assertEqual(len(stories_node), 1)
        opts = stories_node[0]["options"]
        self.assertEqual(len(opts), 2)
        titles = [s for s in stages.values() if s["okTransition"] and s["okTransition"]["actionNode"] == stories_node[0]["id"]]
        self.assertEqual(sorted(t["okTransition"]["optionIndex"] for t in titles), [0, 1])
        for i, o in enumerate(opts):
            st = stages[o]
            self.assertIsNone(st["image"])
            self.assertEqual(actions[st["okTransition"]["actionNode"]]["name"], "Choisir une histoire")
            self.assertEqual(st["okTransition"]["optionIndex"], i)
            self.assertEqual(st["homeTransition"]["optionIndex"], i)
        self.assertEqual(pack.verify(self.build()), [])

    def test_night_mode_off(self):
        meta = pack.load(self.pack_dir)
        meta["night_mode"] = False
        pack.save(self.pack_dir, meta)
        self.assertFalse(story_json(self.build())["nightModeAvailable"])

    def test_version_stable_then_increment_and_old_zip_deleted(self):
        first = self.build()
        self.assertEqual(story_json(first)["version"], 1)
        again = self.build()
        self.assertEqual(again, first)
        self.assertEqual(story_json(again)["version"], 1)
        self.assertTrue(first.exists())
        meta = pack.load(self.pack_dir)
        meta["description"] = "Une autre description."
        pack.save(self.pack_dir, meta)
        second = self.build()
        self.assertEqual(second.name, "Toudou - Radio France - 3+ - v2.zip")
        self.assertEqual(story_json(second)["version"], 2)
        self.assertFalse(first.exists())
        self.assertEqual([p.name for p in self.lib.iterdir()], [second.name])
        self.assertEqual(pack.load(self.pack_dir)["last_zip"], str(second))

    def test_last_zip_outside_library_is_kept(self):
        outside = self.root / "elsewhere.zip"
        outside.write_bytes(b"x")
        meta = pack.load(self.pack_dir)
        meta["last_zip"] = str(outside)
        pack.save(self.pack_dir, meta)
        self.build()
        self.assertTrue(outside.exists())

    def test_uuid_and_inner_ids_deterministic(self):
        uid = pack.load(self.pack_dir)["uuid"]
        a = story_json(self.build())
        meta = pack.load(self.pack_dir)
        meta["description"] = "Changée."
        pack.save(self.pack_dir, meta)
        b = story_json(self.build())
        self.assertEqual(pack.load(self.pack_dir)["uuid"], uid)
        ids = lambda s: sorted([x["uuid"] for x in s["stageNodes"]] + [x["id"] for x in s["actionNodes"]])
        self.assertEqual(ids(a), ids(b))
        self.assertIn(uid, ids(a))

    def test_description_and_durations(self):
        out = self.build()
        desc = story_json(out)["description"]
        self.assertTrue(desc.startswith("Les aventures de Toudou.\n\nHistoires : 1. Histoire 1 ("))
        self.assertIn("2. Histoire 2", desc)
        self.assertIn("Âge : 3+", desc)
        self.assertIn("Source : Radio France", desc)
        self.assertIn("Mode nuit : oui", desc)
        meta = pack.load(self.pack_dir)
        self.assertGreater(meta["total_duration"], 2)
        self.assertGreater(meta["stories"][0]["duration"], 1)

    def test_airtable_file(self):
        out = self.build()
        at = self.pack_dir / f"{out.stem}.airtable.txt"
        self.assertTrue(at.exists())
        self.assertFalse(list(self.lib.glob("*.txt")))
        text = at.read_text(encoding="utf-8")
        for field in ("Titre : Toudou", "Auteur / Source : Radio France", "Âge : 3+", "Langue : fr", "Version : 1",
                      "Nombre d'histoires : 2", "Durée totale :", "Mode nuit : Oui", f"Nom du fichier : {out.name}",
                      "Description :", "Histoires :", "1. Histoire 1 |", "Crédits :"):
            self.assertIn(field, text)

    def test_thumbnail_is_not_distorted(self):
        from PIL import Image
        import io
        fixtures.circle(self.pack_dir / "cover.png", size=(640, 240))   # wide cover: must be cropped, not squeezed
        out = self.build()
        with zipfile.ZipFile(out) as z:
            im = Image.open(io.BytesIO(z.read("thumbnail.png"))).convert("L")
        self.assertEqual(im.size, (320, 240))
        bbox = im.point(lambda v: 255 if v > 128 else 0).getbbox()
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
        # source ellipse 256x120 (ratio 2.13) on a 640x240 cover: cropping keeps it, squeezing would give ~1.07
        self.assertAlmostEqual(w / h, 256 / 120, delta=0.15)

    def test_eleven_stories_night_mode_warning(self):
        d = fixtures.make_pack(self.root / "big", title="Grand", n=11)
        q = quality.check(d, CFG)
        self.assertIn("C4_TOO_MANY", [w["code"] for w in q["warnings"]])
        out = pack.build(d, self.lib, cfg=CFG)
        stories_node = [a for a in story_json(out)["actionNodes"] if a["name"] == "Histoires"]
        self.assertEqual(len(stories_node), 1)
        self.assertEqual(len(stories_node[0]["options"]), 11)
        q2 = quality.check(out, CFG, pack_dir=d)
        self.assertIn("C4_TOO_MANY", [w["code"] for w in q2["warnings"]])
        self.assertEqual(q2["errors"], [])


if __name__ == "__main__":
    unittest.main()
