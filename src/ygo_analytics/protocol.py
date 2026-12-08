"""Selected gameplay messages and response layouts for pinned OCGCore 11.0."""

from dataclasses import dataclass
from enum import IntEnum
from struct import Struct, pack

from .native import Location, Position


class ProtocolError(ValueError):
    """A malformed or unsupported engine message or query."""


class UnsupportedMessage(ProtocolError):
    def __init__(self, message_id: int):
        self.message_id = message_id
        super().__init__(f"Unsupported OCGCore message {message_id}")


class Message(IntEnum):
    RETRY = 1
    HINT = 2
    WIN = 5
    SELECT_BATTLECMD = 10
    SELECT_IDLECMD = 11
    SELECT_EFFECTYN = 12
    SELECT_YESNO = 13
    SELECT_OPTION = 14
    SELECT_CARD = 15
    SELECT_CHAIN = 16
    SELECT_PLACE = 18
    SELECT_POSITION = 19
    SELECT_TRIBUTE = 20
    SORT_CHAIN = 21
    SELECT_DISFIELD = 24
    SORT_CARD = 25
    SELECT_UNSELECT_CARD = 26
    CONFIRM_CARDS = 31
    SHUFFLE_DECK = 32
    SHUFFLE_HAND = 33
    NEW_TURN = 40
    NEW_PHASE = 41
    MOVE = 50
    POS_CHANGE = 53
    SET = 54
    SUMMONING = 60
    SUMMONED = 61
    SPSUMMONING = 62
    SPSUMMONED = 63
    FLIPSUMMONING = 64
    FLIPSUMMONED = 65
    CHAINING = 70
    CHAINED = 71
    CHAIN_SOLVING = 72
    CHAIN_SOLVED = 73
    CHAIN_END = 74
    CHAIN_NEGATED = 75
    CHAIN_DISABLED = 76
    BECOME_TARGET = 83
    DRAW = 90
    DAMAGE = 91
    RECOVER = 92
    LPUPDATE = 94
    PAY_LPCOST = 100
    ATTACK = 110
    BATTLE = 111
    ATTACK_DISABLED = 112
    DAMAGE_STEP_START = 113
    DAMAGE_STEP_END = 114
    CARD_HINT = 160


class Phase(IntEnum):
    DRAW = 0x01
    STANDBY = 0x02
    MAIN1 = 0x04
    BATTLE_START = 0x08
    BATTLE_STEP = 0x10
    DAMAGE = 0x20
    DAMAGE_CALCULATION = 0x40
    BATTLE = 0x80
    MAIN2 = 0x100
    END = 0x200


class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.offset = 0

    def read(self, fields: str) -> tuple[int, ...]:
        layout = Struct("=" + fields)
        return layout.unpack(self.take(layout.size))

    def take(self, size: int) -> bytes:
        end = self.offset + size
        if end > len(self.data):
            raise ProtocolError(f"Truncated OCGCore data at byte {self.offset}")
        value = self.data[self.offset:end]
        self.offset = end
        return value

    def finish(self) -> None:
        if self.offset != len(self.data):
            raise ProtocolError(f"Unexpected OCGCore data at byte {self.offset}")


@dataclass(frozen=True)
class CardRef:
    """An instance address in the current snapshot or message."""

    controller: int
    location: Location
    sequence: int
    position: Position | None = None
    overlay_sequence: int | None = None


@dataclass(frozen=True)
class CardCandidate:
    code: int | None
    ref: CardRef


@dataclass(frozen=True)
class ActionCandidate:
    kind: str
    value: int
    card: CardCandidate | None = None
    description: int | None = None
    effect_mode: int | None = None
    direct_attack: bool | None = None


@dataclass(frozen=True)
class ChainLink:
    card: CardCandidate
    trigger: CardRef
    description: int


@dataclass(frozen=True)
class DuelResult:
    winner: int | None  # None means OCGCore reported a draw.
    reason: int


@dataclass(frozen=True)
class BattleParticipant:
    ref: CardRef
    attack: int
    defense: int
    destroyed: bool


@dataclass(frozen=True)
class Event:
    message: Message
    seat: int | None = None
    value: int | None = None
    hint_type: int | None = None
    cards: tuple[CardCandidate, ...] = ()
    draws: tuple[tuple[int | None, Position], ...] = ()
    locations: tuple[CardRef, ...] = ()
    result: DuelResult | None = None
    chain: ChainLink | None = None
    battle: tuple[BattleParticipant, ...] = ()


@dataclass(frozen=True)
class DecisionPrompt:
    message: Message
    seat: int


