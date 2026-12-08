"""Chain integration probes against the real pinned engine."""

import os
import unittest
from collections import deque
from struct import pack, unpack_from

from ygo_analytics import RuntimePaths
from ygo_analytics.decks import Deck
from ygo_analytics.duel import DuelConfig
from ygo_analytics.native import Location, Position
from ygo_analytics.protocol import (
    ChoicePrompt, Event, IncrementalSelectionPrompt, Message, OrderingPrompt,
    PlacementPrompt, SelectionPrompt, UnsupportedMessage, decode_messages,
)
from ygo_analytics.replay import DuelSetup, RunStatus, replay_duel, run_duel

OX, FILL = 5053103, 89631139
MST, JAR, JUDGMENT, POT = 5318639, 83968380, 41420027, 55144522
DRAIN, STRATOS, MIST = 82732705, 40044918, 50720316
BOOK, RAIGEKI, TWIN, WARNING = 14087893, 12580477, 43898403, 84749824
SECRETS, POWER, WISDOM = 89739383, 25123082, 88616795
SANGAN, HOLE = 26202165, 53129443
COMPULSORY, MIND, BARRIER = 94192409, 15800838, 83326048
POLY, MAGICIAN, BLADER, PALADIN = 24094653, 46986414, 78193831, 98502113
ROAR, HORUS, DOUBLE_SUMMON = 36361633, 11224103, 43422537


def deck(*cards, tail=(), extra=()):
    """Predetermine the opening cards while leaving room for draws and searches."""
    return Deck(tuple(cards) + (FILL,) * (5 - len(cards)) + tuple(tail) + (FILL,) * 3, extra)


def preferred(prompt, kinds):
    return next((action for kind in kinds for action in prompt.actions if action.kind == kind), None)


class ScriptedSeats:
    """A deterministic fixture policy driven by offered choices and seat observations."""

    def __init__(self, testcase, idle, reactions=(), option=0):
        self.testcase = testcase
        self.idle = {turn: deque(commands) for turn, commands in idle.items()}
        self.reactions = reactions
        self.option = option
        self.last_activation = None
        self.decisions = []
        self.views = []

    def controller(self, seat):
        def decide(view):
            prompt = view.prompt
            self.testcase.assertEqual((view.seat, prompt.seat), (seat, seat))
            self.testcase.assertFalse(view.players[seat].zone(Location.DECK).cards)
            self.testcase.assertFalse(hasattr(view, "chain"))
            self.views.append(view)
            response = self.choose(view)
            self.decisions.append((prompt.message, seat, prompt.encode(response)))
            return response
        return decide

    def choose(self, view):
        turn, prompt = view.turn, view.prompt
        if isinstance(prompt, PlacementPrompt):
            return prompt.slots[:prompt.count]
        if isinstance(prompt, SelectionPrompt):
            if self.last_activation == TWIN and prompt.cards[0].ref.location == Location.SZONE:
                return tuple(range(prompt.maximum))
            return tuple(range(prompt.minimum))
        if isinstance(prompt, OrderingPrompt):
            return tuple(range(len(prompt.cards)))
        if isinstance(prompt, IncrementalSelectionPrompt):
            return preferred(prompt, ("select", "finish"))
        self.testcase.assertIsInstance(prompt, ChoicePrompt)
        if prompt.message == Message.SELECT_IDLECMD:
            commands = self.idle.get(turn)
            if commands:
                kind, code = commands[0]
                action = next((a for a in prompt.actions if a.kind == kind
                               and (a.card.code if a.card else None) == code), None)
                if action is not None:
                    commands.popleft()
                    if kind == "activate":
                        self.last_activation = code
                    return action
            return preferred(prompt, ("end_phase",))
        if prompt.message == Message.SELECT_CHAIN:
            for trigger_turn, seat, code, after in self.reactions:
                if (turn, prompt.seat) != (trigger_turn, seat):
                    continue
                if after is not None and after != self.last_activation:
                    continue
                action = next((a for a in prompt.actions if a.card and a.card.code == code), None)
                if action is not None:
                    self.last_activation = code
                    return action
            return preferred(prompt, ("pass", "activate"))
        if prompt.message == Message.SELECT_OPTION:
            return prompt.actions[self.option]
        action = preferred(prompt, ("yes", "position", "end_phase"))
        if action is not None and action.kind == "yes" and action.card is not None:
            self.last_activation = action.card.code
        return action


