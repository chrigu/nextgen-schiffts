"""The CLI with a fake data source and geocoder (no network)."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_forecast import MIN, T0, timeline
from test_source_web import LAST_MEAS, FakeSite

from schiffts import cli, config
from schiffts.config import Config
from schiffts.geo import GeocodeError, Place
from schiffts.legend import BANDS
from schiffts.source_web import OutOfAreaError, Sample, SourceError, WebSource

BERN = Place("Bern (BE)", 46.9546, 7.4207)


class FakeSource:
    """Stands in for WebSource: returns a fixed timeline and records calls."""

    samples: list[Sample] = []
    error: Exception | None = None
    warnings_out: list[str] = []
    calls: list[dict] = []

    def __init__(self, dump_dir=None):
        self.dump_dir = dump_dir
        self.warnings = list(self.warnings_out)

    def timeline(self, x, y, now=None, past_h=0.5, hours_h=2, types=True):
        FakeSource.calls.append({"x": x, "y": y, "now": now, "past_h": past_h, "hours_h": hours_h})
        if self.error:
            raise self.error
        return list(self.samples)


def fake_geocode(query):
    if query == "Bern":
        return BERN
    if query == "Wien":
        raise OutOfAreaError("Wien is outside the MeteoSwiss radar area")
    raise GeocodeError(f"no place found for {query!r}")


class CliTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cfg_path = self.dir / "config.toml"
        FakeSource.samples = timeline("...", "....1221.....")
        FakeSource.error = None
        FakeSource.warnings_out = []
        FakeSource.calls = []
        for target, value in (("schiffts.cli.WebSource", FakeSource),
                              ("schiffts.cli.geocode", fake_geocode),
                              ("schiffts.cli.clock", lambda: T0 + 3 * MIN)):
            p = mock.patch(target, value)
            p.start()
            self.addCleanup(p.stop)
        env = mock.patch.dict(os.environ, {"SCHIFFTS_CONFIG": str(self.cfg_path), "NO_COLOR": "1"})
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:  # argparse
                code = e.code
        return code, out.getvalue(), err.getvalue()


class RunTest(CliTestCase):
    def test_text_output(self):
        code, out, err = self.run_cli("--place", "Bern")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertEqual(lines[0], "Bern (BE) — 19:43 (radar 19:40)")
        self.assertEqual(lines[1], "Dry. Rain expected from 20:05 until 20:25, peak 1–2 mm/h.")
        self.assertIn("19:40  measured  -", out)
        self.assertTrue(any(l.startswith("19:40") and l.endswith("← now") for l in lines))
        self.assertIn("20:10  forecast  1–2 mm/h   ▮▮", out)
        self.assertNotIn("\x1b[", out)  # NO_COLOR

    def test_rows_show_heaviest_frame(self):
        FakeSource.samples = timeline("1", "..3.....")  # 19:45 dry, 19:50 3, 19:55 dry
        code, out, _ = self.run_cli("--place", "Bern", "--step", "30")
        rows = [l for l in out.splitlines() if "forecast" in l]
        self.assertEqual(rows[0], "19:45  forecast  2–4 mm/h   ▮▮▮")

    def test_now_row_and_step(self):
        _, out, _ = self.run_cli("--place", "Bern", "--step", "5")
        rows = [l for l in out.splitlines()[3:] if l]
        self.assertEqual(len(rows), len(FakeSource.samples))

    def test_types_in_rows(self):
        FakeSource.samples = timeline(".", "22", types={0: "snow"})
        _, out, _ = self.run_cli("--place", "Bern", "--step", "5")
        self.assertIn("19:45  forecast  1–2 mm/h   ▮▮        snow", out)

    def test_day_marker(self):
        FakeSource.samples = timeline(".", "." * 60, step=10)  # until 05:40 next day
        _, out, _ = self.run_cli("--place", "Bern", "--hours", "10")
        self.assertIn("\nFri 11.12.\n00:00  forecast  -", out)

    def test_short(self):
        code, out, err = self.run_cli("--place", "Bern", "--short")
        self.assertEqual(code, 0)
        self.assertEqual(out, "Dry. Rain expected from 20:05 until 20:25, peak 1–2 mm/h.\n")
        self.assertIn("Place: Bern (BE)", err)  # the resolved label is always shown

    def test_json(self):
        FakeSource.samples = timeline("2", "1", types={0: "snow"})
        FakeSource.warnings_out = ["stale"]
        code, out, _ = self.run_cli("--place", "Bern", "--json")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(set(doc), {"place", "generated_at", "now", "summary", "frames",
                                    "dry_below", "warnings"})
        self.assertEqual(doc["place"], {"name": "Bern (BE)", "lat": 46.9546, "lon": 7.4207})
        self.assertEqual(doc["generated_at"], "2026-12-10T19:43:00+01:00")
        self.assertEqual(doc["now"], {"as_of": "2026-12-10T19:40:00+01:00", "measured": True,
                                      "wet": True, "min": 1, "max": 2})
        self.assertEqual(doc["frames"], [
            {"t": "2026-12-10T19:40:00+01:00", "kind": "measurement", "min": 1, "max": 2, "type": None},
            {"t": "2026-12-10T19:45:00+01:00", "kind": "forecast", "min": 0.2, "max": 1, "type": "snow"},
        ])
        self.assertEqual(doc["dry_below"], 0.2)
        self.assertEqual(doc["warnings"], ["stale"])

    def test_json_dry_and_open_band(self):
        FakeSource.samples = [Sample(T0, "measurement", BANDS[-1]), Sample(T0 + 5 * MIN, "forecast", None)]
        doc = json.loads(self.run_cli("--place", "Bern", "--json")[1])
        self.assertEqual((doc["now"]["min"], doc["now"]["max"]), (60, None))
        self.assertEqual((doc["frames"][1]["min"], doc["frames"][1]["max"]), (None, None))

    def test_warnings_on_stderr(self):
        FakeSource.warnings_out = ["could not reach MeteoSwiss (x); using cached data"]
        code, out, err = self.run_cli("--place", "Bern", "--short")
        self.assertEqual(code, 0)
        self.assertIn("warning: could not reach", err)
        self.assertNotIn("warning", out)

    def test_window_passed_to_source(self):
        self.run_cli("--place", "Bern", "--hours", "6", "--past", "0")
        call = FakeSource.calls[-1]
        self.assertEqual((call["hours_h"], call["past_h"], call["now"]), (6, 0, T0 + 3 * MIN))
        self.assertAlmostEqual(call["x"], BERN.lv03_km()[0])

    def test_config_place_and_window(self):
        config.save(Config(BERN, hours=4, past=1), self.cfg_path)
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("Bern (BE) — "))
        self.assertEqual((FakeSource.calls[-1]["hours_h"], FakeSource.calls[-1]["past_h"]), (4, 1))
        self.run_cli("--hours", "1")
        self.assertEqual((FakeSource.calls[-1]["hours_h"], FakeSource.calls[-1]["past_h"]), (1, 1))

    def test_lat_lon(self):
        code, out, _ = self.run_cli("--lat", "47.37", "--lon", "8.54", "--short")
        self.assertEqual(code, 0)
        code, out, _ = self.run_cli("--lat", "47.37", "--lon", "8.54", "--name", "Home")
        self.assertTrue(out.startswith("Home — "))
        code, out, _ = self.run_cli("--lat", "47.37", "--lon", "8.54")
        self.assertTrue(out.startswith("47.3700, 8.5400 — "))


class ExitCodeTest(CliTestCase):
    def assertExit(self, code, *argv, msg=None):
        got, out, err = self.run_cli(*argv)
        self.assertEqual(got, code, (argv, err))
        if msg:
            self.assertIn(msg, err)
        return err

    def test_usage_errors(self):
        self.assertExit(2, "--lat", "47")
        self.assertExit(2, "--place", "Bern", "--lat", "47", "--lon", "8")
        self.assertExit(2, "--name", "x", "--place", "Bern")
        self.assertExit(2, "--hours", "0", msg="--hours must be")
        self.assertExit(2, "--hours", "31")
        self.assertExit(2, "--past", "-1")
        self.assertExit(2, "--short", "--json")
        self.assertExit(2, "--step", "7")
        self.assertExit(2, "--lat", "95", "--lon", "8", msg="invalid coordinates")
        self.assertExit(2, "--bogus")

    def test_no_place(self):
        self.assertExit(2, msg="config set-place")

    def test_bad_config(self):
        self.cfg_path.write_text("[display]\nhours = 99\n")
        self.assertExit(2, "--place", "Bern", msg="config.toml")

    def test_data_errors(self):
        self.assertExit(1, "--place", "Atlantis", msg="no place found")
        self.assertExit(1, "--place", "Wien", msg="outside")
        self.assertExit(1, "--lat", "48.2", "--lon", "16.4", msg="outside")
        FakeSource.error = SourceError("could not reach MeteoSwiss (down)")
        self.assertExit(1, "--place", "Bern", msg="could not reach")
        FakeSource.error = OutOfAreaError("outside the radar area")
        self.assertExit(1, "--place", "Bern")

    def test_configured_place_outside_area(self):
        config.save(Config(Place("Wien", 48.2, 16.4)), self.cfg_path)
        self.assertExit(1, msg="outside")

    def test_version(self):
        code, out, _ = self.run_cli("--version")
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("schiffts "))


class ConfigCommandTest(CliTestCase):
    def test_show_without_file(self):
        code, out, _ = self.run_cli("config", "show")
        self.assertEqual(code, 0)
        self.assertIn("(not created yet)", out)
        self.assertIn("Place: not set", out)
        self.assertIn("Window: 0.5 h past, 2 h forecast", out)

    def test_set_place_by_name_keeps_window(self):
        config.save(Config(None, hours=6, past=1), self.cfg_path)
        code, out, _ = self.run_cli("config", "set-place", "Bern")
        self.assertEqual(code, 0)
        self.assertIn("Place set to Bern (BE)", out)
        self.assertEqual(config.load(self.cfg_path), Config(BERN, 6, 1))
        _, out, _ = self.run_cli("config", "show")
        self.assertIn("Place: Bern (BE) (46.9546, 7.4207)", out)

    def test_set_place_by_coordinates(self):
        code, _, _ = self.run_cli("config", "set-place", "--lat", "47.5", "--lon", "8.7", "--name", "Home")
        self.assertEqual(code, 0)
        self.assertEqual(config.load(self.cfg_path).place, Place("Home", 47.5, 8.7))

    def test_set_place_errors(self):
        self.assertEqual(self.run_cli("config", "set-place")[0], 2)
        self.assertEqual(self.run_cli("config", "set-place", "Bern", "--lat", "1", "--lon", "2")[0], 2)
        self.assertEqual(self.run_cli("config", "set-place", "--lat", "47")[0], 2)
        self.assertEqual(self.run_cli("config", "set-place", "--lat", "95", "--lon", "8")[0], 2)
        self.assertEqual(self.run_cli("config", "set-place", "Atlantis")[0], 1)
        self.assertEqual(self.run_cli("config", "set-place", "--lat", "48.2", "--lon", "16.4")[0], 1)
        self.assertEqual(self.run_cli("config")[0], 2)
        self.assertFalse(self.cfg_path.exists())

    def test_set_place_with_broken_config(self):
        self.cfg_path.write_text("[place\n")
        code, _, err = self.run_cli("config", "set-place", "Bern")
        self.assertEqual(code, 2)
        self.assertIn("config.toml", err)


class RowsTest(unittest.TestCase):
    def test_auto_step(self):
        self.assertEqual([cli.auto_step(h) for h in (2.5, 6, 6.5, 12, 30.5)], [10, 10, 30, 30, 60])

    def test_now_row_is_separate(self):
        samples = timeline("111", "11")  # 19:30, 19:35, 19:40 measured; 19:45, 19:50 forecast
        rows = cli.make_rows(samples, 10, T0)
        self.assertEqual([(cli.hhmm(r.t), r.kind[0], r.now) for r in rows],
                         [("19:30", "m", False), ("19:40", "m", True), ("19:45", "f", False),
                          ("19:50", "f", False)])


class DumpFramesTest(unittest.TestCase):
    def test_dump_frames_writes_fixture_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            dump = Path(tmp) / "dump"
            site = FakeSite()
            src = WebSource(False, fetch=site, clock=lambda: LAST_MEAS + 60, dump_dir=dump)
            src.timeline(783.5, 186.9, past_h=0, hours_h=0.5)  # Davos: wet, with type frames
            names = sorted(p.name for p in dump.iterdir())
            self.assertIn("animation_20261209_2031.json", names)
            self.assertTrue(any(n.startswith("radar_rzc.") for n in names))
            self.assertTrue(any(n.startswith("rate_") for n in names))
            self.assertTrue(any(n.startswith("type_snow_") for n in names))
            self.assertTrue(any(n.startswith("type_freezingrain_") for n in names))
            data = json.loads((dump / next(n for n in names if n.startswith("rate_"))).read_text())
            self.assertIn("areas", data)

    def test_cli_passes_dump_dir(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch("schiffts.cli.WebSource") as ws, \
                mock.patch("schiffts.cli.geocode", fake_geocode), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            ws.return_value.timeline.return_value = timeline(".", "..")
            ws.return_value.warnings = []
            self.assertEqual(cli.main(["--place", "Bern", "--short", "--dump-frames", tmp]), 0)
            self.assertEqual(ws.call_args.kwargs["dump_dir"], Path(tmp))

    def test_fixture_name(self):
        from schiffts.source_web import fixture_name
        self.assertEqual(fixture_name("/product/output/radar/rzc/radar_rzc.20261209_1330.json"),
                         "radar_rzc.20261209_1330.json")
        self.assertEqual(fixture_name("/product/output/inca/precipitation/type/freezing-rain/"
                                      "version__20261209_1927/freezingrain_20261209_1935.json"),
                         "type_freezingrain_20261209_1935.json")


if __name__ == "__main__":
    unittest.main()