@dataclass(frozen=True)
class ChoicePrompt(DecisionPrompt):
    actions: tuple[ActionCandidate, ...]
    timing: tuple[int, int] | None = None
    special_count: int | None = None
    code: int | None = None

    def encode(self, action: ActionCandidate) -> bytes:
        if action not in self.actions:
            raise ValueError("Action is absent from this prompt")
        return pack("=i", action.value)


def _validate_indices(indices: tuple[int, ...], count: int) -> None:
    if any(type(index) is not int or not 0 <= index < count for index in indices):
        raise ValueError("Candidate index is outside this prompt")
    if len(set(indices)) != len(indices):
        raise ValueError("Candidate indices must be distinct")


@dataclass(frozen=True)
class SelectionPrompt(DecisionPrompt):
    cards: tuple[CardCandidate, ...]
    minimum: int
    maximum: int
    cancelable: bool

    def encode(self, indices: tuple[int, ...] | None) -> bytes:
        if indices is None and self.cancelable:
            return pack("=i", -1)
        if indices is None or not self.minimum <= len(indices) <= self.maximum:
            raise ValueError("Selection does not meet the prompt's cardinality")
        _validate_indices(indices, len(self.cards))
        # OCGCore card selection format 0 uses uint32 indices.
        return pack(f"=II{len(indices)}I", 0, len(indices), *indices)


@dataclass(frozen=True)
class TributePrompt(SelectionPrompt):
    """Minimum tribute value and maximum number of selected cards."""

    values: tuple[int, ...]

    def encode(self, indices: tuple[int, ...] | None) -> bytes:
        if indices is None:
            if self.cancelable:
                return pack("=i", -1)
            raise ValueError("This tribute selection cannot be canceled")
        _validate_indices(indices, len(self.cards))
        if len(indices) > self.maximum or sum(self.values[index] for index in indices) < self.minimum:
            raise ValueError("Selection does not meet the tribute requirements")
        return pack(f"=II{len(indices)}I", 0, len(indices), *indices)


@dataclass(frozen=True)
class IncrementalSelectionPrompt(ChoicePrompt):
    """Choose one card to add or remove, or finish/cancel when offered."""

    minimum: int = 0
    maximum: int = 0
    finishable: bool = False
    cancelable: bool = False

    def encode(self, action: ActionCandidate) -> bytes:
        if action not in self.actions:
            raise ValueError("Action is absent from this prompt")
        if action.value == -1:
            return pack("=i", -1)
        return pack("=ii", 1, action.value)


@dataclass(frozen=True)
class PlacementPrompt(DecisionPrompt):
    count: int
    unavailable_mask: int
    slots: tuple[CardRef, ...]

    def encode(self, slots: tuple[CardRef, ...]) -> bytes:
        if (len(slots) != self.count or len(set(slots)) != self.count
                or any(slot not in self.slots for slot in slots)):
            raise ValueError("Choose the required number of distinct available slots")
        return b"".join(pack("=BBB", slot.controller, slot.location, slot.sequence)
                        for slot in slots)


@dataclass(frozen=True)
class OrderingPrompt(DecisionPrompt):
    cards: tuple[CardCandidate, ...]

    def encode(self, order: tuple[int, ...] | None) -> bytes:
        if order is None:
            return b"\xff"
        if len(order) != len(self.cards) or len(order) > 128:
            raise ValueError("Ordering must contain every candidate")
        _validate_indices(order, len(self.cards))
        ranks = bytearray(len(order))
        for rank, index in enumerate(order):
            ranks[index] = rank
        return bytes(ranks)


def _ref(controller: int, location: int, sequence: int, position: int | None = None) -> CardRef:
    loc = Location(location)
    if loc & Location.OVERLAY:
        return CardRef(controller, loc, sequence, overlay_sequence=position)
    return CardRef(controller, loc, sequence, None if position is None else Position(position))


def _card(reader: _Reader, layout: str) -> CardCandidate:
    code, *address = reader.read("I" + layout)
    return CardCandidate(code or None, _ref(*address))


def _chain(reader: _Reader) -> ChainLink:
    card = _card(reader, "BBII")
    controller, location, sequence, description = reader.read("BBIQ")
    return ChainLink(card, _ref(controller, location, sequence), description)


