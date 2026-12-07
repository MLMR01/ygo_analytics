"""ABI and lifecycle tests against the pinned upstream runtime."""

import ctypes as C
import gc
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from ygo_analytics import RuntimePaths, _abi
from ygo_analytics.native import (
    CallbackError, CardData, DuelStatus, Location, LogType, NativeCore,
    NativeError, NewCardInfo, Player, Position, QueryFlag, QueryInfo,
)

_CARD = 123456
_CARD_SCRIPT = b"""
function c123456.initial_effect(c)
    assert(c:IsSetCard(0x123))
    Debug.Message("fixture initialized")
end
"""


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class NativeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = Path(os.environ["YGO_TEST_RUNTIME"]).resolve()
        cls.core = NativeCore(RuntimePaths.discover(cls.root).load_library())

    def make_duel(self, **overrides):
        options = dict(
            seed=(1, 2, 3, 4),
            team1=Player(8000, 1, 1),
            team2=Player(8000, 1, 1),
            card_reader=lambda code: CardData(
                type=0x21, level=4, attribute=0x10, race=0x2000,
                attack=1600, defense=1100, setcodes=(0x123, 0x456),
            ),
            script_reader=lambda name: _CARD_SCRIPT if name == b"c123456.lua" else None,
        )
        options.update(overrides)
        duel = self.core.create_duel(**options)
        self.addCleanup(duel.close)
        return duel

    def test_version_create_destroy_and_native_creation_error(self):
        self.assertEqual(self.core.version(), (11, 0))
        with self.assertRaisesRegex(NativeError, "NULL_RNG_SEED"):
            self.make_duel(seed=(0, 0, 0, 0))
        duel = self.make_duel()
        self.assertEqual(duel.get_message(), b"")
        duel.close()
        duel.close()
        with self.assertRaisesRegex(NativeError, "closed"):
            duel.process()

    def test_callbacks_queries_and_buffer_ownership(self):
        logs = []
        duel = self.make_duel(log_handler=lambda kind, message: logs.append((kind, message)))
        gc.collect()
        self.assertTrue(duel.load_script(b"test.lua", b'local fixture = 1'))
        duel.new_card(NewCardInfo(0, 0, _CARD, 0, Location.DECK, 0, Position.FACEDOWN_DEFENSE))
        self.assertEqual(logs, [(LogType.FROM_SCRIPT, b"fixture initialized")])
        self.assertEqual(duel.query_count(0, Location.DECK), 1)
        info = QueryInfo(QueryFlag.CODE, 0, Location.DECK, 0, 0)
        card = duel.query(info)
        self.assertTrue(card)
        location = duel.query_location(info)
        self.assertEqual(location[4:], card)
        self.assertTrue(duel.query_field())
        self.assertEqual(duel.query(QueryInfo(QueryFlag.CODE, 0, Location.DECK, 1)), b"")
        duel.close()
        self.assertEqual(location[4:], card)
        self.assertIn(struct.pack("=I", _CARD), card)

    def test_start_process_and_submit_response(self):
        duel = self.make_duel()
        for team in (0, 1):
            for _ in range(3):
                duel.new_card(NewCardInfo(team, 0, _CARD, team, Location.DECK, 0, Position.FACEDOWN_DEFENSE))
        duel.start()
        for _ in range(20):
            status = duel.process()
            message = duel.get_message()
            if status != DuelStatus.CONTINUE:
                break
        self.assertEqual(status, DuelStatus.AWAITING)
        # The final framed message is MSG_SELECT_IDLECMD for this fixture.
        offset = 0
        last_message = b""
        while offset < len(message):
            size, = struct.unpack_from("=I", message, offset)
            offset += 4
            last_message = message[offset:offset + size]
            offset += size
        self.assertEqual(last_message[0], 11)
        self.assertEqual(last_message[-2], 1)
        duel.set_response(struct.pack("=i", 7))  # Select end phase.
        self.assertEqual(duel.process(), DuelStatus.CONTINUE)
        self.assertEqual(duel.get_message()[4], 2)  # MSG_HINT, after the accepted response.
        self.assertEqual(message[offset - size], 11)

    def test_callback_failures_propagate_and_allow_cleanup(self):
        for reader in ("card_reader", "script_reader", "log_handler"):
            with self.subTest(reader=reader):
                failure = LookupError("fixture unavailable")

                def fail(*args):
                    if reader == "script_reader" and args[0] != b"c123456.lua":
                        return None
                    raise failure

                duel = self.make_duel(**{reader: fail})
                with self.assertRaises(CallbackError) as error:
                    duel.new_card(NewCardInfo(0, 0, _CARD, 0, Location.DECK, 0, Position.FACEDOWN_DEFENSE))
                self.assertIs(error.exception.__cause__, failure)
                with self.assertRaisesRegex(NativeError, "must be closed"):
                    duel.get_message()
                duel.close()

    def test_creation_callback_failure_can_be_retried(self):
        def fail(_name):
            raise LookupError("creation script unavailable")

        with self.assertRaisesRegex(CallbackError, "OCG_CreateDuel"):
            self.make_duel(script_reader=fail)
        self.assertTrue(self.make_duel().query_field())

    def test_ctypes_layout_matches_upstream_headers(self):
        compiler = shutil.which(os.environ.get("CXX", "c++"))
        header_dir = self.root / "ocgcore"
        if compiler is None or not (header_dir / "ocgapi.h").is_file():
            self.skipTest("C++ compiler and provisioned OCGCore headers required")
        structures = {
            "OCG_CardData": _abi.CardDataABI,
            "OCG_Player": Player,
            "OCG_DuelOptions": _abi.DuelOptions,
            "OCG_NewCardInfo": NewCardInfo,
            "OCG_QueryInfo": QueryInfo,
        }
        lines = ['#include "ocgapi.h"', "#include <cstddef>"]
        for native_name, structure in structures.items():
            lines.append(f"static_assert(sizeof({native_name}) == {C.sizeof(structure)});")
            lines.append(f"static_assert(alignof({native_name}) == {C.alignment(structure)});")
            for field, _ in structure._fields_:
                offset = getattr(structure, field).offset
                lines.append(f"static_assert(offsetof({native_name}, {field}) == {offset});")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "abi.cpp"
            source.write_text("\n".join(lines), encoding="utf-8")
            subprocess.run([compiler, "-std=c++17", "-fsyntax-only", "-I", header_dir, source], check=True)
