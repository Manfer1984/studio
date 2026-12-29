import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from lunii_maker import images

OPENMOJI = [
    {"emoji": "🦄", "hexcode": "1F984", "annotation": "unicorn", "tags": "face, fantasy", "openmoji_tags": "horse", "skintone": ""},
    {"emoji": "🐴", "hexcode": "1F434", "annotation": "horse face", "tags": "animal, unicorn", "openmoji_tags": "", "skintone": ""},
    {"emoji": "🐱", "hexcode": "1F431", "annotation": "cat face", "tags": "pet", "openmoji_tags": "", "skintone": ""},
]


def circle() -> Image.Image:
    img = Image.new("RGB", (320, 240), (0, 0, 0))
    ImageDraw.Draw(img).ellipse((100, 60, 220, 180), fill=(255, 255, 255))
    return img


class TestCheck(unittest.TestCase):
    def test_circle_ok(self):
        self.assertEqual(images.check(circle()), [])

    def test_noise_detailed(self):
        img = Image.effect_noise((320, 240), 80).convert("RGB")
        self.assertIn("too detailed", images.check(img))

    def test_white_background(self):
        img = Image.new("RGB", (320, 240), (255, 255, 255))
        ImageDraw.Draw(img).ellipse((100, 60, 220, 180), fill=(200, 0, 0))
        w = images.check(img)
        self.assertIn("background not black", w)
        self.assertIn("not on black", w)


class TestStyles(unittest.TestCase):
    def convert(self, img, style):
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "in.png", Path(d) / "out.png"
            img.save(src)
            images.to_lunii(src, dst, style=style)
            return Image.open(dst).convert("RGB")

    def test_pictogram_alpha(self):
        img = Image.new("RGBA", (618, 618), (0, 0, 0, 0))
        ImageDraw.Draw(img).ellipse((100, 100, 500, 500), fill=(255, 0, 0, 255))
        out = self.convert(img, "pictogram")
        self.assertEqual(out.size, (320, 240))
        self.assertEqual(out.getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(out.getpixel((319, 239)), (0, 0, 0))
        self.assertEqual(out.getpixel((160, 120))[0], 255)
        self.assertEqual(out.getpixel((40, 120)), (0, 0, 0))  # 200 px wide: margins of 60

    def test_pictogram_white(self):
        img = Image.new("RGBA", (618, 618), (0, 0, 0, 0))
        ImageDraw.Draw(img).ellipse((100, 100, 500, 500), fill=(0, 0, 0, 255))
        out = self.convert(img, "pictogram-white")
        self.assertEqual(out.size, (320, 240))
        self.assertEqual(out.getpixel((160, 120)), (255, 255, 255))
        self.assertEqual(out.getpixel((0, 0)), (0, 0, 0))

    def test_pictogram_flat_background(self):
        img = Image.new("RGB", (400, 400), (250, 250, 250))
        ImageDraw.Draw(img).ellipse((100, 100, 300, 300), fill=(200, 30, 30))
        out = self.convert(img, "pictogram")
        self.assertEqual(out.size, (320, 240))
        self.assertEqual(out.getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(out.getpixel((70, 20)), (0, 0, 0))
        self.assertGreater(out.getpixel((160, 120))[0], 150)

    def test_photo_unchanged(self):
        out = self.convert(circle(), "photo")
        self.assertEqual(out.size, (320, 240))

    def test_unknown_style(self):
        with self.assertRaises(ValueError):
            images.to_lunii(Path("x.png"), Path("y.png"), style="nope")


class TestOpenMoji(unittest.TestCase):
    def test_exact_annotation_first(self):
        r = images.search_openmoji("unicorn", 5, data=OPENMOJI)
        self.assertEqual([e["hexcode"] for e in r], ["1F984", "1F434"])
        e = r[0]
        self.assertEqual(e["license"], "CC BY-SA 4.0")
        self.assertEqual(e["creator"], "OpenMoji")
        self.assertEqual(e["page"], "https://openmoji.org/library/emoji-1F984/")
        self.assertTrue(e["url"].endswith("/color/618x618/1F984.png"))
        self.assertTrue(e["url_black"].endswith("/black/618x618/1F984.png"))

    def test_word_and_limit_and_miss(self):
        self.assertEqual(images.search_openmoji("face", 1, data=OPENMOJI)[0]["hexcode"], "1F431")
        self.assertEqual(images.search_openmoji("dragon", 5, data=OPENMOJI), [])
        self.assertEqual(images.search_openmoji("pet", 5, data=OPENMOJI)[0]["hexcode"], "1F431")


if __name__ == "__main__":
    unittest.main()
