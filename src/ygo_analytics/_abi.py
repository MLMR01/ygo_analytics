"""ctypes declarations for the OCGCore 11.0 headers in the upstream lock."""

import ctypes as C
from enum import IntEnum, IntFlag

VERSION = (11, 0)


class CreationStatus(IntEnum):
    SUCCESS = 0
    NO_OUTPUT = 1
    NOT_CREATED = 2
    NULL_DATA_READER = 3
    NULL_SCRIPT_READER = 4
    INCOMPATIBLE_LUA_API = 5
    NULL_RNG_SEED = 6


class DuelStatus(IntEnum):
    END = 0
    AWAITING = 1
    CONTINUE = 2


class LogType(IntEnum):
    ERROR = 0
    FROM_SCRIPT = 1
    FOR_DEBUG = 2
    UNDEFINED = 3


class Location(IntFlag):
    DECK = 0x01
    HAND = 0x02
    MZONE = 0x04
    SZONE = 0x08
    GRAVE = 0x10
    REMOVED = 0x20
    EXTRA = 0x40
    OVERLAY = 0x80
    ONFIELD = MZONE | SZONE


class Position(IntFlag):
    FACEUP_ATTACK = 0x01
    FACEDOWN_ATTACK = 0x02
    FACEUP_DEFENSE = 0x04
    FACEDOWN_DEFENSE = 0x08
    FACEUP = FACEUP_ATTACK | FACEUP_DEFENSE
    FACEDOWN = FACEDOWN_ATTACK | FACEDOWN_DEFENSE
    ATTACK = FACEUP_ATTACK | FACEDOWN_ATTACK
    DEFENSE = FACEUP_DEFENSE | FACEDOWN_DEFENSE


class QueryFlag(IntFlag):
    CODE = 0x01
    POSITION = 0x02
    ALIAS = 0x04
    TYPE = 0x08
    LEVEL = 0x10
    RANK = 0x20
    ATTRIBUTE = 0x40
    RACE = 0x80
    ATTACK = 0x100
    DEFENSE = 0x200
    BASE_ATTACK = 0x400
    BASE_DEFENSE = 0x800
    REASON = 0x1000
    REASON_CARD = 0x2000
    EQUIP_CARD = 0x4000
    TARGET_CARD = 0x8000
    OVERLAY_CARD = 0x10000
    COUNTERS = 0x20000
    OWNER = 0x40000
    STATUS = 0x80000
    IS_PUBLIC = 0x100000
    LSCALE = 0x200000
    RSCALE = 0x400000
    LINK = 0x800000
    IS_HIDDEN = 0x1000000
    COVER = 0x2000000
    END = 0x80000000


class CardDataABI(C.Structure):
    _fields_ = [
        ("code", C.c_uint32),
        ("alias", C.c_uint32),
        ("setcodes", C.POINTER(C.c_uint16)),
        ("type", C.c_uint32),
        ("level", C.c_uint32),
        ("attribute", C.c_uint32),
        ("race", C.c_uint64),
        ("attack", C.c_int32),
        ("defense", C.c_int32),
        ("lscale", C.c_uint32),
        ("rscale", C.c_uint32),
        ("link_marker", C.c_uint32),
    ]


class Player(C.Structure):
    _fields_ = [
        ("startingLP", C.c_uint32),
        ("startingDrawCount", C.c_uint32),
        ("drawCountPerTurn", C.c_uint32),
    ]


class NewCardInfo(C.Structure):
    _fields_ = [
        ("team", C.c_uint8),
        ("duelist", C.c_uint8),
        ("code", C.c_uint32),
        ("con", C.c_uint8),
        ("loc", C.c_uint32),
        ("seq", C.c_uint32),
        ("pos", C.c_uint32),
    ]


class QueryInfo(C.Structure):
    _fields_ = [
        ("flags", C.c_uint32),
        ("con", C.c_uint8),
        ("loc", C.c_uint32),
        ("seq", C.c_uint32),
        ("overlay_seq", C.c_uint32),
    ]


DataReader = C.CFUNCTYPE(None, C.c_void_p, C.c_uint32, C.POINTER(CardDataABI))
DataReaderDone = C.CFUNCTYPE(None, C.c_void_p, C.POINTER(CardDataABI))
ScriptReader = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_void_p, C.c_char_p)
LogHandler = C.CFUNCTYPE(None, C.c_void_p, C.c_char_p, C.c_int)


class DuelOptions(C.Structure):
    _fields_ = [
        ("seed", C.c_uint64 * 4),
        ("flags", C.c_uint64),
        ("team1", Player),
        ("team2", Player),
        ("cardReader", DataReader),
        ("payload1", C.c_void_p),
        ("scriptReader", ScriptReader),
        ("payload2", C.c_void_p),
        ("logHandler", LogHandler),
        ("payload3", C.c_void_p),
        ("cardReaderDone", DataReaderDone),
        ("payload4", C.c_void_p),
        ("enableUnsafeLibraries", C.c_uint8),
    ]


SIGNATURES = {
    "OCG_GetVersion": (None, C.POINTER(C.c_int), C.POINTER(C.c_int)),
    "OCG_CreateDuel": (C.c_int, C.POINTER(C.c_void_p), C.POINTER(DuelOptions)),
    "OCG_DestroyDuel": (None, C.c_void_p),
    "OCG_DuelNewCard": (None, C.c_void_p, C.POINTER(NewCardInfo)),
    "OCG_StartDuel": (None, C.c_void_p),
    "OCG_DuelProcess": (C.c_int, C.c_void_p),
    "OCG_DuelGetMessage": (C.c_void_p, C.c_void_p, C.POINTER(C.c_uint32)),
    "OCG_DuelSetResponse": (None, C.c_void_p, C.c_void_p, C.c_uint32),
    "OCG_LoadScript": (C.c_int, C.c_void_p, C.c_char_p, C.c_uint32, C.c_char_p),
    "OCG_DuelQueryCount": (C.c_uint32, C.c_void_p, C.c_uint8, C.c_uint32),
    "OCG_DuelQuery": (C.c_void_p, C.c_void_p, C.POINTER(C.c_uint32), C.POINTER(QueryInfo)),
    "OCG_DuelQueryLocation": (C.c_void_p, C.c_void_p, C.POINTER(C.c_uint32), C.POINTER(QueryInfo)),
    "OCG_DuelQueryField": (C.c_void_p, C.c_void_p, C.POINTER(C.c_uint32)),
}
