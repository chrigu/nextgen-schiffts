import os
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from schiffts import config
from schiffts.config import Config, ConfigError, dumps, load, parse, save, toml_string
from schiffts.geo import Place


class PathTest(unittest.TestCase):
    def test_env_override(self):
        with mock.patch.dict(os.environ, {"SCHIFFTS_CONFIG": "/x/c.toml"}):
            self.assertEqual(config.config_path(), Path("/x/c.toml"))

    def test_xdg(self):
        env = {"XDG_CONFIG_HOME": "/xdg"}
        with mock.patch.dict(os.environ, env), mock.patch.dict(os.environ, {"SCHIFFTS_CONFIG": ""}):
            self.assertEqual(config.config_path(), Path("/xdg/schiffts/config.toml"))

    def test_default(self):
        with mock.patch.dict(os.environ, {"SCHIFFTS_CONFIG": "", "XDG_CONFIG_HOME": ""}):
            self.assertEqual(config.config_path(), Path.home() / ".config/schiffts/config.toml")


class ParseTest(unittest.TestCase):
    def test_full(self):
        cfg = parse({"place": {"name": "Zürich (ZH)", "lat": 47.3769, "lon": 8.5417},
                     "display": {"hours": 6, "past": 1}})
        self.assertEqual(cfg, Config(Place("Zürich (ZH)", 47.3769, 8.5417), 6.0, 1.0))
        self.assertIsInstance(cfg.hours, float)

    def test_defaults(self):
        self.assertEqual(parse({}), Config(None, 2.0, 0.5))

    def test_errors(self):
        bad = [
            {"place": "Bern"},
            {"place": {"lat": 47, "lon": 8}},
            {"place": {"name": "", "lat": 47, "lon": 8}},
            {"place": {"name": "x", "lat": 47}},
            {"place": {"name": "x", "lat": "47", "lon": 8}},
            {"place": {"name": "x", "lat": True, "lon": 8}},
            {"place": {"name": "x", "lat": 95, "lon": 8}},
            {"display": {"hours": 0}},
            {"display": {"hours": 31}},
            {"display": {"hours": float("inf")}},
            {"display": {"past": -1}},
            {"display": {"past": 7}},
        ]
        for data in bad:
            with self.assertRaises(ConfigError, msg=data):
                parse(data)

    def test_unknown_keys_ignored(self):
        self.assertEqual(parse({"other": {"a": 1}, "display": {"colour": "no"}}), Config())


class TomlStringTest(unittest.TestCase):
    def test_roundtrip(self):
        for s in ['plain', 'Zürich (ZH)', 'say "hi"', 'back\\slash', 'C:\\new', 'a\nb\tc\r',
                  '\x00\x1f\x7f', "it's", '"""', '']:
            text = f"v = {toml_string(s)}\n"
            self.assertEqual(tomllib.loads(text)["v"], s, msg=repr(s))


class FileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sub" / "config.toml"

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_file_gives_defaults(self):
        self.assertEqual(load(self.path), Config())

    def test_save_load_roundtrip(self):
        for cfg in (Config(Place('Odd "name" \\ here', 46.0123456789, 7.5), 2.5, 0.0),
                    Config(Place("Bern (BE)", 46.9546, 7.4207), 30.0, 6.0),
                    Config()):
            self.assertEqual(save(cfg, self.path), self.path)
            self.assertEqual(load(self.path), cfg)
        self.assertEqual([p.name for p in self.path.parent.iterdir()], ["config.toml"])

    def test_dumps_format(self):
        cfg = Config(Place("Zürich (ZH)", 47.3769, 8.5417), 2.0, 0.5)
        self.assertEqual(dumps(cfg), '[place]\nname = "Zürich (ZH)"\nlat = 47.3769\nlon = 8.5417\n\n'
                                     '[display]\nhours = 2\npast = 0.5\n')

    def test_errors_name_the_file(self):
        self.path.parent.mkdir()
        self.path.write_text("[place\n")
        with self.assertRaisesRegex(ConfigError, "config.toml"):
            load(self.path)
        self.path.write_text("[display]\nhours = 99\n")
        with self.assertRaisesRegex(ConfigError, r"config.toml: display\.hours"):
            load(self.path)
        self.path.write_bytes(b"\xff\xfe")
        with self.assertRaises(ConfigError):
            load(self.path)


if __name__ == "__main__":
    unittest.main()
