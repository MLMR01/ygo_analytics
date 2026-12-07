"""Low-level bindings to the pinned OCGCore C API."""

import ctypes as C
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock

from . import _abi
from ._abi import DuelStatus, Location, LogType, NewCardInfo, Player, Position, QueryFlag, QueryInfo

__all__ = [
    "CallbackError", "CardData", "DuelStatus", "Location", "LogType",
    "NativeCore", "NativeDuel", "NativeError", "NewCardInfo", "Player",
    "Position", "QueryFlag", "QueryInfo",
]


class NativeError(RuntimeError):
    """The native API could not perform an operation."""


class CallbackError(NativeError):
    """A Python callback failed during a native call."""


@dataclass(frozen=True)
class CardData:
    """Card data supplied by a reader, with setcodes in Python-owned storage."""

    alias: int = 0
    setcodes: tuple[int, ...] = ()
    type: int = 0
    level: int = 0
    attribute: int = 0
    race: int = 0
    attack: int = 0
    defense: int = 0
    lscale: int = 0
    rscale: int = 0
    link_marker: int = 0


def _length(data: bytes) -> int:
    if not isinstance(data, bytes):
        raise TypeError("Native buffers must be bytes")
    if len(data) > 0xFFFFFFFF:
        raise ValueError("Native buffer length exceeds uint32_t")
    return len(data)


def _script_args(name: bytes, script: bytes) -> tuple[bytes, int, bytes]:
    if not isinstance(name, bytes) or not name or b"\0" in name:
        raise ValueError("Script name must be nonempty bytes without NUL")
    return script, _length(script), name


class _CallbackState:
    def __init__(self):
        self.error: BaseException | None = None
        self.setcodes: dict[int, C.Array] = {}

    def check(self, operation: str) -> None:
        if self.error is not None:
            error, self.error = self.error, None
            raise CallbackError(f"Python callback failed during {operation}") from error


class _Callbacks:
    def __init__(self, library, card_reader, script_reader, log_handler):
        self.state = state = _CallbackState()

        @_abi.DataReader
        def read_card(_payload, code, out):
            if state.error is not None:
                return
            try:
                card = card_reader(code)
                if not isinstance(card, CardData):
                    raise TypeError("Card reader must return CardData")
                fields = vars(card).copy()
                codes = fields.pop("setcodes")
                data = _abi.CardDataABI(code=code, **fields)
                if codes:
                    if any(not 0 < code <= 0xFFFF for code in codes):
                        raise ValueError("Setcodes must be nonzero uint16_t values")
                    storage = (C.c_uint16 * (len(codes) + 1))(*codes, 0)
                    state.setcodes[C.addressof(out.contents)] = storage
                    data.setcodes = storage
                out[0] = data
            except BaseException as error:
                state.error = error

        @_abi.DataReaderDone
        def done(_payload, out):
            # OCGCore has copied the data and the terminated setcode array.
            state.setcodes.pop(C.addressof(out.contents), None)

        @_abi.ScriptReader
        def read_script(_payload, handle, name):
            if state.error is not None:
                return 0
            try:
                script = script_reader(name)
                if script is None:
                    return 0
                return library.OCG_LoadScript(handle, *_script_args(name, script))
            except BaseException as error:
                if state.error is None:
                    state.error = error
                return 0

        @_abi.LogHandler
        def log(_payload, message, kind):
            if state.error is not None:
                return
            try:
                log_handler(LogType(kind), message)
            except BaseException as error:
                state.error = error

        self.read_card = read_card
        self.done = done
        self.read_script = read_script
        self.log = log if log_handler is not None else _abi.LogHandler()


class NativeCore:
    """Bind the shared library returned by RuntimePaths.load_library()."""

    def __init__(self, library: C.CDLL):
        self._library = library
        self._bind("OCG_GetVersion", *_abi.SIGNATURES["OCG_GetVersion"])
        version = self.version()
        if version != _abi.VERSION:
            raise NativeError(f"OCGCore version {version} does not match {_abi.VERSION}")
        for name, signature in _abi.SIGNATURES.items():
            if name != "OCG_GetVersion":
                self._bind(name, *signature)

    def _bind(self, name, restype, *argtypes):
        try:
            function = getattr(self._library, name)
        except AttributeError as error:
            raise NativeError(f"Missing OCGCore export {name}") from error
        function.restype = restype
        function.argtypes = argtypes

    def version(self) -> tuple[int, int]:
        major, minor = C.c_int(), C.c_int()
        self._library.OCG_GetVersion(C.byref(major), C.byref(minor))
        return major.value, minor.value

    def create_duel(
        self,
        *,
        seed: tuple[int, int, int, int],
        team1: Player,
        team2: Player,
        card_reader: Callable[[int], CardData],
        script_reader: Callable[[bytes], bytes | None],
        flags: int = 0,
        log_handler: Callable[[LogType, bytes], None] | None = None,
        enable_unsafe_libraries: bool = False,
    ) -> "NativeDuel":
        """Create an owned handle using Python-supplied readers.

        The script reader returns source bytes or None for an unavailable script.
        Callbacks run synchronously and may not call back into their own duel.
        """
        if len(seed) != 4 or any(not 0 <= word <= 0xFFFFFFFFFFFFFFFF for word in seed):
            raise ValueError("Seed must contain four uint64_t values")
        if not 0 <= flags <= 0xFFFFFFFFFFFFFFFF:
            raise ValueError("Duel flags must fit uint64_t")
        if not callable(card_reader) or not callable(script_reader):
            raise TypeError("Card and script readers must be callable")
        if log_handler is not None and not callable(log_handler):
            raise TypeError("Log handler must be callable or None")

        callbacks = _Callbacks(self._library, card_reader, script_reader, log_handler)
        options = _abi.DuelOptions(
            seed=(C.c_uint64 * 4)(*seed),
            flags=flags,
            team1=team1,
            team2=team2,
            cardReader=callbacks.read_card,
            scriptReader=callbacks.read_script,
            logHandler=callbacks.log,
            cardReaderDone=callbacks.done,
            enableUnsafeLibraries=enable_unsafe_libraries,
        )
        return NativeDuel(self._library, options, callbacks)


