import unittest

from lunii_maker import config
from lunii_maker.util import render_zip_name


class RenderZipName(unittest.TestCase):
    cfg = dict(config.DEFAULTS)

    def test_default_template(self):
        meta = {"title": "Toudou", "author": "Radio France", "age_min": 4, "version": 2}
        self.assertEqual(render_zip_name(meta, self.cfg), "Toudou - Radio France - 4+ - v2")

    def test_defaults_age_and_version(self):
        self.assertEqual(render_zip_name({"title": "T", "author": "A"}, self.cfg), "T - A - 3+ - v1")

    def test_all_placeholders(self):
        meta = {"title": "T", "author": "A", "age_min": 3, "age_max": 6, "version": 1, "language": "fr",
                "zip_name": "{title}|{author}|{age}|{age_min}|{age_max}|{version}|{language}"}
        self.assertEqual(render_zip_name(meta, self.cfg), "T_A_3_3_6_1_fr")

    def test_unknown_placeholder_raises(self):
        with self.assertRaises(ValueError):
            render_zip_name({"title": "T", "zip_name": "{title} {nope}"}, self.cfg)

    def test_config_override_and_per_pack_override(self):
        cfg = {**self.cfg, "zip_name_template": "{title} v{version}"}
        self.assertEqual(render_zip_name({"title": "T", "version": 3}, cfg), "T v3")
        self.assertEqual(render_zip_name({"title": "T", "zip_name": "X {title}"}, cfg), "X T")

    def test_forbidden_characters_and_missing_author(self):
        name = render_zip_name({"title": 'Qui a peur de "Gaston" ?', "author": ""}, self.cfg)
        self.assertEqual(name, "Qui a peur de _Gaston_ _ - 3+ - v1")
        for ch in '<>:"/\\|?*':
            self.assertNotIn(ch, name)

    def test_defaults_are_set(self):
        self.assertEqual(self.cfg["age_min"], 3)
        self.assertEqual(self.cfg["loudness_target"], -16)
        self.assertEqual(self.cfg["true_peak"], -1.0)
        self.assertEqual(self.cfg["lead_silence"], 0.5)
        self.assertEqual(self.cfg["tail_silence"], 0.3)


if __name__ == "__main__":
    unittest.main()
