"""Resolve CardScripts files for the OCGCore script-reader callback."""

import codecs
from collections.abc import Iterable
from pathlib import Path, PurePosixPath

from .native import NativeDuel, NativeError


class ScriptResolver:
    """Find scripts in ordered overrides and a provisioned CardScripts checkout."""

    def __init__(self, root: str | Path, *, overrides: Iterable[str | Path] = ()):
        root = Path(root).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        official = root / "official"
        subdirectories = sorted(
            path for path in root.iterdir()
            if path != official and not path.name.startswith(".") and path.is_dir()
        )
        self._directories = (
            *(Path(directory).resolve(strict=True) for directory in overrides),
            root, official, *subdirectories,
        )

    def resolve(self, name: bytes) -> Path | None:
        """Find a UTF-8 relative script name inside a configured directory."""
        filename = name.decode("utf-8")
        relative = PurePosixPath(filename)
        if (
            not relative.parts or relative.is_absolute() or ".." in relative.parts
            or any(character in filename for character in ("\\", ":", "\0"))
        ):
            raise ValueError(f"Invalid relative script name: {filename!r}")
        for directory in self._directories:
            candidate = (directory / relative).resolve()
            if candidate.is_relative_to(directory) and candidate.is_file():
                return candidate
        return None

    def read_script(self, name: bytes) -> bytes | None:
        """Return source bytes without a UTF-8 BOM, or None on a lookup miss."""
        path = self.resolve(name)
        if path is None:
            return None
        return path.read_bytes().removeprefix(codecs.BOM_UTF8) or None

    def load_globals(self, duel: NativeDuel) -> None:
        """Load the two EDOPro entry scripts before inserting cards."""
        for name in (b"constant.lua", b"utility.lua"):
            source = self.read_script(name)
            if source is None:
                raise FileNotFoundError(name.decode("ascii"))
            if not source or not duel.load_script(name, source):
                raise NativeError(f"OCGCore could not load {name.decode('ascii')}")
