"""Locate and open the native runtime and card resources."""

import ctypes
import sqlite3
import sys
from dataclasses import dataclass
from pathlib import Path

_LIBRARY_NAMES = {
    "linux": ("libocgcore.so",),
    "darwin": ("libocgcore.dylib",),
    "win32": ("ocgcore.dll", "libocgcore.dll"),
}


def _find_library(directory: Path) -> Path:
    for name in _LIBRARY_NAMES.get(sys.platform, ()):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"No OCGCore shared library for {sys.platform} in {directory}")


@dataclass(frozen=True)
class RuntimePaths:
    """Absolute paths for one local runtime installation."""

    library: Path
    database: Path
    scripts: Path

    @classmethod
    def discover(
        cls,
        root: str | Path,
        *,
        library: str | Path | None = None,
        database: str | Path | None = None,
        scripts: str | Path | None = None,
    ) -> "RuntimePaths":
        """Use the provisioned layout, with optional explicit path overrides."""
        root = Path(root).resolve()
        paths = cls(
            Path(library).resolve() if library is not None else _find_library(root / "native"),
            Path(database).resolve() if database is not None else root / "babel_cdb" / "cards.cdb",
            Path(scripts).resolve() if scripts is not None else root / "card_scripts",
        )
        required_files = (
            paths.library,
            paths.database,
            paths.scripts / "constant.lua",
            paths.scripts / "utility.lua",
        )
        for file in required_files:
            if not file.is_file():
                raise FileNotFoundError(f"Required runtime file missing: {file}")
        return paths

    def load_library(self) -> ctypes.CDLL:
        """Load the shared library into the current process."""
        return ctypes.CDLL(str(self.library))

    def open_database(self) -> sqlite3.Connection:
        """Open the card database in read-only mode. The caller closes it."""
        return sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
