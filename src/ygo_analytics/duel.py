"""Lifecycle for a local duel backed by the pinned OCGCore runtime."""

from collections.abc import Callable
from contextlib import ExitStack, closing
from dataclasses import dataclass
from enum import Enum
from struct import Struct
from typing import TypeVar

from .cards import CardDatabase
from .decks import Deck, insert_deck
from .native import DuelStatus, LogType, NativeCore, NativeError, NewCardInfo, Player, QueryInfo
from .runtime import RuntimePaths
from .scripts import ScriptResolver

# DUEL_MODE_MR5 and MSG_WIN from the pinned ocgapi_constants.h.
MASTER_RULE_5 = 0x800 | 0x2000 | 0x4000 | 0x8000 | 0x20000
_MSG_WIN = 5
_MESSAGE_LENGTH = Struct("=I")
_T = TypeVar("_T")


class DuelState(Enum):
    READY = "ready"
    RUNNING = "running"
    AWAITING_RESPONSE = "awaiting_response"
    ENDED = "ended"
    FAILED = "failed"
    CLOSED = "closed"


@dataclass(frozen=True)
class PlayerConfig:
    starting_lp: int = 8000
    starting_draw_count: int = 5
    draw_count_per_turn: int = 1

    def __post_init__(self) -> None:
        values = (self.starting_lp, self.starting_draw_count, self.draw_count_per_turn)
        # OCG_Player uses uint32_t, but the engine stores these fields as int32_t.
        if any(type(value) is not int or not 0 <= value <= 0x7FFFFFFF for value in values):
            raise ValueError("Player settings must fit a nonnegative int32")
        if self.starting_lp == 0:
            raise ValueError("Starting LP must be positive")

    def _native(self) -> Player:
        return Player(self.starting_lp, self.starting_draw_count, self.draw_count_per_turn)


@dataclass(frozen=True)
class DuelConfig:
    seed: tuple[int, int, int, int]
    team1: PlayerConfig = PlayerConfig()
    team2: PlayerConfig = PlayerConfig()
    flags: int = MASTER_RULE_5

    def __post_init__(self) -> None:
        seed = tuple(self.seed)
        if len(seed) != 4 or any(type(word) is not int or not 0 <= word < 2**64 for word in seed):
            raise ValueError("Seed must contain four uint64 words")
        if not any(seed):
            raise ValueError("OCGCore requires a nonzero RNG seed")
        if type(self.flags) is not int or not 0 <= self.flags < 2**64:
            raise ValueError("Duel flags must fit uint64")
        object.__setattr__(self, "seed", seed)


@dataclass(frozen=True)
class DuelStep:
    """The original engine status and a copy of its framed message buffer."""

    status: DuelStatus
    messages: bytes


def _has_win(messages: bytes) -> bool:
    offset = 0
    has_win = False
    while offset < len(messages):
        if len(messages) - offset < _MESSAGE_LENGTH.size:
            raise NativeError("Truncated OCGCore message length")
        size, = _MESSAGE_LENGTH.unpack_from(messages, offset)
        body = offset + _MESSAGE_LENGTH.size
        offset = body + size
        if size == 0 or offset > len(messages):
            raise NativeError("Invalid OCGCore message size")
        has_win |= messages[body] == _MSG_WIN
    return has_win


def _raise_engine_error(kind: LogType, message: bytes) -> None:
    if kind == LogType.ERROR:
        raise NativeError(message.decode("utf-8", errors="replace"))


class Duel:
    """Own a native duel and its resource connection on the creating thread."""

    def __init__(self, runtime: RuntimePaths, config: DuelConfig):
        self.config = config
        self._state = DuelState.READY
        self._closed = False
        core = NativeCore(runtime.load_library())
        scripts = ScriptResolver(runtime.scripts)
        with ExitStack() as resources:
            connection = resources.enter_context(closing(runtime.open_database()))
            cards = CardDatabase(connection)
            self._native = resources.enter_context(closing(core.create_duel(
                seed=config.seed,
                team1=config.team1._native(),
                team2=config.team2._native(),
                flags=config.flags,
                card_reader=cards.read_card,
                script_reader=scripts.read_script,
                log_handler=_raise_engine_error,
            )))
            scripts.load_globals(self._native)
            self._resources = resources.pop_all()

    @property
    def state(self) -> DuelState:
        return self._state

    @property
    def closed(self) -> bool:
        return self._closed

    def __enter__(self) -> "Duel":
        self._require_open()
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def close(self) -> None:
        """Destroy the native duel before closing its database connection."""
        if self._closed:
            return
        self._closed = True
        if self._state not in (DuelState.ENDED, DuelState.FAILED):
            self._state = DuelState.CLOSED
        try:
            self._resources.close()
        except BaseException:
            self._state = DuelState.FAILED
            raise

    def _require_open(self) -> None:
        if self._closed:
            raise NativeError("Duel is closed")

    def _require(self, state: DuelState) -> None:
        self._require_open()
        if self._state is not state:
            raise NativeError(f"Duel is {self._state.value}; expected {state.value}")

    def _call(self, operation: Callable[..., _T], *args, **kwargs) -> _T:
        try:
            return operation(*args, **kwargs)
        except NativeError:
            self._fail()
            raise

    def _fail(self) -> None:
        self._state = DuelState.FAILED
        self.close()

    def add_deck(self, deck: Deck, *, team: int) -> None:
        """Insert a team's Main and Extra Deck before starting."""
        self._require(DuelState.READY)
        self._call(insert_deck, self._native, deck, team=team)

    def new_card(self, info: NewCardInfo) -> None:
        self._require(DuelState.READY)
        self._call(self._native.new_card, info)

    def start(self) -> None:
        self._require(DuelState.READY)
        self._call(self._native.start)
        self._state = DuelState.RUNNING

    def process(self) -> DuelStep:
        """Run one native step and return its unmodified message buffer."""
        self._require(DuelState.RUNNING)
        try:
            status = self._native.process()
            messages = self._native.get_message()
            won = _has_win(messages)
        except (NativeError, ValueError):
            self._fail()
            raise
        if status == DuelStatus.END or won:
            self._state = DuelState.ENDED
        elif status == DuelStatus.AWAITING:
            self._state = DuelState.AWAITING_RESPONSE
        return DuelStep(status, messages)

    def set_response(self, response: bytes) -> None:
        """Submit an upstream-encoded response for the pending engine prompt."""
        self._require(DuelState.AWAITING_RESPONSE)
        self._call(self._native.set_response, response)
        self._state = DuelState.RUNNING

    def query_count(self, team: int, location: int) -> int:
        self._require_open()
        return self._call(self._native.query_count, team, location)

    def query(self, info: QueryInfo) -> bytes:
        self._require_open()
        return self._call(self._native.query, info)

    def query_location(self, info: QueryInfo) -> bytes:
        self._require_open()
        return self._call(self._native.query_location, info)

    def query_field(self) -> bytes:
        self._require_open()
        return self._call(self._native.query_field)
