"""YDK deck I/O and insertion of active deck sections."""

import re
from dataclasses import dataclass
from pathlib import Path

from .native import Location, NativeDuel, NewCardInfo, Position

_SECTIONS = ("#main", "#extra", "!side")
_PASSCODE = re.compile(r"[0-9]+")


@dataclass(frozen=True)
class Deck:
    """Main, Extra, and Side Deck passcodes in file order."""

    main: tuple[int, ...] = ()
    extra: tuple[int, ...] = ()
    side: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        for section in ("main", "extra", "side"):
            codes = tuple(getattr(self, section))
            if any(type(code) is not int or not 0 < code <= 0xFFFFFFFF for code in codes):
                raise ValueError(f"{section} contains an invalid uint32 passcode")
            object.__setattr__(self, section, codes)

    @classmethod
    def read(cls, path: str | Path) -> "Deck":
        """Read a YDK file, including those with a UTF-8 BOM or comment lines."""
        sections: tuple[list[int], ...] = ([], [], [])
        section = 0
        with Path(path).open(encoding="utf-8-sig") as stream:
            for line_number, line in enumerate(stream, start=1):
                entry = line.strip()
                if entry in _SECTIONS:
                    section = _SECTIONS.index(entry)
                elif entry and not entry.startswith("#"):
                    code = int(entry) if _PASSCODE.fullmatch(entry) else 0
                    if not 0 < code <= 0xFFFFFFFF:
                        raise ValueError(f"{path}:{line_number}: invalid YDK passcode {entry!r}")
                    sections[section].append(code)
        return cls(*(tuple(codes) for codes in sections))

    def write(self, path: str | Path) -> None:
        """Write all three standard YDK sections in order."""
        lines = []
        for header, codes in zip(_SECTIONS, (self.main, self.extra, self.side)):
            lines.append(header)
            lines.extend(str(code) for code in codes)
        Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def insert_deck(duel: NativeDuel, deck: Deck, *, team: int) -> None:
    """Insert Main and Extra cards into an unstarted native duel."""
    if team not in (0, 1):
        raise ValueError("Deck team must be 0 or 1")
    for location, codes in ((Location.DECK, deck.main), (Location.EXTRA, deck.extra)):
        # EDOPro inserts the YDK list in reverse with sequence 0 (deck top).
        for code in reversed(codes):
            duel.new_card(NewCardInfo(team, 0, code, team, location, 0, Position.FACEDOWN_DEFENSE))
