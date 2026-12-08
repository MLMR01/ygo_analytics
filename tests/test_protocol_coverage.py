"""Focused regression coverage for tribute, Fusion, and disruption lines."""

import os
import unittest
from collections import deque
from struct import pack

from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import Duel, DuelConfig, PlayerConfig
from ygo_analytics.native import Location, NewCardInfo, Position
from ygo_analytics.protocol import (
    ChoicePrompt, IncrementalSelectionPrompt, Message, PlacementPrompt, SelectionPrompt,
    TributePrompt, decode_messages,
)
from ygo_analytics.replay import DuelSetup, RunStatus, replay_duel, run_duel
from ygo_analytics.state import Gameplay

_OX, _BLADE, _JINN = 5053103, 11321183, 97590747
_RA, _POLY, _PALADIN, _DM, _BUSTER = 10000010, 24094653, 98502113, 46986414, 78193831
_NIB, _TOKEN = 27204311, 27204312
_STRATOS, _SHADOW_MIST = 40044918, 50720316


def _frame(message, payload):
    return pack("=IB", len(payload) + 1, message) + payload


class PromptTests(unittest.TestCase):
    def test_tribute_value_is_distinct_from_card_count(self):
        payload = pack("=BBIII", 0, 0, 2, 2, 2)
        payload += pack("=IBBIB", _OX, 0, Location.MZONE, 1, 1)
        payload += pack("=IBBIB", _OX, 0, Location.MZONE, 2, 2)
        prompt, = decode_messages(_frame(20, payload))
        self.assertIsInstance(prompt, TributePrompt)
        self.assertEqual(prompt.values, (1, 2))
        self.assertEqual(prompt.encode((1,)), pack("=III", 0, 1, 1))
        with self.assertRaises(ValueError):
            prompt.encode((0,))
        with self.assertRaises(ValueError):
            prompt.encode((1, 1))

    def test_incremental_removal_and_finish_use_native_encodings(self):
        payload = pack("=BBBIII", 0, 1, 1, 1, 2, 1)
        payload += pack("=IBBII", _DM, 0, Location.HAND, 1, 10)
        payload += pack("=IIBBII", 1, _BUSTER, 0, Location.HAND, 2, 10)
        prompt, = decode_messages(_frame(26, payload))
        self.assertIsInstance(prompt, IncrementalSelectionPrompt)
        self.assertTrue(prompt.cancelable and prompt.finishable)
        self.assertEqual(tuple(action.kind for action in prompt.actions), ("select", "unselect", "finish"))
        self.assertEqual(prompt.encode(prompt.actions[1]), pack("=ii", 1, 1))
        self.assertEqual(prompt.encode(prompt.actions[2]), pack("=i", -1))


def _is_card(action, kind, code):
    return action.kind == kind and action.card is not None and action.card.code == code


