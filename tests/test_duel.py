"""Exercise the lifecycle against the provisioned native engine."""

import os
import sqlite3
import unittest
from pathlib import Path
from struct import pack, unpack_from
from unittest.mock import patch

from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import Duel, DuelConfig, DuelState, PlayerConfig
from ygo_analytics.native import CallbackError, DuelStatus, Location, NativeDuel, NativeError

_DECK = Path(__file__).with_name("fixtures") / "blue-eyes.ydk"


def _message_types(buffer: bytes) -> list[int]:
    """Identify fixture messages by their pinned header IDs."""
    offset = 0
    types = []
    while offset < len(buffer):
        size, = unpack_from("=I", buffer, offset)
        types.append(buffer[offset + 4])
        offset += 4 + size
    return types


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class DuelIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        self.deck = Deck.read(_DECK)
        self.config = DuelConfig(seed=(1, 2, 3, 4), team2=PlayerConfig(starting_lp=7500))

    def test_real_duel_accepts_a_known_response_and_closes(self):
        with Duel(self.runtime, self.config) as duel:
            with self.assertRaisesRegex(NativeError, "expected running"):
                duel.process()
            duel.add_deck(self.deck, team=0)
            duel.add_deck(self.deck, team=1)
            self.assertEqual(duel.query_count(0, Location.DECK), 40)
            self.assertEqual(duel.query_count(1, Location.EXTRA), 5)
            self.assertEqual(unpack_from("=II", duel.query_field()), (self.config.flags, 8000))
            duel.start()
            with self.assertRaisesRegex(NativeError, "expected ready"):
                duel.start()

            for _ in range(20):
                step = duel.process()
                if step.status == DuelStatus.AWAITING:
                    break
            self.assertEqual(step.status, DuelStatus.AWAITING)
            self.assertEqual(duel.state, DuelState.AWAITING_RESPONSE)
            self.assertEqual(_message_types(step.messages)[-1], 11)  # MSG_SELECT_IDLECMD
            self.assertEqual(duel.query_count(0, Location.HAND), 5)
            with self.assertRaisesRegex(NativeError, "expected running"):
                duel.process()

            duel.set_response(pack("=i", 7))  # End phase from the idle menu.
            self.assertEqual(duel.state, DuelState.RUNNING)
            next_step = duel.process()
            self.assertEqual(next_step.status, DuelStatus.CONTINUE)
            self.assertEqual(_message_types(next_step.messages), [2])  # MSG_HINT, not MSG_RETRY
            self.assertEqual(_message_types(step.messages)[-1], 11)
        self.assertTrue(duel.closed)
        self.assertEqual(duel.state, DuelState.CLOSED)
        duel.close()
        with self.assertRaisesRegex(NativeError, "closed"):
            duel.query_field()

    def test_deck_out_stops_on_win_even_when_native_status_continues(self):
        with Duel(self.runtime, self.config) as duel:
            duel.add_deck(self.deck, team=0)
            duel.start()
            for _ in range(20):
                step = duel.process()
                if duel.state is DuelState.ENDED:
                    break
            self.assertEqual(duel.state, DuelState.ENDED)
            self.assertEqual(step.status, DuelStatus.CONTINUE)
            self.assertEqual(_message_types(step.messages), [5])  # MSG_WIN
            with self.assertRaisesRegex(NativeError, "expected running"):
                duel.process()
        self.assertTrue(duel.closed)
        self.assertEqual(duel.state, DuelState.ENDED)

    def test_callback_failure_closes_partially_populated_duel_and_database(self):
        connection = self.runtime.open_database()
        self.addCleanup(connection.close)
        with patch.object(RuntimePaths, "open_database", return_value=connection):
            with Duel(self.runtime, self.config) as duel:
                deck = Deck(main=(0xFFFFFFFF, self.deck.main[0]))
                with self.assertRaises(CallbackError) as error:
                    duel.add_deck(deck, team=0)
                self.assertIsInstance(error.exception.__cause__, LookupError)
                self.assertTrue(duel.closed)
                self.assertEqual(duel.state, DuelState.FAILED)
                with self.assertRaises(sqlite3.ProgrammingError):
                    connection.execute("SELECT 1")

    def test_initialization_failure_releases_native_handle_and_database(self):
        connection = self.runtime.open_database()
        self.addCleanup(connection.close)
        with (
            patch.object(RuntimePaths, "open_database", return_value=connection),
            patch("ygo_analytics.duel.ScriptResolver.load_globals", side_effect=FileNotFoundError),
            patch.object(NativeDuel, "close", autospec=True, side_effect=NativeDuel.close) as close_native,
        ):
            with self.assertRaises(FileNotFoundError):
                Duel(self.runtime, self.config)
            close_native.assert_called_once()
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")