def _frames(data):
    offset = 0
    while offset < len(data):
        size, = unpack_from("=I", data, offset)
        end = offset + 4 + size
        yield data[offset:end]
        offset = end


def _events(trace):
    """Decode complete frames, including known frames before an unsupported one."""
    events, unsupported = [], []
    for step in trace.steps:
        for frame in _frames(step.raw.messages):
            try:
                item, = decode_messages(frame)
            except UnsupportedMessage as error:
                unsupported.append(error.message_id)
            else:
                if isinstance(item, Event):
                    events.append(item)
    return events, unsupported


@unittest.skipUnless(os.environ.get("YGO_TEST_RUNTIME"), "set YGO_TEST_RUNTIME to a provisioned runtime")
class ChainIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.runtime = RuntimePaths.discover(os.environ["YGO_TEST_RUNTIME"])
        self.config = DuelConfig((1, 2, 3, 4))

    def execute(self, ids, decks, idle, reactions=(), option=0):
        setup = DuelSetup(self.config, decks)
        seats = ScriptedSeats(self, idle, reactions, option)
        trace = run_duel(self.runtime, setup, (seats.controller(0), seats.controller(1)), max_steps=320)
        events, unsupported = _events(trace)
        actual = [(step.prompt.message, step.prompt.seat, step.response)
                  for step in trace.steps if step.response is not None]
        self.assertEqual(actual, seats.decisions)
        if trace.status is RunStatus.COMPLETED:
            self.assertEqual(replay_duel(self.runtime, trace), trace)
        elif trace.status is RunStatus.UNSUPPORTED:
            repeated = ScriptedSeats(self, idle, reactions, option)
            same_prefix = run_duel(self.runtime, setup, (repeated.controller(0), repeated.controller(1)),
                                   max_steps=320)
            self.assertEqual(same_prefix, trace)
        print(ids, trace.status.value, f"steps={len(trace.steps)}", f"decisions={len(actual)}",
              f"unsupported={unsupported}", f"detail={trace.error}",
              'links=', [(e.value,e.chain.card.code) for e in events if e.message==Message.CHAINING],
              'resolved=', [e.value for e in events if e.message==Message.CHAIN_SOLVED])
        return trace, events, unsupported, seats.views

    def completed(self, result):
        trace, events, unsupported, views = result
        self.assertEqual(trace.status, RunStatus.COMPLETED, trace.error)
        self.assertFalse(unsupported)
        return events, views

    def partial(self, result, message_id):
        trace, events, unsupported, views = result
        self.assertEqual(trace.status, RunStatus.UNSUPPORTED, trace.error)
        self.assertTrue(unsupported)
        self.assertEqual(set(unsupported), {message_id})
        self.assertIsNone(trace.result)
        with self.assertRaisesRegex(ValueError, "Only completed"):
            replay_duel(self.runtime, trace)
        return trace, events, views

    def after(self, views, turn):
        return next(view for view in views if view.turn > turn)

    def moved(self, events, code, before, after):
        return any(event.message == Message.MOVE and event.cards[0].code == code
                   and event.locations[0].location == before and event.locations[1].location == after
                   for event in events)

    def test_01_02_multi_link_and_reverse_order(self):
        events, views = self.completed(self.execute(
            "CHN-01/02", (deck(JAR), deck(MST)),
            {1: (("set_spell_trap", JAR),), 2: (("activate", MST),)},
            ((2, 0, JAR, MST),),
        ))
        self.assertEqual([(e.value, e.chain.card.code, e.chain.trigger.controller)
                          for e in events if e.message == Message.CHAINING],
                         [(1, MST, 1), (2, JAR, 0)])
        self.assertEqual([e.value for e in events if e.message == Message.CHAIN_SOLVING], [2, 1])
        self.assertEqual([e.value for e in events if e.message == Message.CHAIN_SOLVED], [2, 1])
        initial_target = next(v for v in views if isinstance(v.prompt, SelectionPrompt))
        self.assertIsNone(initial_target.players[0].zone(Location.SZONE).cards[0].code)
        solve_jar = next(i for i, e in enumerate(events) if e.message == Message.CHAIN_SOLVING and e.value == 2)
        solve_mst = next(i for i, e in enumerate(events) if e.message == Message.CHAIN_SOLVING and e.value == 1)
        self.assertEqual([(e.seat, len(e.draws)) for e in events[solve_jar:solve_mst]
                          if e.message == Message.DRAW], [(0, 1)])

    def test_03_judgment_negates_spell_activation(self):
        events, views = self.completed(self.execute(
            "CHN-03", (deck(JUDGMENT), deck(POT)),
            {1: (("set_spell_trap", JUDGMENT),), 2: (("activate", POT),)},
            ((2, 0, JUDGMENT, POT),),
        ))
        self.assertTrue(any(e.message == Message.CHAIN_NEGATED and e.value == 1 for e in events))
        self.assertTrue(self.moved(events, POT, Location.SZONE, Location.GRAVE))
        self.assertFalse(any(e.message == Message.DRAW and len(e.draws) == 2 for e in events))
        self.assertEqual(self.after(views, 2).players[0].life_points, 4000)

    def test_04_15_skill_drain(self):
        events, views = self.completed(self.execute(
            "CHN-04/15", (deck(DRAIN), deck(STRATOS, tail=(FILL, MIST))),
            {1: (("set_spell_trap", DRAIN),), 2: (("summon", STRATOS),)},
            ((2, 1, STRATOS, None), (2, 0, DRAIN, STRATOS)),
        ))
        self.assertEqual([e.chain.card.code for e in events if e.message == Message.CHAINING],
                         [STRATOS, DRAIN])
        self.assertTrue(any(e.message == Message.CHAIN_DISABLED and e.value == 1 for e in events))
        self.assertFalse(self.moved(events, MIST, Location.DECK, Location.HAND))
        players = self.after(views, 2).players
        self.assertEqual(players[0].life_points, 7000)
        self.assertEqual([c.code for c in players[0].zone(Location.SZONE).cards], [DRAIN])
        self.assertEqual([c.code for c in players[1].zone(Location.MZONE).cards], [STRATOS])

    def test_05_judgment_negates_summon(self):
        events, views = self.completed(self.execute(
            "CHN-05", (deck(JUDGMENT), deck(OX)),
            {1: (("set_spell_trap", JUDGMENT),), 2: (("summon", OX),)},
            ((2, 0, JUDGMENT, None),),
        ))
        self.assertTrue(any(e.message == Message.SUMMONING and e.cards[0].code == OX for e in events))
        self.assertFalse(any(e.message == Message.SUMMONED for e in events))
        self.assertTrue(self.moved(events, OX, Location.MZONE, Location.GRAVE))
        self.assertEqual(self.after(views, 2).players[1].zone(Location.MZONE).count, 0)

    def test_06_book_selects_target(self):
        events, views = self.completed(self.execute(
            "CHN-06", (deck(OX), deck(BOOK)),
            {1: (("summon", OX),), 2: (("activate", BOOK),)},
        ))
        target = next(v for v in views if v.turn == 2 and isinstance(v.prompt, SelectionPrompt))
        self.assertEqual(target.seat, 1)
        candidate, = target.prompt.cards
        monster, = target.players[0].zone(Location.MZONE).cards
        self.assertIsNone(candidate.code)
        self.assertEqual((candidate.ref.controller, candidate.ref.location, candidate.ref.sequence),
                         (0, Location.MZONE, monster.ref.sequence))
        self.assertEqual(monster.code, OX)
        change = next(e for e in events if e.message == Message.POS_CHANGE)
        self.assertEqual(change.locations[0].sequence, candidate.ref.sequence)
        self.assertEqual(change.locations[1].position, Position.FACEDOWN_DEFENSE)
        self.assertEqual(self.after(views, 2).players[0].zone(Location.MZONE).count, 1)

    def test_07_raigeki_without_target(self):
        events, views = self.completed(self.execute(
            "CHN-07", (deck(OX), deck(RAIGEKI)),
            {1: (("summon", OX),), 2: (("activate", RAIGEKI),)},
        ))
        self.assertFalse(any(v.turn == 2 and isinstance(v.prompt, SelectionPrompt) for v in views))
        self.assertFalse(any(e.message == Message.BECOME_TARGET for e in events))
        self.assertTrue(self.moved(events, OX, Location.MZONE, Location.GRAVE))
        self.assertEqual(self.after(views, 2).players[0].zone(Location.MZONE).count, 0)

    def test_08_twin_twisters_discard(self):
        events, views = self.completed(self.execute(
            "CHN-08", (deck(JAR, JAR), deck(TWIN, OX)),
            {1: (("set_spell_trap", JAR), ("set_spell_trap", JAR)), 2: (("activate", TWIN),)},
        ))
        picks = [v.prompt for v in views if v.turn == 2 and isinstance(v.prompt, SelectionPrompt)]
        discard, targets = picks[:2]
        self.assertEqual((discard.seat, discard.minimum, discard.cards[0].ref.location),
                         (1, 1, Location.HAND))
        self.assertTrue(self.moved(events, discard.cards[0].code, Location.HAND, Location.GRAVE))
        self.assertEqual(len({c.ref.sequence for c in targets.cards}), 2)
        self.assertTrue(all(c.code is None and c.ref.controller == 0 for c in targets.cards))
        self.assertEqual(self.after(views, 2).players[0].zone(Location.SZONE).count, 0)

    def test_09_warning_life_point_payment(self):
        events, views = self.completed(self.execute(
            "CHN-09", (deck(WARNING), deck(OX)),
            {1: (("set_spell_trap", WARNING),), 2: (("summon", OX),)},
            ((2, 0, WARNING, None),),
        ))
        self.assertIn((0, 2000), [(e.seat, e.value) for e in events if e.message == Message.PAY_LPCOST])
        self.assertTrue(self.moved(events, OX, Location.MZONE, Location.GRAVE))
        self.assertEqual(self.after(views, 2).players[0].life_points, 6000)

    def test_10_once_per_turn(self):
        events, views = self.completed(self.execute(
            "CHN-10", (deck(SECRETS, SECRETS, tail=(POWER, WISDOM, WISDOM)), deck()),
            {1: (("activate", SECRETS), ("activate", SECRETS)), 3: (("activate", SECRETS),)},
        ))
        menus = [v for v in views if v.prompt.message == Message.SELECT_IDLECMD]
        def available(view):
            return any(a.kind == "activate" and a.card and a.card.code == SECRETS
                       for a in view.prompt.actions)
        first_turn = [v for v in menus if v.turn == 1]
        self.assertTrue(available(first_turn[0]))
        self.assertFalse(available(first_turn[-1]))
        self.assertIn(SECRETS, [card.code for card in first_turn[-1].players[0].zone(Location.HAND).cards])
        self.assertTrue(available(next(v for v in menus if v.turn == 3)))
        self.assertEqual([e.chain.card.code for e in events if e.message == Message.CHAINING],
                         [SECRETS, SECRETS])

    def test_11_12_simultaneous_mandatory_and_optional(self):
        events, views = self.completed(self.execute(
            "CHN-11/12", (deck(SANGAN, MIST, HOLE, tail=(FILL, STRATOS, 14558127)), deck()),
            {1: (("summon", SANGAN),), 3: (("summon", MIST), ("activate", HOLE))},
            ((3, 0, MIST, None),),
        ))
        self.assertEqual([(e.value, e.chain.card.code) for e in events if e.message == Message.CHAINING],
                         [(1, HOLE), (1, SANGAN), (2, MIST)])
        self.assertEqual([e.value for e in events if e.message == Message.CHAIN_SOLVED], [1, 2, 1])
        for code in (SANGAN, MIST):
            self.assertTrue(self.moved(events, code, Location.MZONE, Location.GRAVE))
        optional = next(v.prompt for v in views if v.turn == 3
                        and v.prompt.message == Message.SELECT_CHAIN
                        and any(a.card and a.card.code == MIST for a in v.prompt.actions))
        self.assertEqual(optional.seat, 0)
        self.assertTrue(any(a.kind == "pass" for a in optional.actions))
        declined, _ = self.completed(self.execute(
            "CHN-11/12/DECLINE", (deck(SANGAN, MIST, HOLE, tail=(FILL, STRATOS, 14558127)), deck()),
            {1: (("summon", SANGAN),), 3: (("summon", MIST), ("activate", HOLE))},
        ))
        self.assertEqual([(e.value, e.chain.card.code) for e in declined if e.message == Message.CHAINING],
                         [(1, HOLE), (1, SANGAN)])

    def test_13_target_leaves_during_chain(self):
        events, views = self.completed(self.execute(
            "CHN-13", (deck(OX, COMPULSORY), deck(BOOK)),
            {1: (("summon", OX), ("set_spell_trap", COMPULSORY)), 2: (("activate", BOOK),)},
            ((2, 0, COMPULSORY, BOOK),),
        ))
        targets = [e.locations for e in events if e.message == Message.BECOME_TARGET]
        self.assertEqual(len(targets), 2)
        self.assertEqual(targets[0], targets[1])
        self.assertTrue(self.moved(events, OX, Location.MZONE, Location.HAND))
        self.assertFalse(any(e.message == Message.POS_CHANGE and e.cards[0].code == OX
                             for e in events))
        self.assertEqual(self.after(views, 2).players[0].zone(Location.MZONE).count, 0)

    def test_14_mind_crush_declaration(self):
        trace, events, _ = self.partial(self.execute(
            "CHN-14", (deck(MIND), deck(POT)),
            {1: (("set_spell_trap", MIND),), 2: (("activate", POT),)},
            ((2, 0, MIND, POT),),
        ), 142)
        self.assertEqual([e.chain.card.code for e in events if e.message == Message.CHAINING], [POT, MIND])
        declaration, = [raw for raw in _frames(trace.steps[-1].raw.messages) if raw[4] == 142]
        self.assertEqual(declaration[5], 0)  # Native owner byte, before the filter opcodes.
        self.assertIsNone(trace.steps[-1].response)

    def test_16_dimensional_barrier_protocol_boundary(self):
        trace, events, _ = self.partial(self.execute(
            "CHN-16", (deck(BARRIER), deck(POLY, MAGICIAN, BLADER, extra=(PALADIN,))),
            {1: (("set_spell_trap", BARRIER),), 2: (("activate", POLY),)},
            ((2, 0, BARRIER, POLY),), option=1,
        ), 165)
        self.assertEqual([e.chain.card.code for e in events if e.message == Message.CHAINING], [POLY, BARRIER])
        option, = [s for s in trace.steps if s.prompt and s.prompt.message == Message.SELECT_OPTION]
        self.assertEqual((option.prompt.seat, option.response), (0, pack("=i", 1)))
        hints = [unpack_from("=BBQ", raw, 5) for raw in _frames(trace.steps[-1].raw.messages) if raw[4] == 165]
        self.assertEqual([(seat, hint) for seat, hint, _ in hints], [(0, 6), (1, 6)])

    def test_16_roar_blocks_attacks_for_one_turn(self):
        events, views = self.completed(self.execute(
            "CHN-16/ROAR", (deck(ROAR), deck(OX)),
            {1: (("set_spell_trap", ROAR),), 2: (("summon", OX), ("battle_phase", None)),
             4: (("battle_phase", None),)},
            ((2, 0, ROAR, None),),
        ))
        self.assertEqual([e.chain.card.code for e in events if e.message == Message.CHAINING], [ROAR])
        battle_menus = {v.turn: v for v in views if v.prompt.message == Message.SELECT_BATTLECMD}
        self.assertEqual(battle_menus[2].seat, 1)
        self.assertFalse(any(a.kind == "attack" for a in battle_menus[2].prompt.actions))
        attack = next(a for a in battle_menus[4].prompt.actions if a.kind == "attack")
        self.assertEqual((battle_menus[4].seat, attack.card.code, attack.card.ref.controller), (1, OX, 1))
        print("CHN-16 attack candidates: turn 2=0, turn 4=1")

    def test_17_horus_is_immune_to_raigeki(self):
        events, views = self.completed(self.execute(
            "CHN-17", (deck(OX, HORUS, DOUBLE_SUMMON, OX), deck(RAIGEKI)),
            {1: (("summon", OX),),
             3: (("activate", DOUBLE_SUMMON), ("summon", HORUS), ("summon", OX)),
             4: (("activate", RAIGEKI),)},
        ))
        before = next(v.players[0] for v in views if v.turn == 4
                      and v.prompt.message == Message.SELECT_IDLECMD)
        after = self.after(views, 4).players[0]
        self.assertEqual({c.code for c in before.zone(Location.MZONE).cards}, {HORUS, OX})
        self.assertEqual([c.code for c in after.zone(Location.MZONE).cards], [HORUS])
        self.assertTrue(self.moved(events, OX, Location.MZONE, Location.GRAVE))
        self.assertFalse(self.moved(events, HORUS, Location.MZONE, Location.GRAVE))
        print("CHN-17 after Raigeki: Horus remains, Battle Ox in GY")