def _menu(reader: _Reader, message: Message, seat: int) -> ChoicePrompt:
    idle = message == Message.SELECT_IDLECMD
    groups = (
        ("summon", "BBI"), ("special_summon", "BBI"), ("reposition", "BBB"),
        ("set_monster", "BBI"), ("set_spell_trap", "BBI"), ("activate", "BBI"),
    ) if idle else (("activate", "BBI"), ("attack", "BBB"))
    actions = []
    for command, (kind, layout) in enumerate(groups):
        count, = reader.read("I")
        for index in range(count):
            card = _card(reader, layout)
            value = command | (index << 16)
            if kind == "activate":
                desc, mode = reader.read("QB")
                actions.append(ActionCandidate(kind, value, card, desc, mode))
            elif kind == "attack":
                direct, = reader.read("B")
                actions.append(ActionCandidate(kind, value, card, direct_attack=bool(direct)))
            else:
                actions.append(ActionCandidate(kind, value, card))
    phase_commands = (
        ("battle_phase", 6), ("end_phase", 7), ("shuffle_hand", 8),
    ) if idle else (("main_phase_2", 2), ("end_phase", 3))
    for kind, value in phase_commands:
        allowed, = reader.read("B")
        if allowed:
            actions.append(ActionCandidate(kind, value))
    return ChoicePrompt(message, seat, tuple(actions))


_PROMPTS = {
    Message.SELECT_IDLECMD, Message.SELECT_BATTLECMD, Message.SELECT_CHAIN,
    Message.SELECT_EFFECTYN, Message.SELECT_YESNO, Message.SELECT_OPTION,
    Message.SELECT_POSITION, Message.SELECT_CARD, Message.SELECT_PLACE,
    Message.SELECT_DISFIELD, Message.SORT_CARD, Message.SORT_CHAIN,
    Message.SELECT_TRIBUTE, Message.SELECT_UNSELECT_CARD,
}


def _prompt(reader: _Reader, message: Message) -> DecisionPrompt:
    seat, = reader.read("B")
    if seat not in (0, 1):
        raise ProtocolError(f"Invalid decision seat {seat}")
    if message in (Message.SELECT_IDLECMD, Message.SELECT_BATTLECMD):
        return _menu(reader, message, seat)
    if message == Message.SELECT_CHAIN:
        special, forced, timing, opponent_timing, count = reader.read("BBIII")
        actions = []
        for index in range(count):
            card = _card(reader, "BBII")
            desc, mode = reader.read("QB")
            actions.append(ActionCandidate("activate", index, card, desc, mode))
        if not forced:
            actions.append(ActionCandidate("pass", -1))
        return ChoicePrompt(message, seat, tuple(actions), (timing, opponent_timing), special)
    if message in (Message.SELECT_EFFECTYN, Message.SELECT_YESNO):
        card = _card(reader, "BBII") if message == Message.SELECT_EFFECTYN else None
        desc, = reader.read("Q")
        return ChoicePrompt(message, seat, (
            ActionCandidate("yes", 1, card, desc), ActionCandidate("no", 0, card, desc),
        ))
    if message == Message.SELECT_OPTION:
        count, = reader.read("B")
        return ChoicePrompt(message, seat, tuple(
            ActionCandidate("option", index, description=reader.read("Q")[0])
            for index in range(count)
        ))
    if message == Message.SELECT_POSITION:
        code, mask = reader.read("IB")
        return ChoicePrompt(message, seat, tuple(
            ActionCandidate("position", value) for value in (1, 2, 4, 8) if mask & value
        ), code=code or None)
    if message == Message.SELECT_CARD:
        cancelable, minimum, maximum, count = reader.read("BIII")
        return SelectionPrompt(message, seat, tuple(_card(reader, "BBII") for _ in range(count)),
                               minimum, maximum, bool(cancelable))
    if message == Message.SELECT_TRIBUTE:
        cancelable, minimum, maximum, count = reader.read("BIII")
        cards, values = [], []
        for _ in range(count):
            cards.append(_card(reader, "BBI"))
            values.append(reader.read("B")[0])
        return TributePrompt(message, seat, tuple(cards), minimum, maximum,
                             bool(cancelable), tuple(values))
    if message == Message.SELECT_UNSELECT_CARD:
        finishable, cancelable, minimum, maximum = reader.read("BBII")
        actions = []
        for kind in ("select", "unselect"):
            count, = reader.read("I")
            for _ in range(count):
                actions.append(ActionCandidate(kind, len(actions), _card(reader, "BBII")))
        # A single wire response ends this selection. OCGCore determines its meaning.
        if finishable or cancelable:
            actions.append(ActionCandidate("finish" if finishable else "cancel", -1))
        return IncrementalSelectionPrompt(
            message, seat, tuple(actions), minimum=minimum, maximum=maximum,
            finishable=bool(finishable), cancelable=bool(cancelable),
        )
    if message in (Message.SELECT_PLACE, Message.SELECT_DISFIELD):
        count, mask = reader.read("BI")
        slots = tuple(
            CardRef(controller, location, seq)
            for controller, base in ((seat, 0), (1 - seat, 16))
            for location, shift, size in ((Location.MZONE, 0, 7), (Location.SZONE, 8, 8))
            for seq in range(size) if not mask & (1 << (base + shift + seq))
        )
        return PlacementPrompt(message, seat, count, mask, slots)
    count, = reader.read("I")
    return OrderingPrompt(message, seat, tuple(_card(reader, "BII") for _ in range(count)))


