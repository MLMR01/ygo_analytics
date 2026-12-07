"""Read card metadata and build OCGCore card data from an EDOPro CDB."""

import sqlite3
from dataclasses import dataclass

from .native import CardData

# OCGCore 11.0 ocgapi_constants.h.
_TYPE_MONSTER = 0x1
_TYPE_XYZ = 0x800000
_TYPE_PENDULUM = 0x1000000
_TYPE_LINK = 0x4000000

_SELECT = """
    SELECT datas.id, texts.name, texts.desc, datas.ot, datas.alias, datas.setcode,
           datas.type, datas.atk, datas.def, datas.level, datas.race, datas.attribute,
           datas.category
    FROM {schema}.datas LEFT JOIN {schema}.texts USING (id)
"""


def _unpack_setcodes(packed: int | None) -> tuple[int, ...] | None:
    if packed is None:
        return None
    return tuple(code for shift in range(0, 64, 16) if (code := (packed >> shift) & 0xFFFF))


@dataclass(frozen=True)
class Card:
    """CDB metadata with nullable columns and decoded monster fields."""

    id: int
    name: str | None
    description: str | None
    ot: int | None
    alias: int | None
    setcodes: tuple[int, ...] | None
    type: int | None
    stored_attack: int | None
    stored_defense: int | None
    packed_level: int | None
    race: int | None
    attribute: int | None
    category: int | None

    def _has_type(self, mask: int) -> bool:
        return self.type is not None and bool(self.type & mask)

    @property
    def attack(self) -> int | None:
        """Monster ATK, preserving CDB sentinel values."""
        return self.stored_attack if self._has_type(_TYPE_MONSTER) else None

    @property
    def defense(self) -> int | None:
        """Monster DEF, which is absent on Link Monsters."""
        if self._has_type(_TYPE_MONSTER) and not self._has_type(_TYPE_LINK):
            return self.stored_defense
        return None

    @property
    def _rating(self) -> int | None:
        if self.packed_level is None:
            return None
        rating = self.packed_level & 0xFF
        return -rating if self.packed_level < 0 else rating

    @property
    def level(self) -> int | None:
        if self._has_type(_TYPE_MONSTER) and not self._has_type(_TYPE_XYZ | _TYPE_LINK):
            return self._rating
        return None

    @property
    def rank(self) -> int | None:
        return self._rating if self._has_type(_TYPE_XYZ) else None

    @property
    def link_rating(self) -> int | None:
        return self._rating if self._has_type(_TYPE_LINK) else None

    @property
    def link_marker(self) -> int | None:
        return self.stored_defense if self._has_type(_TYPE_LINK) else None

    @property
    def left_scale(self) -> int | None:
        if self.packed_level is not None and self._has_type(_TYPE_PENDULUM):
            return (self.packed_level >> 24) & 0xFF
        return None

    @property
    def right_scale(self) -> int | None:
        if self.packed_level is not None and self._has_type(_TYPE_PENDULUM):
            return (self.packed_level >> 16) & 0xFF
        return None

    def _native_data(self) -> CardData:
        values = {
            "alias": self.alias,
            "setcodes": self.setcodes,
            "type": self.type,
            "level": self._rating,
            "attribute": self.attribute,
            "race": self.race,
            "attack": self.stored_attack,
            "defense": 0 if self._has_type(_TYPE_LINK) else self.stored_defense,
            "link_marker": self.stored_defense if self._has_type(_TYPE_LINK) else 0,
        }
        missing = [name for name, value in values.items() if value is None]
        if missing:
            raise ValueError(f"Card {self.id} is missing native fields: {', '.join(missing)}")

        return CardData(
            **values,
            lscale=(self.packed_level >> 24) & 0xFF,
            rscale=(self.packed_level >> 16) & 0xFF,
        )


def _card_from_row(row: tuple) -> Card:
    id_, name, desc, ot, alias, setcode, type_, atk, def_, level, race, attribute, category = row
    # SQLite INTEGER is signed, while the CDB race and setcode fields are bit masks.
    if race is not None:
        race &= 0xFFFFFFFFFFFFFFFF
    return Card(id_, name, desc, ot, alias, _unpack_setcodes(setcode), type_,
                atk, def_, level, race, attribute, category)


class CardDatabase:
    """Query a CDB connection such as the read-only one from RuntimePaths."""

    def __init__(self, connection: sqlite3.Connection):
        self._connection = connection
        self._supplemental = any(
            row[1] == "supplemental" for row in connection.execute("PRAGMA database_list")
        )

    def get(self, card_id: int) -> Card | None:
        """Find a card by passcode."""
        lookup = _SELECT + " WHERE datas.id = ?"
        row = self._connection.execute(lookup.format(schema="main"), (card_id,)).fetchone()
        if row is None and self._supplemental:
            row = self._connection.execute(
                lookup.format(schema="supplemental"), (card_id,),
            ).fetchone()
        return None if row is None else _card_from_row(row)

    def find_by_name(self, name: str) -> tuple[Card, ...]:
        """Find exact names with SQLite ASCII case folding, ordered by passcode."""
        lookup = _SELECT + " WHERE texts.name = ? COLLATE NOCASE"
        rows = list(self._connection.execute(lookup.format(schema="main"), (name,)))
        if self._supplemental:
            rows.extend(self._connection.execute(
                lookup.format(schema="supplemental")
                + " AND NOT EXISTS (SELECT 1 FROM main.datas AS primary_card"
                  " WHERE primary_card.id = supplemental.datas.id)",
                (name,),
            ))
        return tuple(_card_from_row(row) for row in sorted(rows, key=lambda row: row[0]))

    def read_card(self, code: int) -> CardData:
        """Supply native data for a card-reader callback."""
        card = self.get(code)
        if card is None:
            raise LookupError(f"Card {code} is not in the CDB")
        return card._native_data()