class NativeDuel:
    """An owned handle for raw calls in upstream API order. Release with close()."""

    def __init__(self, library: C.CDLL, options: _abi.DuelOptions, callbacks: _Callbacks):
        self._library = library
        self._callbacks = callbacks
        self._lock = RLock()
        self._active = False
        self._failed = False
        self._handle = C.c_void_p()
        try:
            status = library.OCG_CreateDuel(C.byref(self._handle), C.byref(options))
            callbacks.state.check("OCG_CreateDuel")
            if status:
                try:
                    status = _abi.CreationStatus(status).name
                except ValueError:
                    pass
                raise NativeError(f"OCG_CreateDuel failed with status {status}")
            if not self._handle:
                raise NativeError("OCG_CreateDuel returned a NULL handle")
        except BaseException:
            self.close()
            raise

    def __copy__(self):
        raise TypeError("A native duel cannot be copied")

    def __del__(self):
        if getattr(self, "_handle", None):
            self.close()

    def close(self) -> None:
        """Destroy the handle once, keeping callbacks alive through destruction."""
        with self._lock:
            if self._active:
                raise NativeError("Cannot close a duel from its callback")
            if not self._handle:
                self._callbacks = None
                return
            handle, self._handle = self._handle, C.c_void_p()
            callbacks, self._callbacks = self._callbacks, None
            self._active = True
            try:
                self._library.OCG_DestroyDuel(handle)
                callbacks.state.check("OCG_DestroyDuel")
            finally:
                self._active = False

    def _call(self, name, *args, buffer=False):
        with self._lock:
            if not self._handle:
                raise NativeError("Native duel is closed")
            if self._failed:
                raise NativeError("Native duel failed in a callback and must be closed")
            if self._active:
                raise NativeError("Cannot reenter a duel from its callback")
            self._active = True
            try:
                function = getattr(self._library, name)
                if buffer:
                    length = C.c_uint32()
                    address = function(self._handle, C.byref(length), *args)
                    if length.value and not address:
                        raise NativeError(f"{name} returned a NULL buffer with nonzero length")
                    result = C.string_at(address, length.value) if length.value else b""
                else:
                    result = function(self._handle, *args)
                self._callbacks.state.check(name)
                return result
            except CallbackError:
                self._failed = True
                raise
            finally:
                self._active = False

    def new_card(self, info: NewCardInfo) -> None:
        if not isinstance(info, NewCardInfo):
            raise TypeError("Expected NewCardInfo")
        info = NewCardInfo.from_buffer_copy(info)
        if info.team > 1 or info.con > 1:
            raise ValueError("Card team and controller must be 0 or 1")
        if info.loc not in (
            Location.DECK, Location.HAND, Location.MZONE, Location.SZONE,
            Location.GRAVE, Location.REMOVED, Location.EXTRA,
        ):
            raise ValueError("Card insertion requires a single base location")
        # Native zone checks shift and index by sequence without bounds checking.
        if (info.loc == Location.MZONE and info.seq >= 7
                or info.loc == Location.SZONE and info.seq >= 8):
            raise ValueError("Card sequence is outside its zone")
        self._call("OCG_DuelNewCard", C.byref(info))

    def start(self) -> None:
        self._call("OCG_StartDuel")

    def process(self) -> DuelStatus:
        return DuelStatus(self._call("OCG_DuelProcess"))

    def get_message(self) -> bytes:
        return self._call("OCG_DuelGetMessage", buffer=True)

    def set_response(self, response: bytes) -> None:
        self._call("OCG_DuelSetResponse", response, _length(response))

    def load_script(self, name: bytes, script: bytes) -> bool:
        return bool(self._call("OCG_LoadScript", *_script_args(name, script)))

    def query_count(self, team: int, location: int) -> int:
        if team not in (0, 1) or not 0 <= location <= 0xFFFFFFFF:
            raise ValueError("Query requires team 0 or 1 and a uint32_t location")
        return self._call("OCG_DuelQueryCount", team, location)

    def query(self, info: QueryInfo) -> bytes:
        if not isinstance(info, QueryInfo):
            raise TypeError("Expected QueryInfo")
        info = QueryInfo.from_buffer_copy(info)
        if info.con > 1:
            raise ValueError("Query controller must be 0 or 1")
        return self._call("OCG_DuelQuery", C.byref(info), buffer=True)

    def query_location(self, info: QueryInfo) -> bytes:
        return self._call("OCG_DuelQueryLocation", C.byref(info), buffer=True)

    def query_field(self) -> bytes:
        return self._call("OCG_DuelQueryField", buffer=True)
