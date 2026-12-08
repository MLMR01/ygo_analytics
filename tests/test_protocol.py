"""Wire layouts, constrained responses, and a complete real-card duel."""

import os
import unittest
from struct import pack

from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import Duel, DuelConfig, DuelState, PlayerConfig
from ygo_analytics.native import Location, Position, QueryFlag, QueryInfo
from ygo_analytics.protocol import (
    CardRef, ChoicePrompt, DuelResult, Message, OrderingPrompt, Phase, PlacementPrompt,
    ProtocolError, SelectionPrompt, UnsupportedMessage, decode_messages,
)
from ygo_analytics.state import GameState, Gameplay, decode_card_query, observe


def frame(message, payload=b""):
    return pack("=IB", len(payload) + 1, message) + payload


class ProtocolTests(unittest.TestCase):
    def test_selection_preserves_duplicate_passcodes_and_overlay_addresses(self):
        candidates = (
            pack("=IBBII", 123, 0, Location.HAND, 4, Position.FACEDOWN)
            + pack("=IBBII", 123, 1, Location.MZONE | Location.OVERLAY, 4, 2)
            + pack("=IBBII", 123, 1, Location.MZONE | Location.OVERLAY, 4, 3)
        )
        prompt, = decode_messages(frame(Message.SELECT_CARD, pack("=BBIII", 0, 1, 2, 2, 3) + candidates))
        self.assertIsInstance(prompt, SelectionPrompt)
        self.assertEqual([card.code for card in prompt.cards], [123, 123, 123])
        self.assertEqual(len({card.ref for card in prompt.cards}), 3)
        self.assertEqual(prompt.cards[1].ref.overlay_sequence, 2)
        self.assertEqual(prompt.cards[1].ref.controller, 1)
        self.assertEqual(prompt.encode((0, 2)), pack("=IIII", 0, 2, 0, 2))
        self.assertEqual(prompt.encode(None), pack("=i", -1))
        state = GameState(1, 0, Phase.MAIN1, (), 0, (), prompt, None, DuelState.AWAITING_RESPONSE)
        visible = observe(state, 0).prompt
        self.assertEqual([card.code for card in visible.cards], [123, None, None])
        self.assertEqual(visible.encode((0, 2)), prompt.encode((0, 2)))
        self.assertIsNone(observe(state, 1).prompt)
        for invalid in ((0,), (1, 1), (1, 3)):
            with self.assertRaises(ValueError):
                prompt.encode(invalid)

    def test_placement_and_ordering_encode_composite_responses(self):
        mask = 0xFFFFFFFF ^ ((1 << 4) | (1 << (16 + 8 + 3)))
        place, = decode_messages(frame(Message.SELECT_PLACE, pack("=BBI", 1, 2, mask)))
        self.assertIsInstance(place, PlacementPrompt)
        self.assertEqual(place.slots, (
            CardRef(1, Location.MZONE, 4), CardRef(0, Location.SZONE, 3),
        ))
        self.assertEqual(place.encode(place.slots), bytes((1, 4, 4, 0, 8, 3)))
        with self.assertRaises(ValueError):
            place.encode((place.slots[0], place.slots[0]))

        cards = b"".join(pack("=IBII", 123, 1, Location.DECK, i) for i in range(3))
        order, = decode_messages(frame(Message.SORT_CARD, pack("=BI", 1, 3) + cards))
        self.assertIsInstance(order, OrderingPrompt)
        self.assertEqual(order.encode((2, 0, 1)), bytes((1, 2, 0)))
        self.assertEqual(order.encode(None), b"\xff")
        with self.assertRaises(ValueError):
            order.encode((0, 0, 1))

    def test_unsupported_and_malformed_messages_fail_explicitly(self):
        with self.assertRaisesRegex(UnsupportedMessage, "23"):
            decode_messages(frame(23))
        with self.assertRaises(ProtocolError):
            decode_messages(frame(Message.NEW_TURN, b"\0\0"))
        with self.assertRaises(ProtocolError):
            decode_messages(frame(Message.WIN, b"\0\1")[:-1])


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class GameplayIntegrationTests(unittest.TestCase):
    def test_complete_real_card_duel_and_visibility(self):
        runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        # Battle Ox, Pot of Greed, Dark Blade and La Jinn in a short test deck.
        deck = Deck(main=(5053103, 55144522, 11321183, 97590747, 5053103,
                          11321183, 97590747, 5053103, 11321183, 97590747))
        settings = DuelConfig((1, 2, 3, 4), team2=PlayerConfig(starting_lp=1000))
        seen = set()
        with Duel(runtime, settings) as duel:
            duel.add_deck(deck, team=0)
            duel.add_deck(deck, team=1)
            gameplay = Gameplay(duel)
            duel.start()
            checked_opening = False
            for _ in range(100):
                seen.update(item.message for item in gameplay.process())
                snapshot = gameplay.snapshot()
                if duel.state is DuelState.ENDED:
                    break
                prompt = gameplay.prompt
                if prompt is None:
                    continue
                view = gameplay.observe(prompt.seat)
                self.assertIsNone(gameplay.observe(1 - prompt.seat).prompt)
                self.assertEqual(view.prompt.message, prompt.message)

                if not checked_opening:
                    checked_opening = True
                    self.assertEqual((snapshot.turn, snapshot.turn_player, snapshot.phase),
                                     (1, 0, Phase.MAIN1))
                    self.assertEqual(view.players[0].zone(Location.HAND).cards[0].code, 5053103)
                    opponent_hand = view.players[1].zone(Location.HAND)
                    self.assertEqual(opponent_hand.count, 5)
                    self.assertTrue(all(card.code is None for card in opponent_hand.cards))
                    self.assertIsNone(opponent_hand.cards[0].owner)
                    self.assertEqual(view.players[0].zone(Location.DECK).cards, ())
                    self.assertTrue(snapshot.players[1].zone(Location.HAND).cards[0].code)
                    summons = [action for action in prompt.actions if action.kind == "summon"
                               and action.card.code == 5053103]
                    self.assertEqual([action.card.ref.sequence for action in summons], [0, 4])
                    self.assertEqual([prompt.encode(action) for action in summons],
                                     [pack("=i", 0), pack("=i", 3 << 16)])
                    gameplay.set_response(pack("=i", 99))  # Invalid idle command.
                    retry, = gameplay.process()
                    self.assertEqual(retry.message, Message.RETRY)
                    self.assertEqual(gameplay.prompt, prompt)

                if isinstance(prompt, PlacementPrompt):
                    response = view.prompt.encode(view.prompt.slots[:prompt.count])
                else:
                    self.assertIsInstance(prompt, ChoicePrompt)
                    if snapshot.turn == 1:
                        priorities = ("pass", "activate", "summon", "end_phase")
                    elif prompt.seat == 1:
                        priorities = ("pass", "set_spell_trap", "end_phase")
                    else:
                        priorities = ("pass", "attack", "battle_phase", "end_phase")
                    action = next(action for kind in priorities for action in view.prompt.actions
                                  if action.kind == kind)
                    response = view.prompt.encode(action)
                gameplay.set_response(response)

            self.assertEqual(duel.state, DuelState.ENDED)
            self.assertEqual(snapshot.result, DuelResult(0, 1))
            self.assertEqual(snapshot.turn, 3)
            self.assertIn(Message.CHAIN_SOLVED, seen)
            self.assertIn(Message.SELECT_PLACE, seen)
            self.assertIn(Message.BATTLE, seen)
            self.assertIn(Message.DAMAGE, seen)
            self.assertIn(Message.SET, seen)
            facedown = gameplay.observe(0).players[1].zone(Location.SZONE).cards[0]
            self.assertIsNone(facedown.code)
            self.assertTrue(facedown.ref.position & Position.FACEDOWN)
            self.assertEqual(snapshot.players[1].zone(Location.SZONE).cards[0].code, 55144522)
            public_monster = gameplay.observe(1).players[0].zone(Location.MZONE).cards[0]
            self.assertEqual(public_monster.code, 5053103)
            single = decode_card_query(
                duel.query(QueryInfo(QueryFlag.CODE | QueryFlag.POSITION, 0, Location.MZONE,
                                     public_monster.ref.sequence)),
                CardRef(0, Location.MZONE, public_monster.ref.sequence),
            )
            self.assertEqual((single.ref, single.code), (public_monster.ref, public_monster.code))
