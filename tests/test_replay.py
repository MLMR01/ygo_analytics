"""Real OCGCore controller runs, replay comparison, and failure outcomes."""

import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import DuelConfig, PlayerConfig
from ygo_analytics.native import Location
from ygo_analytics.protocol import ChoicePrompt, DuelResult, Message, PlacementPrompt, UnsupportedMessage
from ygo_analytics.replay import (
    AbortDuel, DuelSetup, ReplayMismatch, RunStatus, replay_duel, run_duel,
)
from ygo_analytics.state import Observation


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class ReplayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        # Battle Ox, Pot of Greed, Dark Blade and La Jinn in a short test deck.
        deck = Deck(main=(5053103, 55144522, 11321183, 97590747, 5053103,
                          11321183, 97590747, 5053103, 11321183, 97590747))
        self.setup = DuelSetup(
            DuelConfig((1, 2, 3, 4), team2=PlayerConfig(starting_lp=1000)),
            (deck, deck),
        )

    def controller(self, seat, *, activate=True):
        def decide(view):
            self.assertIsInstance(view, Observation)
            self.assertEqual(view.seat, seat)
            self.assertEqual(view.prompt.seat, seat)
            self.assertEqual(view.players[seat].zone(Location.DECK).cards, ())
            self.assertTrue(all(card.code is None for card in (
                view.players[1-seat].zone(Location.HAND).cards
            )))
            self.assertFalse(hasattr(view, "chain"))
            prompt = view.prompt
            if isinstance(prompt, PlacementPrompt):
                return prompt.slots[:prompt.count]
            self.assertIsInstance(prompt, ChoicePrompt)
            if seat == 1:
                kinds = ("pass", "set_spell_trap", "end_phase")
            elif view.turn == 1:
                kinds = ("pass", "activate", "summon", "end_phase") if activate else (
                    "pass", "summon", "end_phase",
                )
            else:
                kinds = ("pass", "attack", "battle_phase", "end_phase")
            return next(action for kind in kinds for action in prompt.actions if action.kind == kind)

        return decide

    def test_external_controllers_and_alternative_run_replay(self):
        primary = run_duel(self.runtime, self.setup, (self.controller(0), self.controller(1)))
        alternative = run_duel(self.runtime, self.setup, (
            self.controller(0, activate=False), self.controller(1),
        ))
        for trace in (primary, alternative):
            self.assertEqual(trace.status, RunStatus.COMPLETED, trace.error)
            self.assertEqual(trace.result, DuelResult(0, 1))
            self.assertEqual(trace.setup.config.seed, (1, 2, 3, 4))
            self.assertEqual(trace.runtime.engine_version, (11, 0))
            self.assertIn("ocgcore", dict(trace.runtime.revisions))
            decisions = [step for step in trace.steps if step.response is not None]
            self.assertEqual({step.prompt.seat for step in decisions}, {0, 1})
            self.assertEqual(replay_duel(self.runtime, trace), trace)
        first = next(step for step in primary.steps if step.response is not None)
        other = next(step for step in alternative.steps if step.response is not None)
        self.assertEqual(first.prompt.message, Message.SELECT_IDLECMD)
        self.assertEqual(first.prompt, other.prompt)
        self.assertNotEqual(first.response, other.response)

    def test_replay_rejects_changed_environment_and_engine_frames(self):
        recording = run_duel(self.runtime, self.setup, (self.controller(0), self.controller(1)))
        self.assertEqual(recording.status, RunStatus.COMPLETED, recording.error)
        changed_runtime = replace(recording.runtime, database_sha256="different")
        with self.assertRaisesRegex(ReplayMismatch, "Runtime identity"):
            replay_duel(self.runtime, replace(recording, runtime=changed_runtime))
        first, *tail = recording.steps
        changed_frame = replace(first, raw=replace(first.raw, messages=b"different"))
        with self.assertRaisesRegex(ReplayMismatch, "differs at step 1"):
            replay_duel(self.runtime, replace(recording, steps=(changed_frame, *tail)))

    def test_outcomes_distinguish_abort_unsupported_and_failure(self):
        def stop(_):
            raise AbortDuel("Stop requested")

        controllers = (stop, stop)
        aborted = run_duel(self.runtime, self.setup, controllers)
        self.assertEqual(aborted.status, RunStatus.ABORTED)
        self.assertEqual(aborted.error, "Stop requested")
        self.assertIsNotNone(aborted.steps[-1].prompt)
        self.assertIsNone(aborted.steps[-1].response)
        with self.assertRaisesRegex(ValueError, "Only completed"):
            replay_duel(self.runtime, aborted)

        with patch("ygo_analytics.state.decode_messages", side_effect=UnsupportedMessage(23)):
            unsupported = run_duel(self.runtime, self.setup, controllers)
        self.assertEqual(unsupported.status, RunStatus.UNSUPPORTED)
        self.assertIn("23", unsupported.error)
        self.assertTrue(unsupported.steps[-1].raw.messages)

        failed = run_duel(self.runtime, self.setup, (lambda _: b"raw bytes", stop))
        self.assertEqual(failed.status, RunStatus.FAILED)
        self.assertIn("requires one offered action", failed.error)
        self.assertIsNone(failed.steps[-1].response)
        for trace in (aborted, unsupported, failed):
            self.assertIsNone(trace.result)