_EMPTY_EVENTS = {
    Message.RETRY, Message.SUMMONED, Message.SPSUMMONED, Message.FLIPSUMMONED,
    Message.CHAIN_END, Message.ATTACK_DISABLED, Message.DAMAGE_STEP_START, Message.DAMAGE_STEP_END,
}
_CARD_EVENTS = {Message.SET, Message.SUMMONING, Message.SPSUMMONING, Message.FLIPSUMMONING}
_INDEX_EVENTS = {
    Message.CHAINED, Message.CHAIN_SOLVING, Message.CHAIN_SOLVED,
    Message.CHAIN_NEGATED, Message.CHAIN_DISABLED,
}
_LP_EVENTS = {Message.DAMAGE, Message.RECOVER, Message.LPUPDATE, Message.PAY_LPCOST}


def _event(reader: _Reader, message: Message) -> Event:
    if message in _EMPTY_EVENTS:
        return Event(message)
    if message == Message.HINT:
        hint, seat, value = reader.read("BBQ")
        return Event(message, seat, value, hint_type=hint)
    if message == Message.WIN:
        winner, reason = reader.read("BB")
        if winner not in (0, 1, 2):
            raise ProtocolError(f"Unexpected winner seat {winner}")
        return Event(message, result=DuelResult(None if winner == 2 else winner, reason))
    if message in (Message.NEW_TURN, Message.SHUFFLE_DECK):
        return Event(message, seat=reader.read("B")[0])
    if message == Message.NEW_PHASE:
        return Event(message, value=reader.read("H")[0])
    if message == Message.DRAW:
        seat, count = reader.read("BI")
        return Event(message, seat, draws=tuple(
            (code or None, Position(pos)) for code, pos in (reader.read("II") for _ in range(count))
        ))
    if message == Message.CONFIRM_CARDS:
        seat, count = reader.read("BI")
        return Event(message, seat, cards=tuple(_card(reader, "BBI") for _ in range(count)))
    if message == Message.SHUFFLE_HAND:
        seat, count = reader.read("BI")
        return Event(message, seat, cards=tuple(
            CardCandidate(reader.read("I")[0] or None, CardRef(seat, Location.HAND, index))
            for index in range(count)
        ))
    if message == Message.CARD_HINT:
        ref = _ref(*reader.read("BBII"))
        hint, value = reader.read("BQ")
        return Event(message, value=value, hint_type=hint, locations=(ref,))
    if message in _LP_EVENTS:
        seat, value = reader.read("BI")
        return Event(message, seat, value)
    if message in _CARD_EVENTS:
        return Event(message, cards=(_card(reader, "BBII"),))
    if message == Message.MOVE:
        source = _card(reader, "BBII")
        target = _ref(*reader.read("BBII"))
        return Event(message, value=reader.read("I")[0], cards=(source,),
                     locations=(source.ref, target))
    if message == Message.POS_CHANGE:
        code, controller, location, sequence, before, after = reader.read("IBBBBB")
        source = _ref(controller, location, sequence, before)
        target = _ref(controller, location, sequence, after)
        return Event(message, cards=(CardCandidate(code or None, source),), locations=(source, target))
    if message == Message.CHAINING:
        chain = _chain(reader)
        return Event(message, value=reader.read("I")[0], chain=chain)
    if message in _INDEX_EVENTS:
        return Event(message, value=reader.read("B")[0])
    if message == Message.BECOME_TARGET:
        count, = reader.read("I")
        return Event(message, locations=tuple(_ref(*reader.read("BBII")) for _ in range(count)))
    if message == Message.ATTACK:
        return Event(message, locations=tuple(_ref(*reader.read("BBII")) for _ in range(2)))
    if message == Message.BATTLE:
        participants = []
        for _ in range(2):
            ref = _ref(*reader.read("BBII"))
            atk, defense, destroyed = reader.read("iiB")
            if ref.location:
                participants.append(BattleParticipant(ref, atk, defense, bool(destroyed)))
        return Event(message, battle=tuple(participants))
    raise UnsupportedMessage(message)


def decode_messages(data: bytes) -> tuple[Event | DecisionPrompt, ...]:
    """Decode framed messages. A malformed or unsupported frame raises."""
    stream = _Reader(data)
    decoded = []
    while stream.offset < len(data):
        size, = stream.read("I")
        reader = _Reader(stream.take(size))
        message_id, = reader.read("B")
        try:
            message = Message(message_id)
        except ValueError as error:
            raise UnsupportedMessage(message_id) from error
        decoded.append(_prompt(reader, message) if message in _PROMPTS else _event(reader, message))
        reader.finish()
    return tuple(decoded)
