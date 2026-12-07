"""YDK, CDB, and CardScripts integration."""

import os
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from ygo_analytics import RuntimePaths
from ygo_analytics.cards import CardDatabase
from ygo_analytics.decks import Deck, insert_deck
from ygo_analytics.native import Location, LogType, NativeCore, Player, QueryFlag, QueryInfo
from ygo_analytics.scripts import ScriptResolver

_DECK_PATH = Path(__file__).with_name("fixtures") / "blue-eyes.ydk"


class DeckTests(unittest.TestCase):
    def test_ydk_round_trip_with_bom_and_comments(self):
        original = Deck((23, 31, 23), (47, 39), (12, 12))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.ydk"
            original.write(path)
            text = path.read_text(encoding="utf-8")
            self.assertEqual(text, "#main\n23\n31\n23\n#extra\n47\n39\n!side\n12\n12\n")
            path.write_bytes(("\ufeff# created by fixture\r\n" + text.replace("\n", "\r\n")).encode("utf-8"))
            self.assertEqual(Deck.read(path), original)

    def test_invalid_passcode_reports_line_number(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.ydk"
            path.write_text("#main\n4oops\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, r"test\.ydk:2:"):
                Deck.read(path)


class ScriptTests(unittest.TestCase):
    def test_resolution_priority_bom_and_relative_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            official = root / "official"
            unofficial = root / "unofficial"
            official.mkdir()
            unofficial.mkdir()
            (official / "c123.lua").write_bytes(b"\xef\xbb\xbf-- official")
            (unofficial / "c123.lua").write_bytes(b"-- override")
            resolver = ScriptResolver(root)
            self.assertEqual(resolver.read_script(b"c123.lua"), b"-- official")
            self.assertEqual(resolver.read_script(b"unofficial/c123.lua"), b"-- override")
            self.assertIsNone(resolver.read_script(b"missing.lua"))
            self.assertEqual(
                ScriptResolver(root, overrides=(unofficial,)).read_script(b"c123.lua"),
                b"-- override",
            )
            with self.assertRaises(ValueError):
                resolver.read_script(b"../c123.lua")


class CardDatabaseTests(unittest.TestCase):
    def test_primary_passcode_wins_even_when_names_differ(self):
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.execute("ATTACH DATABASE ':memory:' AS supplemental")
            for schema in ("main", "supplemental"):
                connection.executescript(f"""
                    CREATE TABLE {schema}.datas (
                        id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER,
                        type INTEGER, atk INTEGER, def INTEGER, level INTEGER, race INTEGER,
                        attribute INTEGER, category INTEGER
                    );
                    CREATE TABLE {schema}.texts (id INTEGER PRIMARY KEY, name TEXT, desc TEXT);
                """)
            connection.executescript("""
                INSERT INTO main.datas (id) VALUES (1);
                INSERT INTO main.texts (id, name) VALUES (1, 'Primary');
                INSERT INTO supplemental.datas (id) VALUES (1), (2);
                INSERT INTO supplemental.texts (id, name) VALUES (1, 'Old name'), (2, 'Primary');
            """)
            cards = CardDatabase(connection)
            self.assertEqual(cards.get(1).name, "Primary")
            self.assertEqual(cards.find_by_name("Old name"), ())
            self.assertEqual(tuple(card.id for card in cards.find_by_name("Primary")), (1, 2))

    def test_null_fields_remain_unknown_and_cannot_be_supplied_to_core(self):
        with closing(sqlite3.connect(":memory:")) as connection:
            connection.executescript("""
                CREATE TABLE datas (
                    id INTEGER PRIMARY KEY, ot INTEGER, alias INTEGER, setcode INTEGER,
                    type INTEGER, atk INTEGER, def INTEGER, level INTEGER, race INTEGER,
                    attribute INTEGER, category INTEGER
                );
                CREATE TABLE texts (id INTEGER PRIMARY KEY, name TEXT, desc TEXT);
                INSERT INTO datas (id, type) VALUES (1, 17);
            """)
            cards = CardDatabase(connection)
            card = cards.get(1)
            self.assertIsNone(card.name)
            self.assertIsNone(card.attack)
            self.assertIsNone(card.level)
            self.assertIsNone(card.setcodes)
            with self.assertRaisesRegex(ValueError, "Card 1 is missing native fields"):
                cards.read_card(1)


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class CardResourceIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        connection = self.runtime.open_database()
        self.addCleanup(connection.close)
        self.cards = CardDatabase(connection)

    def test_default_database_resolves_release_card(self):
        card = self.cards.get(90875418)
        self.assertEqual(card.name, "Theorealize Medius")
        self.assertEqual(self.cards.find_by_name("theorealize medius"), (card,))
        self.assertEqual(self.cards.read_card(card.id).attack, card.attack)

    def test_id_name_and_native_field_mapping(self):
        blue_eyes = self.cards.get(89631139)
        self.assertEqual((blue_eyes.name, blue_eyes.attack, blue_eyes.defense, blue_eyes.level),
                         ("Blue-Eyes White Dragon", 3000, 2500, 8))
        self.assertEqual((blue_eyes.type, blue_eyes.attribute, blue_eyes.race, blue_eyes.setcodes),
                         (17, 16, 8192, (221,)))
        odd_eyes = self.cards.find_by_name("odd-eyes pendulum dragon")
        self.assertEqual(tuple(card.id for card in odd_eyes), (16178681, 16178682, 16178683, 16178684))
        self.assertEqual((odd_eyes[0].left_scale, odd_eyes[0].right_scale), (4, 4))
        self.assertEqual(odd_eyes[1].alias, 16178681)
        self.assertEqual(self.cards.read_card(16178681).lscale, 4)

        link = self.cards.get(24094258)
        self.assertEqual((link.link_rating, link.link_marker, link.defense, link.level), (2, 5, None, None))
        link_data = self.cards.read_card(link.id)
        self.assertEqual((link_data.level, link_data.link_marker, link_data.defense), (2, 5, 0))
        xyz = self.cards.get(84013237)
        self.assertEqual((xyz.rank, xyz.level, xyz.setcodes), (4, None, (72, 4223)))
        spell = self.cards.get(55144522)
        self.assertEqual((spell.attack, spell.defense, spell.level, spell.setcodes), (None, None, None, ()))
        self.assertIsNone(self.cards.get(0))
        self.assertEqual(self.cards.find_by_name("no such card"), ())
        with self.assertRaisesRegex(LookupError, "Card 0"):
            self.cards.read_card(0)

    def test_real_cards_and_scripts_load_into_native_duel(self):
        deck = Deck.read(_DECK_PATH)
        self.assertEqual((len(deck.main), len(deck.extra), len(deck.side)), (40, 5, 6))
        resolver = ScriptResolver(self.runtime.scripts)
        core = NativeCore(self.runtime.load_library())
        card_requests = []
        script_requests = []
        errors = []

        def read_card(code):
            card_requests.append(code)
            return self.cards.read_card(code)

        def read_script(name):
            source = resolver.read_script(name)
            if source is not None:
                script_requests.append(name)
            return source

        def log(kind, message):
            if kind == LogType.ERROR:
                errors.append(message)

        with closing(core.create_duel(
            seed=(1, 2, 3, 4),
            team1=Player(8000, 5, 1),
            team2=Player(8000, 5, 1),
            card_reader=read_card,
            script_reader=read_script,
            log_handler=log,
        )) as duel:
            resolver.load_globals(duel)
            insert_deck(duel, deck, team=0)
            self.assertEqual(duel.query_count(0, Location.DECK), 40)
            self.assertEqual(duel.query_count(0, Location.EXTRA), 5)

            # Native sequence indexes from the bottom of each pile.
            for location, codes in ((Location.DECK, deck.main), (Location.EXTRA, deck.extra)):
                for index, code in enumerate(reversed(codes)):
                    card = duel.query(QueryInfo(QueryFlag.CODE, 0, location, index, 0))
                    self.assertEqual(struct.unpack_from("=I", card, 6)[0], code)

        self.assertEqual(set(card_requests), set(deck.main + deck.extra))
        self.assertIn(b"proc_unofficial.lua", script_requests)
        self.assertIn(b"c38517737.lua", script_requests)
        self.assertIn(b"c59822133.lua", script_requests)
        self.assertEqual(errors, [])