def _common_choice(prompt):
    if isinstance(prompt, PlacementPrompt):
        return prompt.encode(prompt.slots[:prompt.count])
    if prompt.message == Message.SELECT_POSITION:
        return prompt.encode(next(a for a in prompt.actions if a.value == Position.FACEUP_ATTACK))
    if prompt.message == Message.SELECT_CHAIN:
        return prompt.encode(next(a for a in prompt.actions if a.kind == "pass"))
    raise AssertionError(prompt)


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class CoverageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        self.config = DuelConfig((1, 2, 3, 4))

    def test_ra_with_structured_tribute_prompt(self):
        with Duel(self.runtime, self.config) as duel:
            duel.add_deck(Deck(main=(_RA,) + (_OX,) * 7), team=0)
            duel.add_deck(Deck(main=(_OX,) * 8), team=1)
            for index, code in enumerate((_OX, _BLADE, _JINN, _OX)):
                duel.new_card(NewCardInfo(0, 0, code, 0, Location.MZONE, index, Position.FACEUP_ATTACK))
            game = Gameplay(duel)
            duel.start()
            tribute_used = False
            for _ in range(100):
                events = game.process()
                if any(event.message == Message.SUMMONED for event in events):
                    break
                prompt = game.prompt
                if prompt is None:
                    continue
                if isinstance(prompt, TributePrompt):
                    self.assertEqual((prompt.minimum, prompt.maximum, prompt.values), (3, 3, (1, 1, 1, 1)))
                    response = prompt.encode((0, 1, 2))
                    tribute_used = True
                elif prompt.message == Message.SELECT_IDLECMD:
                    response = prompt.encode(next(a for a in prompt.actions if _is_card(a, "summon", _RA)))
                else:
                    response = _common_choice(prompt)
                game.set_response(response)
            state = game.snapshot().players[0]
            self.assertTrue(tribute_used)
            self.assertEqual({c.code for c in state.zone(Location.MZONE).cards}, {_RA, _OX})
            self.assertEqual({c.code for c in state.zone(Location.GRAVE).cards}, {_OX, _BLADE, _JINN})

    def test_paladin_completes_through_controllers_and_replays(self):
        deck = Deck(main=(_POLY, _DM, _BUSTER) + (_OX,) * 5, extra=(_PALADIN,))
        setup = DuelSetup(self.config, (deck, Deck(main=(_OX,) * 5)))
        summoned = []

        def policy(view):
            prompt = view.prompt
            if isinstance(prompt, IncrementalSelectionPrompt):
                return next(a for a in prompt.actions if a.kind == "select")
            if isinstance(prompt, PlacementPrompt):
                return prompt.slots[:prompt.count]
            if isinstance(prompt, SelectionPrompt):
                return tuple(i for i, card in enumerate(prompt.cards) if card.code == _PALADIN)
            if prompt.message == Message.SELECT_POSITION:
                return next(a for a in prompt.actions if a.value == Position.FACEUP_ATTACK)
            paladin = next((c for c in view.players[0].zone(Location.MZONE).cards if c.code == _PALADIN), None)
            if paladin:
                summoned.append(paladin)
            return next(a for a in prompt.actions if a.kind in ("pass", "end_phase")
                        or _is_card(a, "activate", _POLY))

        trace = run_duel(self.runtime, setup, (policy, policy))
        self.assertEqual(trace.status, RunStatus.COMPLETED, trace.error)
        self.assertTrue(summoned)
        self.assertEqual((summoned[0].attack, summoned[0].defense), (2900, 2400))
        self.assertTrue(any(isinstance(step.prompt, IncrementalSelectionPrompt) for step in trace.steps))
        self.assertEqual(replay_duel(self.runtime, trace), trace)

    def test_stratos_search_and_hand_traps(self):
        for trap, search_resolves, field_count in (
            (None, True, 1), (10045474, False, 1), (14558127, False, 1), (59438930, True, 0),
        ):
            with self.subTest(trap=trap), Duel(self.runtime, self.config) as duel:
                duel.add_deck(Deck(main=(_STRATOS,) + (_OX,) * 5 + (_SHADOW_MIST,)), team=0)
                duel.add_deck(Deck(main=((trap,) if trap else ()) + (_OX,) * 8), team=1)
                game = Gameplay(duel)
                duel.start()
                seen = set()
                activated = False
                for _ in range(100):
                    seen.update(event.message for event in game.process())
                    if Message.CHAIN_END in seen:
                        break
                    prompt = game.prompt
                    if prompt is None:
                        continue
                    if isinstance(prompt, SelectionPrompt):
                        target = _STRATOS if prompt.seat == 1 else _SHADOW_MIST
                        reply = prompt.encode(tuple(i for i, card in enumerate(prompt.cards)
                                                    if card.code == target))
                    elif prompt.message == Message.SELECT_IDLECMD:
                        reply = prompt.encode(next(a for a in prompt.actions if _is_card(a, "summon", _STRATOS)))
                    elif prompt.message in (Message.SELECT_EFFECTYN, Message.SELECT_OPTION):
                        reply = prompt.encode(prompt.actions[0])
                    elif isinstance(prompt, ChoicePrompt) and prompt.message == Message.SELECT_CHAIN:
                        action = next(a for a in prompt.actions if a.kind == "pass"
                                      or _is_card(a, "activate", _STRATOS)
                                      or trap is not None and _is_card(a, "activate", trap))
                        activated |= trap is not None and _is_card(action, "activate", trap)
                        reply = prompt.encode(action)
                    else:
                        reply = _common_choice(prompt)
                    game.set_response(reply)
                self.assertEqual(activated, trap is not None)
                self.assertIn(Message.CHAIN_END, seen)
                search_events = {Message.CONFIRM_CARDS, Message.SHUFFLE_HAND, Message.CARD_HINT}
                self.assertEqual(search_events <= seen, search_resolves)
                player = game.snapshot().players[0]
                self.assertEqual(_SHADOW_MIST in [card.code for card in player.zone(Location.HAND).cards],
                                 search_resolves)
                self.assertEqual(player.zone(Location.MZONE).count, field_count)

    def test_nibiru_resolves_with_the_card_hint(self):
        dai, double, reborn, silent = 911883, 43422537, 83764718, 42534368
        config = DuelConfig((1, 2, 3, 4), team1=PlayerConfig(starting_draw_count=6))
        with Duel(self.runtime, config) as duel:
            duel.add_deck(Deck(main=(dai, _OX, double, _BLADE, reborn, silent) + (_OX,) * 8), team=0)
            duel.add_deck(Deck(main=(_NIB,) + (_OX,) * 10), team=1)
            for code in (_JINN, _BLADE):
                duel.new_card(NewCardInfo(0, 0, code, 0, Location.GRAVE, 0, Position.FACEUP_ATTACK))
            plan = deque((("activate", dai), ("summon", _OX), ("activate", double),
                          ("summon", _BLADE), ("activate", reborn), ("activate", silent)))
            game = Gameplay(duel)
            duel.start()
            nibiru_used = False
            seen = set()
            for _ in range(200):
                seen.update(event.message for event in game.process())
                board = game.snapshot().players
                tokens = [c for c in board[0].zone(Location.MZONE).cards if c.code == _TOKEN and c.attack]
                if tokens:
                    break
                prompt = game.prompt
                if prompt is None:
                    continue
                if isinstance(prompt, SelectionPrompt):
                    reply = prompt.encode(tuple(range(prompt.minimum)))
                elif prompt.message == Message.SELECT_IDLECMD:
                    kind, code = plan.popleft()
                    reply = prompt.encode(next(a for a in prompt.actions if _is_card(a, kind, code)))
                elif prompt.message == Message.SELECT_CHAIN and (
                    nibiru := next((a for a in prompt.actions if _is_card(a, "activate", _NIB)), None)
                ):
                    self.assertEqual(board[0].zone(Location.MZONE).count, 5)
                    nibiru_used = True
                    reply = prompt.encode(nibiru)
                else:
                    reply = _common_choice(prompt)
                game.set_response(reply)
            self.assertTrue(nibiru_used)
            self.assertIn(Message.CARD_HINT, seen)
            self.assertEqual([(card.attack, card.defense) for card in tokens], [(8800, 6000)])
            self.assertEqual([card.code for card in board[1].zone(Location.MZONE).cards], [_NIB])
