"""Extractor edition regression tests; all fixture bytes are synthetic."""
import hashlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "install"))
import game_files as gf
import xiso


def digest(data):
    return hashlib.sha256(data).hexdigest()


class FakeUpdate:
    def __init__(self, path):
        self.f = io.BytesIO()
        self.title_id = gf.TITLE_ID
        self.content_type = gf.CONTENT_TITLE_UPDATE
        self.data = Path(path).read_bytes()[4:]

    def entries(self):
        return [{"name": "default_mp.xexp", "dir": False}]

    def read(self, entry):
        return self.data


class EditionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.profiles = {
            edition: dict(label=edition, **{field: digest(self.blob(edition, field))
                                          for field in ("disc_mp", "disc_cp", "tu_mp", "tu_cp")})
            for edition in ("english", "mexicanspanish")
        }
        region_patch = patch.object(gf, "EDITIONS", self.profiles)
        region_patch.start()
        self.addCleanup(region_patch.stop)

    @staticmethod
    def blob(edition, field):
        return (edition + "/" + field).encode()

    def folder(self, edition):
        folder = self.root / edition
        folder.mkdir()
        (folder / "default_mp.xex").write_bytes(self.blob(edition, "disc_mp"))
        (folder / "default.xex").write_bytes(self.blob(edition, "disc_cp"))
        return folder

    def update(self, edition):
        path = self.root / (edition + ".tu")
        path.write_bytes(b"LIVE" + self.blob(edition, "tu_mp"))
        return str(path)

    def scan(self):
        with patch.object(gf, "Stfs", FakeUpdate):
            return gf.scan(str(self.root))

    def test_english_pair(self):
        self.folder("english")
        tu = self.update("english")
        found = self.scan()
        game, problem = gf.choose_game(found)
        self.assertIsNone(problem)
        self.assertEqual(game.edition, "english")
        self.assertEqual(found.tu18, tu)

    def test_latam_pair_when_english_update_also_present(self):
        self.folder("mexicanspanish")
        self.update("english")
        tu = self.update("mexicanspanish")
        found = self.scan()
        game, problem = gf.choose_game(found)
        self.assertIsNone(problem)
        self.assertEqual(game.edition, "mexicanspanish")
        self.assertEqual(found.tu18, tu)

    def test_mismatch_rejected(self):
        self.folder("mexicanspanish")
        self.update("english")
        found = self.scan()
        game, problem = gf.choose_game(found)
        self.assertIsNone(game)
        self.assertIn("matching Title Update", problem)
        self.assertIsNone(found.tu18)

    def test_chooses_compatible_game_not_first_folder(self):
        self.folder("english")
        self.folder("mexicanspanish")
        self.update("mexicanspanish")
        game, problem = gf.choose_game(self.scan())
        self.assertIsNone(problem)
        self.assertEqual(game.edition, "mexicanspanish")

    def test_unknown_disc_rejected(self):
        game = self.folder("english")
        (game / "default_mp.xex").write_bytes(b"unknown hash")
        self.update("english")
        self.assertIsNone(gf.choose_game(self.scan())[0])

    def test_unknown_update_rejected(self):
        self.folder("english")
        path = Path(self.update("english"))
        path.write_bytes(b"LIVEnot title update 18")
        found = self.scan()
        self.assertIn(str(path), found.other_updates)
        self.assertIsNone(gf.choose_game(found)[0])

    def test_iso_identification_without_extraction(self):
        edition = "mexicanspanish"
        data = self.blob(edition, "disc_mp")
        image = bytearray(35 * xiso.SECTOR)
        descriptor = 32 * xiso.SECTOR
        image[descriptor:descriptor + 20] = xiso.MAGIC
        image[descriptor + xiso.SECTOR - 20:descriptor + xiso.SECTOR] = xiso.MAGIC
        name = b"default_mp.xex"
        entry = struct.pack("<HHIIBB", 0, 0, 34, len(data), 0, len(name)) + name
        struct.pack_into("<II", image, descriptor + 20, 33, len(entry))
        image[33 * xiso.SECTOR:33 * xiso.SECTOR + len(entry)] = entry
        image[34 * xiso.SECTOR:34 * xiso.SECTOR + len(data)] = data
        path = self.root / "test.iso"
        path.write_bytes(image)
        self.update(edition)
        found = self.scan()
        game, problem = gf.choose_game(found)
        self.assertIsNone(problem)
        self.assertEqual((game.kind, game.edition), ("iso", edition))

    def test_dlc_language_and_mode_filters(self):
        zm, mp, empty = frozenset({"zm"}), frozenset({"mp"}), frozenset()
        for name, english, latino in [
            ("en_zm_nuked_loc.ff", zm, zm),
            ("ms_zm_nuked_loc.ff", empty, zm),
            ("MS_MP_example_loc.FF", empty, mp),
            ("sp_zm_nuked_loc.ff", empty, empty),
            ("zmb_example.mexicanspanish.sabs", empty, zm),
            ("ZMB_example.MEXICANSPANISH.SABL", empty, zm),
            ("zmb_example.english.sabs", zm, zm),
            ("zmb_example.spanish.sabs", empty, empty),
            ("mpl_example.all.sabl", mp, mp),
            ("mod.id", gf.ALL, gf.ALL),
        ]:
            with self.subTest(name=name):
                self.assertEqual(gf.dlc_file_modes(name), english)
                self.assertEqual(gf.dlc_file_modes(name, "mexicanspanish"), latino)

    def test_estimate_uses_selected_edition_without_rehashing(self):
        game_dir = self.folder("mexicanspanish")
        self.update("mexicanspanish")
        found = self.scan()
        game, _ = gf.choose_game(found)
        entries = [
            {"name": "ms_zm_example_loc.ff", "size": 11},
            {"name": "zmb_example.mexicanspanish.sabs", "size": 21},
            {"name": "zmb_example.english.sabs", "size": 31},
            {"name": "sp_zm_example_loc.ff", "size": 41},
            {"name": "mpl_example.all.sabl", "size": 51},
        ]
        package = type("FixturePackage", (), {"files": entries})()
        found.dlc = [package]
        size = (game_dir / "default_mp.xex").stat().st_size
        with patch.object(gf, "sha256", side_effect=AssertionError("unexpected rehash")):
            self.assertEqual(gf.estimate(game, {"zm"}, found), size + 11 + 21 + 31 + 100_000_000)

    def test_campaign_only_does_not_copy_multiplayer_executable(self):
        edition = "mexicanspanish"
        self.folder(edition)
        self.update(edition)
        found = self.scan()
        game, _ = gf.choose_game(found)
        data, work = self.root / "data", self.root / "work"

        def extract(_path, out):
            target = Path(out)
            target.mkdir(parents=True, exist_ok=True)
            for filename, field in (("default_mp.xexp", "tu_mp"), ("default.xexp", "tu_cp")):
                (target / filename).write_bytes(self.blob(edition, field))

        with patch.object(gf, "extract_package", side_effect=extract):
            gf.prepare(found, game, {"cp"}, [], str(data), str(work), None)
        self.assertTrue((data / "game" / "default.xex").exists())
        self.assertFalse((data / "game" / "default_mp.xex").exists())
        self.assertFalse((data / "update" / "default_mp.xexp").exists())

    def test_legacy_layout_wrong_edition_rejected(self):
        source = self.root / "out"
        game = source / "game"
        game.mkdir(parents=True)
        (game / "default_mp.xex").write_bytes(self.blob("english", "disc_mp"))
        with self.assertRaisesRegex(RuntimeError, "different"):
            gf.mark_edition(str(source), "mexicanspanish")
        self.assertFalse((source / ".bo2-edition").exists())

    def test_marker_prevents_reusing_other_region(self):
        root = str(self.root / "out")
        gf.mark_edition(root, "mexicanspanish")
        gf.mark_edition(root, "mexicanspanish")
        with self.assertRaisesRegex(RuntimeError, "separate"):
            gf.mark_edition(root, "english")

    def test_prepare_all_modes_and_validate_campaign_patch(self):
        edition = "mexicanspanish"
        self.folder(edition)
        self.update(edition)
        found = self.scan()
        game, _ = gf.choose_game(found)
        data, work = str(self.root / "data"), str(self.root / "work")

        def fake_extract(_path, out):
            target = Path(out)
            target.mkdir(parents=True, exist_ok=True)
            (target / "default_mp.xexp").write_bytes(self.blob(edition, "tu_mp"))
            (target / "default.xexp").write_bytes(b"wrong campaign patch")
            return []

        with patch.object(gf, "extract_package", side_effect=fake_extract):
            with self.assertRaisesRegex(RuntimeError, "default.xexp"):
                gf.prepare(found, game, gf.ALL, [], data, work, None)
        self.assertFalse(Path(data, "game").exists())

        def good_extract(_path, out):
            fake_extract(_path, out)
            Path(out, "default.xexp").write_bytes(self.blob(edition, "tu_cp"))
            return []

        with patch.object(gf, "extract_package", side_effect=good_extract):
            gf.prepare(found, game, gf.ALL, [], data, work, None)
        self.assertEqual(Path(data, "game", "default_mp.xex").read_bytes(), self.blob(edition, "disc_mp"))
        self.assertEqual(Path(data, "update", "default.xexp").read_bytes(), self.blob(edition, "tu_cp"))


if __name__ == "__main__":
    unittest.main()
