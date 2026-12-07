"""Provisioned-runtime integration tests and discovery error coverage."""

import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ygo_analytics import RuntimePaths


class DiscoveryTests(unittest.TestCase):
    def test_missing_override_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing"
            with self.assertRaises(FileNotFoundError) as error:
                RuntimePaths.discover(directory, library=missing)
            self.assertIn(str(missing.resolve()), str(error.exception))


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class RuntimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.paths = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])

    def test_load_shared_ocgcore(self):
        library = self.paths.load_library()
        self.assertTrue(hasattr(library, "OCG_GetVersion"))

    def test_open_database_and_find_matching_card_script(self):
        with closing(self.paths.open_database()) as database:
            row = database.execute(
                "SELECT texts.name FROM datas JOIN texts USING (id) WHERE datas.id = ?",
                (55144522,),
            ).fetchone()
        self.assertEqual(row, ("Pot of Greed",))
        self.assertTrue((self.paths.scripts / "official" / "c55144522.lua").is_file())

    def test_discover_custom_locations(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = RuntimePaths.discover(
                directory,
                library=self.paths.library,
                database=self.paths.database,
                scripts=self.paths.scripts,
                supplemental_database=self.paths.supplemental_database,
            )
        self.assertEqual(paths, self.paths)
