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
    supplemental_database: Path | None = None

    @classmethod
    def discover(
        cls,
        root: str | Path,
        *,
        library: str | Path | None = None,
        database: str | Path | None = None,
        scripts: str | Path | None = None,
        supplemental_database: str | Path | None = None,
    ) -> "RuntimePaths":
        """Use the provisioned layout, with optional explicit path overrides."""
        root = Path(root).resolve()
        if supplemental_database is not None:
            supplemental_database = Path(supplemental_database).resolve()
            if not supplemental_database.is_file():
                raise FileNotFoundError(f"Required runtime file missing: {supplemental_database}")
        elif database is None:
            release_database = root / "babel_cdb" / "release-betb.cdb"
            supplemental_database = release_database if release_database.is_file() else None
        paths = cls(
            Path(library).resolve() if library is not None else _find_library(root / "native"),
            Path(database).resolve() if database is not None else root / "babel_cdb" / "cards.cdb",
            Path(scripts).resolve() if scripts is not None else root / "card_scripts",
            supplemental_database,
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
        """Open the primary CDB and attach the supplemental CDB read-only."""
        connection = sqlite3.connect(self.database.as_uri() + "?mode=ro", uri=True)
        try:
            if self.supplemental_database is not None:
                connection.execute(
                    "ATTACH DATABASE ? AS supplemental",
                    (self.supplemental_database.as_uri() + "?mode=ro",),
                )
        except BaseException:
            connection.close()
            raise
        return connection
