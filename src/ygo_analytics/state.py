"""Privileged query snapshots and conservative seat-visible observations."""

from dataclasses import dataclass, replace

from .duel import Duel, DuelState, DuelStep
from .native import Location, Position, QueryFlag, QueryInfo
from .protocol import (
    CardCandidate, CardRef, ChainLink, ChoicePrompt, DecisionPrompt, DuelResult, Event, Message,
    OrderingPrompt, Phase, SelectionPrompt,
    ProtocolError, _Reader, _chain, _ref, decode_messages,
)

_PILES = (Location.DECK, Location.HAND, Location.GRAVE, Location.REMOVED, Location.EXTRA)
_QUERY_LAYOUTS = {
    QueryFlag.CODE: ("I", "code"),
    QueryFlag.POSITION: ("I", "position"),
    QueryFlag.OWNER: ("B", "owner"),
    QueryFlag.IS_PUBLIC: ("B", "public"),
    QueryFlag.IS_HIDDEN: ("B", "hidden"),
    QueryFlag.ATTACK: ("i", "attack"),
    QueryFlag.DEFENSE: ("i", "defense"),
    QueryFlag.TYPE: ("I", "type"),
    QueryFlag.LEVEL: ("I", "level"),
    QueryFlag.RANK: ("I", "rank"),
}
_FLAGS = sum(_QUERY_LAYOUTS) | QueryFlag.LINK | QueryFlag.TARGET_CARD | QueryFlag.OVERLAY_CARD


@dataclass(frozen=True)
class CardInstance:
    ref: CardRef
    code: int | None = None
    owner: int | None = None
    public: bool | None = None
    hidden: bool | None = None
    attack: int | None = None
    defense: int | None = None
    type: int | None = None
    level: int | None = None
    rank: int | None = None
    link: tuple[int, int] | None = None
    targets: tuple[CardRef, ...] | None = None
    materials: tuple[int | None, ...] | None = None


@dataclass(frozen=True)
class Zone:
    location: Location
    count: int
    cards: tuple[CardInstance, ...]


@dataclass(frozen=True)
class PlayerState:
    seat: int
    life_points: int
    faceup_extra_count: int
    zones: tuple[Zone, ...]

    def zone(self, location: Location) -> Zone:
        return next(zone for zone in self.zones if zone.location == location)


@dataclass(frozen=True)
class GameState:
    """Privileged state, including hidden cards and deck order."""

    turn: int
    turn_player: int | None
    phase: Phase | None
    players: tuple[PlayerState, ...]
    rule_flags_low32: int
    chain: tuple[ChainLink, ...]
    prompt: DecisionPrompt | None
    result: DuelResult | None
    lifecycle: DuelState


@dataclass(frozen=True)
class Observation:
    """Seat view without privileged event or query buffers."""

    seat: int
    turn: int
    turn_player: int | None
    phase: Phase | None
    players: tuple[PlayerState, ...]
    prompt: DecisionPrompt | None
    result: DuelResult | None
    lifecycle: DuelState


def _query_card(reader: _Reader, ref: CardRef, size: int) -> CardInstance:
    fields = {}
    while True:
        token = _Reader(reader.take(size))
        flag = QueryFlag(token.read("I")[0])
        if flag == QueryFlag.END:
            token.finish()
            break
        if flag in _QUERY_LAYOUTS:
            layout, name = _QUERY_LAYOUTS[flag]
            fields[name], = token.read(layout)
        elif flag == QueryFlag.LINK:
            fields["link"] = token.read("II")
        elif flag == QueryFlag.TARGET_CARD:
            count, = token.read("I")
            fields["targets"] = tuple(_ref(*token.read("BBII")) for _ in range(count))
        elif flag == QueryFlag.OVERLAY_CARD:
            count, = token.read("I")
            fields["materials"] = tuple(token.read("I")[0] or None for _ in range(count))
        else:
            raise ProtocolError(f"Unsupported OCGCore query token {int(flag):#x}")
        token.finish()
        size, = reader.read("H")

    position = fields.pop("position", None)
    if position is not None:
        if ref.location & Location.OVERLAY:
            ref = replace(ref, overlay_sequence=position)
        else:
            ref = replace(ref, position=Position(position))
    for flag in ("public", "hidden"):
        if flag in fields:
            fields[flag] = bool(fields[flag])
    if fields.get("code") == 0:
        fields["code"] = None
    return CardInstance(ref, **fields)


def decode_card_query(data: bytes, ref: CardRef) -> CardInstance | None:
    """Decode one native card query at its supplied address."""
    if not data:
        return None
    reader = _Reader(data)
    size, = reader.read("H")
    card = _query_card(reader, ref, size)
    reader.finish()
    return card


def decode_zone_query(data: bytes, seat: int, location: Location) -> Zone:
    """Decode a native location query preserving empty slot positions."""
    reader = _Reader(data)
    length, = reader.read("I")
    if length != len(data) - 4:
        raise ProtocolError("Invalid OCGCore zone query length")
    cards = []
    sequence = 0
    while reader.offset < len(data):
        size, = reader.read("H")
        if size:
            cards.append(_query_card(reader, CardRef(seat, location, sequence), size))
        sequence += 1
    return Zone(location, len(cards), tuple(cards))


def _field_query(data: bytes) -> tuple[int, tuple[PlayerState, ...], tuple[ChainLink, ...]]:
    reader = _Reader(data)
    flags, = reader.read("I")
    players = []
    for seat in (0, 1):
        life, = reader.read("i")
        zones = []
        for location, limit in ((Location.MZONE, 7), (Location.SZONE, 8)):
            occupied = []
            for sequence in range(limit):
                present, = reader.read("B")
                if present:
                    position, _material_count = reader.read("BI")
                    occupied.append(CardInstance(CardRef(seat, location, sequence, Position(position))))
            zones.append(Zone(location, len(occupied), tuple(occupied)))
        *counts, extra_faceup = reader.read("IIIIII")
        zones.extend(Zone(location, count, ()) for location, count in zip(_PILES, counts))
        players.append(PlayerState(seat, life, extra_faceup, tuple(zones)))
    count, = reader.read("I")
    chain = tuple(_chain(reader) for _ in range(count))
    reader.finish()
    return flags, tuple(players), chain


def _visible_card(card: CardInstance, seat: int) -> CardInstance:
    ref = card.ref
    opponent = ref.controller != seat
    private_zone = ref.location in (Location.HAND, Location.EXTRA)
    pile_position = ref.position is not None and bool(ref.position & Position.FACEUP)
    public = card.public is True
    if opponent and (card.hidden or (not public if private_zone else not (public or pile_position))):
        return CardInstance(replace(ref, position=None) if private_zone else ref)
    # Relationships and material identities can reference cards not visible to this seat.
    return replace(card, targets=None, materials=None)


def _visible_prompt(prompt: DecisionPrompt | None, seat: int) -> DecisionPrompt | None:
    if prompt is None or prompt.seat != seat:
        return None
    if isinstance(prompt, (SelectionPrompt, OrderingPrompt)):
        return replace(prompt, cards=tuple(
            card if card.ref.controller == seat else CardCandidate(None, card.ref)
            for card in prompt.cards
        ))
    if isinstance(prompt, ChoicePrompt):
        return replace(prompt, actions=tuple(
            replace(action, card=CardCandidate(None, action.card.ref), description=None)
            if action.card is not None and action.card.ref.controller != seat else action
            for action in prompt.actions
        ))
    return prompt


def observe(state: GameState, seat: int) -> Observation:
    """Project a snapshot for one seat. Deck order and other-seat prompts are excluded."""
    if seat not in (0, 1):
        raise ValueError("Seat must be 0 or 1")
    players = tuple(replace(player, zones=tuple(
        replace(zone, cards=() if zone.location == Location.DECK else tuple(
            _visible_card(card, seat) for card in zone.cards
        ))
        for zone in player.zones
    )) for player in state.players)
    prompt = _visible_prompt(state.prompt, seat)
    return Observation(seat, state.turn, state.turn_player, state.phase, players, prompt,
                       state.result, state.lifecycle)


class Gameplay:
    """Decode steps and query state for an existing Duel.

    This interface is privileged. Pass only observe(seat) to that seat's consumer.
    """

    def __init__(self, duel: Duel):
        self.duel = duel
        self._turn = 0
        self._turn_player = None
        self._phase = None
        self._result = None
        self._prompt = None
        self._submitted_prompt = None
        self._error = None
        self._last_step = None

    def _check(self) -> None:
        if self._error is not None:
            raise ProtocolError("Gameplay stopped after a protocol error") from self._error

    def process(self) -> tuple[Event | DecisionPrompt, ...]:
        self._check()
        self._last_step = None
        step = self._last_step = self.duel.process()
        try:
            decoded = decode_messages(step.messages)
            prompts = [item for item in decoded if isinstance(item, DecisionPrompt)]
            if len(prompts) > 1:
                raise ProtocolError("Multiple decisions in an OCGCore step")
            prompt = prompts[0] if prompts else None
            for event in (item for item in decoded if isinstance(item, Event)):
                if event.message == Message.NEW_TURN:
                    self._turn += 1
                    self._turn_player = event.seat
                    self._phase = None
                elif event.message == Message.NEW_PHASE:
                    self._phase = Phase(event.value)
                elif event.message == Message.WIN:
                    self._result = event.result
                elif event.message == Message.RETRY and prompt is None:
                    prompt = self._submitted_prompt
            awaiting = self.duel.state is DuelState.AWAITING_RESPONSE
            if awaiting != (prompt is not None):
                raise ProtocolError("Engine status and decoded decision disagree")
            self._prompt = prompt
            self._submitted_prompt = None
        except ValueError as error:
            self._error = error
            raise
        return decoded

    @property
    def last_step(self) -> DuelStep | None:
        """Last raw engine step, available even if decoding failed."""
        return self._last_step

    @property
    def result(self) -> DuelResult | None:
        self._check()
        return self._result

    @property
    def prompt(self) -> DecisionPrompt | None:
        self._check()
        return self._prompt

    def set_response(self, response: bytes) -> None:
        """Submit bytes encoded by the current decision prompt."""
        self._check()
        if self._prompt is None:
            raise ProtocolError("No decoded decision is pending")
        self.duel.set_response(response)
        self._submitted_prompt, self._prompt = self._prompt, None

    def snapshot(self) -> GameState:
        self._check()
        flags, players, chain = _field_query(self.duel.query_field())
        players = tuple(replace(player, zones=tuple(
            decode_zone_query(
                self.duel.query_location(QueryInfo(_FLAGS, player.seat, zone.location)),
                player.seat, zone.location,
            )
            for zone in player.zones
        )) for player in players)
        return GameState(self._turn, self._turn_player, self._phase, players, flags, chain,
                         self._prompt, self._result, self.duel.state)

    def observe(self, seat: int) -> Observation:
        return observe(self.snapshot(), seat)
